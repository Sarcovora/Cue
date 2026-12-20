// Settings > Glossary: the term list on the left, a plain form on the right. The engine owns the
// glossary (packs/edits/glossary.yaml); this page only asks it, over HTTP with the app's token.
import { onRender, whenShown, current } from "./settings.js";
import { originLabel, matchesSearch, sortRows, formToEntry, entryToForm, findDuplicate, buttonsFor,
         importSummary } from "./lib.js";

const TAURI = window.__TAURI__;
const invoke = (cmd, args) => (TAURI ? TAURI.core.invoke(cmd, args) : Promise.reject("no shell"));
const listen = (ev, fn) => (TAURI ? TAURI.event.listen(ev, (e) => fn(e.payload)) : null);
const $ = (id) => document.getElementById(id);

// ---------------------------------------------------------------- engine
let engine = null;   // {port, token} while the engine is ready

export async function api(method, path, body) {
  if (!engine) throw Object.assign(new Error("The translator is starting."), { detail: null });
  const r = await fetch(`http://127.0.0.1:${engine.port}${path}`, {
    method, headers: { "x-cue-token": engine.token, ...(body ? { "content-type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const d = data.detail;
    throw Object.assign(new Error(typeof d === "string" ? d : d?.message || "Something went wrong."), { detail: d });
  }
  return data;
}

function setOnline(on) {
  $("gOffline").hidden = on;
  for (const el of document.querySelectorAll("#glossary input, #glossary button")) el.disabled = !on;
  if (on) renderButtons();
}

/** Ask the shell for the engine's port and token if this window does not have them yet (the
 * Review page can be opened before Glossary ever was). */
export async function engineReady() {
  if (!engine) { try { engine = await invoke("engine_info"); } catch { engine = null; } }
  return !!engine;
}

async function connect() {
  try { engine = await invoke("engine_info"); } catch { engine = null; }
  setOnline(!!engine);
  if (engine) await load();
}
listen("engine-state", (st) => {
  if (st.state === "ready") connect();            // a restarted engine has a new port
  else { engine = null; setOnline(false); }       // the form keeps what was typed
});

// ---------------------------------------------------------------- list
let rows = [];
let selected = null;     // the row in the form, or null for a new term
let justSaved = "";
let loadError = "";      // shown in the list instead of an empty "No terms yet."

async function load() {
  try { rows = (await api("GET", "/api/context/glossary")).entries; loadError = ""; }
  catch (e) { loadError = `Could not load the glossary: ${e.message}`; renderList(); return; }
  if (selected) selected = rows.find((r) => r.id === selected.id) || null;
  renderList();
  renderButtons();
  checkDuplicates();
}

function chineseOf(row) {
  return current()?.script === "hans" ? (row.zh_hans || row.zh_hans_auto || row.zh_hant) : row.zh_hant;
}

function renderList() {
  const list = $("gList");
  list.textContent = "";
  const q = $("gSearch").value;
  const shown = sortRows(rows).filter((r) => matchesSearch(r, q));
  if (loadError || !shown.length) {
    const p = document.createElement("div");
    p.className = "g-empty" + (loadError ? " err" : "");
    p.textContent = loadError || (q ? "No term matches. Use “+ Add a term” to add it." : "No terms yet.");
    list.appendChild(p);
    return;
  }
  for (const r of shown) {
    const el = document.createElement("div");
    el.className = "g-row" + (r.origin === "turned_off" ? " off" : "") + (selected?.id === r.id ? " on" : "") +
      (justSaved === r.id ? " just" : "");
    el.setAttribute("role", "listitem");
    const en = Object.assign(document.createElement("span"), { className: "en", textContent: r.en[0] || "" });
    const zh = Object.assign(document.createElement("span"), {
      className: "zh" + (current()?.script === "hans" ? " hans" : ""), textContent: chineseOf(r) });
    const tag = Object.assign(document.createElement("span"), {
      className: "tag " + r.origin.replace("_", "-"), textContent: originLabel(r.origin) });
    el.append(en, zh, tag);
    el.onclick = () => leaveForm(() => openRow(r));
    list.appendChild(el);
    if (justSaved === r.id) el.scrollIntoView({ block: "nearest" });
  }
}
$("gSearch").oninput = renderList;
onRender(() => renderList());   // the 繁/简 setting changed

// ---------------------------------------------------------------- form
let saved = "";   // the form as it was last filled or saved, to tell whether there is unsaved typing

function otherRow(value = "") {
  const wrap = document.createElement("div");
  wrap.className = "g-other";
  const input = Object.assign(document.createElement("input"), { value, placeholder: "for example: the divine economy" });
  input.oninput = checkDuplicates;
  const del = Object.assign(document.createElement("button"), { type: "button", textContent: "✕", title: "Remove" });
  del.setAttribute("aria-label", "Remove this way of saying it");
  del.onclick = () => { wrap.remove(); checkDuplicates(); };
  wrap.append(input, del);
  return wrap;
}

function readForm() {
  return {
    english: $("gEnglish").value,
    others: [...$("gOthers").querySelectorAll("input")].map((i) => i.value),
    chinese: $("gChinese").value,
    note: $("gNote").value,
  };
}

function fillForm(form) {
  $("gEnglish").value = form.english;
  $("gOthers").textContent = "";
  for (const v of form.others) $("gOthers").appendChild(otherRow(v));
  $("gChinese").value = form.chinese;
  $("gNote").value = form.note;
  saved = JSON.stringify(readForm());
  $("gPreview").textContent = "";   // never show the previous term's scripts while the new ones load
  showPreview();
  checkDuplicates();
}

const dirty = () => JSON.stringify(readForm()) !== saved;

function openRow(r) {
  selected = r;
  justSaved = "";
  $("gFormTitle").textContent = r.en[0] || "Term";
  fillForm(entryToForm(r));
  say("");
  hideConfirm();
  renderList();
  renderButtons();
}

function newTerm() {
  selected = null;
  justSaved = "";
  $("gFormTitle").textContent = "Add a term";
  fillForm({ english: "", others: [], chinese: "", note: "" });
  say("");
  hideConfirm();
  renderList();
  renderButtons();
  $("gEnglish").focus();
}

function renderButtons() {
  const show = buttonsFor(selected ? selected.origin : "added");
  const map = { save: "gSave", turn_off: "gTurnOff", restore: "gRestore", turn_on: "gTurnOn", delete: "gDelete" };
  for (const [k, id] of Object.entries(map)) $(id).hidden = !show.includes(k) || (!selected && k === "delete");
  $("gCancel").hidden = !!selected && !dirty();
  const off = selected?.origin === "turned_off" || selected?.origin === "this_meeting";   // read-only here
  for (const id of ["gEnglish", "gChinese", "gNote", "gAddOther"]) $(id).disabled = !engine || off;
  for (const el of $("gOthers").querySelectorAll("input, button")) el.disabled = !engine || off;
  $("gSave").disabled = !engine || !$("gDup").hidden;
}

$("gAdd").onclick = () => leaveForm(newTerm);
$("gAddOther").onclick = () => { const r = otherRow(); $("gOthers").appendChild(r); r.querySelector("input").focus(); };
$("gCancel").onclick = () => (selected ? openRow(selected) : newTerm());
$("gForm").addEventListener("input", () => { say(""); renderButtons(); });

// ---------------------------------------------------------------- duplicates, script preview
let dupId = "";
function checkDuplicates() {
  const words = [$("gEnglish").value, ...[...$("gOthers").querySelectorAll("input")].map((i) => i.value)];
  const hit = words.map((w) => [w, findDuplicate(rows, w, selected?.id || "")]).find(([, r]) => r);
  $("gDup").hidden = !hit;
  dupId = hit ? hit[1].id : "";
  if (hit) $("gDupText").textContent = `“${hit[0].trim()}” is already in the glossary as ${chineseOf(hit[1])}.`;
  renderButtons();
}
$("gEnglish").oninput = checkDuplicates;
// the English typed already exists, so there is nothing to save: open that term straight away
$("gDupOpen").onclick = () => { const r = rows.find((x) => x.id === dupId); if (r) openRow(r); };

let forms = null;     // the engine's two scripts for what is in the Chinese box
let previewTimer = 0;
function showPreview() {
  clearTimeout(previewTimer);
  const text = $("gChinese").value.trim();
  if (!text) { forms = null; $("gPreview").textContent = ""; return; }
  previewTimer = setTimeout(async () => {
    try {
      const f = await api("GET", `/api/context/script?text=${encodeURIComponent(text)}`);
      if ($("gChinese").value.trim() !== text) return;
      forms = f;
      $("gPreview").textContent = `简体: ${f.hans}  ·  繁體: ${f.hant}` + (f.typed === "hans" ? "  (made for you)" : "");
    } catch { /* offline: shown at the top */ }
  }, 250);
}
$("gChinese").addEventListener("input", showPreview);

// ---------------------------------------------------------------- save, turn off, restore, delete
function say(text, err = false) {
  $("gMsg").textContent = text;
  $("gMsg").classList.toggle("err", err);
}

async function save() {
  const form = readForm();
  if (!form.english.trim()) { say("Type the English the speaker says.", true); $("gEnglish").focus(); return false; }
  if (!form.chinese.trim()) { say("Type the Chinese to use.", true); $("gChinese").focus(); return false; }
  if (!$("gDup").hidden) return false;
  const entry = formToEntry(form, selected);
  try {
    const f = await api("GET", `/api/context/script?text=${encodeURIComponent(form.chinese.trim())}`);
    entry.zh_hant = f.hant;
    // what they typed in 简体 is kept; a changed rendering drops an older 简体 override
    if (f.typed === "hans") entry.zh_hans = f.hans;
    else if (!selected || selected.zh_hant !== f.hant) entry.zh_hans = "";
    const { id } = await api("POST", "/api/context/glossary", entry);
    justSaved = id;
    selected = { id };
    await load();
    if (selected) openRowKeepingMessage(selected);
    say("Saved. Cue uses it from the next sentence.");
    return true;
  } catch (e) {
    if (e.detail?.existing_id) { dupId = e.detail.existing_id; $("gDup").hidden = false; $("gDupText").textContent = e.message; }
    say(e.message, true);
    return false;
  }
}

function openRowKeepingMessage(r) {
  const keep = justSaved;
  openRow(r);
  justSaved = keep;
  renderList();
}

$("gForm").onsubmit = (e) => { e.preventDefault(); save(); };

async function remove(after) {
  try {
    await api("DELETE", `/api/context/glossary/${encodeURIComponent(selected.id)}`);
    const id = selected.id;
    await load();
    const r = rows.find((x) => x.id === id);
    if (r) { openRow(r); say(after); } else { newTerm(); say(after); }
  } catch (e) { say(e.message, true); }
}

const name = () => `“${selected?.en[0] || ""}”`;
$("gTurnOff").onclick = () => ask(`Turn off ${name()}? Cue will stop using it until you turn it back on.`,
  "Turn off", () => remove("Turned off. Cue no longer uses it."));
$("gRestore").onclick = () => ask(`Put back the original for ${name()}? Your change will be lost.`,
  "Put back", () => remove("The original is back."));
$("gDelete").onclick = () => ask(`Delete ${name()}? It cannot be undone.`, "Delete", () => remove("Deleted."));
$("gTurnOn").onclick = () => remove("Turned back on. Cue uses it again.");

// ---------------------------------------------------------------- inline confirmations
let onYes = null, onNo = null;
function ask(text, yes, yesFn, no = "Keep", noFn = null) {
  say("");
  $("gConfirmText").textContent = text;
  $("gConfirmYes").textContent = yes;
  $("gConfirmNo").textContent = no;
  onYes = yesFn; onNo = noFn;
  $("gConfirm").hidden = false;
  $("gConfirmYes").focus();
}
function hideConfirm() { $("gConfirm").hidden = true; onYes = onNo = null; }
$("gConfirmYes").onclick = () => { const f = onYes; hideConfirm(); f?.(); };
$("gConfirmNo").onclick = () => { const f = onNo; hideConfirm(); f?.(); };

/** Run `action` now, or after asking when the form has unsaved typing. */
function leaveForm(action) {
  if (!dirty() || !engine) { action(); return; }
  ask("Save your changes first?", "Save", async () => { if (await save()) action(); }, "Don't save", action);
}

// leaving the Glossary page from the sidebar with unsaved typing asks first
document.getElementById("side").addEventListener("click", (e) => {
  const a = e.target.closest("a");
  if (!a || location.hash !== "#glossary" || a.dataset.section === "glossary" || !dirty() || !engine) return;
  e.preventDefault();
  leaveForm(() => { saved = JSON.stringify(readForm()); location.hash = a.getAttribute("href"); });
}, true);

// Enter in the last box saves (the form's submit does the same from any box)
$("gNote").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); save(); } });

// ---------------------------------------------------------------- export and import
// Export writes only this computer's changes; Import shows what a file would change before anything
// is saved, and for a term changed on both sides lets the interpreter pick (the newer one chosen).

$("gExport").onclick = () => leaveForm(async () => {
  try {
    const ex = await api("GET", "/api/context/glossary/export");
    if (!ex.count) { say("There are no changes to export yet. Terms you add or change are exported."); return; }
    const path = await invoke("export_glossary", { text: ex.text, filename: ex.filename });
    if (!path) return;   // cancelled
    const folder = path.split(/[\\/]/).slice(-2, -1)[0] || "the folder you chose";
    say(`Saved ${ex.count} ${ex.count === 1 ? "term" : "terms"} to ${folder}.`);
  } catch (e) { say(String(e.message || e), true); }
});

let importText = "";
let importDiffs = [];

function showImport(on) {
  $("gImportPanel").hidden = !on;
  $("gForm").hidden = on;
  $("gExport").disabled = $("gImport").disabled = on || !engine;
}

$("gImport").onclick = () => leaveForm(async () => {
  let text;
  try { text = await invoke("import_glossary"); } catch (e) { say(String(e.message || e), true); return; }
  if (text == null) return;   // cancelled
  let p;
  try { p = await api("POST", "/api/context/glossary/import/preview", { text }); }
  catch (e) { say(e.message, true); return; }
  importText = text;
  importDiffs = p.different || [];
  $("gImpMsg").textContent = "";
  $("gImpMsg").classList.remove("err");
  $("gImpDiffs").textContent = "";
  if (p.error) {
    $("gImpSummary").textContent = p.error;
    $("gImpApply").hidden = true;
  } else {
    $("gImpSummary").textContent = importSummary(p) +
      (p.unreadable ? ` ${p.unreadable} ${p.unreadable === 1 ? "entry" : "entries"} could not be read and will be left out.` : "");
    const nothing = !p.new.length && !p.base_changes.length && !importDiffs.length;
    $("gImpApply").hidden = nothing;
    for (const d of importDiffs) $("gImpDiffs").appendChild(diffCard(d));
  }
  $("gImpCancel").textContent = $("gImpApply").hidden ? "Close" : "Cancel";
  showImport(true);
});

function choice(d, side, label) {
  const r = d[side];
  const el = document.createElement("label");
  el.className = "g-choice";
  const radio = Object.assign(document.createElement("input"), {
    type: "radio", name: `keep-${d.id}`, value: side, checked: d.newer === side });
  const body = document.createElement("span");
  const zh = Object.assign(document.createElement("span"), { className: "zh", textContent: r.zh_hant || r.es });
  const meta = Object.assign(document.createElement("small"), {
    textContent: `${label}${r.updated ? `, changed ${r.updated}` : ", as shipped"}${r.disabled ? ", turned off" : ""}. ` +
      `English: ${r.en.join(", ")}` });
  body.append(zh, meta);
  el.append(radio, body);
  return el;
}

function diffCard(d) {
  const card = document.createElement("div");
  card.className = "g-diff";
  const title = Object.assign(document.createElement("b"), { textContent: `“${d.theirs.en[0] || d.id}”: keep which one?` });
  card.append(title, choice(d, "mine", "On this computer"), choice(d, "theirs", "In the file"));
  return card;
}

$("gImpCancel").onclick = () => showImport(false);
$("gImpApply").onclick = async () => {
  const keep = {};
  for (const d of importDiffs) {
    const sel = document.querySelector(`input[name="keep-${CSS.escape(d.id)}"]:checked`);
    keep[d.id] = sel ? sel.value : d.newer;
  }
  try {
    const r = await api("POST", "/api/context/glossary/import", { text: importText, keep });
    showImport(false);
    await load();
    newTerm();
    const parts = [];
    if (r.added) parts.push(`added ${r.added} ${r.added === 1 ? "term" : "terms"}`);
    if (r.updated) parts.push(`updated ${r.updated}` + (r.added ? "" : ` ${r.updated === 1 ? "term" : "terms"}`));
    say(parts.length ? parts.join(" and ").replace(/^./, (c) => c.toUpperCase()) + "." : "Nothing needed to change.");
  } catch (e) {
    $("gImpMsg").textContent = e.message;
    $("gImpMsg").classList.add("err");
  }
};

// ---------------------------------------------------------------- start
let started = false;
whenShown((section) => {
  if (section !== "glossary" || started) return;
  started = true;
  newTerm();
  connect();
});
