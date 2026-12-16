"""도구 목록 — 모델이 실제로 호출하는 함수들.

도구 설명은 "무엇을 하는가"보다 **"언제 불러야 하는가"**를 적는다. 최신 모델은
설명의 호출 조건을 그대로 따르기 때문에, 조건을 적어 두는 쪽이 설명을 길게 쓰는
것보다 효과가 크다.

반환값은 전부 JSON 직렬화 가능한 dict/list 다. 모델이 읽을 것이므로 숫자는 숫자로,
단위는 키 이름에 박아 둔다(`volume_ratio_pct`, `*_amount` 는 원).
"""
from __future__ import annotations

import logging

from agent.core.risk import MARKET_ORDER_TYPES, is_market_open, is_trading_day
from agent.errors import AgentError, ToolError
from agent.kis.orders import ORDER_TYPES, OrderRequest
from agent.timeutil import now_kst
from agent.tools.context import ToolContext, require_db
from agent.tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

_TICKER = {"type": "string", "description": "6자리 종목코드 (예: 005930)"}
_MARKET = {
    "type": "string",
    "enum": ["ALL", "KOSPI", "KOSDAQ"],
    "description": "시장 구분. 기본 ALL",
}
_LIMIT = {"type": "integer", "description": "최대 건수 (1~100, 기본 20)"}

#: screen_stocks 의 conditions 에 들어갈 수 있는 키와 설명.
#: 값이 필요한 조건은 숫자, 플래그 조건은 true 를 넣는다.
_SCREEN_CONDITION_DOC = (
    "rsi_min / rsi_max: RSI(14) 범위 · "
    "close_min / close_max: 종가(원) 범위 · "
    "volume_ratio_min_pct: 거래량 비율 하한 — 퍼센트다(100=평균, 300=평균의 3배) · "
    "change_pct_min / change_pct_max: 전일 대비 등락률(%) 범위 · "
    "value_min: 거래대금 하한(원) · "
    "bb_position_min / bb_position_max: 볼린저밴드 내 위치(%) · "
    "adx_min: ADX(14) 하한(추세 강도) · "
    "complex_signal: 복합신호 (STRONG_BUY/BUY/SELL/STRONG_SELL) · "
    "above_sma20 / below_sma20 / above_sma60 / above_sma224: 이동평균 대비 위치(true) · "
    "ma224_breakout / macd_golden / cloud_breakout_up / below_sma60_above_cloud / "
    "sangyaku_bullish: 신호 플래그(true)"
)


def _require_ticker(ticker: str) -> str:
    code = (ticker or "").strip().upper()
    if not code:
        raise ToolError("종목코드가 비어 있다")
    return code


def _lookup_name(ctx: ToolContext, ticker: str) -> str:
    """DB 에서 종목명을 찾는다. 실패는 조용히 무시한다 — 이름은 보조 정보다."""
    try:
        found = ctx.repo.find_stock(ticker, limit=1)
    except Exception:  # noqa: BLE001 - 이름을 못 찾았다고 시세 조회를 실패시키지 않는다
        return ""
    return found[0]["name"] if found and found[0]["ticker"] == ticker else ""


def build_registry(ctx: ToolContext) -> ToolRegistry:
    """컨텍스트에 묶인 도구 레지스트리를 만든다."""
    reg = ToolRegistry()
    settings = ctx.settings

    # ══════════════════════════ 실시간 시세 (KIS) ══════════════════════════

    @reg.add(
        "get_price",
        "특정 종목의 **실시간 현재가**와 당일 시가/고가/저가/거래량, PER·PBR, "
        "52주 최고·최저, 상·하한가를 조회한다. 매수·매도 판단 직전이나 "
        "지금 가격이 필요한 모든 경우에 먼저 호출한다. 과거 흐름은 get_daily_chart 를 쓴다.",
        properties={"ticker": _TICKER},
        required=("ticker",),
    )
    def get_price(ticker: str) -> dict:
        code = _require_ticker(ticker)
        price = ctx.quotes.current_price(code)
        # KIS 현재가 응답에는 종목명이 없다. 이름 없는 숫자만 보내면 모델이 사용자에게
        # 코드만 말하게 되므로 DB 에서 채운다 (DB 가 없으면 빈 문자열로 둔다).
        if not price.get("name") and ctx.db_available:
            price["name"] = _lookup_name(ctx, code)
        return price

    @reg.add(
        "get_orderbook",
        "호가 10단과 총 매도/매수 잔량, 예상체결가를 조회한다. 지정가를 몇 원에 "
        "걸지 정할 때, 또는 유동성(잔량)이 주문 수량을 감당하는지 확인할 때 호출한다.",
        properties={"ticker": _TICKER},
        required=("ticker",),
    )
    def get_orderbook(ticker: str) -> dict:
        return ctx.quotes.asking_price(_require_ticker(ticker))

    @reg.add(
        "get_minute_chart",
        "당일 분봉(최근 30건)을 조회한다. 장중 단기 흐름·눌림목·장 초반 급등 여부를 "
        "볼 때 호출한다. 장이 열려 있지 않으면 직전 영업일 데이터가 온다.",
        properties={
            "ticker": _TICKER,
            "hour": {
                "type": "string",
                "description": "기준 시각 HHMMSS. 생략하면 현재 시각 기준 과거 30건",
            },
        },
        required=("ticker",),
    )
    def get_minute_chart(ticker: str, hour: str = "") -> dict:
        return ctx.quotes.minute_chart(_require_ticker(ticker), hour=hour or None)

    @reg.add(
        "get_investor_trend",
        "최근 며칠간 개인/외국인/기관 순매수 수량을 조회한다. 수급 주체를 확인하고 "
        "싶을 때 호출한다 (예: 외국인이 연속 순매수 중인지).",
        properties={"ticker": _TICKER},
        required=("ticker",),
    )
    def get_investor_trend(ticker: str) -> dict:
        return ctx.quotes.investor_trend(_require_ticker(ticker))

    @reg.add(
        "rank_volume",
        "거래량/거래대금 상위 종목을 조회한다. 오늘 시장에서 무슨 일이 일어나는지 "
        "훑는 출발점으로 쓴다.",
        properties={
            "market": _MARKET,
            "sort": {
                "type": "string",
                "enum": ["volume", "increase", "turnover", "value"],
                "description": "volume=거래량, increase=거래증가율, turnover=회전율, value=거래대금",
            },
            "min_price": {"type": "integer", "description": "최소 주가(원). 저가 잡주를 걸러낼 때"},
            "limit": _LIMIT,
        },
    )
    def rank_volume(
        market: str = "ALL", sort: str = "volume", min_price: int = 0, limit: int = 20
    ) -> list[dict]:
        codes = {"ALL": "0000", "KOSPI": "0001", "KOSDAQ": "1001"}
        sorts = {"volume": "0", "increase": "1", "turnover": "2", "value": "3"}
        return ctx.quotes.volume_rank(
            market_code=codes.get(market.upper(), "0000"),
            sort=sorts.get(sort, "0"),
            min_price=min_price,
            limit=limit,
        )

    @reg.add(
        "rank_fluctuation",
        "등락률 상위(상승률 또는 하락률) 종목을 조회한다. 급등·급락 종목을 찾을 때 호출한다.",
        properties={
            "market": _MARKET,
            "rising": {"type": "boolean", "description": "true=상승률 상위, false=하락률 상위"},
            "min_price": {"type": "integer", "description": "최소 주가(원)"},
            "limit": _LIMIT,
        },
    )
    def rank_fluctuation(
        market: str = "ALL", rising: bool = True, min_price: int = 0, limit: int = 20
    ) -> list[dict]:
        codes = {"ALL": "0000", "KOSPI": "0001", "KOSDAQ": "1001"}
        return ctx.quotes.fluctuation_rank(
            market_code=codes.get(market.upper(), "0000"),
            rising=rising,
            min_price=min_price,
            limit=limit,
        )

    @reg.add(
        "rank_volume_power",
        "체결강도 상위 종목을 조회한다. 매수세가 매도세를 압도하는 종목을 찾을 때 호출한다 "
        "(power=100 이면 매수·매도 체결이 균형).",
        properties={"market": _MARKET, "limit": _LIMIT},
    )
    def rank_volume_power(market: str = "ALL", limit: int = 20) -> list[dict]:
        codes = {"ALL": "0000", "KOSPI": "0001", "KOSDAQ": "1001"}
        return ctx.quotes.volume_power_rank(
            market_code=codes.get(market.upper(), "0000"), limit=limit
        )

    # ══════════════════════════ 과거 데이터·분석 (finance_db) ══════════════════════════

    @reg.add(
        "search_stock",
        "종목명 일부 또는 종목코드로 종목을 찾는다. 사용자가 코드가 아니라 이름으로 "
        "말했을 때 가장 먼저 호출해 코드를 확정한다.",
        properties={
            "keyword": {"type": "string", "description": "종목명 일부 또는 6자리 코드"},
            "limit": _LIMIT,
        },
        required=("keyword",),
    )
    def search_stock(keyword: str, limit: int = 10) -> dict:
        require_db(ctx)
        found = ctx.repo.find_stock(keyword, limit=limit)
        return {"keyword": keyword, "count": len(found), "results": found}

    @reg.add(
        "get_daily_chart",
        "일봉을 조회한다 (DB 적재분, 최대 500일). 추세·지지저항·변동성을 보려면 "
        "현재가만 보지 말고 이걸 함께 호출한다. 등락률은 전일 종가 대비로 계산된 값이다.",
        properties={
            "ticker": _TICKER,
            "days": {"type": "integer", "description": "조회 일수 (1~500, 기본 60)"},
        },
        required=("ticker",),
    )
    def get_daily_chart(ticker: str, days: int = 60) -> dict:
        require_db(ctx)
        code = _require_ticker(ticker)
        candles = ctx.repo.daily_prices(code, days=days)
        if not candles:
            # DB 에 없는 신규 상장·우선주 등은 KIS 로 보완한다.
            return ctx.quotes.daily_chart(code)
        return {"ticker": code, "source": "finance_db", "count": len(candles), "candles": candles}

    @reg.add(
        "get_indicators",
        "기술적 지표(이동평균 5/10/20/60/120/224, RSI, MACD, 볼린저, 스토캐스틱, ADX, "
        "일목균형표, 복합신호)를 조회한다. 추세·과열 판단이 필요할 때 호출한다. "
        "history_days 를 주면 해당 일수의 RSI·MACD·거래량비율 추이도 함께 온다.",
        properties={
            "ticker": _TICKER,
            "history_days": {
                "type": "integer",
                "description": "지표 추이를 함께 볼 일수 (0~120, 기본 0=최신 1건만)",
            },
        },
        required=("ticker",),
    )
    def get_indicators(ticker: str, history_days: int = 0) -> dict:
        require_db(ctx)
        code = _require_ticker(ticker)
        latest = ctx.repo.indicators(code)
        if latest is None:
            raise ToolError(f"{code} 의 기술적 지표가 DB 에 없다 (신규 상장이거나 지표 미산출)")
        out = {"ticker": code, "latest": latest}
        if history_days > 0:
            out["history"] = ctx.repo.indicator_history(code, days=history_days)
        return out

    @reg.add(
        "get_patterns",
        "캔들 패턴 인식 결과(해머, 샛별, 장악형, 흑삼병 등)와 매매신호를 조회한다. "
        "반전 신호를 확인하고 싶을 때 호출한다.",
        properties={
            "ticker": _TICKER,
            "days": {"type": "integer", "description": "조회 일수 (1~60, 기본 10)"},
        },
        required=("ticker",),
    )
    def get_patterns(ticker: str, days: int = 10) -> dict:
        require_db(ctx)
        code = _require_ticker(ticker)
        rows = ctx.repo.candle_patterns(code, days=days)
        return {"ticker": code, "count": len(rows), "patterns": rows}

    @reg.add(
        "screen_stocks",
        "조건으로 종목을 걸러낸다 (DB 전 종목 대상). 특정 종목이 정해지지 않은 상태에서 "
        "후보를 찾아야 할 때 호출한다. 조건 키: " + _SCREEN_CONDITION_DOC,
        properties={
            "conditions": {
                "type": "object",
                "description": "조건 키-값. 모르는 키는 rejected_conditions 로 돌려준다",
            },
            "market": _MARKET,
            "sort_by": {
                "type": "string",
                "enum": ["volume_ratio", "change_pct", "rsi", "value", "complex_score", "adx"],
                "description": "정렬 기준 (기본 volume_ratio)",
            },
            "descending": {"type": "boolean", "description": "내림차순 여부 (기본 true)"},
            "limit": _LIMIT,
            "exclude_etf": {"type": "boolean", "description": "ETF·ETN 제외 (기본 true)"},
        },
    )
    def screen_stocks(
        conditions: dict | None = None,
        market: str = "ALL",
        sort_by: str = "volume_ratio",
        descending: bool = True,
        limit: int = 20,
        exclude_etf: bool = True,
    ) -> dict:
        require_db(ctx)
        return ctx.repo.screen(
            conditions or {},
            market=market,
            sort_by=sort_by,
            descending=descending,
            limit=limit,
            exclude_etf=exclude_etf,
        )

    @reg.add(
        "get_strategy_performance",
        "적재된 백테스트 결과를 전략별로 집계해 승률·평균손익·최악/최고 수익률을 돌려준다. "
        "어떤 전략을 믿을지 판단할 때, 또는 사용자가 전략 성과를 물을 때 호출한다.",
        properties={
            "strategy_id": {"type": "string", "description": "전략 ID. 생략하면 전체"},
            "days": {"type": "integer", "description": "최근 N일 (기본 365)"},
        },
    )
    def get_strategy_performance(strategy_id: str = "", days: int = 365) -> dict:
        require_db(ctx)
        rows = ctx.repo.backtest_summary(strategy_id or None, days=days)
        return {"days": days, "count": len(rows), "strategies": rows}

    # ══════════════════════════ 계좌 (KIS) ══════════════════════════

    @reg.add(
        "get_balance",
        "계좌 잔고 — 보유 종목별 수량·평균단가·평가손익과 현금·총평가금액·당일 손익을 "
        "조회한다. 매도 판단, 비중 확인, 주문 가능 금액 확인 전에 호출한다.",
        properties={},
    )
    def get_balance() -> dict:
        ctx.invalidate_snapshot()
        return ctx.account.balance()

    @reg.add(
        "get_buyable",
        "특정 종목·가격으로 살 수 있는 최대 수량과 주문가능현금을 조회한다. "
        "매수 수량을 정하기 전에 호출한다.",
        properties={
            "ticker": _TICKER,
            "price": {"type": "integer", "description": "주문 단가(원). 0이면 시장가 기준"},
        },
        required=("ticker",),
    )
    def get_buyable(ticker: str, price: int = 0) -> dict:
        return ctx.account.buyable(_require_ticker(ticker), price=price, order_type="00" if price else "01")

    @reg.add(
        "get_orders",
        "당일 주문·체결 내역을 조회한다. 내가 낸 주문이 체결됐는지, 미체결로 남았는지 "
        "확인할 때 호출한다. 취소하려면 여기서 나온 order_no 와 branch_no 가 필요하다.",
        properties={
            "only_open": {"type": "boolean", "description": "true 면 미체결만 (기본 false)"},
        },
    )
    def get_orders(only_open: bool = False) -> dict:
        rows = ctx.account.open_orders() if only_open else ctx.account.executions()
        return {"only_open": only_open, "count": len(rows), "orders": rows}

    @reg.add(
        "get_recent_executions",
        "최근 N일 체결 내역을 조회한다. 최근 매매 복기나 평균 매수단가 확인에 쓴다.",
        properties={"days": {"type": "integer", "description": "조회 일수 (1~90, 기본 7)"}},
    )
    def get_recent_executions(days: int = 7) -> dict:
        days = max(1, min(days, 90))
        rows = ctx.account.recent_executions(days=days)
        return {"days": days, "count": len(rows), "executions": rows}

    # ══════════════════════════ 리스크·주문 ══════════════════════════

    def _market_reference(ticker: str) -> int:
        """시장가 계열의 한도 검사 금액 — **서버가 조회한 상한가**(최악의 체결가).

        모델이 넘긴 참고가를 쓰면 1원만 넘겨도 모든 금액 한도가 무력해진다.
        조회에 실패하면 0 → 리스크 엔진이 '참고가 없음'으로 거부한다.
        """
        try:
            quote = ctx.quotes.current_price(ticker)
        except AgentError as exc:
            logger.warning("시장가 참고가 조회 실패 %s: %s", ticker, exc)
            return 0
        return int(quote.get("upper_limit") or 0) or int(quote.get("price") or 0)

    @reg.add(
        "check_order_risk",
        "주문을 **내지 않고** 리스크 한도만 검사한다. 수량을 정하기 전에 호출하면 "
        "거부 사유(한도 초과, 현금 부족, 보유 종목 수 초과 등)를 먼저 알 수 있다. "
        "거부되면 수량을 줄여 다시 검사할 수 있다.",
        properties={
            "side": {"type": "string", "enum": ["BUY", "SELL"], "description": "매수/매도"},
            "ticker": _TICKER,
            "qty": {"type": "integer", "description": "주문 수량(주)"},
            "price": {
                "type": "integer",
                "description": "주문 단가(원). 시장가 계열은 무시하고 서버가 조회한 상한가로 검사한다",
            },
            "order_type": {
                "type": "string",
                "enum": sorted(ORDER_TYPES),
                "description": "주문구분. 00=지정가, 01=시장가 (기본 00)",
            },
        },
        required=("side", "ticker", "qty", "price"),
    )
    def check_order_risk(
        side: str, ticker: str, qty: int, price: int, order_type: str = "00"
    ) -> dict:
        ticker = _require_ticker(ticker)
        if order_type in MARKET_ORDER_TYPES:
            price = _market_reference(ticker)  # place_order 와 같은 기준으로 검사한다
        snapshot = ctx.snapshot()
        decision = ctx.risk.check(
            side=side.upper(),
            ticker=ticker,
            qty=qty,
            price=price,
            order_type=order_type,
            snapshot=snapshot,
        )
        return {
            "approved": decision.approved,
            "rule": decision.rule,
            "detail": decision.detail,
            "warnings": decision.warnings,
            "notional_amount": qty * price,
            "limits": ctx.risk.describe(),
            "orders_enabled": settings.allow_orders,
            "dry_run": settings.dry_run,
            "snapshot_available": snapshot is not None,
        }

    @reg.add(
        "place_order",
        "현금 매수/매도 주문을 낸다. **reason 에 근거를 반드시 적는다** — 근거가 없으면 "
        "거부된다. 호출 전에 get_price 로 현재가를, get_balance 또는 get_buyable 로 "
        "여력을 확인한다. 리스크 한도를 넘으면 거부되고 사유가 돌아온다. "
        "ALLOW_ORDERS=false 이면 전송하지 않고 요청만 기록한다(status=BLOCKED). "
        "DRY_RUN=true 이면 검증만 하고 전송하지 않는다(status=DRY_RUN).",
        properties={
            "side": {"type": "string", "enum": ["BUY", "SELL"], "description": "매수/매도"},
            "ticker": _TICKER,
            "qty": {"type": "integer", "description": "주문 수량(주)"},
            "price": {
                "type": "integer",
                "description": "지정가 단가(원). 시장가 계열(01·03·04·05·06·13·14)은 0 — 한도 검사는 서버가 조회한 상한가로 한다",
            },
            "order_type": {
                "type": "string",
                "enum": sorted(ORDER_TYPES),
                "description": "주문구분. 00=지정가, 01=시장가 (기본 00)",
            },
            "reason": {
                "type": "string",
                "description": "이 주문의 근거. 어떤 지표·가격·수급을 보고 결정했는지 한두 문장",
            },
        },
        required=("side", "ticker", "qty", "reason"),
        mutating=True,
    )
    def place_order(
        side: str,
        ticker: str,
        qty: int,
        reason: str,
        price: int = 0,
        order_type: str = "00",
    ) -> dict:
        ticker = _require_ticker(ticker)
        reference = _market_reference(ticker) if order_type in MARKET_ORDER_TYPES else 0
        request = OrderRequest(
            side=side,
            ticker=ticker,
            qty=qty,
            price=price,
            order_type=order_type,
            reason=reason,
            reference_price=reference,
        )
        try:
            return ctx.orders.place(request, ctx.snapshot())
        finally:
            # 전송 결과를 모르는 경우(타임아웃)에도 다음 검사는 새 잔고로 해야 한다.
            ctx.invalidate_snapshot()

    @reg.add(
        "cancel_order",
        "미체결 주문을 취소한다. get_orders(only_open=true) 로 얻은 order_no 와 "
        "branch_no 를 그대로 넘긴다.",
        properties={
            "order_no": {"type": "string", "description": "원주문번호 (ODNO)"},
            "branch_no": {"type": "string", "description": "주문조직번호 (KRX_FWDG_ORD_ORGNO)"},
            "reason": {"type": "string", "description": "취소 근거"},
        },
        required=("order_no", "branch_no", "reason"),
        mutating=True,
    )
    def cancel_order(order_no: str, branch_no: str, reason: str) -> dict:
        try:
            return ctx.orders.cancel(order_no=order_no, branch_no=branch_no, reason=reason)
        finally:
            ctx.invalidate_snapshot()

    # ══════════════════════════ 메타 ══════════════════════════

    @reg.add(
        "get_market_status",
        "지금 장이 열려 있는지, 주문 권한이 어떤 상태인지(ALLOW_ORDERS/DRY_RUN), "
        "리스크 한도가 얼마인지 확인한다. 세션 시작 시 한 번 호출해 두면 이후 판단이 쉬워진다.",
        properties={},
    )
    def get_market_status() -> dict:
        now = now_kst()
        return {
            "now": now.isoformat(timespec="seconds"),
            "trading_day": is_trading_day(now.date()),
            "market_open": is_market_open(now),
            "env": settings.kis_env,
            "account": settings.masked_account,
            "orders_enabled": settings.allow_orders,
            "dry_run": settings.dry_run,
            "orders_live": settings.orders_live,
            "limits": ctx.risk.describe(),
            "db_available": ctx.db_available,
        }

    @reg.add(
        "record_note",
        "판단 근거·관찰·다음에 확인할 것을 저널에 남긴다. 분석을 마쳤거나 주문 "
        "판단을 내렸을 때 호출하면 나중에 복기할 수 있다. 사용자에게 보이는 답변과는 별도다.",
        properties={
            "topic": {"type": "string", "description": "주제 (예: 005930 매수검토)"},
            "content": {"type": "string", "description": "내용"},
            "tickers": {
                "type": "string",
                "description": "관련 종목코드들. 콤마로 구분 (선택)",
            },
        },
        required=("topic", "content"),
    )
    def record_note(topic: str, content: str, tickers: str = "") -> dict:
        entry = ctx.journal.write(
            "note",
            {
                "topic": topic,
                "content": content,
                "tickers": [t.strip() for t in tickers.split(",") if t.strip()],
            },
        )
        return {"recorded": True, "ts": entry["ts"], "topic": topic}

    return reg
