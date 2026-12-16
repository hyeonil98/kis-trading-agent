"""차트 화면(HTS 형)용 시세 조회 — LLM 을 거치지 않는 **조회 전용** API 의 몸통.

에이전트 대화와 달리 여기서는 사람이 직접 종목을 고르고 차트를 본다. 그래서 도구
레지스트리를 쓰지 않고 시세 클라이언트·저장소를 바로 부른다 (주문 경로와 섞이지 않는다).

봉 데이터 출처
  · 일봉 D  — finance_db (최대 500일). DB 가 없으면 KIS 기간별시세 (최대 100건)
  · 주·월봉 — KIS 기간별시세 W/M (100건 = 주봉 약 2년, 월봉 약 8년).
             KIS 가 실패하면 DB 일봉을 모아 만든다 (`aggregate`)
  · 분봉 m  — KIS 당일분봉. 한 번에 30건이라 시각을 거슬러 최대 8번 받는다 (약 4시간).
             장 마감 뒤에는 15:30 부터 거슬러 받는다 (그 뒤는 거래량 0 의 빈 봉이다)

봉은 전부 같은 모양으로 정규화한다: date(YYYYMMDD) · time(HHMMSS, 분봉만) · OHLC · volume.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import Any

from agent.errors import AgentError
from agent.timeutil import now_kst
from agent.tools.context import ToolContext

logger = logging.getLogger("agent.web.market")

TICKER_RE = re.compile(r"^[0-9A-Z]{6}$")
PERIODS = ("D", "W", "M", "m")
MAX_DAYS = 500
MINUTE_PAGES = 8
#: 정규장 마감. 이 뒤에 분봉을 "지금" 기준으로 받으면 KIS 가 거래량 0 의 빈 봉으로 채워 준다.
SESSION_CLOSE = "153000"
SESSION_OPEN = "090000"
#: 주·월봉은 KIS 기본 시작일(200일 전)이면 너무 짧다. 한 번에 100건까지 오므로 그만큼 거슬러 간다.
PERIOD_LOOKBACK_DAYS = {"W": 7 * 104, "M": 31 * 100}


class MarketError(AgentError):
    """화면에 그대로 보여줄 수 있는 조회 실패."""


def valid_ticker(code: str | None) -> str:
    code = (code or "").strip().upper()
    if not TICKER_RE.match(code):
        raise MarketError("종목코드는 6자리여야 한다")
    return code


def _ymd(raw: Any) -> str:
    text = str(raw or "").replace("-", "")[:8]
    return text if len(text) == 8 and text.isdigit() else ""


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def normalize(candles: list[dict]) -> list[dict]:
    """출처마다 다른 봉을 하나의 모양으로. 날짜·종가가 없는 봉은 버리고 시간순으로 정렬한다."""
    out = []
    for c in candles or []:
        day, close = _ymd(c.get("date")), _num(c.get("close"))
        if not day or close <= 0:
            continue
        row = {
            "date": day,
            "open": _num(c.get("open")) or close,
            "high": _num(c.get("high")) or close,
            "low": _num(c.get("low")) or close,
            "close": close,
            "volume": _num(c.get("volume")),
        }
        if c.get("time"):
            row["time"] = str(c["time"]).zfill(6)
        out.append(row)
    out.sort(key=lambda r: (r["date"], r.get("time", "")))
    # 분봉을 여러 번 받으면 경계의 봉이 겹친다
    dedup: dict[tuple, dict] = {(r["date"], r.get("time", "")): r for r in out}
    return list(dedup.values())


def aggregate(candles: list[dict], period: str) -> list[dict]:
    """일봉 → 주봉(W, ISO 주) / 월봉(M). 시가=첫 봉, 종가=마지막 봉, 고저=극값, 거래량=합."""
    if period not in ("W", "M"):
        return candles
    buckets: dict[str, dict] = {}
    for c in candles:
        day = datetime.strptime(c["date"], "%Y%m%d")
        key = f"{day.isocalendar()[0]}-{day.isocalendar()[1]:02d}" if period == "W" else c["date"][:6]
        b = buckets.get(key)
        if b is None:
            buckets[key] = dict(c)
        else:
            b["high"] = max(b["high"], c["high"])
            b["low"] = min(b["low"], c["low"])
            b["close"] = c["close"]
            b["volume"] += c["volume"]
            b["date"] = c["date"]  # 봉의 날짜는 그 구간의 마지막 거래일
    return list(buckets.values())


def rank_matches(rows: list[dict], q: str) -> list[dict]:
    """검색 결과 정렬: 코드 일치 > 이름 일치 > 이름이 q 로 시작 > 포함. 같은 순위는 짧은 이름 먼저.

    "삼성전" 에 'KODEX 삼성전자채권혼합' 보다 '삼성전자' 가 먼저 와야 한다.
    """
    q = q.strip()

    def key(r: dict) -> tuple:
        name, code = r.get("name", ""), r.get("ticker", "")
        tier = 0 if code == q.upper() else 1 if name == q else 2 if name.startswith(q) else 3
        return (tier, len(name), name)

    return sorted(rows, key=key)


class MarketService:
    def __init__(self, context: ToolContext):
        self.ctx = context

    # ── 종목 검색 ──

    def search(self, q: str, limit: int = 12) -> list[dict]:
        q = (q or "").strip()
        if not q:
            return []
        if not self.ctx.db_available:
            # DB 가 없으면 이름 검색을 못 한다. 6자리 코드면 그대로 돌려준다.
            return [{"ticker": q.upper(), "name": "", "market": ""}] if TICKER_RE.match(q.upper()) else []
        found = self.ctx.repo.find_stock(q, limit=40)
        return rank_matches(found, q)[:limit]

    # ── 봉 ──

    def candles(self, ticker: str, period: str = "D", days: int = 250) -> dict:
        code = valid_ticker(ticker)
        if period not in PERIODS:
            raise MarketError(f"period 는 {', '.join(PERIODS)} 중 하나")
        days = max(20, min(int(days or 250), MAX_DAYS))
        name, source = "", ""

        if period == "m":
            rows, source = self._minutes(code), "KIS 당일분봉"
        elif period == "D":
            rows = []
            if self.ctx.db_available:
                rows, source = self.ctx.repo.daily_prices(code, days=days), "finance_db"
            if not rows:
                kis = self.ctx.quotes.daily_chart(code)
                rows, name, source = kis.get("candles", []), kis.get("name", ""), "KIS 기간별시세"
        else:
            try:
                start = (now_kst() - timedelta(days=PERIOD_LOOKBACK_DAYS[period])).strftime("%Y%m%d")
                kis = self.ctx.quotes.daily_chart(code, period=period, start=start)
                rows, name, source = kis.get("candles", []), kis.get("name", ""), f"KIS 기간별시세({period})"
            except AgentError:
                if not self.ctx.db_available:
                    raise
                logger.info("KIS %s봉 실패 — DB 일봉으로 집계", period, exc_info=True)
                rows = aggregate(normalize(self.ctx.repo.daily_prices(code, days=MAX_DAYS)), period)
                source = "finance_db 집계"

        bars = normalize(rows)
        if not name:
            name = self._name(code)
        return {"ticker": code, "name": name, "period": period, "source": source,
                "count": len(bars), "candles": bars}

    def _minutes(self, code: str, now: str | None = None) -> list[dict]:
        rows: list[dict] = []
        now = now or now_kst().strftime("%H%M%S")
        hour = SESSION_CLOSE if now > SESSION_CLOSE else None
        for _ in range(MINUTE_PAGES):
            page = self.ctx.quotes.minute_chart(code, hour=hour).get("candles", [])
            if not page:
                break
            rows = page + rows
            earliest = min(c.get("time", "") for c in page)
            if not earliest or earliest <= SESSION_OPEN:
                break
            # 가장 이른 봉의 1분 전부터 다시
            t = datetime.strptime(earliest[:6], "%H%M%S")
            hour = (t.replace(second=0).timestamp() - 60)
            hour = datetime.fromtimestamp(hour).strftime("%H%M%S")
        # 장 마감 뒤의 빈 봉(거래량 0)이 섞여 들어오면 버린다
        return [r for r in rows if not (str(r.get("time", "")) > SESSION_CLOSE and not r.get("volume"))]

    def _name(self, code: str) -> str:
        if not self.ctx.db_available:
            return ""
        try:
            found = self.ctx.repo.find_stock(code, limit=1)
        except Exception:  # noqa: BLE001 - 이름은 보조 정보
            return ""
        return found[0]["name"] if found and found[0]["ticker"] == code else ""

    # ── 현재가·호가·수급 (한 번에) ──

    def snapshot(self, ticker: str) -> dict:
        """차트 옆 패널용. 부분 실패는 그 칸만 비우고 사유를 담는다 (한 칸 때문에 전부 실패하지 않게)."""
        code = valid_ticker(ticker)
        out: dict = {"ticker": code}
        for key, fn in (
            ("quote", lambda: self.ctx.quotes.current_price(code)),
            ("orderbook", lambda: self.ctx.quotes.asking_price(code)),
            ("investor", lambda: self.ctx.quotes.investor_trend(code)),
        ):
            try:
                out[key] = fn()
            except AgentError as exc:
                out[key] = None
                out.setdefault("errors", {})[key] = str(exc)
        quote = out.get("quote") or {}
        if quote and not quote.get("name"):
            quote["name"] = self._name(code)
        return out
