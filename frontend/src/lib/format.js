/* 숫자 표기 — 한국 관례: 금액은 원 단위 정수, 등락은 부호 + 삼각기호 + 색. 색은 보조 신호다. */
export const esc = s => String(s ?? "").replace(/[&<>"']/g, m => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));
export const num = n => (n == null || n === "") ? "—" : Number(n).toLocaleString("ko-KR");
export const won = n => (n == null || n === "") ? "—" : Number(n).toLocaleString("ko-KR") + "원";
export const signCls = n => Number(n) > 0 ? "up" : (Number(n) < 0 ? "down" : "muted");
export const arrow = n => Number(n) > 0 ? "▲" : (Number(n) < 0 ? "▼" : "");
export const msText = ms => ms == null ? "" : (ms >= 1000 ? (ms / 1000).toFixed(1) + "s" : Math.round(ms) + "ms");
export const hhmmss = () => new Date().toTimeString().slice(0, 8);

/** 등락률 표기 조각: { cls, arrow, text } — 렌더는 컴포넌트가 한다. */
export function pctParts(n) {
  if (n == null || n === "") return { cls: "muted", arrow: "", text: "—" };
  const v = Number(n);
  return { cls: signCls(v), arrow: arrow(v), text: (v > 0 ? "+" : "") + v.toFixed(2) + "%" };
}

/** 손익 금액 표기 조각: 양수에 + 부호, 방향 색. */
export function wonParts(n) {
  if (n == null || n === "") return { cls: "muted", text: "—" };
  const v = Number(n);
  return { cls: signCls(v), text: (v > 0 ? "+" : "") + v.toLocaleString("ko-KR") + "원" };
}
