/* Flask API 클라이언트.
   기본은 같은 출처의 /api (Vite 개발·미리보기 서버가 Flask 로 프록시한다).
   API 를 다른 출처에 두려면 빌드 때 VITE_API_BASE 를 주고, Flask 쪽에
   --cors-origin 으로 이 화면의 출처를 허용한다. */
import { createSSEParser } from "./lib/sse.js";

const BASE = (import.meta.env?.VITE_API_BASE || "").replace(/\/$/, "");

async function getJSON(path) {
  const res = await fetch(BASE + path);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || `HTTP ${res.status}`);
  return body;
}

async function postJSON(path, body) {
  const res = await fetch(BASE + path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const out = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(out.detail || `HTTP ${res.status}`);
  return out;
}

export const api = {
  status: () => getJSON("/api/status"),
  balance: () => getJSON("/api/balance"),
  journal: () => getJSON("/api/journal"),
  reset: async () => (await fetch(BASE + "/api/reset", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
  })).json(),

  // 차트 화면 (조회 전용 · LLM 없음)
  market: {
    search: q => getJSON(`/api/market/search?q=${encodeURIComponent(q)}`),
    candles: (ticker, period, days) =>
      getJSON(`/api/market/candles?ticker=${encodeURIComponent(ticker)}&period=${period}&days=${days}`),
    snapshot: ticker => getJSON(`/api/market/snapshot?ticker=${encodeURIComponent(ticker)}`),
  },

  // 조건검색 · 신호검색 (조회 전용 · LLM 없음)
  scan: {
    catalog: () => getJSON("/api/scan/catalog"),
    conditions: body => postJSON("/api/scan/conditions", body),
    signals: body => postJSON("/api/scan/signals", body),
    signalMarks: body => postJSON("/api/scan/signal-marks", body),
    htsList: () => getJSON("/api/scan/hts"),
    htsRun: seq => getJSON(`/api/scan/hts/${encodeURIComponent(seq)}`),
  },

  /** 에이전트 실행. SSE 이벤트를 onEvent(name, data) 로 흘린다. signal 로 중단. */
  async ask({ q, provider, maxSteps }, onEvent, signal) {
    const res = await fetch(BASE + "/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify({ q, provider, max_steps: Number(maxSteps) }),
      signal,
    });
    if (!res.ok || !res.body) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.detail || `HTTP ${res.status}`);
    }
    const feed = createSSEParser(onEvent);
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      feed(value);
    }
  },
};
