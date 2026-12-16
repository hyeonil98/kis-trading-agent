"""KIS Open API 공통 호출 계층 — 모든 REST 호출이 이 파일 하나를 거친다.

여기서만 하는 일
  · 인증·토큰 캐시   `~/KIS/config/KIS{YYYYMMDD}/token_{env}.yaml`
  · 유량 제한        앱키 단위 초당 호출 수 (프로세스 안에서만 지켜진다 — 아래 주의)
  · 연속조회         tr_cont / ctx_area_* 페이지 넘김 (opt-in)
  · 주문 가드        POST(주문 계열)는 ALLOW_ORDERS 없이는 예외

**토큰 캐시를 공유하는 이유.** KIS 는 앱키당 활성 토큰이 하나다. 같은 앱키로
돌고 있는 배치(trading-api)가 쓰는 캐시 경로·포맷을 그대로 따라야
서로의 토큰을 무효화하지 않는다. 그래서 파일 포맷(`token`, `valid-date`)을 맞췄다.

**유량 제한은 프로세스 단위다.** 한도는 앱키 단위(실전 초당 20건)라, 배치와 이
에이전트가 동시에 돌면 각자 20건을 쓸 수 있다고 착각한다. 기본값을 8/s 로 낮춰
배치 몫을 남겨 둔다 (`KIS_RATE_LIMIT`).
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

from agent.config import Settings, redact
from agent.errors import KISApiError, KISAuthError, KISHttpError, OrderBlockedError
from agent.timeutil import now_kst

logger = logging.getLogger("agent.kis")

TOKEN_PATH = "/oauth2/tokenP"
REVOKE_PATH = "/oauth2/revokeP"
# 토큰 발급 유량 제한 오류 (1분 1회). 기다렸다 다시 시도한다.
_TOKEN_THROTTLE_CODES = {"EGW00133", "EGW00123"}


#: KIS "초당 거래건수 초과". 같은 앱키를 배치·다른 프로세스와 나눠 쓰면 우리 쪽 버킷만으로는
#: 막을 수 없다 — 조회(GET)만 잠깐 쉬었다가 다시 보낸다.
_THROTTLE_CODE = "EGW00201"
_THROTTLE_BACKOFF = (0.3, 0.6, 1.2)


def _is_throttled(status: int, body: str) -> bool:
    return _THROTTLE_CODE in (body or "") and status in (200, 429, 500)


class RateLimiter:
    """초당 N건 토큰 버킷. 스레드 안전."""

    def __init__(self, per_second: float):
        if per_second <= 0:
            raise ValueError("per_second 는 0보다 커야 한다")
        self.rate = float(per_second)
        self.capacity = max(self.rate, 1.0)
        self.tokens = self.capacity
        self.updated = time.monotonic()
        self._lock = threading.Lock()

    def acquire(self) -> None:
        with self._lock:
            while True:
                now = time.monotonic()
                self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
                self.updated = now
                if self.tokens >= 1:
                    self.tokens -= 1
                    return
                time.sleep((1 - self.tokens) / self.rate)


class TokenStore:
    """토큰 캐시 파일. 배치와 같은 경로·포맷을 쓴다.

    PyYAML 이 있으면 yaml 로 읽고, 없으면 `key: value` 두 줄을 직접 파싱한다
    (포맷이 단순해서 의존성을 강제할 이유가 없다).
    """

    def __init__(self, env: str, base_dir: Path | None = None):
        self.env = env
        self.root = Path(base_dir or (Path.home() / "KIS" / "config"))

    # 날짜 폴더는 매번 계산한다 — 서버가 자정을 넘겨 떠 있으면 새 토큰이 어제 폴더에 쌓였다.
    @property
    def dir(self) -> Path:
        return self.root / f"KIS{datetime.today():%Y%m%d}"

    @property
    def path(self) -> Path:
        return self.dir / f"token_{self.env}.yaml"

    def load(self) -> str | None:
        """유효기간이 남은 토큰. 없거나 만료면 None."""
        if not self.path.exists():
            return None
        try:
            data = self._parse(self.path.read_text(encoding="utf-8"))
        except OSError as exc:
            logger.warning("토큰 캐시 읽기 실패: %s", exc)
            return None
        token = str(data.get("token") or "").strip()
        expires = str(data.get("valid-date") or "").strip()
        if not token or not expires:
            return None
        try:
            # 만료 60초 전부터는 새로 받는다 (호출 중 만료 방지).
            valid_until = datetime.strptime(expires[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
        if (valid_until - now_kst()).total_seconds() <= 60:
            return None
        return token

    def save(self, token: str, expires: str) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        body = f"token: {token}\nvalid-date: {expires}\n"
        # 배치가 같은 파일을 읽는다. 반쯤 쓰인 파일을 보지 않도록 원자적으로 교체한다.
        fd, tmp = tempfile.mkstemp(dir=str(self.dir), prefix=".token_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(body)
            os.replace(tmp, self.path)
        except OSError:
            Path(tmp).unlink(missing_ok=True)
            raise

    @staticmethod
    def _parse(text: str) -> dict:
        try:
            import yaml  # noqa: PLC0415 - 선택적 의존성

            parsed = yaml.safe_load(text)
            if isinstance(parsed, dict):
                return {k: str(v) for k, v in parsed.items()}
        except ImportError:
            pass
        out: dict = {}
        for line in text.splitlines():
            key, sep, value = line.partition(":")
            if sep:
                out[key.strip()] = value.strip()
        return out


class KISClient:
    """토큰·유량·HTTP 를 들고 있는 세션. 도메인 API 들이 이걸 공유한다."""

    #: 이 경로로 시작하는 POST 는 주문 계열로 보고 게이트를 적용한다.
    ORDER_PATH_MARKERS = ("/trading/order", "/trading/sell", "/trading/buy")

    def __init__(
        self,
        settings: Settings,
        *,
        session: requests.Session | None = None,
        token_store: TokenStore | None = None,
        timeout: float = 10.0,
    ):
        self.settings = settings
        self.timeout = timeout
        self._session = session or requests.Session()
        self._store = token_store or TokenStore(settings.kis_env)
        self._limiter = RateLimiter(settings.rate_limit)
        self._token: str | None = None
        self._token_lock = threading.Lock()

    # ── 계좌 ──

    @property
    def cano(self) -> str:
        return self.settings.account_no

    @property
    def acnt_prdt_cd(self) -> str:
        return self.settings.account_prod

    # ── 인증 ──

    def access_token(self, *, force: bool = False) -> str:
        with self._token_lock:
            if not force:
                if self._token:
                    return self._token
                cached = self._store.load()
                if cached:
                    self._token = cached
                    logger.info("캐시 토큰 사용 (%s)", self.settings.kis_env)
                    return cached
            return self._issue_token()

    def _issue_token(self, *, attempts: int = 3) -> str:
        url = self.settings.base_url + TOKEN_PATH
        payload = {
            "grant_type": "client_credentials",
            "appkey": self.settings.app_key,
            "appsecret": self.settings.secret_key,
        }
        headers = {"Content-Type": "application/json", "Accept": "text/plain", "charset": "UTF-8"}
        last_detail = ""
        for attempt in range(1, attempts + 1):
            self._limiter.acquire()
            try:
                res = self._session.post(
                    url, data=json.dumps(payload), headers=headers, timeout=self.timeout
                )
            except requests.RequestException as exc:
                raise KISAuthError(f"토큰 발급 네트워크 오류: {exc}") from exc

            try:
                data = res.json()
            except ValueError as exc:
                raise KISAuthError(
                    f"토큰 발급 응답이 JSON 이 아니다 (status={res.status_code}): {res.text[:200]}"
                ) from exc

            token = data.get("access_token")
            expires = data.get("access_token_token_expired")
            if res.status_code == 200 and token and expires:
                self._store.save(token, expires)
                self._token = token
                logger.info("신규 토큰 발급 (%s, 만료 %s)", self.settings.kis_env, expires)
                return token

            code = str(data.get("error_code") or data.get("msg_cd") or "")
            last_detail = f"status={res.status_code} code={code} msg={data.get('error_description') or data.get('msg1')}"
            if code in _TOKEN_THROTTLE_CODES and attempt < attempts:
                # 1분 1회 제한. 캐시에 유효 토큰이 남아 있으면 그걸 쓰고, 없으면 기다린다.
                cached = self._store.load()
                if cached:
                    self._token = cached
                    logger.warning("토큰 발급 제한(%s) — 캐시 토큰으로 진행", code)
                    return cached
                wait = 20 * attempt
                logger.warning("토큰 발급 제한(%s) — %d초 후 재시도", code, wait)
                time.sleep(wait)
                continue
            break
        raise KISAuthError(f"토큰 발급 실패: {last_detail}")

    def _headers(self, tr_id: str, tr_cont: str = "") -> dict:
        return {
            "Content-Type": "application/json",
            "Accept": "text/plain",
            "charset": "UTF-8",
            "authorization": f"Bearer {self.access_token()}",
            "appkey": self.settings.app_key,
            "appsecret": self.settings.secret_key,
            "tr_id": self.effective_tr(tr_id),
            "custtype": "P",
            "tr_cont": tr_cont,
        }

    def effective_tr(self, tr_id: str) -> str:
        """모의투자는 TR 앞글자 T/J/C 를 V 로 바꾼다."""
        if self.settings.is_paper and tr_id[:1] in ("T", "J", "C"):
            return "V" + tr_id[1:]
        return tr_id

    # ── HTTP ──

    def get(
        self,
        path: str,
        tr_id: str,
        params: dict,
        *,
        api: str = "",
        tr_cont: str = "",
        raise_on_error: bool = True,
    ) -> tuple[dict, str]:
        """GET 조회. (응답 dict, 다음 tr_cont) 를 돌려준다."""
        return self._request(
            "GET", path, tr_id, params, api=api, tr_cont=tr_cont, raise_on_error=raise_on_error
        )

    def post(
        self,
        path: str,
        tr_id: str,
        body: dict,
        *,
        api: str = "",
        raise_on_error: bool = True,
    ) -> tuple[dict, str]:
        """POST. 주문 계열이면 게이트를 통과해야 한다."""
        if self.is_order_path(path) and not self.settings.allow_orders:
            raise OrderBlockedError(
                f"{path} 는 주문 계열이다. .env 의 ALLOW_ORDERS=true 없이는 전송하지 않는다."
            )
        return self._request("POST", path, tr_id, body, api=api, raise_on_error=raise_on_error)

    @classmethod
    def is_order_path(cls, path: str) -> bool:
        return any(marker in path for marker in cls.ORDER_PATH_MARKERS)

    def _request(
        self,
        method: str,
        path: str,
        tr_id: str,
        payload: dict,
        *,
        api: str,
        tr_cont: str = "",
        raise_on_error: bool,
        _throttle_try: int = 0,
    ) -> tuple[dict, str]:
        label = api or path
        url = self.settings.base_url + path
        clean = {k: v for k, v in payload.items() if v is not None}

        self._limiter.acquire()
        started = time.perf_counter()
        try:
            if method == "POST":
                res = self._session.post(
                    url,
                    headers=self._headers(tr_id, tr_cont),
                    data=json.dumps(clean),
                    timeout=self.timeout,
                )
            else:
                res = self._session.get(
                    url, headers=self._headers(tr_id, tr_cont), params=clean, timeout=self.timeout
                )
        except requests.RequestException as exc:
            raise KISHttpError(f"[{label}] 네트워크 오류: {exc}") from exc
        elapsed_ms = (time.perf_counter() - started) * 1000

        if res.status_code == 401 and method == "GET":
            # 토큰이 서버에서 무효화된 경우(다른 프로세스가 재발급) 한 번만 되살린다.
            logger.warning("[%s] 401 — 토큰 재발급 후 1회 재시도", label)
            self.access_token(force=True)
            return self._request(
                method, path, tr_id, payload, api=api, tr_cont=tr_cont,
                raise_on_error=raise_on_error,
            )

        # 유량 초과 — **조회만** 재시도한다. 주문(POST)은 다시 보내지 않는다: 초과 응답이라도
        # 접수됐을 가능성을 배제할 수 없고, 재전송은 중복 주문이 된다.
        if method == "GET" and _throttle_try < len(_THROTTLE_BACKOFF) and _is_throttled(res.status_code, res.text):
            wait = _THROTTLE_BACKOFF[_throttle_try]
            logger.info("[%s] 유량 초과(%s) — %.1f초 후 재시도", label, _THROTTLE_CODE, wait)
            time.sleep(wait)
            return self._request(
                method, path, tr_id, payload, api=api, tr_cont=tr_cont,
                raise_on_error=raise_on_error, _throttle_try=_throttle_try + 1,
            )

        if res.status_code != 200:
            raise KISHttpError(
                f"[{label}] HTTP {res.status_code} ({elapsed_ms:.0f}ms) {res.text[:300]}"
            )
        try:
            data: dict[str, Any] = res.json()
        except ValueError as exc:
            raise KISHttpError(f"[{label}] 응답이 JSON 이 아니다: {res.text[:300]}") from exc

        rt_cd = str(data.get("rt_cd", ""))
        msg_cd = str(data.get("msg_cd", ""))
        msg1 = str(data.get("msg1", "")).strip()
        next_cont = res.headers.get("tr_cont", "")

        log = logger.info if method == "POST" else logger.debug
        log(
            "%s %s rt_cd=%s %s (%.0fms)",
            method,
            label,
            rt_cd or "-",
            msg1,
            elapsed_ms,
            extra={
                "tr_id": self.effective_tr(tr_id),
                "elapsed_ms": round(elapsed_ms, 1),
                "params": redact(clean),
            },
        )

        if rt_cd and rt_cd != "0" and raise_on_error:
            raise KISApiError(label, self.effective_tr(tr_id), rt_cd, msg_cd, msg1)
        return data, next_cont

    def paged_get(
        self,
        path: str,
        tr_id: str,
        params: dict,
        *,
        api: str = "",
        output_key: str = "output1",
        max_pages: int = 5,
    ) -> list[dict]:
        """연속조회(tr_cont)를 따라가며 output 리스트를 이어 붙인다."""
        rows: list[dict] = []
        tr_cont = ""
        page_params = dict(params)
        for page in range(max_pages):
            data, next_cont = self.get(path, tr_id, page_params, api=api, tr_cont=tr_cont)
            chunk = data.get(output_key)
            if isinstance(chunk, list):
                rows.extend(chunk)
            elif isinstance(chunk, dict):
                rows.append(chunk)
            if next_cont not in ("F", "M"):
                break
            tr_cont = "N"
            page_params["CTX_AREA_FK100"] = (data.get("ctx_area_fk100") or "").strip()
            page_params["CTX_AREA_NK100"] = (data.get("ctx_area_nk100") or "").strip()
            if page == max_pages - 1:
                logger.warning("[%s] 연속조회 %d페이지에서 중단 (더 남아 있을 수 있다)", api or path, max_pages)
        return rows

    def close(self) -> None:
        self._session.close()

    def __enter__(self) -> KISClient:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()
