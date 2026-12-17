// Pure helpers for the main window. No DOM here, so they can be tested with `node --test`.

/** Height in px of one recording-pill bar for a level 0..1 (Handy's overlay formula). */
export function barHeight(v) {
  return Math.max(3, Math.min(18, 3 + Math.pow(Math.max(0, v), 0.7) * 15));
}

/** Smooth bar levels over time: keep 70% of the previous value. */
export function smooth(prev, next) {
  return next.map((x, i) => (prev[i] ?? 0) * 0.7 + x * 0.3);
}

const LABELS = {
  hant: { idle: "未開始", loading: "載入中", listening: "聆聽中", muted: "已靜音", "no-input": "沒有聲音", "engine-down": "引擎已停止" },
  hans: { idle: "未开始", loading: "载入中", listening: "聆听中", muted: "已静音", "no-input": "没有声音", "engine-down": "引擎已停止" },
};

/** The word shown in the recording pill for a state, in the reader's script. */
export function pillLabel(state, script) {
  return (LABELS[script] || LABELS.hant)[state] || "";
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
 * is running, then mute, then the input. `engine`: "ready" | "loading" | "engine-down";
 * `input`: "listening" | "no-input" | null (not reported yet).
 */
export function pillState({ engine, input, meeting, muted }) {
  if (engine === "engine-down") return "engine-down";
  if (engine !== "ready") return "loading";
  if (!meeting) return "idle";
  if (muted) return "muted";
  if (input === "no-input") return "no-input";
  return input === "listening" ? "listening" : "loading";
}
