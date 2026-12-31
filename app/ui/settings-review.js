// Settings > Review: suggested term pairs, one at a time, for an interpreter to keep (Good), turn
// down (Bad) or fix (Edit). The engine owns the lists (/api/review/*); kept terms go through the
// same glossary save as Settings > Glossary. Footnote pairs can show the publisher's verse page
// beside the card: a frame of their site, never copied text.
import { whenShown, onRender, current, checkPublisher } from "./settings.js";
import { publisherAllowed, offlineAllowed } from "./scripture.js";
import { api, engineReady } from "./settings-glossary.js";
import { reviewAction, groupLabel, foundText, undoCalls, rejectsOriginal, findDuplicate } from "./lib.js";

const TAURI = window.__TAURI__;
const listen = (ev, fn) => (TAURI ? TAURI.event.listen(ev, (e) => fn(e.payload)) : null);
const $ = (id) => document.getElementById(id);

let shown = false;
let sources = [];
let source = "";
let queue = [];          // pending pairs; the card shows queue[0]
let undo = [];           // {kind: good|edit|bad, id?, item}
let rows = [];           // the glossary, for Edit's duplicate check
let editing = false;
let side = false;        // the verse panel is open (it then follows each card)
let refIdx = 0;
let busy = false;
let retry = 0;

const say = (t) => { $("rStatus").textContent = t; };
const sourceLabel = (s) => (s.id.startsWith("outline:") ? `Outline ${s.label.replace(/-/g, " ")}` : s.label);

// ---------------------------------------------------------------- loading
async function load(keepSource = true) {
  clearTimeout(retry);
  if (busy || editing) { if (shown) retry = setTimeout(load, 1500); return; }
  try {
    await engineReady();
    sources = (await api("GET", "/api/review/sources")).sources;
    if (!keepSource || !sources.some((s) => s.id === source)) source = sources[0]?.id || "";
    queue = source ? (await api("GET", `/api/review/queue?source=${encodeURIComponent(source)}`)).items : [];
    rows = (await api("GET", "/api/context/glossary")).entries;
    $("rOffline").hidden = true;
  } catch (e) {
    $("rOffline").hidden = false;
    $("rOffline").textContent = e.detail === null ? "Starting the translator…" : `Could not load: ${e.message}`;
    if (shown) retry = setTimeout(load, 1500);    // the engine may still be starting
    return;
  }
  renderSources();
  render();
}

function renderSources() {
  const sel = $("rSource");
  sel.replaceChildren(...sources.map((s) => {
    const o = document.createElement("option");
    o.value = s.id;
    o.textContent = `${sourceLabel(s)} (${s.left.toLocaleString("en-US")} left)`;
    o.selected = s.id === source;
    return o;
  }));
  sel.hidden = !sources.length;
}

function setLeft(delta) {
  const s = sources.find((x) => x.id === source);
  if (s) s.left = Math.max(0, s.left + delta);
  renderSources();
}

// ---------------------------------------------------------------- card
function render() {
  const item = queue[0];
  side = side && pagesAllowed();
  $("rCard").hidden = !item;
  $("rActions").hidden = !item;
  $("rDone").hidden = !!item;
  $("rDone").textContent = sources.length ? "Nothing left to review in this list." : "There are no suggested terms yet.";
  $("rMinor").hidden = !item;
  $("rUndo").disabled = !undo.length;
  $("rSkip").disabled = queue.length < 2;
  if (!item) { $("rProgress").textContent = ""; showSide(false); return; }
  const s = sources.find((x) => x.id === source);
  $("rProgress").textContent = s ? `${s.left.toLocaleString("en-US")} left in this list` : "";
  $("rEn").textContent = item.en;
  $("rZh").textContent = item.zh;
  $("rHans").textContent = item.hans;
  $("rHans").hidden = !item.hans || item.hans === item.zh;
  $("rGroup").textContent = groupLabel(item.group);
  $("rFound").textContent = foundText(item.found);
  $("rWhere").hidden = !item.refs.length;
  $("rWhere").firstChild.textContent = side ? "Hide where it's used " : "Show where it's used ";
  $("rFrom").textContent = item.source.startsWith("outline:")
    ? `From the outline ${item.source.slice(8).replace(/-/g, " ")}` : "";
  refIdx = 0;
  showSide(side && item.refs.length > 0);
}

/** With offline scripture on, the publisher's page is not loaded here either. */
const pagesAllowed = () => publisherAllowed(current(), !!TAURI);

let pageTurn = 0;
function applyPages() {
  const ok = pagesAllowed();
  $("rWhere").disabled = !ok;
  $("rWhere").title = ok ? "" : offlineAllowed(current())
    ? "Not available while offline scripture is on (Settings > Display)."
    : "Not available until Cue's settings can be read.";
  if (ok) return;
  closePage();
}

function closePage() {
  side = false;
  $("rWhere").firstChild.textContent = "Show where it's used ";
  showSide(false);
  if ($("rFrame").src) $("rFrame").src = "about:blank";     // hiding alone would leave the page loaded
}
applyPages();             // also when the settings never arrive
onRender(applyPages);

async function showSide(on) {
  const mine = ++pageTurn;
  const item = queue[0];
  $("rSide").hidden = true;
  $("rBody").classList.toggle("with-side", false);
  if (!on || !item || !pagesAllowed()) return;
  const active = () => mine === pageTurn && item === queue[0];
  const ok = !TAURI || await checkPublisher(active);
  if (!active()) return;
  if (!ok || !pagesAllowed()) return closePage();
  $("rSide").hidden = false;
  $("rBody").classList.toggle("with-side", true);
  const ref = item.refs[refIdx];
  if ($("rFrame").src !== ref.url) $("rFrame").src = ref.url;
  $("rRef").textContent = `${ref.label} · ${refIdx + 1} of ${item.refs.length}`;
  $("rPrev").disabled = refIdx === 0;
  $("rNext").disabled = refIdx >= item.refs.length - 1;
}

// ---------------------------------------------------------------- decisions
async function decide(fn) {
  if (busy || !queue[0]) return;
  busy = true;
  document.activeElement?.blur?.();      // a stray Space or Enter must not press the button again
  try { await fn(queue[0]); } catch (e) { say(e.message); } finally { busy = false; }
}

const keep = (item, en, zh) => api("POST", "/api/context/glossary", { en: [en], zh_hant: zh, category: "term" });

function next(entry, message) {
  undo.push(entry);
  queue.shift();
  setLeft(-1);
  say(message);
  render();
}

const good = () => decide(async (item) => {
  const { id } = await keep(item, item.en, item.zh);
  rows.push({ id, en: [item.en], origin: "added" });
  next({ kind: "good", id, item }, `Kept: ${item.en}`);
});

const bad = () => decide(async (item) => {
  await api("POST", "/api/review/reject", { en: item.en, zh: item.zh, source: item.source });
  next({ kind: "bad", en: item.en, zh: item.zh, item }, `Turned down: ${item.en}`);
});

function skip() {
  if (busy || queue.length < 2) return;
  queue.push(queue.shift());
  say("Skipped. It comes back at the end of the list.");
  render();
}

async function undoLast() {
  const last = undo.at(-1);
  if (!last || busy) return;
  busy = true;
  try {
    for (const c of undoCalls(last)) await api(c.method, c.path, c.body);
    undo.pop();
    if (last.id) rows = rows.filter((r) => r.id !== last.id);
    queue.unshift(last.item);
    setLeft(1);
    say(`Undone: ${last.item.en}`);
    render();
  } catch (e) { say(e.message); } finally { busy = false; }
}

// ---------------------------------------------------------------- edit
let previewTimer = 0;

function openEdit() {
  const item = queue[0];
  if (!item || busy) return;
  editing = true;
  $("rEdit").hidden = false;
  $("rActions").hidden = true;
  $("rEnIn").value = item.en;
  $("rZhIn").value = item.zh;
  checkEdit();
  render();
  $("rActions").hidden = true;
  $("rZhIn").focus();
}

function closeEdit() {
  editing = false;
  $("rEdit").hidden = true;
  render();
}

function checkEdit() {
  const dup = findDuplicate(rows, $("rEnIn").value.trim(), "");
  $("rDup").hidden = !dup;
  $("rDup").textContent = dup ? `The glossary already has "${$("rEnIn").value.trim()}". Change the English, or turn this pair down.` : "";
  $("rSave").disabled = !!dup || !$("rEnIn").value.trim() || !$("rZhIn").value.trim();
  clearTimeout(previewTimer);
  const text = $("rZhIn").value.trim();
  if (!text) { $("rPreview").textContent = ""; return; }
  previewTimer = setTimeout(async () => {
    try {
      const f = await api("GET", `/api/context/script?text=${encodeURIComponent(text)}`);
      $("rPreview").textContent = `简体: ${f.hans}  ·  繁體: ${f.hant}`;
    } catch { /* the preview is only a help */ }
  }, 200);
}

const saveEdit = () => decide(async (item) => {
  const en = $("rEnIn").value.trim();
  const zh = $("rZhIn").value.trim();
  const { id } = await keep(item, en, zh);
  rows.push({ id, en: [en], origin: "added" });
  let rejected = null;
  if (rejectsOriginal(item, en)) {          // new English: the original pair must not come back
    await api("POST", "/api/review/reject", { en: item.en, zh: item.zh, source: item.source });
    rejected = { en: item.en, zh: item.zh };
  }
  editing = false;
  $("rEdit").hidden = true;
  next({ kind: "edit", id, rejected, item }, `Kept with your fix: ${en}`);
});

// ---------------------------------------------------------------- wiring
$("rGood").onclick = good;
$("rBad").onclick = bad;
$("rEditBtn").onclick = openEdit;
$("rSkip").onclick = skip;
$("rUndo").onclick = undoLast;
$("rSave").onclick = saveEdit;
$("rCancel").onclick = closeEdit;
$("rEnIn").addEventListener("input", checkEdit);
$("rZhIn").addEventListener("input", checkEdit);
for (const id of ["rEnIn", "rZhIn"]) {
  $(id).addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.isComposing && e.keyCode !== 229 && !$("rSave").disabled) saveEdit();
  });
}
$("rWhere").onclick = () => { side = !side; render(); };
$("rPrev").onclick = () => { refIdx = Math.max(0, refIdx - 1); showSide(true); };
$("rNext").onclick = () => { refIdx = Math.min(queue[0].refs.length - 1, refIdx + 1); showSide(true); };
$("rSource").onchange = () => {
  if (busy) { $("rSource").value = source; return; }
  source = $("rSource").value; undo = []; say(""); closeEdit(); load();
};

document.addEventListener("keydown", (e) => {
  if (!shown || e.repeat) return;
  const inField = ["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement?.tagName);
  const act = reviewAction(e.key, { editing: editing || inField, meta: e.metaKey || e.ctrlKey,
                                    composing: e.isComposing || e.keyCode === 229 });
  if (!act) return;
  e.preventDefault();
  const item = queue[0];
  ({
    good, bad, edit: openEdit, skip, undo: undoLast, cancel: closeEdit,
    where: () => { if (item?.refs.length) { side = !side; render(); } },
    prev: () => { if (side && item?.refs.length) $("rPrev").onclick(); },
    next: () => { if (side && item?.refs.length) $("rNext").onclick(); },
  })[act]?.();
});

whenShown((section) => {
  shown = section === "review";
  if (shown) load();
  else clearTimeout(retry);
});
listen("engine-state", (st) => { if (st.state === "ready" && shown) setTimeout(load, 300); });
