// Settings > Display > Translation model. The engine lists the models and switches live (the old
// one keeps translating until the new one is loaded); the choice is saved for the next start.
import { patch, whenShown } from "./settings.js";
import { api, engineReady } from "./settings-glossary.js";
import { modelButtons } from "./lib.js";

const TAURI = window.__TAURI__;
const $ = (id) => document.getElementById(id);
let state = { model: null, choices: [] };
let loading = "";      // the id being loaded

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
  $("modelStatus").textContent = note;
}

async function refresh() {
  if (loading) return;
  if (!(await engineReady())) return render("Available once the translator has started.");
  try { state = await api("GET", "/api/model"); render(); }
  catch { render("Available once the translator has started."); }
}

$("model").onclick = async (e) => {
  const id = e.target.dataset?.v;
  if (!id || loading || id === state.model) return;
  loading = id;
  render("Loading the model. Translation continues with the current one.");
  let note = "";
  try {
    state.model = (await api("POST", "/api/model", { model: id })).model;
    await patch({ translation_model: state.model });
  } catch (err) {
    note = `${err.message} Still using the current model.`;
  }
  loading = "";
  render(note);
};

whenShown((section, visible) => { if (section === "display" && visible) refresh(); });
if (TAURI) TAURI.event.listen("engine-state", (e) => { if (e.payload.state === "ready") refresh(); });
