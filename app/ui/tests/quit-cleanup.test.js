// Settings > Display > Free model memory when Cue quits: the real settings.js on a small stand-in
// for the page and the shell. All data is synthetic.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const SAVED = { theme: "system", script: "hant", profile: "flow", text_size: 34, show_english: true,
  scripture_panel: true, scripture_offline: false, scripture_notes: false, unload_on_quit: false, revision: 0 };

function element() {
  const classes = new Set();
  return {
    style: {}, dataset: {}, textContent: "", value: "", checked: false, hidden: false,
    classList: {
      toggle(c, on = !classes.has(c)) { if (on) classes.add(c); else classes.delete(c); },
      add: (c) => classes.add(c), remove: (c) => classes.delete(c), contains: (c) => classes.has(c),
    },
    setAttribute(name, value) { this[name] = String(value); },
    querySelectorAll: () => [],
  };
}

const settle = () => new Promise((r) => setImmediate(r));
let n = 0;

/** A fresh settings window. Saves wait in `calls` until the test answers them. */
async function open(saved = SAVED, getSettings = () => Promise.resolve({ ...saved })) {
  const els = new Map(), calls = [], events = {};
  const $ = (id) => { if (!els.has(id)) els.set(id, element()); return els.get(id); };
  globalThis.document = { getElementById: $, querySelectorAll: () => [], addEventListener() {},
    visibilityState: "visible", documentElement: { dataset: {} } };
  globalThis.location = { hash: "#display" };
  globalThis.window = { addEventListener() {}, __TAURI__: {
    core: { invoke: (cmd, args) => (cmd === "get_settings" ? getSettings(events)
      : cmd === "offline_scripture_status" ? Promise.reject("not-installed")
      : new Promise((resolve, reject) => calls.push({ cmd, args, resolve, reject }))) },
    event: { listen: (name, fn) => { events[name] = (payload) => fn({ payload }); } },
  } };
  const mod = await import(`../settings.js?window=${++n}`);
  await mod.ready;
  const box = $("unload"), status = $("unloadStatus");
  const click = () => { box.checked = !box.checked; box.onchange?.(); };
  return { $, box, status, calls, click, mod, changed: (s) => events["settings-changed"](s) };
}

test("the switch shows the saved value", async () => {
  assert.equal((await open()).box.checked, false);
  assert.equal((await open({ ...SAVED, unload_on_quit: true })).box.checked, true);
});

test("says Saved only after the shell confirms, and sends only its own key", async () => {
  const w = await open();
  w.click();
  assert.deepEqual(w.calls.map((c) => [c.cmd, c.args]), [["update_settings", { patch: { unload_on_quit: true } }]]);
  assert.match(w.status.textContent, /saving/i);
  assert.doesNotMatch(w.status.textContent, /saved/i);
  w.calls[0].resolve({ ...SAVED, unload_on_quit: true });
  await settle();
  assert.equal(w.box.checked, true);
  assert.match(w.status.textContent, /^Saved\./);
});

test("a failed save goes back to the saved value and says so", async () => {
  const w = await open();
  w.click();
  w.calls[0].reject("disk full");
  await settle();
  assert.equal(w.box.checked, false);
  assert.match(w.status.textContent, /could not save/i);
  assert.match(w.status.textContent, /disk full/);
  assert.match(w.status.textContent, /still off/i);
  assert.equal(w.status.classList.contains("err"), true);
  // and trying again works, without the old error
  w.click();
  w.calls[1].resolve({ ...SAVED, unload_on_quit: true });
  await settle();
  assert.equal(w.box.checked, true);
  assert.match(w.status.textContent, /^Saved\./);
  assert.equal(w.status.classList.contains("err"), false);
});

test("a second click while saving does not race the first", async () => {
  const w = await open();
  w.click();
  w.click();
  assert.equal(w.calls.length, 1);
  assert.equal(w.box.checked, true);
});

test("another window's change during a save does not flip the switch or get lost", async () => {
  const w = await open();
  w.click();
  w.changed({ ...SAVED, text_size: 50 });          // made before this save reached the shell
  assert.equal(w.box.checked, true);
  w.calls[0].reject("disk full");
  await settle();
  assert.equal(w.box.checked, false);
  assert.equal(w.mod.current().text_size, 50);
});

test("a late answer to another setting does not undo the switch", async () => {
  const w = await open();
  w.mod.patch({ text_size: 40 });
  w.click();
  assert.equal(w.calls.length, 1); // shared queue: the quit patch waits for the size answer
  w.changed({ ...SAVED, text_size: 40, unload_on_quit: true, revision: 2 });
  w.calls[0].resolve({ ...SAVED, text_size: 40, revision: 1 });
  await settle();
  assert.equal(w.mod.current().unload_on_quit, true);
  assert.deepEqual(w.calls[1].args.patch, { unload_on_quit: true });
  w.calls[1].resolve({ ...SAVED, text_size: 40, unload_on_quit: true, revision: 3 });
  await settle();
  assert.equal(w.box.checked, true);
  assert.equal(w.mod.current().text_size, 40);
});

test("an older settings event that arrives last is ignored", async () => {
  const w = await open();
  w.changed({ ...SAVED, unload_on_quit: true, text_size: 50, revision: 2 });
  w.changed({ ...SAVED, text_size: 50, revision: 1 });
  assert.equal(w.box.checked, true);
  w.changed({ ...SAVED, text_size: 50, revision: 3 });   // a newer one still counts
  assert.equal(w.box.checked, false);
});

test("a late answer to this switch does not undo another window's newer change to it", async () => {
  const w = await open();
  w.click();
  w.changed({ ...SAVED, unload_on_quit: true, revision: 1 });    // this save
  w.changed({ ...SAVED, unload_on_quit: false, revision: 2 });   // switched off elsewhere
  w.calls[0].resolve({ ...SAVED, unload_on_quit: true, revision: 1 });
  await settle();
  assert.equal(w.box.checked, false);
  assert.equal(w.mod.current().unload_on_quit, false);
  assert.match(w.status.textContent, /leave the model loaded/);
});

test("settings read at the start do not undo a change that arrived first", async () => {
  const w = await open(SAVED, (events) => {
    events["settings-changed"]({ ...SAVED, unload_on_quit: true, revision: 1 });
    return Promise.resolve({ ...SAVED, revision: 0 });
  });
  assert.equal(w.box.checked, true);
});

test("the Saved message promises an attempt, not a result", async () => {
  const w = await open();
  w.click();
  w.calls[0].resolve({ ...SAVED, unload_on_quit: true, revision: 1 });
  await settle();
  assert.match(w.status.textContent, /^Saved\. .*try/);
  assert.match(w.status.textContent, /translator is ready/);
  assert.doesNotMatch(w.status.textContent, /will free/);
});

test("a change made elsewhere replaces an old Saved message", async () => {
  const w = await open();
  w.click();
  w.calls[0].resolve({ ...SAVED, unload_on_quit: true });
  await settle();
  w.changed({ ...SAVED, unload_on_quit: false });
  assert.equal(w.box.checked, false);
  assert.equal(w.status.textContent, "");
});

test("nothing is sent when the saved settings could not be read", async () => {
  const w = await open(SAVED, () => Promise.reject("no shell"));
  w.click();
  assert.equal(w.calls.length, 0);
  assert.equal(w.box.checked, false);
  assert.match(w.status.textContent, /could not read/i);
});

test("the Display page explains the switch right after the model", () => {
  const html = readFileSync(new URL("../settings.html", import.meta.url), "utf8");
  const display = html.slice(html.indexOf('<section id="display"'), html.indexOf('<section id="glossary"'));
  const after = display.slice(display.indexOf('id="modelStatus"'));
  assert.match(after, /<b>Free model memory when Cue quits<\/b>/);
  assert.match(after, /type="checkbox" id="unload"/);
  assert.match(after, /id="unloadStatus" role="status"/);
  assert.match(after, /stays installed/);
  assert.match(after, /next use may take longer/);
  assert.match(after, /[Oo]ther apps/);
  assert.match(after, /[Bb]est effort/);
  assert.match(after, /only if the translator is ready/);
});
