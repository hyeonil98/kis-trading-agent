"""공용 픽스처 — 네트워크·DB 없이 돌아야 한다."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.config import DBConfig, LLMConfig, RiskLimits, Settings  # noqa: E402
from agent.core.journal import Journal  # noqa: E402
from agent.core.risk import AccountSnapshot, RiskEngine  # noqa: E402
from agent.kis.client import KISClient, TokenStore  # noqa: E402


@pytest.fixture
def risk_limits() -> RiskLimits:
    return RiskLimits(
        max_order_amount=1_000_000,
        max_position_amount=3_000_000,
        max_daily_order_amount=5_000_000,
        max_positions=3,
        daily_loss_limit_pct=-3.0,
        allow_market_order=False,
        ticker_allowlist=(),
        trading_hours_only=False,  # 테스트는 시간에 의존하지 않는다
    )


@pytest.fixture
def settings(tmp_path, risk_limits) -> Settings:
    return Settings(
        app_key="A" * 36,
        secret_key="S" * 180,
        api_url="https://openapi.koreainvestment.com:9443",
        kis_env="real",
        account_no="12345678",
        account_prod="01",
        hts_id="tester",
        rate_limit=1000.0,  # 테스트에서 기다리지 않게
        allow_orders=False,
        dry_run=True,
        risk=risk_limits,
        db=DBConfig(),
        llm=LLMConfig(provider="mock"),
        max_steps=6,
        log_level="WARNING",
        stock_file_path="",
        project_root=tmp_path,
    )


@pytest.fixture
def journal(tmp_path) -> Journal:
    return Journal(tmp_path / "logs", run_id="test-run")


@pytest.fixture
def engine(risk_limits) -> RiskEngine:
    return RiskEngine(risk_limits)


@pytest.fixture
def snapshot() -> AccountSnapshot:
    return AccountSnapshot(
        orderable_cash=2_000_000,
        holdings=[
            {
                "ticker": "005930",
                "name": "삼성전자",
                "qty": 10,
                "orderable_qty": 10,
                "eval_amount": 1_800_000,
            }
        ],
        today_buy_amount=0,
        today_pnl_pct=0.0,
    )


class FakeResponse:
    def __init__(self, payload, status_code: int = 200, headers: dict | None = None):
        self._payload = payload
        self.status_code = status_code
        self.headers = headers or {}
        self.text = payload if isinstance(payload, str) else json.dumps(payload)

    def json(self):
        if isinstance(self._payload, str):
            raise ValueError("not json")
        return self._payload


class FakeSession:
    """requests.Session 대역. 호출 기록을 남기고 미리 정한 응답을 돌려준다."""

    def __init__(self, responses: list[FakeResponse] | None = None):
        self.responses = list(responses or [])
        self.calls: list[dict] = []

    def _next(self, method: str, url: str, **kwargs) -> FakeResponse:
        self.calls.append({"method": method, "url": url, **kwargs})
        if not self.responses:
            raise AssertionError(f"준비된 응답이 없다: {method} {url}")
        return self.responses.pop(0)

    def get(self, url, **kwargs):
        return self._next("GET", url, **kwargs)

    def post(self, url, **kwargs):
        return self._next("POST", url, **kwargs)

    def close(self):
        pass


@pytest.fixture
def fake_session_factory():
    return lambda responses=None: FakeSession(responses)


@pytest.fixture
def token_store(tmp_path) -> TokenStore:
    store = TokenStore("real", base_dir=tmp_path / "kis")
    store.save("test-token", "2099-01-01 00:00:00")
    return store


@pytest.fixture
def client(settings, token_store, fake_session_factory) -> KISClient:
    return KISClient(settings, session=fake_session_factory([]), token_store=token_store)


def ok(payload: dict, headers: dict | None = None) -> FakeResponse:
    """rt_cd=0 응답 하나."""
    body = {"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "정상처리 되었습니다.", **payload}
    return FakeResponse(body, headers=headers)
