import { esc, num } from "../lib/format.js";

const el = (t, c, x) => { const n = document.createElement(t); if (c) n.className = c; if (x != null) n.textContent = x; return n; };

/* ── 답변 차트 ──
   서버(agent/web/charts.py)가 도구 결과 **원본**으로 만든 스펙을 SVG 로 그린다.
   모델이 쓴 숫자가 아니다 — 차트는 실제로 조회된 값만 보여준다.
   외부 라이브러리 없이 그린다 (같은 출처 원칙). 색은 app.css 의 클래스 → DS 토큰. */
const SVGNS = "http://www.w3.org/2000/svg";
const sv = (tag, attrs = {}, parent) => {
  const n = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null) n.setAttribute(k, v);
  if (parent) parent.append(n);
  return n;
};
export const compact = (v, unit = "") => {
  if (v == null || isNaN(v)) return "—";
  const a = Math.abs(v), s = v < 0 ? "-" : "";
  if (a >= 1e12) return s + (a / 1e12).toFixed(1).replace(/\.0$/, "") + "조";
  if (a >= 1e8) return s + (a / 1e8).toFixed(1).replace(/\.0$/, "") + "억";
  if (a >= 1e4) return s + (a / 1e4).toFixed(1).replace(/\.0$/, "") + "만";
  // 축 라벨은 자릿수가 아니라 크기를 전한다 — 100 이상은 소수점을 버린다
  return Number(v).toLocaleString("ko-KR", { maximumFractionDigits: a >= 100 ? 0 : 2 }) + (unit === "%" ? "%" : "");
};
export const fmtVal = (v, unit) => v == null ? "—"
  : unit === "%" ? (v > 0 ? "+" : "") + Number(v).toFixed(2) + "%"
  : Number(v).toLocaleString("ko-KR", { maximumFractionDigits: 2 }) + (unit || "");
const signOf = v => (v ?? 0) >= 0 ? "up" : "down";

/* 깔끔한 눈금: [lo, hi] 를 n 칸 정도로 나누는 1·2·5 단위 */
export function ticks(lo, hi, n = 4) {
  if (!(hi > lo)) { const d = Math.abs(lo) * 0.05 || 1; lo -= d; hi += d; }
  const raw = (hi - lo) / n, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw) || raw;
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) out.push(+v.toFixed(10));
  return out;
}
const scale = (d0, d1, r0, r1) => v => r0 + (v - d0) / ((d1 - d0) || 1) * (r1 - r0);

/* 차트 한 장의 틀: 제목·범례·svg·툴팁·데이터 표 */
function chartFrame(spec, legend = "") {
  const fig = el("figure", "chart"); fig.style.margin = "0";
  fig.dataset.chartId = spec.id || "";
  fig.innerHTML = `<div class="ch"><span class="ct">${esc(spec.title)}</span>`
    + `<span class="cs">${esc(spec.subtitle || "")}</span><span class="cl">${legend}</span></div>`;
  const host = el("div"); host.style.position = "relative";
  const tip = el("div", "tip");
  fig.append(host, tip);
  return { fig, host, tip };
}

function tableView(head, rows, numFrom = 1) {
  const d = el("details");
  d.innerHTML = `<summary>데이터 표 (${rows.length}행)</summary><div class="tbl"><table><thead><tr>`
    + head.map((h, i) => `<th class="${i >= numFrom ? "num" : ""}">${esc(h)}</th>`).join("")
    + `</tr></thead><tbody>`
    + rows.map(r => "<tr>" + r.map((c, i) => `<td class="${i >= numFrom ? "num" : ""}">${esc(c)}</td>`).join("") + "</tr>").join("")
    + `</tbody></table></div>`;
  return d;
}

function placeTip(tip, host, x, y, html) {
  tip.innerHTML = html; tip.style.display = "block";
  const w = tip.offsetWidth, hw = host.clientWidth;
  // 오른쪽이 모자라면 커서 왼쪽으로 넘긴다
  tip.style.left = (x + 14 + w > hw ? Math.max(0, x - w - 14) : x + 14) + "px";
  tip.style.top = (host.offsetTop + Math.max(0, y - 10)) + "px";
}

/* 시간축 차트 공통: x 위치·라벨·크로스헤어 */
function timeAxis(svg, labels, x0, x1, yBottom) {
  const n = labels.length, band = (x1 - x0) / n;
  const cx = i => x0 + band * (i + 0.5);
  const every = Math.max(1, Math.ceil(n / Math.max(2, Math.floor((x1 - x0) / 64))));
  labels.forEach((lb, i) => {
    if ((n - 1 - i) % every) return;  // 최신(오른쪽 끝)에 라벨이 오도록
    sv("text", { x: cx(i), y: yBottom + 13, "text-anchor": "middle" }, svg).textContent = lb;
  });
  return { band, cx };
}
function crosshair(svg, host, tip, n, x0, x1, top, bottom, band, cx, tipHtml) {
  const line = sv("line", { class: "xh", y1: top, y2: bottom }, svg);
  const hit = sv("rect", { class: "hit", x: x0, y: top, width: x1 - x0, height: bottom - top }, svg);
  const move = e => {
    const r = svg.getBoundingClientRect();
    const px = (e.clientX - r.left) * (svg.viewBox.baseVal.width / r.width);
    const i = Math.max(0, Math.min(n - 1, Math.floor((px - x0) / band)));
    line.setAttribute("x1", cx(i)); line.setAttribute("x2", cx(i)); line.style.opacity = .5;
    placeTip(tip, host, e.clientX - host.getBoundingClientRect().left, e.clientY - host.getBoundingClientRect().top, tipHtml(i));
  };
  hit.addEventListener("pointermove", move);
  hit.addEventListener("pointerleave", () => { line.style.opacity = 0; tip.style.display = "none"; });
}
/* 결측(null)에서 선을 끊는 path. 빈 구간을 직선으로 잇지 않는다. */
function pathD(values, cx, y) {
  let d = "", pen = false;
  values.forEach((v, i) => {
    if (v == null) { pen = false; return; }
    d += (pen ? " L" : " M") + cx(i).toFixed(1) + "," + y(v).toFixed(1); pen = true;
  });
  return d.trim();
}
const tipRow = (k, v) => `<span><em style="font-style:normal;color:var(--ink-dim)">${esc(k)}</em>${esc(v)}</span>`;

const PAD_L = 8, PAD_R = 52;  // 값 축은 오른쪽 (가격 차트 관례)

function drawCandle(spec, host, tip, W) {
  const n = spec.close.length, H1 = 190, GAP = 14, H2 = 52, H = H1 + GAP + H2 + 18;
  const svg = sv("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": spec.title }, null);
  const x0 = PAD_L, x1 = W - PAD_R;
  const maV = (spec.ma?.values || []).filter(v => v != null);
  const lo = Math.min(...spec.low, ...maV), hi = Math.max(...spec.high, ...maV);
  const yt = ticks(lo, hi, 4), y = scale(Math.min(lo, yt[0]), Math.max(hi, yt[yt.length - 1]), H1, 6);
  for (const t of yt) {
    sv("line", { class: "grid", x1: x0, x2: x1, y1: y(t), y2: y(t) }, svg);
    sv("text", { x: x1 + 6, y: y(t) + 3.5 }, svg).textContent = compact(t);
  }
  const { band, cx } = timeAxis(svg, spec.labels, x0, x1, H1 + GAP + H2);
  const bw = Math.max(1, Math.min(10, band * 0.62));
  const vmax = Math.max(...spec.volume, 1), yv0 = H1 + GAP + H2;
  for (let i = 0; i < n; i++) {
    const o = spec.open[i], c = spec.close[i], cls = c >= o ? "up" : "down";
    sv("line", { class: `wick ${cls}`, x1: cx(i), x2: cx(i), y1: y(spec.high[i]), y2: y(spec.low[i]) }, svg);
    const top = y(Math.max(o, c)), h = Math.max(1, Math.abs(y(o) - y(c)));
    sv("rect", { class: cls, x: cx(i) - bw / 2, y: top, width: bw, height: h, rx: bw > 4 ? 1 : 0 }, svg);
    const vh = (spec.volume[i] / vmax) * H2;
    sv("rect", { class: `vol ${cls}`, x: cx(i) - bw / 2, y: yv0 - vh, width: bw, height: vh }, svg);
  }
  sv("line", { class: "zero", x1: x0, x2: x1, y1: yv0, y2: yv0 }, svg);
  sv("text", { x: x1 + 6, y: H1 + GAP + 9 }, svg).textContent = compact(vmax);
  sv("text", { class: "pn", x: x0, y: H1 + GAP + 2 }, svg).textContent = "거래량";
  if (spec.ma) {
    sv("path", { class: "ma", d: pathD(spec.ma.values, cx, y) }, svg);
  }
  // 마지막 종가 표식 (값 축에 직접 라벨)
  const last = spec.close[n - 1];
  sv("line", { class: "ref", x1: x0, x2: x1, y1: y(last), y2: y(last) }, svg);
  sv("text", { class: "vl", x: x1 + 6, y: y(last) + 3.5 }, svg).textContent = compact(last);
  crosshair(svg, host, tip, n, x0, x1, 0, yv0, band, cx, i => {
    const chg = i ? (spec.close[i] / spec.close[i - 1] - 1) * 100 : null;
    return `<b>${esc(spec.labels[i])}</b>` + tipRow("시가", fmtVal(spec.open[i], "원")) + tipRow("고가", fmtVal(spec.high[i], "원"))
      + tipRow("저가", fmtVal(spec.low[i], "원")) + tipRow("종가", fmtVal(spec.close[i], "원"))
      + (chg != null ? tipRow("등락", fmtVal(chg, "%")) : "") + tipRow("거래량", compact(spec.volume[i]))
      + (spec.ma && spec.ma.values[i] != null ? tipRow(spec.ma.name, fmtVal(spec.ma.values[i], "원")) : "");
  });
  return svg;
}

function drawLine(spec, host, tip, W) {
  const H = 150, x0 = PAD_L, x1 = W - PAD_R, top = 6, bot = H - 18;
  const svg = sv("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": spec.title });
  const vals = spec.series.flatMap(s => s.values).filter(v => v != null);
  const [d0, d1] = spec.domain || [Math.min(...vals), Math.max(...vals)];
  const y = scale(d0, d1, bot, top);
  for (const t of (spec.domain ? [d0, ...(spec.refs || []), d1] : ticks(d0, d1, 3))) {
    sv("line", { class: (spec.refs || []).includes(t) ? "ref" : "grid", x1: x0, x2: x1, y1: y(t), y2: y(t) }, svg);
    sv("text", { x: x1 + 6, y: y(t) + 3.5 }, svg).textContent = compact(t);
  }
  const { band, cx } = timeAxis(svg, spec.labels, x0, x1, bot);
  for (const s of spec.series) {
    sv("path", { class: "ln", d: pathD(s.values, cx, y) }, svg);
    const li = s.values.map((v, i) => v == null ? -1 : i).filter(i => i >= 0).pop();
    if (li != null) {
      sv("circle", { cx: cx(li), cy: y(s.values[li]), r: 4, style: "fill:var(--accent);stroke:var(--panel);stroke-width:2" }, svg);
      sv("text", { class: "vl", x: x1 + 6, y: y(s.values[li]) + 3.5 }, svg).textContent = compact(s.values[li]);
    }
  }
  crosshair(svg, host, tip, spec.labels.length, x0, x1, top, bot, band, cx, i =>
    `<b>${esc(spec.labels[i])}</b>` + spec.series.map(s => tipRow(s.name, fmtVal(s.values[i], spec.unit))).join(""));
  return svg;
}

function drawBars(spec, host, tip, W) {
  const P = spec.panels.length, PH = P > 1 ? 62 : 120, GAP = P > 1 ? 28 : 16, x0 = PAD_L, x1 = W - PAD_R;
  const H = P * PH + (P - 1) * GAP + 18 + 12;
  const svg = sv("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": spec.title });
  const n = spec.labels.length;
  // 패널마다 자기 축 (small multiples). 한 축에 다른 규모를 섞지 않는다.
  spec.panels.forEach((p, k) => {
    const top = 12 + k * (PH + GAP), bot = top + PH;
    const vs = p.values.filter(v => v != null);
    const lo = Math.min(0, ...vs), hi = Math.max(0, ...vs);
    const y = scale(lo === 0 && hi === 0 ? -1 : lo, hi === 0 && lo === 0 ? 1 : hi, bot, top);
    sv("line", { class: "zero", x1: x0, x2: x1, y1: y(0), y2: y(0) }, svg);
    sv("text", { class: "pn", x: x0, y: top - 2 }, svg).textContent = p.name;
    sv("text", { x: x1 + 6, y: y(hi) + 3.5 }, svg).textContent = compact(hi);
    if (lo < 0) sv("text", { x: x1 + 6, y: y(lo) + 3.5 }, svg).textContent = compact(lo);
    const band = (x1 - x0) / n, bw = Math.max(1, Math.min(14, band * 0.62));
    p.values.forEach((v, i) => {
      if (v == null) return;
      const a = y(Math.max(0, v)), b = y(Math.min(0, v));
      sv("rect", { class: signOf(v), x: x0 + band * (i + .5) - bw / 2, y: a, width: bw, height: Math.max(1, b - a), rx: bw > 4 ? 1.5 : 0 }, svg);
    });
  });
  const { band, cx } = timeAxis(svg, spec.labels, x0, x1, H - 18);
  crosshair(svg, host, tip, n, x0, x1, 0, H - 18, band, cx, i =>
    `<b>${esc(spec.labels[i])}</b>` + spec.panels.map(p => tipRow(p.name, fmtVal(p.values[i], spec.unit))).join(""));
  return svg;
}

function drawHbars(spec, host, tip, W) {
  const n = spec.values.length, RH = 22, LW = Math.min(150, Math.max(90, W * 0.28)), VW = 64;
  const H = n * RH + 4, x0 = LW, x1 = W - VW;
  const svg = sv("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": spec.title });
  const vs = spec.values.map(v => v ?? 0);
  const lo = Math.min(0, ...vs), hi = Math.max(0, ...vs);
  const x = scale(lo, hi || 1, x0, x1);
  vs.forEach((v, i) => {
    const yy = 2 + i * RH;
    const hit = sv("rect", { class: "row-hit", x: 0, y: yy, width: W, height: RH }, svg);
    const lbl = sv("text", { class: "pn", x: LW - 8, y: yy + RH / 2 + 3.5, "text-anchor": "end" }, svg);
    lbl.textContent = spec.labels[i].length > 12 ? spec.labels[i].slice(0, 11) + "…" : spec.labels[i];
    const a = x(Math.min(0, v)), b = x(Math.max(0, v));
    sv("rect", { class: spec.signed ? signOf(v) : "up", x: a, y: yy + 5, width: Math.max(1, b - a), height: RH - 10, rx: 2,
      style: spec.signed ? null : "fill:var(--accent);stroke:none" }, svg);
    sv("text", { class: "vl", x: W - 4, y: yy + RH / 2 + 3.5, "text-anchor": "end" }, svg).textContent = fmtVal(spec.values[i], spec.unit);
    hit.addEventListener("pointermove", e => {
      const r = host.getBoundingClientRect();
      placeTip(tip, host, e.clientX - r.left, e.clientY - r.top,
        `<b>${esc(spec.labels[i])} ${esc(spec.codes?.[i] || "")}</b>` + tipRow(spec.title.split("·").pop().trim(), fmtVal(spec.values[i], spec.unit)));
    });
    hit.addEventListener("pointerleave", () => { tip.style.display = "none"; });
  });
  sv("line", { class: "zero", x1: x(0), x2: x(0), y1: 0, y2: H }, svg);
  return svg;
}

const DRAW = { candle: drawCandle, line: drawLine, bars: drawBars, hbars: drawHbars };

export function renderChart(spec) {
  const draw = DRAW[spec.type];
  if (!draw) return null;
  let legend = "";
  if (spec.type === "candle") legend = `<span><i class="up"></i>상승</span><span><i class="down"></i>하락</span>`
    + (spec.ma ? `<span><i class="ma"></i>${esc(spec.ma.name)}</span>` : "");
  else if ((spec.type === "bars" || spec.type === "hbars") && spec.signed)
    legend = `<span><i class="up"></i>+</span><span><i class="down"></i>−</span>`;
  const { fig, host, tip } = chartFrame(spec, legend);
  const paint = () => {
    const W = Math.max(280, Math.round(host.clientWidth || 600));
    if (host.dataset.w == W) return;
    host.dataset.w = W; host.replaceChildren(draw(spec, host, tip, W));
  };
  requestAnimationFrame(paint);
  if (window.ResizeObserver) {
    const ro = new ResizeObserver(() => requestAnimationFrame(paint));
    ro.observe(host);
    fig._disconnect = () => ro.disconnect();
  }

  // 표 보기 — 색을 못 읽는 경우·정확한 값이 필요한 경우
  let head, rows;
  if (spec.type === "candle") {
    head = ["일자", "시가", "고가", "저가", "종가", "거래량"];
    rows = spec.close.map((_, i) => [spec.labels[i], num(spec.open[i]), num(spec.high[i]), num(spec.low[i]), num(spec.close[i]), num(spec.volume[i])]).reverse();
  } else if (spec.type === "line") {
    head = ["일자", ...spec.series.map(s => s.name)];
    rows = spec.labels.map((lb, i) => [lb, ...spec.series.map(s => fmtVal(s.values[i], spec.unit))]).reverse();
  } else if (spec.type === "bars") {
    head = ["일자", ...spec.panels.map(p => p.name)];
    rows = spec.labels.map((lb, i) => [lb, ...spec.panels.map(p => fmtVal(p.values[i], spec.unit))]).reverse();
  } else {
    head = ["종목", "코드", "값"];
    rows = spec.labels.map((lb, i) => [lb, spec.codes?.[i] || "", fmtVal(spec.values[i], spec.unit)]);
  }
  fig.append(tableView(head, rows, spec.type === "hbars" ? 2 : 1));
  if (spec.backfilled) fig.append(el("div", "note", "답변이 다룬 종목이라 일봉을 자동으로 함께 조회했다 (조회 전용)."));
  return fig;
}
