// Pure helpers for the main window. No DOM here, so they can be tested with `node --test`.

/** Height in px of one recording-pill bar for a level 0..1 (Handy's overlay formula). */
export function barHeight(v) {
  return Math.max(3, Math.min(18, 3 + Math.pow(Math.max(0, v), 0.7) * 15));
}

/** Smooth bar levels over time: keep 70% of the previous value. */
export function smooth(prev, next) {
  return next.map((x, i) => (prev[i] ?? 0) * 0.7 + x * 0.3);
}

// The app's controls are in English; the content (translation, scripture) is Chinese.
const LABELS = {
  idle: "Not started", loading: "Loading", listening: "Listening", muted: "Muted",
  "no-input": "No input", quiet: "No sound", "engine-down": "Engine stopped",
};

/** The word shown in the recording pill for a state. */
export function pillLabel(state) {
  return LABELS[state] || "";
}

/** Map a level in dBFS onto 0..1 for the pill: -60 dBFS and below is 0, 0 dBFS is 1. */
export function dbToLevel(db) {
  return Math.max(0, Math.min(1, (db + 60) / 60));
}

/** The screen's key for an engine line: which engine run (its port) plus the engine's own id. */
export function lineKey(port, id) {
  return `${port}:${id}`;
}

/**
 * Merge an engine snapshot into what is on screen. Lines from this same engine run are replaced
 * by the snapshot's; lines from an earlier run (before a restart) stay. Returns the new order;
 * `segs` (key -> {src, out}) is updated in place. Only an explicit `clear` wipes the screen.
 */
export function applySnapshot(order, segs, port, segments) {
  const prefix = `${port}:`;
  const kept = order.filter((k) => !k.startsWith(prefix));
  for (const k of order) if (k.startsWith(prefix)) segs.delete(k);
  for (const s of segments) {
    const k = lineKey(port, s.id);
    segs.set(k, { src: s.src, out: s.out || {} });
    kept.push(k);
  }
  return kept;
}

/**
 * What the recording pill shows, most important first: engine problems, then whether a meeting
 * is running, then mute, then the input, then a long silence. `engine`: "ready" | "loading" |
 * "engine-down"; `input`: "listening" | "no-input" | null (not reported yet); `quiet`: nothing
 * has passed the noise gate for a long time (see isQuiet).
 */
export function pillState({ engine, input, meeting, muted, quiet = false }) {
  if (engine === "engine-down") return "engine-down";
  if (engine !== "ready") return "loading";
  if (!meeting) return "idle";
  if (muted) return "muted";
  if (input === "no-input") return "no-input";
  if (input !== "listening") return "loading";
  return quiet ? "quiet" : "listening";
}

/** Nothing has passed the noise gate since `lastOpenMs` for `limitMs` (20 s by default). */
export function isQuiet(lastOpenMs, nowMs, limitMs = 20000) {
  return nowMs - lastOpenMs >= limitMs;
}

// ---------------------------------------------------------------- settings window

/** Inputs for the picker: the computer's own microphones last (they would hear the interpreter). */
export function sortInputs(devices) {
  return [...devices.filter((d) => !d.is_builtin), ...devices.filter((d) => d.is_builtin)];
}

/** Where a level in dBFS sits on the settings meter, 0..100 (percent): -60 dBFS left, 0 right. */
export function meterPos(db) {
  return Math.max(0, Math.min(100, ((db + 60) / 60) * 100));
}

const RATINGS = {
  good: "Good",
  usable: "Usable",
  poor: "Poor: move the microphone closer or use the sound desk feed.",
};

/** What a calibration's rating means, for the interpreter. */
export function ratingText(rating) {
  return RATINGS[rating] || "";
}

/** Gain for display: "+6.0 dB", "-3.5 dB". */
export function fmtDb(db) {
  return (db > 0 ? "+" : "") + db.toFixed(1) + " dB";
}

/** A level or threshold: "-54 dBFS". */
export function fmtDbfs(db) {
  return Math.round(db) + " dBFS";
}

/**
 * Subscribers that also get the last value when they subscribe late. Settings pages register
 * from their own modules, which can run after the shell has already answered get_settings.
 */
export function replayList() {
  const fns = [];
  let last, has = false;
  return {
    add(fn) { fns.push(fn); if (has) fn(last); },
    emit(v) { last = v; has = true; for (const fn of fns) fn(v); },
  };
}

// Meter zones, as on most level meters: green is normal speech, yellow is loud, red is near clipping.
const YELLOW_DB = -18, RED_DB = -6;

/** The meter zone a level in dBFS falls in. */
export function meterZone(db) {
  return db >= RED_DB ? "red" : db >= YELLOW_DB ? "yellow" : "green";
}

/** CSS gradient for the meter, laid out on the meter's own scale (see meterPos). */
export function meterGradient() {
  const y = meterPos(YELLOW_DB), r = meterPos(RED_DB);
  return `linear-gradient(to right, var(--meter-green) 0% ${y}%, var(--meter-yellow) ${y}% ${r}%, var(--meter-red) ${r}% 100%)`;
}

// The scripture panel's share of the window, kept so neither column disappears (as the shell does).
const SIDE_MIN = 0.25, SIDE_MAX = 0.7;

/** The panel's share of the window when the divider is dropped at `x` px in a window `total` px wide. */
export function sideFraction(x, total) {
  if (!(total > 0)) return 0.5;
  return Math.min(SIDE_MAX, Math.max(SIDE_MIN, (total - x) / total));
}

// ---------------------------------------------------------------- glossary page

const ORIGIN = { built_in: "Built in", added: "Added by you", changed: "Changed by you", turned_off: "Turned off",
  this_meeting: "This meeting" };

/** The small tag beside a term in the glossary list. */
export function originLabel(origin) {
  return ORIGIN[origin] || "";
}

/** English as the glossary matches it: case, hyphens and spacing do not matter. */
const loose = (s) => spaced(s).toLowerCase();

/** Hyphens and spacing do not matter; capitals still do (for case-sensitive terms). */
const spaced = (s) => straight(s).replace(/[\s\-‐–]+/g, " ").trim();

/** A Mac turns ' into ’ while typing; the speech recognizer writes '. */
const straight = (s) => String(s || "").replace(/[‘’ʼ]/g, "'");

/** Does a glossary row match the search box? Any English variant, either script, or the note. */
export function matchesSearch(row, q) {
  const k = loose(q);
  if (!k) return true;
  return [...row.en, row.zh_hant, row.zh_hans_auto, row.zh_hans, row.note, originLabel(row.origin)]
    .some((v) => loose(v).includes(k));
}

/** The list's order: this meeting's terms, then the newest edits, then the rest by first English. */
export function sortRows(rows) {
  const first = (r) => (r.en[0] || "").toLowerCase();
  const meeting = (r) => (r.origin === "this_meeting" ? 0 : 1);
  return [...rows].sort((a, b) => meeting(a) - meeting(b) ||
    (b.updated || "").localeCompare(a.updated || "") || first(a).localeCompare(first(b)));
}

/**
 * The glossary entry to save from the form. `row` is the term being changed (null for a new one):
 * its id and hidden values are kept; a new term gets plain defaults and no id (the engine makes it).
 */
export function formToEntry(form, row) {
  const en = [], seen = new Set();
  for (const v of [form.english, ...(form.others || [])]) {
    const t = straight(v).trim();
    if (t && !seen.has(loose(t))) { seen.add(loose(t)); en.push(t); }
  }
  const hidden = row
    ? { id: row.id, category: row.category, always: row.always, case_sensitive: row.case_sensitive,
        review: row.review, es: row.es, zh_hans: row.zh_hans }
    : { category: "term", always: false, case_sensitive: false, review: false };
  return { ...hidden, en, zh_hant: String(form.chinese || "").trim(), note: String(form.note || "").trim() };
}

/** The form's boxes for a glossary row. */
export function entryToForm(row) {
  return { english: row.en[0] || "", others: row.en.slice(1), chinese: row.zh_hant, note: row.note };
}

/**
 * The active term (not turned off, not `selfId`) that already has this English, or null.
 * Compared as the engine matches speech: a case-sensitive term only clashes with the same capitals.
 */
export function findDuplicate(rows, english, selfId) {
  if (!loose(english)) return null;
  const same = (r, v) => (r.case_sensitive ? spaced(v) === spaced(english) : loose(v) === loose(english));
  return rows.find((r) => r.id !== selfId && r.origin !== "turned_off" && r.en.some((v) => same(r, v))) || null;
}

const count = (n, one, many) => `${n} ${n === 1 ? one : many}`;

/** One or two sentences saying what an import would do. */
export function importSummary(p) {
  const parts = [];
  if (p.new.length) parts.push(count(p.new.length, "new term", "new terms"));
  if (p.base_changes.length) parts.push(count(p.base_changes.length, "change to a built-in term", "changes to built-in terms"));
  if (p.different.length) parts.push(`${p.different.length} that ${p.different.length === 1 ? "differs" : "differ"} from yours`);
  if (!parts.length) return "This file has nothing new.";
  const list = parts.length === 1 ? parts[0] : parts.slice(0, -1).join(", ") + " and " + parts.at(-1);
  const same = p.same ? ` ${p.same} ${p.same === 1 ? "is" : "are"} the same as yours.` : "";
  return `This file has ${list}.${same}`;
}

/** The form's buttons for a term, by where it came from. */
export function buttonsFor(origin) {
  return { built_in: ["save", "turn_off"], changed: ["save", "restore"], turned_off: ["turn_on"],
           added: ["save", "delete"], this_meeting: [] }[origin] || ["save"];
}

// ---------------------------------------------------------------- review (Settings > Review)

const REVIEW_KEYS = { g: "good", b: "bad", e: "edit", s: "skip", u: "undo", w: "where",
  arrowleft: "prev", arrowright: "next" };

/** What a key press does on the Review page. Nothing while the interpreter is typing a fix,
 * except Escape (cancel the edit); Cmd/Ctrl+Z is undo; other Cmd/Ctrl shortcuts are left alone. */
export function reviewAction(key, { editing = false, meta = false, composing = false } = {}) {
  if (composing) return null;            // a Chinese input method is still picking characters
  const k = (key || "").toLowerCase();
  if (editing) return k === "escape" ? "cancel" : null;
  if (meta) return k === "z" ? "undo" : null;
  return REVIEW_KEYS[k] || null;
}

const GROUPS = { likely: "Likely right", possible: "Possible", doubtful: "Doubtful" };

/** How sure the footnote tool was about a pair. */
export function groupLabel(group) {
  return GROUPS[group] || "";
}

/** The evidence for a footnote pair: in how many chapters the Chinese was found. */
export function foundText(found) {
  return Array.isArray(found) && found.length === 2 ? `Found in ${found[0]} of ${found[1]} chapters` : "";
}

/** The engine calls that take back a decision: remove the term that Good or Edit added, and
 * forget a rejection (Bad, or the original pair an Edit with new English turned down). */
export function undoCalls(last) {
  const unreject = (r) => ({ method: "POST", path: "/api/review/unreject", body: { en: r.en, zh: r.zh } });
  if (last.kind === "bad") return [unreject(last)];
  const calls = [{ method: "DELETE", path: `/api/context/glossary/${encodeURIComponent(last.id)}`, body: undefined }];
  if (last.rejected) calls.push(unreject(last.rejected));
  return calls;
}

/** Keeping an edit whose English differs from the suggestion's would leave the suggestion itself
 * waiting; it is turned down instead, so it never comes back. */
export function rejectsOriginal(item, english) {
  return loose(english) !== loose(item.en);
}

/** Settings > Display > Translation model: the buttons, from the engine's GET /api/model. */
export function modelButtons({ model, choices }, loading) {
  return choices.map((c) => ({
    id: c.id,
    label: c.id === loading ? `${c.name}…` : c.name,
    on: c.id === model,
    disabled: !!loading || !c.installed,
    title: c.installed ? c.id : `Not installed. In a terminal: ollama pull ${c.pull}`,
  }));
}
