// Settings > Display > Translation model. The engine lists the models and switches live (the old
// one keeps translating until the new one is loaded); the choice is saved for the next start.
import { patch, whenShown } from "./settings.js";
import { api, engineReady } from "./settings-glossary.js";
import { modelButtons } from "./lib.js";

const TAURI = window.__TAURI__;
const $ = (id) => document.getElementById(id);
let state = { model: null, choices: [] };
let loading = "";      // the id being loaded
let unsaved = "";      // live, but not saved for the next start
let refreshTurn = 0;

function render(note = "") {
  $("model").replaceChildren(...modelButtons(state, loading).map((m) => {
    const b = document.createElement("button");
    b.dataset.v = m.id;
    b.textContent = m.label;
    b.classList.toggle("on", m.on);
    b.disabled = m.disabled;
    b.title = m.title;
    return b;
  }));
  $("modelStatus").textContent = note || (unsaved && unsaved === state.model
    ? "This model is in use but was not saved for next time. Click it again to retry saving." : "");
}

async function refresh() {
  if (loading) return;
  const mine = ++refreshTurn;
  const ready = await engineReady();
  if (mine !== refreshTurn) return;
  const next = ready ? await api("GET", "/api/model").catch(() => null) : null;
  if (mine !== refreshTurn) return;
  if (!next) return render("Available once the translator has started.");
  state = next;
  render();
}

$("model").onclick = async (e) => {
  const id = e.target.dataset?.v;
  const retry = id === state.model;
  if (!id || loading || (retry && id !== unsaved)) return;
  ++refreshTurn; // a pending GET predates this choice
  loading = id;
  render(retry ? "Saving the model choice…" : "Loading the model. Translation continues with the current one.");
  let note = "";
  try {
    if (!retry) state.model = (await api("POST", "/api/model", { model: id })).model;
    const saved = await patch({ translation_model: state.model });
    unsaved = saved ? "" : state.model;
  } catch (err) {
    note = `${err.message} Still using the current model.`;
  }
  loading = "";
  render(note);
};

whenShown((section, visible) => { if (section === "display" && visible) refresh(); });
if (TAURI) TAURI.event.listen("engine-state", (e) => { if (e.payload.state === "ready") refresh(); });
