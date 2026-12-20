# Review Terms Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Review page in the Settings window where interpreters approve, reject or fix suggested term pairs one at a time, with keys, and see the publisher's verse page beside each footnote pair.

**Architecture:** The engine owns the queue (`cue/context/review.py`: sources, filtering, rejections in `packs/edits/review.yaml`) behind `/api/review/*`; approving reuses the existing glossary upsert/delete endpoints. The Settings window gets a `#review` section driven by `app/ui/settings-review.js`, with pure helpers in `lib.js`.

**Tech Stack:** Python/FastAPI, PyYAML, plain HTML/JS (no bundler), Tauri 2.

**Spec:** `docs/superpowers/specs/2026-12-19-review-terms-design.md`

## Global Constraints

- Desktop app only; no new browser pages. English UI words, no em-dashes in UI text.
- Never copy verse or footnote text into Cue: the verse panel is an iframe of `https://www.recoveryversion.com.tw/verse/{book}/{chapter}?verse={n}` (CSP already allows it).
- Suggestions are never used in translation until approved (store never reads `packs/suggestions/`).
- Approved pairs go through `ContextStore.upsert` (packs/edits/glossary.yaml); rejections in `review.yaml` beside it (`store.user_glossary.parent`), committed.
- Outline folders live in `packs/user/outlines/` (local, gitignored); they are read, never written.

## Review Focus

1. Undo after Good must delete exactly the entry added (by returned id), and after Edit the edited one. Test in Task 2 (API) and Task 3 (helper decides what to call).
2. Keys typed into the Edit fields must not trigger G/B/E/S/U. Test in Task 3 (`reviewAction(key, editing=true)` returns null).
3. Two pairs with the same English (footnotes and an outline): after one is approved, the other disappears (English now known). Test in Task 2.
4. Engine not ready / restarted while reviewing: the page shows "The translator is starting." and recovers on the next engine-state ready, like Glossary. Manual check in Task 4.
5. A source with nothing left shows a finished message, not an empty card. Task 4 manual check.

---

### Task 1: The suggestions file carries its evidence

**Files:** Modify `cue/footnotes/build.py`; Test `tests/test_footnote_terms.py`; regenerate `packs/suggestions/footnote_terms.yaml`.

**Interfaces:** Produces entry fields `group: likely|possible|doubtful`, `found: [confirm, chapters]`, `refs: [[book, chapter, verse], ...]` (at most 3, from the candidate's verses). `run()` sets `r["verses"] = c.verses[:3]` on every result before writing (cached results lack it).

- [ ] Test `test_suggestions_carry_group_found_and_refs`: `write_terms` with `{"en":"likely term","zh":"丙丁","score":2,"confirm":9,"chapters":10,"verses":[[45,8,2]]}` → entry has `group == "likely"`, `found == [9, 10]`, `refs == [[45, 8, 2]]`; and `preview()` from `cue.context.transfer` still counts it as new (Import ignores the extra fields).
- [ ] Run, fails. Implement (GROUPS get ids `likely/possible/doubtful`). Pass. Regenerate with `python -m cue.tools footnote-terms --notes /Users/ekuo/LifeVault/Bible` (instant from cache). Full suite. Commit.

### Task 2: The review queue in the engine

**Files:** Create `cue/context/review.py`; Modify `cue/server.py`; Test `tests/test_review.py`.

**Interfaces:**
- `@dataclass Suggestion: en: str; zh: str; source: str; group: str = ""; found: tuple[int,int] | None = None; refs: list[tuple[int,int,int]] = []`
- `class Review(store: ContextStore, packs: Path)`: `path = store.user_glossary.parent / "review.yaml"`
  - `sources() -> list[dict]`: `[{"id": "footnotes", "label": "Footnotes", "left": n}, {"id": "outline:<folder>", "label": "<folder>", "left": n}, ...]`, footnotes first, outlines newest first; sources with no file are left out.
  - `queue(source: str) -> list[dict]`: pending suggestions as dicts `{en, zh, hans, source, group, found, refs: [{"book","chapter","verse","label","url"}]}`; footnotes ordered likely, possible, doubtful; skip if English known (active or turned off, `norm_key` over `store.base_entries`, `store.user_entries`, plus `find_english`) or rejected (`norm_key(en)` + zh). `label` like `"Rom. 8:2"`, `url` = publisher's verse URL (reuse `scripture.Ref`/`books` helpers).
  - `reject(en: str, zh: str, source: str, today: str | None = None) -> None` and `unreject(en: str, zh: str) -> None`; atomic write; file is a YAML list of `{en, zh, source, date}`.
- API (all admin): `GET /api/review/sources`, `GET /api/review/queue?source=...`, `POST /api/review/reject {en, zh, source}`, `POST /api/review/unreject {en, zh}`.

- [ ] Tests (tmp packs copied from packs/base; a `packs/suggestions/footnote_terms.yaml` and `packs/user/outlines/2026-12-20-x/terms.txt` written in the test, invented pairs):
  - `test_sources_and_counts`: footnotes then the outline, `left` counts right.
  - `test_queue_orders_by_group_and_gives_both_scripts_and_links`: likely before doubtful; `hans` is Simplified; ref url `.../verse/45/8?verse=2`, label `"Rom. 8:2"`.
  - `test_known_and_rejected_pairs_are_left_out`: an English already in the glossary, one turned off via `store.delete`, and a rejected one are absent; `unreject` brings it back; rejections survive a new `Review`.
  - `test_approved_english_leaves_every_source`: same English in footnotes and outline; after `store.upsert` it is in neither queue.
  - `test_review_api` (TestClient as in tests/test_core.py): sources, queue, reject, unreject round trip.
- [ ] Run, fail. Implement. Pass. Full suite. Commit.

### Task 3: Pure helpers for the page

**Files:** Modify `app/ui/lib.js`; Test `app/ui/tests/lib.test.js`.

**Interfaces:**
- `reviewAction(key: string, opts: {editing: boolean, meta: boolean}) -> "good"|"bad"|"edit"|"skip"|"undo"|"where"|"prev"|"next"|null`: g, b, e, s, u, w (case-insensitive), ArrowLeft/ArrowRight; Cmd/Ctrl+Z → undo; everything null while editing except Escape → "cancel".
- `groupLabel(group) -> string`: likely "Likely right", possible "Possible", doubtful "Doubtful", "" otherwise.
- `foundText(found) -> string`: `[9,10]` → "Found in 9 of 10 chapters"; null → "".
- `undoCall(last) -> {method, path, body}`: last `{kind:"good"|"edit", id}` → DELETE `/api/context/glossary/<id>`; `{kind:"bad", en, zh}` → POST `/api/review/unreject`.

- [ ] Tests for each, including editing=true swallowing "g" and Cmd+Z. Run, fail, implement, pass (`node --test "app/ui/tests/*.test.js"`). Commit.

### Task 4: The Review page

**Files:** Modify `app/ui/settings.html` (nav item after Glossary, `<section id="review">`), `app/ui/settings.css`; Create `app/ui/settings-review.js` (loaded like settings-glossary.js); Modify `app/src-tauri/src/main.rs` (`inner_size(1200.0, 780.0)`).

Behaviour (spec "The screen"): source menu with counts; card with English, Traditional, Simplified, group, found, where-used link; Good = `api("POST","/api/context/glossary",{en:[en], zh_hant: zh, category:"term"})` then push `{kind:"good", id, item}` on an undo stack; Bad = reject; Edit = inline fields with Glossary's duplicate check (`findDuplicate` over `/api/context/glossary` rows) and 繁/简 preview (`/api/context/script`), Save as Good; Skip moves on; Undo pops via `undoCall` and puts the item back at the front; verse panel iframe on the right, hidden for outline items; finished message when the queue is empty; offline/engine-starting state like Glossary. Keys via `reviewAction` on `keydown` only while the Review section is shown.

- [ ] `node --check` the new file; full JS, Python and Rust tests pass.
- [ ] In the app (`cd app && npx tauri build --debug --bundles app`, launch the bundle): open Settings > Review, approve one, reject one, edit one, undo each, use the keys, step verses, switch to the outline source; then restore the test edits (delete the approved test terms, unreject).
- [ ] Commit. Update CLAUDE.md (architecture lines for review.py / settings-review.js; plans list) and CLAUDE.local.md.
