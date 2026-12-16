"""HTS [0150] 조건검색 엔진 — 파라미터 조건 · 수식 · 대상변경 · 결과내검색 · 성과검증.

HTS 조건검색의 구성:
  조건 트리(분류 → 지표) → 지표마다 설정(기준봉 N봉전, 기간, 기준값, 돌파 방향, N봉 이내 발생)
  → 조건 목록 A, B, C … (최대 20) → 수식 `A and (B or !C)` → 대상변경(시장·제외 종목) → 검색.

데이터는 장 마감 후 배치(daily_stock_prices · tb_technical_indicators · tb_candle_patterns ·
tb_kis_investor_daily · tb_kis_valuation_daily)다. 주기는 HTS 의 [일] 봉만 있다.

SQL 안전 — 화면은 조건 id 와 파라미터 값만 보낸다.
  · 컬럼·테이블 이름은 이 파일의 화이트리스트 사전에서만 나온다 (선택지 값 → 컬럼 이름)
  · 숫자 값과 날짜는 전부 바인딩 파라미터(%s)다. 정수도 SQL 에 끼워 넣지 않는다
  · 수식은 토큰 단위로 파싱해 다시 쓴다 — 문자열을 그대로 SQL 에 넣지 않는다
"""
from __future__ import annotations

import math
import re
import statistics
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from agent.errors import AgentError


class ScanError(AgentError):
    """잘못된 검색 요청 (사용자가 고칠 수 있는 오류)."""


MAX_ITEMS = 20
MAX_AGO = 20
MAX_WITHIN = 10
TAGS = "ABCDEFGHIJKLMNOPQRST"

# ══════════════════════════════ 파라미터 ══════════════════════════════


@dataclass(frozen=True)
class Param:
    name: str
    kind: str                     # choice | int | num | range
    label: str = ""
    choices: tuple = ()           # ((값, 표시), ...)
    default: Any = None
    min: float | None = None
    max: float | None = None
    unit: str = ""
    step: float = 1

    def spec(self) -> dict:
        out = {"name": self.name, "kind": self.kind, "label": self.label, "unit": self.unit, "step": self.step}
        if self.choices:
            out["choices"] = [{"value": v, "label": lb} for v, lb in self.choices]
        if self.default is not None:
            out["default"] = self.default
        if self.min is not None:
            out["min"] = self.min
        if self.max is not None:
            out["max"] = self.max
        return out

    def validate(self, raw, cond_label: str):
        what = f"{cond_label} · {self.label or self.name}"
        if self.kind == "choice":
            value = self.default if raw is None else raw
            if not isinstance(value, (str, int, float)) or value not in {v for v, _ in self.choices}:
                raise ScanError(f"{what}: 선택지에 없는 값 {raw!r}")
            return value
        if self.kind == "int":
            value = self.default if raw in (None, "") else raw
            number = _number(value, what)
            if number != int(number):
                raise ScanError(f"{what}: 정수여야 한다")
            number = int(number)
            if (self.min is not None and number < self.min) or (self.max is not None and number > self.max):
                raise ScanError(f"{what}: {self.min:g}~{self.max:g} 사이여야 한다 ({number})")
            return number
        if self.kind == "num":
            value = self.default if raw in (None, "") else raw
            return _number(value, what)
        # range: {"min": .., "max": ..} — 하나는 있어야 한다
        raw = raw if isinstance(raw, dict) else {}
        lo, hi = raw.get("min"), raw.get("max")
        lo = None if lo in (None, "") else _number(lo, f"{what} 하한")
        hi = None if hi in (None, "") else _number(hi, f"{what} 상한")
        if lo is None and hi is None:
            raise ScanError(f"{what}: 하한이나 상한 중 하나는 있어야 한다")
        if lo is not None and hi is not None and lo > hi:
            raise ScanError(f"{what}: 하한({lo:g})이 상한({hi:g})보다 크다")
        return {"min": lo, "max": hi}

    def text(self, value) -> str:
        if self.kind == "choice":
            return dict(self.choices).get(value, str(value))
        if self.kind == "range":
            lo, hi = value["min"], value["max"]
            if hi is None:
                return f"{lo:g}{self.unit} 이상"
            if lo is None:
                return f"{hi:g}{self.unit} 이하"
            return f"{lo:g}{self.unit} ~ {hi:g}{self.unit}"
        return f"{value:g}" if isinstance(value, float) else str(value)


def _number(value, what: str) -> float:
    if isinstance(value, bool):
        raise ScanError(f"{what}: 숫자가 아니다")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ScanError(f"{what}: 숫자가 아니다 ({value!r})") from None
    if not math.isfinite(number):
        raise ScanError(f"{what}: 유한한 숫자여야 한다")
    return number


AGO = Param("ago", "int", "기준봉", default=0, min=0, max=MAX_AGO, unit="봉전")
WITHIN = Param("within", "int", "발생 구간", default=1, min=1, max=MAX_WITHIN, unit="봉 이내")


def _range(unit: str = "", step: float = 1, label: str = "범위") -> Param:
    return Param("range", "range", label, unit=unit, step=step)


MA_CHOICES = tuple((str(n), f"{n}") for n in (5, 10, 20, 60, 120, 224))
MA_COL = {str(n): f"sma_{n}" for n in (5, 10, 20, 60, 120, 224)}
N_CHOICES = tuple((str(n), f"{n}") for n in (5, 10, 20, 60, 120, 250))
CMP = (("above", "위"), ("below", "아래"), ("up", "상향돌파"), ("down", "하향돌파"))
CMP_CROSS = (("above", "위"), ("below", "아래"), ("up", "골든크로스"), ("down", "데드크로스"))
WHO = (("frgn", "외국인"), ("orgn", "기관계"), ("prsn", "개인"), ("fund", "연기금"), ("ivtr", "투신"),
       ("pe_fund", "사모펀드"))
WHO_COL = {"frgn": "frgn_ntby_tr_pbmn", "orgn": "orgn_ntby_tr_pbmn", "prsn": "prsn_ntby_tr_pbmn",
           "fund": "fund_ntby_tr_pbmn", "ivtr": "ivtr_ntby_tr_pbmn", "pe_fund": "pe_fund_ntby_tr_pbmn"}
#: 캔들 패턴: 값 → (표시, 컬럼, 앞선 추세 요구) — 모양이 같은 패턴은 추세로 가른다
PATTERNS = {
    "hammer": ("망치형", "is_hammer", "DOWNTREND"),
    "inverted_hammer": ("역망치형", "is_inverted_hammer", "DOWNTREND"),
    "morning_star": ("샛별형", "is_morning_star", None),
    "bullish_engulfing": ("상승장악형", "is_bullish_engulfing", None),
    "piercing": ("관통형", "is_piercing_line", None),
    "bullish_harami": ("상승잉태형", "is_bullish_harami", None),
    "three_white": ("적삼병", "is_three_white_soldiers", None),
    "marubozu": ("장대양봉", "is_marubozu_bullish", None),
    "shooting_star": ("유성형", "is_shooting_star", "UPTREND"),
    "hanging_man": ("교수형", "is_hanging_man", "UPTREND"),
    "evening_star": ("석별형", "is_evening_star", None),
    "bearish_engulfing": ("하락장악형", "is_bearish_engulfing", None),
    "dark_cloud": ("흑운형", "is_dark_cloud_cover", None),
    "three_black": ("흑삼병", "is_three_black_crows", None),
    "doji": ("도지", "is_doji", None),
}

# ══════════════════════════════ SQL 조립기 ══════════════════════════════

_FRAMES = {   # 별칭 접두 → (테이블, 날짜 컬럼)
    "p": ("daily_stock_prices", "stck_bsop_date"),
    "t": ("tb_technical_indicators", "stck_bsop_date"),
    "c": ("tb_candle_patterns", "stck_bsop_date"),
    "i": ("tb_kis_investor_daily", "trade_date"),
}


class Q:
    """한 번의 검색 SQL 을 조립한다. k봉전 = 기준일에서 k 영업일 전 (성과검증이면 shift 만큼 더 과거)."""

    def __init__(self, dates: list[str], shift: int = 0):
        self.dates = dates
        self.shift = shift
        self.joins: list[str] = []
        self.params: list = []
        self._frames: dict[tuple[str, int], str] = {("p", 0): "p0"}
        self._n = 0
        self._val: str | None = None

    def day(self, k: int) -> str:
        i = k + self.shift
        if i >= len(self.dates):
            raise ScanError(f"과거 데이터가 부족하다 ({i}영업일 전까지 필요)")
        return self.dates[i]

    def _frame(self, kind: str, k: int) -> str:
        key = (kind, k)
        if key not in self._frames:
            table, col = _FRAMES[kind]
            alias = f"{kind}{k}"
            self.joins.append(f"LEFT JOIN {table} {alias} ON {alias}.short_code = p0.short_code AND {alias}.{col} = %s")
            self.params.append(self.day(k))
            self._frames[key] = alias
        return self._frames[key]

    def p(self, k: int) -> str:
        return self._frame("p", k)

    def t(self, k: int) -> str:
        return self._frame("t", k)

    def c(self, k: int) -> str:
        return self._frame("c", k)

    def i(self, k: int) -> str:
        return self._frame("i", k)

    def close(self, k: int) -> str:
        return f"{self.p(k)}.stck_clpr"

    def change(self, k: int) -> str:
        a, b = self.close(k), self.close(k + 1)
        return f"(({a} - {b}) / NULLIF({b}, 0) * 100)"

    def derived(self, sql: str, params: list) -> str:
        """종목별 집계 서브쿼리를 붙이고 별칭을 돌려준다 (short_code 로 조인)."""
        self._n += 1
        alias = f"a{self._n}"
        self.joins.append(f"LEFT JOIN ({sql}) {alias} ON {alias}.short_code = p0.short_code")
        self.params.extend(params)
        return alias

    def val(self) -> str:
        """종목별 최근 투자지표 (PER·PBR·시총·외국인소진율·종목상태). 전 종목 갱신은 주 1회다."""
        if self._val is None:
            base = self.day(0)
            start = (date.fromisoformat(base) - timedelta(days=21)).isoformat()
            self._val = self.derived(
                "SELECT v.short_code, v.per, v.pbr, v.hts_avls, v.hts_frgn_ehrt, v.iscd_stat_cls_code "
                "FROM tb_kis_valuation_daily v JOIN ("
                "  SELECT short_code, MAX(base_date) AS d FROM tb_kis_valuation_daily"
                "  WHERE base_date BETWEEN %s AND %s GROUP BY short_code"
                ") m ON m.short_code = v.short_code AND m.d = v.base_date",
                [start, base],
            )
        return self._val


Built = tuple[str, list, "str | None"]   # (참/거짓 식, 바인딩 값, 결과에 보일 값 식)


def _bounds(expr: str, rng: dict, scale: float = 1.0) -> tuple[str, list]:
    bits, params = [], []
    if rng["min"] is not None:
        bits.append(f"{expr} >= %s")
        params.append(rng["min"] * scale)
    if rng["max"] is not None:
        bits.append(f"{expr} <= %s")
        params.append(rng["max"] * scale)
    return " AND ".join(bits), params


def _within(q: Q, a: dict, one: Callable[[int], tuple[str, list]]) -> tuple[str, list]:
    """기준봉부터 N봉 안에 한 번이라도 참 (HTS 'N봉 이내 발생')."""
    parts, params = [], []
    for k in range(a["ago"], a["ago"] + a.get("within", 1)):
        sql, ps = one(k)
        parts.append(f"({sql})")
        params.extend(ps)
    return " OR ".join(parts), params


def _compare(q: Q, a: dict, left: Callable[[int], str], right: Callable[[int], str], op: str) -> tuple[str, list]:
    def one(k: int) -> tuple[str, list]:
        lk, rk = left(k), right(k)
        if op == "above":
            return f"{lk} > {rk}", []
        if op == "below":
            return f"{lk} < {rk}", []
        lp, rp = left(k + 1), right(k + 1)
        if op == "up":
            return f"{lk} > {rk} AND {lp} <= {rp}", []
        return f"{lk} < {rk} AND {lp} >= {rp}", []
    return _within(q, a, one)


def _vs_value(q: Q, a: dict, left: Callable[[int], str], value: float, op: str) -> tuple[str, list]:
    def one(k: int) -> tuple[str, list]:
        lk = left(k)
        if op == "above":
            return f"{lk} > %s", [value]
        if op == "below":
            return f"{lk} < %s", [value]
        lp = left(k + 1)
        if op == "up":
            return f"{lk} > %s AND {lp} <= %s", [value, value]
        return f"{lk} < %s AND {lp} >= %s", [value, value]
    return _within(q, a, one)


def _range_at(q: Q, a: dict, expr: Callable[[int], str], scale: float = 1.0) -> Built:
    def one(k: int) -> tuple[str, list]:
        return _bounds(expr(k), a["range"], scale)
    sql, params = _within(q, a, one)
    return sql, params, expr(a["ago"]) if scale == 1 else f"({expr(a['ago'])}) / {scale:.0f}"


# ══════════════════════════════ 조건 카탈로그 ══════════════════════════════


@dataclass(frozen=True)
class Cond:
    id: str
    group: str                       # 대분류
    sub: str                         # 중분류
    label: str
    sentence: str                    # "{ago}봉전 종가가 {ma}일 이동평균 {op}" — 화면이 이 문장에 입력칸을 끼운다
    params: tuple[Param, ...]
    build: Callable[[Q, dict], Built]
    value: str = ""                  # 결과 표 열 이름 (값 식이 있을 때)
    unit: str = ""
    hint: str = ""


def _ma(q: Q, k: int, n: str) -> str:
    return f"{q.t(k)}.{MA_COL[n]}"


def _build_new_high(q: Q, a: dict) -> Built:
    k, n = a["ago"], int(a["n"])
    agg = q.derived(
        "SELECT short_code, MAX(stck_hgpr) AS hi, MIN(stck_lwpr) AS lo, COUNT(*) AS cnt "
        "FROM daily_stock_prices WHERE stck_bsop_date BETWEEN %s AND %s GROUP BY short_code",
        [q.day(k + n), q.day(k + 1)],
    )
    if a["mode"] == "high":
        return f"{q.close(k)} > {agg}.hi AND {agg}.cnt >= %s", [n], f"{agg}.hi"
    return f"{q.close(k)} < {agg}.lo AND {agg}.cnt >= %s", [n], f"{agg}.lo"


def _build_high_ratio(q: Q, a: dict) -> Built:
    k, n = a["ago"], int(a["n"])
    agg = q.derived(
        "SELECT short_code, MAX(stck_hgpr) AS hi, MIN(stck_lwpr) AS lo "
        "FROM daily_stock_prices WHERE stck_bsop_date BETWEEN %s AND %s GROUP BY short_code",
        [q.day(k + n - 1), q.day(k)],
    )
    ref = f"{agg}.hi" if a["ref"] == "high" else f"{agg}.lo"
    expr = f"({q.close(k)} / NULLIF({ref}, 0) * 100)"
    sql, params = _bounds(expr, a["range"])
    return sql, params, expr


def _build_streak(q: Q, a: dict) -> Built:
    k, n = a["ago"], a["n"]
    agg = q.derived(
        "SELECT short_code, SUM(CASE WHEN stck_clpr > pc THEN 1 ELSE 0 END) AS up, "
        "       SUM(CASE WHEN stck_clpr < pc THEN 1 ELSE 0 END) AS dn "
        "FROM (SELECT short_code, stck_bsop_date, stck_clpr, "
        "             LAG(stck_clpr) OVER (PARTITION BY short_code ORDER BY stck_bsop_date) AS pc "
        "      FROM daily_stock_prices WHERE stck_bsop_date BETWEEN %s AND %s) x "
        "WHERE stck_bsop_date >= %s GROUP BY short_code",
        [q.day(k + n), q.day(k), q.day(k + n - 1)],
    )
    col = "up" if a["dir"] == "up" else "dn"
    return f"{agg}.{col} = %s", [n], f"{agg}.{col}"


def _build_avg_value(q: Q, a: dict) -> Built:
    k, n = a["ago"], int(a["n"])
    agg = q.derived(
        "SELECT short_code, AVG(acml_tr_pbmn) AS v, COUNT(*) AS cnt FROM daily_stock_prices "
        "WHERE stck_bsop_date BETWEEN %s AND %s GROUP BY short_code",
        [q.day(k + n - 1), q.day(k)],
    )
    sql, params = _bounds(f"{agg}.v", a["range"], 1e8)
    return sql, params, f"{agg}.v / 100000000"


def _build_aligned(q: Q, a: dict) -> Built:
    periods = a["set"].split("_")
    def one(k: int) -> tuple[str, list]:
        cols = [_ma(q, k, n) for n in periods]
        sign = ">" if a["dir"] == "up" else "<"
        return " AND ".join(f"{x} {sign} {y}" for x, y in zip(cols, cols[1:], strict=False)), []
    sql, params = _within(q, a, one)
    return sql, params, None


def _build_ma_ma(q: Q, a: dict) -> Built:
    if a["ma1"] == a["ma2"]:
        raise ScanError("이동평균 비교: 두 기간이 같다")
    sql, params = _compare(q, a, lambda k: _ma(q, k, a["ma1"]), lambda k: _ma(q, k, a["ma2"]), a["op"])
    return sql, params, None


def _build_ma_slope(q: Q, a: dict) -> Built:
    def one(k: int) -> tuple[str, list]:
        sign = ">" if a["dir"] == "up" else "<"
        return f"{_ma(q, k, a['ma'])} {sign} {_ma(q, k + 1, a['ma'])}", []
    sql, params = _within(q, a, one)
    return sql, params, None


def _build_pattern(q: Q, a: dict) -> Built:
    _, col, trend = PATTERNS[a["pattern"]]
    def one(k: int) -> tuple[str, list]:
        alias = q.c(k)
        if trend:
            return f"{alias}.{col} = 1 AND {alias}.trend_before = %s", [trend]
        return f"{alias}.{col} = 1", []
    sql, params = _within(q, a, one)
    return sql, params, None


def _build_inv_streak(q: Q, a: dict) -> Built:
    k, n = a["ago"], a["n"]
    col = WHO_COL[a["who"]]
    agg = q.derived(
        f"SELECT short_code, SUM(CASE WHEN {col} > 0 THEN 1 ELSE 0 END) AS pos, "
        f"       SUM(CASE WHEN {col} < 0 THEN 1 ELSE 0 END) AS neg "
        "FROM tb_kis_investor_daily WHERE trade_date BETWEEN %s AND %s GROUP BY short_code",
        [q.day(k + n - 1), q.day(k)],
    )
    side = "pos" if a["side"] == "buy" else "neg"
    return f"{agg}.{side} = %s", [n], f"{agg}.{side}"


def _build_inv_sum(q: Q, a: dict) -> Built:
    k, n = a["ago"], a["n"]
    col = WHO_COL[a["who"]]
    agg = q.derived(
        f"SELECT short_code, SUM({col}) AS v FROM tb_kis_investor_daily "
        "WHERE trade_date BETWEEN %s AND %s GROUP BY short_code",
        [q.day(k + n - 1), q.day(k)],
    )
    sql, params = _bounds(f"{agg}.v", a["range"], 100)       # 백만원 단위 → 억원 입력
    return sql, params, f"{agg}.v / 100"


def _val_range(col: str, scale: float = 1.0) -> Callable[[Q, dict], Built]:
    def build(q: Q, a: dict) -> Built:
        expr = f"{q.val()}.{col}"
        sql, params = _bounds(expr, a["range"], scale)
        return sql, params, expr
    return build


def _bb_line(q: Q, k: int, line: str) -> str:
    return f"{q.t(k)}.bb_{line}_20"


_ICHI_LINE = {"tenkan": "ichimoku_tenkan", "kijun": "ichimoku_kijun"}

_LIST: tuple[Cond, ...] = (
    # ── 시세분석 ──
    Cond("price", "시세분석", "가격", "주가범위", "{ago}봉전 종가가 {range}", (AGO, _range("원", 100)),
         lambda q, a: _range_at(q, {**a, "within": 1}, q.close), "종가", "원"),
    Cond("change", "시세분석", "가격", "등락률", "{ago}봉전 등락률(전일 종가 대비)이 {range}",
         (AGO, _range("%", 0.5)), lambda q, a: _range_at(q, {**a, "within": 1}, q.change), "등락률", "%"),
    Cond("body", "시세분석", "가격", "시가 대비 등락률", "{ago}봉전 시가 대비 종가 등락률이 {range}",
         (AGO, _range("%", 0.5)),
         lambda q, a: _range_at(q, {**a, "within": 1},
                                lambda k: f"(({q.p(k)}.stck_clpr - {q.p(k)}.stck_oprc) / NULLIF({q.p(k)}.stck_oprc, 0) * 100)"),
         "시가대비", "%", "양수면 양봉 (몸통 크기)"),
    Cond("gap", "시세분석", "가격", "시가 갭", "{ago}봉전 시가가 전일 종가 대비 {range}",
         (AGO, _range("%", 0.5)),
         lambda q, a: _range_at(q, {**a, "within": 1},
                                lambda k: f"(({q.p(k)}.stck_oprc - {q.close(k + 1)}) / NULLIF({q.close(k + 1)}, 0) * 100)"),
         "갭", "%", "양수 = 갭 상승, 음수 = 갭 하락"),
    Cond("new_high", "시세분석", "가격", "N봉 신고가·신저가", "{ago}봉전 종가가 직전 {n}봉 {mode}",
         (AGO, Param("n", "choice", "기간", N_CHOICES, "20"),
          Param("mode", "choice", "구분", (("high", "최고가 돌파 (신고가)"), ("low", "최저가 이탈 (신저가)")), "high")),
         _build_new_high, "직전 고/저", "원", "250봉 ≈ 52주. 상장 기간이 모자라면 제외. 250봉은 몇 초 걸린다"),
    Cond("high_ratio", "시세분석", "가격", "기간 고가·저가 대비", "{ago}봉전 종가가 최근 {n}봉 {ref} 대비 {range}",
         (AGO, Param("n", "choice", "기간", N_CHOICES, "250"),
          Param("ref", "choice", "기준", (("high", "최고가"), ("low", "최저가")), "high"), _range("%", 1)),
         _build_high_ratio, "고/저 대비", "%", "100 = 고가(저가)와 같음. 고점 대비 30% 하락 = 70"),
    Cond("streak", "시세분석", "가격", "연속 상승·하락", "{ago}봉전까지 {n}봉 연속 {dir}",
         (AGO, Param("n", "int", "봉 수", default=3, min=2, max=20, unit="봉"),
          Param("dir", "choice", "방향", (("up", "상승"), ("down", "하락")), "up")),
         _build_streak, "연속", "봉"),
    Cond("volume", "시세분석", "거래", "거래량", "{ago}봉전 거래량이 {range}", (AGO, _range("주", 10000)),
         lambda q, a: _range_at(q, {**a, "within": 1}, lambda k: f"{q.p(k)}.acml_vol"), "거래량", "주"),
    Cond("value", "시세분석", "거래", "거래대금", "{ago}봉전 거래대금이 {range}", (AGO, _range("억원", 10)),
         lambda q, a: _range_at(q, {**a, "within": 1}, lambda k: f"{q.p(k)}.acml_tr_pbmn", 1e8), "거래대금", "억원"),
    Cond("vol_avg", "시세분석", "거래", "거래량 평균 대비", "{ago}봉전 거래량이 {base}일 평균 대비 {range}",
         (AGO, Param("base", "choice", "평균", (("5", "5"), ("20", "20")), "20"), _range("%", 10)),
         lambda q, a: _range_at(q, {**a, "within": 1},
                                lambda k: f"({q.p(k)}.acml_vol / NULLIF({q.t(k)}.volume_ma_{'5' if a['base'] == '5' else '20'}, 0) * 100)"),
         "평균대비", "%", "100 = 평균과 같음. 300 = 평균의 3배"),
    Cond("vol_prev", "시세분석", "거래", "거래량 전일 대비", "{ago}봉전 거래량이 전일 대비 {range}",
         (AGO, _range("%", 10)),
         lambda q, a: _range_at(q, {**a, "within": 1},
                                lambda k: f"({q.p(k)}.acml_vol / NULLIF({q.p(k + 1)}.acml_vol, 0) * 100)"),
         "전일대비", "%"),
    Cond("avg_value", "시세분석", "거래", "평균 거래대금", "{ago}봉전까지 {n}봉 평균 거래대금이 {range}",
         (AGO, Param("n", "choice", "기간", N_CHOICES[:4], "20"), _range("억원", 10)),
         _build_avg_value, "평균대금", "억원", "유동성 필터로 쓴다"),
    # ── 기술적분석 · 이동평균 ──
    Cond("price_ma", "기술적분석", "이동평균", "주가 · 이동평균 비교", "{ago}봉전 종가가 {ma}일 이동평균 {op} ({within})",
         (AGO, Param("ma", "choice", "기간", MA_CHOICES, "20"), Param("op", "choice", "비교", CMP, "up"), WITHIN),
         lambda q, a: (*_compare(q, a, q.close, lambda k: _ma(q, k, a["ma"]), a["op"]), _ma(q, a["ago"], a["ma"])),
         "이동평균", "원"),
    Cond("ma_ma", "기술적분석", "이동평균", "이동평균 · 이동평균 비교", "{ago}봉전 {ma1}일선이 {ma2}일선 {op} ({within})",
         (AGO, Param("ma1", "choice", "단기", MA_CHOICES, "5"), Param("ma2", "choice", "장기", MA_CHOICES, "20"),
          Param("op", "choice", "비교", CMP_CROSS, "up"), WITHIN), _build_ma_ma),
    Cond("ma_aligned", "기술적분석", "이동평균", "이동평균 배열", "{ago}봉전 이동평균 {set} {dir}",
         (AGO, Param("set", "choice", "이평", (("5_20_60", "5·20·60"), ("5_20_60_120", "5·20·60·120"),
                                               ("5_10_20_60_120", "5·10·20·60·120"), ("20_60_120_224", "20·60·120·224")),
                     "5_20_60_120"),
          Param("dir", "choice", "배열", (("up", "정배열"), ("down", "역배열")), "up")),
         lambda q, a: _build_aligned(q, {**a, "within": 1})),
    Cond("ma_gap", "기술적분석", "이동평균", "이격도", "{ago}봉전 {ma}일 이격도가 {range}",
         (AGO, Param("ma", "choice", "기간", MA_CHOICES, "20"), _range("%", 1)),
         lambda q, a: _range_at(q, {**a, "within": 1},
                                lambda k: f"({q.close(k)} / NULLIF({_ma(q, k, a['ma'])}, 0) * 100)"),
         "이격도", "%", "종가 ÷ 이동평균 × 100. 100 = 이평선 위치"),
    Cond("ma_slope", "기술적분석", "이동평균", "이동평균 방향", "{ago}봉전 {ma}일 이동평균이 {dir}",
         (AGO, Param("ma", "choice", "기간", MA_CHOICES, "20"),
          Param("dir", "choice", "방향", (("up", "상승 중"), ("down", "하락 중")), "up")),
         lambda q, a: _build_ma_slope(q, {**a, "within": 1})),
    # ── 기술적분석 · 보조지표 ──
    Cond("rsi", "기술적분석", "모멘텀지표", "RSI 기준값", "{ago}봉전 RSI(14)가 {range}", (AGO, _range("", 1)),
         lambda q, a: _range_at(q, {**a, "within": 1}, lambda k: f"{q.t(k)}.rsi_14"), "RSI"),
    Cond("rsi_cross", "기술적분석", "모멘텀지표", "RSI 기준선 돌파", "{ago}봉전 RSI(14)가 {level} {op} ({within})",
         (AGO, Param("level", "num", "기준선", default=30), Param("op", "choice", "비교", CMP, "up"), WITHIN),
         lambda q, a: (*_vs_value(q, a, lambda k: f"{q.t(k)}.rsi_14", a["level"], a["op"]), f"{q.t(a['ago'])}.rsi_14"),
         "RSI"),
    Cond("stoch", "기술적분석", "모멘텀지표", "스토캐스틱 %K 기준값", "{ago}봉전 Stochastic %K 가 {range}",
         (AGO, _range("", 1)), lambda q, a: _range_at(q, {**a, "within": 1}, lambda k: f"{q.t(k)}.stoch_k"), "%K"),
    Cond("stoch_kd", "기술적분석", "모멘텀지표", "스토캐스틱 %K · %D", "{ago}봉전 Stochastic %K 가 %D {op} ({within})",
         (AGO, Param("op", "choice", "비교", CMP_CROSS, "up"), WITHIN),
         lambda q, a: (*_compare(q, a, lambda k: f"{q.t(k)}.stoch_k", lambda k: f"{q.t(k)}.stoch_d", a["op"]),
                       f"{q.t(a['ago'])}.stoch_k"), "%K"),
    Cond("cci", "기술적분석", "모멘텀지표", "CCI 기준값", "{ago}봉전 CCI(20)가 {range}", (AGO, _range("", 10)),
         lambda q, a: _range_at(q, {**a, "within": 1}, lambda k: f"{q.t(k)}.cci_20"), "CCI"),
    Cond("cci_cross", "기술적분석", "모멘텀지표", "CCI 기준선 돌파", "{ago}봉전 CCI(20)가 {level} {op} ({within})",
         (AGO, Param("level", "num", "기준선", default=-100), Param("op", "choice", "비교", CMP, "up"), WITHIN),
         lambda q, a: (*_vs_value(q, a, lambda k: f"{q.t(k)}.cci_20", a["level"], a["op"]), f"{q.t(a['ago'])}.cci_20"),
         "CCI"),
    Cond("macd_sig", "기술적분석", "추세지표", "MACD · 시그널", "{ago}봉전 MACD(12,26,9)가 시그널선 {op} ({within})",
         (AGO, Param("op", "choice", "비교", CMP_CROSS, "up"), WITHIN),
         lambda q, a: (*_compare(q, a, lambda k: f"{q.t(k)}.macd_line", lambda k: f"{q.t(k)}.macd_signal", a["op"]),
                       f"{q.t(a['ago'])}.macd_histogram"), "오실레이터"),
    Cond("macd_zero", "기술적분석", "추세지표", "MACD 0선", "{ago}봉전 MACD(12,26,9)가 0선 {op} ({within})",
         (AGO, Param("op", "choice", "비교", CMP, "up"), WITHIN),
         lambda q, a: (*_vs_value(q, a, lambda k: f"{q.t(k)}.macd_line", 0, a["op"]), f"{q.t(a['ago'])}.macd_line"),
         "MACD"),
    Cond("macd_osc", "기술적분석", "추세지표", "MACD 오실레이터", "{ago}봉전 MACD 오실레이터가 {range}",
         (AGO, _range("", 1)),
         lambda q, a: _range_at(q, {**a, "within": 1}, lambda k: f"{q.t(k)}.macd_histogram"), "오실레이터"),
    Cond("adx", "기술적분석", "추세지표", "ADX 기준값", "{ago}봉전 ADX(14)가 {range}", (AGO, _range("", 1)),
         lambda q, a: _range_at(q, {**a, "within": 1}, lambda k: f"{q.t(k)}.adx_14"), "ADX",
         hint="25 이상이면 추세가 있다고 본다"),
    Cond("bb_price", "기술적분석", "채널지표", "볼린저밴드 가격 돌파", "{ago}봉전 종가가 볼린저밴드(20,2) {line} {op} ({within})",
         (AGO, Param("line", "choice", "기준선", (("upper", "상한선"), ("middle", "중심선"), ("lower", "하한선")), "upper"),
          Param("op", "choice", "비교", CMP, "up"), WITHIN),
         lambda q, a: (*_compare(q, a, q.close, lambda k: _bb_line(q, k, a["line"]), a["op"]),
                       f"{q.t(a['ago'])}.bb_position"), "%B", "%"),
    Cond("bb_pos", "기술적분석", "채널지표", "볼린저밴드 %B", "{ago}봉전 볼린저밴드 %B 가 {range}", (AGO, _range("%", 5)),
         lambda q, a: _range_at(q, {**a, "within": 1}, lambda k: f"{q.t(k)}.bb_position"), "%B", "%",
         "0 = 하한선, 50 = 중심선, 100 = 상한선"),
    Cond("bb_width", "기술적분석", "채널지표", "볼린저밴드 폭", "{ago}봉전 볼린저밴드 폭이 {range}", (AGO, _range("", 0.01)),
         lambda q, a: _range_at(q, {**a, "within": 1}, lambda k: f"{q.t(k)}.bb_width"), "밴드폭",
         hint="작을수록 수렴 (스퀴즈)"),
    Cond("ichi_cloud", "기술적분석", "일목균형표", "주가 · 구름대", "{ago}봉전 종가가 구름대 {op} ({within})",
         (AGO, Param("op", "choice", "비교", (("above", "위"), ("inside", "안"), ("below", "아래"),
                                              ("up", "상향돌파"), ("down", "하향이탈")), "up"), WITHIN),
         lambda q, a: (*_cloud(q, a), None)),
    Cond("ichi_tk", "기술적분석", "일목균형표", "전환선 · 기준선", "{ago}봉전 전환선이 기준선 {op} ({within})",
         (AGO, Param("op", "choice", "비교", CMP_CROSS, "up"), WITHIN),
         lambda q, a: (*_compare(q, a, lambda k: f"{q.t(k)}.ichimoku_tenkan", lambda k: f"{q.t(k)}.ichimoku_kijun",
                                 a["op"]), None)),
    Cond("ichi_line", "기술적분석", "일목균형표", "주가 · 전환선/기준선", "{ago}봉전 종가가 {line} {op} ({within})",
         (AGO, Param("line", "choice", "선", (("tenkan", "전환선"), ("kijun", "기준선")), "kijun"),
          Param("op", "choice", "비교", CMP, "up"), WITHIN),
         lambda q, a: (*_compare(q, a, q.close, lambda k: f"{q.t(k)}.{_ICHI_LINE[a['line']]}", a["op"]), None)),
    Cond("ichi_cloud_color", "기술적분석", "일목균형표", "구름 색", "{ago}봉전 구름이 {color}",
         (AGO, Param("color", "choice", "구분", (("up", "양운 (선행스팬1 > 2)"), ("down", "음운 (선행스팬1 < 2)")), "up")),
         lambda q, a: (f"{q.t(a['ago'])}.ichimoku_senkou_a {'>' if a['color'] == 'up' else '<'} "
                       f"{q.t(a['ago'])}.ichimoku_senkou_b", [], None)),
    Cond("ichi_sangyaku", "기술적분석", "일목균형표", "삼역호전 · 삼역역전", "{ago}봉전 {kind}",
         (AGO, Param("kind", "choice", "구분", (("bull", "삼역호전"), ("bear", "삼역역전")), "bull")),
         lambda q, a: (f"{q.t(a['ago'])}.sangyaku_{'bullish' if a['kind'] == 'bull' else 'bearish'} = 1", [], None)),
    # ── 패턴분석 ──
    Cond("pattern", "패턴분석", "캔들", "캔들 패턴", "{ago}봉전 {pattern} 발생 ({within})",
         (AGO, Param("pattern", "choice", "패턴", tuple((k, v[0]) for k, v in PATTERNS.items()), "bullish_engulfing"),
          WITHIN), _build_pattern, hint="망치형·역망치형은 하락 추세 끝, 교수형·유성형은 상승 추세 끝일 때만"),
    Cond("candle_color", "패턴분석", "캔들", "양봉 · 음봉", "{ago}봉전 {color}",
         (AGO, Param("color", "choice", "구분", (("up", "양봉"), ("down", "음봉")), "up")),
         lambda q, a: (f"{q.p(a['ago'])}.stck_clpr {'>' if a['color'] == 'up' else '<'} {q.p(a['ago'])}.stck_oprc",
                       [], None)),
    # ── 수급분석 ──
    Cond("inv_net", "수급분석", "투자자", "투자자 순매수 금액", "{ago}봉전 {who} 순매수 금액이 {range}",
         (AGO, Param("who", "choice", "주체", WHO, "frgn"), _range("억원", 1)),
         lambda q, a: _range_at(q, {**a, "within": 1}, lambda k: f"{q.i(k)}.{WHO_COL[a['who']]}", 100),
         "순매수", "억원", "음수 = 순매도"),
    Cond("inv_streak", "수급분석", "투자자", "투자자 연속 매매", "{ago}봉전까지 {who} {n}일 연속 {side}",
         (AGO, Param("who", "choice", "주체", WHO, "frgn"), Param("n", "int", "일수", default=3, min=2, max=20, unit="일"),
          Param("side", "choice", "방향", (("buy", "순매수"), ("sell", "순매도")), "buy")),
         _build_inv_streak, "연속", "일"),
    Cond("inv_sum", "수급분석", "투자자", "투자자 누적 순매수", "{ago}봉전까지 {n}일간 {who} 누적 순매수가 {range}",
         (AGO, Param("n", "int", "일수", default=5, min=2, max=60, unit="일"), Param("who", "choice", "주체", WHO, "frgn"),
          _range("억원", 10)), _build_inv_sum, "누적", "억원"),
    # ── 재무·가치 (최근 값) ──
    Cond("per", "재무분석", "투자지표", "PER", "PER 이 {range}", (_range("배", 1),), _val_range("per"), "PER", "배",
         "최근 공시 기준 (주 1회 전 종목 갱신). 적자 기업은 값이 없거나 음수"),
    Cond("pbr", "재무분석", "투자지표", "PBR", "PBR 이 {range}", (_range("배", 0.1),), _val_range("pbr"), "PBR", "배"),
    Cond("mcap", "재무분석", "기업규모", "시가총액", "시가총액이 {range}", (_range("억원", 100),), _val_range("hts_avls"),
         "시총", "억원"),
    Cond("frgn_rate", "재무분석", "기업규모", "외국인 소진율", "외국인 보유 소진율이 {range}", (_range("%", 1),),
         _val_range("hts_frgn_ehrt"), "외국인", "%"),
    # ── 복합 (배치 산출) ──
    Cond("complex", "복합신호", "배치 산출", "복합신호", "{ago}봉전 복합신호가 {signal}",
         (AGO, Param("signal", "choice", "신호", (("STRONG_BUY", "강력매수"), ("BUY", "매수"), ("SELL", "매도"),
                                                  ("STRONG_SELL", "강력매도")), "STRONG_BUY")),
         lambda q, a: (f"{q.t(a['ago'])}.complex_signal = %s", [a["signal"]], None),
         hint="배치가 지표·패턴을 합쳐 낸 점수의 등급"),
    Cond("complex_score", "복합신호", "배치 산출", "복합 점수", "{ago}봉전 복합 점수가 {range}", (AGO, _range("", 1)),
         lambda q, a: _range_at(q, {**a, "within": 1}, lambda k: f"{q.t(k)}.complex_pattern_score"), "점수"),
)


def _cloud(q: Q, a: dict) -> tuple[str, list]:
    op = a["op"]
    top = lambda k: f"{q.t(k)}.cloud_top"         # noqa: E731
    bottom = lambda k: f"{q.t(k)}.cloud_bottom"   # noqa: E731
    if op == "inside":
        return _within(q, a, lambda k: (f"{q.close(k)} BETWEEN {bottom(k)} AND {top(k)}", []))
    if op in ("above", "up"):
        return _compare(q, a, q.close, top, op)
    return _compare(q, a, q.close, bottom, "below" if op == "below" else "down")


CONDITIONS = {c.id: c for c in _LIST}

#: 추천 조건식 (HTS 의 '추천 조건식' 자리) — 처음 쓰는 사람을 위한 예시
PRESETS: tuple[dict, ...] = (
    {"name": "거래량 터진 상승", "expression": "A and B and C", "items": [
        {"id": "change", "params": {"ago": 0, "range": {"min": 3}}},
        {"id": "vol_avg", "params": {"ago": 0, "base": "20", "range": {"min": 200}}},
        {"id": "value", "params": {"ago": 0, "range": {"min": 50}}}]},
    {"name": "정배열 눌림목", "expression": "A and B and C and D", "items": [
        {"id": "ma_aligned", "params": {"ago": 0, "set": "5_20_60_120", "dir": "up"}},
        {"id": "ma_gap", "params": {"ago": 0, "ma": "20", "range": {"min": 97, "max": 103}}},
        {"id": "rsi", "params": {"ago": 0, "range": {"min": 40, "max": 60}}},
        {"id": "avg_value", "params": {"ago": 0, "n": "20", "range": {"min": 20}}}]},
    {"name": "골든크로스 + 외국인 매수", "expression": "(A or B) and C and D", "items": [
        {"id": "ma_ma", "params": {"ago": 0, "ma1": "5", "ma2": "20", "op": "up", "within": 3}},
        {"id": "macd_sig", "params": {"ago": 0, "op": "up", "within": 3}},
        {"id": "inv_streak", "params": {"ago": 0, "who": "frgn", "n": 3, "side": "buy"}},
        {"id": "value", "params": {"ago": 0, "range": {"min": 30}}}]},
    {"name": "52주 신고가 돌파", "expression": "A and B", "items": [
        {"id": "new_high", "params": {"ago": 0, "n": "250", "mode": "high"}},
        {"id": "value", "params": {"ago": 0, "range": {"min": 30}}}]},
    {"name": "과매도 반등 (RSI 30 돌파)", "expression": "A and B and !C", "items": [
        {"id": "rsi_cross", "params": {"ago": 0, "level": 30, "op": "up", "within": 3}},
        {"id": "avg_value", "params": {"ago": 0, "n": "20", "range": {"min": 10}}},
        {"id": "price_ma", "params": {"ago": 0, "ma": "224", "op": "below", "within": 1}}]},
    {"name": "저평가 대형주 정배열", "expression": "A and B and C", "items": [
        {"id": "pbr", "params": {"range": {"min": 0.1, "max": 1}}},
        {"id": "mcap", "params": {"range": {"min": 10000}}},
        {"id": "ma_aligned", "params": {"ago": 0, "set": "5_20_60", "dir": "up"}}]},
    {"name": "일목 구름대 돌파", "expression": "A and B and C", "items": [
        {"id": "ichi_cloud", "params": {"ago": 0, "op": "up", "within": 2}},
        {"id": "ichi_tk", "params": {"ago": 0, "op": "above", "within": 1}},
        {"id": "value", "params": {"ago": 0, "range": {"min": 20}}}]},
)

#: 대상변경 — 제외 항목
EXCLUDES: tuple[tuple[str, str, str], ...] = (
    ("etf", "ETF·ETN", "종목명 기준"),
    ("spac", "스팩", "종목명 기준"),
    ("preferred", "우선주", "코드 끝자리가 0 이 아님"),
    ("halted", "거래정지", "기준일 거래량 0 또는 KIS 상태 58"),
    ("managed", "관리종목", "KIS 종목상태 51"),
    ("warning", "투자경고·위험", "KIS 종목상태 52·53"),
    ("caution", "투자주의", "KIS 종목상태 54"),
    ("overheat", "단기과열", "KIS 종목상태 59"),
)
_EXCLUDE_STATUS = {"halted": ("58",), "managed": ("51",), "warning": ("52", "53"), "caution": ("54",),
                   "overheat": ("59",)}
DEFAULT_EXCLUDES = ("etf", "spac", "preferred", "halted", "managed", "warning")
SHIFTS = (0, 5, 10, 20, 60, 120)
_MARKETS = {"KOSPI": "kospi_stock_info", "KOSDAQ": "kosdaq_stock_info"}
SORTS = {"value": "p0.acml_tr_pbmn", "change": "chg", "close": "p0.stck_clpr", "volume": "p0.acml_vol"}


def catalog() -> dict:
    """조건 트리·추천 조건식·대상변경 선택지 (SQL 은 내보내지 않는다)."""
    return {
        "conditions": [
            {"id": c.id, "group": c.group, "sub": c.sub, "label": c.label, "sentence": c.sentence,
             "params": [p.spec() for p in c.params], "value": c.value, "unit": c.unit, "hint": c.hint}
            for c in _LIST
        ],
        "presets": list(PRESETS),
        "excludes": [{"id": i, "label": lb, "hint": h} for i, lb, h in EXCLUDES],
        "default_excludes": list(DEFAULT_EXCLUDES),
        "shifts": list(SHIFTS),
        "limits": {"items": MAX_ITEMS, "ago": MAX_AGO, "within": MAX_WITHIN},
    }


def describe(cond: Cond, args: dict) -> str:
    """조건 한 줄 설명 — 화면의 '내용' 열과 같은 문장."""
    out = cond.sentence
    for p in cond.params:
        if p.kind == "int" and p.name == "within":
            text = "기준봉" if args[p.name] == 1 else f"{args[p.name]}봉 이내"
        elif p.kind == "int" and p.name == "ago":
            text = str(args[p.name])
        else:
            text = p.text(args[p.name])
        out = out.replace("{" + p.name + "}", text)
    return out.replace(" (기준봉)", "")


def validate_item(item, n: int) -> tuple[Cond, dict]:
    if not isinstance(item, dict):
        raise ScanError(f"조건 {n + 1}: 객체가 아니다")
    cond = CONDITIONS.get(str(item.get("id", "")))
    if cond is None:
        raise ScanError(f"모르는 조건: {item.get('id')!r}")
    raw = item.get("params") or {}
    if not isinstance(raw, dict):
        raise ScanError(f"{cond.label}: params 는 객체")
    unknown = set(raw) - {p.name for p in cond.params}
    if unknown:
        raise ScanError(f"{cond.label}: 모르는 설정 {sorted(unknown)}")
    return cond, {p.name: p.validate(raw.get(p.name), cond.label) for p in cond.params}


# ══════════════════════════════ 수식 ══════════════════════════════

_TOKEN = re.compile(r"\s*(?:(\()|(\))|(!)|(and|or|not)\b|([A-Za-z])\b)", re.IGNORECASE)


def parse_expression(text: str, leaves: dict[str, tuple[str, list]]) -> tuple[str, list, str, set[str]]:
    """수식 → (SQL, 바인딩 값, 정규화된 수식, 쓰인 문자).

    우선순위: ! (not) > and > or. 괄호로 바꾼다. 문자는 조건 목록의 A, B, C … (사용 체크된 것만).
    """
    text = str(text or "")
    if len(text) > 400:
        raise ScanError("수식이 너무 길다")
    tokens: list[tuple[str, str]] = []
    pos = 0
    while pos < len(text):
        if text[pos:].strip() == "":
            break
        m = _TOKEN.match(text, pos)
        if not m:
            raise ScanError(f"수식을 읽지 못했다: '{text[pos:].strip()[:10]}' 부근")
        lp, rp, bang, word, letter = m.groups()
        if lp:
            tokens.append(("(", "("))
        elif rp:
            tokens.append((")", ")"))
        elif bang or (word and word.lower() == "not"):
            tokens.append(("!", "!"))
        elif word:
            tokens.append((word.lower(), word.lower()))
        else:
            tokens.append(("id", letter.upper()))
        pos = m.end()
    if not tokens:
        raise ScanError("수식이 비어 있다")

    used: set[str] = set()
    params: list = []
    i = 0

    def peek():
        return tokens[i][0] if i < len(tokens) else None

    def take(kind):
        nonlocal i
        if peek() != kind:
            raise ScanError(f"수식 오류: {'끝' if peek() is None else tokens[i][1]} 앞에 {kind} 가 필요하다")
        i += 1
        return tokens[i - 1][1]

    def or_expr(depth=0) -> tuple[str, str]:
        sql, txt = and_expr(depth)
        while peek() == "or":
            take("or")
            s2, t2 = and_expr(depth)
            sql, txt = f"{sql} OR {s2}", f"{txt} or {t2}"
        return sql, txt

    def and_expr(depth) -> tuple[str, str]:
        sql, txt = unary(depth)
        while peek() == "and":
            take("and")
            s2, t2 = unary(depth)
            sql, txt = f"{sql} AND {s2}", f"{txt} and {t2}"
        return sql, txt

    def unary(depth) -> tuple[str, str]:
        nonlocal i
        if depth > 30:
            raise ScanError("수식 괄호가 너무 깊다")
        kind = peek()
        if kind == "!":
            i += 1
            sql, txt = unary(depth + 1)
            return f"NOT ({sql})", f"!{txt}"
        if kind == "(":
            i += 1
            sql, txt = or_expr(depth + 1)
            take(")")
            return f"({sql})", f"({txt})"
        if kind == "id":
            letter = take("id")
            if letter not in leaves:
                raise ScanError(f"수식의 {letter}: 조건 목록에 없거나 사용 해제된 조건")
            used.add(letter)
            sql, ps = leaves[letter]
            params.extend(ps)
            return f"COALESCE(({sql}), FALSE)", letter
        raise ScanError(f"수식 오류: {'끝' if kind is None else tokens[i][1]} 자리에 조건 문자가 와야 한다")

    sql, normalized = or_expr()
    if i != len(tokens):
        raise ScanError(f"수식 오류: '{tokens[i][1]}' 부근")
    missing = sorted(set(leaves) - used)
    if missing:
        raise ScanError(f"수식에 빠진 조건: {', '.join(missing)} — 쓰지 않을 조건은 사용 체크를 끈다")
    return sql, params, normalized, used


# ══════════════════════════════ 실행 ══════════════════════════════


def _as_ymd(value) -> str:
    if isinstance(value, (date, datetime)):
        return value.strftime("%Y%m%d")
    return str(value or "").replace("-", "")[:8]


def _f(value):
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def run(repo, request: dict, *, is_etf_name: Callable[[str], bool]) -> dict:
    """조건검색 실행. request: {items:[{id, params, on}], expression, target:{market, excludes}, universe, shift, limit}"""
    items = request.get("items")
    if not isinstance(items, list) or not items:
        raise ScanError("조건을 하나 이상 넣어야 한다")
    if len(items) > MAX_ITEMS:
        raise ScanError(f"조건은 {MAX_ITEMS}개까지 (HTS 와 같다)")
    target = request.get("target") or {}
    if not isinstance(target, dict):
        raise ScanError("target 은 객체")
    market = str(target.get("market") or "ALL").upper()
    if market != "ALL" and market not in _MARKETS:
        raise ScanError(f"market 은 ALL/KOSPI/KOSDAQ 중 하나 ({market})")
    excludes = target.get("excludes", list(DEFAULT_EXCLUDES))
    if not isinstance(excludes, list) or any(not isinstance(e, str) or e not in {x for x, _, _ in EXCLUDES} for e in excludes):
        raise ScanError("excludes 에 모르는 항목이 있다")
    shift = request.get("shift", 0)
    if isinstance(shift, bool) or not isinstance(shift, int) or shift not in SHIFTS:
        raise ScanError(f"shift(성과검증 시점)는 {', '.join(map(str, SHIFTS))} 영업일 전 중 하나")
    universe = request.get("universe")
    if universe is not None:
        if not isinstance(universe, list) or len(universe) > 1000:
            raise ScanError("universe(결과내검색 대상)는 1000종목까지의 목록")
        if any(not isinstance(c, str) or not re.fullmatch(r"[0-9A-Z]{6}", c) for c in universe):
            raise ScanError("universe 에 종목코드가 아닌 값이 있다")
        if not universe:
            raise ScanError("결과내검색: 이전 결과가 비어 있다")
    sort = request.get("sort", "value")
    if not isinstance(sort, str) or sort not in SORTS:
        raise ScanError(f"sort 는 {', '.join(SORTS)} 중 하나")
    limit = request.get("limit", 500)
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ScanError("limit 은 정수")
    limit = max(1, min(limit, 1000))

    validated: list[tuple[str, Cond, dict, bool]] = []
    need = 2
    for n, item in enumerate(items):
        cond, args = validate_item(item, n)
        on = item.get("on", True) is not False
        validated.append((TAGS[n], cond, args, on))
        if on:
            n_days = max([int(args[k]) for k in ("n",) if k in args] or [0])
            need = max(need, args.get("ago", 0) + args.get("within", 1) + n_days + 2)
    if not any(on for *_, on in validated):
        raise ScanError("사용 체크된 조건이 없다")

    dates = repo.recent_trading_dates(need + shift)
    dates = [str(d) for d in dates]
    if not dates:
        raise ScanError("기준 영업일을 찾지 못했다 (daily_stock_prices 가 비어 있다)")
    q = Q(dates, shift)
    q.p(1)                                     # 대비·등락률용 전일 종가

    leaves: dict[str, tuple[str, list]] = {}
    values: dict[str, str] = {}
    used = []
    for tag, cond, args, on in validated:
        text = describe(cond, args)
        used.append({"tag": tag, "id": cond.id, "text": text, "on": on,
                     "value": cond.value, "unit": cond.unit})
        if not on:
            continue
        sql, ps, value = cond.build(q, args)
        leaves[tag] = (sql, ps)
        if value and cond.value:
            values[tag] = value
    expression = request.get("expression") or " and ".join(leaves)
    expr_sql, expr_params, normalized, _ = parse_expression(expression, leaves)

    where = ["p0.stck_bsop_date = %s", "p0.short_code REGEXP '^[0-9A-Z]{6}$'"]
    where_params: list = [q.day(0)]
    if market != "ALL":
        where.append(f"p0.short_code IN (SELECT short_code FROM {_MARKETS[market]})")
    if "preferred" in excludes:
        where.append("RIGHT(p0.short_code, 1) = '0'")
    if "halted" in excludes:
        where.append("p0.acml_vol > 0")
    codes = sorted({c for e in excludes for c in _EXCLUDE_STATUS.get(e, ())})
    if codes:
        where.append(f"COALESCE({q.val()}.iscd_stat_cls_code, '') NOT IN ({', '.join(['%s'] * len(codes))})")
        where_params.extend(codes)
    if universe:
        where.append(f"p0.short_code IN ({', '.join(['%s'] * len(universe))})")
        where_params.extend(universe)
    base_where = list(where)
    base_where_params = list(where_params)
    where.append(f"({expr_sql})")
    where_params.extend(expr_params)

    now_join = ""
    now_params: list = []
    if shift:
        now_join = "LEFT JOIN daily_stock_prices pn ON pn.short_code = p0.short_code AND pn.stck_bsop_date = %s "
        now_params = [dates[0]]
    select = [
        "p0.short_code", "p0.stck_clpr AS close", "p1.stck_clpr AS prev", "p0.acml_vol", "p0.acml_tr_pbmn",
        "(p0.stck_clpr - p1.stck_clpr) / NULLIF(p1.stck_clpr, 0) * 100 AS chg",
        *(["pn.stck_clpr AS now_close"] if shift else []),
        *(f"{expr} AS v_{tag}" for tag, expr in values.items()),
    ]
    cap = 6000                                 # 전 종목(약 4,300)보다 크게 — 종목명 필터 뒤 개수가 정확하도록
    sql = (
        f"SELECT {', '.join(select)} FROM daily_stock_prices p0 {' '.join(q.joins)} {now_join}"
        f"WHERE {' AND '.join(where)} ORDER BY {SORTS[sort]} DESC LIMIT %s"
    )
    rows = repo.db.query(sql, [*q.params, *now_params, *where_params, cap], limit=cap)

    names = repo._names([r["short_code"] for r in rows])
    drop_etf, drop_spac = "etf" in excludes, "spac" in excludes
    results = []
    for r in rows:
        name = names.get(r["short_code"], "")
        if name and ((drop_etf and is_etf_name(name)) or (drop_spac and "스팩" in name)):
            continue
        close, prev = _f(r["close"]), _f(r["prev"])
        out = {
            "ticker": r["short_code"], "name": name, "close": close,
            "diff": None if close is None or prev is None else close - prev,
            "change_pct": None if r["chg"] is None else round(_f(r["chg"]), 2),
            "volume": _f(r["acml_vol"]), "value": _f(r["acml_tr_pbmn"]),
            "vals": {tag: _f(r.get(f"v_{tag}")) for tag in values},
        }
        if shift:
            now = _f(r.get("now_close"))
            out["now"] = now
            out["ret_pct"] = None if not now or not close else round((now / close - 1) * 100, 2)
        results.append(out)

    body = {
        "kind": "conditions",
        "trade_date": _as_ymd(q.day(0)),
        "latest_date": _as_ymd(dates[0]),
        "shift": shift,
        "expression": normalized,
        "used": used,
        "columns": [{"tag": t, "label": u["value"], "unit": u["unit"]} for t in values for u in used if u["tag"] == t],
        "count": len(results),
        "truncated": len(rows) >= cap,
        "universe": len(universe) if universe else None,
        "results": results[:limit],
    }
    if shift:
        body["perf"] = _performance(repo, q, results, dates[0], base_where, base_where_params,
                                    keep=lambda nm: not ((drop_etf and is_etf_name(nm)) or (drop_spac and "스팩" in nm)))
    return body


def _performance(repo, q: Q, results: list[dict], latest: str, base_where: list[str], base_params: list,
                 keep: Callable[[str], bool] = lambda _name: True) -> dict:
    """성과검증 — 과거 시점 검색 결과의 그 뒤 수익률과, 같은 대상 전체(벤치마크)의 평균."""
    rets = [r["ret_pct"] for r in results if r.get("ret_pct") is not None]
    out: dict = {"from": _as_ymd(q.day(0)), "to": _as_ymd(latest), "count": len(rets)}
    if rets:
        out.update(avg=round(statistics.fmean(rets), 2), median=round(statistics.median(rets), 2),
                   win_rate=round(sum(1 for r in rets if r > 0) / len(rets) * 100, 1),
                   best=max(rets), worst=min(rets))
    # 벤치마크: 같은 시장·제외 조건의 전 종목 평균 (조건 없이)
    join_val = next((j for j in q.joins if "tb_kis_valuation_daily" in j), None)
    joins, params = ["LEFT JOIN daily_stock_prices pn ON pn.short_code = p0.short_code AND pn.stck_bsop_date = %s"], [latest]
    if join_val:
        idx = q.joins.index(join_val)
        joins.append(join_val)
        params.extend(_join_params(q, idx))
    rows = repo.db.query(
        "SELECT p0.short_code, (pn.stck_clpr / NULLIF(p0.stck_clpr, 0) - 1) * 100 AS ret "
        f"FROM daily_stock_prices p0 {' '.join(joins)} WHERE {' AND '.join(base_where)} AND pn.stck_clpr IS NOT NULL",
        [*params, *base_params], limit=10000,
    )
    # 결과와 같은 대상이어야 비교가 된다 — ETF·스팩 제외는 이름으로 하므로 여기서도 이름으로 거른다
    names = repo._names([r["short_code"] for r in rows]) if rows else {}
    bench = [float(r["ret"]) for r in rows if r.get("ret") is not None and keep(names.get(r["short_code"], ""))]
    if bench:
        out["bench_avg"] = round(statistics.fmean(bench), 2)
        out["bench_n"] = len(bench)
    return out


def _join_params(q: Q, idx: int) -> list:
    """q.joins[idx] 가 쓰는 바인딩 값 (조인 순서대로 params 를 나눈다)."""
    pos = 0
    for n, join in enumerate(q.joins):
        count = join.count("%s")
        if n == idx:
            return q.params[pos:pos + count]
        pos += count
    return []
