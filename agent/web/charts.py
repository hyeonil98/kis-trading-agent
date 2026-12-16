"""도구 결과 → 차트 스펙. 웹 화면의 답변에 붙는 차트는 전부 여기서 만든다.

**왜 모델이 아니라 서버가 차트를 만드는가.** 차트의 숫자는 도구가 실제로 받아 온
값이어야 한다. 모델에게 "차트 데이터를 JSON 으로 써라"라고 시키면 값을 옮기다
틀리거나 지어낼 수 있고, 금융 화면에서 그건 오답보다 나쁘다 — 그럴듯해 보이니까.
그래서 모델은 평소처럼 도구를 부르고, 서버가 그 **결과 원본**으로 스펙을 만든다.

스펙은 렌더러(index.html 의 `renderChart`)가 읽는 단순한 dict 다.
  · candle — 일봉/분봉. OHLC + 거래량(별도 패널, 축 하나씩) + MA20
  · line   — 지표 추이 (RSI 등). refs 로 기준선
  · bars   — 시간축 막대. panels 를 여러 개 주면 같은 x 축의 small multiples
  · hbars  — 종목별 가로 막대 (순위·잔고 손익률). 부호로 상승/하락 색

어떤 도구든 차트로 만들 수 없으면 빈 리스트를 돌려준다. 예외를 던지지 않는다 —
차트는 보여주기일 뿐이라 답변을 막으면 안 된다.
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("agent.web.charts")

#: 이 도구들이 불렸으면 "차트로 볼 종목"이 정해진 것이다. 시계열 차트가 하나도
#: 없을 때 서버가 일봉을 보강할 종목을 여기서 고른다.
TICKER_TOOLS = (
    "get_price",
    "get_orderbook",
    "get_minute_chart",
    "get_investor_trend",
    "get_daily_chart",
    "get_indicators",
    "get_patterns",
    "get_buyable",
    "check_order_risk",
    "place_order",
)

#: hbars 에 그릴 최대 종목 수. 그 이상은 막대가 너무 얇아져 읽히지 않는다.
MAX_BARS = 15


def charts_for(tool: str, args: dict, result: Any, names: dict[str, str] | None = None) -> list[dict]:
    """도구 하나의 결과로 만들 수 있는 차트들. 실패하면 [] (로그만 남긴다)."""
    builder = _BUILDERS.get(tool)
    if builder is None:
        return []
    try:
        charts = builder(args or {}, result, names or {})
    except Exception:  # noqa: BLE001 - 차트 실패가 답변을 막지 않게
        logger.warning("차트 생성 실패: %s", tool, exc_info=True)
        return []
    code = ticker_of(tool, args, result)
    for chart in charts:
        chart.setdefault("source", tool)
        # 종목 하나의 흐름 차트면 화면이 "크게 보기"(차트 화면)로 열 수 있게 코드를 붙인다
        if code and is_series_chart(chart):
            chart.setdefault("ticker", code.upper())
    return charts


def ticker_of(tool: str, args: dict, result: Any) -> str:
    """도구 호출이 가리키는 종목코드. 없으면 빈 문자열."""
    if tool not in TICKER_TOOLS:
        return ""
    code = (args or {}).get("ticker") or (result.get("ticker") if isinstance(result, dict) else "")
    code = str(code or "").strip()
    return code if len(code) == 6 and code.isalnum() else ""


def is_series_chart(chart: dict) -> bool:
    """종목 하나의 시간 흐름을 보여주는 차트인가 (일봉 보강이 필요 없는지 판단)."""
    return chart.get("type") in ("candle", "line", "bars")


# ── 빌더 ──


def _label(code: str, names: dict[str, str]) -> str:
    name = names.get(code, "")
    return f"{code} {name}".strip() if code else name


def _date(raw: Any) -> str:
    """'20261216' / '2026-12-16' / date → 'MM-DD'. 축 라벨은 짧아야 한다."""
    text = str(raw or "").replace("-", "")[:8]
    return f"{text[4:6]}-{text[6:8]}" if len(text) == 8 and text.isdigit() else str(raw or "")


def _time(raw: Any) -> str:
    text = str(raw or "")
    return f"{text[0:2]}:{text[2:4]}" if len(text) >= 4 else text


def _num(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _sma(values: list[float | None], window: int) -> list[float | None]:
    out: list[float | None] = []
    for i in range(len(values)):
        chunk = values[max(0, i - window + 1) : i + 1]
        if i + 1 < window or any(v is None for v in chunk):
            out.append(None)
        else:
            out.append(round(sum(chunk) / window, 2))  # type: ignore[arg-type]
    return out


def _candle(candles: list[dict], labels: list[str], title: str, subtitle: str) -> list[dict]:
    rows = [c for c in candles if _num(c.get("close"))]
    if len(rows) < 2:
        return []
    closes = [_num(c.get("close")) for c in rows]
    chart = {
        "type": "candle",
        "title": title,
        "subtitle": subtitle,
        "labels": labels[-len(rows) :] if len(labels) >= len(rows) else labels,
        "open": [_num(c.get("open")) or _num(c.get("close")) for c in rows],
        "high": [_num(c.get("high")) or _num(c.get("close")) for c in rows],
        "low": [_num(c.get("low")) or _num(c.get("close")) for c in rows],
        "close": closes,
        "volume": [_num(c.get("volume")) or 0 for c in rows],
        "unit": "원",
    }
    if len(rows) >= 25:
        chart["ma"] = {"name": "MA20", "values": _sma(closes, 20)}
    return [chart]


def _daily(args: dict, result: Any, names: dict) -> list[dict]:
    if not isinstance(result, dict):
        return []
    candles = sorted(result.get("candles") or [], key=lambda c: str(c.get("date", "")))
    code = str(result.get("ticker") or args.get("ticker") or "")
    candles = [c for c in candles if _num(c.get("close"))]
    labels = [_date(c.get("date")) for c in candles]
    return _candle(candles, labels, f"{_label(code, names)} 일봉", f"최근 {len(candles)}거래일")


def _minute(args: dict, result: Any, names: dict) -> list[dict]:
    if not isinstance(result, dict):
        return []
    candles = [c for c in (result.get("candles") or []) if _num(c.get("close"))]
    code = str(result.get("ticker") or args.get("ticker") or "")
    labels = [_time(c.get("time")) for c in candles]
    return _candle(candles, labels, f"{_label(code, names)} 분봉", f"당일 {len(candles)}건")


def _indicators(args: dict, result: Any, names: dict) -> list[dict]:
    if not isinstance(result, dict):
        return []
    history = result.get("history") or []
    if len(history) < 2:
        return []
    code = str(result.get("ticker") or args.get("ticker") or "")
    who = _label(code, names)
    labels = [_date(r.get("stck_bsop_date") or r.get("date")) for r in history]
    charts: list[dict] = []
    rsi = [_num(r.get("rsi_14")) for r in history]
    if any(v is not None for v in rsi):
        charts.append(
            {
                "type": "line",
                "title": f"{who} RSI(14)",
                "subtitle": "70 과열 · 30 침체",
                "labels": labels,
                "series": [{"name": "RSI", "values": rsi}],
                "refs": [30, 70],
                "domain": [0, 100],
            }
        )
    macd = [_num(r.get("macd_histogram")) for r in history]
    if any(v is not None for v in macd):
        charts.append(
            {
                "type": "bars",
                "title": f"{who} MACD 히스토그램",
                "subtitle": "0 위 = 상승 모멘텀",
                "labels": labels,
                "panels": [{"name": "MACD hist", "values": macd}],
                "signed": True,
            }
        )
    return charts


def _investor(args: dict, result: Any, names: dict) -> list[dict]:
    if not isinstance(result, dict):
        return []
    rows = sorted(result.get("rows") or [], key=lambda r: str(r.get("date", "")))
    if len(rows) < 2:
        return []
    code = str(result.get("ticker") or args.get("ticker") or "")
    return [
        {
            "type": "bars",
            "title": f"{_label(code, names)} 투자자별 순매수",
            "subtitle": "단위: 주 · 0 위 = 순매수",
            "labels": [_date(r.get("date")) for r in rows],
            "panels": [
                {"name": "외국인", "values": [_num(r.get("foreign_qty")) for r in rows]},
                {"name": "기관", "values": [_num(r.get("institution_qty")) for r in rows]},
                {"name": "개인", "values": [_num(r.get("personal_qty")) for r in rows]},
            ],
            "signed": True,
            "unit": "주",
        }
    ]


def _ranked(rows: Any, title: str, field: str = "change_pct", unit: str = "%") -> list[dict]:
    if isinstance(rows, dict):
        rows = rows.get("results") or rows.get("rows") or []
    if not isinstance(rows, list):
        return []
    items = [
        r for r in rows if isinstance(r, dict) and _num(r.get(field)) is not None
    ][:MAX_BARS]
    if len(items) < 2:
        return []
    return [
        {
            "type": "hbars",
            "title": title,
            "subtitle": f"상위 {len(items)}종목",
            "labels": [str(r.get("name") or r.get("ticker") or "") for r in items],
            "codes": [str(r.get("ticker") or r.get("short_code") or "") for r in items],
            "values": [_num(r.get(field)) for r in items],
            "signed": unit == "%",
            "unit": unit,
        }
    ]


def _rank_volume(args: dict, result: Any, names: dict) -> list[dict]:
    return _ranked(result, "거래량 상위 · 등락률")


def _rank_fluctuation(args: dict, result: Any, names: dict) -> list[dict]:
    side = "상승률" if args.get("rising", True) else "하락률"
    return _ranked(result, f"{side} 상위 · 등락률")


def _rank_power(args: dict, result: Any, names: dict) -> list[dict]:
    return _ranked(result, "체결강도 상위", field="power", unit="")


def _screen(args: dict, result: Any, names: dict) -> list[dict]:
    return _ranked(result, "조건 검색 결과 · 등락률")


def _balance(args: dict, result: Any, names: dict) -> list[dict]:
    if not isinstance(result, dict):
        return []
    holdings = [h for h in result.get("holdings") or [] if _num(h.get("pnl_pct")) is not None]
    if not holdings:
        return []
    holdings.sort(key=lambda h: _num(h.get("eval_amount")) or 0, reverse=True)
    holdings = holdings[:MAX_BARS]
    return [
        {
            "type": "hbars",
            "title": "보유 종목 평가손익률",
            "subtitle": "평가금액 큰 순",
            "labels": [str(h.get("name") or h.get("ticker")) for h in holdings],
            "codes": [str(h.get("ticker") or "") for h in holdings],
            "values": [_num(h.get("pnl_pct")) for h in holdings],
            "signed": True,
            "unit": "%",
        }
    ]


_BUILDERS = {
    "get_daily_chart": _daily,
    "get_minute_chart": _minute,
    "get_indicators": _indicators,
    "get_investor_trend": _investor,
    "rank_volume": _rank_volume,
    "rank_fluctuation": _rank_fluctuation,
    "rank_volume_power": _rank_power,
    "screen_stocks": _screen,
    "get_balance": _balance,
}
