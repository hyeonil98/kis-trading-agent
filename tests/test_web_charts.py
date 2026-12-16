"""도구 결과 → 차트 스펙 (agent/web/charts.py).

차트의 숫자는 도구 결과 원본이어야 한다. 그리고 차트를 못 만드는 입력이 와도
예외 없이 빈 목록이어야 한다 — 차트 실패가 답변을 막으면 안 된다.
"""
from __future__ import annotations

from agent.web.charts import charts_for, is_series_chart, ticker_of


def _candles(n, start=100):
    return [
        {"date": f"2026-11-{d + 1:02d}", "open": start + d, "high": start + d + 5,
         "low": start + d - 5, "close": start + d + 1, "volume": 1000 + d}
        for d in range(n)
    ]


def test_daily_chart_becomes_candle_with_ma20_when_long_enough():
    result = {"ticker": "005930", "candles": _candles(30)}
    [chart] = charts_for("get_daily_chart", {"ticker": "005930"}, result, {"005930": "삼성전자"})
    assert chart["type"] == "candle"
    assert chart["title"] == "005930 삼성전자 일봉"
    assert chart["close"] == [c["close"] for c in result["candles"]]
    assert chart["labels"][0] == "11-01"
    assert chart["ma"]["values"][18] is None and chart["ma"]["values"][19] is not None
    assert is_series_chart(chart)


def test_short_daily_chart_has_no_ma_and_one_candle_is_not_a_chart():
    [chart] = charts_for("get_daily_chart", {}, {"ticker": "005930", "candles": _candles(5)})
    assert "ma" not in chart
    assert charts_for("get_daily_chart", {}, {"ticker": "005930", "candles": _candles(1)}) == []


def test_indicators_history_gives_rsi_and_macd():
    history = [
        {"stck_bsop_date": f"202612{d:02d}", "rsi_14": 40 + d, "macd_histogram": d - 3}
        for d in range(1, 8)
    ]
    charts = charts_for("get_indicators", {"ticker": "005930"}, {"ticker": "005930", "latest": {}, "history": history})
    kinds = {c["type"]: c for c in charts}
    assert kinds["line"]["refs"] == [30, 70] and kinds["line"]["domain"] == [0, 100]
    assert kinds["bars"]["panels"][0]["values"][0] == -2
    # 최신 1건만이면 추이 차트가 없다
    assert charts_for("get_indicators", {}, {"ticker": "005930", "latest": {}}) == []


def test_investor_trend_is_small_multiples_sorted_by_date():
    rows = [
        {"date": "20261203", "foreign_qty": 5, "institution_qty": -1, "personal_qty": -4},
        {"date": "20261201", "foreign_qty": -2, "institution_qty": 3, "personal_qty": -1},
    ]
    [chart] = charts_for("get_investor_trend", {"ticker": "005930"}, {"ticker": "005930", "rows": rows})
    assert [p["name"] for p in chart["panels"]] == ["외국인", "기관", "개인"]
    assert chart["labels"] == ["12-01", "12-03"]
    assert chart["panels"][0]["values"] == [-2, 5]


def test_rankings_and_balance_become_hbars_capped():
    rows = [{"ticker": f"{i:06d}", "name": f"종목{i}", "change_pct": i - 10} for i in range(30)]
    [chart] = charts_for("rank_fluctuation", {"rising": False}, rows)
    assert chart["type"] == "hbars" and len(chart["values"]) == 15
    assert chart["title"].startswith("하락률")
    balance = {"holdings": [
        {"ticker": "005930", "name": "삼성전자", "pnl_pct": 3.2, "eval_amount": 900},
        {"ticker": "000660", "name": "SK하이닉스", "pnl_pct": -1.5, "eval_amount": 1200},
    ]}
    [chart] = charts_for("get_balance", {}, balance)
    assert chart["labels"] == ["SK하이닉스", "삼성전자"], "평가금액 큰 순"


def test_bad_or_unknown_input_never_raises():
    assert charts_for("get_daily_chart", {}, "오류 문자열") == []
    assert charts_for("get_daily_chart", {}, {"candles": [{"close": "x"}] * 3}) == []
    assert charts_for("place_order", {}, {}) == []
    assert charts_for("rank_volume", {}, None) == []


def test_ticker_of_only_for_single_stock_tools():
    assert ticker_of("get_price", {"ticker": "005930"}, {}) == "005930"
    assert ticker_of("rank_volume", {"ticker": "005930"}, {}) == ""
    assert ticker_of("get_price", {"ticker": "bad"}, {}) == ""


def test_series_charts_carry_ticker_for_open_in_chart_view():
    """종목 흐름 차트에만 ticker 를 붙인다 — 화면의 "크게 보기" 링크가 이걸 쓴다."""
    [daily] = charts_for("get_daily_chart", {"ticker": "005930"}, {"candles": _candles(30)}, {})
    assert daily["ticker"] == "005930"
    ranked = charts_for("rank_volume", {"ticker": "005930"}, {"items": [
        {"ticker": "005930", "name": "삼성전자", "volume": 10}, {"ticker": "000660", "name": "SK하이닉스", "volume": 5},
    ]}, {})
    assert all("ticker" not in c for c in ranked), "순위 차트는 종목 하나가 아니다"
