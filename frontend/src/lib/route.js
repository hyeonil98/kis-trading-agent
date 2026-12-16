/* 해시 라우팅 — 라우터 라이브러리 없이 세 화면을 오간다.
     #/                    대화
     #/chart/005930?p=D    차트 (p: D/W/M/m, sig: 신호검색에서 넘긴 신호 — 화살표로 표시)
     #/scan                조건검색 · #/scan/signals 신호검색 · #/scan/hts 내 HTS 조건
   해시를 쓰는 이유: 정적 빌드(vite preview·nginx)에서 서버 설정 없이 새로고침이 된다. */
export const PERIODS = ["m", "D", "W", "M"];
export const SCAN_TABS = ["conditions", "signals", "hts"];

export function parseRoute(hash) {
  const h = String(hash || "").replace(/^#/, "");
  const [path, query = ""] = h.split("?");
  const parts = path.split("/").filter(Boolean);
  if (parts[0] === "scan") return { view: "scan", tab: SCAN_TABS.includes(parts[1]) ? parts[1] : "conditions" };
  if (parts[0] !== "chart") return { view: "chat" };
  const params = new URLSearchParams(query);
  const ticker = (parts[1] || "").toUpperCase();
  const p = params.get("p");
  const out = {
    view: "chart",
    ticker: /^[0-9A-Z]{6}$/.test(ticker) ? ticker : "",
    period: PERIODS.includes(p) ? p : "D",
  };
  const sig = params.get("sig");
  if (sig && /^[A-Za-z0-9_-]{1,2000}$/.test(sig)) out.sig = sig;
  return out;
}

export function scanHash(tab = "conditions") {
  return tab === "conditions" ? "#/scan" : `#/scan/${tab}`;
}

export function chartHash(ticker, period = "D", sig = "") {
  const q = new URLSearchParams();
  if (period && period !== "D") q.set("p", period);
  if (sig) q.set("sig", sig);
  const qs = q.toString();
  return `#/chart/${ticker || ""}${qs ? `?${qs}` : ""}`;
}
