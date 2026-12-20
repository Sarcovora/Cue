# Footnote Terms Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A one-off, resumable command that pre-fills the shipped glossary with English/Chinese Recovery term pairs found in the footnotes, then one real run of it.

**Architecture:** A small package `cue/footnotes/` (not imported by the app): read the English notes from the vault and rank candidate phrases; fetch and cache the Chinese notes per chapter from the publisher's API; ask the local Gemma for the Chinese and accept it only if it occurs verbatim in those Chinese notes; write a review list to the cache and accepted pairs to `packs/base/footnote_terms.yaml`. Wired as `python -m cue.tools footnote-terms`.

**Tech Stack:** Python 3.12, httpx (sync), PyYAML, OpenCC (`cue.chinese.t2s`), Ollama OpenAI-compatible endpoint from `config.toml`.

**Spec:** `docs/superpowers/specs/2026-12-19-footnote-terms-design.md`

## Global Constraints

- Only short English/Chinese term pairs are committed. No footnote sentences, no summaries, anywhere in git (code, tests, docs, YAML comments).
- Tests use invented note text only, never real footnote text.
- Cache lives under `packs/user/footnotes-cache/` (gitignored by `packs/user/*`). Verse text is never fetched.
- Chinese API: `https://www.recoveryversion.com.tw/api/getFootnotes?VERSION=1&chapter_code={book 1-66}&section_code={chapter}`; one request at a time, `delay` seconds (default 1.0) between network requests, never fetch a cached chapter again. Generic User-Agent `Cue-footnote-terms/1.0` (no personal details).
- Output entries: `review: true`, `category: term`, no `note`, no `always`. Existing glossary terms win; duplicates by English are skipped.
- Nothing here runs in the app or the hot path. No new dependencies.
- No em-dashes in user-facing text.

## Review Focus

1. Re-running after `footnote_terms.yaml` exists: its own terms must not count as "already in the glossary" (else a rerun empties the file). Test in Task 4.
2. Interrupted run: a rerun skips chapters already cached and candidates already in `results.jsonl`; a chapter that failed to fetch is retried next run (no cache file written on failure). Tests in Tasks 2 and 4.
3. Gemma answers with extra words, quotes, Simplified characters or "NONE": strip quotes/punctuation, compare via `t2s`, store the Traditional text as it appears in the notes. Test in Task 3.
4. Link and italic markup in vault lines (`[[Rom. 5#^rom-5-16|Rom. 5:16]]`, `*in* *Christ*`, trailing `^fn-...`) must not leak into candidates. Test in Task 1.
5. Glossary of ~2,000 entries must keep `hits()` well under 1 ms per fragment. Test in Task 5.

---

### Task 1: English notes and candidates

**Files:**
- Create: `cue/footnotes/__init__.py` (empty docstring), `cue/footnotes/english.py`
- Test: `tests/test_footnote_terms.py`

**Interfaces:**
- Produces:
  - `@dataclass Note: book: int; chapter: int; verse: int; text: str; italic: list[str]` (text plain, italics and links removed; `italic` = runs of consecutive italic words, lowercased)
  - `read_notes(vault: Path) -> list[Note]`: book numbers from `vault/.rcv/books.json` (`abbrev` -> `order`); files `vault/**/* (notes).md` named `<abbrev> <chapter> (notes).md`; note lines match `^\*\*(\d+):(\d+) note \S+\*\* — (.*)$`; trailing ` ^fn-...` dropped; `[[target|shown]]` -> `shown`, `[[target]]` -> target before `#`; `*word*` -> `word`.
  - `@dataclass Candidate: en: str; notes: int; chapters: list[tuple[int,int]]; verses: list[tuple[int,int,int]]; italic: bool; defined: bool; score: float`
  - `candidates(notes: list[Note], known: Callable[[str], bool], min_notes: int = 3) -> list[Candidate]`, sorted by score descending.

Rules for `candidates`: lowercase word tokens (letters, apostrophes, inner hyphens); n-grams of 2 to 6 words that do not cross punctuation; drop if the first or last word is a stopword, any word is in `NOTE_WORDS = {"note","notes","verse","verses","chapter","chapters","cf","see","v","vv","ch"}`, any token has a digit, `known(en)` is true, or the phrase appears only inside italic runs (just quoted verse words). `notes` = number of distinct notes containing it. Keep `notes >= min_notes`. Keep only maximal phrases: drop a phrase if a longer kept phrase contains it and has the same `notes` count. `italic` = appears as or inside an italic run in some note; `defined` = some note has `<phrase> (is|refers to|means|denotes)`. `score = notes * (1.5 if italic) * (1.5 if defined)`. `STOPWORDS`: a module constant of common English function words (~120).

- [ ] **Step 1: Write failing tests** with a tmp vault built in the test (`.rcv/books.json` with `{"abbrev":"Rom.","order":45}`, a folder `Romans/` with `Rom. 8 (notes).md` holding 4 invented note lines):
  - `test_read_notes_strips_markup`: a line `**8:2 note 1** — The *law* *of* *the* *spirit* *of* *life* frees us, see [[Rom. 5#^rom-5-16|Rom. 5:16]]. ^fn-rom-8-2-1` gives `Note(45, 8, 2, "The law of the spirit of life frees us, see Rom. 5:16.", ["law of the spirit of life"])`.
  - `test_candidates_counts_notes_and_keeps_longest`: "dispensing life" in 3 notes (once inside "the divine dispensing life", also in 3 notes) yields "divine dispensing life" with `notes == 3` and not "dispensing life".
  - `test_candidates_drop_rules`: "of the" (stopword edge), "this verse" (NOTE_WORDS), a phrase seen in only 2 notes, a phrase `known` returns True for, and a phrase that occurs only in italics are all absent.
  - `test_defined_and_italic_rank_higher`: two phrases each in 3 notes; the one followed by "is" in one note has `defined` and the higher score.
- [ ] **Step 2:** `python -m pytest tests/test_footnote_terms.py -q` fails (module missing).
- [ ] **Step 3:** Implement `cue/footnotes/english.py`.
- [ ] **Step 4:** Tests pass.
- [ ] **Step 5:** Commit `Footnote terms: English candidates from the vault notes`.

### Task 2: Chinese notes, fetched and cached

**Files:**
- Create: `cue/footnotes/chinese_notes.py`
- Test: `tests/test_footnote_terms.py`

**Interfaces:**
- Produces:
  - `@dataclass ZhNote: book: int; chapter: int; verse: int; text: str`
  - `fetch_chapters(chapters: Iterable[tuple[int,int]], cache: Path, *, get: Callable[[str], bytes] | None = None, delay: float = 1.0, log=print) -> dict[tuple[int,int], list[ZhNote]]`. Cache file `cache/zh/{book}/{chapter}.json` holds the API's raw list; read it if present, else `get(url)` (default: httpx GET, timeout 30 s, User-Agent above), sleep `delay` only after a network request, write atomically. On an error: retry once, then log and leave the chapter out of the result (no file). `segment_code` is the verse, `note_content` the text.

- [ ] **Step 1: Failing tests** with a fake `get` that counts calls and returns `json.dumps([{"chapter_code":45,"section_code":8,"segment_code":2,"note_num":1,"note_loc":0,"note_content":"生命之靈的律"}]).encode()`:
  - `test_fetch_caches_and_never_refetches`: two calls for `[(45, 8)]` with `delay=0` → `get` called once, both results equal `[ZhNote(45, 8, 2, "生命之靈的律")]`, URL ends `chapter_code=45&section_code=8`.
  - `test_failed_chapter_is_retried_next_run`: a `get` that always raises → result `{}`, no cache file, 2 attempts.
- [ ] **Step 2:** Run, fails.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Pass.
- [ ] **Step 5:** Commit `Footnote terms: fetch and cache the Chinese notes`.

### Task 3: Chinese for a candidate (Gemma proposes, the notes confirm)

**Files:**
- Create: `cue/footnotes/pairing.py`
- Test: `tests/test_footnote_terms.py`

**Interfaces:**
- Consumes: `Candidate`, `ZhNote`.
- Produces:
  - `snippets(c: Candidate, zh: dict[tuple[int,int], list[ZhNote]], limit: int = 4, width: int = 300) -> list[str]`: notes on `c.verses` first, then other notes of `c.chapters` that are not too long, each cut to `width` chars, at most `limit`, no repeats.
  - `PROMPT`: asks for only the exact Chinese words, copied from the given notes, that translate the English term in the Lord's recovery; reply `NONE` if absent.
  - `make_ask(cfg: Config) -> Callable[[str], str]`: sync httpx POST to `{cfg.openai_base_url}/chat/completions`, `model=cfg.openai_model`, `temperature=0`, `max_tokens=40`, `**cfg.openai_extra`, `timeout=cfg.load_timeout_s`, returns the message content.
  - `clean(answer: str) -> str`: first line, strip whitespace, quotes `“”「」"'`, trailing punctuation; `""` for NONE.
  - `verify(zh: str, c: Candidate, notes_by_ch: dict) -> tuple[str, int] | None`: reject unless 2 to 12 chars, all CJK; compare `t2s(zh)` against `t2s(note.text)` over all notes of `c.chapters`; return `(Traditional text as written in the first matching note, number of c.chapters that contain it)` or `None`.
  - `pair(c, notes_by_ch, ask) -> dict`: `{"en", "zh", "notes", "chapters", "confirm", "score", "reason"}`; `zh` is `None` with `reason` in `"no chinese notes" | "none" | "not in notes"` when rejected, `reason` = `""` when accepted.

- [ ] **Step 1: Failing tests** (fake `ask`, invented notes):
  - `test_clean`: `clean("「生命之灵的律」。\nextra") == "生命之灵的律"`, `clean("NONE") == ""`.
  - `test_verify_accepts_simplified_answer_and_returns_traditional`: notes in chapters (45,8) and (45,7), the term in both → `verify("生命之灵的律", c, notes) == ("生命之靈的律", 2)`.
  - `test_verify_rejects_text_not_in_notes_and_non_chinese`: `"生命的律法"` → `None`; `"law"` → `None`.
  - `test_pair_records_reason`: ask returning `"NONE"` → `zh is None`, `reason == "none"`; candidate whose chapters have no notes → `"no chinese notes"` and `ask` not called.
  - `test_snippets_prefer_same_verse`: note on (45,8,2) comes before a note on (45,8,5) for a candidate with verse (45,8,2).
- [ ] **Step 2:** Run, fails.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Pass.
- [ ] **Step 5:** Commit `Footnote terms: Gemma proposes, the Chinese notes confirm`.

### Task 4: The run: resume, review list, output file, command

**Files:**
- Create: `cue/footnotes/build.py`
- Modify: `cue/tools.py` (docstring line, `footnote-terms` subparser, dispatch)
- Modify: `packs/base/recovery_terms.yaml` header: overrides live in `packs/edits/glossary.yaml`
- Test: `tests/test_footnote_terms.py`

**Interfaces:**
- Consumes: everything above; `ContextStore(packs_dir).find_english`, `cue.context.store.slug`.
- Produces:
  - `OUT_NAME = "footnote_terms.yaml"`
  - `run(vault: Path, packs: Path, cache: Path, ask: Callable[[str], str], *, get=None, delay: float = 1.0, min_notes: int = 3, limit: int = 1500, log=print) -> list[dict]`: loads the store; `known(en)` = `find_english(en)` is not None and its id is not one of the ids currently in `packs/base/footnote_terms.yaml`; candidates (top `limit`); fetch the chapters they need; for each candidate not already in `cache/results.jsonl`, `pair` and append the line (flush per line); writes `cache/review.tsv` (all results, by score, columns `score en zh notes confirm chapters reason`) and `packs/base/footnote_terms.yaml`; returns all results.
  - `write_terms(results: list[dict], store: ContextStore, own_ids: set[str], path: Path) -> int`: accepted results by score; skip if `known(en)`; skip an English seen earlier in this file; id = `slug(en)`, with `-2`, `-3` ... if it clashes with a store id outside `own_ids` or an earlier id in this file; entry `{id, en: [en], zh_hant, category: term, review: true}`; a header comment saying where the file comes from (the command name) and that every entry needs review; returns the count.
  - CLI: `python -m cue.tools footnote-terms --notes VAULT [--cache packs/user/footnotes-cache] [--min-notes 3] [--limit 1500] [--delay 1.0]`; `ask = make_ask(load_config())`; prints counts at the end.

- [ ] **Step 1: Failing tests** (tmp vault from Task 1's helper, tmp packs copied from `packs/base`, fake `get` and `ask`, `delay=0`):
  - `test_run_writes_terms_and_review_list`: an invented term in 3 notes, Chinese notes containing its Chinese, ask returns it → `footnote_terms.yaml` has one entry with `review: True`, `category: "term"`, no `note`/`always`; `review.tsv` has a header and one row.
  - `test_run_resumes`: second `run` with an `ask` that raises → same results, no error.
  - `test_rerun_keeps_its_own_terms`: delete `results.jsonl`, run again → the term is still in the file (own terms are not "known").
  - `test_existing_glossary_wins`: a candidate whose English is in `recovery_terms.yaml` ("god's economy") never reaches `ask`.
  - `test_ids_do_not_clash`: two results whose slugs collide get `x` and `x-2`.
- [ ] **Step 2:** Run, fails.
- [ ] **Step 3:** Implement `build.py`, the CLI, and the header fix.
- [ ] **Step 4:** `python -m pytest -q` all pass (includes hygiene).
- [ ] **Step 5:** Commit `Footnote terms: resumable run, review list and footnote-terms command`.

### Task 5: Speed with the bigger glossary

**Files:**
- Test: `tests/test_glossary.py`

- [ ] **Step 1:** `test_hits_stay_fast_with_a_big_glossary`: tmp packs with an extra base file of 2,000 generated entries (`en: ["term number {i} phrase"]`); call `store.hits()` on 200 sermon-like fragments of ~15 words; assert mean time per call `< 0.001` s.
- [ ] **Step 2:** Run it. If it fails, profile `hits` and fix in `store.py` (test first stays). Commit `Glossary: hits stay under a millisecond with 2,000 terms`.

### Task 6: The real run

- [ ] **Step 1:** `ollama list` shows `gemma4:e4b`; Ollama is up.
- [ ] **Step 2:** In the background: `python -m cue.tools footnote-terms --notes /Users/ekuo/LifeVault/Bible > packs/user/footnotes-cache/run.log 2>&1`. Read only the tail of the log, never the cache.
- [ ] **Step 3:** Check numbers only (`wc -l`, counts by reason) and sample ~20 lines of `review.tsv` top and bottom for obvious junk; tune `min_notes`/stopwords/NOTE_WORDS once if junk dominates, then rerun (resume makes it cheap after deleting `results.jsonl`).
- [ ] **Step 4:** `python -m pytest -q`, then commit `Glossary: footnote terms (needs review)` with `packs/base/footnote_terms.yaml`.
- [ ] **Step 5:** Update `CLAUDE.local.md` "Where we left off" and CLAUDE.md's plans line.

Not done, on purpose: a "Needs checking" tag on the Glossary page. Most shipped terms are already `review: true`, so the tag would sit on nearly every row and tell the interpreters nothing.
