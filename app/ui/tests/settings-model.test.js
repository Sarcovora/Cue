import test from "node:test";
import assert from "node:assert/strict";
import { install, tick } from "./fake-dom.js";

test("retrying the active model after a failed preference save does not reload it", async () => {
  let live = "standard", posts = 0, delayRead = false, release;
  const writes = [];
  const saved = { translation_model: live, scripture_offline: true, unload_on_quit: true, revision: 1 };
  const w = install({
    get_settings: () => saved,
    engine_info: () => ({ port: 1, token: "test" }),
    offline_scripture_status: () => ({ verses: 2, notes: 0 }),
    update_settings: ({ patch }) => {
      writes.push(patch);
      if (writes.length === 1) throw "disk full";
      return { ...saved, ...patch, revision: 2 };
    },
  }, { hash: "#display" });
  globalThis.fetch = async (url, req) => {
    if (!url.endsWith("/api/model")) return { ok: true, json: async () => ({ entries: [] }) };
    if (req.method === "POST") { posts++; live = JSON.parse(req.body).model; }
    const model = live;
    if (delayRead && req.method === "GET") await new Promise(resolve => { release = resolve; });
    return { ok: true, json: async () => ({ model,
      choices: ["standard", "fast"].map(id => ({ id, name: id, installed: true })) }) };
  };
  await import("../settings-model.js");
  await tick();
  const $ = id => w.doc.getElementById(id);
  const fast = () => $("model").children.find(b => b.dataset.v === "fast");
  const click = () => $("model").onclick({ target: fast() });
  delayRead = true;
  w.doc.listeners.visibilitychange.forEach(fn => fn());
  await tick();
  await click();
  delayRead = false;
  release(); // an older model list must not erase the live choice or its retry
  await tick();
  assert.equal(fast().classList.contains("on"), true);
  assert.equal(fast().disabled, false);
  assert.match($("modelStatus").textContent, /not saved.*again/i);
  assert.equal($("settingsProblem").hidden, false);
  w.doc.listeners.visibilitychange.forEach(fn => fn());
  await tick();
  assert.match($("modelStatus").textContent, /not saved.*again/i);
  await click();
  await click(); // once saved, the active model is a no-op again
  assert.equal(posts, 1);
  assert.deepEqual(writes, [{ translation_model: "fast" }, { translation_model: "fast" }]);
  assert.equal($("settingsProblem").hidden, true);
  assert.doesNotMatch($("modelStatus").textContent, /not saved/i);
  assert.equal($("offline").checked, true);
  assert.equal($("unload").checked, true);
});
