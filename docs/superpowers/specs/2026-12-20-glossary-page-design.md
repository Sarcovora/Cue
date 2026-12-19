# Glossary page in the desktop app: design

Date: 2026-12-20. Status: for the maintainer's approval.
Comes before plans 3 (models) and 4 (meetings) in the desktop app's build order, at the
maintainer's request. Covers the Glossary half of the design's "Glossary / This meeting pages".

## Intent

Interpreters notice terms the machine translation gets wrong, note them down during the meeting,
and add the right rendering afterwards. Today the only way to add a term is the old browser page
`/context`, which the desktop app cannot open (the engine has a random port and a secret token)
and which asks for formatted text (one variant per line, ids, categories, flags).

The interpreters are not technical and are in their 50s. Adding a term must feel like filling in a
paper form: big boxes, plain words, an example in each box, nothing to learn. Their edits must
last: across app restarts, into the repository (so they survive this computer), and later onto
other computers.

## Goals

- A **Glossary** page in the Settings window (sidebar: Audio, Display, Glossary, About).
- Layout B, chosen by the maintainer from mockups: the term list on the left, the form on the
  right; clicking a term loads it into the form, "+ Add" clears the form for a new term.
- Add a term; change any term, built-in ones included; turn off a built-in term; put a changed or
  turned-off built-in term back to the original; delete a term the interpreters added.
- Search by English or Chinese (either script).
- Edits are saved the moment Save is pressed, take effect from the next phrase translated, and
  survive restarts.
- Edits are written to a **tracked file in the repository**, so the maintainer commits them.
- **Export** and **Import** buttons, so a glossary can move to and from other computers.

## Non-goals

- Speech-recognition corrections ("words Cue mishears"): left as they are, on `/context`.
- The "This meeting" page (title, speaker, notes, quick terms): later.
- Adding terms from the main window during a meeting, or from flagged words (plan 4's History).
- Promoting interpreters' terms into the shipped base pack automatically. (The maintainer can
  still move entries by hand.)
- Spanish fields in the form (`es` stays in the file format and the API, hidden in the form).
- Removing or restyling the old `/context` page. It keeps working on the same endpoints; the
  maintainer does not care about it.

## Anti-goals (would be a failure even if it works)

- Any field that needs a format, a separator, an id, a category or a code to be typed.
- An edit that is lost: by a restart, by an engine crash, by an import, or by a click that cannot be
  undone without warning.
- A term silently duplicated: two entries for the same English, the interpreter not knowing which
  one wins.
- Anything that slows the translation hot path.

## Constraints

- Engine (Python) already owns the glossary: `cue/context/store.py` loads the shipped base pack
  (`packs/base/*.yaml`), layers user entries over it by id (override, or `disabled: true`), and
  rebuilds its matchers on each change; `cue/server.py` exposes `GET/POST /api/context/glossary`
  and `DELETE /api/context/glossary/{id}` (writes need the admin token). Reuse it.
- Settings window is plain HTML/JS with no bundler (`app/ui/settings.html`, `settings.js`, pages as
  their own module, pure helpers in `lib.js` tested with `node --test`). The engine's port and token
  come from the shell command `engine_info`; the port changes when the engine restarts.
- Translator writes Taiwan Traditional; Simplified is derived (OpenCC `tw2sp`, plus `zh_hans`
  overrides). `opencc-python-reimplemented` also offers `s2twp` (checked: 神的经纶 → 神的經綸).
- English UI words, no em-dashes in UI text. Test first for behaviour changes.
- Public repository: only the glossary edits file becomes tracked; `packs/user/` (session, speech
  corrections, verse text) stays private.

## Approaches considered

1. **The page is a front end on the engine's glossary (chosen).** The engine keeps loading,
   layering, matching and saving; the page calls its HTTP API with the token from `engine_info`.
   One owner of the data, changes take effect at once, the old page keeps working.
2. The shell (Rust) owns the glossary and hands it to the engine. Rejected: the term matching and
   the script conversion would exist twice and drift.
3. Keep `/context` and add a button that opens it. Rejected: fails "usable by non-technical
   people", and puts the token in a browser address bar.

## Decided by the maintainer

- Glossary is a page in the desktop app, friendly form, no formatted text boxes.
- Layout B (list and form side by side).
- Interpreters add terms after the meeting, from notes.
- Misheard words: not now.
- On this Mac, edits save to a file in the repository, committed by the maintainer. Other computers
  come later (packaged app); for those, Export and Import now.

## The design

### Where edits are stored

- A new tracked file, **`packs/edits/glossary.yaml`**, replaces `packs/user/glossary.yaml` as the
  editable layer. Same format as today (a YAML list of entries, defaults dropped), same rules
  (overrides base entries by id; `disabled: true` turns one off).
- The engine gets the path from config (`glossary_edits`, default `packs/edits/glossary.yaml`,
  resolved like `packs_dir`) and from a `--glossary-edits PATH` flag that wins over config. The
  desktop shell passes nothing now (the default is the repo file); the packaged app (plan 6) will
  pass a file in its app data folder.
- Each entry the page writes gets `updated: YYYY-MM-DD` (new optional field, kept in the file,
  ignored by matching). Import uses it to tell which side changed more recently.
- Writes stay atomic (temp file + rename, as today). The file is written in a stable order (by id)
  so commits show small diffs.
- `.gitignore` and `tests/test_repo_hygiene.py` change: `packs/edits/glossary.yaml` is allowed and
  tracked; everything in `packs/user/` stays forbidden. CLAUDE.md's Conventions line changes from
  "never commit … glossary edits from /context" to say the glossary edits file is committed on
  purpose and the rest of `packs/user/` never is.
- If an old `packs/user/glossary.yaml` exists at start-up and the new file does not, the engine
  moves its entries into the new file once and logs it. (There is none on this Mac today.)

### Engine API additions

All writes need the admin token, as today.

- `GET /api/context/glossary`: as today, plus per entry `origin`: `built_in` | `added` (only in the
  edits file) | `changed` (edits file overrides a base entry) | `turned_off` (edits file disables a
  base entry), and `updated`. Generated Bible-book entries are left out of this list (they are not
  meant to be edited here).
- `POST /api/context/glossary`: as today. When the body has no id, the engine makes one from the
  first English (slug), adding `-2`, `-3` if it is taken. Rejects (400, plain-English message) an
  English variant that already belongs to another active entry, naming that entry, so the page can
  offer to open it.
- `DELETE /api/context/glossary/{id}`: as today (added: deleted; changed or turned off: back to the
  original; built in: turned off).
- `GET /api/context/script?text=…` → `{hant, hans, typed: "hant"|"hans"}`. If converting the text
  with `s2twp` changes it, it was typed in Simplified: `hant` is the conversion and `hans` is the
  text as typed. Otherwise `hant` is the text and `hans` is `tw2sp` of it (the usual derived form).
- `GET /api/context/glossary/export` → the edits file's text (YAML with a short header naming the
  app, the date and how many entries).
- `POST /api/context/glossary/import/preview` with the file's text → the changes it would make,
  grouped: **new** (ids not in this glossary), **same** (nothing to do), **different** (same id, a
  different rendering, with both versions and both `updated` dates), **unreadable** (count and
  reason). Changes nothing.
- `POST /api/context/glossary/import` with the file's text and, for each **different** entry, which
  side to keep → applies new entries and the chosen sides in one atomic write.
- CORS: allow the app's window origins (`tauri://localhost`, `http://tauri.localhost`) with the
  admin-token header, so the Settings window can read the answers.

### The page (Settings > Glossary)

```
 Glossary                                                   [ Export… ] [ Import… ]
 [ Search English or Chinese…                ]  [ + Add a term ]
 ┌──────────────────────────────────┐  ┌──────────────────────────────────────┐
 │ God's economy   神的經綸  Changed │  │ English the speaker says               │
 │ pray-read       禱讀      Added   │  │ [ God's economy                      ] │
 │ the church      召會      Built in│  │ Other ways it is said (optional)       │
 │ Witness Lee     李常受    Built in│  │ [ the divine economy               ] ✕ │
 │ …                                 │  │ + Add another way                      │
 └──────────────────────────────────┘  │ Chinese to use  (繁體 or 简体)          │
                                        │ [ 神的經綸                            ] │
                                        │ 简体: 神的经纶 · 繁體: 神的經綸          │
                                        │ Note (optional)                        │
                                        │ [ not 經濟                            ] │
                                        │ [Put back the original]       [ Save ] │
                                        └──────────────────────────────────────┘
```

- **List:** English (first variant) and Chinese in the interpreter's script (the Display setting
  繁/简), and a small tag: *Built in*, *Added by you*, *Changed by you*, *Turned off* (greyed).
  Newest edits first, then built-in terms alphabetically. Search matches any English variant, the
  Chinese in either script and the note, ignoring case, hyphens and spacing.
- **Form, new term:** "English the speaker says" (required), "Other ways it is said" (optional,
  any number of single boxes, each with ✕, and "+ Add another way"), "Chinese to use" (required;
  either script), a preview line of both scripts as the engine will use them (from
  `/api/context/script`, updated as they type, debounced), "Note" (optional, shown to the
  translator). Each box has a short grey example. Buttons: Save; Cancel clears the form.
- **Form, existing term:** the same boxes, filled in. Buttons by origin: *Built in*: Save (saves an
  override), Turn off. *Changed by you*: Save, Put back the original. *Turned off*: Turn back on.
  *Added by you*: Save, Delete.
- **Hidden from the form, set for them:** id (made by the engine), category (`term`), always (false),
  case-sensitive (false), review (false; an interpreter's term is their judgement). Built-in terms
  keep their own hidden values when changed.
- **Duplicates:** if an English box matches another term's English, the form says so under that box
  ("'God's economy' is already in the glossary as 神的經綸. Open it") before Save is possible.
- **Confirmations:** Delete and Turn off ask inline ("Delete 'pray-read'? It cannot be undone.
  Delete / Keep"), never a system dialog. Leaving a form with unsaved typing (clicking another term,
  Add, or another page) asks the same way ("Save your changes first?").
- **Feedback:** after Save, the row is highlighted in the list and a short line says "Saved. Cue
  uses it from the next sentence." Errors from the engine are shown in plain words next to Save.
- **Engine not ready or restarting:** the page shows "Starting the translator…" and is read-only
  until it is back, then reloads the list from the new port.
- **Big enough to read:** larger text and boxes than the Audio page (at least 15 px labels, 17 px
  inputs, 20 px Chinese), keyboard: Enter in the last box saves, Tab moves between boxes.

### Export and Import

- **Export…** opens the system's Save dialog with the name `Cue glossary YYYY-MM-DD.yaml` in
  Documents; the shell writes the text the engine returned. Then: "Saved 14 terms to Documents."
  Exports contain only the edits (added, changed, turned off), not the shipped base.
- **Import…** opens the system's Open dialog (YAML files); the shell reads the file and the page asks
  the engine for a preview, then shows it in the form's place:
  "This file has 9 new terms and 3 that differ from yours. 2 are the same as yours." Each differing
  term shows both versions side by side with their dates, the more recently updated one selected.
  Buttons: "Add these" / Cancel. After: "Added 9 terms and updated 3."
- Import cases (designer's calls):
  - The file changes or turns off a built-in term that this computer has left as shipped: not a
    conflict; it is applied, listed as "changes a built-in term".
  - Both sides changed the same term differently: **different**, choose one (built-in terms have
    no date; an edit always counts as newer than the shipped version).
  - The file's term uses an English that belongs to a different term here (another id): shown as
    **different** against that term; keeping the file's version replaces this computer's term
    (deletes it if it was added here, turns it off if built in).
- File dialogs come from Tauri's official dialog plugin (`tauri-plugin-dialog`), a new dependency;
  file reading and writing happen in two small shell commands so the page never touches the disk.

## Left to the builder

- Exact markup, CSS and spacing, within the app's existing look (theme.css) and the sizes above.
- How the page and the engine share the origin/tag logic (computed in the engine as specified;
  the page only displays it).
- Debounce timing for the script preview; list virtualisation is not needed (~120 rows).
- Test split: engine behaviour in pytest (paths, migration, ids, duplicates, origins, script,
  export, import preview and apply, hygiene rule); page logic as pure helpers in `lib.js`
  (search matching, tag text, form ↔ entry, duplicate lookup, import summary text) under
  `node --test`; the two shell file commands in cargo tests; one on-screen check at the end.
