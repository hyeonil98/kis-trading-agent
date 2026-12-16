import assert from "node:assert/strict";
import { test } from "node:test";
import { barLabel, compactNum, mergeQuote } from "../src/charts/hts.js";

const bar = (date, close) => ({ date, open: close, high: close, low: close, close, volume: 1 });
const quote = { price: 174800, open: 167500, high: 175100, low: 166700, volume: 16392468 };

test("mergeQuote: 일봉이 어제까지면 오늘 봉을 붙인다", () => {
  const out = mergeQuote([bar("20261214", 1), bar("20261215", 172400)], quote, "D", "20261216");
  assert.equal(out.length, 3);
  assert.deepEqual(out[2], { date: "20261216", open: 167500, high: 175100, low: 166700, close: 174800, volume: 16392468 });
});

test("mergeQuote: 오늘 봉이 있으면 덮는다 (장중 갱신)", () => {
  const out = mergeQuote([bar("20261215", 1), bar("20261216", 170000)], quote, "D", "20261216");
  assert.equal(out.length, 2);
  assert.equal(out[1].close, 174800);
});

test("mergeQuote: 주·월·분봉, 시세 없음, 거래 없는 날은 그대로", () => {
  const c = [bar("20261215", 1)];
  for (const p of ["W", "M", "m"]) assert.equal(mergeQuote(c, quote, p, "20261216"), c);
  assert.equal(mergeQuote(c, null, "D", "20261216"), c);
  assert.equal(mergeQuote(c, { ...quote, open: 0 }, "D", "20261216"), c, "시가 0 = 아직 거래 전");
  assert.equal(mergeQuote([], quote, "D", "20261216").length, 0);
});

test("mergeQuote: 고가·저가는 현재가를 넘지 않게 맞춘다", () => {
  const out = mergeQuote([bar("20261215", 1)], { ...quote, high: 0, low: 0, price: 100, open: 90 }, "D", "20261216");
  assert.equal(out[1].high, 100);
  assert.equal(out[1].low, 100);
});

test("barLabel / compactNum", () => {
  assert.equal(barLabel({ date: "20261216", time: "090500" }, "m"), "09:05");
  assert.equal(barLabel({ date: "20261216" }, "D", true), "2026.12.16 (수)");
  assert.equal(barLabel({ date: "20261231" }, "M"), "2026.12");
  assert.equal(compactNum(26727994), "2672.8만");
  assert.equal(compactNum(-1.23e8), "-1.2억");
  assert.equal(compactNum(2.8e12), "2.8조");
  assert.equal(compactNum(null), "—");
});
