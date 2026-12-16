/* 신호검색 화면의 순수 로직 (DOM 없음 → node --test).
 *
 * 신호 항목: { id, params, min_count, exclude, on }
 * 서버(agent/data/hts_signals.py)와 같은 규칙: 이름에 변수를 넣는다 — "이평 골든크로스(5,20)". */
import { defaultParams, paramError as condParamError } from "./condition.js";

export const SIGNAL_SAVED_KEY = "hts.sig.saved";
export const MAX_SIGNALS = 10;
export const SIDE_LABEL = { buy: "매수", sell: "매도", watch: "관심", mix: "매수·매도" };

export { defaultParams };

export function paramError(sig, params) {
  const err = condParamError(sig, params);
  if (err) return err;
  if (sig.id === "ma_cross" && params.ma1 === params.ma2) return "두 이동평균 기간이 같다";
  return "";
}

/** 신호 이름 — 서버 title() 과 같은 문장 */
export function signalTitle(sig, params) {
  if (!sig) return "";
  let out = sig.name;
  for (const p of sig.params) {
    const v = params?.[p.name];
    const text = p.kind === "choice" ? p.choices.find(c => c.value === v)?.label ?? String(v) : String(Number(v));
    out = out.replace(`{${p.name}}`, text);
  }
  return out;
}

/** 매수·매도·관심 — 방향 선택지에 따라 바뀌는 신호는 catalog.side_by 로 */
export function sideOf(sig, params) {
  if (!sig) return "watch";
  if (sig.side_by) return sig.side_by.map[params?.[sig.side_by.param]] ?? sig.side;
  return sig.side;
}

/** 서버로 보낼 모양 */
export function toRequestSignal(item, sig) {
  const params = {};
  for (const p of sig.params) {
    const v = item.params[p.name];
    params[p.name] = p.kind === "int" || p.kind === "num" ? Number(v) : v;
  }
  return { id: item.id, params, min_count: Number(item.min_count) || 1, exclude: !!item.exclude };
}

/** 저장본·추천 → 편집 가능한 항목 */
export function fromSavedSignals(list, sigs) {
  return (list || []).filter(it => sigs[it.id]).map(it => {
    const sig = sigs[it.id];
    const params = defaultParams(sig);
    for (const p of sig.params) {
      const v = it.params?.[p.name];
      if (v != null) params[p.name] = p.kind === "choice" ? v : String(v);
    }
    return { id: it.id, params, min_count: it.min_count || 1, exclude: !!it.exclude, on: it.on !== false };
  });
}

/** 검색 전 점검 — 첫 오류 문장 (없으면 "") */
export function requestError(items, sigs, window) {
  const live = items.filter(it => it.on !== false);
  if (!live.length) return "신호를 추가하세요";
  if (live.every(it => it.exclude)) return "제외가 아닌 신호가 하나는 있어야 한다";
  for (const it of live) {
    const sig = sigs[it.id];
    const err = paramError(sig, it.params);
    if (err) return `${sig?.label ?? it.id}: ${err}`;
    if (it.exclude) continue;                     // 제외 신호는 횟수를 보지 않는다 (서버와 같다)
    const n = Number(it.min_count);
    if (!Number.isInteger(n) || n < 1) return `${sig.label}: 발생 횟수는 1 이상 정수`;
    if (n > window) return `${signalTitle(sig, it.params)}: 발생 ${n}회가 봉 범위 ${window}봉보다 크다`;
  }
  return "";
}

/* ── 차트로 넘기기: #/chart/005930?sig=<base64url JSON> ── */

const b64 = s => btoa(unescape(encodeURIComponent(s))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const unb64 = s => decodeURIComponent(escape(atob(s.replace(/-/g, "+").replace(/_/g, "/"))));

/** [{id, params}] → URL 조각. 결과 표의 행에서 차트를 열 때 쓴 신호를 같이 넘긴다 */
export function encodeSignals(list) {
  return b64(JSON.stringify(list.map(s => [s.id, s.params || {}])));
}

export function decodeSignals(text) {
  if (!text || text.length > 2000) return null;
  try {
    const raw = JSON.parse(unb64(text));
    if (!Array.isArray(raw) || !raw.length || raw.length > MAX_SIGNALS) return null;
    const out = [];
    for (const it of raw) {
      if (!Array.isArray(it) || typeof it[0] !== "string" || !/^[a-z_]{2,40}$/.test(it[0])) return null;
      const params = it[1] && typeof it[1] === "object" && !Array.isArray(it[1]) ? it[1] : {};
      out.push({ id: it[0], params });
    }
    return out;
  } catch {
    return null;
  }
}

/* ── 차트 화살표 ── */

/** marks[{date, side, name}] → 봉 번호별 { buy: [이름], sell: [...], watch: [...] } */
export function marksByBar(candles, marks) {
  const at = new Map((candles || []).map((c, i) => [c.date, i]));
  const out = new Map();
  for (const m of marks || []) {
    const i = at.get(m.date);
    if (i == null) continue;
    const slot = out.get(i) || { buy: [], sell: [], watch: [] };
    const list = slot[m.side] || slot.watch;
    if (!list.includes(m.name)) list.push(m.name);
    out.set(i, slot);
  }
  return out;
}
