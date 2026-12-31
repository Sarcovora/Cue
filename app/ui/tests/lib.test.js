import { test } from "node:test";
import assert from "node:assert/strict";
import { barHeight, smooth, pillLabel, dbToLevel, lineKey, applySnapshot, pillState, sortInputs, meterPos, ratingText, fmtDb, fmtDbfs, isQuiet, replayList, meterZone, meterGradient, sideFraction, originLabel, matchesSearch, sortRows, formToEntry, entryToForm, findDuplicate, importSummary, buttonsFor, reviewAction, groupLabel, foundText, undoCalls, rejectsOriginal } from "../lib.js";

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
  assert.equal(pillLabel("no-input"), "No input");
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

test("built-in inputs go last, otherwise in the order given", () => {
  const d = [{ name: "MacBook Pro Microphone", is_builtin: true }, { name: "Scarlett 2i2 USB", is_builtin: false },
    { name: "Zoom H6", is_builtin: false }];
  assert.deepEqual(sortInputs(d).map((x) => x.name), ["Scarlett 2i2 USB", "Zoom H6", "MacBook Pro Microphone"]);
  assert.equal(d[0].name, "MacBook Pro Microphone", "does not change the list it is given");
});

test("meter position: -60 dBFS at the left, 0 dBFS at the right", () => {
  assert.equal(meterPos(-60), 0); assert.equal(meterPos(-90), 0);
  assert.equal(meterPos(-30), 50); assert.equal(meterPos(0), 100); assert.equal(meterPos(3), 100);
});

test("rating text gives advice when poor", () => {
  assert.equal(ratingText("good"), "Good");
  assert.equal(ratingText("usable"), "Usable");
  assert.match(ratingText("poor"), /closer/);
  assert.match(ratingText("poor"), /sound desk/);
});

test("decibels are shown with a sign and no em-dash", () => {
  assert.equal(fmtDb(6), "+6.0 dB"); assert.equal(fmtDb(-3.5), "-3.5 dB"); assert.equal(fmtDb(0), "0.0 dB");
  assert.equal(fmtDbfs(-54), "-54 dBFS");
});

test("quiet after 20 s with nothing through the gate in a meeting", () => {
  assert.equal(isQuiet(0, 19_999), false);
  assert.equal(isQuiet(0, 20_000), true);
  const base = { engine: "ready", input: "listening", meeting: true, muted: false };
  assert.equal(pillState({ ...base, quiet: true }), "quiet");
  assert.equal(pillState({ ...base, quiet: false }), "listening");
  assert.equal(pillState({ ...base, muted: true, quiet: true }), "muted");
  assert.equal(pillState({ ...base, input: "no-input", quiet: true }), "no-input");
  assert.equal(pillState({ ...base, meeting: false, quiet: true }), "idle");
  assert.equal(pillLabel("quiet"), "No sound");
  assert.equal(pillLabel("no-input"), "No input");
});

test("a renderer added after the settings arrived is called with them at once", () => {
  // regression: the Audio page registered after get_settings answered and showed slider defaults
  const r = replayList();
  const early = [];
  r.add((v) => early.push(v));
  r.emit({ gain_db: 17 });
  const late = [];
  r.add((v) => late.push(v));
  assert.deepEqual(early, [{ gain_db: 17 }]);
  assert.deepEqual(late, [{ gain_db: 17 }]);
  r.emit({ gain_db: 3 });
  assert.deepEqual(late, [{ gain_db: 17 }, { gain_db: 3 }]);
});

test("a renderer added before anything arrived waits", () => {
  const r = replayList();
  const got = [];
  r.add((v) => got.push(v));
  assert.deepEqual(got, []);
});

test("meter zones: green below -18 dBFS, yellow to -6, red above", () => {
  assert.equal(meterZone(-40), "green");
  assert.equal(meterZone(-18.1), "green");
  assert.equal(meterZone(-18), "yellow");
  assert.equal(meterZone(-6.1), "yellow");
  assert.equal(meterZone(-6), "red");
  assert.equal(meterZone(0), "red");
});

test("meter gradient changes colour where the zones meet on the meter", () => {
  const g = meterGradient();
  assert.match(g, /^linear-gradient\(to right/);
  assert.ok(g.includes(` ${meterPos(-18)}%`), g);
  assert.ok(g.includes(` ${meterPos(-6)}%`), g);
});

test("dragging the scripture divider gives the panel's share of the window", () => {
  // window 1200 px wide; the divider dropped at x = 600 leaves the panel 600 px = half
  assert.equal(sideFraction(600, 1200), 0.5);
  assert.equal(sideFraction(900, 1200), 0.25);
  // kept between 25% and 70%, so neither column disappears
  assert.equal(sideFraction(1190, 1200), 0.25);
  assert.equal(sideFraction(10, 1200), 0.7);
  assert.equal(sideFraction(600, 0), 0.5);
});

// ---------------------------------------------------------------- glossary page
const row = (o) => ({ id: "x", en: ["x"], zh_hant: "", zh_hans_auto: "", note: "", origin: "built_in", updated: "",
  category: "term", always: false, case_sensitive: false, review: false, disabled: false, es: "", zh_hans: "", ...o });

test("glossary tags are plain words", () => {
  assert.equal(originLabel("built_in"), "Built in");
  assert.equal(originLabel("added"), "Added by you");
  assert.equal(originLabel("changed"), "Changed by you");
  assert.equal(originLabel("turned_off"), "Turned off");
  assert.equal(originLabel("weird"), "");
});

test("search matches English variants, either script and the note, loosely", () => {
  const r = row({ en: ["God's economy", "the divine economy"], zh_hant: "神的經綸", zh_hans_auto: "神的经纶", note: "not 經濟" });
  for (const q of ["", "DIVINE  economy", "divine-economy", "經綸", "经纶", "經濟"]) assert.ok(matchesSearch(r, q), q);
  assert.ok(!matchesSearch(r, "church"));
});

test("newest edits first, then the rest alphabetically", () => {
  const rows = [row({ id: "b", en: ["beta"] }), row({ id: "o", en: ["old"], updated: "2026-01-01" }),
                row({ id: "a", en: ["Alpha"] }), row({ id: "n", en: ["new"], updated: "2026-12-19" })];
  assert.deepEqual(sortRows(rows).map((r) => r.id), ["n", "o", "a", "b"]);
});

test("the form drops blank and repeated variants and trims everything", () => {
  const e = formToEntry({ english: " God's economy ", others: ["", "god's  economy", "the divine economy", "the divine economy "],
                          chinese: " 神的經綸 ", note: "  " }, null);
  assert.deepEqual(e.en, ["God's economy", "the divine economy"]);
  assert.equal(e.zh_hant, "神的經綸");
  assert.equal(e.note, "");
  assert.equal(e.id, undefined);
  assert.deepEqual([e.category, e.always, e.case_sensitive, e.review], ["term", false, false, false]);
});

test("changing a built-in term keeps its own hidden values", () => {
  const r = row({ id: "the-word", en: ["the Word"], zh_hant: "話", category: "truth", case_sensitive: true, always: true });
  const e = formToEntry({ ...entryToForm(r), chinese: "話語" }, r);
  assert.deepEqual([e.id, e.category, e.case_sensitive, e.always, e.zh_hant], ["the-word", "truth", true, true, "話語"]);
});

test("a row becomes a form and back", () => {
  const r = row({ en: ["a", "b", "c"], zh_hant: "甲", note: "n" });
  assert.deepEqual(entryToForm(r), { english: "a", others: ["b", "c"], chinese: "甲", note: "n" });
});

test("duplicates: active terms only, case and spacing ignored, not itself", () => {
  const rows = [row({ id: "off", en: ["vision"], origin: "turned_off" }), row({ id: "eco", en: ["God's economy"] })];
  assert.equal(findDuplicate(rows, "vision", ""), null);
  assert.equal(findDuplicate(rows, "god's  ECONOMY", "").id, "eco");
  assert.equal(findDuplicate(rows, "God's economy", "eco"), null);
  assert.equal(findDuplicate(rows, "  ", ""), null);
});

test("import summary in plain words", () => {
  const p = (n, b, d, s) => ({ new: Array(n).fill({}), base_changes: Array(b).fill({}), different: Array(d).fill({}), same: s });
  assert.equal(importSummary(p(9, 0, 3, 2)), "This file has 9 new terms and 3 that differ from yours. 2 are the same as yours.");
  assert.equal(importSummary(p(1, 0, 0, 0)), "This file has 1 new term.");
  assert.equal(importSummary(p(0, 2, 0, 1)), "This file has 2 changes to built-in terms. 1 is the same as yours.");
  assert.equal(importSummary(p(0, 0, 0, 4)), "This file has nothing new.");
});

test("buttons by where the term came from", () => {
  assert.deepEqual(buttonsFor("built_in"), ["save", "turn_off"]);
  assert.deepEqual(buttonsFor("changed"), ["save", "restore"]);
  assert.deepEqual(buttonsFor("turned_off"), ["turn_on"]);
  assert.deepEqual(buttonsFor("added"), ["save", "delete"]);
});

test("curly apostrophes typed on a Mac count as straight ones", () => {
  // regression: macOS turned "god's" into "god’s" and the duplicate went unnoticed
  const rows = [row({ id: "eco", en: ["God's economy"] })];
  assert.equal(findDuplicate(rows, "god’s economy", "").id, "eco");
  assert.deepEqual(formToEntry({ english: "Christ’s body", others: [], chinese: "基督的身體", note: "" }, null).en, ["Christ's body"]);
});

test("a case-sensitive term only clashes with the same capitals", () => {
  // regression: "the economy of God" was flagged against the book "The Economy of God"
  const rows = [row({ id: "book", en: ["The Economy of God"], case_sensitive: true })];
  assert.equal(findDuplicate(rows, "the economy of God", ""), null);
  assert.equal(findDuplicate(rows, "The  Economy of God", "").id, "book");
});

test("this meeting's terms are tagged, read-only, findable and listed first", () => {
  assert.equal(originLabel("this_meeting"), "This meeting");
  assert.deepEqual(buttonsFor("this_meeting"), []);
  const row = { en: ["royal priesthood"], zh_hant: "君尊的祭司體系", origin: "this_meeting" };
  assert.ok(matchesSearch(row, "this meeting"));
  const other = { en: ["a church"], zh_hant: "召會", origin: "built_in", updated: "2026-12-19" };
  assert.deepEqual(sortRows([other, row]).map((r) => r.origin), ["this_meeting", "built_in"]);
});

test("review keys: one letter per action, nothing while typing", () => {
  const k = (key, o = {}) => reviewAction(key, { editing: false, meta: false, ...o });
  assert.deepEqual(["g", "B", "e", "s", "u", "w", "ArrowLeft", "ArrowRight"].map((x) => k(x)),
    ["good", "bad", "edit", "skip", "undo", "where", "prev", "next"]);
  assert.equal(k("z", { meta: true }), "undo");
  assert.equal(k("x"), null);
  assert.equal(k("g", { meta: true }), null);          // Cmd+G is not "good"
  assert.equal(k("g", { editing: true }), null);
  assert.equal(k("z", { editing: true, meta: true }), null);
  assert.equal(k("Escape", { editing: true }), "cancel");
});

test("review card labels", () => {
  assert.equal(groupLabel("likely"), "Likely right");
  assert.equal(groupLabel("possible"), "Possible");
  assert.equal(groupLabel("doubtful"), "Doubtful");
  assert.equal(groupLabel(""), "");
  assert.equal(foundText([9, 10]), "Found in 9 of 10 chapters");
  assert.equal(foundText(null), "");
});

test("undo takes back exactly the last decision", () => {
  assert.deepEqual(undoCalls({ kind: "good", id: "lamp-oil" }),
    [{ method: "DELETE", path: "/api/context/glossary/lamp-oil", body: undefined }]);
  assert.deepEqual(undoCalls({ kind: "edit", id: "a b/c" }),
    [{ method: "DELETE", path: "/api/context/glossary/a%20b%2Fc", body: undefined }]);
  assert.deepEqual(undoCalls({ kind: "bad", en: "x y", zh: "甲" }),
    [{ method: "POST", path: "/api/review/unreject", body: { en: "x y", zh: "甲" } }]);
  // an edit that changed the English also turned the original down: undo takes back both
  assert.deepEqual(undoCalls({ kind: "edit", id: "n", rejected: { en: "old", zh: "甲" } }),
    [{ method: "DELETE", path: "/api/context/glossary/n", body: undefined },
     { method: "POST", path: "/api/review/unreject", body: { en: "old", zh: "甲" } }]);
});

test("an edit that changes the English turns the original pair down", () => {
  const item = { en: "Lamp-stand oil", zh: "甲" };
  assert.equal(rejectsOriginal(item, "lampstand oil"), true);
  assert.equal(rejectsOriginal(item, "lamp stand  OIL"), false);   // same English, spacing aside
});

test("keys do nothing while a Chinese input method is composing", () => {
  assert.equal(reviewAction("Enter", { editing: true, composing: true }), null);
  assert.equal(reviewAction("Escape", { editing: true, composing: true }), null);
  assert.equal(reviewAction("g", { composing: true }), null);
});

test("translation model buttons: current one lit, missing one explains itself, all locked while loading", async () => {
  const { modelButtons } = await import("../lib.js");
  const s = { model: "a", choices: [{ id: "a", name: "Fast", installed: true }, { id: "b", name: "Large", pull: "base", installed: false }] };
  const [a, b] = modelButtons(s, "");
  assert.deepEqual([a.on, a.disabled, b.on, b.disabled], [true, false, false, true]);
  assert.match(b.title, /ollama pull base/);
  s.choices[1].installed = true;
  assert.deepEqual(modelButtons(s, "b").map((x) => [x.label, x.disabled]), [["Fast", true], ["Large…", true]]);
});

test("preloaded scripture pages wait outside the panel, not only hidden", async () => {
  const { readFile } = await import("node:fs/promises");
  const css = await readFile(new URL("../main.css", import.meta.url), "utf8");
  const rule = (sel) => css.split("\n").find((l) => l.startsWith(sel + " {")) || "";
  assert.match(rule("#frames iframe"), /left: -200%/);
  assert.match(rule("#frames iframe.shown"), /left: 0;/);
  assert.match(css, /#frames \{[^}]*overflow: hidden/);
});
