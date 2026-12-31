import { test } from "node:test";
import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import { Doc } from "./fake-dom.js";
import { publisherAllowed, parseReference, offlineMessage, offlineView, settingsSync } from "../scripture.js";

const SITE = "https://www.recoveryversion.com.tw";

// All verse text here is made up for the tests.
const chapter = (book, ch, n = 6) => ({ book, chapter: ch, verses: Array.from({ length: n }, (_, i) =>
  ({ verse: i + 1, text: `測試 ${ch}-${i + 1}`, notes: i === 1 ? ["註解甲", "註解乙"] : [] })) });

/** A view whose loads finish only when the test says so. */
function setup() {
  const doc = new Doc(), box = doc.getElementById("offline"), loads = [];
  const load = (book, ch) => new Promise((resolve, reject) => loads.push({ book, ch, resolve, reject }));
  return { doc, box, loads, view: offlineView({ box, load, doc }) };
}

test("resize applies the font size to the reader's own document", () => {
  const { doc, view } = setup();
  view.resize("80px");
  assert.equal(doc.body.style["--scripture-size"], "80px");
});
const hits = (box) => box.withClass("hit").map((v) => +v.dataset.verse);

test("the publisher's site is off limits when offline is on, and until the settings are known", () => {
  assert.equal(publisherAllowed({ scripture_offline: false }, true), true);
  assert.equal(publisherAllowed({ scripture_offline: true }, true), false);
  assert.equal(publisherAllowed(null, true), false);
  assert.equal(publisherAllowed(null, false), true);      // a plain browser has no settings: as before
  assert.equal(publisherAllowed({ scripture_offline: false, settings_damaged: true }, true), false);
  assert.equal(publisherAllowed({}, true), false);        // an answer without the choice is no permission
});

test("a cited reference gives book, chapter, verse and range", () => {
  assert.deepEqual(parseReference({ ref: "Romans 8:2", url: `${SITE}/verse/45/8?verse=2` }),
    { book: 45, chapter: 8, from: 2, to: 2 });
  assert.deepEqual(parseReference({ ref: "1 Corinthians 13:4-7", url: `${SITE}/verse/46/13?verse=4` }),
    { book: 46, chapter: 13, from: 4, to: 7 });
  assert.deepEqual(parseReference({ ref: "Psalms 23", url: `${SITE}/verse/19/23` }),
    { book: 19, chapter: 23, from: null, to: null });
});

test("anything but a verse page is no reference", () => {
  for (const url of [`${SITE}/verse/45/../8`, `${SITE}/verse/45`, `${SITE}/about`, "https://example.com/verse/45/8", "", undefined]) {
    assert.equal(parseReference({ ref: "x", url }), null, String(url));
  }
});

test("the full chapter is shown and the cited range is marked and scrolled to", async () => {
  const { box, loads, view } = setup();
  const done = view.show({ book: 45, chapter: 8, from: 3, to: 5 });
  assert.deepEqual([loads[0].book, loads[0].ch], [45, 8]);
  // the browser lays verses out below each other; here 100 px each
  const append = box.append.bind(box);
  box.append = (...els) => { append(...els); box.withClass("verse").forEach((v, i) => { v.offsetTop = 100 * i; }); };
  loads[0].resolve(chapter(45, 8));
  await done;
  assert.equal(box.withClass("verse").length, 6);
  assert.ok(box.textContent.includes("測試 8-1") && box.textContent.includes("測試 8-6"));
  assert.deepEqual(hits(box), [3, 4, 5]);
  assert.ok(box.scrollTop > 100 && box.scrollTop <= 200, `verse 3 at the top, scrolled to ${box.scrollTop}`);

  // another verse of the open chapter: no second load, the mark moves
  await view.show({ book: 45, chapter: 8, from: 6, to: 6 });
  assert.equal(loads.length, 1);
  assert.deepEqual(hits(box), [6]);
  assert.ok(box.scrollTop > 400 && box.scrollTop <= 500);

  // the whole chapter: nothing marked, back to its beginning
  await view.show({ book: 45, chapter: 8, from: null, to: null });
  assert.deepEqual(hits(box), []);
  assert.equal(box.scrollTop, 0);
});

test("markup in a verse or a note is shown as characters", async () => {
  const { box, loads, view } = setup();
  view.setNotes(true, "inline");
  const done = view.show({ book: 1, chapter: 1, from: 1, to: 1 });
  loads[0].resolve({ book: 1, chapter: 1, verses: [{ verse: 1, text: "<img src=x>", notes: ["<b>n</b>"] }] });
  await done;                                          // the fake page throws on innerHTML
  assert.ok(box.textContent.includes("<img src=x>") && box.textContent.includes("<b>n</b>"));
});

test("notes stay hidden until turned on, and can be turned off again", async () => {
  const { box, loads, view } = setup();
  const done = view.show({ book: 45, chapter: 8, from: 2, to: 2 });
  loads[0].resolve(chapter(45, 8));
  await done;
  assert.ok(!box.textContent.includes("註解"));
  view.setNotes(true, "inline");
  assert.deepEqual(box.withClass("vnote").map((n) => n.textContent), ["註解甲", "註解乙"]);
  assert.deepEqual(hits(box), [2]);
  view.setNotes(false);
  assert.ok(!box.textContent.includes("註解"));
  assert.equal(loads.length, 1);
});

test("a psalm heading stays unmarked above optional notes and verse one", async () => {
  const heading = "<b>測試標題</b>";
  for (const extra of [{}, { heading_notes: ["標題註"] }]) {
    const { box, loads, view } = setup();
    const done = view.show({ book: 19, chapter: 3, from: 1, to: 1 });
    loads[0].resolve({ ...chapter(19, 3), heading, ...extra });
    await done;
    for (const on of [false, true, false]) {
      view.setNotes(on, "inline");
      const [title, next, third] = box.children;
      assert.equal(title.textContent, heading);
      assert.equal(title.dataset.verse, undefined);
      assert.deepEqual(hits(box), [1]);
      if (on && extra.heading_notes) {
        assert.ok(next.textContent.includes("標題註"));
        assert.equal(third.dataset.verse, "1");
      } else {
        assert.equal(next.dataset.verse, "1");
      }
    }
  }
});

test("a psalm's heading notes stand above its verses, only while notes are on", async () => {
  const { box, loads, view } = setup();
  const done = view.show({ book: 19, chapter: 3, from: 2, to: 3 });
  loads[0].resolve({ ...chapter(19, 3), heading_notes: ["標題註甲", "<b>標題註乙</b>"] });
  await done;
  assert.ok(!box.textContent.includes("標題註"));
  assert.equal(box.children.length, 6);

  view.setNotes(true, "inline");
  const [head, ...verses] = box.children;
  // a title first, then the notes as characters (the fake page throws on innerHTML)
  assert.deepEqual(head.children.map((c) => c.textContent), ["Heading notes", "標題註甲", "<b>標題註乙</b>"]);
  // never a verse: the verses are still 1 to 6, each with its own notes
  assert.ok(!head.classList.contains("verse") && head.dataset.verse === undefined);
  assert.deepEqual(verses.map((v) => v.dataset.verse), ["1", "2", "3", "4", "5", "6"]);
  assert.deepEqual(verses[1].withClass("vnote").map((n) => n.textContent), ["註解甲", "註解乙"]);

  view.setNotes(false);
  assert.ok(!box.textContent.includes("標題註") && !box.textContent.includes("Heading notes"));
  assert.equal(loads.length, 1);
});

test("heading notes are never marked and do not move the cited range", async () => {
  const { box, loads, view } = setup();
  view.setNotes(true, "inline");
  const done = view.show({ book: 19, chapter: 3, from: 1, to: 2 });
  // the heading notes take the first 300 px, then 100 px a verse
  const append = box.append.bind(box);
  box.append = (...els) => { append(...els); box.withClass("verse").forEach((v, i) => { v.offsetTop = 300 + 100 * i; }); };
  loads[0].resolve({ ...chapter(19, 3), heading_notes: ["標題註甲"] });
  await done;
  assert.equal(box.children.length, 7);
  assert.deepEqual(box.withClass("hit").map((v) => v.dataset.verse), ["1", "2"]);
  assert.ok(box.scrollTop > 200 && box.scrollTop <= 300, `verse 1 at the top, scrolled to ${box.scrollTop}`);

  // the whole psalm: nothing marked, and its beginning is the heading notes
  await view.show({ book: 19, chapter: 3, from: null, to: null });
  assert.deepEqual(hits(box), []);
  assert.equal(box.scrollTop, 0);
});

test("a chapter with no heading notes gets no title for them", async () => {
  for (const extra of [{}, { heading_notes: [] }]) {
    const { box, loads, view } = setup();
    view.setNotes(true, "inline");
    const done = view.show({ book: 19, chapter: 3, from: 1, to: 1 });
    loads[0].resolve({ ...chapter(19, 3), ...extra });
    await done;
    assert.equal(box.children.length, 6);
    assert.ok(!box.textContent.includes("Heading notes"));
  }
});

async function annotated(heading = "Title") {
  const state = setup();
  const { loads, view } = state;
  view.setNotes(true);
  const done = view.show({ book: 19, chapter: 3, from: 2, to: 2 });
  loads[0].resolve({ ...chapter(19, 3), heading, heading_notes: ["<b>title</b>\n" + "字".repeat(4000)] });
  await done;
  return state;
}

test("notes default to numbered buttons after heading and verse text, not inline prose", async () => {
  for (const heading of ["Title", ""]) {
    const { box } = await annotated(heading);
    const [title, one, two] = box.children;
    assert.equal(title.textContent, (heading || "Heading notes") + "1");
    assert.equal(one.textContent, "1測試 3-1");
    assert.equal(two.textContent, "2測試 3-212");
    assert.deepEqual(hits(box), [2]);
    const buttons = box.withClass("note-marker");
    assert.deepEqual([title, two].map(el => el.children.filter(c => c.tagName === "SUP")
      .map(sup => sup.children[0].textContent)), [["1"], ["1", "2"]]);
    assert.deepEqual(buttons.map(b => [b.tagName, b.textContent, b.attributes["aria-expanded"]]),
      ["1", "1", "2"].map(n => ["BUTTON", n, "false"]));
    assert.match(buttons[0].attributes["aria-label"], /heading.*1/i);
    assert.match(buttons[2].attributes["aria-label"], /verse 2.*2/i);
  }
});

// Native buttons dispatch click for touch, mouse, Enter and Space. Model focus and
// a 320 x 240 viewport here; fake-dom otherwise has neither layout nor focus.
function surface(doc) {
  Object.assign(doc.documentElement, { clientWidth: 320, clientHeight: 240 });
  const create = doc.createElement.bind(doc);
  doc.createElement = tag => {
    const el = create(tag);
    el.offsetWidth = 280;
    el.contains = node => node === el || el.children.includes(node);
    el.focus = () => { doc.activeElement = el; };
    return el;
  };
}
function fire(el, type, event = {}) {
  for (const fn of el.listeners[type] || []) fn({ target: el, ...event });
}

test("hover previews plain text; activation pins, Escape and close return focus", async () => {
  const { doc, box } = await annotated();
  surface(doc);
  const [title, verse] = box.withClass("note-marker");
  title.focus = () => { doc.activeElement = title; };
  title.getBoundingClientRect = () => ({ left: 300, top: 210, bottom: 235 });
  fire(title, "mouseenter");
  const preview = doc.body.firstChild;
  assert.ok(preview);
  assert.ok(preview.textContent.includes("<b>title</b>\n" + "字".repeat(4000)));
  assert.equal(doc.activeElement, null);
  assert.ok(parseFloat(preview.style.left) + preview.offsetWidth <= 320);
  assert.ok(parseFloat(preview.style.maxHeight) <= 210);
  fire(title, "click");
  fire(title, "mouseleave");
  fire(verse, "mouseenter");
  const popup = doc.body.firstChild;
  assert.equal(title.attributes["aria-expanded"], "true");
  assert.equal(popup.attributes.role, "dialog");
  assert.equal(doc.activeElement, popup);
  fire(doc, "keydown", { key: "Escape", preventDefault() {}, stopPropagation() {} });
  assert.equal(doc.body.firstChild, null);
  assert.equal(doc.activeElement, title);
  assert.equal(title.attributes["aria-expanded"], "false");
  verse.getBoundingClientRect = () => ({ left: 0, top: 0, bottom: 24 });
  fire(verse, "click");
  const next = doc.body.firstChild;
  assert.ok(next.textContent.includes("註解甲"));
  assert.ok(parseFloat(next.style.top) >= 24);
  fire(doc, "click", { target: next });
  assert.equal(doc.body.firstChild, next);
  fire(next.withClass("note-close")[0], "click");
  assert.equal(doc.body.firstChild, null);
  fire(verse, "click");
  fire(doc, "click", { target: box });
  assert.equal(doc.body.firstChild, null);
});

test("dismiss, navigation, hidden panel, scrolling and style changes remove detached notes", async () => {
  const { doc, box, loads, view } = await annotated();
  surface(doc);
  function pin() {
    const button = box.withClass("note-marker")[1];
    button.getBoundingClientRect = () => ({ left: 20, top: 20, bottom: 50 });
    fire(button, "click");
    assert.ok(doc.body.firstChild);
    return button;
  }
  for (const change of [() => view.show({ book: 19, chapter: 3, from: 3, to: 3 }),
    () => view.dismiss(), () => fire(box, "scroll"), () => view.setNotes(false),
    () => view.setNotes(true, "inline"), () => view.clear()]) {
    const button = pin();
    view.setNotes(true, "tooltip");
    assert.ok(doc.body.firstChild);
    await change();
    assert.equal(doc.body.firstChild, null);
    assert.equal(button.attributes["aria-expanded"], "false");
    view.setNotes(true);
  }
  assert.equal(box.textContent, "");
  assert.equal(loads.length, 1);
});

test("footnotes use scripture sizing, superscript markers and a bounded scrolling surface", () => {
  const css = readFileSync(new URL("../footnotes.css", import.meta.url), "utf8");
  assert.match(css, /outline: 2px solid var\(--text\)/);
  assert.match(css, /vertical-align:\s*super/);
  const popup = css.match(/\.note-popup\s*\{([^}]+)}/)[1];
  for (const rule of [/position:\s*fixed/, /max-width:\s*calc\(100vw - 16px\)/,
    /overflow-y:\s*auto/, /overflow-wrap:\s*anywhere/, /var\(--scripture-size/]) assert.match(popup, rule);
});

test("quick changes: a slow older chapter never replaces the newest one", async () => {
  const { box, loads, view } = setup();
  const a = view.show({ book: 45, chapter: 8, from: 1, to: 1 });
  const b = view.show({ book: 43, chapter: 3, from: 2, to: 2 });
  loads[1].resolve(chapter(43, 3));
  await b;
  loads[0].resolve(chapter(45, 8));
  await a;
  assert.ok(box.textContent.includes("測試 3-2") && !box.textContent.includes("測試 8-"));
  assert.deepEqual(hits(box), [2]);

  // the same for an old failure
  const c = view.show({ book: 1, chapter: 1, from: 1, to: 1 });
  const d = view.show({ book: 1, chapter: 2, from: 1, to: 1 });
  loads[3].resolve(chapter(1, 2));
  await d;
  loads[2].reject("missing-chapter");
  await c;
  assert.ok(box.textContent.includes("測試 2-1"));
});

test("while another chapter loads, the old one is not shown under the new reference", async () => {
  const { box, loads, view } = setup();
  const a = view.show({ book: 45, chapter: 8, from: 1, to: 1 });
  loads[0].resolve(chapter(45, 8));
  await a;
  view.show({ book: 43, chapter: 3, from: 1, to: 1 });
  assert.ok(!box.textContent.includes("測試 8-"));
});

test("a cleared screen stays clear when a load finishes late", async () => {
  const { box, loads, view } = setup();
  const a = view.show({ book: 45, chapter: 8, from: 1, to: 1 });
  view.clear();
  loads[0].resolve(chapter(45, 8));
  await a;
  assert.equal(box.textContent, "");
});

test("a failed chapter says why, and citing it again tries again", async () => {
  const { box, loads, view } = setup();
  const a = view.show({ book: 45, chapter: 8, from: 1, to: 1 });
  loads[0].reject("missing-chapter");
  await a;
  assert.match(box.textContent, /chapter is missing/i);
  const b = view.show({ book: 45, chapter: 8, from: 1, to: 1 });
  loads[1].resolve(chapter(45, 8));
  await b;
  assert.ok(box.textContent.includes("測試 8-1") && !/missing/i.test(box.textContent));
});

test("a failed save is over only when every setting in it was saved, or it was dismissed", async () => {
  let saved = { a: 0, b: 0, c: 0 };
  const held = [];
  const sync = settingsSync((patch) => new Promise((resolve, reject) => held.push({
    ok: () => resolve(saved = { ...saved, ...patch }), fail: () => reject("disk full") })), () => {});
  sync.take(saved);
  const save = async (patch, answer) => {
    const done = sync.save(patch).catch(() => {});
    held.at(-1)[answer]();
    await done;
  };
  await save({ a: 1, b: 1 }, "fail");
  await save({ c: 1 }, "ok");
  assert.equal(sync.failed(), true);
  await save({ a: 1 }, "ok");
  assert.equal(sync.failed(), true);            // b is still not saved
  await save({ b: 1 }, "fail");
  assert.equal(sync.failed(), true);
  await save({ b: 1 }, "ok");
  assert.equal(sync.failed(), false);
  assert.deepEqual(sync.shown(), { a: 1, b: 1, c: 1 });

  await save({ a: 2 }, "fail");
  sync.dismiss();
  assert.equal(sync.failed(), false);
  await save({ c: 2 }, "ok");
  assert.equal(sync.failed(), false);           // a dismissed one does not come back
});

test("each problem has its own words, and an unknown one shows no details", () => {
  assert.match(offlineMessage("not-installed"), /not installed/i);
  assert.match(offlineMessage("invalid-database"), /damaged/i);
  assert.match(offlineMessage("invalid-chapter"), /damaged/i);
  const unknown = offlineMessage(new Error("secret verse text"));
  assert.ok(unknown.length > 0 && !unknown.includes("secret"));
});
