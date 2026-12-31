// Settings window: Audio, Display, About. Every change is sent to the shell as a patch of the
// keys it touches (update_settings); the shell tells every window (settings-changed).
import { replayList } from "./lib.js";
import { offlineMessage, settingsSync, settingsProblem } from "./scripture.js";

const TAURI = window.__TAURI__;
const invoke = (cmd, args) => (TAURI ? TAURI.core.invoke(cmd, args) : Promise.reject("no shell"));
const listen = (ev, fn) => (TAURI ? TAURI.event.listen(ev, (e) => fn(e.payload)) : null);
const $ = (id) => document.getElementById(id);

const sync = settingsSync((p) => invoke("update_settings", { patch: p }), () => render());
let loadFailed = false;

/** Save a change. Gives null when it was not saved: the page then shows the saved settings again. */
export function patch(p) {
  return sync.save(p).catch((e) => { console.error("update_settings", e); return null; });
}

// ---------------------------------------------------------------- sections
const SECTIONS = ["audio", "display", "glossary", "review", "about"];
let section = "";
const onSection = [];   // callbacks (section, visible) for pages that run something while shown

function show() {
  const want = location.hash.slice(1);
  section = SECTIONS.includes(want) ? want : "audio";
  for (const s of SECTIONS) $(s).hidden = s !== section;
  document.querySelectorAll("#side a").forEach((a) => a.classList.toggle("on", a.dataset.section === section));
  notify();
}
function notify() { for (const fn of onSection) fn(section, document.visibilityState === "visible"); }
window.addEventListener("hashchange", show);
document.addEventListener("visibilitychange", notify);
export function whenShown(fn) { onSection.push(fn); fn(section, document.visibilityState === "visible"); }

// ---------------------------------------------------------------- display
function applyTheme(S) {
  if (S.theme === "light" || S.theme === "dark") document.documentElement.dataset.theme = S.theme;
  else delete document.documentElement.dataset.theme;
}

function seg(id, value) {
  $(id).querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.v === value));
}

// pages that subscribe after the settings arrived get them at once (their modules load later)
const renderers = replayList();
export function onRender(fn) { renderers.add(fn); }

const SWITCHES = ["english", "panel", "offline", "offlineNotes", "cues", "unload"];

function renderProblem() {
  const p = settingsProblem({ settings: current(), loadFailed, saveFailed: sync.failed() });
  $("settingsProblem").hidden = !p;
  $("problemTitle").textContent = p?.title || "";
  $("problemText").textContent = p?.text || "";
  $("problemRecover").hidden = p?.kind !== "damaged";
  $("problemRetry").hidden = p?.kind !== "load";
  $("problemOk").hidden = p?.kind !== "save";
}

function render() {
  const saved = current();
  renderProblem();
  for (const id of SWITCHES) {          // a switch says nothing until there are settings to show
    $(id).disabled = !saved;
    if (!saved) $(id).checked = false;
  }
  if (!saved) {
    $("scriptureSize").disabled = $("scriptureNoteStyle").disabled = true;
    return;
  }
  const S = sync.shown(), damaged = !!saved.settings_damaged;
  applyTheme(S);
  seg("theme", S.theme);
  seg("script", S.script);
  seg("profile", S.profile);
  $("size").value = S.text_size;
  $("scriptureSize").value = S.scripture_size ?? 26;
  previewSize("size", "sample");
  previewSize("scriptureSize", "scriptureSample");
  const sample = $("sample");
  sample.classList.toggle("hans", S.script === "hans");
  sample.textContent = S.script === "hans" ? "这就是神的经纶，" : "這就是神的經綸，";
  $("english").checked = S.show_english;
  $("panel").checked = S.scripture_panel;
  renderUnload(saved);
  const pending = sync.pending("scripture_offline");
  $("offline").checked = !damaged && saved.scripture_offline;
  $("offline").disabled = damaged || pending;
  $("offlinePending").textContent = !pending ? ""
    : damaged ? "Saving… Scripture remains closed until the choice is saved."
    : saved.scripture_offline ? "Saving… Offline scripture is still on. The publisher's pages remain blocked."
    : "Saving… Offline scripture is still off. The publisher's pages may still load.";
  $("offlineNotes").checked = S.scripture_notes;
  const offlineUnavailable = damaged || !saved.scripture_offline;
  $("offlineNotes").disabled = offlineUnavailable;
  $("scriptureSize").disabled = offlineUnavailable;
  $("scriptureNoteStyle").disabled = offlineUnavailable || !S.scripture_notes;
  $("scriptureNoteStyle").value = S.scripture_note_style === "inline" ? "inline" : "tooltip";
  const want = damaged ? "damaged" : saved.scripture_offline;
  if (want !== statusFor) { statusFor = want; offlineStatus(); }
  renderers.emit(S);
}

// Free model memory when Cue quits: nobody sees it happen, so the page says what is really saved.
let unloadSaving = false;
let unloadNoted = null;   // the saved value the message under the switch is about

function unloadNote(text, err = false) {
  $("unloadStatus").textContent = text;
  $("unloadStatus").classList.toggle("err", err);
}

function renderUnload(S) {
  if (unloadSaving) return;   // the switch keeps the hand's value until the shell answers
  $("unload").checked = S.unload_on_quit;
  if (unloadNoted !== null && unloadNoted !== S.unload_on_quit) { unloadNoted = null; unloadNote(""); }
}

$("unload").onchange = async () => {
  const box = $("unload");
  if (unloadSaving) { box.checked = !box.checked; return; }   // one save at a time
  if (!current()) { box.checked = false; return unloadNote("Could not read the saved setting, so it cannot be changed now.", true); }
  const want = box.checked;
  unloadSaving = true;
  unloadNote("Saving…");
  let error = null;
  try { await sync.save({ unload_on_quit: want }); }
  catch (e) { error = e; }
  unloadSaving = false;
  const S = current();
  unloadNoted = S.unload_on_quit;
  renderUnload(S);
  if (error !== null) unloadNote(`Could not save: ${error?.message ?? error}. Still ${S.unload_on_quit ? "on" : "off"}.`, true);
  else unloadNote(S.unload_on_quit ? "Saved. Cue will try to free the model's memory when it quits, if the translator is ready." : "Saved. Cue will leave the model loaded when it quits.");
};

$("recoverOnline").onclick = () => patch({ scripture_offline: false });
$("recoverOffline").onclick = () => patch({ scripture_offline: true });
$("problemRetry").onclick = () => { sync.dismiss(); load(); };   // an older failed save is no news after this
$("problemOk").onclick = () => sync.dismiss();

$("theme").onclick = (e) => { const v = e.target.dataset?.v; if (v) patch({ theme: v }); };
$("profile").onclick = (e) => { const v = e.target.dataset?.v; if (v) patch({ profile: v }); };
$("script").onclick = (e) => { const v = e.target.dataset?.v; if (v) patch({ script: v }); };
function previewSize(id, sample) {
  const value = $(id).value;
  $(id + "Val").textContent = value + " px";
  $(sample).style.fontSize = value + "px";
  $(id).setAttribute("aria-valuetext", value + " pixels");
}
$("scriptureSize").oninput = () => previewSize("scriptureSize", "scriptureSample");
$("scriptureSize").onchange = () => {
  if ($("scriptureSize").disabled) return render();
  return patch({ scripture_size: +$("scriptureSize").value });
};
$("size").oninput = () => previewSize("size", "sample");
$("size").onchange = () => patch({ text_size: +$("size").value });
$("english").onchange = () => patch({ show_english: $("english").checked });
$("panel").onchange = () => patch({ scripture_panel: $("panel").checked });
$("offline").onchange = () => {
  if ($("offline").disabled) return render();
  return patch({ scripture_offline: $("offline").checked });
};
$("offlineNotes").onchange = () => patch({ scripture_notes: $("offlineNotes").checked });
$("scriptureNoteStyle").onchange = () => {
  if ($("scriptureNoteStyle").disabled) return render();
  return patch({ scripture_note_style: $("scriptureNoteStyle").value });
};

/** Whether this computer has a usable offline copy: looked up when the page is shown and when the
 * switch changes, since the copy is installed outside the app. Not looked at while the settings
 * are unknown or damaged. Only the newest answer is shown. */
let statusFor = null, statusTurn = 0;
function offlineStatus() {
  const mine = ++statusTurn, saved = current();
  if (!saved || saved.settings_damaged) { $("offlineStatus").textContent = ""; return; }
  invoke("offline_scripture_status")
    .then((s) => `The copy on this computer has ${s.verses.toLocaleString("en-US")} verses and ${s.notes.toLocaleString("en-US")} notes.`,
          offlineMessage)
    .then((t) => { if (mine === statusTurn) $("offlineStatus").textContent = t; });
}
whenShown((name, visible) => { if (name === "display" && visible) offlineStatus(); });

// ---------------------------------------------------------------- about
if (TAURI?.app?.getVersion) TAURI.app.getVersion().then((v) => { $("version").textContent = "Cue " + v; });

// ---------------------------------------------------------------- start
/** The settings as the shell last reported them; null while they are not known. */
export function current() { return sync.confirmed(); }
export function checkPublisher(active) {
  return sync.checkPublisher(() => invoke("get_settings"), active);
}
/** The same, with changes still being saved. */
export function shown() { return sync.shown(); }

function load() {
  return invoke("get_settings").then((s) => { loadFailed = false; sync.take(s); },
    () => { loadFailed = true; render(); });
}
listen("settings-changed", (s) => sync.take(s));
render();
export const ready = load();
show();

