# Glossary Page Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Glossary page in the desktop app's Settings window where non-technical interpreters add,
change, turn off and restore terms with a plain form, saved to a tracked repo file, with Export and
Import for other computers.

**Architecture:** The engine (Python) stays the only owner of the glossary: `ContextStore` gains a
configurable edits file, origins, dates, duplicate checks and a transfer module for export/import;
`cue/server.py` exposes them over HTTP (CORS for the app's windows). The Settings window gets a
`#glossary` section driven by `settings-glossary.js`, with pure helpers in `lib.js`. The shell adds
the official dialog plugin and two commands that read/write the chosen file.

**Tech Stack:** Python 3.12, FastAPI, PyYAML, opencc-python-reimplemented; Tauri 2 (Rust),
tauri-plugin-dialog 2; plain HTML/JS modules, `node --test`.

**Spec:** `docs/superpowers/specs/2026-12-19-glossary-page-design.md`

## Global Constraints

- Edits file: `packs/edits/glossary.yaml`, tracked in git; everything else in `packs/user/` stays private and forbidden by `tests/test_repo_hygiene.py`.
- Engine path override: config key `glossary_edits` (default `""` = `<packs_dir>/edits/glossary.yaml`) and CLI `--glossary-edits PATH` (wins over config).
- Entry gains optional `updated: "YYYY-MM-DD"`; ignored by matching; written only when not empty.
- Edits file written atomically (`_atomic_write`), entries ordered by id.
- Origins, exactly: `built_in`, `added`, `changed`, `turned_off`. UI tags, exactly: "Built in", "Added by you", "Changed by you", "Turned off".
- Bible-book entries (category `bible book`) are not listed by the glossary API.
- New ids: slug of the first English; if taken, `-2`, `-3`, ….
- Hidden values for a new term: `category: term`, `always: false`, `case_sensitive: false`, `review: false`. A changed built-in keeps its own hidden values.
- CORS origins: `tauri://localhost`, `http://tauri.localhost`; headers `x-cue-token`, `x-admin-token`, `content-type`.
- Export file name: `Cue glossary YYYY-MM-DD.yaml`, default folder Documents. Exports hold only the edits (added, changed, turned off).
- Import file limit: 1 MB, UTF-8.
- UI sizes on this page: labels at least 15 px, inputs 17 px, Chinese 20 px.
- English UI words, no em-dashes in UI text, no system dialogs for confirmations (inline only); file Save/Open dialogs are the system's.
- Test first for behaviour changes. Before each commit: `python -m pytest` (includes the hygiene check). No Claude attribution in commits.

## Review Focus

1. A hand-edited or damaged edits file at start-up must not be overwritten (and all edits lost) by the next Save: the engine keeps a copy `glossary.yaml.broken-YYYY-MM-DD` before writing. Test in Task 1.
2. Importing something that is not a Cue glossary (empty file, a random YAML mapping, binary bytes, over 1 MB) is refused in plain words and changes nothing. Tests in Tasks 2 and 4.
3. English that belongs only to a turned-off term is free to reuse; English belonging to an active term is a duplicate, matched ignoring case, hyphens and spacing. Tests in Task 1 and 5.
4. Blank "other ways" boxes, repeated variants and surrounding spaces in the form are dropped, never saved as variants. Test in Task 5.
5. Chinese typed in mixed scripts, or with spaces around it, gives one clean Traditional value and its Simplified form; blank Chinese is refused. Tests in Tasks 2 and 5.

---

### Task 1: Store: edits file, origins, dates, ids, duplicates

**Files:**
- Modify: `cue/context/store.py`
- Test: `tests/test_glossary.py` (new; reuse the `packs` fixture pattern from `tests/test_core.py:18-22`, adding no `edits` folder)

**Interfaces:**
- Produces:
  - `ContextStore(packs_dir: Path, edits: Path | None = None)`; `edits` default `packs_dir / "edits" / "glossary.yaml"`; attribute `self.user_glossary` now points at it.
  - `Entry.updated: str = ""`.
  - `ContextStore.list_entries() -> list[dict]`: as today minus `bible book` entries, plus `origin` and `updated` per row.
  - `ContextStore.upsert(d: dict, today: str | None = None) -> Entry`: no `id` → new id; sets `updated` (today's ISO date when `today` is None); raises `DuplicateEnglish(ValueError)` with `.existing_id` and a message `"'<english>' is already in the glossary as <zh_hant>."`.
  - `ContextStore.delete(eid: str, today: str | None = None) -> str`: as today; the disabled override it writes gets `updated`.
  - `ContextStore.find_english(english: str, exclude_id: str = "") -> Entry | None`: the active entry owning that English (normalised with `norm_key`, case-sensitive entries compared case-sensitively).
  - `ContextStore.replace_user_entries(entries: dict[str, Entry]) -> None`: one atomic save + rebuild (used by import).

- [ ] **Step 1: Write the failing tests**

```python
def test_edits_go_to_the_edits_file(packs):
    ctx = ContextStore(packs)
    ctx.upsert({"en": ["sister church"], "zh_hant": "姊妹召會"}, today="2026-12-19")
    f = packs / "edits" / "glossary.yaml"
    assert f.exists() and not (packs / "user" / "glossary.yaml").exists()
    assert "updated: '2026-12-19'" in f.read_text() or "updated: 2026-12-19" in f.read_text()
    assert ContextStore(packs).entries["sister-church"].zh_hant == "姊妹召會"

def test_edits_path_can_be_given(packs, tmp_path):
    other = tmp_path / "elsewhere" / "g.yaml"
    ContextStore(packs, edits=other).upsert({"en": ["x y"], "zh_hant": "甲乙"})
    assert other.exists()

def test_old_user_glossary_moves_once(packs):
    (packs / "user" / "glossary.yaml").write_text("- id: pray-read\n  en: [pray-read]\n  zh_hant: 禱讀X\n")
    ctx = ContextStore(packs)
    assert ctx.entries["pray-read"].zh_hant == "禱讀X"
    assert (packs / "edits" / "glossary.yaml").exists()

def test_origins_and_no_bible_books(packs):
    ctx = ContextStore(packs)
    ctx.upsert({"en": ["sister church"], "zh_hant": "姊妹召會"})
    ctx.upsert({"id": "pray-read", "en": ["pray-read"], "zh_hant": "禱讀(改)"})
    ctx.delete("vision")
    rows = {r["id"]: r for r in ctx.list_entries()}
    assert rows["sister-church"]["origin"] == "added"
    assert rows["pray-read"]["origin"] == "changed"
    assert rows["vision"]["origin"] == "turned_off"
    assert rows["church"]["origin"] == "built_in"
    assert not any(r["category"] == "bible book" for r in rows.values())

def test_new_ids_never_collide(packs):
    ctx = ContextStore(packs)
    assert ctx.upsert({"en": ["the vision"], "zh_hant": "異象二"}).id == "the-vision"
    ctx.delete("vision")                      # frees the English "vision"; the id stays taken
    assert ctx.upsert({"en": ["Vision"], "zh_hant": "異象三"}).id == "vision-2"
```

```python
def test_duplicate_english_is_refused(packs):
    ctx = ContextStore(packs)
    with pytest.raises(DuplicateEnglish) as ex:
        ctx.upsert({"en": ["the  Divine-Economy"], "zh_hant": "甲"})  # case, spacing, hyphens ignored
    assert ex.value.existing_id == "economy-of-god"
    ctx.upsert({"id": "economy-of-god", "en": ["God's economy"], "zh_hant": "神的經綸"})  # itself: fine

def test_english_of_a_turned_off_term_is_free(packs):
    ctx = ContextStore(packs)
    ctx.delete("vision")
    ctx.upsert({"en": [ctx.base_entries["vision"].en[0]], "zh_hant": "新異象"})

def test_damaged_edits_file_is_kept_before_saving(packs):
    f = packs / "edits" / "glossary.yaml"; f.parent.mkdir()
    f.write_text("- id: [unclosed\n")
    ctx = ContextStore(packs)
    ctx.upsert({"en": ["x y"], "zh_hant": "甲乙"}, today="2026-12-19")
    assert (packs / "edits" / "glossary.yaml.broken-2026-12-19").read_text() == "- id: [unclosed\n"

def test_edits_file_is_ordered_by_id(packs):
    ctx = ContextStore(packs)
    for en in ("zz term", "aa term"):
        ctx.upsert({"en": [en], "zh_hant": "甲"})
    text = (packs / "edits" / "glossary.yaml").read_text()
    assert text.index("aa-term") < text.index("zz-term")
```

- [ ] **Step 2: Run** `python -m pytest tests/test_glossary.py -q`. Expected: FAIL (`DuplicateEnglish` import error / no `edits` folder).
- [ ] **Step 3: Implement** in `cue/context/store.py`: the constructor parameter; `Entry.updated` (+ `to_yaml_dict` drops it when empty); one-time move of `packs/user/glossary.yaml` when the edits file is missing (log `[context] moved user glossary to …`); a load-error flag remembered by `_read_entries` for the edits file so the first `_save_user` copies the original bytes to `<name>.broken-<today>`; `_save_user` sorts by id; `origin` from `layer`, `disabled` and `id in base_entries`; `find_english`, `DuplicateEnglish`, id generation, `replace_user_entries`. Update the module docstring's file list.
- [ ] **Step 4: Run** `python -m pytest -q`. Expected: all pass (existing `test_store_hits_and_overrides` still passes).
- [ ] **Step 5: Commit** `git commit -m "Glossary: edits file, origins, dates, ids and duplicate checks"`.

### Task 2: Script forms and the transfer module (export, import preview, apply)

**Files:**
- Modify: `cue/chinese.py`
- Create: `cue/context/transfer.py`
- Test: `tests/test_glossary.py`

**Interfaces:**
- Consumes: Task 1 (`ContextStore.user_entries`, `base_entries`, `find_english`, `replace_user_entries`, `Entry.updated`).
- Produces:
  - `cue.chinese.script_forms(text: str) -> dict` → `{"hant": str, "hans": str, "typed": "hant"|"hans"}` (strips spaces; `s2twp` changes it → typed hans).
  - `transfer.export_text(store, today: str) -> str` (YAML list of the user entries, ordered by id, with a `#` header: app name, date, count).
  - `transfer.preview(store, text: str) -> dict` → `{"new": [row], "base_changes": [row], "same": int, "different": [{"id", "mine": row, "theirs": row, "newer": "mine"|"theirs", "replaces": id|None}], "unreadable": int, "error": str|None}`; rows are `asdict`-style dicts.
  - `transfer.apply(store, text: str, keep: dict[str, str]) -> dict` → `{"added": int, "updated": int}`; `keep[id]` is `"mine"` or `"theirs"`, missing means the preview's `newer`.
  - `class NotAGlossary(ValueError)` for whole-file refusals (its message is shown to the user).

- [ ] **Step 1: Failing tests**

```python
def test_script_forms():
    assert script_forms(" 神的经纶 ") == {"hant": "神的經綸", "hans": "神的经纶", "typed": "hans"}
    assert script_forms("神的經綸") == {"hant": "神的經綸", "hans": "神的经纶", "typed": "hant"}
    assert script_forms("神的經纶")["hant"] == "神的經綸"     # mixed scripts

def test_export_holds_only_edits(packs):
    ctx = ContextStore(packs)
    ctx.upsert({"en": ["sister church"], "zh_hant": "姊妹召會"}, today="2026-12-19")
    text = export_text(ctx, today="2026-12-19")
    assert text.startswith("#") and "1 term" in text.splitlines()[0] + text.splitlines()[1]
    assert "sister-church" in text and "church-life" not in text

def test_preview_and_apply(packs, tmp_path):
    here = ContextStore(packs)
    here.upsert({"id": "pray-read", "en": ["pray-read"], "zh_hant": "禱讀甲"}, today="2026-12-01")
    there = ContextStore(packs, edits=tmp_path / "there.yaml")
    there.upsert({"en": ["sister church"], "zh_hant": "姊妹召會"}, today="2026-12-10")
    there.upsert({"id": "pray-read", "en": ["pray-read"], "zh_hant": "禱讀乙"}, today="2026-12-10")
    there.upsert({"id": "vision", "en": here.base_entries["vision"].en, "zh_hant": "異象乙"}, today="2026-12-10")
    p = preview(here, export_text(there, "2026-12-10"))
    assert [r["id"] for r in p["new"]] == ["sister-church"]
    assert [r["id"] for r in p["base_changes"]] == ["vision"]
    assert p["different"][0]["id"] == "pray-read" and p["different"][0]["newer"] == "theirs"
    assert apply(here, export_text(there, "2026-12-10"), keep={"pray-read": "mine"}) == {"added": 1, "updated": 1}
    assert here.entries["pray-read"].zh_hant == "禱讀甲" and here.entries["vision"].zh_hant == "異象乙"

def test_same_english_under_another_id_is_a_difference(packs, tmp_path):
    here = ContextStore(packs); here.upsert({"en": ["sister church"], "zh_hant": "甲"})
    there = ContextStore(packs, edits=tmp_path / "t.yaml"); there.upsert({"id": "sis", "en": ["Sister Church"], "zh_hant": "乙"})
    d = preview(here, export_text(there, "2026-12-19"))["different"][0]
    assert d["replaces"] == "sister-church"
    apply(here, export_text(there, "2026-12-19"), keep={"sis": "theirs"})
    assert "sister-church" not in here.entries and here.entries["sis"].zh_hant == "乙"

@pytest.mark.parametrize("bad", ["", "title: hello\n", "\x00\x01binary", "- just a string\n"])
def test_not_a_glossary_is_refused(packs, bad):
    ctx = ContextStore(packs); before = ctx.list_entries()
    assert preview(ctx, bad)["error"]
    with pytest.raises(NotAGlossary):
        apply(ctx, bad, keep={})
    assert ctx.list_entries() == before
```

- [ ] **Step 2: Run** `python -m pytest tests/test_glossary.py -q`. Expected: FAIL (imports).
- [ ] **Step 3: Implement** `script_forms` with `OpenCC("s2twp")` next to the existing converters (falls back to identity like them); `transfer.py` as specified (an entry with no `updated` counts as older than one with a date; a changed built-in vs an untouched one here is a `base_change`; error messages in plain English: "This file is not a Cue glossary.", "This file is empty.").
- [ ] **Step 4: Run** `python -m pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit** `git commit -m "Glossary: script forms, export and import"`.

### Task 3: Engine API, CORS, config and flag

**Files:**
- Modify: `cue/config.py` (`glossary_edits: str = ""`), `cue/server.py`
- Test: `tests/test_glossary.py`

**Interfaces:**
- Consumes: Tasks 1-2.
- Produces (all under the existing token middleware; writes also `Depends(admin)`):
  - `GET /api/context/glossary` → `{"entries": list_entries()}` (now with origin/updated, no bible books).
  - `POST /api/context/glossary` → `{"id"}`; `DuplicateEnglish` → 400 `{"detail": {"message": str, "existing_id": str}}`; other `ValueError` → 400 `{"detail": str}` (unchanged).
  - `DELETE /api/context/glossary/{eid}` unchanged.
  - `GET /api/context/script?text=` → `script_forms(text)`.
  - `GET /api/context/glossary/export` → `{"text": str, "count": int, "filename": "Cue glossary YYYY-MM-DD.yaml"}`.
  - `POST /api/context/glossary/import/preview` body `{"text"}` → preview dict.
  - `POST /api/context/glossary/import` body `{"text", "keep": {}}` → `{"added", "updated"}`; `NotAGlossary` → 400 `{"detail": message}`.
  - CORS: `CORSMiddleware` added **after** the `require_token` middleware so it wraps it (preflight `OPTIONS` carries no token).
  - `--glossary-edits PATH` → `cfg.glossary_edits`; `App.__init__` passes `edits=cfg.path(cfg.glossary_edits) if cfg.glossary_edits else None`.

- [ ] **Step 1: Failing tests** (TestClient, `Config(asr="none", translator="mock", packs_dir=str(packs), token="t")`, every request with header `x-cue-token: t`): duplicate POST returns 400 with `existing_id`; script endpoint returns hant/hans; export then import into a second app with another `glossary_edits` file adds the terms; preview of `"title: x"` has `error`; import of it is 400; a preflight `OPTIONS /api/context/glossary` with `Origin: tauri://localhost` and `Access-Control-Request-Method: POST` (no token) returns 200 with `access-control-allow-origin: tauri://localhost`; the same with `Origin: http://evil.example` gets no allow-origin header; `main()`'s argument wiring: `--glossary-edits` sets `cfg.glossary_edits` (test the parser by extracting it into `build_parser()` if it is not already separate).
- [ ] **Step 2: Run** `python -m pytest tests/test_glossary.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the routes, middleware order, config key, flag.
- [ ] **Step 4: Run** `python -m pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit** `git commit -m "Engine: glossary export, import, script forms, CORS for the app"`.

### Task 4: Repo rules for the edits file; shell file commands

**Files:**
- Modify: `tests/test_repo_hygiene.py`, `CLAUDE.md` (Conventions line, Architecture `packs/` line), `app/src-tauri/Cargo.toml` (`tauri-plugin-dialog = "2"`), `app/src-tauri/src/main.rs`, `app/src-tauri/capabilities/default.json`
- Create: `packs/edits/README.md`, `app/src-tauri/src/glossary_files.rs`

**Interfaces:**
- Produces:
  - Rust `glossary_files::write_export(path: &Path, text: &str) -> Result<(), String>`; `glossary_files::read_import(path: &Path) -> Result<String, String>` (over 1 MB → `"This file is too big to be a glossary."`; not UTF-8 → `"This file is not a Cue glossary."`).
  - Tauri commands: `export_glossary(text: String, filename: String) -> Result<Option<String>, String>` (Save dialog in Documents with that name, YAML filter; returns the chosen path or None when cancelled) and `import_glossary() -> Result<Option<String>, String>` (Open dialog, YAML filter; returns the text or None). Dialogs run on the Rust side, so no dialog permission is granted to the windows.
  - Settings window default size 980 x 680 (was 780 x 560) so layout B fits; keep it resizable.

- [ ] **Step 1: Failing tests:** pytest `test_edits_file_may_be_committed`: `git check-ignore -q --no-index packs/edits/glossary.yaml` returns 1; FORBIDDEN still matches `packs/user/glossary.yaml`. Cargo: `write_export` then `read_import` round-trips Chinese text; a 1 MB + 1 byte file → the too-big message; `[0xff, 0xfe, 0x00]` → the not-a-glossary message.
- [ ] **Step 2: Run** `python -m pytest tests/test_repo_hygiene.py -q` and `cargo test --manifest-path app/src-tauri/Cargo.toml glossary_files`. Expected: FAIL.
- [ ] **Step 3: Implement.** `packs/edits/README.md`: two lines saying this file holds the glossary changes made in the app and is committed on purpose. Hygiene module docstring and CLAUDE.md Conventions: "never commit … glossary edits from /context" becomes "the glossary edits file `packs/edits/glossary.yaml` is committed on purpose; nothing else from `packs/user/`". Register `tauri_plugin_dialog::init()`.
- [ ] **Step 4: Run** all three suites. Expected: pass.
- [ ] **Step 5: Commit** `git commit -m "Glossary edits file is tracked; shell export and import commands"`.

### Task 5: Page helpers in lib.js

**Files:**
- Modify: `app/ui/lib.js`, `app/ui/tests/lib.test.js`

**Interfaces:**
- Produces (pure, no DOM):
  - `originLabel(origin) -> string` (the four tags; unknown → "").
  - `matchesSearch(row, q) -> boolean` (any English variant, `zh_hant`, `zh_hans_auto`, note; case, hyphens and spacing ignored; empty `q` → true).
  - `sortRows(rows) -> rows` (rows with `updated`, newest first; then the rest by first English, case-insensitive).
  - `formToEntry(form, row) -> object` where `form = {english, others: string[], chinese, note}` and `row` is the edited row or null: `{id?, en, zh_hant, note}` plus the row's hidden fields when editing; variants trimmed, blanks and repeats (normalised) dropped; `zh_hant` from the script preview's `hant` is filled in by the caller.
  - `entryToForm(row) -> form`.
  - `findDuplicate(rows, english, selfId) -> row | null` (active rows only, i.e. origin ≠ `turned_off`; normalised).
  - `importSummary(preview) -> string`, e.g. "This file has 9 new terms and 3 that differ from yours. 2 are the same as yours." (singular/plural; parts with 0 left out; nothing at all → "This file has nothing new.").
  - `buttonsFor(origin) -> string[]` from: `["save", "turn_off"]` built_in, `["save", "restore"]` changed, `["turn_on"]` turned_off, `["save", "delete"]` added.

- [ ] **Step 1: Failing tests** for each helper, including: `formToEntry({english: " God's economy ", others: ["", "god's  economy", "the divine economy", "the divine economy"], chinese: "神的經綸", note: ""}, null).en` deep-equals `["God's economy", "the divine economy"]`; `findDuplicate` ignores a turned-off row with the same English and finds an active one with different case; `importSummary` singular "1 new term".
- [ ] **Step 2: Run** `cd app && npm test`. Expected: FAIL (missing exports).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `cd app && npm test`. Expected: pass.
- [ ] **Step 5: Commit** `git commit -m "App: glossary page helpers"`.

### Task 6: The Glossary page (list, form, edits)

**Files:**
- Modify: `app/ui/settings.html` (sidebar link `#glossary` between Display and About, Lucide "book-open" icon; `<section id="glossary">`), `app/ui/settings.js` (`SECTIONS` gains `"glossary"`; export the engine-info helper below), `app/ui/settings.css`
- Create: `app/ui/settings-glossary.js` (module, loaded after `settings-audio.js`)

**Interfaces:**
- Consumes: Task 3 endpoints, Task 5 helpers, `engine_info` command and `engine-state` event, `current().script` for the list's script.
- Produces: `api(method, path, body?) -> Promise<json>` in `settings-glossary.js` (fetches `http://127.0.0.1:${port}${path}` with header `x-cue-token`; on 400 throws an `Error` whose `.detail` is the parsed detail).

Behaviour, all from the spec's "The page" section: layout B (list left ~55%, form right); tags; search; "+ Add a term" clears the form; clicking a row fills it; English, "Other ways it is said" rows with ✕ and "+ Add another way", Chinese with a live preview line `简体: … · 繁體: …` from `/api/context/script` (debounced 250 ms), Note; buttons from `buttonsFor`; duplicate warning under the English box with an "Open it" link, Save disabled meanwhile; inline confirmations for Delete and Turn off and for leaving unsaved typing; after Save the row is highlighted and "Saved. Cue uses it from the next sentence." shows; engine errors shown next to Save; engine not ready → "Starting the translator…" and inputs disabled, list reloaded on `engine-state` ready **without clearing the form**; Enter in the last box saves. Grey example text: "for example: God's economy", "for example: the divine economy", "for example: 神的經綸", "for example: not 經濟".

- [ ] **Step 1: Implement** the markup, styles and module (helpers are already tested; this task's checks are on screen).
- [ ] **Step 2: Run** `cd app && npm test` and `cargo test --manifest-path app/src-tauri/Cargo.toml`. Expected: pass.
- [ ] **Step 3: On-screen check** (debug bundle, launched from the terminal: `cd app && npx tauri build --debug --bundles app`, then `app/src-tauri/target/debug/bundle/macos/Cue.app/Contents/MacOS/cue-app`): add "sister church" typed as 简体 `姊妹召会` → saved as 姊妹召會, tag "Added by you", file `packs/edits/glossary.yaml` has it; change a built-in → "Changed by you", "Put back the original" restores it; Turn off → greyed "Turned off", "Turn back on"; duplicate English shows the warning and "Open it" opens that term; kill the engine mid-typing (`kill <pid>`) → form keeps its text, page recovers. Fix anything found with a test where the logic is in `lib.js`.
- [ ] **Step 4: Commit** `git commit -m "App: Glossary page"`. Remove `packs/edits/glossary.yaml` test entries first (`git checkout -- packs/edits/glossary.yaml` or delete the file if it did not exist).

### Task 7: Export and Import on the page; notes

**Files:**
- Modify: `app/ui/settings-glossary.js`, `app/ui/settings.html`, `app/ui/settings.css`, `CLAUDE.md` (Architecture: `settings-glossary.js`, `glossary_files.rs`, `packs/edits/`; plans list: glossary page built), `CLAUDE.local.md` (where we left off)

**Interfaces:**
- Consumes: Task 3 export/import endpoints, Task 4 commands, Task 5 `importSummary`.

Behaviour: "Export…" → GET export → `invoke("export_glossary", {text, filename})` → "Saved 14 terms to <folder name>." (nothing on cancel). "Import…" → `invoke("import_glossary")` → POST preview → in the form's place: the summary line, one card per difference with both versions and dates (newer selected, radio "Keep this one"), "Add these" / "Cancel" → POST import with `keep` → "Added 9 terms and updated 3." and the list reloads. Errors (too big, not a glossary) shown in that panel in plain words.

- [ ] **Step 1: Implement.**
- [ ] **Step 2: Run** all three suites. Expected: pass.
- [ ] **Step 3: On-screen check:** export to Documents, open the file in a text editor (readable YAML, header with count); edit one term in the app, then import the exported file → one difference shown with the app's version newer and selected; import a random `.yaml` (e.g. `app/src-tauri/tauri.conf.json` renamed copy in the scratchpad) → plain refusal, nothing changed.
- [ ] **Step 4: Commit** `git commit -m "App: glossary Export and Import"`.
