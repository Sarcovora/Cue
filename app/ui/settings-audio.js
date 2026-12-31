// Settings > Audio: input, level meter with the gate drawn on it, gain, noise gate, room
// calibration, sound cues and Listen live. While this page shows, the shell keeps the input
// open for the meter (monitor mode); nothing is sent to the engine outside a meeting.
import { patch, onRender, whenShown, current, shown } from "./settings.js";
import { sortInputs, meterPos, meterGradient, ratingText, fmtDb, fmtDbfs } from "./lib.js";

const TAURI = window.__TAURI__;
const invoke = (cmd, args) => (TAURI ? TAURI.core.invoke(cmd, args) : Promise.reject("no shell"));
const listen = (ev, fn) => (TAURI ? TAURI.event.listen(ev, (e) => fn(e.payload)) : null);
const $ = (id) => document.getElementById(id);
let listening = false;    // Listen live is playing in the headphones

// ---------------------------------------------------------------- monitor while shown
let monitoring = null;
whenShown((section, visible) => {
  const on = section === "audio" && visible;
  if (on === monitoring) return;
  monitoring = on;
  invoke("set_monitor", { on }).catch(() => {});
  if (on) refreshInputs();
  else resetMeter();
});

// ---------------------------------------------------------------- input
let devices = [];

async function refreshInputs() {
  try { devices = await invoke("list_inputs"); } catch { devices = []; }
  renderInputs();
}

function renderInputs() {
  if (!current()) return;
  const S = shown();                            // also a choice still being saved
  const sel = $("input");
  if (document.activeElement === sel) return;   // never rebuild under an open picker
  sel.textContent = "";
  const add = (value, label) => { const o = document.createElement("option"); o.value = value; o.textContent = label; sel.appendChild(o); };
  add("", "System default");
  for (const d of sortInputs(devices)) add(d.name, d.is_builtin ? `${d.name} (built-in)` : d.name);
  if (S.input_device && !devices.some((d) => d.name === S.input_device)) add(S.input_device, `${S.input_device} (not connected)`);
  sel.value = S.input_device;
}

/** Save a control's value. When that fails the control goes back even while it has the focus, which
 * otherwise keeps the hand's value; a newer change still being saved stays. */
async function put(id, key, value, show = () => {}) {
  if (await patch({ [key]: value }) || !(key in shown())) return;
  $(id).value = shown()[key];
  show($(id).value);
}

$("input").onchange = () => put("input", "input_device", $("input").value);
window.addEventListener("focus", () => { if (monitoring) refreshInputs(); });

function showInputState(st) {
  const now = $("inputNow"), warn = $("builtinWarn");
  now.classList.remove("err");
  warn.hidden = !(st && st.state === "listening" && st.builtin);
  renderListen();
  if (!st || st.state === "closed") now.textContent = "";
  else if (st.state === "listening") now.textContent = `Listening to: ${st.device}`;
  else { now.textContent = `No input: ${st.reason}`; now.classList.add("err"); }
  if (st && st.state === "closed") resetMeter();
}
listen("input-state", (st) => { showInputState(st); if (monitoring) refreshInputs(); });
invoke("get_input_state").then(showInputState).catch(() => {});

// ---------------------------------------------------------------- meter, gain, gate
// green, yellow and red zones; the fill shows the lit part of them up to the level
$("meterZones").style.background = meterGradient();
$("meterFill").style.background = meterGradient();
function showLevel(pos) { $("meterFill").style.clipPath = `inset(0 ${100 - pos}% 0 0)`; }

function resetMeter() {
  showLevel(0);
  $("meterDb").textContent = "-";
}

listen("audio-level", (lv) => {
  if (!monitoring) return;
  showLevel(meterPos(lv.db));
  $("meter").classList.toggle("shut", !lv.gate_open);
  $("meterDb").textContent = lv.db <= -90 ? "-" : fmtDbfs(lv.db);
});

function showGain(v) { $("gainVal").textContent = fmtDb(+v); }
function showGate(v) { $("gateVal").textContent = fmtDbfs(+v); $("gateMark").style.left = meterPos(+v) + "%"; }

$("gain").oninput = () => { showGain($("gain").value); put("gain", "gain_db", +$("gain").value, showGain); };
$("gate").oninput = () => { showGate($("gate").value); put("gate", "gate_db", +$("gate").value, showGate); };

onRender((S) => {
  // a slider being dragged keeps the hand's value, not an older answer from the shell
  if (document.activeElement !== $("gain")) $("gain").value = S.gain_db;
  if (document.activeElement !== $("gate")) $("gate").value = S.gate_db;
  showGain($("gain").value); showGate($("gate").value);
  $("cues").checked = S.sound_cues;
  renderInputs();
  renderLastCalibration(S.calibration);
});

$("cues").onchange = () => patch({ sound_cues: $("cues").checked });

// ---------------------------------------------------------------- calibration
let busy = false;        // one calibration recording at a time
let suggestion = null;

function setBusy(b) {
  busy = b;
  $("calNoise").disabled = b;
  $("calSpeech").disabled = b || !noiseMeasured;
}

function countdown(el, text, secs) {
  let left = secs;
  el.classList.remove("err");
  el.textContent = `${text} ${left} s`;
  const t = setInterval(() => { left -= 1; if (left > 0) el.textContent = `${text} ${left} s`; }, 1000);
  return () => clearInterval(t);
}

function fail(el, e) { el.textContent = String(e); el.classList.add("err"); }

let noiseMeasured = false;
$("calNoise").onclick = async () => {
  $("calResult").hidden = true; suggestion = null;
  setBusy(true);
  const stop = countdown($("calStatus"), "Measuring room quiet. Please keep the room silent.", 5);
  try {
    const noise = await invoke("calibrate_noise");
    noiseMeasured = true;
    $("calStatus").textContent = `Room quiet: ${fmtDbfs(noise)}. Now ask someone to speak at the pulpit.`;
  } catch (e) { fail($("calStatus"), e); }
  stop(); setBusy(false);
};

$("calSpeech").onclick = async () => {
  setBusy(true);
  const stop = countdown($("calStatus"), "Measuring speech. Please speak at the pulpit.", 10);
  try {
    const c = await invoke("calibrate_speech");
    suggestion = c;
    $("calStatus").textContent = "";
    $("calFigures").textContent =
      `Room ${fmtDbfs(c.noise_db)}, speech ${fmtDbfs(c.speech_db)}, margin ${Math.round(c.margin_db)} dB. ` +
      `Suggested: gain ${fmtDb(c.gain_db)}, noise gate ${fmtDbfs(c.gate_db)}.`;
    $("calRating").textContent = ratingText(c.rating);
    $("calRating").className = "rating " + c.rating;
    $("calResult").hidden = false;
  } catch (e) { fail($("calStatus"), e); }
  stop(); setBusy(false);
};

$("calUse").onclick = async () => {
  if (!suggestion) return;
  const c = suggestion;
  if (!(await patch({ gain_db: c.gain_db, gate_db: c.gate_db, calibration: c }))) {
    fail($("calStatus"), "Not saved. The measurement is still here to try again.");
    return;
  }
  $("calResult").hidden = true; suggestion = null;
  $("calStatus").classList.remove("err");
  $("calStatus").textContent = "Saved.";
};
$("calCancel").onclick = () => { $("calResult").hidden = true; suggestion = null; $("calStatus").textContent = ""; };

function renderLastCalibration(c) {
  if (!c) { $("calLast").textContent = ""; return; }
  const when = new Date(c.taken_at * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  $("calLast").textContent = `Last calibrated ${when}: margin ${Math.round(c.margin_db)} dB, ${ratingText(c.rating).split(":")[0].toLowerCase()}.`;
}

// ---------------------------------------------------------------- listen live
function renderListen() {
  const btn = $("listenBtn"), st = $("listenStatus");
  btn.textContent = listening ? "Stop listening" : "Listen live";
  btn.classList.toggle("on", listening);
  if (!listening) return;
  const builtin = !$("builtinWarn").hidden;
  st.classList.toggle("err", builtin);
  st.textContent = builtin
    ? "Listening on the built-in microphone: use headphones, or the speakers will howl."
    : "Listening. Gain and noise gate changes are heard right away.";
}

$("listenBtn").onclick = async () => {
  const st = $("listenStatus");
  st.classList.remove("err");
  st.textContent = "";
  try { listening = await invoke(listening ? "stop_listen" : "start_listen"); }
  catch (e) { listening = false; fail(st, e); }
  renderListen();
};
listen("listen-state", (on) => {
  listening = on;
  if (!on) { $("listenStatus").textContent = ""; $("listenStatus").classList.remove("err"); }
  renderListen();
});
invoke("listen_state").then((on) => { listening = on; renderListen(); }).catch(() => {});


