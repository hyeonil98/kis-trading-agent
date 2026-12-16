"""finance_db 질의 — SQL 을 네트워크 없이 검사한다.

여기서 보려는 것은 두 가지다.
  1) 등락률을 DB 컬럼(prtt_rate, 적재가 비어 있다)이 아니라 전일 종가에서 계산하는가.
  2) 스크리너 조건이 화이트리스트 밖으로 새지 않는가 (SQL 조립 지점).
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from agent.data.db import DatabaseError
from agent.data.repository import SCREEN_CONDITIONS, MarketRepository


class FakeDB:
    """Database 대역. 질의 순서대로 준비된 결과를 돌려주고 SQL 을 기록한다."""

    def __init__(self, results: list[list[dict]] | None = None, *, configured: bool = True):
        self.results = list(results or [])
        self.configured = configured
        self.queries: list[tuple[str, tuple]] = []

    def query(self, sql: str, params=None, *, limit: int = 500) -> list[dict]:
        self.queries.append((" ".join(sql.split()), tuple(params or ())))
        if not self.results:
            return []
        return self.results.pop(0)

    def query_one(self, sql: str, params=None):
        rows = self.query(sql, params, limit=1)
        return rows[0] if rows else None

    def ping(self) -> bool:
        return self.configured


def repo_with(*results, configured: bool = True) -> tuple[MarketRepository, FakeDB]:
    db = FakeDB(list(results), configured=configured)
    return MarketRepository(db), db


# ── 종목 조회 ──


def test_find_stock_prefers_exact_code():
    repo, _ = repo_with(
        [{"short_code": "448330", "korean_name": "KODEX 삼성전자채권혼합"},
         {"short_code": "005930", "korean_name": "삼성전자"}],
        [],
    )
    rows = repo.find_stock("005930")
    assert rows[0]["ticker"] == "005930"
    assert rows[0]["market"] == "KOSPI"


def test_find_stock_does_not_expose_broken_market_cap():
    """*_stock_info 의 market_cap 은 적재가 깨져 있다 (삼성전자=9). 내보내면 안 된다."""
    repo, _ = repo_with([{"short_code": "005930", "korean_name": "삼성전자", "market_cap": 9}], [])
    assert "market_cap" not in repo.find_stock("삼성")[0]


def test_find_stock_empty_keyword_skips_query():
    repo, db = repo_with()
    assert repo.find_stock("  ") == []
    assert db.queries == []


def test_market_of():
    repo, _ = repo_with([], [{"hit": 1}])
    assert repo.market_of("247540") == "KOSDAQ"


# ── 일봉 ──


def test_daily_prices_computes_change_from_prev_close():
    rows = [
        {"stck_bsop_date": date(2026, 12, 8), "stck_oprc": 181500, "stck_hgpr": 187500,
         "stck_lwpr": 180300, "stck_clpr": 187300, "acml_vol": 1, "acml_tr_pbmn": 1},
        {"stck_bsop_date": date(2026, 12, 7), "stck_oprc": 191000, "stck_hgpr": 193900,
         "stck_lwpr": 183100, "stck_clpr": 186100, "acml_vol": 2, "acml_tr_pbmn": 2},
        {"stck_bsop_date": date(2026, 12, 4), "stck_oprc": 206000, "stck_hgpr": 212000,
         "stck_lwpr": 188400, "stck_clpr": 190900, "acml_vol": 3, "acml_tr_pbmn": 3},
    ]
    repo, db = repo_with(rows)
    candles = repo.daily_prices("005930", days=2)

    assert [c["date"] for c in candles] == ["2026-12-07", "2026-12-08"]
    # 186100 → 187300 = +0.64%
    assert candles[-1]["change_pct"] == 0.64
    # 190900 → 186100 = -2.51%
    assert candles[0]["change_pct"] == -2.51
    # 요청 일수보다 1건 더 읽는다 (첫 건의 등락률 계산용)
    assert db.queries[0][1][-1] == 3


def test_daily_prices_first_candle_has_null_change_when_no_prior():
    rows = [
        {"stck_bsop_date": date(2026, 12, 8), "stck_oprc": 1, "stck_hgpr": 1, "stck_lwpr": 1,
         "stck_clpr": 100, "acml_vol": 1, "acml_tr_pbmn": 1}
    ]
    repo, _ = repo_with(rows)
    candles = repo.daily_prices("005930", days=5)
    assert candles[0]["change_pct"] is None


def test_daily_prices_clamps_days():
    repo, db = repo_with([])
    repo.daily_prices("005930", days=9999)
    assert db.queries[0][1][-1] == 501


def test_daily_prices_end_date_is_bound():
    repo, db = repo_with([])
    repo.daily_prices("005930", days=5, end="2026-11-30")
    sql, params = db.queries[0]
    assert "stck_bsop_date <= %s" in sql
    assert params[1] == "2026-11-30"


# ── 지표·패턴 ──


def test_indicators_latest_row():
    repo, db = repo_with([{"stck_bsop_date": date(2026, 12, 8), "rsi_14": Decimal("44.62")}])
    row = repo.indicators("005930")
    assert row["rsi_14"] == 44.62  # Decimal → float
    assert row["stck_bsop_date"] == "2026-12-08"
    assert "ORDER BY stck_bsop_date DESC LIMIT 1" in db.queries[0][0]


def test_indicators_on_specific_date():
    repo, db = repo_with([{"stck_bsop_date": date(2026, 12, 1), "rsi_14": Decimal("50")}])
    repo.indicators("005930", on="2026-12-01")
    assert db.queries[0][1] == ("005930", "2026-12-01")


def test_candle_patterns_only_lists_active_flags():
    repo, _ = repo_with(
        [
            {
                "stck_bsop_date": date(2026, 12, 4),
                "candle_type": "BEARISH",
                "pattern_score": Decimal("0.6"),
                "trend_before": "UPTREND",
                "trade_signal": "SELL",
                "signal_strength": 3,
                "is_bearish_engulfing": 1,
                "is_hammer": 0,
                "is_doji": 0,
            }
        ]
    )
    rows = repo.candle_patterns("005930", days=1)
    assert rows[0]["patterns"] == ["bearish_engulfing"]
    assert rows[0]["score"] == 0.6


# ── 스크리너 ──


def screen_fixture(**kwargs):
    dates = [{"d": date(2026, 12, 8)}, {"d": date(2026, 12, 7)}]
    result_rows = [
        {
            "short_code": "005930",
            "stck_clpr": 187300,
            "prev_close": 186100,
            "change_pct": Decimal("0.64"),
            "acml_vol": 100,
            "acml_tr_pbmn": 200,
            "rsi_14": Decimal("44.62"),
            "volume_ratio": Decimal("120.5"),
            "sma_20": Decimal("190315"),
            "sma_60": Decimal("180000"),
            "sma_224": Decimal("150000"),
            "macd_cross": "NONE",
            "bb_position": Decimal("30"),
            "adx_14": Decimal("20"),
            "complex_pattern_score": Decimal("0.5"),
            "complex_signal": "BUY",
        }
    ]
    names = [{"short_code": "005930", "korean_name": "삼성전자"}]
    repo, db = repo_with(dates, result_rows, names, [])
    return repo.screen(**kwargs), db


def test_screen_uses_two_dates_for_change_calc():
    result, db = screen_fixture(conditions={"rsi_max": 45}, limit=5)
    sql, params = db.queries[1]
    assert "LAG(stck_clpr) OVER" in sql
    # CTE 파라미터(prev, today)가 WHERE 파라미터보다 먼저 온다
    assert params[0] == "2026-12-07"
    assert params[1] == "2026-12-08"
    assert params[2] == "2026-12-08"
    assert 45 in params
    assert result["trade_date"] == "2026-12-08"
    assert result["prev_trade_date"] == "2026-12-07"


def test_screen_results_are_named_and_typed():
    result, _ = screen_fixture(conditions={}, limit=5)
    row = result["results"][0]
    assert row["name"] == "삼성전자"
    assert row["change_pct"] == 0.64
    assert row["volume_ratio_pct"] == 120.5
    assert "volume_ratio_pct" in result["note"]


def test_screen_rejects_unknown_conditions_loudly():
    result, db = screen_fixture(conditions={"rsi_max": 45, "메롱": 1}, limit=5)
    assert result["rejected_conditions"] == ["메롱"]
    assert "메롱" not in db.queries[1][0]


def test_screen_flag_conditions_only_applied_when_true():
    _, db = screen_fixture(conditions={"macd_golden": False, "above_sma60": True}, limit=5)
    sql = db.queries[1][0]
    assert "macd_cross = 'GOLDEN'" not in sql
    assert "p.stck_clpr > t.sma_60" in sql


def test_screen_market_filter():
    _, db = screen_fixture(market="KOSDAQ", limit=5)
    assert "kosdaq_stock_info" in db.queries[1][0]


def test_screen_common_only_filters_code_shape():
    _, db = screen_fixture(limit=5)
    assert "REGEXP '^[0-9]{6}$'" in db.queries[1][0]


def test_screen_sort_whitelist_prevents_injection():
    _, db = screen_fixture(sort_by="1; DROP TABLE x", limit=5)
    sql = db.queries[1][0]
    assert "DROP TABLE" not in sql
    assert "ORDER BY t.volume_ratio DESC" in sql


def test_screen_limit_is_clamped():
    result, db = screen_fixture(limit=9999)
    assert db.queries[1][1][-1] <= 300  # limit*3 (ETF 과다조회분)
    assert result["count"] <= 100


def test_screen_excludes_etf_by_name():
    dates = [{"d": date(2026, 12, 8)}, {"d": date(2026, 12, 7)}]
    rows = [
        {"short_code": "069500", "stck_clpr": 1, "prev_close": 1, "change_pct": None,
         "acml_vol": 1, "acml_tr_pbmn": 1, "rsi_14": None, "volume_ratio": None,
         "sma_20": None, "sma_60": None, "sma_224": None, "macd_cross": None,
         "bb_position": None, "adx_14": None, "complex_pattern_score": None,
         "complex_signal": None},
        {"short_code": "005930", "stck_clpr": 1, "prev_close": 1, "change_pct": None,
         "acml_vol": 1, "acml_tr_pbmn": 1, "rsi_14": None, "volume_ratio": None,
         "sma_20": None, "sma_60": None, "sma_224": None, "macd_cross": None,
         "bb_position": None, "adx_14": None, "complex_pattern_score": None,
         "complex_signal": None},
    ]
    names = [
        {"short_code": "069500", "korean_name": "KODEX 200"},
        {"short_code": "005930", "korean_name": "삼성전자"},
    ]
    repo, _ = repo_with(dates, rows, names, [])
    result = repo.screen(exclude_etf=True, limit=10)
    assert [r["ticker"] for r in result["results"]] == ["005930"]


def test_screen_without_dates_raises():
    repo, _ = repo_with([])
    with pytest.raises(DatabaseError, match="영업일"):
        repo.screen()


def test_all_screen_conditions_documented():
    """조건 목록과 available_conditions 가 어긋나면 모델이 못 쓰는 조건이 생긴다."""
    result, _ = screen_fixture(limit=1)
    assert result["available_conditions"] == sorted(SCREEN_CONDITIONS)


# ── 백테스트 ──


def test_backtest_summary_groups():
    repo, db = repo_with(
        [
            {
                "strategy_id": "scoring",
                "trades": 4494,
                "avg_pnl_pct": Decimal("-0.118"),
                "win_rate": Decimal("36.65"),
                "worst_pct": Decimal("-31.243"),
                "best_pct": Decimal("31.136"),
                "first_date": date(2023, 1, 2),
                "last_date": date(2026, 9, 10),
            }
        ]
    )
    rows = repo.backtest_summary(days=1000)
    assert rows[0]["win_rate"] == 36.65
    assert rows[0]["first_date"] == "2023-01-02"
    assert "GROUP BY strategy_id" in db.queries[0][0]


def test_backtest_summary_filters_strategy():
    repo, db = repo_with([])
    repo.backtest_summary("custom_ma_cloud_volume")
    assert db.queries[0][1][1] == "custom_ma_cloud_volume"
