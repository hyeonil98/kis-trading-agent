"""HTS 신호검색 엔진 (agent/data/hts_signals.py).

계약:
  · 행 = (종목, 날짜). k봉전은 cal(날짜→순번) CTE 로 조인 — 오프셋·날짜·값은 전부 바인딩
  · 봉 범위·검색 기준(N봉전)·발생 횟수·제외·하나라도/모두 · 대상변경
  · N봉 신고·신저가는 고가(저가) 기준, 전 종목은 GROUP BY + 굴리기, 기간별 캐시
  · 차트 화살표(marks)는 같은 장치를 종목 하나에
"""
from __future__ import annotations

import re

import pytest

from agent.data.hts_signals import PRESETS, SIGNALS, ScanError, _validate, catalog, title
from agent.data.repository import MarketRepository
from agent.data.scan import Scanner
from tests.test_repository import FakeDB

DATES = [{"d": f"2026-12-{d:02d}"} for d in (15, 14, 11, 10, 9, 8, 7, 4, 3, 2, 1)] + \
        [{"d": f"2026-11-{d:02d}"} for d in range(30, 0, -1)]
NAMES = [{"short_code": "005930", "korean_name": "삼성전자"}, {"short_code": "000660", "korean_name": "SK하이닉스"},
         {"short_code": "069500", "korean_name": "KODEX 200"}]
UNIVERSE = [{"short_code": c, "close": 110, "prev": 100, "value": 5e9} for c in ("005930", "000660", "069500")]


def sig(sid, min_count=1, exclude=False, **params):
    return {"id": sid, "params": params, "min_count": min_count, "exclude": exclude}


def ev(code, day, close=100, **flags):
    return {"short_code": code, "d": f"2026-12-{day:02d}", "close": close, **flags}


def run(request, events=(), universe=UNIVERSE, names=NAMES):
    db = FakeDB([DATES, list(events), list(universe), list(names), []])
    sc = Scanner(MarketRepository(db))
    return sc.signals(request), db


# ── 카탈로그 ──


def test_every_name_template_uses_its_params():
    for s in SIGNALS.values():
        assert set(re.findall(r"\{(\w+)\}", s.name)) == {p.name for p in s.params}, s.id


def test_presets_and_catalog():
    for preset in PRESETS:
        for n, it in enumerate(preset["signals"]):
            _validate(it, n)
    cat = catalog()
    groups = {s["group"] for s in cat["signals"]}
    assert {"지표신호", "시세동향", "캔들패턴", "투자자동향"} <= groups
    subs = {s["sub"] for s in cat["signals"] if s["group"] == "캔들패턴"}
    assert subs == {"상승반전", "상승지속", "하락반전", "하락지속", "중립"}
    assert {s["id"]: s["side"] for s in cat["signals"]}["cdl_hanging_man"] == "sell"


def test_titles_carry_parameters_like_hts():
    def t(sid, **params):
        s, a, *_ = _validate(sig(sid, **params), 0)
        return title(s, a)
    assert t("ma_cross") == "이평 골든크로스(5,20)"
    assert t("ma_cross", ma1="20", ma2="60", dir="down") == "이평 데드크로스(20,60)"
    assert t("macd_sig") == "MACD Signal 상향돌파(12,26,9)"
    assert t("rsi_level", level=70, dir="down") == "RSI(14) 70 하향돌파"
    assert t("new_extreme") == "250일 신고가 갱신"
    assert t("inv_turn", who="orgn") == "기관계 순매수 전환"


@pytest.mark.parametrize("request_, message", [
    ({"signals": []}, "하나 이상"),
    ({"signals": [sig("macd_sig")] * 11}, "10개까지"),
    ({"signals": [sig("nope")]}, "모르는 신호"),
    ({"signals": [sig("ma_cross", ma1="20", ma2="20")]}, "같다"),
    ({"signals": [sig("macd_sig", dir="sideways")]}, "선택지에 없는"),
    ({"signals": [sig("macd_sig", column="x")]}, "모르는 설정"),
    ({"signals": [sig("macd_sig", min_count=True)]}, "발생 횟수"),
    ({"signals": [sig("macd_sig", min_count=3)], "window": 1}, "봉 범위"),
    ({"signals": [sig("macd_sig", exclude="yes")]}, "exclude"),
    ({"signals": [sig("macd_sig", exclude=True)]}, "제외가 아닌"),
    ({"signals": [sig("macd_sig")], "window": 7}, "window"),
    ({"signals": [sig("macd_sig")], "ago": 6}, "ago"),
    ({"signals": [sig("macd_sig")], "mode": "xor"}, "mode"),
    ({"signals": [sig("macd_sig")], "target": {"market": "NYSE"}}, "market"),
])
def test_rejects_bad_requests(request_, message):
    with pytest.raises(ScanError, match=message):
        Scanner(MarketRepository(FakeDB([DATES]))).signals(request_)


# ── SQL ──


def test_event_sql_binds_offsets_dates_and_values():
    _, db = run({"signals": [sig("rsi_level", level=30), sig("ma_cross", ma1="20", ma2="60")], "window": 3, "ago": 1})
    sql, params = db.queries[1]
    assert sql.startswith("WITH cal (d, rn) AS (SELECT CAST(%s AS DATE), %s UNION ALL")
    assert params[:4] == ("2026-12-15", 0, "2026-12-14", 1)
    assert "LEFT JOIN cal k1 ON k1.rn = cr.rn + %s" in sql
    assert "t1.rsi_14 <= %s" in sql and 30.0 in params
    assert "t0.sma_20 > t0.sma_60 AND t1.sma_20 <= t1.sma_60" in sql
    # 봉 범위 3, 1봉전 기준 → 12/10 ~ 12/14
    assert params[-2:] == ("2026-12-10", "2026-12-14")
    assert "30" not in re.sub(r"%s", "", sql.split("FROM daily_stock_prices p0", 1)[1])


def test_candle_and_investor_joins_only_when_used():
    _, db = run({"signals": [sig("macd_sig")]})
    assert "tb_candle_patterns" not in db.queries[1][0] and "tb_kis_investor_daily" not in db.queries[1][0]
    _, db = run({"signals": [sig("cdl_hanging_man"), sig("inv_turn", who="pe_fund", dir="down")]})
    sql, params = db.queries[1]
    assert "c0.is_hanging_man = 1 AND c0.trend_before = %s" in sql and "UPTREND" in params
    assert "i0.pe_fund_ntby_tr_pbmn < 0 AND i1.pe_fund_ntby_tr_pbmn >= 0" in sql


# ── 집계 ──


EVENTS = [
    ev("005930", 15, close=100, s0=1, s1=0), ev("005930", 11, close=105, s0=0, s1=1),
    ev("000660", 14, close=120, s0=1, s1=0), ev("000660", 10, close=90, s0=1, s1=0),
    ev("069500", 15, close=100, s0=1, s1=0),
    ev("999999", 15, close=100, s0=1, s1=0),       # 대상(universe) 밖
]


def test_any_mode_groups_by_stock_with_matrix_and_returns():
    out, _ = run({"signals": [sig("ma_cross"), sig("macd_sig")], "window": 5}, EVENTS)
    assert [r["ticker"] for r in out["results"]] == ["005930", "000660"], "ETF·대상 밖 제외, 최근 신호 순"
    top = out["results"][0]
    assert [(s["i"], s["date"]) for s in top["signals"]] == [(0, "20261215"), (1, "20261211")]
    assert top["matrix"] == [None, None, "buy", None, "buy"] and out["dates"][0] == "20261209"
    assert top["ret_pct"] == 10.0 and top["signals"][1]["ret_pct"] == round((110 / 105 - 1) * 100, 2)
    stats = {s["i"]: s for s in out["stats"]}
    assert stats[0]["name"] == "이평 골든크로스(5,20)" and stats[0]["stocks"] == 2 and stats[0]["events"] == 3
    assert stats[0]["win_rate"] == 50.0, "005930 +10%, 000660 은 최근 발생(120) 대비 -8.3%"


def test_all_mode_min_count_and_exclude():
    out, _ = run({"signals": [sig("ma_cross"), sig("macd_sig")], "window": 5, "mode": "all"}, EVENTS)
    assert [r["ticker"] for r in out["results"]] == ["005930"]
    out, _ = run({"signals": [sig("ma_cross", min_count=2), sig("macd_sig")], "window": 5}, EVENTS)
    assert [r["ticker"] for r in out["results"]] == ["005930", "000660"], "macd 1회 또는 골든 2회"
    out, _ = run({"signals": [sig("ma_cross", min_count=2)], "window": 5}, EVENTS)
    assert [r["ticker"] for r in out["results"]] == ["000660"]
    out, _ = run({"signals": [sig("ma_cross"), sig("macd_sig", exclude=True)], "window": 5}, EVENTS)
    assert [r["ticker"] for r in out["results"]] == ["000660"], "MACD 신호가 난 005930 은 제외"
    assert all(s["i"] == 0 for r in out["results"] for s in r["signals"]), "제외 신호는 표에 안 나온다"


def test_target_filters_run_on_latest_day():
    _, db = run({"signals": [sig("macd_sig")], "target": {"market": "KOSPI", "excludes": ["preferred", "managed"]}})
    sql, params = db.queries[2]
    assert "kospi_stock_info" in sql and "RIGHT(p0.short_code, 1) = '0'" in sql and "51" in params
    assert "p0.acml_vol > 0" not in sql


# ── N봉 신고·신저가 ──


def test_market_new_high_uses_high_and_is_cached():
    pre = [{"short_code": "005930", "hi": 100, "lo": 50, "cnt": 20}, {"short_code": "000660", "hi": 100, "lo": 50, "cnt": 5}]
    days = [{"short_code": "005930", "d": "2026-12-14", "hi": 99, "lo": 60, "close": 98},
            {"short_code": "005930", "d": "2026-12-15", "hi": 101, "lo": 60, "close": 97},
            {"short_code": "000660", "d": "2026-12-15", "hi": 500, "lo": 60, "close": 400}]
    db = FakeDB([DATES, [{"n": 4000}], pre, days, UNIVERSE, NAMES, []])
    sc = Scanner(MarketRepository(db))
    out = sc.signals({"signals": [sig("new_extreme", n="20", mode="high")], "window": 3})
    assert [(r["ticker"], r["latest"]) for r in out["results"]] == [("005930", "20261215")], \
        "고가 101 > 직전 최고 100 (종가 97 이어도), 000660 은 상장 기간 부족"
    pre_sql, pre_params = db.queries[2]
    assert "GROUP BY short_code" in pre_sql and pre_params == ("2026-11-19", "2026-12-10"), "창 시작 전 정확히 20봉"
    db.results = [DATES, [{"n": 4000}], UNIVERSE, NAMES, []]
    sc.signals({"signals": [sig("new_extreme", n="20", mode="high")], "window": 3})
    assert sum("MIN(stck_lwpr) AS lo" in q for q, _ in db.queries) == 1, "같은 기간은 다시 스캔하지 않는다"
    db.results = [DATES, [{"n": 4100}], pre, days, UNIVERSE, NAMES, []]
    sc.signals({"signals": [sig("new_extreme", n="20", mode="high")], "window": 3})
    assert sum("MIN(stck_lwpr) AS lo" in q for q, _ in db.queries) == 2, "그날 적재 행 수가 바뀌면(배치 진행) 다시 스캔한다"


# ── 차트 화살표 ──


def test_marks_for_one_ticker():
    rows = [ev("005930", 11, s0=1, s1=0), ev("005930", 14, s0=0, s1=1)]
    db = FakeDB([DATES, rows])
    out = Scanner(MarketRepository(db)).signal_marks(
        {"ticker": "005930", "signals": [sig("ma_cross"), sig("macd_sig", dir="down")], "days": 20})
    assert out["marks"] == [
        {"date": "20261211", "i": 0, "side": "buy", "name": "이평 골든크로스(5,20)"},
        {"date": "20261214", "i": 1, "side": "sell", "name": "MACD Signal 하향돌파(12,26,9)"},
    ]
    sql, params = db.queries[1]
    assert "p0.short_code = %s" in sql and params[-1] == "005930"


@pytest.mark.parametrize("request_, message", [
    ({"ticker": "005930' --", "signals": [sig("macd_sig")]}, "6자리"),
    ({"ticker": "005930", "signals": [sig("macd_sig")], "days": 501}, "days"),
])
def test_marks_reject(request_, message):
    with pytest.raises(ScanError, match=message):
        Scanner(MarketRepository(FakeDB([DATES]))).signal_marks(request_)


def test_table_aliases_are_unique_for_every_signal():
    """캔들 패턴(c0)과 달력이 같은 별칭을 쓰면 MySQL 이 거부하거나(1066) 엉뚱한 테이블을 읽는다."""
    for sid, s in SIGNALS.items():
        if not s.event:
            continue
        _, db = run({"signals": [sig(sid)], "window": 3})
        aliases = re.findall(r"JOIN (?:\w+) (\w+) ON", db.queries[1][0])
        assert len(aliases) == len(set(aliases)), (sid, aliases)


def test_excluded_signal_ignores_min_count():
    out, _ = run({"signals": [sig("ma_cross"), sig("macd_sig", min_count=5, exclude=True)], "window": 1}, [])
    assert out["count"] == 0, "제외 신호의 횟수가 봉 범위보다 커도 검색은 된다"


@pytest.mark.parametrize("request_", [
    {"signals": [sig("macd_sig", dir=["up"])]},
    {"signals": [sig("macd_sig")], "target": {"excludes": [{}]}},
    {"signals": [sig("macd_sig")], "mode": []},
    {"signals": [sig("macd_sig")], "window": [3]},
])
def test_unhashable_values_are_rejected(request_):
    with pytest.raises(ScanError):
        Scanner(MarketRepository(FakeDB([DATES]))).signals(request_)
