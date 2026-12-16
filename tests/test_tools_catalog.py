"""도구 카탈로그 배선 — 가짜 KIS·DB 위에서 실제 핸들러를 호출해 본다."""
from __future__ import annotations

from dataclasses import replace

import pytest

from agent.core.risk import RiskEngine
from agent.data.db import DatabaseError
from agent.data.repository import MarketRepository
from agent.errors import OrderBlockedError, ToolError
from agent.kis.account import AccountAPI
from agent.kis.client import KISClient
from agent.kis.orders import OrderAPI
from agent.kis.quotes import QuoteAPI
from agent.tools.catalog import build_registry
from agent.tools.context import SNAPSHOT_TTL_SEC, ToolContext
from tests.conftest import FakeSession, ok
from tests.test_repository import FakeDB

BALANCE_PAYLOAD = ok(
    {
        "output1": [
            {
                "pdno": "005930",
                "prdt_name": "삼성전자",
                "hldg_qty": "10",
                "ord_psbl_qty": "10",
                "pchs_avg_pric": "180000",
                "prpr": "187300",
                "evlu_amt": "1873000",
                "evlu_pfls_amt": "73000",
                "evlu_pfls_rt": "4.05",
            }
        ],
        "output2": [
            {
                "dnca_tot_amt": "2000000",
                "prvs_rcdl_excc_amt": "2000000",
                "tot_evlu_amt": "3873000",
                "asst_icdc_erng_rt": "0.5",
            }
        ],
    }
)
ORDERS_PAYLOAD = ok({"output1": []})


def make_ctx(settings, journal, *, responses=None, db=None):
    session = FakeSession(list(responses or []))
    from agent.kis.client import TokenStore

    store = TokenStore("real", base_dir=settings.project_root / "kis")
    store.save("tok", "2099-01-01 00:00:00")
    client = KISClient(settings, session=session, token_store=store)
    risk = RiskEngine(settings.risk)
    database = db if db is not None else FakeDB([], configured=False)
    ctx = ToolContext(
        settings=settings,
        quotes=QuoteAPI(client),
        account=AccountAPI(client),
        orders=OrderAPI(client, risk, journal=journal),
        repo=MarketRepository(database),
        risk=risk,
        journal=journal,
    )
    return ctx, build_registry(ctx), session


# ── 메타 ──


def test_registry_has_expected_tools(settings, journal):
    _, reg, _ = make_ctx(settings, journal)
    for name in (
        "get_price", "get_orderbook", "get_minute_chart", "get_investor_trend",
        "rank_volume", "rank_fluctuation", "rank_volume_power",
        "search_stock", "get_daily_chart", "get_indicators", "get_patterns",
        "screen_stocks", "get_strategy_performance",
        "get_balance", "get_buyable", "get_orders", "get_recent_executions",
        "check_order_risk", "place_order", "cancel_order",
        "get_market_status", "record_note",
    ):
        assert name in reg, name


def test_only_order_tools_are_mutating(settings, journal):
    _, reg, _ = make_ctx(settings, journal)
    mutating = {name for name in reg.names if reg.get(name).mutating}
    assert mutating == {"place_order", "cancel_order"}


def test_market_status_reports_gates(settings, journal):
    _, reg, _ = make_ctx(settings, journal)
    status, _ = reg.call("get_market_status", {})
    assert status["orders_enabled"] is False
    assert status["dry_run"] is True
    assert status["orders_live"] is False
    assert "12345678" not in str(status), "계좌번호 원문이 노출되면 안 된다"
    assert "단일주문_최대금액" in status["limits"]


def test_record_note_writes_journal(settings, journal):
    _, reg, _ = make_ctx(settings, journal)
    result, _ = reg.call(
        "record_note",
        {"topic": "005930 검토", "content": "224일선 돌파 확인", "tickers": "005930, 000660"},
    )
    assert result["recorded"] is True
    entry = journal.events("note")[0]
    assert entry["tickers"] == ["005930", "000660"]


# ── 시세 ──


def test_get_price_through_registry(settings, journal):
    _, reg, session = make_ctx(
        settings, journal, responses=[ok({"output": {"stck_prpr": "187300", "hts_kor_isnm": "삼성전자"}})]
    )
    price, _ = reg.call("get_price", {"ticker": "005930"})
    assert price["price"] == 187300
    assert session.calls[0]["params"]["FID_INPUT_ISCD"] == "005930"


def test_get_price_fills_name_from_db(settings, journal):
    db = FakeDB([[{"short_code": "005930", "korean_name": "삼성전자"}], []])
    _, reg, _ = make_ctx(
        settings,
        journal,
        responses=[ok({"output": {"stck_prpr": "186200"}})],
        db=db,
    )
    price, _ = reg.call("get_price", {"ticker": "005930"})
    assert price["name"] == "삼성전자"


def test_get_price_without_db_keeps_empty_name(settings, journal):
    _, reg, _ = make_ctx(settings, journal, responses=[ok({"output": {"stck_prpr": "186200"}})])
    price, _ = reg.call("get_price", {"ticker": "005930"})
    assert price["name"] == ""
    assert price["price"] == 186200


def test_get_price_requires_ticker(settings, journal):
    _, reg, _ = make_ctx(settings, journal)
    with pytest.raises(ToolError, match="필수 인자 누락"):
        reg.call("get_price", {})


def test_rank_volume_maps_market_and_sort(settings, journal):
    _, reg, session = make_ctx(settings, journal, responses=[ok({"output": []})])
    reg.call("rank_volume", {"market": "KOSDAQ", "sort": "value", "limit": 5})
    params = session.calls[0]["params"]
    assert params["FID_INPUT_ISCD"] == "1001"
    assert params["FID_BLNG_CLS_CODE"] == "3"


def test_rank_fluctuation_rejects_bad_market(settings, journal):
    _, reg, _ = make_ctx(settings, journal)
    with pytest.raises(ToolError, match="허용되지 않는다"):
        reg.call("rank_fluctuation", {"market": "NASDAQ"})


# ── DB 도구 ──


def test_db_tools_fail_clearly_without_db(settings, journal):
    _, reg, _ = make_ctx(settings, journal)
    with pytest.raises(DatabaseError, match="finance_db"):
        reg.call("search_stock", {"keyword": "삼성"})


def test_get_daily_chart_prefers_db(settings, journal):
    rows = [
        {"stck_bsop_date": "2026-12-08", "stck_oprc": 1, "stck_hgpr": 1, "stck_lwpr": 1,
         "stck_clpr": 187300, "acml_vol": 1, "acml_tr_pbmn": 1},
        {"stck_bsop_date": "2026-12-07", "stck_oprc": 1, "stck_hgpr": 1, "stck_lwpr": 1,
         "stck_clpr": 186100, "acml_vol": 1, "acml_tr_pbmn": 1},
    ]
    _, reg, session = make_ctx(settings, journal, db=FakeDB([rows]))
    chart, _ = reg.call("get_daily_chart", {"ticker": "005930", "days": 2})
    assert chart["source"] == "finance_db"
    assert session.calls == [], "DB 에 있으면 KIS 를 부르지 않는다"


def test_get_daily_chart_falls_back_to_kis(settings, journal):
    _, reg, session = make_ctx(
        settings,
        journal,
        responses=[ok({"output1": {"hts_kor_isnm": "신규주"}, "output2": []})],
        db=FakeDB([[]]),
    )
    chart, _ = reg.call("get_daily_chart", {"ticker": "999999"})
    assert chart["ticker"] == "999999"
    assert len(session.calls) == 1


def test_get_indicators_missing_row_is_explicit(settings, journal):
    _, reg, _ = make_ctx(settings, journal, db=FakeDB([[]]))
    with pytest.raises(ToolError, match="기술적 지표가 DB 에 없다"):
        reg.call("get_indicators", {"ticker": "999999"})


# ── 계좌·리스크 ──


def test_check_order_risk_reports_rejection_reason(settings, journal):
    _, reg, _ = make_ctx(settings, journal, responses=[BALANCE_PAYLOAD, ORDERS_PAYLOAD])
    result, _ = reg.call(
        "check_order_risk",
        {"side": "BUY", "ticker": "005930", "qty": 100, "price": 187300},
    )
    assert result["approved"] is False
    assert result["rule"] == "max_order_amount"
    assert result["notional_amount"] == 18_730_000
    assert result["snapshot_available"] is True


def test_check_order_risk_approves_small_order(settings, journal):
    _, reg, _ = make_ctx(settings, journal, responses=[BALANCE_PAYLOAD, ORDERS_PAYLOAD])
    result, _ = reg.call(
        "check_order_risk", {"side": "BUY", "ticker": "005930", "qty": 1, "price": 187300}
    )
    assert result["approved"] is True, result["detail"]


def test_snapshot_is_cached_between_calls(settings, journal):
    ctx, reg, session = make_ctx(
        settings, journal, responses=[BALANCE_PAYLOAD, ORDERS_PAYLOAD]
    )
    reg.call("check_order_risk", {"side": "BUY", "ticker": "005930", "qty": 1, "price": 100})
    reg.call("check_order_risk", {"side": "BUY", "ticker": "005930", "qty": 2, "price": 100})
    assert len(session.calls) == 2, "TTL 안에서는 잔고를 다시 긁지 않는다"
    assert SNAPSHOT_TTL_SEC > 0


def test_get_balance_invalidates_snapshot(settings, journal):
    ctx, reg, _ = make_ctx(
        settings, journal, responses=[BALANCE_PAYLOAD, ORDERS_PAYLOAD, BALANCE_PAYLOAD]
    )
    reg.call("check_order_risk", {"side": "BUY", "ticker": "005930", "qty": 1, "price": 100})
    assert ctx._snapshot is not None
    reg.call("get_balance", {})
    assert ctx._snapshot is None


def test_snapshot_failure_is_reported_not_swallowed(settings, journal):
    """잔고 조회가 실패하면 한도 검사를 '통과'시키지 않는다."""
    from tests.conftest import FakeResponse

    _, reg, _ = make_ctx(settings, journal, responses=[FakeResponse("boom", 500)])
    result, _ = reg.call(
        "check_order_risk", {"side": "BUY", "ticker": "005930", "qty": 1, "price": 100}
    )
    assert result["snapshot_available"] is False
    assert result["approved"] is False
    assert result["rule"] == "snapshot"
    assert journal.events("snapshot_failed")


# ── 주문 ──


def test_place_order_blocked_by_default(settings, journal):
    _, reg, session = make_ctx(settings, journal, responses=[BALANCE_PAYLOAD, ORDERS_PAYLOAD])
    with pytest.raises(OrderBlockedError, match="ALLOW_ORDERS"):
        reg.call(
            "place_order",
            {"side": "BUY", "ticker": "005930", "qty": 1, "price": 187300, "reason": "시험"},
        )
    assert all("order-cash" not in call["url"] for call in session.calls)


def test_place_order_requires_reason(settings, journal):
    _, reg, _ = make_ctx(settings, journal)
    with pytest.raises(ToolError, match="필수 인자 누락"):
        reg.call("place_order", {"side": "BUY", "ticker": "005930", "qty": 1})


def test_place_order_dry_run_path(settings, journal):
    permissive = replace(settings, allow_orders=True, dry_run=True)
    _, reg, session = make_ctx(permissive, journal, responses=[BALANCE_PAYLOAD, ORDERS_PAYLOAD])
    result, _ = reg.call(
        "place_order",
        {"side": "BUY", "ticker": "005930", "qty": 1, "price": 187300, "reason": "모의 검증"},
    )
    assert result["status"] == "DRY_RUN"
    assert all("order-cash" not in call["url"] for call in session.calls)


def test_place_order_rejects_bad_order_type(settings, journal):
    _, reg, _ = make_ctx(settings, journal)
    with pytest.raises(ToolError, match="허용되지 않는다"):
        reg.call(
            "place_order",
            {"side": "BUY", "ticker": "005930", "qty": 1, "reason": "x", "order_type": "99"},
        )


def test_cancel_order_blocked_by_default(settings, journal):
    _, reg, _ = make_ctx(settings, journal)
    with pytest.raises(OrderBlockedError):
        reg.call(
            "cancel_order", {"order_no": "123", "branch_no": "91252", "reason": "정리"}
        )


PRICE_PAYLOAD = ok({"output": {"stck_prpr": "187300", "stck_mxpr": "243400"}})


def test_market_order_amount_uses_server_upper_limit_not_model_price(settings, journal):
    """모델이 가격 1원을 넘겨도 한도 검사는 서버가 조회한 상한가로 한다."""
    from agent.errors import RiskRejectedError

    live = replace(
        settings, allow_orders=True, dry_run=True,
        risk=replace(settings.risk, allow_market_order=True),
    )
    _, reg, _ = make_ctx(live, journal, responses=[PRICE_PAYLOAD, BALANCE_PAYLOAD, ORDERS_PAYLOAD])
    with pytest.raises(RiskRejectedError, match="단일 매수 한도"):
        reg.call(
            "place_order",
            {"side": "BUY", "ticker": "005930", "qty": 5, "order_type": "01",
             "price": 1, "reason": "시장가 검증"},
        )


def test_check_order_risk_market_uses_server_upper_limit(settings, journal):
    limits = replace(settings.risk, allow_market_order=True)
    _, reg, _ = make_ctx(
        replace(settings, risk=limits), journal,
        responses=[PRICE_PAYLOAD, BALANCE_PAYLOAD, ORDERS_PAYLOAD],
    )
    result, _ = reg.call(
        "check_order_risk",
        {"side": "BUY", "ticker": "005930", "qty": 5, "price": 1, "order_type": "01"},
    )
    assert not result["approved"]
    assert result["notional_amount"] == 5 * 243400
