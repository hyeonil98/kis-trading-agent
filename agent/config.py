"""설정 로딩 — .env 한 곳에서만 읽고, 나머지는 이 객체를 받아 쓴다.

원칙
  · 비밀값(APP_KEY/SECRET_KEY/DB_PASSWORD/ANTHROPIC_API_KEY)은 로그·repr 에 찍지 않는다.
  · 주문 권한은 기본적으로 꺼져 있다. 켜는 것은 .env 를 고치는 사람의 명시적 행위다.
  · 잘못된 값은 조용히 기본값으로 떨어지지 않고 ConfigError 를 던진다.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from agent.errors import ConfigError

try:  # python-dotenv 가 없어도 환경변수만으로 동작해야 한다
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    def load_dotenv(*_a, **_kw):  # type: ignore[misc]
        return False


PROJECT_ROOT = Path(__file__).resolve().parent.parent
_EFFORTS = ("low", "medium", "high", "xhigh", "max")
PROVIDERS = ("claude", "ollama", "mock")
_SENSITIVE = {"app_key", "secret_key", "db_password", "anthropic_api_key"}


def _env(key: str, default: str = "") -> str:
    return (os.getenv(key) or default).strip()


def _bool(key: str, default: bool) -> bool:
    raw = _env(key)
    if raw == "":
        return default
    low = raw.lower()
    if low in ("1", "true", "yes", "y", "on"):
        return True
    if low in ("0", "false", "no", "n", "off"):
        return False
    raise ConfigError(f"{key} 는 true/false 여야 한다 (받은 값: {raw!r})")


def _int(key: str, default: int) -> int:
    raw = _env(key)
    if raw == "":
        return default
    try:
        return int(raw.replace(",", "").replace("_", ""))
    except ValueError as exc:
        raise ConfigError(f"{key} 는 정수여야 한다 (받은 값: {raw!r})") from exc


def _float(key: str, default: float) -> float:
    raw = _env(key)
    if raw == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{key} 는 숫자여야 한다 (받은 값: {raw!r})") from exc


@dataclass(frozen=True)
class RiskLimits:
    """주문 전에 통과해야 하는 한도. 금액은 원 단위 정수, 비율은 퍼센트다."""

    max_order_amount: int = 1_000_000
    max_position_amount: int = 3_000_000
    max_daily_order_amount: int = 5_000_000
    max_positions: int = 5
    daily_loss_limit_pct: float = -3.0
    allow_market_order: bool = False
    ticker_allowlist: tuple[str, ...] = ()
    trading_hours_only: bool = True

    def __post_init__(self) -> None:
        for name in ("max_order_amount", "max_position_amount", "max_daily_order_amount"):
            if getattr(self, name) <= 0:
                raise ConfigError(f"{name} 는 0보다 커야 한다")
        if self.max_positions <= 0:
            raise ConfigError("max_positions 는 0보다 커야 한다")
        if self.daily_loss_limit_pct > 0:
            raise ConfigError("daily_loss_limit_pct 는 0 이하(손실)여야 한다")
        if self.max_order_amount > self.max_daily_order_amount:
            raise ConfigError("max_order_amount 가 max_daily_order_amount 보다 크다")


@dataclass(frozen=True)
class DBConfig:
    host: str = ""
    port: int = 3306
    user: str = ""
    password: str = field(default="", repr=False)
    database: str = ""

    @property
    def configured(self) -> bool:
        return bool(self.host and self.user and self.database)


@dataclass(frozen=True)
class LLMConfig:
    provider: str = "claude"
    api_key: str = field(default="", repr=False)
    model: str = "claude-opus-5"
    effort: str = "high"
    max_tokens: int = 16_000
    thinking_display: str = "summarized"
    fallbacks: str = "default"
    # ── 로컬 모델(ollama) 전용 ──
    base_url: str = ""
    auth_token: str = field(default="", repr=False)
    #: 컨텍스트 길이. 도구 스키마 22개 + 도구 결과가 들어가므로 기본값(4096)으로는
    #: 대화가 조용히 잘린다. 잘리면 모델이 도구 결과를 '못 본' 채로 답한다.
    num_ctx: int = 32_768
    temperature: float = 0.3
    timeout: float = 300.0

    def __post_init__(self) -> None:
        if self.provider not in PROVIDERS:
            raise ConfigError("LLM_PROVIDER 는 " + "/".join(PROVIDERS) + " 중 하나여야 한다")
        if self.effort not in _EFFORTS:
            raise ConfigError("LLM_EFFORT 는 " + "/".join(_EFFORTS) + " 중 하나여야 한다")
        if self.thinking_display not in ("summarized", "omitted"):
            raise ConfigError("LLM_THINKING_DISPLAY 는 summarized 또는 omitted 여야 한다")
        if self.max_tokens < 1024:
            raise ConfigError("LLM_MAX_TOKENS 는 1024 이상이어야 한다")
        if self.provider == "ollama":
            if not self.base_url:
                raise ConfigError("LLM_PROVIDER=ollama 면 OLLAMA_URL 이 필요하다")
            if self.num_ctx < 8192:
                raise ConfigError(
                    "OLLAMA_NUM_CTX 는 8192 이상이어야 한다 "
                    "(도구 스키마만 수천 토큰이라 그보다 작으면 대화가 잘린다)"
                )


@dataclass(frozen=True)
class Settings:
    # KIS
    app_key: str = field(repr=False)
    secret_key: str = field(repr=False)
    api_url: str
    kis_env: str
    account_no: str
    account_prod: str
    hts_id: str
    rate_limit: float
    # 권한
    allow_orders: bool
    dry_run: bool
    # 하위 설정
    risk: RiskLimits
    db: DBConfig
    llm: LLMConfig
    # 에이전트
    max_steps: int
    log_level: str
    stock_file_path: str
    project_root: Path = field(default=PROJECT_ROOT, compare=False)

    # ── 파생값 ──

    @property
    def is_paper(self) -> bool:
        return self.kis_env == "paper"

    @property
    def base_url(self) -> str:
        return self.api_url.rstrip("/")

    @property
    def env_dv(self) -> str:
        """KIS 샘플의 실전모의구분 값."""
        return "demo" if self.is_paper else "real"

    @property
    def orders_live(self) -> bool:
        """실제로 주문이 전송되는 상태인가 (게이트 2개를 모두 통과했는가)."""
        return self.allow_orders and not self.dry_run

    @property
    def logs_dir(self) -> Path:
        return self.project_root / "logs"

    @property
    def masked_account(self) -> str:
        acct = self.account_no
        return f"{acct[:4]}****-{self.account_prod}" if len(acct) >= 4 else "****"

    def __repr__(self) -> str:  # 비밀값이 로그로 새지 않게
        return (
            f"<Settings env={self.kis_env} account={self.masked_account} "
            f"allow_orders={self.allow_orders} dry_run={self.dry_run} "
            f"llm={self.llm.provider}:{self.llm.model} "
            f"db={'on' if self.db.configured else 'off'}>"
        )


def load_settings(env_file: str | Path | None = None, *, override: bool = False) -> Settings:
    """.env → 환경변수 → Settings.

    override=False 가 기본이다. 이미 환경에 설정된 값(CI, 컨테이너)을
    .env 파일이 덮어쓰지 않게 한다.
    """
    path = Path(env_file) if env_file else PROJECT_ROOT / ".env"
    if path.exists():
        load_dotenv(path, override=override)

    kis_env = _env("KIS_ENV", "real").lower()
    if kis_env not in ("real", "paper"):
        raise ConfigError("KIS_ENV 는 real 또는 paper 여야 한다")

    if kis_env == "paper":
        app_key = _env("TEST_APP_KEY") or _env("APP_KEY")
        secret_key = _env("TEST_SECRET_KEY") or _env("SECRET_KEY")
        account_raw = _env("TEST_ACCOUNT_NUMBER") or _env("ACCOUNT_NUMBER")
        api_url = _env("API_URL_PAPER", "https://openapivts.koreainvestment.com:29443")
    else:
        app_key = _env("APP_KEY")
        secret_key = _env("SECRET_KEY")
        account_raw = _env("ACCOUNT_NUMBER")
        api_url = _env("API_URL", "https://openapi.koreainvestment.com:9443")

    if not app_key or not secret_key:
        raise ConfigError("APP_KEY / SECRET_KEY 가 비어 있다 (.env 를 확인할 것)")

    account_no, _, account_prod = account_raw.partition("-")
    if not account_no:
        raise ConfigError("ACCOUNT_NUMBER 가 비어 있다 (형식: 12345678-01)")

    allowlist = tuple(t.strip() for t in _env("TICKER_ALLOWLIST").split(",") if t.strip())

    return Settings(
        app_key=app_key,
        secret_key=secret_key,
        api_url=api_url,
        kis_env=kis_env,
        account_no=account_no,
        account_prod=account_prod or "01",
        hts_id=_env("LOGIN_ID"),
        rate_limit=_float("KIS_RATE_LIMIT", 8.0 if kis_env == "real" else 2.0),
        allow_orders=_bool("ALLOW_ORDERS", False),
        dry_run=_bool("DRY_RUN", True),
        risk=RiskLimits(
            max_order_amount=_int("MAX_ORDER_AMOUNT", 1_000_000),
            max_position_amount=_int("MAX_POSITION_AMOUNT", 3_000_000),
            max_daily_order_amount=_int("MAX_DAILY_ORDER_AMOUNT", 5_000_000),
            max_positions=_int("MAX_POSITIONS", 5),
            daily_loss_limit_pct=_float("DAILY_LOSS_LIMIT_PCT", -3.0),
            allow_market_order=_bool("ALLOW_MARKET_ORDER", False),
            ticker_allowlist=allowlist,
            trading_hours_only=_bool("TRADING_HOURS_ONLY", True),
        ),
        db=DBConfig(
            host=_env("DB_HOST"),
            port=_int("DB_PORT", 3306),
            user=_env("DB_USER"),
            password=_env("DB_PASSWORD"),
            database=_env("DB_NAME", "finance_db"),
        ),
        llm=_load_llm_config(),
        max_steps=_int("AGENT_MAX_STEPS", 24),
        log_level=_env("LOG_LEVEL", "INFO").upper(),
        stock_file_path=_env("STOCK_FILE_PATH"),
    )


def _load_llm_config() -> LLMConfig:
    """LLM 설정. 공급자에 따라 기본 모델이 다르다 — claude 기본값을 로컬 모델에
    그대로 쓰면 'claude-opus-5' 라는 이름으로 ollama 를 부르게 된다."""
    provider = _env("LLM_PROVIDER", "claude").lower()
    if provider == "ollama":
        # LLM_MODEL 이 명시돼 있으면 그쪽을 쓴다 — 단, **claude 계열 이름은 제외**한다.
        # 공급자만 ollama 로 바꾸고 LLM_MODEL 을 그대로 둔 .env 가 흔하고, 그러면
        # 로컬 서버에 "claude-opus-5" 를 달라고 요청해서 404 로 죽는다. 로컬 모델
        # 서버가 claude-* 를 서빙하는 경우는 없으므로 이 이름은 설정 실수로 본다.
        override = _env("LLM_MODEL")
        if override.lower().startswith("claude"):
            override = ""
        model = override or _env("OLLAMA_MODEL")
        if not model:
            raise ConfigError("LLM_PROVIDER=ollama 면 OLLAMA_MODEL 또는 LLM_MODEL 이 필요하다")
    else:
        model = _env("LLM_MODEL", "claude-opus-5")

    return LLMConfig(
        provider=provider,
        api_key=_env("ANTHROPIC_API_KEY"),
        model=model,
        effort=_env("LLM_EFFORT", "high").lower(),
        max_tokens=_int("LLM_MAX_TOKENS", 16_000),
        thinking_display=_env("LLM_THINKING_DISPLAY", "summarized").lower(),
        fallbacks=_env("LLM_FALLBACKS", "default"),
        base_url=_env("OLLAMA_URL").rstrip("/"),
        auth_token=_env("OLLAMA_API_KEY"),
        num_ctx=_int("OLLAMA_NUM_CTX", 32_768),
        temperature=_float("OLLAMA_TEMPERATURE", 0.3),
        timeout=_float("OLLAMA_TIMEOUT", 300.0),
    )


def redact(payload: dict) -> dict:
    """로그로 내보낼 dict 에서 비밀값을 지운다."""
    out: dict = {}
    for key, value in payload.items():
        low = key.lower()
        if low in _SENSITIVE or any(s in low for s in ("secret", "token", "password", "appkey")):
            out[key] = "***"
        elif low in ("cano", "account_no", "acnt_no"):
            out[key] = (str(value)[:4] + "****") if value else value
        else:
            out[key] = value
    return out
