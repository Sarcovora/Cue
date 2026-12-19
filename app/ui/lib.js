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
