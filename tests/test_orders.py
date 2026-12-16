"""주문 경로 — 돈이 나가는 유일한 길이다. 관문이 전부 서 있는지 확인한다."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from agent.core.risk import RiskEngine
from agent.errors import OrderBlockedError, RiskRejectedError
from agent.kis.client import KISClient
from agent.kis.orders import TR_BUY, TR_SELL, OrderAPI, OrderRequest
from tests.conftest import ok


def make_api(settings, token_store, journal, *, allow_orders=False, dry_run=True, session=None):
    from tests.conftest import FakeSession

    live = replace(settings, allow_orders=allow_orders, dry_run=dry_run)
    client = KISClient(live, session=session or FakeSession([]), token_store=token_store)
    return OrderAPI(client, RiskEngine(live.risk), journal=journal), client


# ── OrderRequest ──


def test_request_rejects_unknown_order_type():
    with pytest.raises(ValueError, match="주문구분"):
        OrderRequest(side="BUY", ticker="005930", qty=1, order_type="99")


def test_request_normalizes_side_and_ticker():
    request = OrderRequest(side="buy", ticker=" 005930 ", qty=1, price=100)
    assert request.side == "BUY"
    assert request.ticker == "005930"


def test_market_request_uses_reference_price_for_risk():
    request = OrderRequest(
        side="BUY", ticker="005930", qty=1, price=0, order_type="01", reference_price=70_000
    )
    assert request.is_market is True
    assert request.risk_price == 70_000


def test_limit_request_uses_price_for_risk():
    request = OrderRequest(side="BUY", ticker="005930", qty=1, price=70_000)
    assert request.is_market is False
    assert request.risk_price == 70_000


# ── 1관문: 권한 ──


def test_blocked_when_orders_disabled(settings, token_store, journal, snapshot):
    api, client = make_api(settings, token_store, journal)
    request = OrderRequest(side="BUY", ticker="005930", qty=1, price=100_000, reason="테스트")
    with pytest.raises(OrderBlockedError, match="ALLOW_ORDERS"):
        api.place(request, snapshot)
    assert client._session.calls == []
    assert journal.events("order_blocked"), "차단도 기록돼야 한다"


def test_reason_is_required(settings, token_store, journal, snapshot):
    api, _ = make_api(settings, token_store, journal, allow_orders=True)
    request = OrderRequest(side="BUY", ticker="005930", qty=1, price=100_000, reason="  ")
    with pytest.raises(ValueError, match="근거"):
        api.place(request, snapshot)
    assert journal.events("order_rejected")[0]["rule"] == "reason"


# ── 2관문: 리스크 ──


def test_risk_rejection_is_journaled(settings, token_store, journal, snapshot):
    api, client = make_api(settings, token_store, journal, allow_orders=True)
    request = OrderRequest(
        side="BUY", ticker="005930", qty=100, price=100_000, reason="한도 초과 시험"
    )
    with pytest.raises(RiskRejectedError, match="max_order_amount"):
        api.place(request, snapshot)
    assert client._session.calls == []
    entry = journal.events("order_rejected")[0]
    assert entry["rule"] == "max_order_amount"
    assert entry["ticker"] == "005930"


def test_missing_snapshot_blocks_order(settings, token_store, journal):
    api, _ = make_api(settings, token_store, journal, allow_orders=True)
    request = OrderRequest(side="BUY", ticker="005930", qty=1, price=10_000, reason="스냅샷 없음")
    with pytest.raises(RiskRejectedError, match="snapshot"):
        api.place(request, None)


# ── 3관문: DRY_RUN ──


def test_dry_run_does_not_send(settings, token_store, journal, snapshot):
    api, client = make_api(settings, token_store, journal, allow_orders=True, dry_run=True)
    request = OrderRequest(side="BUY", ticker="005930", qty=5, price=100_000, reason="모의")
    result = api.place(request, snapshot)
    assert result["status"] == "DRY_RUN"
    assert result["order_no"] == ""
    assert client._session.calls == []
    assert journal.events("order_dry_run")


def test_dry_run_masks_account_in_journal(settings, token_store, journal, snapshot):
    api, _ = make_api(settings, token_store, journal, allow_orders=True, dry_run=True)
    api.place(
        OrderRequest(side="BUY", ticker="005930", qty=1, price=100_000, reason="마스킹"), snapshot
    )
    entry = journal.events("order_dry_run")[0]
    assert entry["request"]["CANO"].endswith("****")
    assert "12345678" not in json.dumps(entry, ensure_ascii=False)


# ── 실제 전송 ──


def test_live_buy_sends_expected_body(settings, token_store, journal, snapshot, fake_session_factory):
    session = fake_session_factory(
        [ok({"output": {"ODNO": "0000123456", "KRX_FWDG_ORD_ORGNO": "91252", "ORD_TMD": "100102"}})]
    )
    api, client = make_api(
        settings, token_store, journal, allow_orders=True, dry_run=False, session=session
    )
    request = OrderRequest(side="BUY", ticker="005930", qty=5, price=100_000, reason="실전 시험")
    result = api.place(request, snapshot)

    assert result["status"] == "SUBMITTED"
    assert result["order_no"] == "0000123456"
    assert result["branch_no"] == "91252"
    call = session.calls[0]
    assert call["headers"]["tr_id"] == TR_BUY
    body = json.loads(call["data"])
    assert body["PDNO"] == "005930"
    assert body["ORD_QTY"] == "5"
    assert body["ORD_UNPR"] == "100000"
    assert body["ORD_DVSN"] == "00"
    assert body["EXCG_ID_DVSN_CD"] == "KRX"
    assert "SLL_TYPE" not in body
    assert journal.events("order_submitted")


def test_live_sell_uses_sell_tr_and_type(
    settings, token_store, journal, snapshot, fake_session_factory
):
    session = fake_session_factory([ok({"output": {"ODNO": "999"}})])
    api, _ = make_api(
        settings, token_store, journal, allow_orders=True, dry_run=False, session=session
    )
    request = OrderRequest(side="SELL", ticker="005930", qty=5, price=100_000, reason="차익 실현")
    api.place(request, snapshot)
    call = session.calls[0]
    assert call["headers"]["tr_id"] == TR_SELL
    assert json.loads(call["data"])["SLL_TYPE"] == "01"


def test_market_order_sends_zero_price(
    settings, token_store, journal, snapshot, fake_session_factory
):
    permissive = replace(settings, risk=replace(settings.risk, allow_market_order=True))
    session = fake_session_factory([ok({"output": {"ODNO": "1"}})])
    api, _ = make_api(
        permissive, token_store, journal, allow_orders=True, dry_run=False, session=session
    )
    request = OrderRequest(
        side="BUY",
        ticker="005930",
        qty=1,
        price=0,
        order_type="01",
        reason="시장가",
        reference_price=100_000,
    )
    api.place(request, snapshot)
    assert json.loads(session.calls[0]["data"])["ORD_UNPR"] == "0"


# ── 취소·정정 ──


def test_cancel_blocked_without_permission(settings, token_store, journal):
    api, _ = make_api(settings, token_store, journal)
    with pytest.raises(OrderBlockedError):
        api.cancel(order_no="1", branch_no="91252", reason="취소")


def test_cancel_requires_branch_no(settings, token_store, journal):
    api, _ = make_api(settings, token_store, journal, allow_orders=True)
    with pytest.raises(ValueError, match="주문조직번호"):
        api.cancel(order_no="1", branch_no="", reason="취소")


def test_cancel_dry_run(settings, token_store, journal):
    api, client = make_api(settings, token_store, journal, allow_orders=True, dry_run=True)
    result = api.cancel(order_no="1", branch_no="91252", reason="미체결 정리")
    assert result["status"] == "DRY_RUN"
    assert client._session.calls == []


def test_cancel_live_sends_02(settings, token_store, journal, fake_session_factory):
    session = fake_session_factory([ok({"output": {"ODNO": "222"}})])
    api, _ = make_api(
        settings, token_store, journal, allow_orders=True, dry_run=False, session=session
    )
    journal.write("order_submitted", {"order_no": "0000000111"})  # 이 에이전트가 낸 주문
    api.cancel(order_no="111", branch_no="91252", reason="정리")
    body = json.loads(session.calls[0]["data"])
    assert body["RVSE_CNCL_DVSN_CD"] == "02"
    assert body["ORGN_ODNO"] == "111"
    assert body["QTY_ALL_ORD_YN"] == "Y"
    assert journal.events("order_cancelled")


def test_revise_requires_qty_and_price(settings, token_store, journal):
    api, _ = make_api(settings, token_store, journal, allow_orders=True)
    with pytest.raises(ValueError, match="정정"):
        api.revise(order_no="1", branch_no="91252", qty=0, price=0, reason="정정")


def test_revise_live_sends_01(settings, token_store, journal, fake_session_factory):
    session = fake_session_factory([ok({"output": {"ODNO": "333"}})])
    api, _ = make_api(
        settings, token_store, journal, allow_orders=True, dry_run=False, session=session
    )
    journal.write("order_submitted", {"order_no": "111"})
    api.revise(order_no="111", branch_no="91252", qty=3, price=99_000, reason="가격 조정")
    body = json.loads(session.calls[0]["data"])
    assert body["RVSE_CNCL_DVSN_CD"] == "01"
    assert body["ORD_QTY"] == "3"
    assert body["ORD_UNPR"] == "99000"
    assert body["QTY_ALL_ORD_YN"] == "N"


def test_cancel_refuses_orders_this_agent_did_not_place(
    settings, token_store, journal, fake_session_factory
):
    """같은 계좌의 다른 프로그램·수동 주문은 건드리지 않는다."""
    session = fake_session_factory([])
    api, _ = make_api(
        settings, token_store, journal, allow_orders=True, dry_run=False, session=session
    )
    journal.write("order_submitted", {"order_no": "0000000222"})
    with pytest.raises(OrderBlockedError, match="이 에이전트가 오늘 낸 주문만"):
        api.cancel(order_no="111", branch_no="91252", reason="정리")
    assert session.calls == []
    assert journal.events("order_rejected")[-1]["rule"] == "not_own_order"


def test_order_with_unknown_outcome_is_journaled_and_says_check_first(
    settings, token_store, journal, fake_session_factory, snapshot
):
    """타임아웃·5xx 는 접수됐을 수 있다 — 재전송 대신 주문 조회를 하라고 알려야 한다."""
    from agent.errors import KISHttpError
    from tests.conftest import FakeResponse

    session = fake_session_factory([FakeResponse({}, status_code=500)])
    api, _ = make_api(
        settings, token_store, journal, allow_orders=True, dry_run=False, session=session
    )
    request = OrderRequest(side="BUY", ticker="005930", qty=1, price=100_000, reason="테스트")
    with pytest.raises(KISHttpError, match="get_orders"):
        api.place(request, snapshot)
    assert len(session.calls) == 1  # POST 는 재시도하지 않는다
    assert journal.events("order_unknown")
