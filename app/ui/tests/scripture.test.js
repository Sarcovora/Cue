import { test } from "node:test";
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
  return { box, loads, view: offlineView({ box, load, doc }) };
}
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
  view.setNotes(true);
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
  view.setNotes(true);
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
      view.setNotes(on);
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

  view.setNotes(true);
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
  view.setNotes(true);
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
    view.setNotes(true);
    const done = view.show({ book: 19, chapter: 3, from: 1, to: 1 });
    loads[0].resolve({ ...chapter(19, 3), ...extra });
    await done;
    assert.equal(box.children.length, 6);
    assert.ok(!box.textContent.includes("Heading notes"));
  }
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
