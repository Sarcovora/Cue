// Settings window: Audio, Display, About. Every change is sent to the shell as a patch of the
// keys it touches (update_settings); the shell tells every window (settings-changed).
import { replayList } from "./lib.js";

const TAURI = window.__TAURI__;
const invoke = (cmd, args) => (TAURI ? TAURI.core.invoke(cmd, args) : Promise.reject("no shell"));
const listen = (ev, fn) => (TAURI ? TAURI.event.listen(ev, (e) => fn(e.payload)) : null);
const $ = (id) => document.getElementById(id);

let S = null;   // the settings as the shell last reported them

export function patch(p) {
  return invoke("update_settings", { patch: p }).then((s) => { S = s; render(); return s; })
    .catch((e) => console.error("update_settings", e));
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
function applyTheme() {
  if (S.theme === "light" || S.theme === "dark") document.documentElement.dataset.theme = S.theme;
  else delete document.documentElement.dataset.theme;
}

function seg(id, value) {
  $(id).querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.v === value));
}

// pages that subscribe after the settings arrived get them at once (their modules load later)
const renderers = replayList();
export function onRender(fn) { renderers.add(fn); }

function render() {
  if (!S) return;
  applyTheme();
  seg("theme", S.theme);
  seg("script", S.script);
  seg("profile", S.profile);
  $("size").value = S.text_size;
  $("sizeVal").textContent = S.text_size + " px";
  const sample = $("sample");
  sample.style.fontSize = S.text_size + "px";
  sample.classList.toggle("hans", S.script === "hans");
  sample.textContent = S.script === "hans" ? "这就是神的经纶，" : "這就是神的經綸，";
  $("english").checked = S.show_english;
  $("panel").checked = S.scripture_panel;
  renderers.emit(S);
}

$("theme").onclick = (e) => { const v = e.target.dataset?.v; if (v) patch({ theme: v }); };
$("profile").onclick = (e) => { const v = e.target.dataset?.v; if (v) patch({ profile: v }); };
$("script").onclick = (e) => { const v = e.target.dataset?.v; if (v) patch({ script: v }); };
$("size").oninput = () => {
  $("sizeVal").textContent = $("size").value + " px";
  $("sample").style.fontSize = $("size").value + "px";
};
$("size").onchange = () => patch({ text_size: +$("size").value });
$("english").onchange = () => patch({ show_english: $("english").checked });
$("panel").onchange = () => patch({ scripture_panel: $("panel").checked });

// ---------------------------------------------------------------- about
if (TAURI?.app?.getVersion) TAURI.app.getVersion().then((v) => { $("version").textContent = "Cue " + v; });

// ---------------------------------------------------------------- start
listen("settings-changed", (s) => { S = s; render(); });
export const ready = invoke("get_settings").then((s) => { S = s; render(); }).catch(() => {});
export const current = () => S;
show();

