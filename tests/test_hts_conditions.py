"""HTS [0150] 조건검색 엔진 (agent/data/hts_conditions.py).

계약:
  · 화면은 조건 id·파라미터·수식만 보낸다 — 값은 바인딩, 컬럼은 화이트리스트, 수식은 다시 쓴다
  · N봉전·N봉 이내·기간은 그만큼 과거 영업일 프레임을 조인한다
  · 대상변경(시장·제외)·결과내검색·성과검증(과거 시점 검색 + 이후 수익률 + 벤치마크)
"""
from __future__ import annotations

import re

import pytest

from agent.data.hts_conditions import (
    CONDITIONS,
    PRESETS,
    ScanError,
    catalog,
    describe,
    parse_expression,
    validate_item,
)
from agent.data.repository import MarketRepository
from agent.data.scan import Scanner
from tests.test_repository import FakeDB

DATES = [{"d": f"2026-12-{d:02d}"} for d in (15, 14, 11, 10, 9, 8, 7, 4, 3, 2)] + \
        [{"d": f"2026-11-{d:02d}"} for d in range(30, 0, -1)]
NAMES = [{"short_code": "005930", "korean_name": "삼성전자"}, {"short_code": "069500", "korean_name": "KODEX 200"},
         {"short_code": "493790", "korean_name": "유안타제17호스팩"}]


def row(code="005930", **extra):
    return {"short_code": code, "close": 110, "prev": 100, "acml_vol": 5, "acml_tr_pbmn": 9e9, "chg": 10.0, **extra}


def run(request, rows=(), names=NAMES, extra=()):
    db = FakeDB([DATES, list(rows), list(names), [], *extra])
    out = Scanner(MarketRepository(db)).conditions(request)
    return out, db


def item(cid, **params):
    return {"id": cid, "params": params}


# ── 카탈로그 ──


def test_every_sentence_names_exactly_its_params():
    for c in CONDITIONS.values():
        holes = set(re.findall(r"\{(\w+)\}", c.sentence))
        assert holes == {p.name for p in c.params}, c.id


def test_presets_are_valid_requests():
    for preset in PRESETS:
        leaves = {}
        for n, it in enumerate(preset["items"]):
            validate_item(it, n)
            leaves["ABCDEFGHIJ"[n]] = ("1", [])
        parse_expression(preset["expression"], leaves)


def test_catalog_tree_has_hts_groups():
    groups = {c["group"] for c in catalog()["conditions"]}
    assert {"시세분석", "기술적분석", "패턴분석", "수급분석", "재무분석"} <= groups
    assert catalog()["limits"]["items"] == 20


def test_describe_reads_like_hts():
    cond, args = validate_item(item("price_ma", ago=2, ma="60", op="up", within=3), 0)
    assert describe(cond, args) == "2봉전 종가가 60일 이동평균 상향돌파 (3봉 이내)"
    cond, args = validate_item(item("price_ma", ma="20", op="above"), 0)
    assert describe(cond, args) == "0봉전 종가가 20일 이동평균 위"
    cond, args = validate_item(item("value", range={"min": 50}), 0)
    assert describe(cond, args) == "0봉전 거래대금이 50억원 이상"


@pytest.mark.parametrize("it, message", [
    (item("nope"), "모르는 조건"),
    (item("price_ma", ma="7"), "선택지에 없는"),
    (item("price_ma", ago=21), "0~20"),
    (item("price_ma", ago=1.5), "정수"),
    (item("price_ma", within=0), "1~10"),
    (item("rsi"), "하한이나 상한"),
    (item("rsi", range={"min": 70, "max": 30}), "크다"),
    (item("rsi", range={"min": "1; DROP TABLE"}), "숫자가 아니다"),
    (item("rsi", range={"min": float("inf")}), "유한"),
    (item("rsi_cross", level=True), "숫자가 아니다"),
    (item("rsi", range={"min": 1}, column="x"), "모르는 설정"),
])
def test_validate_item_rejects(it, message):
    with pytest.raises(ScanError, match=message):
        validate_item(it, 0)


# ── 수식 ──


LEAVES = {"A": ("a = %s", [1]), "B": ("b = %s", [2]), "C": ("c", [])}


def test_expression_precedence_not_and_or():
    sql, params, text, _ = parse_expression("a or b and !c", LEAVES)
    assert text == "A or B and !C"
    assert sql == ("COALESCE((a = %s), FALSE) OR COALESCE((b = %s), FALSE) AND NOT (COALESCE((c), FALSE))")
    assert params == [1, 2]


def test_expression_parens_and_repeat_keep_param_order():
    sql, params, text, _ = parse_expression("(A or B) and not (C or A)", LEAVES)
    assert text == "(A or B) and !(C or A)"
    assert params == [1, 2, 1], "같은 조건이 두 번 나오면 값도 두 번"
    assert sql.count("NOT (") == 1


@pytest.mark.parametrize("expr, message", [
    ("A and D", "D: 조건 목록에 없거나"),
    ("A and B", "빠진 조건: C"),
    ("(A and B and C", "\\) 가 필요"),
    ("A and and B and C", "조건 문자가 와야"),
    ("A; DROP TABLE x", "읽지 못했다"),
    ("A B C", "'B' 부근"),
    ("", "비어 있다"),
])
def test_expression_errors(expr, message):
    with pytest.raises(ScanError, match=message):
        parse_expression(expr, LEAVES)


# ── 실행 ──


def test_run_binds_values_and_reports_condition_values():
    out, db = run({"items": [item("value", range={"min": 50}), item("rsi", range={"max": 30})],
                   "expression": "A or B"}, [row(v_A=90, v_B=25)])
    sql, params = db.queries[1]
    assert "p0.acml_tr_pbmn >= %s" in sql and 50e8 in params
    assert "t0.rsi_14 <= %s" in sql and 30.0 in params
    assert "50" not in re.sub(r"%s", "", sql.split("WHERE", 1)[1]), "값은 SQL 문자열에 없다"
    assert out["expression"] == "A or B"
    assert out["columns"] == [{"tag": "A", "label": "거래대금", "unit": "억원"}, {"tag": "B", "label": "RSI", "unit": ""}]
    r = out["results"][0]
    assert (r["name"], r["diff"], r["change_pct"], r["vals"]) == ("삼성전자", 10, 10.0, {"A": 90, "B": 25})


def test_ago_and_within_join_past_frames():
    out, db = run({"items": [item("price_ma", ago=2, ma="60", op="up", within=3)]})
    sql, params = db.queries[1]
    # 2·3·4봉전 상향돌파 = 2~5봉전 프레임
    for k in (2, 3, 4, 5):
        assert f"LEFT JOIN tb_technical_indicators t{k} ON" in sql
    assert sql.count("t2.sma_60") >= 2 and " OR " in sql
    assert "2026-12-11" in params and "2026-12-08" in params, "2봉전 = 12/11, 5봉전 = 12/08"
    assert out["used"][0]["text"] == "2봉전 종가가 60일 이동평균 상향돌파 (3봉 이내)"


def test_columns_come_from_whitelist_only():
    _, db = run({"items": [item("inv_streak", who="pe_fund", n=4, side="sell"), item("ma_ma", ma1="10", ma2="224", op="down")]})
    sql, params = db.queries[1]
    assert "pe_fund_ntby_tr_pbmn < 0" in sql and "neg = %s" in sql and 4 in params
    assert "t0.sma_10 < t0.sma_224 AND t1.sma_10 >= t1.sma_224" in sql


def test_same_ma_period_is_rejected():
    with pytest.raises(ScanError, match="같다"):
        run({"items": [item("ma_ma", ma1="20", ma2="20")]})


def test_disabled_condition_is_left_out():
    out, db = run({"items": [item("rsi", range={"max": 30}), {**item("value", range={"min": 1}), "on": False}],
                   "expression": "A"})
    assert "acml_tr_pbmn >= %s" not in db.queries[1][0]
    assert [u["on"] for u in out["used"]] == [True, False]
    with pytest.raises(ScanError, match="사용 체크된 조건이 없다"):
        run({"items": [{**item("rsi", range={"max": 30}), "on": False}]})


def test_target_excludes_and_market():
    out, db = run({"items": [item("rsi", range={"max": 30})],
                   "target": {"market": "KOSDAQ", "excludes": ["etf", "spac", "preferred", "halted", "warning"]}},
                  [row("005930"), row("069500"), row("493790")])
    sql, params = db.queries[1]
    assert "kosdaq_stock_info" in sql and "RIGHT(p0.short_code, 1) = '0'" in sql and "p0.acml_vol > 0" in sql
    assert "iscd_stat_cls_code, '') NOT IN (%s, %s, %s)" in sql and {"52", "53", "58"} <= set(params)
    assert [r["ticker"] for r in out["results"]] == ["005930"] and out["count"] == 1

    out, db = run({"items": [item("rsi", range={"max": 30})], "target": {"excludes": []}},
                  [row("005930"), row("069500")])
    assert out["count"] == 2 and "tb_kis_valuation_daily" not in db.queries[1][0]


@pytest.mark.parametrize("request_, message", [
    ({"items": []}, "하나 이상"),
    ({"items": [item("rsi", range={"max": 1})] * 21}, "20개까지"),
    ({"items": [item("rsi", range={"max": 1})], "target": {"market": "NASDAQ"}}, "market"),
    ({"items": [item("rsi", range={"max": 1})], "target": {"excludes": ["x"]}}, "excludes"),
    ({"items": [item("rsi", range={"max": 1})], "shift": 7}, "shift"),
    ({"items": [item("rsi", range={"max": 1})], "universe": ["005930' OR 1=1"]}, "종목코드"),
    ({"items": [item("rsi", range={"max": 1})], "universe": []}, "비어 있다"),
    ({"items": [item("rsi", range={"max": 1})], "sort": "p0.x"}, "sort"),
    ({"items": [item("rsi", range={"max": 1})], "limit": "10"}, "정수"),
])
def test_run_rejects_bad_requests(request_, message):
    db = FakeDB([DATES])
    with pytest.raises(ScanError, match=message):
        Scanner(MarketRepository(db)).conditions(request_)


def test_search_within_results_binds_universe():
    _, db = run({"items": [item("rsi", range={"max": 30})], "universe": ["005930", "000660"]})
    sql, params = db.queries[1]
    assert "p0.short_code IN (%s, %s)" in sql and "000660" in params


def test_not_enough_history_is_an_error():
    db = FakeDB([DATES[:5]])
    with pytest.raises(ScanError, match="과거 데이터가 부족"):
        Scanner(MarketRepository(db)).conditions({"items": [item("price_ma", ago=10)]})


def test_backtest_shift_reports_returns_and_benchmark():
    rows = [row("005930", now_close=121), row("000660", close=100, now_close=90)]
    names = [{"short_code": "005930", "korean_name": "삼성전자"}, {"short_code": "000660", "korean_name": "SK하이닉스"}]
    bench = [{"short_code": "005930", "ret": 2.0}, {"short_code": "000660", "ret": 1.0}, {"short_code": "069500", "ret": 50.0}]
    bench_names = [*names, {"short_code": "069500", "korean_name": "KODEX 200"}]
    out, db = run({"items": [item("rsi", range={"max": 30})], "shift": 5}, rows, names,
                  extra=[bench, bench_names, []])
    sql, params = db.queries[1]
    assert "pn.stck_bsop_date = %s" in sql and "2026-12-15" in params
    assert params[params.index("2026-12-15") + 1] == "2026-12-08", "기준일은 5영업일 전"
    assert out["trade_date"] == "20261208" and out["latest_date"] == "20261215"
    assert [r["ret_pct"] for r in out["results"]] == [10.0, -10.0]
    perf = out["perf"]
    assert (perf["avg"], perf["win_rate"], perf["bench_avg"], perf["bench_n"]) == (0.0, 50.0, 1.5, 2), \
        "벤치마크도 결과처럼 ETF(KODEX 200)를 뺀다"
    bench_sql, bench_params = db.queries[-3]
    assert "pn.stck_clpr IS NOT NULL" in bench_sql and "rsi_14" not in bench_sql, "벤치마크는 조건 없이 같은 대상 전체"


def test_new_listing_names_fall_back_to_daily_collection_list():
    out, db = run({"items": [item("rsi", range={"max": 30})]}, [row("0039P0"), row("005930")],
                  extra=[[{"short_code": "0039P0", "korean_name": "매드업"}]])
    assert [r["name"] for r in out["results"]] == ["매드업", "삼성전자"]
    sql, params = db.queries[4]
    assert "tb_daily_collection_stocks" in sql and params == ("0039P0",), "없는 코드만 다시 찾는다"


@pytest.mark.parametrize("request_", [
    {"items": [item("price_ma", dir=["up"])]},
    {"items": [item("rsi", range={"max": 30})], "target": {"excludes": [[1]]}},
    {"items": [item("rsi", range={"max": 30})], "sort": []},
    {"items": [item("rsi", range={"max": 30})], "shift": [5]},
])
def test_unhashable_values_are_422_not_500(request_):
    with pytest.raises(ScanError):
        Scanner(MarketRepository(FakeDB([DATES]))).conditions(request_)


def test_huge_number_is_scan_error_not_500():
    from agent.data.hts_conditions import _number

    with pytest.raises(ScanError):
        _number(10**400, "가격")
