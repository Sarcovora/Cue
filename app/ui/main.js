// Main window: the interpreter's teleprompter (layout A). Talks to the engine's event feed
// (docs/protocol.md) and to the Rust shell through Tauri commands and events.
import { sideFraction, barHeight, smooth, pillLabel, lineKey, applySnapshot, pillState as statePill, isQuiet } from "./lib.js";

const TAURI = window.__TAURI__;
const invoke = (cmd, args) => (TAURI ? TAURI.core.invoke(cmd, args) : Promise.reject("no shell"));
const listen = (ev, fn) => (TAURI ? TAURI.event.listen(ev, (e) => fn(e.payload)) : null);
const $ = (id) => document.getElementById(id);

// ---------------------------------------------------------------- settings
const S = { script: "hant", text_size: 34, show_english: true, scripture_panel: true, side_width: 0.5, theme: "system",
  profile: "balanced" };

function applySettings() {
  document.body.style.setProperty("--size", S.text_size + "px");
  document.body.classList.toggle("nosrc", !S.show_english);
  document.body.classList.toggle("side", S.scripture_panel);
  document.body.style.setProperty("--side", S.side_width);
  if (S.theme === "light" || S.theme === "dark") document.documentElement.dataset.theme = S.theme;
  else delete document.documentElement.dataset.theme;
  document.documentElement.lang = S.script === "hans" ? "zh-Hans" : "zh-Hant";
  document.querySelectorAll("#scriptSel button").forEach((b) => b.classList.toggle("on", b.dataset.s === S.script));
  $("srcBtn").classList.toggle("on", S.show_english);
  $("sideBtn").classList.toggle("on", S.scripture_panel);
  for (const id of nodes.keys()) render(id);
  renderSide();
  renderMeeting();
}

/** Send only the keys this window changed, so a change made in Settings is never undone. */
function saveSettings(...keys) {
  const patch = {};
  for (const k of keys) patch[k] = S[k];
  invoke("update_settings", { patch }).catch(() => {});
}

function takeSettings(s) {
  const pace = S.profile;
  for (const k of Object.keys(S)) if (k in s) S[k] = s[k];
  applySettings();
  if (S.profile !== pace) sendProfile();
}

/** The engine keeps the translation pace (Settings > Display) only while it runs: send it on
 * every connection and whenever it changes. The engine switches it live, mid-meeting. */
function sendProfile() {
  if (!engine) return;
  fetch(`http://127.0.0.1:${engine.port}/api/profile?token=${encodeURIComponent(engine.token)}`,
    { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ profile: S.profile }) }).catch(() => {});
}
listen("settings-changed", takeSettings);

// ---------------------------------------------------------------- recording pill
const pill = { engine: "loading", reason: "", input: null, builtin: false, bars: new Array(9).fill(0),
  lastOpen: Date.now() };   // when sound last passed the noise gate
const meeting = { active: false, muted: false };

function pillState() {
  const quiet = isQuiet(pill.lastOpen, Date.now());
  return statePill({ engine: pill.engine, input: pill.input, meeting: meeting.active, muted: meeting.muted, quiet });
}

function renderPill() {
  const el = $("pill"), state = pillState();
  el.dataset.state = state;
  el.classList.toggle("builtin", state === "listening" && pill.builtin);
  const label = state === "listening" && pill.builtin ? "Built-in mic" : pillLabel(state);
  el.querySelector(".label").textContent = label;
  el.title = state === "listening" && pill.builtin
    ? "The built-in microphone will hear your own voice. Use the meeting microphone feed."
    : state === "quiet" ? "Nothing above the noise gate for 20 s. Check the input and the gate in Settings."
    : state === "engine-down" ? `${pill.reason || "The engine stopped."} Click to start it again.` : "";
}

function renderMeeting() {
  const b = $("meetBtn");
  b.textContent = meeting.active ? "End meeting" : "Start meeting";
  b.title = meeting.active ? "End meeting: close the microphone" : "Start meeting: clear the screen and open the microphone";
  b.classList.toggle("end", meeting.active);
  const m = $("muteBtn");
  m.disabled = !meeting.active;
  m.setAttribute("aria-pressed", String(meeting.muted));
  m.title = m.ariaLabel = meeting.muted ? "Unmute" : "Mute";
  renderPill(); renderBars();
}

function renderBars() {
  const bars = $("pill").querySelectorAll(".wave i");
  const live = ["listening", "quiet"].includes(pillState());
  bars.forEach((b, i) => { b.style.height = (live ? barHeight(pill.bars[i]) : 3) + "px"; });
}

listen("engine-state", (st) => {
  // "exited" is followed by "starting" (automatic restart) or "failed" (with the reason)
  pill.engine = st.state === "ready" ? "ready" : st.state === "failed" ? "engine-down" : "loading";
  pill.reason = st.reason || "";
  renderPill(); renderBars();
});
function takeInputState(st) {
  pill.input = !st || st.state === "closed" ? null : st.state === "listening" ? "listening" : "no-input";
  pill.builtin = !!(st && st.builtin);
  renderPill(); renderBars();
}
listen("input-state", takeInputState);
invoke("get_input_state").then(takeInputState).catch(() => {});

function takeMeeting(m) {
  // the silence clock starts again at Start meeting and at unmute
  if ((m.active && !meeting.active) || (meeting.muted && !m.muted)) pill.lastOpen = Date.now();
  Object.assign(meeting, m);
  renderMeeting();
}
listen("meeting-state", takeMeeting);
listen("audio-level", (lv) => {
  if (lv.gate_open) pill.lastOpen = Date.now();
  pill.bars = smooth(pill.bars, lv.bars.map((x) => x));
  renderBars();
});
setInterval(() => { if (meeting.active) renderPill(); }, 1000);   // "No sound" after 20 s

$("pill").onclick = () => {
  if (pill.engine !== "engine-down") return;
  pill.engine = "loading"; renderPill();
  invoke("restart_engine").catch(() => {});
};

// ---------------------------------------------------------------- feed
const KEEP = 60;
const feed = $("feed"), partialEl = $("partial");
const segs = new Map(), nodes = new Map();   // keyed by lineKey(engine port, engine id)
let order = [];                               // keys in screen order
let port = 0;                                 // the engine run we are connected to
let targets = ["zh"];

function textFor(seg) {
  const o = seg.out[targets[0]];
  if (!o) return { text: "", done: false, error: null };
  const t = targets[0] === "zh" && S.script === "hans" ? (o.hans ?? o.text) : o.text;
  return { text: t || "", done: !!o.done, error: o.error || null };
}

function ensureNode(id) {
  let el = nodes.get(id);
  if (el) return el;
  el = document.createElement("div");
  el.className = "line";
  const tx = document.createElement("div"); tx.className = "tx";
  const src = document.createElement("div"); src.className = "src";
  el.append(tx, src);
  feed.appendChild(el);
  nodes.set(id, el);
  while (nodes.size > KEEP) {
    const [oldId, oldEl] = nodes.entries().next().value;
    oldEl.remove(); nodes.delete(oldId); segs.delete(oldId);
    order = order.filter((k) => k !== oldId);
  }
  return el;
}

function render(id) {
  const seg = segs.get(id); if (!seg) return;
  const el = ensureNode(id);
  const { text, done, error } = textFor(seg);
  el.firstChild.textContent = text || "…";
  el.firstChild.className = "tx " + (targets[0] === "zh" ? (S.script === "hans" ? "zh-hans" : "zh-hant") : "");
  el.lastChild.textContent = seg.src;
  el.classList.toggle("pending", !text);
  el.classList.toggle("done", done);
  el.classList.toggle("err", !!error);
}

function markLive() {
  const ids = [...nodes.keys()];
  ids.forEach((id, i) => {
    const el = nodes.get(id);
    el.classList.toggle("live", i >= ids.length - 2);
    el.classList.toggle("old", i < ids.length - 8);
  });
}

const nearBottom = () => feed.scrollHeight - feed.scrollTop - feed.clientHeight < 200;
const scrollDown = (force) => { if (force || nearBottom()) feed.scrollTop = feed.scrollHeight; };

// ---------------------------------------------------------------- 經文 panel with preloaded pages
const SITE = "https://www.recoveryversion.com.tw/";
const POOL_MAX = 5, READY_MS = 900;   // their page needs ~2.5 s; keep chapters loaded ahead
const pool = new Map();               // chapter url -> {frame, url, used}
const chapterOf = (url) => url.split("?")[0];
let refList = [], shownUrl = "";

function refLabel(ev) { return S.script === "hans" ? ev.zh.hans : ev.zh.text; }

function makeFrame(url) {
  const f = document.createElement("iframe");
  f.title = "聖經恢復本"; f.referrerPolicy = "no-referrer";
  f.setAttribute("sandbox", "allow-scripts allow-same-origin allow-popups");
  const slot = { frame: f, url, used: Date.now() };
  f.src = url;
  $("frames").appendChild(f);
  return slot;
}

function trimPool() {
  const shownCh = chapterOf(shownUrl);
  const idle = [...pool.entries()].filter(([ch]) => ch !== shownCh).sort((a, b) => a[1].used - b[1].used);
  while (pool.size > POOL_MAX && idle.length) { const [ch, s] = idle.shift(); s.frame.remove(); pool.delete(ch); }
}

function preload(url) {
  if (!S.scripture_panel || !url || !url.startsWith(SITE)) return;
  const ch = chapterOf(url), slot = pool.get(ch);
  if (slot) { slot.used = Date.now(); return; }
  pool.set(ch, makeFrame(url)); trimPool();
}

function reveal(slot) { for (const s of pool.values()) s.frame.classList.toggle("shown", s === slot); }

function showRef(ev) {
  shownUrl = ev.url;
  const ch = chapterOf(ev.url);
  let slot = pool.get(ch);
  if (!slot) { slot = makeFrame(ev.url); pool.set(ch, slot); }
  else if (slot.url !== ev.url) {        // chapter ready: show it now, swap in the exact verse later
    const next = makeFrame(ev.url);
    next.frame.addEventListener("load", () => setTimeout(() => {
      if (pool.get(ch) !== slot || chapterOf(shownUrl) !== ch) { next.frame.remove(); return; }
      pool.set(ch, next); slot.frame.remove();
      if (shownUrl === ev.url) reveal(next);
    }, READY_MS));
  }
  slot.used = Date.now(); reveal(slot); trimPool(); renderSide();
}

function addRef(ev) {
  if (!ev || !ev.url || !ev.url.startsWith(SITE)) return;
  refList = [ev, ...refList.filter((r) => r.ref !== ev.ref)].slice(0, 30);
  showRef(ev);
}

function renderSide() {
  const cur = refList.find((r) => r.url === shownUrl);
  const curEl = $("curRef"); curEl.textContent = "";
  if (cur) {
    const a = document.createElement("a");
    a.href = cur.url; a.target = "_blank"; a.rel = "noopener noreferrer";
    if (TAURI) a.onclick = (e) => { e.preventDefault(); invoke("open_reference", { url: cur.url }).catch(() => {}); };
    a.textContent = refLabel(cur) + " ↗";
    curEl.appendChild(a);
  }
  const box = $("refs"); box.textContent = "";
  for (const r of refList) {
    const b = document.createElement("button");
    b.textContent = refLabel(r); b.classList.toggle("on", r.url === shownUrl);
    b.onclick = () => showRef(r);
    box.appendChild(b);
  }
  $("sideEmpty").style.display = refList.length ? "none" : "";
  $("frames").style.display = refList.length ? "block" : "none";
}

// ---------------------------------------------------------------- engine events
function handle(ev) {
  const stick = nearBottom();
  switch (ev.type) {
    case "hello": targets = ev.targets || ["zh"]; break;
    case "snapshot":
      // merge: lines from before an engine restart stay on screen (only "clear" wipes it)
      order = applySnapshot(order, segs, port, ev.segments);
      for (const [k, el] of nodes) if (!segs.has(k)) { el.remove(); nodes.delete(k); }
      for (const k of order) render(k);
      partialEl.textContent = ev.partial || "";
      if (ev.scripture && !refList.some((r) => r.ref === ev.scripture.ref)) addRef(ev.scripture);
      markLive(); scrollDown(true);
      return;
    case "segment": {
      const k = lineKey(port, ev.id);
      segs.set(k, { src: ev.src, out: {} }); order.push(k); render(k); markLive(); break;
    }
    case "delta": {
      const k = lineKey(port, ev.id), s = segs.get(k); if (!s) return;
      if (ev.src) s.src = ev.src;               // a line that grows (pace "flow")
      s.out[ev.target] = { text: ev.text, hans: ev.hans, done: ev.done, error: ev.error };
      if (ev.target === targets[0]) render(k);
      break;
    }
    case "partial": partialEl.textContent = ev.text; break;
    case "scripture": addRef(ev); (ev.near || []).forEach(preload); break;
    case "scripture_preload": (ev.urls || []).forEach(preload); break;
    case "clear":
      feed.textContent = ""; nodes.clear(); segs.clear(); order = []; refList = []; shownUrl = "";
      for (const s of pool.values()) s.frame.remove();
      pool.clear(); renderSide(); partialEl.textContent = ""; break;
  }
  if (stick) scrollDown(true);
}

// ---------------------------------------------------------------- connection
// The shell tells us the engine's port and token (engine_info). In a plain browser, for testing,
// they can be given as ?port=…&token=…. Until either is known the pill shows "loading".
async function engineInfo() {
  const qs = new URLSearchParams(location.search);
  if (qs.get("port")) return { port: +qs.get("port"), token: qs.get("token") || "" };
  try { return await invoke("engine_info"); } catch { return null; }
}

let engine = null;   // {port, token} of the engine we are connected to

async function connect() {
  const info = await engineInfo();
  if (!info) { setTimeout(connect, 1000); return; }
  if (!TAURI) { pill.engine = "ready"; renderPill(); }
  port = info.port; engine = info;
  const ws = new WebSocket(`ws://127.0.0.1:${info.port}/ws?token=${encodeURIComponent(info.token)}`);
  ws.onopen = sendProfile;
  ws.onmessage = (e) => { try { handle(JSON.parse(e.data)); } catch (err) { console.error(err); } };
  ws.onclose = () => setTimeout(connect, 1000);     // engine restarted: ask for the new port
  ws.onerror = () => ws.close();
}

// ---------------------------------------------------------------- controls
document.querySelectorAll("#scriptSel button").forEach((b) =>
  (b.onclick = () => { S.script = b.dataset.s; applySettings(); saveSettings("script"); }));
$("smaller").onclick = () => { S.text_size = Math.max(16, S.text_size - 3); applySettings(); saveSettings("text_size"); };
$("bigger").onclick = () => { S.text_size = Math.min(80, S.text_size + 3); applySettings(); saveSettings("text_size"); };
$("srcBtn").onclick = () => { S.show_english = !S.show_english; applySettings(); saveSettings("show_english"); };
$("meetBtn").onclick = async () => {
  const b = $("meetBtn"); b.disabled = true;
  try {
    if (!meeting.active && engine) {
      // a new meeting starts with a clean screen (what was shown last time is not kept)
      await fetch(`http://127.0.0.1:${engine.port}/api/clear?token=${encodeURIComponent(engine.token)}`,
        { method: "POST" }).catch(() => {});
    }
    takeMeeting(await invoke(meeting.active ? "end_meeting" : "start_meeting"));
  } catch { /* the shell reports state through events too */ }
  b.disabled = false; renderMeeting();
};
$("muteBtn").onclick = async () => {
  try { takeMeeting(await invoke("set_muted", { muted: !meeting.muted })); } catch {}
  renderMeeting();
};
$("sideBtn").onclick = () => { S.scripture_panel = !S.scripture_panel; applySettings(); saveSettings("scripture_panel"); };
$("gear").onclick = () => invoke("open_settings", { section: null }).catch((e) => console.error(e));

invoke("get_settings").then(takeSettings).catch(() => applySettings());
invoke("meeting_state").then(takeMeeting).catch(() => {});
renderMeeting();
connect();

// ---------------------------------------------------------------- scripture divider
// Drag to resize the panel; the width is saved once, when the divider is let go.
$("divider").addEventListener("pointerdown", (e) => {
  e.preventDefault();   // no text selection while dragging
  const div = $("divider");
  div.setPointerCapture(e.pointerId);
  div.classList.add("drag");
  document.body.classList.add("dragging");
  const move = (ev) => {
    S.side_width = sideFraction(ev.clientX, $("wrap").clientWidth);
    document.body.style.setProperty("--side", S.side_width);
  };
  const up = () => {
    div.removeEventListener("pointermove", move);
    div.classList.remove("drag");
    document.body.classList.remove("dragging");
    saveSettings("side_width");
  };
  div.addEventListener("pointermove", move);
  div.addEventListener("pointerup", up, { once: true });
  div.addEventListener("pointercancel", up, { once: true });
});
