"""HTS 신호검색 — 매수·매도 신호가 **발생한** 종목과 날짜 (차트 화살표 포함).

HTS 에서 가져온 것:
  · 신호 트리 — 지표신호(이동평균·추세·모멘텀·밴드·일목) · 시세동향 · 캔들패턴(상승반전/지속, 하락반전/지속) ·
    투자자동향 · 복합신호. 신호 이름에 변수를 넣는다: `MACD Signal 상향돌파(12,26,9)`, `이평 골든크로스(5,20)`
  · 검색 기준(N봉전) · 봉 범위(N봉 이내) · 신호별 발생 횟수(N회 이상) · 제외 · 하나라도/모두
  · 차트 신호 표시 — 키움 종합차트의 신호검색처럼 발생한 봉에 화살표 (marks)
  · 신호별 통계 — 발생 종목 수, 발생 뒤 수익률 평균·승률

구현: 행 = (종목, 날짜). k봉전 값은 거래일 달력(cal: 날짜 → 순번)으로 찾아 조인한다. 그래서 봉 범위가
60봉이어도 조인 수는 신호가 쓰는 오프셋(보통 0~1, 많아야 6)만큼이다. 같은 장치를 종목 하나에 쓰면
차트 화살표가 된다. N봉 신고·신저가는 창 함수(MAX OVER) 질의를 따로 돌리고 기간별로 캐시한다.

SQL 안전은 조건검색과 같다 — 컬럼은 화이트리스트, 값·날짜·오프셋은 바인딩.
"""
from __future__ import annotations

import re
import statistics
import threading
from collections.abc import Callable
from dataclasses import dataclass

from agent.data.hts_conditions import (
    _EXCLUDE_STATUS,
    _FRAMES,
    _MARKETS,
    DEFAULT_EXCLUDES,
    EXCLUDES,
    MA_CHOICES,
    MA_COL,
    PATTERNS,
    WHO,
    WHO_COL,
    Param,
    Q,
    ScanError,
    _as_ymd,
    _f,
)

MAX_SIGNALS = 10
WINDOWS = (1, 3, 5, 10, 20, 60)
MAX_AGO = 5
MAX_MARK_DAYS = 500

# ══════════════════════════════ 행 = (종목, 날짜) 조립기 ══════════════════════════════


class LongQ(Q):
    """k봉전 = 그 행 날짜에서 k 영업일 전. cal(d, rn) CTE 로 순번을 찾아 조인한다."""

    def __init__(self, latest: str):
        super().__init__([latest], 0)
        self.latest = latest

    def day(self, k: int) -> str:            # pragma: no cover — 신호 카탈로그는 날짜 집계를 쓰지 않는다
        raise ScanError("내부 오류: 신호검색은 날짜 집계를 쓰지 않는다")

    def _frame(self, kind: str, k: int) -> str:
        key = (kind, k)
        if key in self._frames:
            return self._frames[key]
        if k == 0:
            date = "p0.stck_bsop_date"
        else:
            cal = self._frames.get(("cal", k))
            if cal is None:
                cal = f"k{k}"
                self.joins.append(f"LEFT JOIN cal {cal} ON {cal}.rn = cr.rn + %s")
                self.params.append(k)
                self._frames[("cal", k)] = cal
            date = f"{cal}.d"
        table, col = _FRAMES[kind]
        alias = f"{kind}{k}"
        self.joins.append(f"LEFT JOIN {table} {alias} ON {alias}.short_code = p0.short_code AND {alias}.{col} = {date}")
        self._frames[key] = alias
        return alias

    def val(self) -> str:
        if self._val is None:
            self._val = self.derived(
                "SELECT v.short_code, v.iscd_stat_cls_code FROM tb_kis_valuation_daily v JOIN ("
                "  SELECT short_code, MAX(base_date) AS d FROM tb_kis_valuation_daily"
                "  WHERE base_date BETWEEN DATE_SUB(%s, INTERVAL 21 DAY) AND %s GROUP BY short_code"
                ") m ON m.short_code = v.short_code AND m.d = v.base_date",
                [self.latest, self.latest],
            )
        return self._val


Event = tuple[str, list]

# ══════════════════════════════ 신호 카탈로그 ══════════════════════════════


@dataclass(frozen=True)
class Sig:
    id: str
    group: str
    sub: str
    label: str                                  # 트리에 보이는 이름
    name: str                                   # 변수를 넣은 이름 — "이평 {dir}({ma1},{ma2})"
    params: tuple[Param, ...]
    event: Callable[[Q, int, dict], Event] | None
    side: Callable[[dict], str]
    hint: str = ""
    extreme: str = ""                            # "high" | "low" — 창 함수 질의로 따로 찾는다


def _x(q: Q, k: int, a: Callable[[int], str], b: Callable[[int], str], up: bool) -> Event:
    """a 가 b 를 k봉에서 상향(하향) 돌파: 그날은 넘고 전날은 아니다."""
    if up:
        return f"{a(k)} > {b(k)} AND {a(k + 1)} <= {b(k + 1)}", []
    return f"{a(k)} < {b(k)} AND {a(k + 1)} >= {b(k + 1)}", []


def _xv(a: Callable[[int], str], k: int, v: float, up: bool) -> Event:
    if up:
        return f"{a(k)} > %s AND {a(k + 1)} <= %s", [v, v]
    return f"{a(k)} < %s AND {a(k + 1)} >= %s", [v, v]


UPDOWN = (("up", "상향돌파"), ("down", "하향돌파"))
GOLDDEAD = (("up", "골든크로스"), ("down", "데드크로스"))
by_dir = lambda key="dir": (lambda a: "buy" if a[key] == "up" else "sell")   # noqa: E731
_buy = lambda a: "buy"       # noqa: E731
_sell = lambda a: "sell"     # noqa: E731
_watch = lambda a: "watch"   # noqa: E731


def _rebound(q: Q, k: int, a: dict) -> Event:
    n, up = int(a["n"]), a["dir"] == "up"
    p = q.p
    today = f"{p(k)}.stck_clpr {'>' if up else '<'} {p(k)}.stck_oprc"
    before = [f"{p(k + j)}.stck_clpr {'<' if up else '>'} {p(k + j)}.stck_oprc" for j in range(1, n + 1)]
    return " AND ".join([today, *before]), []


def _sangyaku(q: Q, k: int, a: dict) -> Event:
    col = "sangyaku_bullish" if a["kind"] == "up" else "sangyaku_bearish"
    return f"{q.t(k)}.{col} = 1 AND COALESCE({q.t(k + 1)}.{col}, 0) = 0", []


def _inv_turn(q: Q, k: int, a: dict) -> Event:
    col = WHO_COL[a["who"]]
    if a["dir"] == "up":
        return f"{q.i(k)}.{col} > 0 AND {q.i(k + 1)}.{col} <= 0", []
    return f"{q.i(k)}.{col} < 0 AND {q.i(k + 1)}.{col} >= 0", []


def _cell(sides: set | None) -> str | None:
    """발생 매트릭스 한 칸: 그날 신호들의 성격 (여럿이 섞이면 mix)."""
    if not sides:
        return None
    return next(iter(sides)) if len(sides) == 1 else "mix"


def _ratio(q: Q, k: int) -> str:
    return f"({q.p(k)}.acml_vol / NULLIF({q.t(k)}.volume_ma_20, 0) * 100)"


def _pattern_sig(key: str, sub: str, side: str) -> Sig:
    label, col, trend = PATTERNS[key]

    def event(q: Q, k: int, a: dict) -> Event:
        c = q.c(k)
        if trend:
            return f"{c}.{col} = 1 AND {c}.trend_before = %s", [trend]
        return f"{c}.{col} = 1", []
    hint = {"DOWNTREND": "하락 추세 끝에서만", "UPTREND": "상승 추세 끝에서만"}.get(trend or "", "")
    return Sig(f"cdl_{key}", "캔들패턴", sub, label, label, (), event, lambda a, s=side: s, hint)


_LIST: tuple[Sig, ...] = (
    # ── 지표신호 ──
    Sig("ma_cross", "지표신호", "이동평균", "이동평균 크로스", "이평 {dir}({ma1},{ma2})",
        (Param("ma1", "choice", "단기", MA_CHOICES, "5"), Param("ma2", "choice", "장기", MA_CHOICES, "20"),
         Param("dir", "choice", "방향", GOLDDEAD, "up")),
        lambda q, k, a: _x(q, k, lambda j: f"{q.t(j)}.{MA_COL[a['ma1']]}", lambda j: f"{q.t(j)}.{MA_COL[a['ma2']]}",
                           a["dir"] == "up"), by_dir()),
    Sig("price_ma", "지표신호", "이동평균", "주가 이동평균 돌파", "주가 {ma}일선 {dir}",
        (Param("ma", "choice", "기간", MA_CHOICES, "20"), Param("dir", "choice", "방향", UPDOWN, "up")),
        lambda q, k, a: _x(q, k, q.close, lambda j: f"{q.t(j)}.{MA_COL[a['ma']]}", a["dir"] == "up"), by_dir()),
    Sig("macd_sig", "지표신호", "추세", "MACD Signal 돌파", "MACD Signal {dir}(12,26,9)",
        (Param("dir", "choice", "방향", UPDOWN, "up"),),
        lambda q, k, a: _x(q, k, lambda j: f"{q.t(j)}.macd_line", lambda j: f"{q.t(j)}.macd_signal", a["dir"] == "up"),
        by_dir()),
    Sig("macd_zero", "지표신호", "추세", "MACD 0선 돌파", "MACD 0선 {dir}(12,26,9)",
        (Param("dir", "choice", "방향", UPDOWN, "up"),),
        lambda q, k, a: _xv(lambda j: f"{q.t(j)}.macd_line", k, 0, a["dir"] == "up"), by_dir()),
    Sig("rsi_level", "지표신호", "모멘텀", "RSI 기준선 돌파", "RSI(14) {level} {dir}",
        (Param("level", "num", "기준선", default=30), Param("dir", "choice", "방향", UPDOWN, "up")),
        lambda q, k, a: _xv(lambda j: f"{q.t(j)}.rsi_14", k, a["level"], a["dir"] == "up"), by_dir(),
        "30 상향돌파 = 침체 탈출, 70 하향돌파 = 과열 이탈"),
    Sig("stoch_kd", "지표신호", "모멘텀", "Stochastic %K·%D 크로스", "Stochastic {dir}(%K·%D)",
        (Param("dir", "choice", "방향", GOLDDEAD, "up"),),
        lambda q, k, a: _x(q, k, lambda j: f"{q.t(j)}.stoch_k", lambda j: f"{q.t(j)}.stoch_d", a["dir"] == "up"),
        by_dir()),
    Sig("stoch_level", "지표신호", "모멘텀", "Stochastic 기준선 돌파", "Stochastic %K {level} {dir}",
        (Param("level", "num", "기준선", default=20), Param("dir", "choice", "방향", UPDOWN, "up")),
        lambda q, k, a: _xv(lambda j: f"{q.t(j)}.stoch_k", k, a["level"], a["dir"] == "up"), by_dir()),
    Sig("cci_level", "지표신호", "모멘텀", "CCI 기준선 돌파", "CCI(20) {level} {dir}",
        (Param("level", "num", "기준선", default=-100), Param("dir", "choice", "방향", UPDOWN, "up")),
        lambda q, k, a: _xv(lambda j: f"{q.t(j)}.cci_20", k, a["level"], a["dir"] == "up"), by_dir()),
    Sig("bb_break", "지표신호", "밴드", "볼린저밴드 돌파", "볼린저밴드(20,2) {line} {dir}",
        (Param("line", "choice", "기준선", (("upper", "상한선"), ("middle", "중심선"), ("lower", "하한선")), "lower"),
         Param("dir", "choice", "방향", UPDOWN, "up")),
        lambda q, k, a: _x(q, k, q.close, lambda j: f"{q.t(j)}.bb_{a['line']}_20", a["dir"] == "up"), by_dir(),
        "하한선 상향돌파 = 밴드 안으로 복귀"),
    Sig("ichi_tk", "지표신호", "일목균형표", "전환선·기준선 크로스", "일목 전환선·기준선 {dir}",
        (Param("dir", "choice", "방향", GOLDDEAD, "up"),),
        lambda q, k, a: _x(q, k, lambda j: f"{q.t(j)}.ichimoku_tenkan", lambda j: f"{q.t(j)}.ichimoku_kijun",
                           a["dir"] == "up"), by_dir()),
    Sig("ichi_cloud", "지표신호", "일목균형표", "구름대 돌파", "일목 구름대 {dir}",
        (Param("dir", "choice", "방향", (("up", "상향돌파"), ("down", "하향이탈")), "up"),),
        lambda q, k, a: _x(q, k, q.close, lambda j: f"{q.t(j)}.cloud_{'top' if a['dir'] == 'up' else 'bottom'}",
                           a["dir"] == "up"), by_dir()),
    Sig("ichi_kijun", "지표신호", "일목균형표", "기준선 돌파", "일목 기준선 {dir}",
        (Param("dir", "choice", "방향", UPDOWN, "up"),),
        lambda q, k, a: _x(q, k, q.close, lambda j: f"{q.t(j)}.ichimoku_kijun", a["dir"] == "up"), by_dir()),
    Sig("ichi_sangyaku", "지표신호", "일목균형표", "삼역호전·역전 발생", "{kind} 발생",
        (Param("kind", "choice", "구분", (("up", "삼역호전"), ("down", "삼역역전")), "up"),),
        _sangyaku, by_dir("kind")),
    # ── 시세동향 ──
    Sig("new_extreme", "시세동향", "가격", "신고가·신저가 갱신", "{n}일 {mode} 갱신",
        (Param("n", "choice", "기간", (("20", "20"), ("60", "60"), ("120", "120"), ("250", "250")), "250"),
         Param("mode", "choice", "구분", (("high", "신고가"), ("low", "신저가")), "high")),
        None, lambda a: "buy" if a["mode"] == "high" else "sell",
        "그날 고가(저가)가 직전 N봉 최고가(최저가)를 넘음 — HTS 신고가 갱신 기준. 250일 ≈ 52주. 상장 N봉 미만 제외. 250일은 처음 한 번 10초 남짓", extreme="auto"),
    Sig("gap", "시세동향", "가격", "시가갭 발생", "시가갭 {dir} {pct}% 이상",
        (Param("dir", "choice", "방향", (("up", "상승"), ("down", "하락")), "up"), Param("pct", "num", "크기", default=3)),
        lambda q, k, a: (f"({q.p(k)}.stck_oprc - {q.close(k + 1)}) / NULLIF({q.close(k + 1)}, 0) * 100 "
                         f"{'>=' if a['dir'] == 'up' else '<='} %s", [a["pct"] if a["dir"] == "up" else -a["pct"]]),
        by_dir()),
    Sig("surge", "시세동향", "가격", "급등·급락", "등락률 {dir} {pct}% 이상",
        (Param("dir", "choice", "방향", (("up", "+"), ("down", "−")), "up"), Param("pct", "num", "크기", default=10)),
        lambda q, k, a: (f"{q.change(k)} {'>=' if a['dir'] == 'up' else '<='} %s",
                         [a["pct"] if a["dir"] == "up" else -a["pct"]]), by_dir()),
    Sig("limit", "시세동향", "가격", "상한가·하한가", "{kind}",
        (Param("kind", "choice", "구분", (("up", "상한가 (+29.5% 이상)"), ("down", "하한가 (−29.5% 이하)")), "up"),),
        lambda q, k, a: (f"{q.change(k)} {'>=' if a['kind'] == 'up' else '<='} %s", [29.5 if a["kind"] == "up" else -29.5]),
        by_dir("kind")),
    Sig("reversal", "시세동향", "봉", "연속 음봉 후 양봉", "{n}일 연속 {dir}",
        (Param("n", "int", "일수", default=3, min=2, max=5, unit="일"),
         Param("dir", "choice", "구분", (("up", "음봉 후 양봉"), ("down", "양봉 후 음봉")), "up")),
        _rebound, by_dir()),
    Sig("vol_surge", "시세동향", "거래량", "거래량 급증", "거래량 20일 평균 {pct}% 돌파",
        (Param("pct", "num", "배율", default=300),),
        lambda q, k, a: (f"{_ratio(q, k)} >= %s AND COALESCE({_ratio(q, k + 1)}, 0) < %s", [a["pct"], a["pct"]]),
        _watch, "그날 처음으로 평균의 N% 를 넘음 (300 = 3배)"),
    # ── 캔들패턴 ──
    *(_pattern_sig(k, "상승반전", "buy") for k in ("hammer", "inverted_hammer", "morning_star", "bullish_engulfing",
                                                  "piercing", "bullish_harami")),
    *(_pattern_sig(k, "상승지속", "buy") for k in ("three_white", "marubozu")),
    *(_pattern_sig(k, "하락반전", "sell") for k in ("shooting_star", "hanging_man", "evening_star",
                                                  "bearish_engulfing", "dark_cloud")),
    _pattern_sig("three_black", "하락지속", "sell"),
    _pattern_sig("doji", "중립", "watch"),
    # ── 투자자동향 ──
    Sig("inv_turn", "투자자동향", "투자자", "순매수 전환", "{who} {dir}",
        (Param("who", "choice", "주체", WHO, "frgn"),
         Param("dir", "choice", "방향", (("up", "순매수 전환"), ("down", "순매도 전환")), "up")),
        _inv_turn, by_dir()),
    Sig("inv_big", "투자자동향", "투자자", "대량 순매수·순매도", "{who} {dir} {amt}억 이상",
        (Param("who", "choice", "주체", WHO, "frgn"),
         Param("dir", "choice", "방향", (("up", "순매수"), ("down", "순매도")), "up"), Param("amt", "num", "금액", default=50)),
        lambda q, k, a: (f"{q.i(k)}.{WHO_COL[a['who']]} {'>=' if a['dir'] == 'up' else '<='} %s",
                         [a["amt"] * 100 if a["dir"] == "up" else -a["amt"] * 100]), by_dir(), "하루 금액 (억원)"),
    # ── 복합 ──
    Sig("complex", "복합신호", "배치 산출", "복합신호 전환", "복합신호 {sig} 전환",
        (Param("sig", "choice", "등급", (("STRONG_BUY", "강력매수"), ("BUY", "매수"), ("SELL", "매도"),
                                         ("STRONG_SELL", "강력매도")), "STRONG_BUY"),),
        lambda q, k, a: (f"{q.t(k)}.complex_signal = %s AND COALESCE({q.t(k + 1)}.complex_signal, '') <> %s",
                         [a["sig"], a["sig"]]), lambda a: "buy" if "BUY" in a["sig"] else "sell"),
)
SIGNALS = {s.id: s for s in _LIST}

PRESETS: tuple[dict, ...] = (
    {"name": "추세 전환 매수", "mode": "any", "window": 3, "signals": [
        {"id": "ma_cross", "params": {"ma1": "5", "ma2": "20", "dir": "up"}},
        {"id": "macd_sig", "params": {"dir": "up"}},
        {"id": "ichi_cloud", "params": {"dir": "up"}}]},
    {"name": "바닥 반등", "mode": "any", "window": 5, "signals": [
        {"id": "rsi_level", "params": {"level": 30, "dir": "up"}},
        {"id": "bb_break", "params": {"line": "lower", "dir": "up"}},
        {"id": "cdl_hammer", "params": {}}, {"id": "cdl_morning_star", "params": {}},
        {"id": "cdl_bullish_engulfing", "params": {}}]},
    {"name": "수급 + 돌파", "mode": "all", "window": 5, "signals": [
        {"id": "inv_turn", "params": {"who": "frgn", "dir": "up"}},
        {"id": "price_ma", "params": {"ma": "20", "dir": "up"}}]},
    {"name": "52주 신고가", "mode": "any", "window": 1, "signals": [
        {"id": "new_extreme", "params": {"n": "250", "mode": "high"}}]},
    {"name": "하락 경고 (매도 신호)", "mode": "any", "window": 3, "signals": [
        {"id": "ma_cross", "params": {"ma1": "5", "ma2": "20", "dir": "down"}},
        {"id": "ichi_cloud", "params": {"dir": "down"}},
        {"id": "cdl_bearish_engulfing", "params": {}}, {"id": "cdl_evening_star", "params": {}}]},
)

SIDE_LABEL = {"buy": "매수", "sell": "매도", "watch": "관심"}


def _side_by(sig: Sig) -> dict | None:
    """매수·매도를 가르는 선택지 — 화면이 검색 전에도 성격을 보이도록 {param, map} 로 내보낸다."""
    base = {p.name: p.default for p in sig.params}
    for p in sig.params:
        if p.kind != "choice":
            continue
        sides = {value: sig.side({**base, p.name: value}) for value, _ in p.choices}
        if len(set(sides.values())) > 1:
            return {"param": p.name, "map": sides}
    return None


def catalog() -> dict:
    return {
        "signals": [
            {"id": s.id, "group": s.group, "sub": s.sub, "label": s.label, "name": s.name,
             "params": [p.spec() for p in s.params], "hint": s.hint,
             "side": s.side({p.name: p.default for p in s.params}), "side_by": _side_by(s)}
            for s in _LIST
        ],
        "signal_presets": list(PRESETS),
        "windows": list(WINDOWS),
        "signal_limits": {"signals": MAX_SIGNALS, "ago": MAX_AGO},
    }


def title(sig: Sig, args: dict) -> str:
    out = sig.name
    for p in sig.params:
        out = out.replace("{" + p.name + "}", p.text(args[p.name]))
    return out


def _validate(item, n: int) -> tuple[Sig, dict, int, bool]:
    if not isinstance(item, dict):
        raise ScanError(f"신호 {n + 1}: 객체가 아니다")
    sig = SIGNALS.get(str(item.get("id", "")))
    if sig is None:
        raise ScanError(f"모르는 신호: {item.get('id')!r}")
    raw = item.get("params") or {}
    if not isinstance(raw, dict):
        raise ScanError(f"{sig.label}: params 는 객체")
    unknown = set(raw) - {p.name for p in sig.params}
    if unknown:
        raise ScanError(f"{sig.label}: 모르는 설정 {sorted(unknown)}")
    args = {p.name: p.validate(raw.get(p.name), sig.label) for p in sig.params}
    if sig.id == "ma_cross" and args["ma1"] == args["ma2"]:
        raise ScanError("이평 크로스: 두 기간이 같다")
    count = item.get("min_count", 1)
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 60:
        raise ScanError(f"{sig.label}: 발생 횟수는 1~60 정수")
    exclude = item.get("exclude", False)
    if not isinstance(exclude, bool):
        raise ScanError(f"{sig.label}: exclude 는 참/거짓")
    return sig, args, count, exclude


def _signals(raw) -> list[tuple[Sig, dict, int, bool]]:
    if not isinstance(raw, list) or not raw:
        raise ScanError("신호를 하나 이상 골라야 한다")
    if len(raw) > MAX_SIGNALS:
        raise ScanError(f"신호는 {MAX_SIGNALS}개까지")
    return [_validate(it, n) for n, it in enumerate(raw)]


def _cal(dates: list[str]) -> tuple[str, list]:
    rows = " UNION ALL ".join(["SELECT CAST(%s AS DATE), %s"] * len(dates))
    params: list = []
    for rn, d in enumerate(dates):
        params += [d, rn]
    return f"WITH cal (d, rn) AS ({rows}) ", params


def _events(repo, chosen, dates: list[str], start: str, end: str, ticker: str | None) -> list[dict]:
    """프레임 신호의 (종목, 날짜, 신호) — 행마다 s{i} 플래그."""
    frame = [(i, sig, args) for i, (sig, args, *_rest) in enumerate(chosen) if sig.event]
    if not frame:
        return []
    q = LongQ(dates[0])
    flags, flag_params = [], []
    for i, sig, args in frame:
        sql, ps = sig.event(q, 0, args)
        flags.append(f"CASE WHEN COALESCE(({sql}), FALSE) THEN 1 ELSE 0 END AS s{i}")
        flag_params.extend(ps)
    cal_sql, cal_params = _cal(dates)
    where = ["p0.stck_bsop_date BETWEEN %s AND %s", "p0.short_code REGEXP '^[0-9A-Z]{6}$'"]
    where_params: list = [start, end]
    if ticker:
        where.append("p0.short_code = %s")
        where_params.append(ticker)
    sql = (
        f"{cal_sql}SELECT * FROM (SELECT p0.short_code, p0.stck_bsop_date AS d, p0.stck_clpr AS close, {', '.join(flags)} "
        # 달력 별칭은 cr — c0 는 캔들 패턴 테이블(q.c(0)) 차지다
        f"FROM daily_stock_prices p0 JOIN cal cr ON cr.d = p0.stck_bsop_date {' '.join(q.joins)} "
        f"WHERE {' AND '.join(where)}) x WHERE {' OR '.join(f's{i} = 1' for i, *_ in frame)}"
    )
    rows = repo.db.query(sql, [*cal_params, *flag_params, *q.params, *where_params], limit=200000)
    out = []
    for r in rows:
        for i, *_ in frame:
            if r.get(f"s{i}"):
                out.append({"code": r["short_code"], "date": _as_ymd(r["d"]), "sig": i, "close": _f(r["close"])})
    return out


def _extremes(repo, cache, lock, idx: int, args: dict, dates_all: list[str], start: str, end: str,
              ticker: str | None) -> list[dict]:
    """N봉 신고·신저가 갱신 — 그날 고가(저가)가 직전 N봉 최고가(최저가)를 넘은 날 (HTS 기준)."""
    n = int(args["n"])
    high = args["mode"] == "high"
    # 그날 적재 행 수를 키에 넣는다 — 배치가 반쯤 들어온 날의 결과를 계속 쓰지 않도록
    loaded = repo.db.query("SELECT COUNT(*) AS n FROM daily_stock_prices WHERE stck_bsop_date = %s", [end], limit=1)
    key = (start, end, n, high, ticker, int((loaded[0] if loaded else {}).get("n") or 0))
    with lock:
        hit = cache.get(key)
    if hit is None:
        # start 보다 N 영업일 앞부터 읽어야 첫날도 비교할 수 있다
        pos = dates_all.index(start) if start in dates_all else len(dates_all) - 1
        if pos + n >= len(dates_all):
            raise ScanError(f"과거 데이터가 부족하다 ({n}봉 신고·신저가)")
        scan_from = dates_all[pos + n]
        if ticker:
            # 종목 하나 (차트 화살표): 창 함수로 날마다 정확히 직전 N봉과 비교
            cmp = "stck_hgpr > ph" if high else "stck_lwpr < pl"
            rows = repo.db.query(
                "SELECT short_code, stck_bsop_date AS d, stck_clpr AS close FROM ("
                "  SELECT short_code, stck_bsop_date, stck_clpr, stck_hgpr, stck_lwpr,"
                "         MAX(stck_hgpr) OVER w AS ph, MIN(stck_lwpr) OVER w AS pl, COUNT(*) OVER w AS pc"
                "  FROM daily_stock_prices WHERE stck_bsop_date BETWEEN %s AND %s AND short_code = %s"
                "  WINDOW w AS (PARTITION BY short_code ORDER BY stck_bsop_date ROWS BETWEEN %s PRECEDING AND 1 PRECEDING)"
                f") x WHERE stck_bsop_date BETWEEN %s AND %s AND pc >= %s AND {cmp}",
                [scan_from, end, ticker, n, start, end, n], limit=MAX_MARK_DAYS + 10,
            )
        else:
            rows = _extremes_market(repo, n, high, dates_all[pos + 1], scan_from, start, end)
        hit = [{"code": r["short_code"], "date": _as_ymd(r["d"]), "close": _f(r["close"])} for r in rows]
        with lock:
            if len(cache) > 16:
                cache.clear()
            cache[key] = hit
    return [{**h, "sig": idx} for h in hit]


def _extremes_market(repo, n: int, high: bool, pre_end: str, pre_start: str, start: str, end: str) -> list[dict]:
    """전 종목: 창 시작 전 N봉의 최고·최저(GROUP BY 한 번) + 창 안의 날을 차례로 굴린다.

    창 안 j번째 날은 '창 시작 전 N봉 + 창 안 앞선 j봉'과 비교한다 — 봉 범위가 1이면 정확히 직전 N봉,
    길면 비교 구간이 j봉 더 길다(더 엄격). 창 함수로 1년치 전 종목을 정렬하는 것보다 몇 배 빠르다.
    """
    pre = repo.db.query(
        "SELECT short_code, MAX(stck_hgpr) AS hi, MIN(stck_lwpr) AS lo, COUNT(*) AS cnt FROM daily_stock_prices "
        "WHERE stck_bsop_date BETWEEN %s AND %s GROUP BY short_code",
        [pre_start, pre_end], limit=20000,
    )
    base = {r["short_code"]: r for r in pre if (r.get("cnt") or 0) >= n}   # 차트(pc >= n)와 같은 기준
    days = repo.db.query(
        "SELECT short_code, stck_bsop_date AS d, stck_hgpr AS hi, stck_lwpr AS lo, stck_clpr AS close "
        "FROM daily_stock_prices WHERE stck_bsop_date BETWEEN %s AND %s ORDER BY short_code, stck_bsop_date",
        [start, end], limit=400000,
    )
    out, run = [], {}
    for r in days:
        code = r["short_code"]
        if code not in base:
            continue
        ref = run.get(code)
        if ref is None:
            ref = _f(base[code]["hi"] if high else base[code]["lo"])
        bar = _f(r["hi"] if high else r["lo"])
        if bar is not None and ref is not None and (bar > ref if high else bar < ref):
            out.append(r)
        if bar is not None:
            ref = bar if ref is None else (max(ref, bar) if high else min(ref, bar))
        run[code] = ref
    return out


def _target(request) -> tuple[str, list[str]]:
    target = request.get("target") or {}
    if not isinstance(target, dict):
        raise ScanError("target 은 객체")
    market = str(target.get("market") or "ALL").upper()
    if market != "ALL" and market not in _MARKETS:
        raise ScanError(f"market 은 ALL/KOSPI/KOSDAQ 중 하나 ({market})")
    excludes = target.get("excludes", list(DEFAULT_EXCLUDES))
    if not isinstance(excludes, list) or any(not isinstance(e, str) or e not in {x for x, _, _ in EXCLUDES} for e in excludes):
        raise ScanError("excludes 에 모르는 항목이 있다")
    return market, excludes


def _universe(repo, dates: list[str], market: str, excludes: list[str]) -> dict[str, dict]:
    """대상변경을 통과한 종목의 최근 시세 (종가·등락률·거래대금)."""
    q = Q(dates, 0)
    q.p(1)
    where = ["p0.stck_bsop_date = %s", "p0.short_code REGEXP '^[0-9A-Z]{6}$'"]
    params: list = [dates[0]]
    if market != "ALL":
        where.append(f"p0.short_code IN (SELECT short_code FROM {_MARKETS[market]})")
    if "preferred" in excludes:
        where.append("RIGHT(p0.short_code, 1) = '0'")
    if "halted" in excludes:
        where.append("p0.acml_vol > 0")
    codes = sorted({c for e in excludes for c in _EXCLUDE_STATUS.get(e, ())})
    if codes:
        where.append(f"COALESCE({q.val()}.iscd_stat_cls_code, '') NOT IN ({', '.join(['%s'] * len(codes))})")
        params.extend(codes)
    rows = repo.db.query(
        "SELECT p0.short_code, p0.stck_clpr AS close, p1.stck_clpr AS prev, p0.acml_tr_pbmn AS value "
        f"FROM daily_stock_prices p0 {' '.join(q.joins)} WHERE {' AND '.join(where)}",
        [*q.params, *params], limit=10000,
    )
    out = {}
    for r in rows:
        close, prev = _f(r["close"]), _f(r["prev"])
        out[r["short_code"]] = {"close": close, "value": _f(r["value"]),
                                "change_pct": round((close / prev - 1) * 100, 2) if close and prev else None}
    return out


def run(repo, request: dict, *, is_etf_name, cache: dict, lock: threading.Lock) -> dict:
    chosen = _signals(request.get("signals"))
    if all(ex for *_, ex in chosen):
        raise ScanError("제외가 아닌 신호가 하나는 있어야 한다")
    ago = request.get("ago", 0)
    if isinstance(ago, bool) or not isinstance(ago, int) or not 0 <= ago <= MAX_AGO:
        raise ScanError(f"ago(검색 기준)는 0~{MAX_AGO} 봉전")
    window = request.get("window", 1)
    if isinstance(window, bool) or not isinstance(window, int) or window not in WINDOWS:
        raise ScanError(f"window(봉 범위)는 {', '.join(map(str, WINDOWS))} 중 하나")
    mode = request.get("mode", "any")
    if not isinstance(mode, str) or mode not in ("any", "all"):
        raise ScanError("mode 는 any(하나라도) 또는 all(모두)")
    limit = request.get("limit", 500)
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ScanError("limit 은 정수")
    limit = max(1, min(limit, 1000))
    market, excludes = _target(request)
    for sig, args, count, exclude in chosen:
        if count > window and not exclude:            # 제외 신호는 횟수를 보지 않는다
            raise ScanError(f"{title(sig, args)}: 발생 횟수({count})가 봉 범위({window})보다 크다")

    longest = max([int(a["n"]) for s, a, *_ in chosen if s.extreme] or [0])
    dates = [str(d) for d in repo.recent_trading_dates(ago + window + max(8, longest + 2))]
    if len(dates) < ago + window + 2:
        raise ScanError("과거 데이터가 부족하다")
    win = dates[ago:ago + window]                           # 내림차순 — win[0] 이 검색 기준일
    start, end = win[-1], win[0]

    events = _events(repo, chosen, dates, start, end, None)
    for i, (sig, args, *_) in enumerate(chosen):
        if sig.extreme:
            events += _extremes(repo, cache, lock, i, args, dates, start, end, None)

    quotes = _universe(repo, dates, market, excludes)
    by: dict[str, list[dict]] = {}
    for ev in events:
        if ev["code"] in quotes:
            by.setdefault(ev["code"], []).append(ev)

    names = repo._names(sorted(by))
    drop_etf, drop_spac = "etf" in excludes, "spac" in excludes
    win_asc = sorted(_as_ymd(d) for d in win)
    sides = [sig.side(args) for sig, args, *_ in chosen]
    results = []
    for code, evs in by.items():
        name = names.get(code, "")
        if name and ((drop_etf and is_etf_name(name)) or (drop_spac and "스팩" in name)):
            continue
        counts = [0] * len(chosen)
        for ev in evs:
            counts[ev["sig"]] += 1
        ok = True
        hits = []
        for i, (_, _, need, exclude) in enumerate(chosen):
            if exclude:
                if counts[i]:
                    ok = False
                continue
            hits.append(counts[i] >= need)
        if not ok or not (any(hits) if mode == "any" else all(hits)):
            continue
        q = quotes[code]
        shown = sorted((ev for ev in evs if not chosen[ev["sig"]][3]), key=lambda e: (e["date"], -e["sig"]), reverse=True)
        latest = shown[0]
        cells: dict[str, set] = {}
        for ev in shown:
            cells.setdefault(ev["date"], set()).add(sides[ev["sig"]])
        results.append({
            "ticker": code, "name": name, "close": q["close"], "change_pct": q["change_pct"], "value": q["value"],
            "signals": [{"i": ev["sig"], "date": ev["date"], "side": sides[ev["sig"]],
                         "ret_pct": _ret(ev["close"], q["close"])} for ev in shown],
            "count": len(shown), "latest": latest["date"], "latest_side": sides[latest["sig"]],
            "ret_pct": _ret(latest["close"], q["close"]),
            "matrix": [_cell(cells.get(d)) for d in win_asc],
        })
    results.sort(key=lambda r: (r["latest"], r["count"], r["value"] or 0), reverse=True)

    stats = []
    for i, (sig, args, need, exclude) in enumerate(chosen):
        rets = [next(s["ret_pct"] for s in r["signals"] if s["i"] == i) for r in results
                if any(s["i"] == i for s in r["signals"])]
        rets = [x for x in rets if x is not None]
        stocks = sum(1 for r in results if any(s["i"] == i for s in r["signals"]))
        stats.append({
            "i": i, "id": sig.id, "name": title(sig, args), "side": sides[i], "min_count": need, "exclude": exclude,
            "stocks": stocks, "events": sum(1 for r in results for s in r["signals"] if s["i"] == i),
            "avg_ret": round(statistics.fmean(rets), 2) if rets else None,
            "win_rate": round(sum(1 for x in rets if x > 0) / len(rets) * 100, 1) if rets else None,
        })
    return {
        "kind": "signals", "trade_date": _as_ymd(end), "from_date": _as_ymd(start), "latest_date": _as_ymd(dates[0]),
        "window": window, "ago": ago, "mode": mode, "dates": win_asc, "stats": stats,
        "count": len(results), "results": results[:limit],
    }


def _ret(then, now) -> float | None:
    if not then or not now:
        return None
    return round((now / then - 1) * 100, 2)


_CODE = re.compile(r"[0-9A-Z]{6}")


def marks(repo, request: dict, *, cache: dict, lock: threading.Lock) -> dict:
    """종목 하나의 신호 발생 봉 — 차트 화살표."""
    ticker = str(request.get("ticker", ""))
    if not _CODE.fullmatch(ticker):
        raise ScanError("ticker 는 6자리 종목코드")
    chosen = _signals(request.get("signals"))
    days = request.get("days", 250)
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_MARK_DAYS:
        raise ScanError(f"days 는 1~{MAX_MARK_DAYS}")
    longest = max([int(a["n"]) for s, a, *_ in chosen if s.extreme] or [0])
    dates = [str(d) for d in repo.recent_trading_dates(days + max(8, longest + 2))]
    if len(dates) < 3:
        raise ScanError("과거 데이터가 부족하다")
    span = dates[:days]
    start, end = span[-1], span[0]
    events = _events(repo, chosen, dates, start, end, ticker)
    for i, (sig, args, *_) in enumerate(chosen):
        if sig.extreme:
            events += _extremes(repo, cache, lock, i, args, dates, start, end, ticker)
    out = [{"date": ev["date"], "i": ev["sig"], "side": chosen[ev["sig"]][0].side(chosen[ev["sig"]][1]),
            "name": title(chosen[ev["sig"]][0], chosen[ev["sig"]][1])} for ev in events]
    out.sort(key=lambda m: (m["date"], m["i"]))
    return {"ticker": ticker, "from_date": _as_ymd(start), "to_date": _as_ymd(end), "marks": out,
            "signals": [{"i": i, "name": title(s, a), "side": s.side(a)} for i, (s, a, *_) in enumerate(chosen)]}
