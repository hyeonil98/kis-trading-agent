/* 에이전트 작업 과정 — 턴 상태(turn.js)를 "단계" 타임라인으로 묶고, 도구 호출을
   사람이 읽는 말로 바꾼다. DOM 이 없으니 node --test 로 검증한다.

   한 단계 = 모델 응답 한 번(llm_turn) + 그 응답이 부른 도구들.
   도구 이름(get_price)은 개발자용이라, 화면에는 "현재가 조회 · 005930 → 186,200원" 처럼 보인다.
   원래 이름과 인자·결과 원문은 펼치면 그대로 나온다. */

import { msText, num } from "./format.js";

export const TOOL_LABELS = {
  get_price: "현재가 조회",
  get_orderbook: "호가 조회",
  get_minute_chart: "분봉 조회",
  get_investor_trend: "투자자별 매매동향",
  rank_volume: "거래량 순위",
  rank_fluctuation: "등락률 순위",
  rank_volume_power: "체결강도 순위",
  search_stock: "종목 검색",
  get_daily_chart: "일봉 조회",
  get_indicators: "기술지표 조회",
  get_patterns: "캔들패턴 조회",
  screen_stocks: "조건 스크리닝",
  get_strategy_performance: "전략 성과 집계",
  get_balance: "잔고 조회",
  get_buyable: "매수가능금액 조회",
  get_orders: "주문 내역 조회",
  get_recent_executions: "최근 체결 조회",
  check_order_risk: "주문 한도 점검",
  place_order: "주문",
  cancel_order: "주문 취소",
  get_market_status: "장·권한 상태 확인",
  record_note: "메모 기록",
};

export const EVENT_LABELS = {
  order_blocked: "주문 차단",
  order_rejected: "주문 거부",
  order_dry_run: "주문 검증 (DRY-RUN)",
  order_submitted: "주문 전송",
  order_cancelled: "주문 취소 전송",
  order_revised: "주문 정정 전송",
  order_unknown: "전송 결과 불명",
  tool_denied: "승인 거부",
  note: "메모",
  snapshot_failed: "잔고 조회 실패",
  llm_error: "모델 오류",
  "오류": "오류",
};

export const toolLabel = name => TOOL_LABELS[name] || name || "";
export const eventLabel = name => EVENT_LABELS[name] || name || "";

const SIDE = { BUY: "매수", SELL: "매도" };

/** 인자 중 사람이 알아볼 것만 짧게: "005930 · 60일", "매수 005930 10주 @ 186,200원" */
export function argSummary(name, args) {
  const a = args || {};
  if (name === "place_order" || name === "check_order_risk") {
    const price = Number(a.price) > 0 ? ` @ ${num(a.price)}원` : " 시장가";
    return [SIDE[a.side] || a.side, a.ticker, a.qty != null ? `${num(a.qty)}주${price}` : ""]
      .filter(Boolean).join(" ");
  }
  if (name === "cancel_order") return a.order_no ? `주문번호 ${a.order_no}` : "";
  if (name === "record_note") return a.topic || "";
  if (name === "search_stock") return a.keyword ? `"${a.keyword}"` : "";
  if (name === "screen_stocks" && a.conditions && typeof a.conditions === "object") {
    const keys = Object.keys(a.conditions);
    return [a.market, keys.length ? `조건 ${keys.length}개` : ""].filter(Boolean).join(" · ");
  }
  const parts = [];
  if (a.ticker) parts.push(a.ticker);
  if (a.market) parts.push(a.market);
  if (a.days != null) parts.push(`${a.days}일`);
  if (a.count != null) parts.push(`${a.count}개`);
  if (a.limit != null && !a.ticker) parts.push(`상위 ${a.limit}`);
  return parts.join(" · ");
}

function parsePreview(preview) {
  if (typeof preview !== "string" || !preview) return undefined;
  try { return JSON.parse(preview); } catch { return undefined; }  // 1000자에서 잘린 JSON 이면 실패한다
}

const LIST_KEYS = ["rows", "results", "holdings", "items", "orders", "bars"];

/** 결과 앞부분(result_preview)에서 한 줄 요약. 모르면 빈 문자열. */
export function resultSummary(name, preview) {
  const data = parsePreview(preview);
  if (data === undefined) return "";
  if (Array.isArray(data)) return `${num(data.length)}건`;
  if (data && typeof data === "object") {
    if (data.price != null && data.change_pct != null) {
      const pct = Number(data.change_pct);
      const sign = pct > 0 ? "+" : "";
      return `${num(data.price)}원 ${sign}${pct.toFixed(2)}%`;
    }
    if (data.status && (name === "place_order" || name === "cancel_order")) return data.status;
    if (data.approved != null) return data.approved ? "한도 통과" : `한도 초과 (${data.rule})`;
    for (const key of LIST_KEYS) {
      if (Array.isArray(data[key])) return `${num(data[key].length)}건`;
    }
  }
  return "";
}

/** 결과 원문을 펼쳐 보일 때 — JSON 이면 들여쓰기, 잘렸으면 원문 그대로. */
export function prettyPreview(preview) {
  const data = parsePreview(preview);
  return data === undefined ? String(preview ?? "") : JSON.stringify(data, null, 2);
}

/** 주문 저널 이벤트 → 3단 관문 상태. ok | fail | stop(DRY-RUN 에서 멈춤) | wait(가지 않음) */
export function orderGates(record) {
  const r = record || {};
  const gates = (perm, risk, send, sendText) => [
    { key: "perm", label: "주문 권한", state: perm },
    { key: "risk", label: "리스크 한도", state: risk, note: risk === "fail" ? (r.detail || r.rule || "") : "" },
    { key: "send", label: "전송", state: send, note: sendText || "" },
  ];
  switch (r.event) {
    case "order_blocked": return gates("fail", "wait", "wait", "ALLOW_ORDERS=false");
    case "order_rejected": return gates("ok", "fail", "wait");
    case "order_dry_run": return gates("ok", r.action ? "wait" : "ok", "stop", "DRY_RUN — 보내지 않음");
    case "order_submitted": return gates("ok", "ok", "ok", r.order_no ? `주문번호 ${r.order_no}` : "");
    case "order_cancelled":
    case "order_revised": return gates("ok", "wait", "ok");
    case "order_unknown": return gates("ok", "ok", "fail", "결과 불명 — 주문 내역 확인 필요");
    default: return null;
  }
}

const ORDER_TOOLS = new Set(["place_order", "cancel_order"]);
const ORDER_TOOLS_EVENT = /^order_/;

function rowStep(row) {
  return row.step ?? row.record?.step ?? 0;
}

function rowFailed(row) {
  if (row.kind === "tool") return !row.pending && row.record?.ok === false;
  const ev = row.record?.event;
  return row.record?.ok === false || ["order_rejected", "order_blocked", "order_unknown", "llm_error",
    "snapshot_failed", "tool_denied", "오류"].includes(ev);
}

/** 턴을 단계 목록으로. [{ step, think[], texts[], rows[], status, title, meta }] */
export function groupSteps(turn) {
  const byStep = new Map();
  const get = step => {
    if (!byStep.has(step)) byStep.set(step, { step, think: [], texts: [], rows: [] });
    return byStep.get(step);
  };
  for (const n of turn.notes || []) {
    const s = get(n.step ?? 0);
    (n.kind === "think" ? s.think : s.texts).push(n.text);
  }
  for (const row of turn.rows || []) {
    const s = get(rowStep(row));
    // 주문 이벤트(order_*)는 그 이벤트를 낸 주문 도구 행에 붙인다. 따로 그리면 같은 실패가
    // 두 줄로 보이고, 실패 수도 두 번 센다. 도구 행이 없으면(직접 호출 등) 따로 둔다.
    if (row.kind === "event" && ORDER_TOOLS_EVENT.test(row.record?.event || "")) {
      const idx = s.rows.findLastIndex(r => r.kind === "tool" && ORDER_TOOLS.has(r.name));
      if (idx >= 0) { s.rows[idx] = { ...s.rows[idx], orderEvent: row.record }; continue; }
    }
    s.rows.push(row);
  }

  return [...byStep.values()]
    .sort((a, b) => a.step - b.step)
    .map(s => {
      const tools = s.rows.filter(r => r.kind === "tool");
      const pending = tools.some(r => r.pending);
      const failed = s.rows.filter(rowFailed).length;
      const ms = tools.reduce((sum, r) => sum + (Number(r.record?.elapsed_ms) || 0), 0);
      const names = [...new Set(tools.map(r => toolLabel(r.name)))];
      const title = names.length === 0
        ? (s.rows.length ? eventLabel(s.rows[0].record?.event) : "생각 정리")
        : names.length <= 2 ? names.join(", ") : `${names.slice(0, 2).join(", ")} 외 ${names.length - 2}개`;
      const meta = [
        tools.length ? `도구 ${tools.length}개` : "",
        failed ? `실패 ${failed}` : "",
        ms ? msText(ms) : "",
      ].filter(Boolean).join(" · ");
      return { ...s, status: pending ? "running" : failed ? "fail" : "done", title, meta };
    });
}

/** 끝난 턴의 작업 과정 요약 한 줄: "3단계 · 도구 5개 · 실패 1" */
export function stepsSummary(steps) {
  const tools = steps.reduce((n, s) => n + s.rows.filter(r => r.kind === "tool").length, 0);
  const failed = steps.reduce((n, s) => n + s.rows.filter(rowFailed).length, 0);
  return [`${steps.length}단계`, tools ? `도구 ${tools}개` : "", failed ? `실패 ${failed}` : ""]
    .filter(Boolean).join(" · ");
}
