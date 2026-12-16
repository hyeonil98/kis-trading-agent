import assert from "node:assert/strict";
import { test } from "node:test";
import { loadSaved, saveCondition } from "../src/lib/condition.js";
import {
  SIGNAL_SAVED_KEY, decodeSignals, encodeSignals, fromSavedSignals, marksByBar, paramError, requestError,
  sideOf, signalTitle, toRequestSignal,
} from "../src/lib/signal.js";

const DIR = { name: "dir", kind: "choice", label: "방향", choices: [{ value: "up", label: "골든크로스" }, { value: "down", label: "데드크로스" }], default: "up" };
const MA = n => ({ name: n, kind: "choice", label: n, choices: ["5", "20", "60"].map(v => ({ value: v, label: v })), default: n === "ma1" ? "5" : "20" });
const MA_CROSS = { id: "ma_cross", label: "이동평균 크로스", name: "이평 {dir}({ma1},{ma2})", params: [MA("ma1"), MA("ma2"), DIR], side: "buy",
  side_by: { param: "dir", map: { up: "buy", down: "sell" } } };
const RSI = { id: "rsi_level", label: "RSI", name: "RSI(14) {level} 상향돌파", params: [{ name: "level", kind: "num", label: "기준선", default: 30 }], side: "buy", side_by: null };
const DOJI = { id: "cdl_doji", label: "도지", name: "도지", params: [], side: "watch", side_by: null };
const SIGS = { ma_cross: MA_CROSS, rsi_level: RSI, cdl_doji: DOJI };

test("이름에 변수를 넣고 방향에 따라 매수·매도가 바뀐다", () => {
  assert.equal(signalTitle(MA_CROSS, { ma1: "5", ma2: "20", dir: "up" }), "이평 골든크로스(5,20)");
  assert.equal(signalTitle(RSI, { level: "30.0" }), "RSI(14) 30 상향돌파");
  assert.equal(sideOf(MA_CROSS, { dir: "down" }), "sell");
  assert.equal(sideOf(DOJI, {}), "watch");
  assert.equal(paramError(MA_CROSS, { ma1: "20", ma2: "20", dir: "up" }), "두 이동평균 기간이 같다");
});

test("요청 모양과 저장본 왕복", () => {
  const items = fromSavedSignals([{ id: "rsi_level", params: { level: 25 }, min_count: 2 }, { id: "gone" }], SIGS);
  assert.deepEqual(items, [{ id: "rsi_level", params: { level: "25" }, min_count: 2, exclude: false, on: true }]);
  assert.deepEqual(toRequestSignal(items[0], RSI), { id: "rsi_level", params: { level: 25 }, min_count: 2, exclude: false });
});

test("검색 전 점검", () => {
  const it = (id, extra = {}) => ({ id, params: Object.fromEntries(SIGS[id].params.map(p => [p.name, String(p.default)])), min_count: 1, exclude: false, on: true, ...extra });
  assert.equal(requestError([], SIGS, 5), "신호를 추가하세요");
  assert.match(requestError([it("cdl_doji", { exclude: true })], SIGS, 5), /제외가 아닌/);
  assert.match(requestError([it("rsi_level", { min_count: 3 })], SIGS, 1), /봉 범위 1봉보다 크다/);
  assert.equal(requestError([it("rsi_level", { min_count: 3 }), it("cdl_doji", { on: false, exclude: true })], SIGS, 5), "");
  assert.equal(requestError([it("rsi_level"), it("cdl_doji", { exclude: true, min_count: 5 })], SIGS, 1), "", "제외 신호는 횟수를 보지 않는다");
});

test("차트로 넘기는 신호는 URL 안전하게 왕복하고, 이상한 값은 버린다", () => {
  const list = [{ id: "ma_cross", params: { ma1: "5", ma2: "20", dir: "up" } }, { id: "rsi_level", params: { level: 30 } }];
  const enc = encodeSignals(list);
  assert.match(enc, /^[A-Za-z0-9_-]+$/);
  assert.deepEqual(decodeSignals(enc), list);
  assert.equal(decodeSignals("%%%"), null);
  assert.equal(decodeSignals(encodeSignals([{ id: "x'); drop", params: {} }])), null);
  assert.equal(decodeSignals(""), null);
});

test("화살표는 봉 날짜에 붙고 같은 봉의 신호는 모인다", () => {
  const candles = [{ date: "20261211" }, { date: "20261214" }, { date: "20261215" }];
  const by = marksByBar(candles, [
    { date: "20261214", side: "buy", name: "A" }, { date: "20261214", side: "buy", name: "A" },
    { date: "20261214", side: "sell", name: "B" }, { date: "20260101", side: "buy", name: "C" },
  ]);
  assert.deepEqual([...by.keys()], [1]);
  assert.deepEqual(by.get(1), { buy: ["A"], sell: ["B"], watch: [] });
});

test("내 신호 세트는 조건식과 다른 칸에 저장된다", () => {
  const mem = new Map();
  const storage = { getItem: k => mem.get(k) ?? null, setItem: (k, v) => mem.set(k, v) };
  saveCondition(storage, { name: "세트", items: [{ id: "cdl_doji" }] }, SIGNAL_SAVED_KEY);
  assert.equal(loadSaved(storage).length, 0);
  assert.equal(loadSaved(storage, SIGNAL_SAVED_KEY)[0].name, "세트");
});
