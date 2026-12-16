import assert from "node:assert/strict";
import { test } from "node:test";
import {
  autoExpression, checkExpression, defaultParams, deleteCondition, describeItem, dropFromExpression, fromSaved,
  loadSaved, paramError, remapExpression, renameCondition, saveCondition, sentenceParts, toggleOperator, tokenize,
  toRequestItem, unwrapRange, wrapRange,
} from "../src/lib/condition.js";

const AGO = { name: "ago", kind: "int", label: "기준봉", default: 0, min: 0, max: 20 };
const WITHIN = { name: "within", kind: "int", label: "발생 구간", default: 1, min: 1, max: 10 };
const PRICE_MA = {
  id: "price_ma", sentence: "{ago}봉전 종가가 {ma}일 이동평균 {op} ({within})",
  params: [AGO, { name: "ma", kind: "choice", label: "기간", choices: [{ value: "5", label: "5" }, { value: "20", label: "20" }], default: "20" },
    { name: "op", kind: "choice", label: "비교", choices: [{ value: "up", label: "상향돌파" }, { value: "above", label: "위" }], default: "up" },
    WITHIN],
};
const VALUE = { id: "value", sentence: "{ago}봉전 거래대금이 {range}", params: [AGO, { name: "range", kind: "range", label: "범위", unit: "억원" }] };

test("defaultParams / describeItem — 서버 문장과 같다", () => {
  const p = defaultParams(PRICE_MA);
  assert.deepEqual(p, { ago: 0, ma: "20", op: "up", within: 1 });
  assert.equal(describeItem(PRICE_MA, p), "0봉전 종가가 20일 이동평균 상향돌파");
  assert.equal(describeItem(PRICE_MA, { ...p, ago: "2", within: "3" }), "2봉전 종가가 20일 이동평균 상향돌파 (3봉 이내)");
  assert.equal(describeItem(VALUE, { ago: 0, range: { min: "50", max: "" } }), "0봉전 거래대금이 50억원 이상");
  assert.equal(describeItem(VALUE, { ago: 0, range: { min: "1", max: "5" } }), "0봉전 거래대금이 1억원 ~ 5억원");
});

test("sentenceParts", () => {
  const parts = sentenceParts(PRICE_MA);
  assert.equal(parts[0].name, "ago");
  assert.equal(parts[1], "봉전 종가가 ");
  assert.equal(parts.filter(x => typeof x !== "string").length, 4);
});

test("paramError", () => {
  assert.equal(paramError(VALUE, { ago: 0, range: { min: "", max: "" } }), "하한이나 상한을 넣으세요");
  assert.equal(paramError(VALUE, { ago: 0, range: { min: "9", max: "1" } }), "하한이 상한보다 크다");
  assert.equal(paramError(VALUE, { ago: 21, range: { min: "1", max: "" } }), "기준봉: 0~20");
  assert.equal(paramError(VALUE, { ago: "1.5", range: { min: "1", max: "" } }), "기준봉: 정수");
  assert.equal(paramError(PRICE_MA, { ago: 0, ma: "7", op: "up", within: 1 }), "기간: 값을 고르세요");
  assert.equal(paramError(PRICE_MA, defaultParams(PRICE_MA)), "");
});

test("toRequestItem / fromSaved 왕복", () => {
  const item = { id: "value", params: { ago: "2", range: { min: "50", max: "" } }, on: true };
  const req = toRequestItem(item, VALUE);
  assert.deepEqual(req, { id: "value", params: { ago: 2, range: { min: 50 } }, on: true });
  const back = fromSaved([req, { id: "gone" }], { value: VALUE });
  assert.equal(back.length, 1, "카탈로그에서 사라진 조건은 버린다");
  assert.deepEqual(toRequestItem(back[0], VALUE), req);
});

test("checkExpression — 서버와 같은 규칙", () => {
  const tags = ["A", "B", "C"];
  assert.equal(checkExpression("A and (B or !C)", tags), "");
  assert.equal(checkExpression("a AND b or not c", tags), "");
  assert.match(checkExpression("A and B", tags), /빠진 조건: C/);
  assert.match(checkExpression("A and D and B and C", tags), /D: 조건 목록에 없거나/);
  assert.match(checkExpression("(A and B and C", tags), /\) 가 필요/);
  assert.match(checkExpression("A and and B", tags), /조건 문자가 와야/);
  assert.match(checkExpression("A; drop", tags), /읽지 못했다/);
  assert.equal(checkExpression("", tags), "수식이 비어 있다");
});

test("autoExpression 은 사용 체크된 것만", () => {
  assert.equal(autoExpression([{}, { on: false }, {}]), "A and C");
});

test("remap / drop — 조건을 빼면 연산자·괄호·! 도 정리", () => {
  assert.equal(remapExpression("A and (C or !D)", { C: "B", D: "C" }), "A and (B or !C)");
  assert.equal(dropFromExpression("A and (B or !C)", "C"), "A and B");
  assert.equal(dropFromExpression("A and (B or !C)", "A"), "(B or !C)");
  assert.equal(dropFromExpression("!(A or B) and C", "B"), "!A and C");
  assert.equal(dropFromExpression("A", "A"), "");
  assert.equal(dropFromExpression("B or C and D", "C"), "B or D", "and 로 묶인 쪽 연산자를 뺀다");
  assert.equal(dropFromExpression("B and C or D", "C"), "B or D");
  assert.equal(dropFromExpression("A and (B or C and D)", "C"), "A and (B or D)");
});

test("toggleOperator", () => {
  assert.equal(toggleOperator("A and B or C", 1), "A or B or C");
  assert.equal(toggleOperator("A and B", 0), "A and B", "연산자가 아니면 그대로");
});

test("wrapRange / unwrapRange (HTS 의 ( ) · ! · X)", () => {
  assert.equal(wrapRange("A and B or C", "B", "C", "paren"), "A and (B or C)");
  assert.equal(wrapRange("A and B or C", "C", "B", "not"), "A and !(B or C)");
  assert.equal(wrapRange("A and B", "B", "B", "not"), "A and !B");
  assert.equal(wrapRange("A and (B or C) and D", "A", "B", "paren"), "(A and (B or C)) and D", "짝이 맞도록 넓힌다");
  assert.equal(unwrapRange("A and !(B or C)", "B", "C"), "A and B or C");
  assert.equal(unwrapRange("(A and !B) or C", "A", "B"), "A and B or C");
  assert.equal(tokenize("A ! B").tokens.length, 3);
});

function memoryStorage() {
  const m = new Map();
  return { getItem: k => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)) };
}

test("내 조건식 저장·덮어쓰기·이름변경·삭제", () => {
  const st = memoryStorage();
  saveCondition(st, { name: " 눌림목 ", items: [{ id: "value" }], expression: "A" });
  let list = saveCondition(st, { name: "눌림목", items: [{ id: "rsi" }], expression: "A" });
  assert.equal(list.length, 1);
  assert.equal(list[0].items[0].id, "rsi");
  saveCondition(st, { name: "돌파", items: [], expression: "" });
  assert.throws(() => renameCondition(st, "눌림목", "돌파"), /이미 있다/);
  list = renameCondition(st, "눌림목", "눌림목 v2");
  assert.deepEqual(list.map(s => s.name).sort(), ["눌림목 v2", "돌파"]);
  assert.deepEqual(deleteCondition(st, "돌파").map(s => s.name), ["눌림목 v2"]);
  assert.throws(() => saveCondition(st, { name: " ", items: [] }), /이름/);
  st.setItem("hts.cond.saved", "{broken");
  assert.deepEqual(loadSaved(st), []);
});
