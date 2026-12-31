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
