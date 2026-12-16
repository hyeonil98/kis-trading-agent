from __future__ import annotations

import pytest

from agent.config import RiskLimits, load_settings, redact
from agent.errors import ConfigError

BASE_ENV = """\
APP_KEY=key-1234
SECRET_KEY=secret-5678
API_URL=https://openapi.koreainvestment.com:9443
KIS_ENV=real
ACCOUNT_NUMBER=12345678-01
LOGIN_ID=$1234567
ALLOW_ORDERS=false
DRY_RUN=true
DB_HOST=db.local
DB_USER=u
DB_PASSWORD=p
DB_NAME=finance_db
LLM_PROVIDER=mock
"""


def write_env(tmp_path, body: str):
    path = tmp_path / ".env"
    path.write_text(body, encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """.env 가 아니라 환경변수가 먼저 읽히므로, 테스트마다 비워 둔다."""
    for key in (
        "APP_KEY", "SECRET_KEY", "API_URL", "KIS_ENV", "ACCOUNT_NUMBER", "LOGIN_ID",
        "ALLOW_ORDERS", "DRY_RUN", "DB_HOST", "DB_USER", "DB_PASSWORD", "DB_NAME",
        "LLM_PROVIDER", "LLM_EFFORT", "MAX_ORDER_AMOUNT", "MAX_DAILY_ORDER_AMOUNT",
        "TICKER_ALLOWLIST", "KIS_RATE_LIMIT", "ANTHROPIC_API_KEY", "TRADING_HOURS_ONLY",
        "MAX_POSITIONS", "DAILY_LOSS_LIMIT_PCT", "ALLOW_MARKET_ORDER", "LLM_MAX_TOKENS",
        "MAX_POSITION_AMOUNT", "AGENT_MAX_STEPS", "LOG_LEVEL", "LLM_MODEL",
        "OLLAMA_URL", "OLLAMA_MODEL", "OLLAMA_API_KEY", "OLLAMA_NUM_CTX",
        "OLLAMA_TEMPERATURE", "OLLAMA_TIMEOUT",
    ):
        monkeypatch.delenv(key, raising=False)


def test_load_basic(tmp_path):
    settings = load_settings(write_env(tmp_path, BASE_ENV), override=True)
    assert settings.app_key == "key-1234"
    assert settings.account_no == "12345678"
    assert settings.account_prod == "01"
    assert settings.kis_env == "real"
    assert settings.env_dv == "real"
    assert settings.allow_orders is False
    assert settings.dry_run is True
    assert settings.orders_live is False
    assert settings.db.configured is True


def test_login_id_with_dollar_is_not_expanded(tmp_path):
    """LOGIN_ID=$1234567 처럼 $ 로 시작하는 값이 변수 치환으로 사라지면 안 된다."""
    settings = load_settings(write_env(tmp_path, BASE_ENV), override=True)
    assert settings.hts_id == "$1234567"


def test_secrets_not_in_repr(tmp_path):
    settings = load_settings(write_env(tmp_path, BASE_ENV), override=True)
    text = repr(settings)
    assert "secret-5678" not in text
    assert "key-1234" not in text
    assert "1234****-01" in text


def test_orders_live_requires_both_gates(tmp_path):
    body = BASE_ENV.replace("ALLOW_ORDERS=false", "ALLOW_ORDERS=true").replace(
        "DRY_RUN=true", "DRY_RUN=false"
    )
    settings = load_settings(write_env(tmp_path, body), override=True)
    assert settings.orders_live is True


def test_paper_env_uses_paper_url_and_keys(tmp_path):
    body = BASE_ENV.replace("KIS_ENV=real", "KIS_ENV=paper") + (
        "TEST_APP_KEY=pk\nTEST_SECRET_KEY=ps\nTEST_ACCOUNT_NUMBER=50000000-01\n"
    )
    settings = load_settings(write_env(tmp_path, body), override=True)
    assert settings.is_paper is True
    assert settings.app_key == "pk"
    assert settings.account_no == "50000000"
    assert "openapivts" in settings.api_url
    assert settings.env_dv == "demo"


def test_missing_keys_raise(tmp_path):
    with pytest.raises(ConfigError, match="APP_KEY"):
        load_settings(write_env(tmp_path, "KIS_ENV=real\nACCOUNT_NUMBER=1-01\n"), override=True)


def test_bad_boolean_raises(tmp_path):
    body = BASE_ENV.replace("ALLOW_ORDERS=false", "ALLOW_ORDERS=maybe")
    with pytest.raises(ConfigError, match="ALLOW_ORDERS"):
        load_settings(write_env(tmp_path, body), override=True)


def test_bad_integer_raises(tmp_path):
    body = BASE_ENV + "MAX_ORDER_AMOUNT=일백만\n"
    with pytest.raises(ConfigError, match="MAX_ORDER_AMOUNT"):
        load_settings(write_env(tmp_path, body), override=True)


def test_integer_accepts_separators(tmp_path):
    body = BASE_ENV + "MAX_ORDER_AMOUNT=1,500,000\n"
    settings = load_settings(write_env(tmp_path, body), override=True)
    assert settings.risk.max_order_amount == 1_500_000


def test_allowlist_parsed(tmp_path):
    body = BASE_ENV + "TICKER_ALLOWLIST= 005930, 000660 ,\n"
    settings = load_settings(write_env(tmp_path, body), override=True)
    assert settings.risk.ticker_allowlist == ("005930", "000660")


def test_order_amount_cannot_exceed_daily_limit():
    with pytest.raises(ConfigError, match="max_daily_order_amount"):
        RiskLimits(max_order_amount=10_000_000, max_daily_order_amount=1_000_000)


def test_positive_loss_limit_rejected():
    with pytest.raises(ConfigError, match="daily_loss_limit_pct"):
        RiskLimits(daily_loss_limit_pct=3.0)


def test_bad_effort_rejected(tmp_path):
    body = BASE_ENV + "LLM_EFFORT=turbo\n"
    with pytest.raises(ConfigError, match="LLM_EFFORT"):
        load_settings(write_env(tmp_path, body), override=True)


def test_redact_hides_secrets():
    out = redact(
        {
            "appkey": "abc",
            "appsecret": "def",
            "CANO": "12345678",
            "ORD_QTY": "10",
            "authorization": "Bearer x",
        }
    )
    assert out["appkey"] == "***"
    assert out["appsecret"] == "***"
    assert out["CANO"] == "1234****"
    assert out["ORD_QTY"] == "10"


# ── 공급자별 모델 선택 ──
# `.env` 에서 LLM_PROVIDER 만 ollama 로 바꾸고 LLM_MODEL=claude-* 를 그대로 둔 상태가
# 흔하다. 그러면 로컬 모델 서버에 claude-opus-5 를 달라고 요청해 404 로 죽는다.

OLLAMA_ENV = BASE_ENV.replace("LLM_PROVIDER=mock", "LLM_PROVIDER=ollama") + """OLLAMA_URL=http://localhost:11434
OLLAMA_MODEL=qwen4:35b-a3b-q4_K_M
"""


def test_ollama_ignores_leftover_claude_model(tmp_path):
    env = OLLAMA_ENV + "LLM_MODEL=claude-opus-5\n"
    settings = load_settings(write_env(tmp_path, env), override=True)
    assert settings.llm.provider == "ollama"
    assert settings.llm.model == "qwen4:35b-a3b-q4_K_M"


def test_ollama_honours_explicit_non_claude_model(tmp_path):
    """claude 계열이 아닌 LLM_MODEL 은 여전히 OLLAMA_MODEL 을 덮는다."""
    env = OLLAMA_ENV + "LLM_MODEL=llama3.3:70b\n"
    settings = load_settings(write_env(tmp_path, env), override=True)
    assert settings.llm.model == "llama3.3:70b"


def test_ollama_without_any_model_is_a_config_error(tmp_path):
    env = OLLAMA_ENV.replace("OLLAMA_MODEL=qwen4:35b-a3b-q4_K_M\n", "")
    with pytest.raises(ConfigError, match="OLLAMA_MODEL"):
        load_settings(write_env(tmp_path, env), override=True)


def test_claude_provider_keeps_llm_model(tmp_path):
    env = BASE_ENV.replace("LLM_PROVIDER=mock", "LLM_PROVIDER=claude") + "LLM_MODEL=claude-opus-5\n"
    settings = load_settings(write_env(tmp_path, env), override=True)
    assert settings.llm.model == "claude-opus-5"
