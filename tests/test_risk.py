"""리스크 엔진 — 통과시키면 안 되는 것을 통과시키지 않는지 본다."""
from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime

import pytest

from agent.config import RiskLimits
from agent.core.risk import (
    MARKET_HOLIDAYS,
    AccountSnapshot,
    RiskEngine,
    is_market_open,
    is_trading_day,
)
from agent.errors import RiskRejectedError


def check(engine, **kwargs):
    base = {
        "side": "BUY",
        "ticker": "005930",
        "qty": 1,
        "price": 100_000,
        "order_type": "00",
        "snapshot": None,
    }
    base.update(kwargs)
    return engine.check(**base)


def test_buy_within_limits_approved(engine, snapshot):
    decision = check(engine, qty=5, price=100_000, snapshot=snapshot)
    assert decision.approved, decision.detail


def test_rejects_unknown_side(engine, snapshot):
    assert not check(engine, side="HOLD", snapshot=snapshot).approved


def test_rejects_zero_qty(engine, snapshot):
    decision = check(engine, qty=0, snapshot=snapshot)
    assert not decision.approved
    assert decision.rule == "qty"


def test_rejects_zero_price_limit_order(engine, snapshot):
    decision = check(engine, price=0, snapshot=snapshot)
    assert not decision.approved
    assert decision.rule == "price"


def test_market_order_blocked_by_default(engine, snapshot):
    decision = check(engine, order_type="01", snapshot=snapshot)
    assert not decision.approved
    assert decision.rule == "market_order"


def test_market_order_allowed_needs_reference_price(risk_limits, snapshot):
    engine = RiskEngine(replace(risk_limits, allow_market_order=True))
    decision = check(engine, order_type="01", price=0, snapshot=snapshot)
    assert not decision.approved
    assert decision.rule == "market_order_price"

    ok = check(engine, order_type="01", price=100_000, qty=5, snapshot=snapshot)
    assert ok.approved
    assert any("시장가" in w for w in ok.warnings)


def test_allowlist_blocks_other_tickers(risk_limits, snapshot):
    engine = RiskEngine(replace(risk_limits, ticker_allowlist=("000660",)))
    decision = check(engine, ticker="005930", snapshot=snapshot)
    assert not decision.approved
    assert decision.rule == "allowlist"


def test_single_order_amount_limit(engine, snapshot):
    decision = check(engine, qty=11, price=100_000, snapshot=snapshot)  # 1.1백만
    assert not decision.approved
    assert decision.rule == "max_order_amount"


def test_missing_snapshot_is_rejected_not_ignored(engine):
    """잔고를 모르면 '무제한'이 아니라 '검사 불가'다."""
    decision = check(engine, qty=1, price=100_000, snapshot=None)
    assert not decision.approved
    assert decision.rule == "snapshot"


def test_daily_cumulative_limit(engine, snapshot):
    snapshot.today_buy_amount = 4_800_000
    decision = check(engine, qty=5, price=100_000, snapshot=snapshot)
    assert not decision.approved
    assert decision.rule == "max_daily_order_amount"


def test_cash_limit(engine, snapshot):
    snapshot.orderable_cash = 100_000
    decision = check(engine, qty=5, price=100_000, snapshot=snapshot)
    assert not decision.approved
    assert decision.rule == "cash"


def test_position_amount_limit(engine, snapshot):
    snapshot.holdings[0]["eval_amount"] = 2_900_000
    decision = check(engine, qty=5, price=100_000, snapshot=snapshot)
    assert not decision.approved
    assert decision.rule == "max_position_amount"


def test_max_positions_blocks_new_ticker(engine, snapshot):
    snapshot.holdings = [
        {"ticker": code, "qty": 1, "eval_amount": 10_000}
        for code in ("005930", "000660", "035420")
    ]
    new_ticker = check(engine, ticker="207940", qty=1, price=100_000, snapshot=snapshot)
    assert not new_ticker.approved
    assert new_ticker.rule == "max_positions"

    # 이미 보유한 종목은 추가 매수가 가능하다
    existing = check(engine, ticker="005930", qty=1, price=100_000, snapshot=snapshot)
    assert existing.approved


def test_daily_loss_limit_blocks_buys_only(engine, snapshot):
    snapshot.today_pnl_pct = -3.5
    buy = check(engine, qty=1, price=100_000, snapshot=snapshot)
    assert not buy.approved
    assert buy.rule == "daily_loss_limit"

    sell = check(engine, side="SELL", qty=1, price=100_000, snapshot=snapshot)
    assert sell.approved, "손실 한도에서도 손절 매도는 막지 않는다"


def test_sell_requires_position(engine, snapshot):
    decision = check(engine, side="SELL", ticker="000660", qty=1, snapshot=snapshot)
    assert not decision.approved
    assert decision.rule == "no_position"


def test_sell_qty_cannot_exceed_orderable(engine, snapshot):
    # 금액 한도(100만원)보다 작게 잡아야 수량 규칙에서 걸린다
    decision = check(engine, side="SELL", qty=11, price=50_000, snapshot=snapshot)
    assert not decision.approved
    assert decision.rule == "sell_qty"


def test_amount_limits_do_not_block_protective_sells(engine, snapshot):
    """금액 한도는 신규 노출(매수)에만 걸린다. 손절을 한도로 막으면 더 위험하다."""
    snapshot.holdings[0]["qty"] = 100
    snapshot.holdings[0]["orderable_qty"] = 100
    snapshot.today_buy_amount = 4_900_000  # 일일 한도에 거의 닿은 상태

    big_sell = check(engine, side="SELL", qty=100, price=100_000, snapshot=snapshot)
    assert big_sell.approved, big_sell.detail

    big_buy = check(engine, side="BUY", qty=100, price=100_000, snapshot=snapshot)
    assert not big_buy.approved


def test_sell_still_bounded_by_holdings(engine, snapshot):
    """매도 금액 한도를 뺐어도 보유 수량이 상한을 만든다."""
    decision = check(engine, side="SELL", qty=1_000, price=100_000, snapshot=snapshot)
    assert not decision.approved
    assert decision.rule == "sell_qty"


def test_sell_respects_allowlist_and_hours(risk_limits, snapshot):
    engine = RiskEngine(
        replace(risk_limits, ticker_allowlist=("000660",), trading_hours_only=True)
    )
    blocked = check(engine, side="SELL", ticker="005930", qty=1, price=1_000, snapshot=snapshot)
    assert not blocked.approved
    assert blocked.rule == "allowlist"


def test_stale_snapshot_warns(engine, snapshot):
    snapshot.fetched_at = datetime(2020, 1, 1, 9, 0, 0)
    decision = check(engine, qty=1, price=100_000, snapshot=snapshot)
    assert decision.approved
    assert any("스냅샷" in w for w in decision.warnings)


def test_trading_hours_enforced(risk_limits, snapshot):
    engine = RiskEngine(replace(risk_limits, trading_hours_only=True))
    weekday_open = datetime(2026, 12, 9, 10, 0)
    weekday_closed = datetime(2026, 12, 9, 18, 0)
    weekend = datetime(2026, 12, 12, 10, 0)  # 토요일

    assert check(engine, qty=1, price=100_000, snapshot=snapshot, now=weekday_open).approved
    off_hours = check(engine, qty=1, price=100_000, snapshot=snapshot, now=weekday_closed)
    assert not off_hours.approved
    assert off_hours.rule == "trading_hours"
    off_day = check(engine, qty=1, price=100_000, snapshot=snapshot, now=weekend)
    assert not off_day.approved
    assert off_day.rule == "trading_day"


def test_holiday_is_not_a_trading_day():
    holiday = next(iter(sorted(MARKET_HOLIDAYS)))
    assert not is_trading_day(holiday)
    assert not is_market_open(datetime.combine(holiday, datetime.min.time().replace(hour=10)))


def test_trading_day_weekday():
    assert is_trading_day(date(2026, 12, 9))  # 수요일, 휴장일 아님
    assert not is_trading_day(date(2026, 12, 13))  # 일요일


def test_raise_if_rejected():
    engine = RiskEngine(RiskLimits(trading_hours_only=False))
    decision = engine.check(
        side="BUY", ticker="", qty=1, price=1, order_type="00", snapshot=None
    )
    with pytest.raises(RiskRejectedError, match="ticker"):
        decision.raise_if_rejected()


def test_snapshot_position_lookup():
    snap = AccountSnapshot(orderable_cash=0, holdings=[{"ticker": "005930", "qty": 3}])
    assert snap.position("005930")["qty"] == 3
    assert snap.position("000660") is None
    assert snap.position_count == 1


def test_describe_lists_limits(engine):
    described = engine.describe()
    assert "단일주문_최대금액" in described
    assert described["최대_보유종목수"] == 3


@pytest.mark.parametrize("order_type", ["03", "04", "05", "06"])
def test_price_not_chosen_by_orderer_counts_as_market(engine, snapshot, order_type):
    """최유리·최우선 지정가와 시간외 종가는 단가를 보내지 않는다 — price 1원으로 한도를 피하지 못한다."""
    decision = check(engine, order_type=order_type, price=1, qty=5000, snapshot=snapshot)
    assert not decision.approved
    assert decision.rule == "market_order"


def test_sell_with_zero_orderable_qty_is_rejected(engine, snapshot):
    """주문가능 0 은 '정보 없음'이 아니라 '이미 매도 주문에 묶임'이다."""
    snapshot.holdings[0]["orderable_qty"] = 0
    ticker = snapshot.holdings[0]["ticker"]
    decision = check(engine, side="SELL", ticker=ticker, qty=1, snapshot=snapshot)
    assert not decision.approved
    assert decision.rule == "sell_qty"
