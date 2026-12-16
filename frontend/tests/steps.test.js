// 작업 과정 타임라인 — 단계 묶기, 도구 표시 문구, 주문 3단 관문 (node --test)
import test from "node:test";
import assert from "node:assert/strict";
import { applyEvent, newAgentTurn } from "../src/lib/turn.js";
import {
  TOOL_LABELS, argSummary, groupSteps, orderGates, prettyPreview, resultSummary, stepsSummary, toolLabel,
} from "../src/lib/steps.js";

test("도구 이름은 한국어로, 모르는 이름은 그대로", () => {
  assert.equal(toolLabel("get_price"), "현재가 조회");
  assert.equal(toolLabel("new_tool"), "new_tool");
  assert.equal(Object.keys(TOOL_LABELS).length, 22);  // agent/tools/catalog.py 의 도구 수와 같아야 한다
});

test("인자 요약", () => {
  assert.equal(argSummary("get_daily_chart", { ticker: "005930", days: 60 }), "005930 · 60일");
  assert.equal(argSummary("place_order", { side: "BUY", ticker: "005930", qty: 10, price: 186200 }), "매수 005930 10주 @ 186,200원");
  assert.equal(argSummary("place_order", { side: "SELL", ticker: "005930", qty: 3, price: 0 }), "매도 005930 3주 시장가");
  assert.equal(argSummary("screen_stocks", { market: "KOSPI", conditions: { rsi_max: 30, volume_ratio_min: 3 } }), "KOSPI · 조건 2개");
  assert.equal(argSummary("get_market_status", {}), "");
  assert.equal(argSummary("get_price", undefined), "");
});

test("결과 요약 — 현재가·목록·주문, 잘린 JSON 은 빈 문자열", () => {
  assert.equal(resultSummary("get_price", JSON.stringify({ price: 186200, change_pct: 2.35 })), "186,200원 +2.35%");
  assert.equal(resultSummary("get_price", JSON.stringify({ price: 90000, change_pct: -1.5 })), "90,000원 -1.50%");
  assert.equal(resultSummary("get_investor_trend", JSON.stringify({ ticker: "005930", rows: [1, 2, 3] })), "3건");
  assert.equal(resultSummary("rank_volume", JSON.stringify([1, 2])), "2건");
  assert.equal(resultSummary("place_order", JSON.stringify({ status: "DRY_RUN" })), "DRY_RUN");
  assert.equal(resultSummary("check_order_risk", JSON.stringify({ approved: false, rule: "max_order_amount" })), "한도 초과 (max_order_amount)");
  assert.equal(resultSummary("get_daily_chart", '{"rows": [{"d": 1}, {"d"'), "");
  assert.equal(prettyPreview('{"a": 1'), '{"a": 1');
  assert.equal(prettyPreview('{"a":1}'), '{\n  "a": 1\n}');
});

test("주문 3단 관문 — 어디서 멈췄는지", () => {
  const states = ev => orderGates(ev).map(g => g.state).join(" ");
  assert.equal(states({ event: "order_blocked" }), "fail wait wait");
  assert.equal(states({ event: "order_rejected", rule: "max_order_amount", detail: "주문금액 > 한도" }), "ok fail wait");
  assert.equal(orderGates({ event: "order_rejected", detail: "주문금액 > 한도" })[1].note, "주문금액 > 한도");
  assert.equal(states({ event: "order_dry_run", side: "BUY" }), "ok ok stop");
  assert.equal(states({ event: "order_dry_run", action: "취소" }), "ok wait stop");  // 취소는 한도 검사 대상이 아니다
  assert.equal(states({ event: "order_submitted", order_no: "0001" }), "ok ok ok");
  assert.equal(states({ event: "order_unknown" }), "ok ok fail");
  assert.equal(orderGates({ event: "note" }), null);
});

/** 실제 SSE 순서대로: 1단계(도구 2개, 그중 주문 1개 DRY-RUN) → 2단계(답) */
function sampleTurn() {
  let t = newAgentTurn("a1", "09:38", 0);
  t = applyEvent(t, "journal", {
    event: "llm_turn", step: 1, thinking: "현재가부터 본다", text: "",
    tool_calls: [{ name: "get_price", input: "{}" }, { name: "place_order", input: "{}" }],
  });
  t = applyEvent(t, "journal", { event: "tool_call", step: 1, tool: "get_price", ok: true, elapsed_ms: 420, args: { ticker: "005930" }, result_preview: '{"price": 186200, "change_pct": 2.35}' });
  t = applyEvent(t, "journal", { event: "order_dry_run", side: "BUY", ticker: "005930", qty: 1 });  // 단계 번호 없이 온다
  t = applyEvent(t, "journal", { event: "tool_call", step: 1, tool: "place_order", ok: true, elapsed_ms: 90, mutating: true, args: {} });
  t = applyEvent(t, "journal", { event: "llm_turn", step: 2, thinking: "", text: "결론", tool_calls: [] });
  return applyEvent(t, "answer", { answer: "결론", summary: "2턴", charts: 0 });
}

test("단계로 묶기 — 단계 번호가 없는 주문 이벤트는 그 단계에 붙는다", () => {
  const steps = groupSteps(sampleTurn());
  // 2단계는 답만 냈다 — 답은 과정 아래 본문으로 가고, 빈 단계는 그리지 않는다
  assert.equal(steps.length, 1);
  const [s1] = steps;
  assert.equal(s1.step, 1);
  assert.deepEqual(s1.think, ["현재가부터 본다"]);
  // 주문 이벤트는 따로 줄을 만들지 않고 주문 도구 행에 붙는다
  assert.deepEqual(s1.rows.map(r => r.kind), ["tool", "tool"]);
  assert.equal(s1.rows[1].orderEvent.event, "order_dry_run");
  assert.equal(s1.status, "done");
  assert.equal(s1.title, "현재가 조회, 주문");
  assert.equal(s1.meta, "도구 2개 · 510ms");
  assert.equal(stepsSummary(steps), "1단계 · 도구 2개");
});

test("실행 중·실패 상태", () => {
  let t = newAgentTurn("a2", "09:40", 0);
  t = applyEvent(t, "journal", { event: "llm_turn", step: 1, tool_calls: [{ name: "get_price", input: "{}" }, { name: "get_orderbook", input: "{}" }] });
  assert.equal(groupSteps(t)[0].status, "running");
  t = applyEvent(t, "journal", { event: "tool_call", step: 1, tool: "get_price", ok: false, error: "timeout" });
  t = applyEvent(t, "journal", { event: "tool_call", step: 1, tool: "get_orderbook", ok: true });
  const [s] = groupSteps(t);
  assert.equal(s.status, "fail");
  assert.equal(s.meta, "도구 2개 · 실패 1");
  t = applyEvent(t, "error", { message: "중단" });
  assert.equal(groupSteps(t)[0].rows.at(-1).record.event, "오류");  // 오류도 마지막 단계에 붙는다
});

test("막힌 주문은 실패 1건 — 도구 행과 주문 이벤트를 두 번 세지 않는다", () => {
  let t = newAgentTurn("a3", "09:41", 0);
  t = applyEvent(t, "journal", { event: "llm_turn", step: 1, tool_calls: [{ name: "place_order", input: "{}" }] });
  t = applyEvent(t, "journal", { event: "order_blocked", side: "BUY", ticker: "005930", qty: 10 });
  t = applyEvent(t, "journal", { event: "tool_call", step: 1, tool: "place_order", ok: false, mutating: true, error: "ALLOW_ORDERS=false" });
  const [s] = groupSteps(t);
  assert.equal(s.rows.length, 1);
  assert.equal(s.rows[0].orderEvent.event, "order_blocked");
  assert.equal(s.meta, "도구 1개 · 실패 1");
});
