// 프런트 순수 모듈 검사 — node --test (DOM·브라우저 없음).
// 숫자 표기와 마크다운 렌더러가 이 UI 에서 가장 깨지기 쉽다: escape 가 빠지면 모델
// 출력이 HTML 로 실행되고, 한국 시장 규칙(상승=빨강, 부호·삼각기호)은 눈으로만
// 확인되는 종류라 여기서 고정한다.
import test from "node:test";
import assert from "node:assert/strict";
import { arrow, msText, num, pctParts, signCls, won, wonParts } from "../src/lib/format.js";
import { md } from "../src/lib/markdown.js";
import { createSSEParser } from "../src/lib/sse.js";
import { orderAside, orderState } from "../src/lib/orderState.js";
import { applyEvent, newAgentTurn } from "../src/lib/turn.js";

test("숫자 표기", () => {
  assert.equal(won(186200), "186,200원");
  assert.equal(won(null), "—");
  assert.equal(num(0), "0");
  assert.equal(msText(591), "591ms");
  assert.equal(msText(3695), "3.7s");
});

test("한국 시장 규칙: 상승=up(빨강) ▲ +, 하락=down(파랑) ▼, 0 은 무색", () => {
  assert.equal(signCls(1), "up"); assert.equal(signCls(-1), "down"); assert.equal(signCls(0), "muted");
  assert.equal(arrow(1), "▲"); assert.equal(arrow(-1), "▼"); assert.equal(arrow(0), "");
  assert.deepEqual(pctParts(2.35), { cls: "up", arrow: "▲", text: "+2.35%" });
  assert.deepEqual(pctParts(-2.57), { cls: "down", arrow: "▼", text: "-2.57%" });
  assert.deepEqual(pctParts(0), { cls: "muted", arrow: "", text: "0.00%" });
  assert.equal(pctParts(null).text, "—");
  assert.deepEqual(wonParts(-312400), { cls: "down", text: "-312,400원" });
  assert.equal(wonParts(1284300).text, "+1,284,300원");
});

test("XSS: 모델 출력이 HTML 로 실행되지 않는다", () => {
  const out = md('<img src=x onerror="alert(1)">');
  assert.ok(!out.includes("<img"));
  assert.ok(out.includes("&lt;img"));
});

test("마크다운", () => {
  assert.ok(md("**굵게**").includes("<strong>굵게</strong>"));
  assert.ok(md("- 하나\n- 둘").includes("<ul><li>하나</li><li>둘</li></ul>"));
  assert.ok(md("1. 첫째\n2. 둘째").includes("<ol><li>첫째</li>"));
  assert.ok(md("### 제목").includes("<h3>제목</h3>"));
  assert.ok(md("#### 소제목").includes("<h4>소제목</h4>"));
  assert.ok(md("`code`").includes("<code>code</code>"));
  assert.ok(md("---").includes("<hr>"));
  assert.ok(md("```\nx=1\n```").includes("<pre><code>x=1"));
  assert.equal(md("").trim(), ""); assert.equal(md(null).trim(), "");
});

test("표: .tbl 래퍼 + 숫자 열 .num, 20행 초과만 .tall", () => {
  const tbl = md("| 종목 | 현재가 | 등락 |\n|---|---|---|\n| 삼성전자 | 182,200원 | -2.57% |");
  assert.ok(tbl.includes('<div class="tbl"'));
  assert.ok(tbl.includes('<td class="num">182,200원</td>'));
  assert.ok(tbl.includes('<td class="num">-2.57%</td>'));
  assert.ok(tbl.includes('<td class="">삼성전자</td>'));
  assert.ok(tbl.includes('<th class="num">현재가</th>'));
  assert.ok(!md("| 종목 | 값 |\n|---|---|\n" + "| 삼성전자 | 1 |\n".repeat(10)).includes("tbl tall"));
  assert.ok(md("| 종목 | 값 |\n|---|---|\n" + "| 삼성전자 | 1 |\n".repeat(25)).includes("tbl tall"));
});

test("SSE 파서: 조각 경계가 프레임 중간에 걸려도 이어 붙인다", () => {
  const seen = [];
  const feed = createSSEParser((n, d) => seen.push([n, d]));
  feed('event: start\ndata: {"task":"삼성');
  feed('전자"}\n\n: keep-alive\n\nevent: answer\r\n');
  feed('data: {"answer":"끝"}\r\n\r\n');
  assert.deepEqual(seen, [["start", { task: "삼성전자" }], ["answer", { answer: "끝" }]]);
});

test("주문 상태는 .env 기준 — 웹 플래그로 차분하게 낮춰 보이지 않는다", () => {
  const live = { orders_enabled: true, dry_run: false, orders_live: true, web: { order_tools_allowed: false } };
  assert.equal(orderState(live), "live");
  assert.match(orderAside(live), /거부/);
  assert.equal(orderState({ orders_enabled: true, dry_run: true }), "dry");
  assert.equal(orderState({ orders_enabled: false }), "blocked");
});

test("턴 상태: 도구 행 → 결과, 차트 교체, 답변, 미완료 행 정리", () => {
  let t = newAgentTurn("t", "00:00:00", 0);
  t = applyEvent(t, "delta", { kind: "text", text: "확인" });
  assert.equal(t.liveText, "확인");
  t = applyEvent(t, "journal", { event: "llm_turn", step: 1, text: "확인", tool_calls: [{ name: "get_price" }, { name: "get_price" }, { name: "get_daily_chart" }] });
  assert.equal(t.liveText, "", "llm_turn 이 오면 생성 중 조각은 확정본으로 바뀐다");
  assert.equal(t.rows.filter(r => r.pending).length, 3);
  t = applyEvent(t, "journal", { event: "tool_call", tool: "get_price", ok: true });
  assert.equal(t.rows[0].pending, false, "같은 이름의 가장 오래된 대기 행부터 채운다");
  assert.equal(t.rows[1].pending, true);
  t = applyEvent(t, "chart", { id: "c1", title: "a" });
  t = applyEvent(t, "chart", { id: "c1", title: "b" });
  assert.deepEqual(t.charts.map(c => c.title), ["b"], "같은 id 차트는 교체");
  t = applyEvent(t, "answer", { answer: "결론", summary: "2턴", charts: 1 }, 1500);
  assert.equal(t.answer, "결론");
  assert.equal(t.foot.summary, "2턴 · 차트 1개");
  assert.equal(t.endedAt, 1500);
  assert.ok(t.rows.every(r => !r.pending), "끝나면 스피너가 남지 않는다");
  assert.equal(t.rows[1].record.ok, false);
});

test("최종 답은 한 번만 보인다 (llm_turn 텍스트와 answer 가 같으면 중복 제거)", () => {
  let t = newAgentTurn("t", "00:00:00", 0);
  t = applyEvent(t, "journal", { event: "llm_turn", step: 1, text: "확인하겠다.", tool_calls: [{ name: "get_price" }] });
  t = applyEvent(t, "journal", { event: "tool_call", tool: "get_price", ok: true });
  t = applyEvent(t, "journal", { event: "llm_turn", step: 2, text: "결론이다.", tool_calls: [] });
  t = applyEvent(t, "answer", { answer: "결론이다.", summary: "2턴" });
  assert.deepEqual(t.notes.map(n => n.text), ["확인하겠다."], "중간 텍스트는 남고, 최종 답은 answer 로만");
  assert.equal(t.answer, "결론이다.");
});
