"""리스크 엔진 — 주문이 전송되기 전 마지막 관문.

설계 원칙
  · **LLM 의 판단을 신뢰하지 않는다.** 모델이 아무리 확신해도 한도를 넘으면 거부한다.
    한도는 코드에서 검사하고, 프롬프트에는 참고용으로만 적는다. 프롬프트로만 막은
    한도는 한도가 아니다.
  · **거부 이유를 문자열로 돌려준다.** 모델이 그 이유를 보고 수량을 줄여 재시도할 수
    있어야 한다. 그래서 RiskRejectedError 는 rule/detail 을 따로 들고 있다.
  · **모르는 값은 통과시키지 않는다.** 잔고 조회가 실패했으면 '현금 무제한'이 아니라
    검사 불가로 보고 거부한다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time

from agent.config import RiskLimits
from agent.errors import RiskRejectedError
from agent.timeutil import now_kst

# 정규장 09:00~15:30. 15:20~15:30 은 종가 단일가 구간이라 지정가만 유효하다.
MARKET_OPEN = time(9, 0)
MARKET_CLOSE = time(15, 30)
CLOSING_AUCTION_START = time(15, 20)

#: 체결가를 주문자가 정하지 않는 주문구분 (ORD_DVSN) — 단가를 0 으로 보낸다.
#:   01 시장가 · 13 IOC시장가 · 14 FOK시장가
#:   03 최유리지정가 · 04 최우선지정가 (이름은 '지정가'지만 호가창 가격에 체결된다)
#:   05 장전 시간외 (전일 종가) · 06 장후 시간외 (당일 종가)
#: 이들을 지정가로 보면 모델이 적은 price(예: 1원)로 금액 한도를 검사하게 된다.
#: 리스크 엔진과 주문 모듈이 **같은 집합**을 봐야 한다.
MARKET_ORDER_TYPES = frozenset({"01", "03", "04", "05", "06", "13", "14"})

#: 국내 증시 휴장일(연도별로 갱신해야 한다). 주말은 코드로 따로 판단한다.
#: 비워 두면 주말만 막는다 — 휴장일에 주문을 내도 KIS 가 거부하므로 치명적이지는 않지만,
#: 에이전트가 헛돌지 않게 알고 있는 날짜는 채워 두는 게 좋다.
MARKET_HOLIDAYS: frozenset[date] = frozenset(
    {
        date(2026, 1, 1),
        date(2026, 2, 16),
        date(2026, 2, 17),
        date(2026, 2, 18),
        date(2026, 3, 1),
        date(2026, 5, 1),
        date(2026, 5, 5),
        date(2026, 5, 24),
        date(2026, 6, 6),
        date(2026, 8, 15),
        date(2026, 9, 24),
        date(2026, 9, 25),
        date(2026, 9, 26),
        date(2026, 10, 3),
        date(2026, 10, 9),
        date(2026, 12, 25),
        date(2026, 12, 31),  # 연말 폐장
    }
)


def is_trading_day(when: date) -> bool:
    return when.weekday() < 5 and when not in MARKET_HOLIDAYS


def is_market_open(when: datetime) -> bool:
    return is_trading_day(when.date()) and MARKET_OPEN <= when.time() <= MARKET_CLOSE


@dataclass
class AccountSnapshot:
    """리스크 판단에 필요한 계좌 상태. 주문 직전에 새로 조회해서 채운다."""

    orderable_cash: int
    holdings: list[dict] = field(default_factory=list)
    #: 당일 **매수** 주문금액 누적(원). 매도는 일일 한도 대상이 아니므로 포함하지 않는다.
    today_buy_amount: int = 0
    today_pnl_pct: float = 0.0
    fetched_at: datetime = field(default_factory=now_kst)

    def position(self, ticker: str) -> dict | None:
        for holding in self.holdings:
            if holding.get("ticker") == ticker:
                return holding
        return None

    @property
    def position_count(self) -> int:
        return sum(1 for h in self.holdings if h.get("qty", 0) > 0)


@dataclass
class RiskDecision:
    approved: bool
    rule: str = ""
    detail: str = ""
    warnings: list[str] = field(default_factory=list)

    def raise_if_rejected(self) -> None:
        if not self.approved:
            raise RiskRejectedError(self.rule, self.detail)


class RiskEngine:
    def __init__(self, limits: RiskLimits):
        self.limits = limits

    def check(
        self,
        *,
        side: str,
        ticker: str,
        qty: int,
        price: int,
        order_type: str,
        snapshot: AccountSnapshot | None,
        now: datetime | None = None,
    ) -> RiskDecision:
        """주문 1건을 검사한다. side 는 BUY 또는 SELL."""
        now = now or now_kst()
        side = side.upper()
        warnings: list[str] = []
        limits = self.limits

        if side not in ("BUY", "SELL"):
            return RiskDecision(False, "side", f"side 는 BUY/SELL 이어야 한다 (받은 값: {side})")

        # ── 종목·수량·가격의 형식 ──
        if not ticker or not ticker.strip():
            return RiskDecision(False, "ticker", "종목코드가 비어 있다")
        if qty <= 0:
            return RiskDecision(False, "qty", f"주문수량이 0 이하다 ({qty})")
        is_market = order_type in MARKET_ORDER_TYPES
        if is_market and not limits.allow_market_order:
            return RiskDecision(
                False, "market_order", "시장가 주문은 비활성 상태다 (ALLOW_MARKET_ORDER=false)"
            )
        if not is_market and price <= 0:
            return RiskDecision(False, "price", f"지정가 주문인데 가격이 0 이하다 ({price})")

        # ── 종목 허용목록 ──
        if limits.ticker_allowlist and ticker not in limits.ticker_allowlist:
            return RiskDecision(
                False,
                "allowlist",
                f"{ticker} 는 TICKER_ALLOWLIST 에 없다 (허용: {', '.join(limits.ticker_allowlist)})",
            )

        # ── 장 시간 ──
        if limits.trading_hours_only:
            if not is_trading_day(now.date()):
                return RiskDecision(
                    False, "trading_day", f"{now:%Y-%m-%d} 은 휴장일이다 (주말 또는 공휴일)"
                )
            if not (MARKET_OPEN <= now.time() <= MARKET_CLOSE):
                # 초까지 적는다 — 경계(15:30:0x)에서 거부될 때 "15:30 은 15:30 밖이다"
                # 처럼 읽히면 설정을 의심하게 된다.
                return RiskDecision(
                    False,
                    "trading_hours",
                    f"{now:%H:%M:%S} 은 정규장({MARKET_OPEN:%H:%M}~{MARKET_CLOSE:%H:%M}) 밖이다",
                )
            if is_market and now.time() >= CLOSING_AUCTION_START:
                warnings.append("종가 단일가 구간(15:20~)에서는 시장가가 의도대로 체결되지 않는다")

        # ── 금액 한도 ──
        if is_market:
            # 시장가는 체결가를 모른다. 상한가를 알 수 없으니 현재가 기준 추정이 필요한데,
            # 추정 없이 금액 한도를 통과시키면 한도가 무의미해진다. 호출자가 price 에
            # 참고가(현재가)를 넣어 주면 그 값으로 검사한다.
            if price <= 0:
                return RiskDecision(
                    False,
                    "market_order_price",
                    "시장가 주문도 금액 한도 검사를 위해 참고가(현재가)가 필요하다",
                )
            warnings.append(f"시장가 주문 — 참고가 {price:,}원 기준으로 한도를 검사했다")

        notional = qty * price

        if snapshot is None:
            return RiskDecision(
                False,
                "snapshot",
                "계좌 상태를 조회하지 못해 한도를 검사할 수 없다 (잔고 조회 실패)",
            )

        position = snapshot.position(ticker)

        if side == "BUY":
            # 금액 한도는 **신규 노출을 늘리는 주문(매수)에만** 적용한다.
            # 매도에 같은 한도를 걸면 손절·청산이 한도에 막히는데, 그건 한도가 막으려는
            # 위험보다 큰 위험이다. 매도는 보유 수량으로 상한이 자연히 정해진다.
            if notional > limits.max_order_amount:
                return RiskDecision(
                    False,
                    "max_order_amount",
                    f"주문금액 {notional:,}원 > 단일 매수 한도 {limits.max_order_amount:,}원",
                )
            if snapshot.today_buy_amount + notional > limits.max_daily_order_amount:
                return RiskDecision(
                    False,
                    "max_daily_order_amount",
                    f"당일 누적 매수 {snapshot.today_buy_amount:,}원 + 이번 {notional:,}원 "
                    f"> 일일 한도 {limits.max_daily_order_amount:,}원",
                )
            if notional > snapshot.orderable_cash:
                return RiskDecision(
                    False,
                    "cash",
                    f"주문금액 {notional:,}원 > 주문가능현금 {snapshot.orderable_cash:,}원",
                )
            held_value = int(position.get("eval_amount", 0)) if position else 0
            if held_value + notional > limits.max_position_amount:
                return RiskDecision(
                    False,
                    "max_position_amount",
                    f"{ticker} 보유 {held_value:,}원 + 신규 {notional:,}원 "
                    f"> 종목당 한도 {limits.max_position_amount:,}원",
                )
            if position is None and snapshot.position_count >= limits.max_positions:
                return RiskDecision(
                    False,
                    "max_positions",
                    f"보유 종목 {snapshot.position_count}개로 한도({limits.max_positions})에 도달 — "
                    f"신규 종목을 담을 수 없다",
                )
            if snapshot.today_pnl_pct <= limits.daily_loss_limit_pct:
                return RiskDecision(
                    False,
                    "daily_loss_limit",
                    f"당일 손익 {snapshot.today_pnl_pct:.2f}% ≤ 손실 한도 "
                    f"{limits.daily_loss_limit_pct:.2f}% — 신규 매수를 막는다",
                )
        else:  # SELL
            if position is None:
                return RiskDecision(False, "no_position", f"{ticker} 보유 수량이 없다")
            # 주문가능수량 0 은 '없음'이 아니라 '이미 매도 주문에 묶임'이다 — 보유수량으로 바꾸지 않는다.
            raw = position.get("orderable_qty")
            orderable = int(raw if raw is not None else position.get("qty") or 0)
            if qty > orderable:
                return RiskDecision(
                    False,
                    "sell_qty",
                    f"매도수량 {qty} > 주문가능수량 {orderable} ({ticker})",
                )

        # ── 경고(통과는 시키되 알려 줄 것) ──
        if snapshot.fetched_at and (now - snapshot.fetched_at).total_seconds() > 60:
            warnings.append(
                f"계좌 스냅샷이 {int((now - snapshot.fetched_at).total_seconds())}초 전 값이다"
            )
        ratio = notional / limits.max_order_amount
        if ratio >= 0.9:
            warnings.append(f"단일 주문 한도의 {ratio * 100:.0f}% 를 쓴다")

        return RiskDecision(True, warnings=warnings)

    def describe(self) -> dict:
        """프롬프트에 넣을 한도 요약 (모델에게 알려 주되, 검사는 코드가 한다)."""
        limits = self.limits
        return {
            "단일주문_최대금액": f"{limits.max_order_amount:,}원",
            "종목당_최대보유금액": f"{limits.max_position_amount:,}원",
            "일일_누적주문_상한": f"{limits.max_daily_order_amount:,}원",
            "최대_보유종목수": limits.max_positions,
            "일손실_한도": f"{limits.daily_loss_limit_pct:.2f}%",
            "시장가_허용": limits.allow_market_order,
            "종목_허용목록": list(limits.ticker_allowlist) or "제한 없음",
            "장중에만_주문": limits.trading_hours_only,
        }
