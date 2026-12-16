/* 검색 결과 공용 순수 로직 (DOM 없음 → node --test). 조건검색 condition.js · 신호검색 signal.js */

/** 결과 정렬. 빈 값은 방향과 관계없이 맨 뒤 */
export function sortRows(rows, key, dir = "desc") {
  const sign = dir === "asc" ? 1 : -1;
  return [...rows].sort((a, b) => {
    const x = a[key], y = b[key];
    const xn = x == null || x === "", yn = y == null || y === "";
    if (xn || yn) return xn === yn ? 0 : xn ? 1 : -1;
    if (typeof x === "string" || typeof y === "string") return sign * String(x).localeCompare(String(y), "ko");
    return sign * (x - y);
  });
}

/** 에이전트에게 넘길 질문 (입력창에 채우기만 한다 — 보내는 것은 사람) */
export function questionFor(result, { title, criteria, top = 10 }) {
  const picks = (result?.results || []).slice(0, top).map(r => `${r.name || r.ticker}(${r.ticker})`);
  if (!picks.length) return "";
  const basis = result.trade_date ? ` ${result.trade_date.slice(0, 4)}-${result.trade_date.slice(4, 6)}-${result.trade_date.slice(6, 8)} 기준` : "";
  return `${title}${basis} 결과 상위 ${picks.length}종목: ${picks.join(", ")}.\n`
    + (criteria ? `조건: ${criteria}\n` : "")
    + "각 종목의 지금 시세와 수급을 확인해서 매수 관점에서 우선순위를 매겨 줘. 근거를 함께.";
}

/** 기준일 YYYYMMDD → "2026.12.15" */
export const ymd = d => (d && d.length === 8 ? `${d.slice(0, 4)}.${d.slice(4, 6)}.${d.slice(6, 8)}` : "");
/** 원 → 억원 (정수 반올림) */
export const eok = v => (v == null ? null : Math.round(v / 1e8));
