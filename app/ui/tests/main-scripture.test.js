// The main window's own script, run against a fake page: which mode may touch the publisher's site.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { install, tick } from "./fake-dom.js";

const SITE = "https://www.recoveryversion.com.tw";
const DEFAULTS = { script: "hant", text_size: 34, show_english: true, scripture_panel: true, side_width: 0.5,
  theme: "system", profile: "flow", scripture_offline: false, scripture_notes: false };
const cite = (ref, book, ch, v, near = []) => ({ type: "scripture", ref, id: 1, near,
  url: `${SITE}/verse/${book}/${ch}${v ? `?verse=${v}` : ""}`, zh: { text: `書 ${ch}:${v}`, hans: `书 ${ch}:${v}` } });
const romans = cite("Romans 8:2", 45, 8, 2, [`${SITE}/verse/45/7`, `${SITE}/verse/45/9`]);

let run = 0;
async function open(settings, { chapters = {}, getSettings, update } = {}) {
  const w = install({
    update_settings: ({ patch }) => (update ? update(patch) : { ...DEFAULTS, ...settings, ...patch }),
    get_settings: getSettings || (() => ({ ...DEFAULTS, ...settings })),
    engine_info: () => ({ port: 1, token: "t" }),
    offline_chapter: ({ book, chapter }) => {
      const c = chapters[`${book}/${chapter}`];
      if (!c) throw "missing-chapter";
      return { book, chapter, verses: c.map((text, i) => ({ verse: i + 1, text, notes: ["註解甲"] })) };
    },
  });
  await import(`../main.js?run=${++run}`);
  await tick(); await tick();
  const $ = (id) => w.doc.getElementById(id);
  return { ...w, $, preconnects: () => w.doc.head.children.filter((e) => e.rel === "preconnect") };
}
const chapters = { "45/8": ["測試甲", "測試乙", "測試丙"] };

test("WebKit preloads stay left of the panel; offline verses keep their scroll origin", () => {
  const css = readFileSync(new URL("../main.css", import.meta.url), "utf8");
  const frames = css.match(/^#frames iframe\s*\{[^}]*\}/gm);
  assert.equal(frames.length, 1);
  assert.match(frames[0], /left:\s*-200%/);
  assert.match(css, /#frames iframe\.shown\s*\{[^}]*left:\s*0;[^}]*visibility:\s*visible/);
  assert.match(css, /#offline\s*\{[^}]*position:\s*relative;[^}]*overflow-y:\s*auto/);
});

test("the page itself names no publisher address that loads before the settings are known", () => {
  const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
  assert.doesNotMatch(html, /(href|src)="https?:/);
});

test("online, the default: the publisher's pages load and are preloaded as before", async () => {
  const w = await open({});
  assert.deepEqual(w.preconnects().map((l) => l.href), [SITE]);
  w.feed(romans);
  await tick();
  assert.deepEqual(w.doc.frames().map((f) => f.src), [romans.url, ...romans.near]);
  assert.ok(w.doc.frames()[0].classList.contains("shown"));
  w.feed({ type: "scripture_preload", urls: [`${SITE}/verse/43/3`] });
  await tick();
  assert.equal(w.doc.frames().length, 4);
  assert.equal(w.$("frames").style.display, "block");
  assert.equal(w.$("curRef").firstChild.href, romans.url);
  assert.ok(!w.calls.some((c) => c.cmd === "offline_chapter"));
});

const fire = (frame, type) => (frame.listeners[type] || []).forEach(listener => listener());

test("Reload page remains available after load and checks settings before replacing the selected frame", async () => {
  let read = () => DEFAULTS, answer;
  const w = await open({}, { chapters, getSettings: () => read() });
  const reload = w.$("reloadPage");
  assert.equal(reload.hidden, true);
  w.feed(romans); await tick();
  const [first, ...neighbors] = w.doc.frames();
  assert.equal(reload.hidden, false);
  fire(first, "load"); // even a cross-origin error page can fire load
  assert.equal(reload.hidden, false);
  read = () => new Promise(resolve => { answer = resolve; });
  reload.onclick(); await tick();
  assert.deepEqual(w.$("frames").withClass("shown"), [first]);
  assert.equal(w.doc.frames().length, 3);
  answer(DEFAULTS); await tick();
  assert.equal(first.isConnected, false);
  assert.deepEqual(w.$("frames").children.map(f => f.src), [...romans.near, romans.url]);
  assert.ok(neighbors.every(f => f.isConnected));
  assert.deepEqual(w.$("frames").withClass("shown"), [w.doc.frames()[3]]);
  read = () => ({ ...DEFAULTS, scripture_offline: true });
  reload.onclick(); await tick();
  assert.equal(w.doc.frames().length, 4);
  assert.equal(reload.hidden, true);
  assert.match(w.$("offline").textContent, /測試乙/);
  const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
  assert.match(html, /<button[^>]*id="reloadPage"[^>]*hidden[^>]*>Reload page<\/button>/);
});

test("pending reload cannot restore an old selection or leave its link during navigation", async () => {
  let read = () => DEFAULTS;
  const w = await open({}, { getSettings: () => read() });
  w.feed(cite("Romans 8:2", 45, 8, 2)); await tick();
  const held = [];
  read = () => new Promise(resolve => held.push(resolve));
  w.$("reloadPage").onclick();
  const next = cite("Romans 8:3", 45, 8, 3);
  w.feed(next);
  assert.notEqual(w.$("curRef").firstChild?.href, romans.url);
  held[1](DEFAULTS); await tick();
  held[0](DEFAULTS); await tick();
  assert.deepEqual(w.doc.frames().map(f => f.src), [romans.url, next.url]);
  assert.equal(w.$("curRef").firstChild.href, next.url);
  read = () => null;
  w.$("reloadPage").onclick(); await tick();
  assert.equal(w.$("reloadPage").hidden, true);
  assert.equal(w.$("frames").children.length, 0);
  assert.equal(w.doc.frames().length, 2);
});

test("publisher error never leaves the old verse under a new label; retry checks settings", async () => {
  let saved = { ...DEFAULTS, revision: 1 };
  const w = await open({}, { chapters, getSettings: () => saved });
  w.feed(cite("Romans 8:2", 45, 8, 2)); await tick();
  fire(w.doc.frames()[0], "load");
  const next = cite("Romans 8:3", 45, 8, 3);
  w.feed(next); await tick();
  const target = w.doc.frames().at(-1);
  assert.equal(target.src, next.url);
  assert.equal(w.$("curRef").firstChild.href, next.url);
  fire(target, "error");
  assert.equal(w.$("frames").withClass("shown").length, 0);
  const retry = w.$("frames").firstChild;
  assert.match(retry.textContent, /try again/i);
  saved = { ...saved, revision: 2, scripture_offline: true };
  retry.onclick(); await tick();
  fire(target, "load");
  assert.equal(w.doc.frames().length, 2);
  assert.equal(w.$("frames").children.length, 0);
  assert.deepEqual(w.$("offline").withClass("hit").map(v => v.dataset.verse), ["3"]);
});

test("a page failing during a repeated citation cannot leave a stale retry", async () => {
  let read = () => DEFAULTS, answer;
  const w = await open({}, { getSettings: () => read() });
  const verse = cite("Romans 8:2", 45, 8, 2);
  w.feed(verse); await tick();
  read = () => new Promise(resolve => { answer = resolve; });
  w.feed(verse);
  fire(w.doc.frames()[0], "error");
  answer(DEFAULTS); await tick();
  assert.equal(w.$("frames").children.length, 1);
  assert.equal(w.$("frames").firstChild.src, verse.url);
});

test("publisher timeout permits a fresh page; late events cannot replace it", async t => {
  const w = await open({});
  const timers = [];
  t.mock.method(globalThis, "setTimeout", (fn, ms) => { timers.push({ fn, ms }); return timers.length; });
  const verse = cite("Romans 8:3", 45, 8, 3);
  w.feed(verse); await tick();
  const first = w.doc.frames()[0];
  assert.ok(timers.some(timer => timer.ms > 0 && timer.ms <= 60000));
  timers[0].fn();
  assert.equal(first.isConnected, false);
  w.$("frames").firstChild.onclick(); await tick();
  const second = w.doc.frames()[1];
  assert.equal(second.src, verse.url);
  fire(second, "load");
  fire(first, "load"); fire(first, "error");
  for (const timer of timers) timer.fn();
  assert.deepEqual(w.$("frames").withClass("shown"), [second]);
  w.feed({ type: "clear" });
  fire(second, "error");
  assert.equal(w.$("frames").children.length, 0);
});

test("offline: the chapter comes from this computer and nothing of the publisher's is loaded", async () => {
  const w = await open({ scripture_offline: true }, { chapters });
  w.feed(romans);
  w.feed({ type: "scripture_preload", urls: [`${SITE}/verse/43/3`] });
  await tick();
  assert.deepEqual(w.calls.filter((c) => c.cmd === "offline_chapter").map((c) => c.args), [{ book: 45, chapter: 8 }]);
  assert.deepEqual(w.$("offline").withClass("hit").map((v) => v.dataset.verse), ["2"]);
  assert.ok(w.$("offline").textContent.includes("測試丙"));
  assert.ok(!w.$("offline").textContent.includes("註解"));       // notes are their own choice
  assert.equal(w.$("curRef").textContent, "書 8:2");
  assert.equal(w.doc.frames().length, 0);
  assert.equal(w.preconnects().length, 0);
  assert.ok(!w.doc.created.some((e) => e.href?.startsWith("http")));   // nor a link to prefetch
});

test("offline: a missing chapter is said so, never fetched from the publisher", async () => {
  const w = await open({ scripture_offline: true });
  w.feed(romans);
  await tick();
  assert.match(w.$("offline").textContent, /missing/i);
  assert.equal(w.doc.frames().length, 0);
});

test("a verse cited before the settings are known waits for them", async () => {
  let answer;
  const w = await open({}, { chapters, getSettings: () => new Promise((r) => { answer = r; }) });
  w.feed(romans);
  await tick();
  assert.equal(w.doc.frames().length, 0);
  assert.equal(w.preconnects().length, 0);
  answer({ ...DEFAULTS, scripture_offline: true });
  await tick(); await tick();
  assert.equal(w.doc.frames().length, 0);
  assert.ok(w.$("offline").textContent.includes("測試乙"));
});

test("turning offline on removes every page of the publisher's, and off brings them back", async () => {
  const w = await open({}, { chapters });
  w.feed(romans);
  await tick();
  w.feed(cite("Romans 8:3", 45, 8, 3));      // its page loads beside the shown one
  await tick();
  w.emit("settings-changed", { ...DEFAULTS, scripture_offline: true });
  await tick();
  assert.equal(w.$("frames").children.length, 0);
  assert.equal(w.preconnects().length, 0);
  assert.ok(w.$("offline").textContent.includes("測試丙"));

  w.emit("settings-changed", { ...DEFAULTS, scripture_offline: false });
  await tick();
  assert.deepEqual(w.$("frames").children.map((f) => f.src), [`${SITE}/verse/45/8?verse=3`]);
  assert.equal(w.$("offline").textContent, "");
});

test("scripture_clear cancels a pending reload and clears history without touching transcript", async () => {
  let read = () => DEFAULTS, answer;
  const w = await open({}, { getSettings: () => read() });
  w.feed({ type: "segment", id: 1, src: "synthetic line" });
  w.feed({ type: "partial", text: "in progress" });
  w.feed(romans); await tick();
  w.feed(cite("Romans 8:3", 45, 8, 3)); await tick();
  const count = w.doc.frames().length;
  read = () => new Promise(resolve => { answer = resolve; });
  w.$("reloadPage").onclick();
  w.feed({ type: "scripture_clear" });
  answer(DEFAULTS); await tick();
  assert.equal(w.$("refs").children.length, 0);
  assert.equal(w.$("curRef").textContent, "");
  assert.equal(w.$("reloadPage").hidden, true);
  assert.equal(w.$("frames").children.length, 0);
  assert.equal(w.doc.frames().length, count);
  assert.match(w.$("feed").textContent, /synthetic line/);
  assert.equal(w.$("partial").textContent, "in progress");
});

test("snapshot clears offline scripture only for explicit null, not an omitted field", async () => {
  const w = await open({ scripture_offline: true }, { chapters });
  w.feed(romans); await tick();
  w.feed({ type: "snapshot", segments: [] });
  assert.match(w.$("offline").textContent, /測試乙/);
  w.feed({ type: "snapshot", segments: [], scripture: null });
  assert.equal(w.$("offline").textContent, "");
  assert.equal(w.$("curRef").textContent, "");
  assert.equal(w.$("refs").children.length, 0);
});

test("reconnect follows a new citation of a known verse but not an unchanged snapshot", async () => {
  const w = await open({ scripture_offline: true }, { chapters });
  const snapshot = id => w.feed({ type: "snapshot", segments: [], scripture: { ...romans, id } });
  const hits = () => w.$("offline").withClass("hit").map(v => v.dataset.verse);
  w.feed(romans);
  w.feed({ ...cite("Romans 8:3", 45, 8, 3), id: 2 });
  await tick();
  assert.deepEqual(hits(), ["3"]);
  snapshot(3); await tick();
  assert.deepEqual(hits(), ["2"]);
  assert.equal(w.$("refs").children.length, 2);
  w.$("refs").children[1].onclick(); await tick();
  snapshot(3); await tick();
  assert.deepEqual(hits(), ["3"]);
  snapshot(4); await tick();
  assert.deepEqual(hits(), ["2"]);
});

test("online range and single verse share a page but only the selected reference is active", async () => {
  const w = await open({});
  w.feed(cite("Romans 8:2", 45, 8, 2)); await tick();
  w.feed({ ...cite("Romans 8:2-3", 45, 8, 2), zh: { text: "書 8:2-3" } }); await tick();
  const active = () => w.$("refs").withClass("on").map(b => b.textContent);
  assert.deepEqual(active(), ["書 8:2-3"]);
  w.$("refs").children[1].onclick(); await tick();
  assert.deepEqual(active(), ["書 8:2"]);
  assert.equal(w.$("curRef").textContent, "書 8:2 ↗");
  assert.equal(w.doc.frames().length, 1);
});

test("offline: two references that start at the same verse are told apart", async () => {
  // they share one publisher address, so the address alone cannot tell which was picked
  const w = await open({ scripture_offline: true }, { chapters });
  w.feed(cite("Romans 8:2", 45, 8, 2));
  await tick();
  w.feed(cite("Romans 8:2-3", 45, 8, 2));
  await tick();
  const marked = () => w.$("offline").withClass("hit").map((v) => v.dataset.verse);
  assert.deepEqual(marked(), ["2", "3"]);
  assert.deepEqual(w.$("refs").children.map((b) => b.classList.contains("on")), [true, false]);
  w.$("refs").children[1].onclick();
  await tick();
  assert.deepEqual(marked(), ["2"]);
  assert.deepEqual(w.$("refs").children.map((b) => b.classList.contains("on")), [false, true]);
});

test("offline: opening the panel scrolls to the verse cited while it was closed", async () => {
  const w = await open({ scripture_offline: true, scripture_panel: false }, { chapters });
  w.feed(romans);
  await tick();
  // a hidden panel has no layout; the browser gives the verses their places once it opens
  w.$("offline").withClass("verse").forEach((v, i) => { v.offsetTop = 100 * i; });
  w.$("sideBtn").onclick();
  assert.ok(w.$("offline").scrollTop > 0 && w.$("offline").scrollTop <= 100);
});

async function reflowingChapter() {
  const settings = { ...DEFAULTS, scripture_offline: true, scripture_size: 26 };
  const w = await open(settings, { chapters });
  const box = w.$("offline");
  box.clientHeight = 300;
  // Lay out the verses before the real citation scroll, then reflow on CSS size changes.
  const heights = () => w.doc.body.style["--scripture-size"] === "80px" ? [700, 900, 1800] : [100, 200, 600];
  const append = box.append.bind(box);
  box.append = (...els) => {
    append(...els);
    box.withClass("verse").forEach((v, i) => Object.defineProperties(v, {
      offsetTop: { get: () => heights().slice(0, i).reduce((sum, h) => sum + h, 8) },
      offsetHeight: { get: () => heights()[i] },
    }));
  };
  w.feed(romans); await tick();
  return { w, box, resize: scripture_size => w.emit("settings-changed", { ...settings, scripture_size }) };
}

test("offline resize keeps the citation 12px below the top as the preceding verse grows", async () => {
  const { w, box, resize } = await reflowingChapter();
  const [hit] = box.withClass("hit");
  assert.equal(hit.offsetTop - box.scrollTop, 12);
  resize(80);
  assert.equal(hit.offsetTop, 708);
  assert.equal(hit.offsetTop - box.scrollTop, 12);
  resize(26);
  await tick();
  assert.equal(hit.offsetTop - box.scrollTop, 12);
  assert.equal(w.calls.filter(c => c.cmd === "offline_chapter").length, 1);
  assert.equal(w.doc.frames().length, 0);
});

test("offline resize preserves manual progress in a tall verse and respects chapter top", async () => {
  const { box, resize } = await reflowingChapter();
  const third = box.withClass("verse")[2];
  box.scrollTop = third.offsetTop + 300; // halfway through verse 3, not the citation
  resize(80);
  assert.equal(box.scrollTop - third.offsetTop, 900);
  resize(26);
  assert.equal(box.scrollTop - third.offsetTop, 300);
  box.scrollTop = 0;
  resize(80);
  await tick();
  assert.equal(box.scrollTop, 0);
});

test("the panel resizes only scripture, follows Settings, and rolls back a rejected save", async () => {
  const settings = { scripture_offline: true, scripture_size: 26, text_size: 80 };
  const w = await open(settings, { chapters, update: () => { throw Error("save refused"); } });
  w.feed(romans); await tick();
  const style = w.doc.body.style;
  assert.equal(w.$("scriptureSizes").hidden, false);
  assert.equal(style["--scripture-size"], "26px");
  w.$("scriptureLarger").onclick();
  assert.equal(style["--scripture-size"], "28px");
  await tick();
  assert.equal(style["--scripture-size"], "26px");
  assert.deepEqual(w.calls.find(c => c.cmd === "update_settings").args.patch, { scripture_size: 28 });
  w.emit("settings-changed", { ...DEFAULTS, ...settings, scripture_size: 80 });
  assert.equal(w.$("scriptureLarger").disabled, true);
  assert.equal(style["--scripture-size"], "80px");
  assert.equal(style["--size"], "80px");
  w.emit("settings-changed", { ...DEFAULTS, ...settings, scripture_size: 16 });
  assert.equal(w.$("scriptureSmaller").disabled, true);
  assert.equal(w.calls.filter(c => c.cmd === "offline_chapter").length, 1);
});

test("main A+ reaches 128 without affecting the online panel", async () => {
  const w = await open({ text_size: 127 });
  assert.equal(w.$("scriptureSizes").hidden, true);
  w.$("bigger").onclick(); await tick();
  assert.deepEqual(w.calls.find(c => c.cmd === "update_settings").args.patch, { text_size: 128 });
  assert.equal(w.doc.body.style["--size"], "128px");
  assert.equal(w.$("bigger").disabled, true);
});

test("offline: the notes setting shows and hides notes, and clear wipes the text", async () => {
  const w = await open({ scripture_offline: true }, { chapters });
  w.feed(romans);
  await tick();
  w.emit("settings-changed", { ...DEFAULTS, scripture_offline: true, scripture_notes: true, scripture_note_style: "inline" });
  assert.ok(w.$("offline").textContent.includes("註解甲"));
  w.feed({ type: "clear" });
  assert.equal(w.$("offline").textContent, "");
});

test("missed offline save: Psalm 3 replaces online frames without loading a publisher page", async () => {
  let saved = { ...DEFAULTS, revision: 1 };
  const w = await open({}, { getSettings: () => saved, chapters: { "19/3": ["local psalm"] } });
  w.feed(romans);
  await tick();
  const count = w.doc.frames().length;
  assert.equal(count, 3);
  saved = { ...saved, revision: 2, scripture_offline: true };
  w.feed(cite("Psalm 3", 19, 3, null, [`${SITE}/verse/19/4`]));
  await tick();
  assert.equal(w.doc.frames().length, count);
  assert.equal(w.$("frames").children.length, 0);
  assert.equal(w.preconnects().length, 0);
  assert.match(w.$("offline").textContent, /local psalm/);
});

test("a stale or failed preload check clears pages; the next citation retries once", async () => {
  const online = { ...DEFAULTS, revision: 2 };
  for (const bad of [() => ({ ...online, revision: 1 }), () => { throw "unavailable"; }]) {
    let read = () => online;
    const w = await open({}, { getSettings: () => read() });
    w.feed(romans);
    await tick();
    read = bad;
    w.feed({ type: "scripture_preload", urls: [`${SITE}/verse/19/3`] });
    await tick();
    nothingLoaded(w);
    assert.equal(w.doc.frames().length, 3);
    read = () => online;
    const before = w.calls.length;
    w.feed({ type: "partial", text: "synthetic" });
    w.feed(romans);
    await tick();
    assert.equal(w.calls.slice(before).filter(c => c.cmd === "get_settings").length, 1);
    assert.deepEqual(w.$("frames").children.map(f => f.src), [romans.url, ...romans.near]);
  }
});

test("an unrelated pending save cannot reconnect after a failed source check", async () => {
  const online = { ...DEFAULTS, revision: 1 };
  let fail = false, reject;
  const w = await open({}, { getSettings: () => {
    if (fail) throw "unavailable";
    return online;
  }, update: () => new Promise((_, no) => { reject = no; }) });
  assert.equal(w.preconnects().length, 1);
  fail = true;
  w.feed({ type: "scripture_preload", urls: [romans.url] });
  await tick();
  nothingLoaded(w);
  w.$("srcBtn").onclick();
  const pending = w.preconnects().length;
  reject("not saved");
  await tick();
  assert.equal(pending, 0);
  nothingLoaded(w);
});

test("a failed preload does not strand a pending citation or authorize a stale page", async () => {
  const online = { ...DEFAULTS, revision: 1 };
  for (const result of [online, { ...online, revision: 2, scripture_offline: true }, null]) {
    const held = [];
    let read = () => online;
    const w = await open({}, { chapters, getSettings: () => read() });
    read = () => new Promise((resolve, reject) => held.push({ resolve, reject }));
    w.feed(romans);
    w.feed({ type: "scripture_preload", urls: [`${SITE}/verse/19/3`] });
    assert.equal(held.length, 2);
    held[1].reject(Error("unavailable")); await tick();
    nothingLoaded(w);
    held[0].resolve(online); await tick();
    nothingLoaded(w);
    assert.equal(held.length, 3, "recheck after the failed preload");
    held[2].resolve(result); await tick();
    if (result === online) {
      assert.deepEqual(w.doc.frames().map(f => f.src), [romans.url, ...romans.near]);
    } else {
      assert.equal(w.doc.frames().length, 0);
      assert.equal(w.preconnects().length, 0);
      if (result) assert.match(w.$("offline").textContent, /測試乙/);
      else nothingLoaded(w);
    }
  }
});

test("a superseded retry cannot restore the older citation after access was revoked", async () => {
  const online = { ...DEFAULTS, revision: 1 };
  const held = [];
  let read = () => online;
  const w = await open({}, { getSettings: () => read() });
  read = () => new Promise(resolve => held.push(resolve));
  w.feed({ type: "scripture_preload", urls: romans.near });
  held[0](null); await tick();
  nothingLoaded(w);
  w.feed(romans);
  w.feed(cite("Psalm 3", 19, 3));
  held[1](online); await tick();
  assert.equal(held.length, 3);
  held[2](null); await tick();
  nothingLoaded(w);
});

test("rapid citations supersede delayed page and preload checks", async () => {
  const online = { ...DEFAULTS, revision: 1 };
  const held = [];
  let read = () => online;
  const w = await open({}, { getSettings: () => read() });
  read = () => new Promise(resolve => held.push(resolve));
  w.feed(romans);
  w.feed({ type: "scripture_preload", urls: romans.near });
  const latest = cite("Psalm 3", 19, 3);
  w.feed(latest);
  assert.equal(w.doc.frames().length, 0);
  held[2](online);
  await tick();
  held[1](online);
  held[0](online);
  await tick();
  assert.deepEqual(w.doc.frames().map(f => f.src), [latest.url]);
  assert.equal(w.$("curRef").firstChild.href, latest.url);
});

// ---------------------------------------------------------------- choices for ambiguous speech
const choice = (...args) => { const { ref, url, zh, near } = cite(...args); return { ref, url, zh, near }; };
const either = (primary, ...choices) => ({ ...primary, alternatives: choices.map((c) => c.ref), choices });
const verse2 = cite("Romans 8:2", 45, 8, 2);
const verse3 = choice("Romans 8:3", 45, 8, 3, [`${SITE}/verse/45/7`]);
const buttons = (w) => w.$("choiceButtons").children;
const labels = (w) => buttons(w).map((b) => b.textContent);
const pressed = (w) => buttons(w).filter((b) => b.attributes["aria-pressed"] === "true").map((b) => b.textContent);
const hits = (w) => w.$("offline").withClass("hit").map((v) => v.dataset.verse);

test("choices offline: the primary shows at once; one tap switches and one tap goes back", async () => {
  const w = await open({ scripture_offline: true }, { chapters });
  assert.equal(w.$("choices").hidden, true);
  w.feed(either(verse2, verse3)); await tick();
  assert.deepEqual(hits(w), ["2"]);
  assert.equal(w.$("choices").hidden, false);
  assert.deepEqual(labels(w), ["書 8:2", "書 8:3"]);
  assert.deepEqual(pressed(w), ["書 8:2"]);

  const [first, second] = buttons(w);
  second.onclick(); await tick();
  assert.deepEqual(hits(w), ["3"]);
  assert.equal(w.$("curRef").textContent, "書 8:3");
  assert.deepEqual(pressed(w), ["書 8:3"]);
  assert.deepEqual(w.$("refs").children.map((b) => b.textContent), ["書 8:2"]);   // a choice is not history
  assert.ok(buttons(w)[0] === first && buttons(w)[1] === second);                 // keyboard focus survives

  w.emit("settings-changed", { ...DEFAULTS, scripture_offline: true, script: "hans" });
  assert.deepEqual(labels(w), ["书 8:2", "书 8:3"]);
  assert.deepEqual(hits(w), ["3"]);
  first.onclick(); await tick();
  assert.deepEqual(hits(w), ["2"]);
  assert.deepEqual(pressed(w), ["书 8:2"]);
  assert.equal(w.doc.frames().length, 0);
});

test("choices online: a tap is marked at once but loads nothing until the settings are checked", async () => {
  let read = () => DEFAULTS, answer;
  const w = await open({}, { chapters, getSettings: () => read() });
  w.feed(either(verse2, verse3)); await tick();
  assert.deepEqual(w.doc.frames().map((f) => f.src), [verse2.url]);
  read = () => new Promise((resolve) => { answer = resolve; });
  buttons(w)[1].onclick();
  assert.deepEqual(pressed(w), ["書 8:3"]);
  assert.equal(w.doc.frames().length, 1);
  answer(DEFAULTS); await tick();
  assert.deepEqual(w.doc.frames().map((f) => f.src), [verse2.url, verse3.url, ...verse3.near]);
  assert.equal(w.$("frames").withClass("shown")[0].src, verse3.url);
  assert.equal(w.$("curRef").firstChild.href, verse3.url);

  read = () => ({ ...DEFAULTS, scripture_offline: true });     // changed where this window did not hear it
  buttons(w)[0].onclick(); await tick();
  assert.equal(w.doc.frames().length, 3);
  assert.equal(w.$("frames").children.length, 0);
  assert.deepEqual(hits(w), ["2"]);
});

test("choices: an unchanged reconnect keeps the manual choice; a new or revised citation does not", async () => {
  const w = await open({ scripture_offline: true }, { chapters });
  const reconnect = (scripture) => { w.feed({ type: "snapshot", segments: [], scripture }); return tick(); };
  const ev = either(verse2, verse3);
  w.feed(ev); await tick();
  buttons(w)[1].onclick(); await tick();
  await reconnect(ev);
  assert.deepEqual(hits(w), ["3"]);
  assert.deepEqual(pressed(w), ["書 8:3"]);
  await reconnect({ ...ev, id: 2 });                           // said again
  assert.deepEqual(hits(w), ["2"]);
  assert.deepEqual(pressed(w), ["書 8:2"]);
  buttons(w)[1].onclick(); await tick();
  const revised = either(verse2, choice("Romans 8:1", 45, 8, 1));
  await reconnect({ ...revised, id: 2 });                      // same citation, other alternatives
  assert.deepEqual(hits(w), ["2"]);
  assert.deepEqual(labels(w), ["書 8:2", "書 8:1"]);
});

test("choices belong to one citation: replaced by the next, back with it from history, gone on clear", async () => {
  for (const clear of [{ type: "scripture_clear" }, { type: "clear" }, { type: "snapshot", segments: [], scripture: null }]) {
    const w = await open({ scripture_offline: true }, { chapters });
    w.feed(either(verse2, verse3)); await tick();
    buttons(w)[1].onclick(); await tick();
    w.feed({ ...cite("Romans 8:1", 45, 8, 1), id: 2 }); await tick();
    assert.deepEqual(hits(w), ["1"]);
    assert.equal(w.$("choices").hidden, true);
    assert.equal(buttons(w).length, 0);
    w.$("refs").children[1].onclick(); await tick();
    assert.equal(w.$("choices").hidden, false);
    assert.deepEqual(pressed(w), ["書 8:2"]);
    w.feed(clear);
    assert.equal(w.$("choices").hidden, true);
    assert.equal(buttons(w).length, 0);
    assert.equal(w.$("curRef").textContent, "");
  }
});

test("choices: unsafe, unlisted, repeated and malformed ones get no button; the safe one still works", async () => {
  const w = await open({});
  const bad = ["javascript:alert(1)", "http://www.recoveryversion.com.tw/verse/45/8", "https://evil.example/verse/45/8",
    `${SITE}.evil.example/verse/45/8`, `${SITE}@evil.example/verse/45/8`, `${SITE}/verse/../login`, `${SITE}/other`,
    [verse3.url], null].map((url, i) => ({ ...verse3, ref: `Bad ${i}`, url }));
  const near = ["https://evil.example/", null, `${SITE}/verse/45/9`];
  const ev = either(verse2, ...bad, { ...verse3, near }, { ...verse3, ref: "No label", zh: null }, verse2, verse3);
  ev.choices.push(null, { ...verse3, ref: "Unlisted" });
  w.feed(ev); await tick();
  assert.deepEqual(labels(w), ["書 8:2", "書 8:3"]);
  buttons(w)[1].onclick(); await tick();
  assert.deepEqual(w.doc.frames().map((f) => f.src), [verse2.url, verse3.url, `${SITE}/verse/45/9`]);

  for (const odd of [{ alternatives: "Romans 8:3", choices: [verse3] }, { alternatives: ["Romans 8:3"], choices: {} },
    { alternatives: ["Romans 8:3"] }]) {
    w.feed({ ...verse2, ...odd }); await tick();
    assert.equal(w.$("curRef").firstChild.href, verse2.url);   // the primary never depends on them
    assert.equal(w.$("choices").hidden, true);
  }
});

test("the choices row is a named group of its own, before the history, and can really be hidden", async () => {
  const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
  const [row] = html.match(/<div[^>]*id="choices"[^>]*>/) ?? [""];
  assert.match(row, /role="group"/);
  assert.match(row, /\shidden/);
  const label = /aria-labelledby="([^"]+)"/.exec(row)?.[1];
  assert.match(html, new RegExp(`id="${label}"[^>]*>[^<]+<`));
  assert.ok(html.indexOf('id="choiceButtons"') > 0 && html.indexOf('id="choiceButtons"') < html.indexOf('id="refs"'));
  const css = readFileSync(new URL("../main.css", import.meta.url), "utf8");
  assert.doesNotMatch(css, /#choices\s*\{[^}]*display:/);      // would override the hidden attribute
  const w = await open({ scripture_offline: true }, { chapters });
  w.feed(either(verse2, verse3)); await tick();
  assert.ok(buttons(w).length === 2 && buttons(w).every((b) => b.tagName === "BUTTON" && b.type === "button"));
});

// ---------------------------------------------------------------- settings in trouble
const settle = async () => { for (let i = 0; i < 5; i++) await tick(); };
const nothingLoaded = (w) => {
  assert.equal(w.$("frames").children.length, 0);
  assert.equal(w.preconnects().length, 0);
  assert.ok(!w.calls.some((c) => c.cmd === "offline_chapter"));
};

test("damaged settings: neither the publisher nor the local text is touched, and the way back is shown", async () => {
  for (const scripture_offline of [false, true]) {
    let saved = { ...DEFAULTS, settings_damaged: true, scripture_offline };
    const w = await open({}, { chapters, getSettings: () => saved });
    w.feed(romans);
    w.feed({ type: "scripture_preload", urls: [`${SITE}/verse/43/3`] });
    await settle();
    nothingLoaded(w);
    assert.equal(w.doc.frames().length, 0);
    assert.equal(w.$("curRef").textContent, "書 8:2");       // the reference itself is still told
    assert.equal(w.$("notice").hidden, false);
    assert.match(w.$("noticeText").textContent, /choose where scripture comes from.*Settings window/);
    w.$("noticeBtn").onclick();
    assert.deepEqual(w.calls.at(-1), { cmd: "open_settings", args: { section: "display" } });

    saved = { ...DEFAULTS, settings_damaged: false };
    w.emit("settings-changed", saved);   // a choice was made there
    await settle();
    assert.equal(w.$("notice").hidden, true);
    assert.equal(w.$("frames").children[0].src, romans.url);
  }
});

test("settings that cannot be loaded: scripture waits, and Try again brings it back", async () => {
  let answer = () => { throw "no answer"; };
  const w = await open({}, { chapters, getSettings: () => answer() });
  w.feed(romans);
  await settle();
  nothingLoaded(w);
  assert.equal(w.$("notice").hidden, false);
  assert.match(w.$("noticeText").textContent, /could not be loaded/i);
  answer = () => ({ ...DEFAULTS, scripture_offline: true });
  w.$("noticeBtn").onclick();
  await settle();
  assert.equal(w.$("notice").hidden, true);
  assert.ok(w.$("offline").textContent.includes("測試乙"));
});

test("a failed save puts the main window's controls back, and says so", async () => {
  const w = await open({}, { update: () => { throw "disk full"; } });
  const size = () => w.doc.body.style["--size"];
  w.$("sideBtn").onclick();
  w.$("srcBtn").onclick();
  w.$("bigger").onclick();
  assert.equal(size(), "37px");                              // at once, as before
  await settle();
  assert.ok(w.$("sideBtn").classList.contains("on") && w.doc.body.classList.contains("side"));
  assert.ok(w.$("srcBtn").classList.contains("on") && !w.doc.body.classList.contains("nosrc"));
  assert.equal(size(), "34px");
  assert.equal(w.$("notice").hidden, false);
  assert.match(w.$("noticeText").textContent, /not saved/i);
  w.$("noticeBtn").onclick();                                // seen
  assert.equal(w.$("notice").hidden, true);
});

test("quick presses add up, and answers to the earlier ones do not undo the later ones", async () => {
  let saved = { ...DEFAULTS, revision: 0 };
  const held = [];
  const w = await open({}, { getSettings: () => saved, update: (patch) => new Promise((r) => held.push(() => {
    saved = { ...saved, ...patch, revision: saved.revision + 1 };
    w.emit("settings-changed", saved);
    r(saved);
  })) });
  for (let i = 0; i < 3; i++) w.$("bigger").onclick();
  await settle();
  assert.equal(held.length, 1);                              // one at a time, so the order is kept
  held[0]();
  await settle();
  assert.equal(w.doc.body.style["--size"], "43px");
  held[1]();
  await settle();
  assert.equal(saved.text_size, 43);
  assert.equal(w.doc.body.style["--size"], "43px");
});

test("settings that arrive late never bring the publisher's pages back", async () => {
  let answer;
  const w = await open({}, { chapters, getSettings: () => new Promise((r) => { answer = r; }) });
  w.emit("settings-changed", { ...DEFAULTS, scripture_offline: true, revision: 5 });
  w.feed(romans);
  answer({ ...DEFAULTS, revision: 4 });                      // asked before the change, answered after it
  await settle();
  w.emit("settings-changed", { ...DEFAULTS, revision: 3 });
  await settle();
  assert.equal(w.doc.frames().length, 0);
  assert.equal(w.preconnects().length, 0);
  assert.ok(w.$("offline").textContent.includes("測試乙"));
});
