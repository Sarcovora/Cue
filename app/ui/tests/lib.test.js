import { test } from "node:test";
import assert from "node:assert/strict";
import { barHeight, smooth, pillLabel, dbToLevel, lineKey, applySnapshot, pillState } from "../lib.js";

test("pill bar heights follow Handy's formula and clamp", () => {
  assert.equal(barHeight(0), 3);
  assert.equal(barHeight(1), 18);
  assert.equal(barHeight(5), 18);
});

test("smoothing keeps 70% of the previous level", () => {
  assert.deepEqual(smooth([1, 0], [0, 1]).map((x) => +x.toFixed(2)), [0.7, 0.3]);
});

test("pill labels are plain English", () => {
  assert.equal(pillLabel("idle"), "Not started");
  assert.equal(pillLabel("loading"), "Loading");
  assert.equal(pillLabel("listening"), "Listening");
  assert.equal(pillLabel("no-input"), "No sound");
  assert.equal(pillLabel("engine-down"), "Engine stopped");
});

test("dBFS maps -60..0 onto 0..1", () => {
  assert.equal(dbToLevel(-90), 0);
  assert.equal(dbToLevel(0), 1);
  assert.equal(dbToLevel(-30), 0.5);
});

// Review finding: an engine restart (new port, ids starting again at 1) must not wipe what the
// interpreter is reading, and the new engine's lines must not collide with the old ones.
const seg = (id, src) => ({ id, src, out: {} });

test("first snapshot fills the screen", () => {
  const segs = new Map();
  const order = applySnapshot([], segs, 100, [seg(1, "a"), seg(2, "b")]);
  assert.deepEqual(order, ["100:1", "100:2"]);
  assert.equal(segs.get(lineKey(100, 2)).src, "b");
});

test("reconnecting to the same engine does not duplicate lines", () => {
  const segs = new Map();
  let order = applySnapshot([], segs, 100, [seg(1, "a"), seg(2, "b")]);
  order = applySnapshot(order, segs, 100, [seg(1, "a"), seg(2, "b"), seg(3, "c")]);
  assert.deepEqual(order, ["100:1", "100:2", "100:3"]);
});

test("a restarted engine keeps the old lines and adds its own after them", () => {
  const segs = new Map();
  let order = applySnapshot([], segs, 100, [seg(1, "a"), seg(2, "b")]);
  order = applySnapshot(order, segs, 200, []);
  assert.deepEqual(order, ["100:1", "100:2"]);
  order = applySnapshot(order, segs, 200, [seg(1, "new")]);
  assert.deepEqual(order, ["100:1", "100:2", "200:1"]);
  assert.equal(segs.get("100:1").src, "a");
  assert.equal(segs.get("200:1").src, "new");
});

// Meetings and mute: what the pill says, most important first.
const st = (o) => pillState({ engine: "ready", input: "listening", meeting: true, muted: false, ...o });

test("pill: engine problems win over everything", () => {
  assert.equal(st({ engine: "engine-down", muted: true }), "engine-down");
  assert.equal(st({ engine: "loading" }), "loading");
});

test("pill: before Start meeting it is not started, even with a live input", () => {
  assert.equal(st({ meeting: false }), "idle");
});

test("pill: muted wins over input state during a meeting", () => {
  assert.equal(st({ muted: true }), "muted");
  assert.equal(st({ muted: true, input: "no-input" }), "muted");
});

test("pill: listening and no-input during a meeting", () => {
  assert.equal(st({}), "listening");
  assert.equal(st({ input: "no-input" }), "no-input");
  assert.equal(st({ input: null }), "loading");   // meeting started, mic still opening
});

test("pill: muted label", () => {
  assert.equal(pillLabel("muted"), "Muted");
});
