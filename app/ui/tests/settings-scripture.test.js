// The settings window's own scripts, run against a fake page: the offline switches, and the Review
// page, which also shows the publisher's verse pages.
import { test, beforeEach, afterEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { El, install, tick } from "./fake-dom.js";

const markup = readFileSync(new URL("../settings.html", import.meta.url), "utf8");

const VERSE = "https://www.recoveryversion.com.tw/verse/45/8?verse=2";
const defaults = { script: "hant", text_size: 34, show_english: true, scripture_panel: true, theme: "system",
  profile: "flow", scripture_offline: false, scripture_notes: false, gain_db: 3, gate_db: -60, input_device: "",
  sound_cues: true };
let settings = defaults;
const missing = () => { throw "not-installed"; };
let status = missing;
const saves = (patch) => (settings = { ...settings, ...patch });
let update = saves;
const w = install({
  get_settings: () => settings,
  engine_info: () => ({ port: 1, token: "t" }),
  offline_scripture_status: () => status(),
  update_settings: ({ patch }) => update(patch),
  calibrate_noise: () => -70,
  calibrate_speech: () => ({ noise_db: -70, speech_db: -30, margin_db: 40, gain_db: 10, gate_db: -54, rating: "good", taken_at: 1 }),
}, { hash: "#review" });
const $ = (id) => w.doc.getElementById(id);
$("rWhere").append(new El("span", w.doc));     // the button's words, which the page rewrites
globalThis.fetch = async (url) => ({ ok: true, json: async () =>
  url.includes("/sources") ? { sources: [{ id: "s", label: "S", left: 1 }] }
  : url.includes("/queue") ? { items: [{ en: "x", zh: "甲", hans: "甲", group: "likely", found: null, source: "s",
      refs: [{ url: VERSE, label: "Romans 8:2" }] }] }
  : { entries: [] } });
await import("../settings-review.js");
await import("../settings-audio.js");
for (let i = 0; i < 10; i++) await tick();

const change = async (patch) => { settings = { ...settings, ...patch }; w.emit("settings-changed", settings); await tick(); };

beforeEach(async () => {
  status = missing;
  settings = defaults;
  await change({});
  if ($("rSide").hidden === false) $("rWhere").onclick();
});

async function openPublisher() {
  $("rWhere").onclick();
  await tick();
  assert.equal($("rFrame").src, VERSE);
  assert.equal($("rSide").hidden, false);
}

test("review, online: the publisher's page opens as before", openPublisher);

test("Review rechecks a hidden page after a missed offline save", async () => {
  await change({ revision: 1 });
  await openPublisher();
  $("rWhere").onclick();
  saves({ scripture_offline: true, revision: 2 });
  $("rWhere").onclick();
  await tick();
  assert.equal($("rFrame").src, "about:blank");
  assert.equal($("rSide").hidden, true);
  assert.equal($("offline").checked, true);
});

test("review: turning offline on unloads the publisher's page and keeps it from opening", async () => {
  await openPublisher();
  await change({ scripture_offline: true });
  assert.equal($("rFrame").src, "about:blank");
  assert.equal($("rSide").hidden, true);
  assert.equal($("rWhere").disabled, true);
  $("rWhere").onclick();                        // as the W key does, whatever the button says
  $("rWhere").onclick();
  $("rWhere").onclick();
  assert.equal($("rFrame").src, "about:blank");
  await change({ scripture_offline: false });
  assert.equal($("rWhere").disabled, false);
  assert.equal($("rFrame").src, "about:blank"); // back online, it still waits to be asked
  $("rWhere").onclick();
  await tick();
  assert.equal($("rFrame").src, VERSE);
});

test("the two switches change only their own setting; notes need offline scripture", async () => {
  assert.equal($("offline").checked, false);
  assert.equal($("offlineNotes").disabled, true);
  $("offline").checked = true;
  $("offline").onchange();
  await tick();
  assert.deepEqual(w.calls.filter((c) => c.cmd === "update_settings").at(-1).args, { patch: { scripture_offline: true } });
  assert.equal($("offlineNotes").disabled, false);
  assert.equal($("offlineNotes").checked, false);
  $("offlineNotes").checked = true;
  $("offlineNotes").onchange();
  await tick();
  assert.deepEqual(w.calls.filter((c) => c.cmd === "update_settings").at(-1).args, { patch: { scripture_notes: true } });
});

test("Settings says whether the offline copy is there", async () => {
  await change({ scripture_offline: false });
  await tick();
  assert.match($("offlineStatus").textContent, /not installed/i);
  status = () => ({ verses: 31000, notes: 12 });
  await change({ scripture_offline: true });
  await tick();
  assert.match($("offlineStatus").textContent, /31,000 verses/);
});

// ---------------------------------------------------------------- saves that fail, answers out of order
const patches = () => w.calls.filter((c) => c.cmd === "update_settings").map((c) => c.args.patch);
const settle = async () => { for (let i = 0; i < 5; i++) await tick(); };
/** Saves that wait until the test answers them. */
let waiting = [];
function heldSaves() {
  const held = waiting = [];
  update = (patch) => new Promise((resolve, reject) => held.push({ patch, resolve, reject }));
  return held;
}
afterEach(async () => {                         // one test's trouble stays its own
  update = saves; w.doc.activeElement = null;
  for (const h of waiting) h.reject("left over");   // a save never answered would block all later ones
  waiting = [];
  await settle();
  $("problemOk").onclick();
});
const flip = (id, on) => { $(id).checked = on; $(id).onchange(); };

test("Footnote style follows both switches and restores the last saved choice", async () => {
  const style = $("scriptureNoteStyle");
  assert.equal(style.value, "tooltip");
  assert.match(markup, /Show footnotes/);
  assert.match(markup, /<label for="scriptureNoteStyle">Footnote style<\/label>/);
  await change({ scripture_notes: true });
  assert.equal(style.disabled, true);
  await change({ scripture_offline: true, scripture_notes: false });
  assert.equal(style.disabled, true);
  const before = patches().length;
  style.value = "inline";
  style.onchange();
  await settle();
  assert.equal(patches().length, before);
  flip("offlineNotes", true);
  await settle();
  assert.equal(style.disabled, false);
  assert.equal(style.value, "tooltip");
  style.value = "inline";
  style.onchange();
  await settle();
  assert.deepEqual(patches().at(-1), { scripture_note_style: "inline" });
  flip("offlineNotes", false);
  await settle();
  assert.equal(style.disabled, true);
  flip("offlineNotes", true);
  await settle();
  assert.equal(style.value, "inline");
  const held = heldSaves();
  style.value = "tooltip";
  style.onchange();
  await change({ show_english: false });
  assert.equal(style.value, "tooltip");
  assert.deepEqual(held[0].patch, { scripture_note_style: "tooltip" });
  held[0].reject("disk full");
  await settle();
  assert.equal(style.value, "inline");
  assert.equal($("settingsProblem").hidden, false);
  await change({ settings_damaged: true });
  assert.equal(style.disabled, true);
  assert.equal($("scriptureSize").disabled, true);
});

test("Offline scripture size previews independently and rolls back failed changes", async () => {
  const slider = $("scriptureSize");
  assert.equal(slider.disabled, true);
  await change({ scripture_offline: true });
  assert.equal(slider.disabled, false);
  assert.equal(+slider.value, 26);
  assert.equal($("scriptureSizeVal").textContent, "26 px");
  assert.equal($("scriptureSample").style.fontSize, "26px");
  const tag = markup.match(/<input [^>]*id="scriptureSize"[^>]*>/)?.[0] ?? "";
  assert.match(tag, /min="16"/);
  assert.match(tag, /max="80"/);
  const before = patches().length;
  slider.value = "80";
  slider.oninput();
  assert.equal($("scriptureSizeVal").textContent, "80 px");
  assert.equal($("scriptureSample").style.fontSize, "80px");
  assert.equal($("sample").style.fontSize, "34px");
  assert.equal(patches().length, before);
  slider.onchange();
  await settle();
  assert.deepEqual(patches().at(-1), { scripture_size: 80 });
  update = () => { throw "disk full"; };
  slider.value = "16";
  slider.oninput();
  slider.onchange();
  await settle();
  assert.equal(+slider.value, 80);
  assert.equal($("scriptureSizeVal").textContent, "80 px");
  assert.equal($("scriptureSample").style.fontSize, "80px");
  assert.equal($("settingsProblem").hidden, false);
});

test("Display text size reaches 128 px", async () => {
  assert.match(markup.match(/<input [^>]*id="size"[^>]*>/)?.[0] ?? "", /max="128"/);
  $("size").value = "128";
  $("size").oninput();
  assert.equal($("sample").style.fontSize, "128px");
  $("size").onchange();
  await settle();
  assert.deepEqual(patches().at(-1), { text_size: 128 });
});

test("a failed save puts every switch back to what is saved, and says so", async () => {
  await change({ scripture_offline: true, scripture_notes: false, show_english: true, scripture_panel: true });
  update = () => { throw "disk full"; };
  for (const [id, saved] of [["offline", true], ["offlineNotes", false], ["english", true], ["panel", true]]) {
    flip(id, !saved);
    await settle();
    assert.equal($(id).checked, saved, id);
  }
  assert.equal($("settingsProblem").hidden, false);
  assert.match($("problemText").textContent, /not saved/i);
  assert.equal($("rWhere").disabled, true);     // offline is still what is saved
  update = saves;
  flip("english", false);
  await settle();
  assert.equal($("english").checked, false);
  assert.equal($("settingsProblem").hidden, false);   // the other three are still not saved
  flip("offline", true);
  flip("offlineNotes", false);
  flip("panel", true);
  await settle();
  assert.equal($("settingsProblem").hidden, true);
});

test("offline switch and Review follow only confirmed settings while saving", async () => {
  const held = heldSaves();
  const box = $("offline"), note = $("offlinePending");
  flip("english", false);                       // the source change starts queued
  flip("offline", true);
  assert.equal(box.checked, false);
  assert.equal(box.disabled, true);
  assert.match(note.textContent, /saving.*publisher/i);
  assert.equal($("offlineNotes").disabled, true);
  await openPublisher();
  held[0].resolve(saves(held[0].patch));
  await settle();
  assert.equal(box.checked, false);
  assert.equal(box.disabled, true);
  assert.equal($("rFrame").src, VERSE);
  held[1].resolve(saves(held[1].patch));
  await settle();
  assert.equal(box.checked, true);
  assert.equal(box.disabled, false);
  assert.equal(note.textContent, "");
  assert.equal($("rFrame").src, "about:blank");

  flip("offline", false);
  await change({ show_english: true });
  assert.equal(box.checked, true);
  assert.equal(box.disabled, true);
  assert.match(note.textContent, /saving.*offline/i);
  $("rWhere").onclick();
  assert.equal($("rFrame").src, "about:blank");
  held[2].reject("disk full");
  await settle();
  assert.equal(box.checked, true);
  assert.equal(box.disabled, false);
  assert.equal(note.textContent, "");
  assert.equal($("rWhere").disabled, true);
  assert.equal($("settingsProblem").hidden, false);
});

test("quick changes are saved one after another, and the last one wins", async () => {
  await change({ show_english: false });
  const held = heldSaves(), before = patches().length;
  flip("english", true);
  flip("english", false);
  flip("english", true);
  await settle();
  assert.equal(patches().length, before + 1);   // two at once could be saved in either order
  held[0].resolve(saves(held[0].patch));
  await settle();
  assert.equal(patches().at(-1).show_english, true);
  assert.equal($("english").checked, true);
  held[1].reject("disk full");                  // the first one was saved: that is what stays
  await settle();
  assert.equal($("english").checked, true);
  flip("english", false);
  await settle();
  held[2].reject("disk full");
  await settle();
  assert.equal($("english").checked, true);
  update = saves;
});

test("an old answer never replaces newer settings", async () => {
  const held = heldSaves();
  await change({ scripture_offline: false, revision: 10 });
  await openPublisher();
  flip("english", true);
  await settle();
  await change({ scripture_offline: true, revision: 12 });   // another change was saved after this one
  held[0].resolve({ ...settings, scripture_offline: false, revision: 11 });
  await settle();
  assert.equal($("offline").checked, true);
  assert.equal($("rWhere").disabled, true);
  w.emit("settings-changed", { ...settings, scripture_offline: false, revision: 11 });
  await settle();
  assert.equal($("rWhere").disabled, true);
  $("rWhere").onclick();
  assert.equal($("rFrame").src, "about:blank");
  update = saves;
});

test("a slow look at the offline copy does not replace a newer one", async () => {
  let slow;
  await change({ scripture_offline: true, revision: 13 });
  status = () => new Promise((r) => { slow = r; });
  await change({ scripture_offline: false, revision: 14 });
  status = () => { throw "invalid-database"; };
  await change({ scripture_offline: true, revision: 15 });
  await settle();
  slow({ verses: 31000, notes: 12 });
  await settle();
  assert.match($("offlineStatus").textContent, /damaged/i);
});

test("calibration says it was saved only when it was", async () => {
  await $("calNoise").onclick();
  await $("calSpeech").onclick();
  update = () => { throw "disk full"; };
  await $("calUse").onclick();
  assert.doesNotMatch($("calStatus").textContent, /^Saved/);
  assert.equal($("calResult").hidden, false);   // the measurement is still there to use
  update = saves;
  await $("calUse").onclick();
  assert.equal($("calStatus").textContent, "Saved.");
  assert.equal($("calResult").hidden, true);
});

test("a slider goes back when its save fails, even while it is being used", async () => {
  await change({ gain_db: 3 });
  const saved = 3;
  w.doc.activeElement = $("gain");
  update = () => { throw "disk full"; };
  $("gain").value = saved + 5;
  $("gain").oninput();
  await settle();
  assert.equal(+$("gain").value, saved);
  assert.equal($("settingsProblem").hidden, false);
  $("problemOk").onclick();                     // seen
  assert.equal($("settingsProblem").hidden, true);
  w.doc.activeElement = null;
  update = saves;
});

test("a queued change that is saved does not hide the failed one before it", async () => {
  await change({ scripture_offline: false, show_english: true });
  $("problemOk").onclick();                     // nothing left over from the tests above
  const held = heldSaves();
  flip("offline", true);
  flip("english", false);                       // waits behind the first
  await settle();
  held[0].reject("disk full");
  await settle();
  held[1].resolve(saves(held[1].patch));
  await settle();
  assert.deepEqual(held.map((h) => h.patch), [{ scripture_offline: true }, { show_english: false }]);
  assert.equal($("offline").checked, false);    // not saved: back
  assert.equal($("english").checked, false);    // saved: stays
  assert.equal($("settingsProblem").hidden, false);
  assert.match($("problemText").textContent, /not saved/i);
  assert.doesNotMatch($("problemText").textContent, /last change/i);   // the last one was saved

  flip("offline", true);                        // tried again
  await settle();
  assert.equal($("settingsProblem").hidden, false);   // not before it is saved
  held[2].resolve(saves(held[2].patch));
  await settle();
  assert.equal($("offline").checked, true);
  assert.equal($("settingsProblem").hidden, true);
});

const options = () => $("input").children.map((o) => o.value);

test("the input picker shows the device being saved, and goes back when that fails", async () => {
  await change({ input_device: "Desk A", show_english: true });
  assert.equal($("input").value, "Desk A");
  const held = heldSaves();
  assert.equal(w.doc.activeElement, null);      // the picker is closed and does not have the focus
  $("input").value = "Desk B";
  $("input").onchange();
  await settle();
  assert.equal($("input").value, "Desk B");
  assert.ok(options().includes("Desk B"));      // a real picker is blank without the option
  await change({ show_english: false });        // news about another control
  assert.equal($("input").value, "Desk B");
  held[0].reject("disk full");
  await settle();
  assert.equal($("input").value, "Desk A");
  assert.ok(options().includes("Desk A"));
  assert.equal($("settingsProblem").hidden, false);
  $("problemOk").onclick();
});

test("the input picker keeps a newer choice when an older one fails, and a saved one stays", async () => {
  await change({ input_device: "Desk A", show_english: true });
  const held = heldSaves();
  for (const name of ["Desk B", "Desk C"]) { $("input").value = name; $("input").onchange(); }
  flip("english", false);                       // another control, saved together with Desk C
  await settle();
  assert.equal($("input").value, "Desk C");
  held[0].reject("disk full");
  await settle();
  assert.equal($("input").value, "Desk C");
  assert.equal($("english").checked, false);
  assert.deepEqual(held[1].patch, { input_device: "Desk C", show_english: false });
  held[1].resolve(saves(held[1].patch));
  await settle();
  assert.equal($("input").value, "Desk C");
  assert.equal($("settingsProblem").hidden, true);    // the device was saved after all
});

test("the button rows show the choice being saved, and each goes back alone when it fails", async () => {
  const ROWS = { theme: ["system", "light", "dark"], script: ["hant", "hans"], profile: ["flow", "balanced"] };
  for (const [id, values] of Object.entries(ROWS)) {
    const buttons = values.map((v) => { const b = new El("button", w.doc); b.dataset.v = v; return b; });
    $(id).querySelectorAll = () => buttons;     // the fake page has no buttons of its own
  }
  const lit = (id) => $(id).querySelectorAll("button").filter((b) => b.classList.contains("on")).map((b) => b.dataset.v);
  const press = (id, v) => $(id).onclick({ target: $(id).querySelectorAll("button").find((b) => b.dataset.v === v) });
  await change({ theme: "system", script: "hant", profile: "flow" });
  const held = heldSaves();
  press("theme", "dark");
  press("script", "hans");
  await settle();
  assert.deepEqual([lit("theme"), lit("script"), lit("profile")], [["dark"], ["hans"], ["flow"]]);
  held[0].reject("disk full");
  await settle();
  assert.deepEqual([lit("theme"), lit("script")], [["system"], ["hans"]]);
  assert.equal(w.doc.documentElement.dataset.theme, undefined);   // the page's colours too
  held[1].resolve(saves(held[1].patch));
  await settle();
  assert.deepEqual([lit("theme"), lit("script")], [["system"], ["hans"]]);
  press("profile", "balanced");
  await settle();
  assert.deepEqual(lit("profile"), ["balanced"]);
  held[2].reject("disk full");
  await settle();
  assert.deepEqual([lit("theme"), lit("script"), lit("profile")], [["system"], ["hans"], ["flow"]]);
  $("problemOk").onclick();
});

test("damaged settings: no publisher page, no look at the offline copy, and a way back", async () => {
  await change({ scripture_offline: false, settings_damaged: false, revision: 20 });
  $("rWhere").onclick();
  await tick();
  assert.equal($("rFrame").src, VERSE);
  const looks = () => w.calls.filter((c) => c.cmd === "offline_scripture_status").length;
  const before = looks();
  await change({ settings_damaged: true, revision: 21 });
  assert.equal($("rFrame").src, "about:blank");
  assert.equal($("rWhere").disabled, true);
  assert.doesNotMatch($("rWhere").title, /offline scripture is on/);   // it is not
  assert.equal(looks(), before);
  assert.equal($("offline").disabled, true);
  assert.equal($("offlineNotes").disabled, true);
  assert.equal($("settingsProblem").hidden, false);
  assert.match($("problemText").textContent, /could not read/i);
  assert.equal($("problemRecover").hidden, false);

  assert.doesNotMatch($("problemText").textContent, /was not saved/i);
  update = () => { throw "disk full"; };        // the choice itself cannot be saved: say so, stay closed
  $("recoverOnline").onclick();
  await settle();
  assert.match($("problemText").textContent, /was not saved/i);
  assert.equal($("problemRecover").hidden, false);
  assert.equal($("rWhere").disabled, true);

  update = (patch) => saves({ ...patch, settings_damaged: false, revision: 22 });
  $("recoverOffline").onclick();
  await settle();
  assert.deepEqual(patches().at(-1), { scripture_offline: true });
  assert.equal($("settingsProblem").hidden, true);
  assert.equal($("offline").checked, true);
  assert.equal($("offline").disabled, false);

  await change({ scripture_offline: false, settings_damaged: true, revision: 23 });
  update = (patch) => saves({ ...patch, settings_damaged: false, revision: 24 });
  $("recoverOnline").onclick();
  await settle();
  assert.deepEqual(patches().at(-1), { scripture_offline: false });
  assert.equal($("rWhere").disabled, false);
});

test("settings that cannot be loaded: nothing is claimed, and Try again works", async (t) => {
  const { window, document, location, WebSocket, fetch, setInterval } = globalThis;
  t.after(() => Object.assign(globalThis, { window, document, location, WebSocket, fetch, setInterval }));
  let answer = () => { throw "no answer"; };
  const w2 = install({ get_settings: () => answer(), offline_scripture_status: () => ({ verses: 1, notes: 1 }),
    update_settings: () => { throw "no answer"; } }, { hash: "#display" });
  const $2 = (id) => w2.doc.getElementById(id);
  await import("../settings.js?run=rejected");
  await settle();
  assert.equal($2("settingsProblem").hidden, false);
  assert.match($2("problemText").textContent, /could not be loaded/i);
  assert.equal($2("problemRecover").hidden, true);     // the file may be fine: nothing to start over
  for (const id of ["english", "panel", "offline", "offlineNotes"]) assert.equal($2(id).disabled, true, id);
  $2("panel").checked = true;                          // a click already on its way
  $2("panel").onchange();
  await settle();
  assert.equal($2("panel").checked, false);
  assert.ok(!w2.calls.some((c) => c.cmd === "offline_scripture_status"));

  answer = () => ({ ...settings, scripture_panel: true, scripture_offline: true });
  $2("problemRetry").onclick();
  await settle();
  assert.equal($2("settingsProblem").hidden, true);
  assert.equal($2("offline").checked, true);
  assert.equal($2("offline").disabled, false);
});
