import assert from "node:assert/strict";
import { test } from "node:test";
import { chartHash, parseRoute } from "../src/lib/route.js";

test("parseRoute", () => {
  assert.deepEqual(parseRoute(""), { view: "chat" });
  assert.deepEqual(parseRoute("#/"), { view: "chat" });
  assert.deepEqual(parseRoute("#/chart/005930"), { view: "chart", ticker: "005930", period: "D" });
  assert.deepEqual(parseRoute("#/chart/005930?p=m"), { view: "chart", ticker: "005930", period: "m" });
  assert.deepEqual(parseRoute("#/chart/"), { view: "chart", ticker: "", period: "D" });
  assert.equal(parseRoute("#/chart/<script>").ticker, "", "6자리 코드가 아니면 버린다");
  assert.equal(parseRoute("#/chart/005930?p=X").period, "D");
});

test("chartHash 는 parseRoute 와 왕복한다", () => {
  for (const p of ["m", "D", "W", "M"]) {
    const r = parseRoute(chartHash("0088M0", p));
    assert.equal(r.ticker, "0088M0");
    assert.equal(r.period, p);
  }
  assert.equal(chartHash("005930"), "#/chart/005930");
});

test("신호를 실은 차트 주소", () => {
  const h = chartHash("005930", "D", "W1siX2EiXV0");
  assert.equal(h, "#/chart/005930?sig=W1siX2EiXV0");
  assert.deepEqual(parseRoute(h), { view: "chart", ticker: "005930", period: "D", sig: "W1siX2EiXV0" });
  assert.equal(parseRoute("#/chart/005930?sig=<x>").sig, undefined, "base64url 이 아니면 버린다");
  assert.equal(parseRoute(chartHash("005930", "W", "abc")).period, "W");
});
