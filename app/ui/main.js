// Main window: the interpreter's teleprompter (layout A). Talks to the engine's event feed
// (docs/protocol.md) and to the Rust shell through Tauri commands and events.
import { sideFraction, barHeight, smooth, pillLabel, lineKey, applySnapshot, pillState as statePill, isQuiet } from "./lib.js";
import { publisherAllowed, offlineAllowed, parseReference, offlineView, settingsSync, settingsProblem } from "./scripture.js";

const TAURI = window.__TAURI__;
const invoke = (cmd, args) => (TAURI ? TAURI.core.invoke(cmd, args) : Promise.reject("no shell"));
const listen = (ev, fn) => (TAURI ? TAURI.event.listen(ev, (e) => fn(e.payload)) : null);
const $ = (id) => document.getElementById(id);

// ---------------------------------------------------------------- settings
const DEFAULTS = { script: "hant", text_size: 34, show_english: true, scripture_panel: true, side_width: 0.5, theme: "system",
  profile: "flow", scripture_offline: false, scripture_notes: false, scripture_size: 26, scripture_note_style: "tooltip" };
const S = { ...DEFAULTS };   // what is shown: the saved settings with the changes still being saved
const sync = settingsSync((patch) => invoke("update_settings", { patch }), showSettings);
let loadFailed = false;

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
  applyScripture();
  renderSide();
  renderMeeting();
}

/** Change settings from this window: shown at once, and put back if the shell cannot save them.
 * Only the keys changed here are sent, so a change made in Settings is never undone. */
function saveSettings(patch) {
  if (!TAURI) { Object.assign(S, patch); applySettings(); return; }   // a plain browser saves nothing
  sync.save(patch).catch((e) => console.error("update_settings", e));
}

function showSettings() {
  const pace = S.profile, shown = sync.shown();
  for (const k of Object.keys(DEFAULTS)) S[k] = k in shown ? shown[k] : DEFAULTS[k];
  applySettings();
  renderNotice();
  if (S.profile !== pace) sendProfile();
}

/** Trouble with the settings, in a bar under the controls, with the one thing to do about it. */
function renderNotice() {
  const p = settingsProblem({ settings: sync.confirmed(), loadFailed, saveFailed: sync.failed() });
  $("notice").hidden = !p;
  if (!p) return;
  $("noticeText").textContent = p.text;
  const [label, act] = {
    damaged: ["Open Settings", () => invoke("open_settings", { section: "display" }).catch((e) => console.error(e))],
    load: ["Try again", () => { sync.dismiss(); loadSettings(); }],
    save: ["OK", () => sync.dismiss()],
  }[p.kind];
  $("noticeBtn").textContent = label;
  $("noticeBtn").onclick = act;
}

function loadSettings() {
  invoke("get_settings").then((s) => { loadFailed = false; sync.take(s); },
    () => { loadFailed = !!TAURI; showSettings(); });
}

/** The engine keeps the translation pace (Settings > Display) only while it runs: send it on
 * every connection and whenever it changes. The engine switches it live, mid-meeting. */
function sendProfile() {
  if (!engine) return;
  fetch(`http://127.0.0.1:${engine.port}/api/profile?token=${encodeURIComponent(engine.token)}`,
    { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ profile: S.profile }) }).catch(() => {});
}
listen("settings-changed", (s) => sync.take(s));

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
const POOL_MAX = 5, PAGE_TIMEOUT_MS = 15000;
const pool = new Map();               // one exact page per chapter
let retryPage = null;
const chapterOf = (url) => url.split("?")[0];
let refList = [], selectedRef = null;
let cited = null;       // the citation being viewed; selectedRef may be one of its alternatives
let choicesFor = null;  // the citation whose choice buttons are on screen

// Where scripture comes from: "online" (the publisher's pages), "offline" (the database on this
// computer, Settings > Display) or "" while the settings are not known or damaged. Only "online" may touch
// the publisher's site in any way.
let source = "";
let rejectedSettings = null; // A redraw is not a fresh confirmation of publisher access.
let selection = 0;  // invalidate outstanding publisher checks on navigation, source changes and clear
const offline = offlineView({ box: $("offline"),
  load: (book, chapter) => invoke("offline_chapter", { book, chapter }) });
const isShown = (r) => r.ref === selectedRef?.ref; // a range shares its first verse's URL

function applyScripture() {
  $("bigger").disabled = S.text_size >= 128;
  $("smaller").disabled = S.text_size <= 16;
  $("scriptureSmaller").disabled = S.scripture_size <= 16;
  $("scriptureLarger").disabled = S.scripture_size >= 80;
  $("scriptureSizeValue").textContent = S.scripture_size + " px";
  const size = S.scripture_size + "px";
  if (size !== lastScriptureSize) {
    offline.resize(size);
    lastScriptureSize = size;
  }
  offline.setNotes(S.scripture_notes, S.scripture_note_style);
  const saved = sync.confirmed();
  const online = publisherAllowed(saved, !!TAURI) && (!TAURI || saved !== rejectedSettings);
  const next = online ? "online" : offlineAllowed(saved) ? "offline" : "";
  if (next !== source) {
    setSource(next);
    const cur = selectedRef;
    if (cur && source) showRef(cur);
  }
  if (S.scripture_panel && !panelWasOpen) { renderSide(); offline.scroll(); }   // no scrolling while hidden
  if (panelWasOpen && !S.scripture_panel) offline.dismiss();
  panelWasOpen = S.scripture_panel;
}

function setSource(next) {
  if (next !== source) {
    selection++;
    source = next;
    clearPages();
    offline.clear();
    preconnect?.remove(); preconnect = null;
    if (source === "online") {
      preconnect = document.createElement("link");
      preconnect.rel = "preconnect"; preconnect.href = new URL(SITE).origin;
      document.head.appendChild(preconnect);
    }
    renderSide();
  }
}
let panelWasOpen = false, preconnect = null, lastScriptureSize = "";

function refLabel(ev) { return S.script === "hans" ? ev.zh.hans : ev.zh.text; }

function dropPage(ch) {
  const slot = pool.get(ch);
  clearTimeout(slot.timer);
  slot.timer = null;
  slot.frame.remove();
  pool.delete(ch);
}

function clearPages() {
  for (const ch of pool.keys()) dropPage(ch);
  retryPage?.remove(); retryPage = null;
}

function makeFrame(url) {
  const ch = chapterOf(url);
  const f = document.createElement("iframe");
  f.title = "聖經恢復本"; f.referrerPolicy = "no-referrer";
  f.setAttribute("sandbox", "allow-scripts allow-same-origin allow-popups");
  const slot = { frame: f, url, used: Date.now() };
  pool.set(ch, slot);
  function failed() {
    if (pool.get(ch) !== slot || slot.timer == null) return;
    dropPage(ch);
    if (source !== "online" || selectedRef?.url !== url || !f.classList.contains("shown")) return;
    const retry = document.createElement("button");
    retry.textContent = "Page did not load. Try again";
    retry.onclick = () => {
      if (retry === retryPage && source === "online") showRef(selectedRef);
    };
    retryPage = retry;
    $("frames").appendChild(retry);
  }
  f.addEventListener("error", failed);
  f.addEventListener("load", () => { clearTimeout(slot.timer); slot.timer = null; });
  slot.timer = setTimeout(failed, PAGE_TIMEOUT_MS);
  slot.timer.unref?.(); // synthetic DOM tests need not wait for publisher timeouts
  f.src = url;
  $("frames").appendChild(f);
  return slot;
}

function trimPool() {
  const shownCh = chapterOf(selectedRef?.url || "");
  const idle = [...pool.entries()].filter(([ch]) => ch !== shownCh).sort((a, b) => a[1].used - b[1].used);
  while (pool.size > POOL_MAX && idle.length) dropPage(idle.shift()[0]);
}

function preload(url) {
  if (source !== "online" || !S.scripture_panel || !url || !url.startsWith(SITE)) return;
  const ch = chapterOf(url), slot = pool.get(ch);
  if (slot) { slot.used = Date.now(); return; }
  makeFrame(url); trimPool();
}

function reveal(slot) {
  retryPage?.remove(); retryPage = null;
  for (const s of pool.values()) s.frame.classList.toggle("shown", s === slot);
}

async function checkedPages(load, citation = false) {
  const mine = selection, wasOnline = source === "online";
  const current = () => mine === selection;
  const ok = !TAURI || await sync.checkPublisher(() => invoke("get_settings"), current);
  if (!current()) {
    // A concurrent preload can revoke access without changing the requested verse.
    // Never use the old reply: require a fresh check, once, only for that citation.
    if (citation && wasOnline && selection === mine + 1 && !source && rejectedSettings === sync.confirmed()) {
      return checkedPages(load);
    }
    return;
  }
  if (!ok) { rejectedSettings = sync.confirmed(); setSource(""); return; }
  rejectedSettings = null;
  if (!source) setSource("online");
  load();
}

function showRef(ev, near = []) {
  selection++;
  if (retryPage || ev.url !== selectedRef?.url) reveal(null);
  selectedRef = ev;
  renderChoices();                      // mark the tap now, not after the settings check
  if (!publisherAllowed(sync.confirmed(), !!TAURI)) {
    renderSide();                        // first: the box must be on screen to scroll
    const ref = source === "offline" && parseReference(ev);
    if (ref) offline.show(ref); else offline.clear();
    return;
  }
  // Remove the old link while native settings are being checked.
  $("curRef").textContent = refLabel(ev);
  checkedPages(() => {
    showPage(ev);
    near.forEach(preload);
  }, true);
}

// WebKit can report load even for a cross-origin error page.
$("reloadPage").onclick = () => {
  const cur = selectedRef;
  if (!cur || source !== "online") return;
  selection++;
  checkedPages(() => showPage(cur, true));
};

function showPage(ev, fresh = false) {
  const ch = chapterOf(ev.url);
  // Never present another verse as a placeholder, even in the right chapter.
  if (pool.has(ch) && (fresh || pool.get(ch).url !== ev.url)) dropPage(ch);
  const slot = pool.get(ch) || makeFrame(ev.url);
  slot.used = Date.now(); reveal(slot); trimPool(); renderSide();
}

function addRef(ev) {
  if (!ev || !ev.url || !ev.url.startsWith(SITE)) return;
  refList = [ev, ...refList.filter((r) => r.ref !== ev.ref)].slice(0, 30);
  cited = ev;
  showRef(ev, ev.near || []);
}

const isPassage = (url) => typeof url === "string" && !!parseReference({ url });

/** The other passages the speech could mean, in the engine's order. One that is not listed in
 * `alternatives`, has no Chinese label or is not a passage on the publisher's site is left out. */
function choicesOf(ev) {
  const { alternatives, choices } = ev || {};
  if (!Array.isArray(alternatives) || !Array.isArray(choices)) return [];
  return [...new Set(alternatives)].filter((ref) => ref !== ev.ref).flatMap((ref) => {
    const c = choices.find((c) => c?.ref === ref && isPassage(c.url) && c.zh?.text && c.zh.hans);
    return c ? [{ ref, url: c.url, zh: c.zh, near: Array.isArray(c.near) ? c.near.filter(isPassage) : [] }] : [];
  });
}
const sameChoices = (a, b) => JSON.stringify(choicesOf(a)) === JSON.stringify(choicesOf(b));

/** The citation and its alternatives, one tap each. They never enter the history. */
function renderChoices() {
  const box = $("choiceButtons");
  if (choicesFor !== cited) {           // otherwise keep the buttons, and keyboard focus with them
    choicesFor = cited;
    const others = choicesOf(cited);
    box.replaceChildren(...(others.length ? [cited, ...others] : []).map((r) => {
      const b = document.createElement("button");
      b.type = "button";
      b.onclick = () => showRef(r, r === cited ? [] : r.near);
      return Object.assign(b, { passage: r });
    }));
  }
  $("choices").hidden = !box.children.length;
  for (const b of box.children) {
    b.textContent = refLabel(b.passage);
    b.classList.toggle("on", isShown(b.passage));
    b.setAttribute("aria-pressed", String(isShown(b.passage)));
  }
}

function clearScripture() {
  selection++;
  refList = []; selectedRef = cited = null;
  clearPages(); offline.clear(); renderSide();
}

function renderSide() {
  const cur = selectedRef;
  $("scriptureSizes").hidden = source !== "offline";
  $("reloadPage").hidden = !cur || source !== "online";
  const curEl = $("curRef"); curEl.textContent = "";
  if (cur && source !== "online") curEl.textContent = refLabel(cur);
  else if (cur) {
    const a = document.createElement("a");
    a.href = cur.url; a.target = "_blank"; a.rel = "noopener noreferrer";
    if (TAURI) a.onclick = (e) => { e.preventDefault(); invoke("open_reference", { url: cur.url }).catch(() => {}); };
    a.textContent = refLabel(cur) + " ↗";
    curEl.appendChild(a);
  }
  const box = $("refs"); box.textContent = "";
  for (const r of refList) {
    const b = document.createElement("button");
    b.textContent = refLabel(r); b.classList.toggle("on", isShown(r));
    b.onclick = () => { cited = r; showRef(r); };
    box.appendChild(b);
  }
  renderChoices();
  $("sideEmpty").style.display = refList.length ? "none" : "";
  $("frames").style.display = refList.length && source === "online" ? "block" : "none";
  $("offline").style.display = refList.length && source === "offline" ? "block" : "none";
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
      // The first entry is the latest engine citation; manual browsing never reorders it.
      if (ev.scripture === null) clearScripture();
      else if (ev.scripture && (ev.scripture.id !== refList[0]?.id || ev.scripture.ref !== refList[0]?.ref ||
          !sameChoices(ev.scripture, refList[0]))) {
        addRef(ev.scripture);
      }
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
    case "scripture": addRef(ev); break;
    case "scripture_preload":
      if (source === "online" && S.scripture_panel && ev.urls?.length) {
        checkedPages(() => ev.urls.forEach(preload));
      }
      break;
    case "scripture_clear": clearScripture(); return;
    case "clear":
      feed.textContent = ""; nodes.clear(); segs.clear(); order = [];
      clearScripture(); partialEl.textContent = ""; break;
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
  (b.onclick = () => saveSettings({ script: b.dataset.s })));
$("smaller").onclick = () => saveSettings({ text_size: Math.max(16, S.text_size - 3) });
$("bigger").onclick = () => saveSettings({ text_size: Math.min(128, S.text_size + 3) });
$("scriptureSmaller").onclick = () => saveSettings({ scripture_size: Math.max(16, S.scripture_size - 2) });
$("scriptureLarger").onclick = () => saveSettings({ scripture_size: Math.min(80, S.scripture_size + 2) });
$("srcBtn").onclick = () => saveSettings({ show_english: !S.show_english });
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
$("sideBtn").onclick = () => saveSettings({ scripture_panel: !S.scripture_panel });
$("gear").onclick = () => invoke("open_settings", { section: null }).catch((e) => console.error(e));

loadSettings();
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
  let width = S.side_width;   // its own value: settings that arrive during the drag do not replace it
  const move = (ev) => {
    width = sideFraction(ev.clientX, $("wrap").clientWidth);
    document.body.style.setProperty("--side", width);
  };
  const up = () => {
    div.removeEventListener("pointermove", move);
    div.classList.remove("drag");
    document.body.classList.remove("dragging");
    saveSettings({ side_width: width });
  };
  div.addEventListener("pointermove", move);
  div.addEventListener("pointerup", up, { once: true });
  div.addEventListener("pointercancel", up, { once: true });
});
