"""finance_db 질의 모음 — 에이전트가 쓰는 과거 데이터는 전부 여기를 거친다.

왜 KIS API 대신 DB 인가: KIS 일봉은 한 번에 100건, 분봉은 30건이고 유량 제한도 있다.
7백만 행 일봉과 7백만 행 기술지표가 이미 적재돼 있으니, 과거 구간은 DB 에서 읽고
'지금 값'만 KIS 에서 받는 게 빠르고 싸다.

SQL 은 전부 파라미터 바인딩이고, 스크리너의 조건도 **화이트리스트**에서만 조립한다.
모델이 만든 문자열이 SQL 에 직접 들어가는 경로는 없다.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from agent.data.db import Database, DatabaseError

logger = logging.getLogger("agent.repo")

#: 스크리너에서 쓸 수 있는 조건. 키는 모델에게 노출되는 이름이고, SQL 은 코드에만 있다.
#:
#: 주의 — daily_stock_prices.prtt_rate 는 배치가 채우지 않아 거의 전부 0 이다.
#: 등락률은 전 영업일 종가와 비교해 직접 계산한다(아래 CTE). 컬럼을 그대로 믿고
#: 조건을 걸면 필터가 조용히 전부 통과/전부 탈락한다.
SCREEN_CONDITIONS: dict[str, str] = {
    "rsi_min": "t.rsi_14 >= %s",
    "rsi_max": "t.rsi_14 <= %s",
    "close_min": "p.stck_clpr >= %s",
    "close_max": "p.stck_clpr <= %s",
    # volume_ratio 는 비율이 아니라 **퍼센트**다 (100 = 평균 거래량). 이름에 박아 둔다.
    "volume_ratio_min_pct": "t.volume_ratio >= %s",
    "change_pct_min": "p.change_pct >= %s",
    "change_pct_max": "p.change_pct <= %s",
    "above_sma20": "p.stck_clpr > t.sma_20",
    "below_sma20": "p.stck_clpr < t.sma_20",
    "above_sma60": "p.stck_clpr > t.sma_60",
    "above_sma224": "p.stck_clpr > t.sma_224",
    "ma224_breakout": "t.ma224_breakout = 1",
    "macd_golden": "t.macd_cross = 'GOLDEN'",
    "cloud_breakout_up": "t.cloud_breakout_up = 1",
    "below_sma60_above_cloud": "t.below_sma60_above_cloud = 1",
    "sangyaku_bullish": "t.sangyaku_bullish = 1",
    "bb_position_max": "t.bb_position <= %s",
    "bb_position_min": "t.bb_position >= %s",
    "adx_min": "t.adx_14 >= %s",
    "complex_signal": "t.complex_signal = %s",
    "value_min": "p.acml_tr_pbmn >= %s",
}
#: 값이 필요한 조건 (나머지는 플래그)
_VALUE_CONDITIONS = {
    key for key, sql in SCREEN_CONDITIONS.items() if "%s" in sql
}
_SORTABLE = {
    "volume_ratio": "t.volume_ratio",
    "change_pct": "p.change_pct",
    "rsi": "t.rsi_14",
    "value": "p.acml_tr_pbmn",
    "complex_score": "t.complex_pattern_score",
    "adx": "t.adx_14",
}

#: ETF·ETN 이름에 들어가는 브랜드. 종목코드만으로는 보통주와 구분할 수 없어
#: 이름으로 걸러낸다 (완벽하지 않지만 대부분을 잡는다).
_ETF_NAME_REGEX = "KODEX|TIGER|KBSTAR|ARIRANG|HANARO|ACE |SOL |PLUS |RISE |KIWOOM|KOSEF|TIMEFOLIO|파워|레버리지|인버스|선물|ETN"

_INDICATOR_COLUMNS = (
    "stck_bsop_date, sma_5, sma_10, sma_20, sma_60, sma_120, sma_224, "
    "ma224_breakout, ma224_breakout_pct, ma224_slope, rsi_14, rsi_signal, "
    "bb_upper_20, bb_middle_20, bb_lower_20, bb_width, bb_position, "
    "macd_line, macd_signal, macd_histogram, macd_cross, stoch_k, stoch_d, stoch_signal, "
    "volume_ma_5, volume_ma_20, volume_ratio, adx_14, cci_20, "
    "ichimoku_tenkan, ichimoku_kijun, cloud_top, cloud_bottom, price_vs_cloud, "
    "cloud_color, cloud_thickness, ichimoku_tk_cross, cloud_breakout_up, "
    "sangyaku_bullish, ma_aligned_above_cloud, complex_pattern_score, complex_signal"
)

_PATTERN_FLAGS = (
    "is_hammer", "is_inverted_hammer", "is_morning_star", "is_bullish_engulfing",
    "is_piercing_line", "is_bullish_harami", "is_three_white_soldiers",
    "is_marubozu_bullish", "is_shooting_star", "is_evening_star",
    "is_bearish_engulfing", "is_dark_cloud_cover", "is_three_black_crows",
    "is_hanging_man", "is_doji",
)


def _is_etf_name(name: str) -> bool:
    import re  # noqa: PLC0415 - 이 함수에서만 쓴다

    return bool(re.search(_ETF_NAME_REGEX, name, re.IGNORECASE))


def _as_date(value) -> str:
    if isinstance(value, (date, datetime)):
        return value.strftime("%Y-%m-%d")
    return str(value or "")


def _clean(row: dict) -> dict:
    """Decimal/date 를 JSON 으로 내보낼 수 있는 형태로."""
    out: dict = {}
    for key, value in row.items():
        if isinstance(value, (date, datetime)):
            out[key] = _as_date(value)
        elif hasattr(value, "quantize"):  # decimal.Decimal
            out[key] = float(value)
        else:
            out[key] = value
    return out


class MarketRepository:
    def __init__(self, db: Database):
        self.db = db

    @property
    def available(self) -> bool:
        return self.db.configured

    # ── 종목 기본정보 ──

    def find_stock(self, keyword: str, limit: int = 10) -> list[dict]:
        """종목코드 또는 종목명(부분일치)으로 찾는다."""
        keyword = (keyword or "").strip()
        if not keyword:
            return []
        rows: list[dict] = []
        for table, market in (("kospi_stock_info", "KOSPI"), ("kosdaq_stock_info", "KOSDAQ")):
            # market_cap / listed_shares 컬럼은 적재가 깨져 있다 (삼성전자 market_cap=9).
            # 시가총액이 필요하면 KIS 현재가의 hts_avls 를 쓸 것 — 여기서는 내보내지 않는다.
            sql = (
                f"SELECT short_code, korean_name FROM {table} "
                "WHERE short_code = %s OR korean_name LIKE %s "
                "LIMIT %s"
            )
            try:
                found = self.db.query(sql, (keyword, f"%{keyword}%", limit), limit=limit)
            except DatabaseError as exc:
                logger.warning("%s 조회 실패: %s", table, exc)
                continue
            for row in found:
                rows.append(
                    {
                        "ticker": str(row.get("short_code") or "").strip(),
                        "name": str(row.get("korean_name") or "").strip(),
                        "market": market,
                    }
                )
        # 정확히 일치하는 코드를 먼저
        rows.sort(key=lambda r: (r["ticker"] != keyword, r["name"]))
        return rows[:limit]

    def market_of(self, ticker: str) -> str:
        for table, market in (("kospi_stock_info", "KOSPI"), ("kosdaq_stock_info", "KOSDAQ")):
            try:
                row = self.db.query_one(
                    f"SELECT 1 AS hit FROM {table} WHERE short_code = %s LIMIT 1", (ticker,)
                )
            except DatabaseError:
                return ""
            if row:
                return market
        return ""

    # ── 가격 ──

    def daily_prices(self, ticker: str, days: int = 60, *, end: str | None = None) -> list[dict]:
        """일봉. 최신이 마지막에 오도록 오름차순으로 돌려준다.

        등락률은 DB 컬럼(prtt_rate)이 비어 있어 전일 종가로 직접 계산한다.
        그래서 요청한 일수보다 1건을 더 읽고, 계산에 쓴 뒤 버린다.
        """
        days = max(1, min(days, 500))
        params: list = [ticker]
        sql = (
            "SELECT stck_bsop_date, stck_oprc, stck_hgpr, stck_lwpr, stck_clpr, "
            "       acml_vol, acml_tr_pbmn "
            "FROM daily_stock_prices WHERE short_code = %s "
        )
        if end:
            sql += "AND stck_bsop_date <= %s "
            params.append(end)
        sql += "ORDER BY stck_bsop_date DESC LIMIT %s"
        params.append(days + 1)
        rows = [_clean(r) for r in self.db.query(sql, params, limit=days + 1)]
        rows.reverse()

        out: list[dict] = []
        for index, row in enumerate(rows):
            close = row["stck_clpr"] or 0
            prev = rows[index - 1]["stck_clpr"] if index else None
            change_pct = round((close - prev) / prev * 100, 2) if prev else None
            out.append(
                {
                    "date": row["stck_bsop_date"],
                    "open": row["stck_oprc"],
                    "high": row["stck_hgpr"],
                    "low": row["stck_lwpr"],
                    "close": close,
                    "volume": row["acml_vol"],
                    "value": row["acml_tr_pbmn"],
                    "change_pct": change_pct,
                }
            )
        return out[-days:] if len(out) > days else out

    def last_trading_date(self) -> str:
        row = self.db.query_one("SELECT MAX(stck_bsop_date) AS d FROM tb_technical_indicators")
        return _as_date(row.get("d")) if row else ""

    def recent_trading_dates(self, count: int = 2) -> list[str]:
        """최근 영업일 N개(내림차순). 스크리너가 전일 종가를 잡는 데 쓴다."""
        rows = self.db.query(
            "SELECT DISTINCT stck_bsop_date AS d FROM daily_stock_prices "
            "ORDER BY d DESC LIMIT %s",
            (max(1, count),),
            limit=count,
        )
        return [_as_date(r["d"]) for r in rows]

    # ── 지표·패턴 ──

    def indicators(self, ticker: str, *, on: str | None = None) -> dict | None:
        """기술적 지표 1행. on 을 주지 않으면 가장 최근 영업일."""
        params: list = [ticker]
        sql = f"SELECT {_INDICATOR_COLUMNS} FROM tb_technical_indicators WHERE short_code = %s "
        if on:
            sql += "AND stck_bsop_date = %s "
            params.append(on)
        sql += "ORDER BY stck_bsop_date DESC LIMIT 1"
        row = self.db.query_one(sql, params)
        return _clean(row) if row else None

    def indicator_history(self, ticker: str, days: int = 20) -> list[dict]:
        days = max(1, min(days, 120))
        rows = self.db.query(
            "SELECT stck_bsop_date, rsi_14, macd_histogram, volume_ratio, bb_position, "
            "       sma_20, sma_60, complex_pattern_score, complex_signal "
            "FROM tb_technical_indicators WHERE short_code = %s "
            "ORDER BY stck_bsop_date DESC LIMIT %s",
            (ticker, days),
            limit=days,
        )
        return [_clean(r) for r in reversed(rows)]

    def candle_patterns(self, ticker: str, days: int = 10) -> list[dict]:
        """캔들 패턴. 켜진 플래그만 골라 요약한다 (플래그가 20개가 넘어 전부 보내면 소음이다)."""
        days = max(1, min(days, 60))
        flags = ", ".join(_PATTERN_FLAGS)
        rows = self.db.query(
            f"SELECT stck_bsop_date, candle_type, pattern_score, trend_before, "
            f"       trade_signal, signal_strength, {flags} "
            "FROM tb_candle_patterns WHERE short_code = %s "
            "ORDER BY stck_bsop_date DESC LIMIT %s",
            (ticker, days),
            limit=days,
        )
        out = []
        for row in rows:
            row = _clean(row)
            patterns = [name[3:] for name in _PATTERN_FLAGS if row.get(name)]
            out.append(
                {
                    "date": row["stck_bsop_date"],
                    "candle": row.get("candle_type"),
                    "patterns": patterns,
                    "score": row.get("pattern_score"),
                    "trend_before": row.get("trend_before"),
                    "signal": row.get("trade_signal"),
                    "strength": row.get("signal_strength"),
                }
            )
        return out

    # ── 스크리너 ──

    def screen(
        self,
        conditions: dict | None = None,
        *,
        market: str = "ALL",
        on: str | None = None,
        sort_by: str = "volume_ratio",
        descending: bool = True,
        limit: int = 20,
        exclude_etf: bool = True,
        common_only: bool = True,
    ) -> dict:
        """지표+가격 조건으로 종목을 고른다.

        conditions 의 키는 SCREEN_CONDITIONS 에 있는 것만 받는다. 모르는 키는
        조용히 버리지 않고 rejected 로 돌려준다 — 모델이 오타를 알아야 고칠 수 있다.
        """
        conditions = conditions or {}
        limit = max(1, min(limit, 100))

        if on:
            dates = [d for d in self.recent_trading_dates(30) if d <= on]
            trade_date = dates[0] if dates else ""
            prev_date = dates[1] if len(dates) > 1 else ""
        else:
            recent = self.recent_trading_dates(2)
            trade_date = recent[0] if recent else ""
            prev_date = recent[1] if len(recent) > 1 else ""
        if not trade_date:
            raise DatabaseError("기준 영업일을 찾지 못했다 (daily_stock_prices 가 비어 있다)")

        where = ["p.stck_bsop_date = %s"]
        params: list = [trade_date]
        rejected: list[str] = []

        for key, value in conditions.items():
            sql = SCREEN_CONDITIONS.get(key)
            if sql is None:
                rejected.append(key)
                continue
            if key in _VALUE_CONDITIONS:
                where.append(sql)
                params.append(value)
            elif value:  # 플래그 조건은 참일 때만 붙인다
                where.append(sql)

        market = (market or "ALL").upper()
        market_tables = {"KOSPI": "kospi_stock_info", "KOSDAQ": "kosdaq_stock_info"}
        if market in market_tables:
            where.append(f"p.short_code IN (SELECT short_code FROM {market_tables[market]})")

        if common_only:
            # ELW·신주인수권 등은 코드에 영문이 섞인다. 6자리 숫자만 남긴다.
            where.append("p.short_code REGEXP '^[0-9]{6}$'")

        order_col = _SORTABLE.get(sort_by, _SORTABLE["volume_ratio"])
        # 등락률은 전 영업일 종가와 비교해 계산한다 (prtt_rate 컬럼은 비어 있다).
        # 두 날짜만 슬라이스한 뒤 LAG 로 전일 종가를 붙이므로 비용이 작다.
        sql = (
            "WITH px AS ("
            "  SELECT short_code, stck_bsop_date, stck_clpr, acml_vol, acml_tr_pbmn,"
            "         LAG(stck_clpr) OVER (PARTITION BY short_code ORDER BY stck_bsop_date)"
            "           AS prev_close"
            "  FROM daily_stock_prices WHERE stck_bsop_date IN (%s, %s)"
            "), p AS ("
            "  SELECT *, CASE WHEN prev_close > 0"
            "      THEN ROUND((stck_clpr - prev_close) / prev_close * 100, 2) END AS change_pct"
            "  FROM px"
            ") "
            "SELECT p.short_code, p.stck_clpr, p.prev_close, p.change_pct, "
            "       p.acml_vol, p.acml_tr_pbmn, "
            "       t.rsi_14, t.volume_ratio, t.sma_20, t.sma_60, t.sma_224, "
            "       t.macd_cross, t.bb_position, t.adx_14, "
            "       t.complex_pattern_score, t.complex_signal "
            "FROM p JOIN tb_technical_indicators t "
            "  ON t.short_code = p.short_code AND t.stck_bsop_date = p.stck_bsop_date "
            f"WHERE {' AND '.join(where)} "
            f"ORDER BY {order_col} {'DESC' if descending else 'ASC'} "
            "LIMIT %s"
        )
        # CTE 파라미터(prev_date, trade_date)가 WHERE 파라미터보다 먼저 온다.
        over_fetch = limit * 3 if exclude_etf else limit
        query_params = [prev_date or trade_date, trade_date, *params, over_fetch]
        rows = [_clean(r) for r in self.db.query(sql, query_params, limit=over_fetch)]

        names = self._names([r["short_code"] for r in rows])
        results = []
        for row in rows:
            name = names.get(row["short_code"], "")
            if exclude_etf and name and _is_etf_name(name):
                continue
            results.append(
                {
                    "ticker": row["short_code"],
                    "name": name,
                    "close": row["stck_clpr"],
                    "prev_close": row["prev_close"],
                    "change_pct": row["change_pct"],
                    "volume": row["acml_vol"],
                    "value": row["acml_tr_pbmn"],
                    "rsi_14": row["rsi_14"],
                    "volume_ratio_pct": row["volume_ratio"],
                    "sma_20": row["sma_20"],
                    "sma_60": row["sma_60"],
                    "macd_cross": row["macd_cross"],
                    "bb_position": row["bb_position"],
                    "adx_14": row["adx_14"],
                    "complex_score": row["complex_pattern_score"],
                    "complex_signal": row["complex_signal"],
                }
            )
            if len(results) >= limit:
                break

        return {
            "trade_date": trade_date,
            "prev_trade_date": prev_date,
            "market": market,
            "count": len(results),
            "results": results,
            "rejected_conditions": rejected,
            "available_conditions": sorted(SCREEN_CONDITIONS),
            "note": "volume_ratio_pct 는 퍼센트다 (100 = 평균 거래량)",
        }

    def _names(self, tickers: list[str]) -> dict[str, str]:
        if not tickers:
            return {}
        placeholders = ", ".join(["%s"] * len(tickers))
        out: dict[str, str] = {}
        for table in ("kospi_stock_info", "kosdaq_stock_info"):
            try:
                rows = self.db.query(
                    f"SELECT short_code, korean_name FROM {table} "
                    f"WHERE short_code IN ({placeholders})",
                    tickers,
                    limit=len(tickers),
                )
            except DatabaseError:
                continue
            for row in rows:
                code = str(row.get("short_code") or "").strip()
                if code and code not in out:
                    out[code] = str(row.get("korean_name") or "").strip()
        # 신규 상장(영숫자 코드 등)은 종목 정보 테이블에 늦게 들어온다 — 일일 수집 목록에서 보충
        missing = [t for t in tickers if t not in out]
        if missing:
            try:
                rows = self.db.query(
                    "SELECT short_code, korean_name FROM tb_daily_collection_stocks "
                    f"WHERE short_code IN ({', '.join(['%s'] * len(missing))}) ORDER BY idx DESC",
                    missing,
                    limit=len(missing) * 4,
                )
            except DatabaseError:
                rows = []
            for row in rows:
                code = str(row.get("short_code") or "").strip()
                if code and code not in out and row.get("korean_name"):
                    out[code] = str(row["korean_name"]).strip()
        return out

    # ── 백테스트 성과 ──

    def backtest_summary(self, strategy_id: str | None = None, days: int = 365) -> list[dict]:
        """tb_backtest_results 집계 — 전략별 승률·평균손익."""
        since = (datetime.now() - timedelta(days=max(1, days))).strftime("%Y-%m-%d")
        params: list = [since]
        sql = (
            "SELECT strategy_id, COUNT(*) AS trades, "
            "       ROUND(AVG(pnl_rate), 3) AS avg_pnl_pct, "
            "       ROUND(SUM(CASE WHEN pnl_rate > 0 THEN 1 ELSE 0 END) / COUNT(*) * 100, 2) AS win_rate, "
            "       ROUND(MIN(pnl_rate), 3) AS worst_pct, ROUND(MAX(pnl_rate), 3) AS best_pct, "
            "       MIN(buy_date) AS first_date, MAX(buy_date) AS last_date "
            "FROM tb_backtest_results WHERE buy_date >= %s "
        )
        if strategy_id:
            sql += "AND strategy_id = %s "
            params.append(strategy_id)
        sql += "GROUP BY strategy_id ORDER BY trades DESC LIMIT 20"
        return [_clean(r) for r in self.db.query(sql, params, limit=20)]
