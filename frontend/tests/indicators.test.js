// 보조지표 계산 검사 — 손으로 계산 가능한 작은 입력 + 알려진 성질.
import test from "node:test";
import assert from "node:assert/strict";
import { bollinger, ema, extent, macd, niceTicks, rsi, sma } from "../src/lib/indicators.js";

const near = (a, b, eps = 1e-9) => assert.ok(Math.abs(a - b) < eps, `${a} ≈ ${b}`);

test("SMA: 앞부분 null, 이후 단순평균", () => {
  assert.deepEqual(sma([1, 2, 3, 4, 5], 3), [null, null, 2, 3, 4]);
});

test("EMA: 첫 값은 SMA, 이후 2/(n+1) 가중", () => {
  const e = ema([1, 2, 3, 4], 3);
  assert.deepEqual(e.slice(0, 2), [null, null]);
  near(e[2], 2);
  near(e[3], 4 * 0.5 + 2 * 0.5);
  // null 이 섞인 입력(MACD 의 signal 계산)도 null 을 건너뛴다
  const e2 = ema([null, null, 1, 2, 3, 4], 3);
  assert.deepEqual(e2.slice(0, 4), [null, null, null, null]);
  near(e2[4], 2);
});

test("볼린저: 값이 일정하면 밴드 폭 0, 아니면 중심 ± 2σ", () => {
  const flat = bollinger(new Array(25).fill(100), 20, 2);
  near(flat.upper[24], 100); near(flat.lower[24], 100);
  const b = bollinger([1, 2, 3, 4], 4, 2);
  const sd = Math.sqrt(((1.5) ** 2 + (0.5) ** 2 + (0.5) ** 2 + (1.5) ** 2) / 4);
  near(b.mid[3], 2.5); near(b.upper[3], 2.5 + 2 * sd); near(b.lower[3], 2.5 - 2 * sd);
});

test("RSI: 오르기만 하면 100, 내리기만 하면 0, 범위 0~100", () => {
  const up = rsi(Array.from({ length: 20 }, (_, i) => 100 + i), 14);
  assert.equal(up[13], null); assert.equal(up[14], 100); assert.equal(up[19], 100);
  const down = rsi(Array.from({ length: 20 }, (_, i) => 100 - i), 14);
  assert.equal(down[19], 0);
  const wave = rsi(Array.from({ length: 80 }, (_, i) => 100 + 10 * Math.sin(i / 3)), 14);
  assert.ok(wave.filter(v => v != null).every(v => v >= 0 && v <= 100));
  assert.equal(rsi([1, 2, 3], 14).every(v => v === null), true, "봉이 모자라면 전부 null");
});

test("MACD: hist = line − signal, 일정한 값이면 0", () => {
  const closes = Array.from({ length: 60 }, (_, i) => 100 + i * 0.5 + (i % 5));
  const m = macd(closes);
  assert.equal(m.line[24], null); assert.notEqual(m.line[25], null);
  const i = 59;
  near(m.hist[i], m.line[i] - m.signal[i]);
  const flat = macd(new Array(60).fill(50));
  near(flat.line[59], 0); near(flat.hist[59], 0);
});

test("extent·niceTicks", () => {
  assert.deepEqual(extent([[5, null, 1, 9], [3, 20]], 0, 2), [1, 20]);
  assert.deepEqual(extent([[5, null, 1, 9]], 0, 2), [1, 5], "구간 밖(9)은 제외");
  assert.deepEqual(niceTicks(0, 100, 4), [0, 25, 50, 75, 100]);
  const t = niceTicks(71230, 79870, 5);
  assert.ok(t[0] >= 71230 && t.at(-1) <= 79870 && t.length >= 3);
});
