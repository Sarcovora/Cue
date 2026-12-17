import { test } from "node:test";
import assert from "node:assert/strict";
import { barHeight, smooth, pillLabel, dbToLevel } from "../lib.js";

test("pill bar heights follow Handy's formula and clamp", () => {
  assert.equal(barHeight(0), 3);
  assert.equal(barHeight(1), 18);
  assert.equal(barHeight(5), 18);
});

test("smoothing keeps 70% of the previous level", () => {
  assert.deepEqual(smooth([1, 0], [0, 1]).map((x) => +x.toFixed(2)), [0.7, 0.3]);
});

test("pill labels follow the reader's script", () => {
  assert.equal(pillLabel("listening", "hant"), "聆聽中");
  assert.equal(pillLabel("idle", "hans"), "未开始");
  assert.equal(pillLabel("engine-down", "hant"), "引擎已停止");
});

test("dBFS maps -60..0 onto 0..1", () => {
  assert.equal(dbToLevel(-90), 0);
  assert.equal(dbToLevel(0), 1);
  assert.equal(dbToLevel(-30), 0.5);
});
