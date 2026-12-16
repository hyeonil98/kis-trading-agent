/* HTS 형 캔들 차트 엔진 (Canvas).
 *
 * 왜 Canvas 인가: 휠 확대·드래그 이동마다 수백 개의 봉을 다시 그린다. SVG 노드로는
 * 프레임이 떨어진다. React 는 껍데기(툴바·패널)만 맡고, 그리기는 여기서 직접 한다.
 *
 * 색 규칙 — **색은 상승(빨강)·하락(파랑)에만 쓴다.** 이동평균·볼린저·시그널 같은
 * 지표선은 무채색으로 두고 진하기·선 모양(실선/긴 점선/짧은 점선)·끝 라벨로 구분한다.
 * DS 의 상승·하락색 옆에 둘 계열 색을 검증해 보면 (dataviz validate_palette, all-pairs)
 * 다크 모드에서 통과하는 조합이 없다 — 지표선이 상승/하락 신호로 읽히면 안 된다.
 * 모든 색은 DS 토큰을 읽는다 (테마 전환 시 다시 읽는다).
 *
 * 창(pane): 가격 · 거래량 · RSI · MACD. 창마다 자기 세로축 하나 (이중축 없음).
 * 조작: 휠=확대/축소(커서 기준) · 드래그=이동 · 더블클릭=초기화 · ←/→ 이동 · +/- 확대
 */
import { bollinger, extent, macd, niceTicks, rsi, sma } from "../lib/indicators.js";
import { marksByBar } from "../lib/signal.js";

export const MA_STYLES = [
  // n, 진하기 토큰, 선 굵기, 점선
  { n: 5, ink: "--ink", width: 1.25, dash: [] },
  { n: 20, ink: "--ink-dim", width: 2, dash: [] },
  { n: 60, ink: "--ink-dim", width: 1.5, dash: [7, 4] },
  { n: 120, ink: "--ink-faint", width: 1.5, dash: [2, 3] },
];

const AXIS_W = 70;
const TIME_H = 22;
const PANE_H = { volume: 72, rsi: 84, macd: 96 };
const MIN_BARS = 15;
const RIGHT_PAD_BARS = 4;   // 마지막 봉 오른쪽 여백 (HTS 관례)
const WEEKDAY = ["일", "월", "화", "수", "목", "금", "토"];

const won = v => (v == null ? "—" : Math.round(v).toLocaleString("ko-KR"));
const pct = v => (v == null ? "—" : (v > 0 ? "+" : "") + v.toFixed(2) + "%");
export function compactNum(v) {
  if (v == null || Number.isNaN(v)) return "—";
  const a = Math.abs(v), s = v < 0 ? "-" : "";
  if (a >= 1e12) return s + (a / 1e12).toFixed(1).replace(/\.0$/, "") + "조";
  if (a >= 1e8) return s + (a / 1e8).toFixed(1).replace(/\.0$/, "") + "억";
  if (a >= 1e4) return s + (a / 1e4).toFixed(1).replace(/\.0$/, "") + "만";
  return s + a.toLocaleString("ko-KR", { maximumFractionDigits: 2 });
}

/** 봉의 날짜/시각 표기. period: D/W/M/m */
export function barLabel(c, period, long = false) {
  const y = c.date.slice(0, 4), m = c.date.slice(4, 6), d = c.date.slice(6, 8);
  if (period === "m") return `${long ? `${m}/${d} ` : ""}${(c.time || "").slice(0, 2)}:${(c.time || "").slice(2, 4)}`;
  if (period === "M") return `${y}.${m}`;
  if (!long) return `${m}/${d}`;
  const wd = WEEKDAY[new Date(+y, +m - 1, +d).getDay()];
  return `${y}.${m}.${d} (${wd})`;
}

function today() {
  const d = new Date();
  return `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, "0")}${String(d.getDate()).padStart(2, "0")}`;
}

/** 일봉 끝에 오늘 봉을 현재가로 채운다.
 *
 * 일봉은 DB(어제까지 적재)에서 오는 경우가 많다 — 그대로 두면 차트가 현재가보다 하루 늦다.
 * 오늘 봉이 이미 있으면 시세로 덮고(장중 갱신), 없으면 붙인다. 거래가 없었던 날(시가 0)은 건드리지 않는다.
 * 주·월·분봉은 KIS 가 오늘까지 주므로 대상이 아니다. */
export function mergeQuote(candles, quote, period, date = today()) {
  if (period !== "D" || !candles?.length || !quote?.price || !quote.open) return candles;
  const last = candles[candles.length - 1];
  if (last.date > date) return candles;
  const bar = {
    date, open: quote.open, high: Math.max(quote.high || 0, quote.price), low: Math.min(quote.low || quote.price, quote.price),
    close: quote.price, volume: quote.volume || 0,
  };
  return last.date === date ? [...candles.slice(0, -1), bar] : [...candles, bar];
}

export class HtsChart {
  constructor(canvas, { onHover } = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.onHover = onHover;
    this.candles = [];
    this.period = "D";
    this.opts = { ma: [5, 20, 60, 120], bb: false, volume: true, rsi: true, macd: true };
    this.from = 0; this.to = 0;
    this.hover = null;     // { i, x, y }
    this.marks = [];       // 신호검색 화살표 [{date, side, name}]
    this.markAt = new Map();
    this.drag = null;
    this.raf = 0;
    this._bind();
  }

  // ── 데이터 ──

  setData(candles, period, { keepView = false } = {}) {
    const prevLen = this.candles.length;
    this.candles = candles || [];
    this.period = period;
    const c = this.candles.map(b => b.close);
    this.ind = {
      ma: Object.fromEntries(MA_STYLES.map(s => [s.n, sma(c, s.n)])),
      bb: bollinger(c, 20, 2),
      rsi: rsi(c, 14),
      macd: macd(c),
      volMa: sma(this.candles.map(b => b.volume), 20),
    };
    this.markAt = marksByBar(this.candles, this.marks);
    if (keepView && prevLen) {
      // 실시간 갱신으로 봉이 늘면 보던 창을 그만큼 밀어 준다 (오른쪽 끝을 보고 있었을 때만)
      const grew = this.candles.length - prevLen;
      if (this.to >= prevLen - 1) { this.from += grew; this.to += grew; }
    } else {
      this.resetView();
    }
    this.request();
  }

  /** 신호 발생 봉에 화살표 — 매수 ▲(봉 아래, 상승색) · 매도 ▼(봉 위, 하락색) · 관심 ◆ (키움 [0600] 신호검색처럼) */
  setMarks(marks) {
    this.marks = marks || [];
    this.markAt = marksByBar(this.candles, this.marks);
    this.request();
  }

  setOptions(opts) {
    this.opts = { ...this.opts, ...opts };
    this.request();
  }

  /** 기본 창: 최근 N봉 (일봉 120 · 분봉 90 · 주/월 전체에 가깝게) */
  resetView(bars) {
    const n = this.candles.length;
    const want = bars || ({ D: 120, W: 104, M: 120, m: 90 }[this.period] || 120);
    this.to = n - 1 + RIGHT_PAD_BARS;
    this.from = Math.max(-2, this.to - Math.min(want, n + RIGHT_PAD_BARS));
    this.request();
  }

  zoom(factor, anchorIndex) {
    const n = this.candles.length;
    if (!n) return;
    const span = this.to - this.from;
    const next = Math.max(MIN_BARS, Math.min(n + RIGHT_PAD_BARS + 2, span * factor));
    const a = anchorIndex ?? this.to;
    const r = (a - this.from) / span;
    this.from = a - next * r;
    this.to = this.from + next;
    this._clamp();
    this.request();
  }

  pan(bars) {
    this.from += bars; this.to += bars;
    this._clamp();
    this.request();
  }

  _clamp() {
    const n = this.candles.length, span = this.to - this.from;
    const maxTo = n - 1 + RIGHT_PAD_BARS + span * 0.5;   // 오른쪽으로는 빈 공간 절반까지
    const minFrom = -span * 0.5;
    if (this.to > maxTo) { this.to = maxTo; this.from = maxTo - span; }
    if (this.from < minFrom) { this.from = minFrom; this.to = minFrom + span; }
  }

  // ── 배치 ──

  _layout() {
    const W = this.cssW, H = this.cssH;
    const plotR = W - AXIS_W;
    const subs = ["volume", "rsi", "macd"].filter(k => this.opts[k]);
    const subH = subs.reduce((s, k) => s + PANE_H[k], 0);
    const priceH = Math.max(160, H - TIME_H - subH);
    const panes = [{ key: "price", top: 0, h: priceH }];
    let y = priceH;
    for (const k of subs) { panes.push({ key: k, top: y, h: PANE_H[k] }); y += PANE_H[k]; }
    return { W, H, plotL: 0, plotR, panes, timeTop: y };
  }

  _x(i, L) {
    const bw = (L.plotR - L.plotL) / (this.to - this.from);
    return L.plotL + (i - this.from + 0.5) * bw;
  }

  _index(px, L) {
    const bw = (L.plotR - L.plotL) / (this.to - this.from);
    return Math.round(this.from + (px - L.plotL) / bw - 0.5);
  }

  // ── 그리기 ──

  request() {
    if (this.raf) return;
    this.raf = requestAnimationFrame(() => { this.raf = 0; this.draw(); });
  }

  resize() {
    const r = this.canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    this.cssW = Math.max(300, r.width); this.cssH = Math.max(320, r.height);
    this.canvas.width = Math.round(this.cssW * dpr);
    this.canvas.height = Math.round(this.cssH * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.request();
  }

  _tokens() {
    const cs = getComputedStyle(this.canvas);
    const v = n => cs.getPropertyValue(n).trim();
    return {
      up: v("--up"), down: v("--down"), ink: v("--ink"), dim: v("--ink-dim"), faint: v("--ink-faint"),
      inv: v("--ink-inv"), panel: v("--panel"), panel2: v("--panel-2"), line: v("--line"),
      soft: v("--line-soft"), strong: v("--line-strong"), accent: v("--accent"),
      "--ink": v("--ink"), "--ink-dim": v("--ink-dim"), "--ink-faint": v("--ink-faint"),
      font: v("--font-ui") || "sans-serif", mono: v("--font-mono") || "monospace",
    };
  }

  draw() {
    const { ctx } = this;
    if (!this.cssW) this.resize();
    const T = this._tokens();
    const L = this._layout();
    ctx.clearRect(0, 0, L.W, L.H);
    ctx.fillStyle = T.panel; ctx.fillRect(0, 0, L.W, L.H);
    const n = this.candles.length;
    if (!n) {
      ctx.fillStyle = T.faint; ctx.font = `13px ${T.font}`; ctx.textAlign = "center";
      ctx.fillText("데이터가 없다", L.W / 2, L.H / 2);
      return;
    }
    const i0 = Math.max(0, Math.floor(this.from)), i1 = Math.min(n - 1, Math.ceil(this.to));
    const hi = this.hover && this.hover.i >= 0 && this.hover.i < n ? this.hover.i : n - 1;
    this.scales = {};

    this._timeAxis(T, L, i0, i1);
    for (const p of L.panes) this[`_pane_${p.key}`](T, L, p, i0, i1, hi);
    // 창 경계선
    ctx.strokeStyle = T.line; ctx.lineWidth = 1;
    for (const p of L.panes.slice(1)) this._hline(p.top, 0, L.W);
    this._hline(L.timeTop, 0, L.W);
    ctx.beginPath(); ctx.moveTo(L.plotR + 0.5, 0); ctx.lineTo(L.plotR + 0.5, L.timeTop); ctx.stroke();
    if (this.hover) this._crosshair(T, L);
  }

  _hline(y, x0, x1) {
    const c = this.ctx;
    c.beginPath(); c.moveTo(x0, Math.round(y) + 0.5); c.lineTo(x1, Math.round(y) + 0.5); c.stroke();
  }

  _clip(L, p, fn) {
    const c = this.ctx;
    c.save(); c.beginPath(); c.rect(L.plotL, p.top, L.plotR - L.plotL, p.h); c.clip(); fn(); c.restore();
  }

  _yScale(p, lo, hi, padTop = 26, padBot = 8, padRatio = 0.04) {
    const span = hi - lo || Math.abs(hi) * 0.02 || 1;
    lo -= span * padRatio; hi += span * padRatio;
    const top = p.top + padTop, bot = p.top + p.h - padBot;
    const y = v => bot - ((v - lo) / (hi - lo)) * (bot - top);
    y.inv = py => lo + ((bot - py) / (bot - top)) * (hi - lo);
    y.lo = lo; y.hi = hi;
    return y;
  }

  _axisLabels(T, L, y, ticks, fmt) {
    const c = this.ctx;
    c.font = `10.5px ${T.font}`; c.textAlign = "left"; c.textBaseline = "middle";
    for (const t of ticks) {
      const py = y(t);
      c.strokeStyle = T.soft; this._hline(py, L.plotL, L.plotR);
      c.fillStyle = T.faint; c.fillText(fmt(t), L.plotR + 6, py);
    }
  }

  _line(L, values, y, i0, i1, style) {
    const c = this.ctx;
    c.save();
    c.strokeStyle = style.color; c.lineWidth = style.width || 1.5; c.setLineDash(style.dash || []);
    c.lineJoin = "round"; c.lineCap = "round";
    c.beginPath();
    let pen = false;
    for (let i = Math.max(0, i0 - 1); i <= Math.min(values.length - 1, i1 + 1); i++) {
      const v = values[i];
      if (v == null) { pen = false; continue; }
      const px = this._x(i, L), py = y(v);
      if (pen) c.lineTo(px, py); else { c.moveTo(px, py); pen = true; }
    }
    c.stroke(); c.restore();
  }

  /** 창 왼쪽 위 범례: [{label, value, color?, swatch?}] — 텍스트는 잉크색, 계열 표시는 작은 견본으로 */
  _legend(T, L, p, items, row = 0) {
    const c = this.ctx;
    c.font = `11px ${T.font}`; c.textBaseline = "middle"; c.textAlign = "left";
    let x = L.plotL + 8;
    let y = p.top + 10 + row * 15;
    for (const it of items) {
      // 좁은 화면: 다음 항목이 넘치면 줄을 바꾼다
      c.font = `${it.bold ? 600 : 400} 11px ${T.font}`;
      const need = (it.swatch ? 18 : 0) + (it.label ? c.measureText(it.label).width + 4 : 0) + c.measureText(it.value).width;
      c.font = `11px ${T.font}`;
      if (x > L.plotL + 8 && x + need > L.plotR - 4) { x = L.plotL + 8; y += 15; row += 1; }
      if (it.swatch) {
        c.save(); c.strokeStyle = it.swatch.color; c.lineWidth = it.swatch.width || 1.5;
        c.setLineDash(it.swatch.dash || []); c.beginPath(); c.moveTo(x, y); c.lineTo(x + 14, y); c.stroke(); c.restore();
        x += 18;
      }
      if (it.label) { c.fillStyle = T.faint; c.fillText(it.label, x, y); x += c.measureText(it.label).width + 4; }
      c.fillStyle = it.color || T.ink;
      c.font = `${it.bold ? 600 : 400} 11px ${T.font}`;
      c.fillText(it.value, x, y); x += c.measureText(it.value).width + 12;
      c.font = `11px ${T.font}`;
    }
    return row + 1;
  }

  /** 범례가 몇 줄 차지할지 (그리지 않고) — 가격 창 위 여백을 정하는 데 쓴다 */
  _legendRows(T, L, items) {
    const c = this.ctx;
    let x = L.plotL + 8, rows = 1;
    for (const it of items) {
      c.font = `${it.bold ? 600 : 400} 11px ${T.font}`;
      const need = (it.swatch ? 18 : 0) + (it.label ? c.measureText(it.label).width + 4 : 0) + c.measureText(it.value).width;
      if (x > L.plotL + 8 && x + need > L.plotR - 4) { x = L.plotL + 8; rows += 1; }
      x += need + 12;
    }
    return rows;
  }

  _timeAxis(T, L, i0, i1) {
    const c = this.ctx;
    const bw = (L.plotR - L.plotL) / (this.to - this.from);
    const every = Math.max(1, Math.ceil(84 / bw));
    c.font = `10.5px ${T.font}`; c.textAlign = "center"; c.textBaseline = "middle"; c.fillStyle = T.faint;
    c.strokeStyle = T.soft; c.lineWidth = 1;
    for (let i = i0; i <= i1; i++) {
      if ((this.candles.length - 1 - i) % every) continue;
      const px = this._x(i, L);
      c.beginPath(); c.moveTo(Math.round(px) + 0.5, 0); c.lineTo(Math.round(px) + 0.5, L.timeTop); c.stroke();
      c.fillText(barLabel(this.candles[i], this.period), px, L.timeTop + TIME_H / 2);
    }
  }

  _pane_price(T, L, p, i0, i1, hi) {
    const c = this.ctx, C = this.candles, o = this.opts, I = this.ind;
    const overlays = [...o.ma.map(n => I.ma[n])];
    if (o.bb) overlays.push(I.bb.upper, I.bb.lower);
    const [lo, hiV] = extent([C.map(b => b.low), C.map(b => b.high), ...overlays], i0, i1);
    const b = C[hi], pb = C[hi - 1];
    const chg = pb ? (b.close / pb.close - 1) * 100 : null;
    const dirCol = chg == null ? T.ink : chg > 0 ? T.up : chg < 0 ? T.down : T.ink;
    const barItems = [
      { label: "", value: barLabel(b, this.period, true), color: T.dim },
      { label: "시", value: won(b.open) }, { label: "고", value: won(b.high) },
      { label: "저", value: won(b.low) }, { label: "종", value: won(b.close), bold: true },
      { label: "", value: (chg != null && chg > 0 ? "▲" : chg < 0 ? "▼" : "") + pct(chg), color: dirCol },
    ];
    const maItems = MA_STYLES.filter(s => o.ma.includes(s.n)).map(s => ({
      swatch: { color: T[s.ink], width: s.width, dash: s.dash }, label: `MA${s.n}`, value: won(I.ma[s.n][hi]),
    }));
    if (o.bb) maItems.push({ swatch: { color: T.faint, width: 1 }, label: "BB", value: `${won(I.bb.upper[hi])} / ${won(I.bb.lower[hi])}` });
    const sigItems = this.marks.length ? this._signalItems(T, hi) : [];
    const legendRows = this._legendRows(T, L, barItems) + (maItems.length ? this._legendRows(T, L, maItems) : 0)
      + (sigItems.length ? this._legendRows(T, L, sigItems) : 0);
    const y = this._yScale(p, lo, hiV, 14 + legendRows * 15 + 14 + (sigItems.length ? 10 : 0), sigItems.length ? 30 : 18);
    this.scales.price = { y, p };
    this._axisLabels(T, L, y, niceTicks(y.lo, y.hi, Math.max(3, Math.floor(p.h / 60))), won);

    const bw = (L.plotR - L.plotL) / (this.to - this.from);
    const body = Math.max(1, Math.min(14, bw * 0.7));
    this._clip(L, p, () => {
      if (o.bb) {
        // 밴드 면 — 아주 옅게. 가격보다 뒤에
        c.save(); c.fillStyle = T.panel2; c.beginPath();
        let started = false;
        for (let i = i0; i <= i1; i++) { const v = I.bb.upper[i]; if (v == null) continue; const px = this._x(i, L); if (started) c.lineTo(px, y(v)); else { c.moveTo(px, y(v)); started = true; } }
        for (let i = i1; i >= i0; i--) { const v = I.bb.lower[i]; if (v == null) continue; c.lineTo(this._x(i, L), y(v)); }
        c.closePath(); c.fill(); c.restore();
        for (const k of ["upper", "lower"]) this._line(L, I.bb[k], y, i0, i1, { color: T.faint, width: 1 });
        this._line(L, I.bb.mid, y, i0, i1, { color: T.faint, width: 1, dash: [1, 3] });
      }
      for (let i = i0; i <= i1; i++) {
        const b = C[i], px = this._x(i, L);
        const up = b.close >= b.open;
        const col = up ? T.up : T.down;
        c.strokeStyle = col; c.fillStyle = col; c.lineWidth = 1;
        c.beginPath(); c.moveTo(Math.round(px) + 0.5, y(b.high)); c.lineTo(Math.round(px) + 0.5, y(b.low)); c.stroke();
        const top = y(Math.max(b.open, b.close)), h = Math.max(1, Math.abs(y(b.open) - y(b.close)));
        c.fillRect(Math.round(px - body / 2), top, Math.max(1, Math.round(body)), h);
      }
      for (const s of MA_STYLES) {
        if (!o.ma.includes(s.n)) continue;
        this._line(L, I.ma[s.n], y, i0, i1, { color: T[s.ink], width: s.width, dash: s.dash });
      }
      this._extremes(T, L, y, i0, i1);
      if (this.markAt.size) this._marks(T, L, y, i0, i1, bw);
    });

    // 마지막 종가 — 점선 + 축 위 태그 (전봉 대비 색)
    const last = C[C.length - 1], prev = C[C.length - 2];
    const lastUp = !prev || last.close >= prev.close;
    const ly = y(last.close);
    if (ly > p.top && ly < p.top + p.h) {
      c.save(); c.strokeStyle = lastUp ? T.up : T.down; c.setLineDash([2, 3]); c.globalAlpha = 0.7;
      this._hline(ly, L.plotL, L.plotR); c.restore();
      this._axisTag(T, L, ly, won(last.close), lastUp ? T.up : T.down);
    }

    // MA 끝 라벨 (오른쪽 끝, 겹치면 밀어낸다) — 색이 아니라 이름으로 구분되게
    const ends = [];
    for (const s of MA_STYLES) {
      if (!o.ma.includes(s.n)) continue;
      const arr = I.ma[s.n]; let k = Math.min(i1, arr.length - 1);
      while (k >= i0 && arr[k] == null) k--;
      if (k >= i0) ends.push({ y: y(arr[k]), text: `${s.n}`, color: T[s.ink], x: this._x(k, L) });
    }
    ends.sort((a, b) => a.y - b.y);
    for (let k = 1; k < ends.length; k++) if (ends[k].y - ends[k - 1].y < 12) ends[k].y = ends[k - 1].y + 12;
    c.font = `600 10px ${T.font}`; c.textAlign = "left"; c.textBaseline = "middle";
    for (const e of ends) {
      if (e.x > L.plotR - 18 || e.y < y(y.hi) || e.y > p.top + p.h) continue;
      c.fillStyle = T.panel; c.fillRect(e.x + 4, e.y - 6, c.measureText(e.text).width + 4, 12);
      c.fillStyle = e.color; c.fillText(e.text, e.x + 6, e.y);
    }

    // 범례: 봉 정보, 그다음 줄에 이동평균 값 (좁으면 여러 줄)
    let next = this._legend(T, L, p, barItems);
    if (maItems.length) next = this._legend(T, L, p, maItems, next);
    if (sigItems.length) this._legend(T, L, p, sigItems, next);
  }

  /** 범례의 신호 줄 — 가리킨 봉의 신호, 없으면 전체 개수 (줄 수가 바뀌어 눈금이 출렁이지 않게 항상 한 줄) */
  _signalItems(T, hi) {
    const at = this.markAt.get(hi);
    if (at && (at.buy.length || at.sell.length || at.watch.length)) {
      return [
        ...(at.buy.length ? [{ label: "", value: `▲ ${at.buy.join(" · ")}`, color: T.up }] : []),
        ...(at.sell.length ? [{ label: "", value: `▼ ${at.sell.join(" · ")}`, color: T.down }] : []),
        ...(at.watch.length ? [{ label: "", value: `◆ ${at.watch.join(" · ")}`, color: T.dim }] : []),
      ];
    }
    let buy = 0, sell = 0, watch = 0;
    for (const slot of this.markAt.values()) { buy += slot.buy.length ? 1 : 0; sell += slot.sell.length ? 1 : 0; watch += slot.watch.length ? 1 : 0; }
    return [
      { label: "신호", value: "", color: T.dim },
      ...(buy ? [{ label: "", value: `▲ 매수 ${buy}봉`, color: T.up }] : []),
      ...(sell ? [{ label: "", value: `▼ 매도 ${sell}봉`, color: T.down }] : []),
      ...(watch ? [{ label: "", value: `◆ 관심 ${watch}봉`, color: T.dim }] : []),
      { label: "", value: "(봉에 커서를 두면 이름)", color: T.faint },
    ];
  }

  _marks(T, L, y, i0, i1, bw) {
    const c = this.ctx, C = this.candles;
    const s = Math.max(4.5, Math.min(7, bw * 0.45));
    const tri = (px, tip, dir) => {   // dir 1 = 위를 가리킴(아래에 놓임), -1 = 아래를 가리킴
      c.beginPath(); c.moveTo(px, tip); c.lineTo(px - s, tip + dir * s * 1.6); c.lineTo(px + s, tip + dir * s * 1.6); c.closePath();
      c.fill(); c.stroke();
    };
    c.save(); c.lineWidth = 1.5; c.strokeStyle = T.panel; c.lineJoin = "round";
    for (let i = i0; i <= i1; i++) {
      const at = this.markAt.get(i);
      if (!at) continue;
      const px = this._x(i, L);
      let below = y(C[i].low) + 5, above = y(C[i].high) - 5;
      if (at.buy.length) { c.fillStyle = T.up; tri(px, below, 1); below += s * 1.6 + 2; }
      if (at.sell.length) { c.fillStyle = T.down; tri(px, above, -1); above -= s * 1.6 + 2; }
      if (at.watch.length) {
        c.fillStyle = T.dim; const cy = above - s;
        c.beginPath(); c.moveTo(px, cy - s); c.lineTo(px + s, cy); c.lineTo(px, cy + s); c.lineTo(px - s, cy); c.closePath(); c.fill(); c.stroke();
      }
    }
    c.restore();
  }

  /** 보이는 구간의 최고·최저 표시 (HTS 관례). 글자는 잉크색. */
  _extremes(T, L, y, i0, i1) {
    const c = this.ctx, C = this.candles;
    let hiI = -1, loI = -1;
    for (let i = i0; i <= i1; i++) {
      if (hiI < 0 || C[i].high > C[hiI].high) hiI = i;
      if (loI < 0 || C[i].low < C[loI].low) loI = i;
    }
    if (hiI < 0) return;
    c.font = `10.5px ${T.font}`; c.fillStyle = T.dim; c.textBaseline = "middle";
    const mark = (i, v, above) => {
      const px = this._x(i, L), py = y(v) + (above ? -9 : 9);
      const text = `${above ? "최고" : "최저"} ${won(v)} (${barLabel(C[i], this.period)})`;
      const w = c.measureText(text).width;
      const right = px + w + 8 < L.plotR;
      c.textAlign = right ? "left" : "right";
      c.fillText((right ? "← " : "") + text + (right ? "" : " →"), right ? px + 3 : px - 3, py);
    };
    mark(hiI, C[hiI].high, true);
    mark(loI, C[loI].low, false);
  }

  _axisTag(T, L, py, text, fill) {
    const c = this.ctx;
    c.font = `600 10.5px ${T.font}`;
    const w = Math.min(AXIS_W - 4, c.measureText(text).width + 10);
    c.fillStyle = fill; c.fillRect(L.plotR + 1, py - 9, w, 18);
    c.fillStyle = T.inv; c.textAlign = "left"; c.textBaseline = "middle";
    c.fillText(text, L.plotR + 6, py);
  }

  _pane_volume(T, L, p, i0, i1, hi) {
    const c = this.ctx, C = this.candles;
    const [, vmax] = extent([C.map(b => b.volume)], i0, i1);
    const y = this._yScale(p, 0, vmax, 20, 2, 0);
    this.scales.volume = { y, p };
    this._axisLabels(T, L, y, [vmax / 2, vmax], compactNum);
    const bw = (L.plotR - L.plotL) / (this.to - this.from);
    const body = Math.max(1, Math.min(14, bw * 0.7));
    this._clip(L, p, () => {
      c.globalAlpha = 0.55;
      for (let i = i0; i <= i1; i++) {
        const b = C[i], px = this._x(i, L);
        c.fillStyle = b.close >= b.open ? T.up : T.down;
        const top = y(b.volume);
        c.fillRect(Math.round(px - body / 2), top, Math.max(1, Math.round(body)), p.top + p.h - 2 - top);
      }
      c.globalAlpha = 1;
      this._line(L, this.ind.volMa, y, i0, i1, { color: T.dim, width: 1.25 });
    });
    this._legend(T, L, p, [
      { label: "거래량", value: compactNum(C[hi].volume), bold: true },
      { swatch: { color: T.dim, width: 1.25 }, label: "MA20", value: compactNum(this.ind.volMa[hi]) },
    ]);
  }

  _pane_rsi(T, L, p, i0, i1, hi) {
    const c = this.ctx;
    const y = this._yScale(p, 0, 100, 20, 4, 0);
    this.scales.rsi = { y, p };
    this._axisLabels(T, L, y, [30, 70], v => String(v));
    this._clip(L, p, () => {
      // 과열·침체 구간은 옅은 면으로
      c.fillStyle = T.panel2; c.fillRect(L.plotL, y(100), L.plotR - L.plotL, y(70) - y(100));
      c.fillRect(L.plotL, y(30), L.plotR - L.plotL, y(0) - y(30));
      this._line(L, this.ind.rsi, y, i0, i1, { color: T.ink, width: 1.5 });
    });
    const v = this.ind.rsi[hi];
    this._legend(T, L, p, [{ label: "RSI(14)", value: v == null ? "—" : v.toFixed(1), bold: true },
      { label: "", value: v == null ? "" : v >= 70 ? "과열" : v <= 30 ? "침체" : "", color: T.dim }]);
  }

  _pane_macd(T, L, p, i0, i1, hi) {
    const c = this.ctx, M = this.ind.macd;
    const [lo, hiV] = extent([M.line, M.signal, M.hist], i0, i1);
    const m = Math.max(Math.abs(lo), Math.abs(hiV)) || 1;
    const y = this._yScale(p, -m, m, 20, 4, 0.05);
    this.scales.macd = { y, p };
    this._axisLabels(T, L, y, [0], () => "0");
    const bw = (L.plotR - L.plotL) / (this.to - this.from);
    const body = Math.max(1, Math.min(10, bw * 0.6));
    this._clip(L, p, () => {
      c.globalAlpha = 0.6;
      for (let i = i0; i <= i1; i++) {
        const h = M.hist[i]; if (h == null) continue;
        const px = this._x(i, L);
        c.fillStyle = h >= 0 ? T.up : T.down;
        const a = y(Math.max(0, h)), b = y(Math.min(0, h));
        c.fillRect(Math.round(px - body / 2), a, Math.max(1, Math.round(body)), Math.max(1, b - a));
      }
      c.globalAlpha = 1;
      this._line(L, M.line, y, i0, i1, { color: T.ink, width: 1.5 });
      this._line(L, M.signal, y, i0, i1, { color: T.faint, width: 1.5, dash: [5, 3] });
    });
    const f = v => (v == null ? "—" : compactNum(v));
    this._legend(T, L, p, [
      { label: "MACD", value: f(M.line[hi]), bold: true, swatch: { color: T.ink, width: 1.5 } },
      { swatch: { color: T.faint, width: 1.5, dash: [5, 3] }, label: "시그널", value: f(M.signal[hi]) },
      { label: "히스토그램", value: f(M.hist[hi]), color: M.hist[hi] == null ? T.ink : M.hist[hi] >= 0 ? T.up : T.down },
    ]);
  }

  _crosshair(T, L) {
    const c = this.ctx, { i, y: py } = this.hover;
    if (i < 0 || i >= this.candles.length) return;
    const px = this._x(i, L);
    c.save(); c.strokeStyle = T.dim; c.setLineDash([3, 3]); c.lineWidth = 1;
    c.beginPath(); c.moveTo(Math.round(px) + 0.5, 0); c.lineTo(Math.round(px) + 0.5, L.timeTop); c.stroke();
    const pane = L.panes.find(p => py >= p.top && py < p.top + p.h);
    if (pane) this._hline(py, L.plotL, L.plotR);
    c.restore();
    // 축 라벨: 시간(아래) · 값(오른쪽)
    const label = barLabel(this.candles[i], this.period, true);
    c.font = `600 10.5px ${T.font}`;
    const w = c.measureText(label).width + 12;
    const lx = Math.min(Math.max(px - w / 2, 0), L.plotR - w);
    c.fillStyle = T.ink; c.fillRect(lx, L.timeTop + 2, w, TIME_H - 4);
    c.fillStyle = T.panel; c.textAlign = "center"; c.textBaseline = "middle";
    c.fillText(label, lx + w / 2, L.timeTop + TIME_H / 2);
    if (pane && this.scales[pane.key]) {
      const v = this.scales[pane.key].y.inv(py);
      const txt = pane.key === "price" ? won(v) : pane.key === "rsi" ? v.toFixed(1) : compactNum(v);
      this._axisTag(T, L, py, txt, T.ink);
    }
  }

  // ── 입력 ──

  _bind() {
    const cv = this.canvas;
    const local = e => { const r = cv.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };
    this._h = {
      wheel: e => {
        e.preventDefault();
        const L = this._layout(), { x } = local(e);
        if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
          const bw = (L.plotR - L.plotL) / (this.to - this.from);
          this.pan((e.deltaX || e.deltaY) / bw);
          return;
        }
        const anchor = this.from + (x - L.plotL) / ((L.plotR - L.plotL) / (this.to - this.from)) - 0.5;
        this.zoom(e.deltaY > 0 ? 1.12 : 1 / 1.12, anchor);
      },
      down: e => {
        cv.setPointerCapture(e.pointerId);
        this.drag = { x: local(e).x, from: this.from, to: this.to };
        cv.style.cursor = "grabbing";
      },
      move: e => {
        const L = this._layout(), { x, y } = local(e);
        if (this.drag) {
          const bw = (L.plotR - L.plotL) / (this.to - this.from);
          const shift = (this.drag.x - x) / bw;
          this.from = this.drag.from + shift; this.to = this.drag.to + shift;
          this._clamp();
        }
        if (x > L.plotR || y > L.timeTop) { this.hover = null; } else {
          const i = Math.max(0, Math.min(this.candles.length - 1, this._index(x, L)));
          this.hover = { i, x, y };
        }
        this.onHover?.(this.hover ? this.hover.i : null);
        this.request();
      },
      up: e => {
        this.drag = null; cv.style.cursor = "crosshair";
        try { cv.releasePointerCapture(e.pointerId); } catch { /* 이미 해제됨 */ }
      },
      leave: () => { if (!this.drag) { this.hover = null; this.onHover?.(null); this.request(); } },
      dbl: () => this.resetView(),
      key: e => {
        const step = e.shiftKey ? 10 : 1;
        const act = {
          ArrowLeft: () => this.pan(-step), ArrowRight: () => this.pan(step),
          "+": () => this.zoom(1 / 1.2), "=": () => this.zoom(1 / 1.2), "-": () => this.zoom(1.2),
          Home: () => this.pan(-this.candles.length), End: () => this.resetView(), Escape: () => this.resetView(),
        }[e.key];
        if (act) { e.preventDefault(); act(); }
      },
    };
    cv.addEventListener("wheel", this._h.wheel, { passive: false });
    cv.addEventListener("pointerdown", this._h.down);
    cv.addEventListener("pointermove", this._h.move);
    cv.addEventListener("pointerup", this._h.up);
    cv.addEventListener("pointercancel", this._h.up);
    cv.addEventListener("pointerleave", this._h.leave);
    cv.addEventListener("dblclick", this._h.dbl);
    cv.addEventListener("keydown", this._h.key);
    cv.style.cursor = "crosshair";
  }

  destroy() {
    const cv = this.canvas, h = this._h;
    cv.removeEventListener("wheel", h.wheel);
    cv.removeEventListener("pointerdown", h.down);
    cv.removeEventListener("pointermove", h.move);
    cv.removeEventListener("pointerup", h.up);
    cv.removeEventListener("pointercancel", h.up);
    cv.removeEventListener("pointerleave", h.leave);
    cv.removeEventListener("dblclick", h.dbl);
    cv.removeEventListener("keydown", h.key);
    cancelAnimationFrame(this.raf);
  }
}
