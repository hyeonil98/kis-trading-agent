import assert from "node:assert/strict";
import { test } from "node:test";
import { eok, questionFor, sortRows, ymd } from "../src/lib/scan.js";

test("sortRows: 숫자·문자, 빈 값은 맨 뒤", () => {
  const rows = [{ v: 2 }, { v: null }, { v: 10 }, { v: -1 }];
  assert.deepEqual(sortRows(rows, "v", "desc").map(r => r.v), [10, 2, -1, null]);
  assert.deepEqual(sortRows(rows, "v", "asc").map(r => r.v), [-1, 2, 10, null]);
  assert.deepEqual(sortRows([{ n: "나" }, { n: "가" }], "n", "asc").map(r => r.n), ["가", "나"]);
  assert.equal(rows[0].v, 2, "원본을 바꾸지 않는다");
});

test("questionFor", () => {
  const q = questionFor({ trade_date: "20261215", results: [{ ticker: "005930", name: "삼성전자" }, { ticker: "000660", name: "" }] },
    { title: "조건검색", criteria: "A and B" });
  assert.match(q, /^조건검색 2026-12-15 기준 결과 상위 2종목: 삼성전자\(005930\), 000660\(000660\)\./);
  assert.match(q, /조건: A and B/);
  assert.equal(questionFor({ results: [] }, { title: "x" }), "");
});

test("ymd / eok", () => {
  assert.equal(eok(2429_47000000), 2429);
  assert.equal(ymd("20261215"), "2026.12.15");
  assert.equal(ymd(""), "");
});
