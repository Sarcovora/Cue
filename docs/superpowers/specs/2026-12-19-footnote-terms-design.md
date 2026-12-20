# Footnote terms: pre-fill the glossary from Recovery Version footnotes

Status: built 2026-12-19. Changed after the real run (Evan): output is a suggestions file,
packs/suggestions/footnote_terms.yaml, NOT a live base file: spot checks found about a third of
the 1,417 pairs wrong or junk overall (about 1 in 10 in the best group). Shorter phrases are kept
too (Evan: more versatile).

## Why

Recovery terminology like "judicial redemption" (法理的救贖) and "organic salvation" (生機的救恩)
is not ordinary English and a general translator gets it wrong. Interpreters would otherwise
add these one at a time in Settings > Glossary. The Recovery Version footnotes use these terms
constantly in both languages, so they are the best source for pre-filling the glossary in bulk.

Goal: more correct glossary terms shipped with Cue. Not definitions, not a lookup tool for
interpreters, not footnote text in the app.

## Permission and what may be stored

The church elders agreed (2026-12-19) that terms may be taken from the footnotes. This is NOT
permission to store the Bible or footnote text in the repo:
- Footnote text (both languages) may be fetched and cached locally for the extraction run only,
  under `packs/user/footnotes-cache/` (already gitignored by `packs/user/*`).
- Only short English/Chinese term pairs are committed. No footnote sentences, no summaries.
- Verse text is still never fetched or stored.

## Sources

- **English footnotes:** Evan's Obsidian vault, `/Users/ekuo/LifeVault/Bible` (local, outside the
  repo; path should be a script argument). One `<Abbrev> <ch> (notes).md` per chapter, 1,189 files.
  Each note is a line `**8:1 note 1** — text ^fn-rom-8-1-1`. The phrase a note explains is in
  italics, word by word (`*in* *Christ*`). `.rcv/notes-index.jsonl` (36k lines) has every footnote
  and cross-reference as JSON (`kind`, `b` book id, `c`, `v`, `t` text); `.rcv/books.json` maps
  book ids to names and order.
- **Chinese footnotes:** recoveryversion.com.tw (robots.txt allows all). JSON API:
  `https://www.recoveryversion.com.tw/api/getFootnotes?VERSION=1&chapter_code={book 1-66}&section_code={chapter}`
  returns a list of `{chapter_code, section_code, segment_code (verse), note_num, note_loc,
  note_content}` in Traditional Chinese. One request per chapter, about 1,189 in all: fetch
  politely (one at a time, a pause between requests, cache so it never fetches twice).
- The two editions number notes differently (Romans 8: 65 English notes, 84 Chinese; within 8:2
  the order differs), so notes are NOT matched one to one. Approach B avoids needing that.

## Approaches considered

- A. Match each English note to its Chinese note per verse, then have the local model list term
  pairs from each matched pair. Most thorough, but matching is fiddly and ~36k model calls
  (~10 hours). Not chosen.
- **B. Chosen.** Find English candidate terms first, then have the local model (Gemma 4 E4B via
  Ollama, as configured) propose the Chinese, accepted only if that Chinese appears verbatim in
  the Chinese footnotes of the chapters where the English term appears. About an hour.
- C. B with Claude doing the Chinese step instead of Gemma. Rejected on cost: ~1M tokens for
  ~1,000 candidates would use up Evan's usage limit. A small Claude pass over only the leftovers
  B cannot confirm, with trimmed snippets, may be offered later; ask first.

## Design (B)

1. **Candidates:** recurring multi-word phrases (2 to 6 words) across the English notes, counted
   by how many distinct notes use them. Drop ordinary English (stopword-only, common phrases),
   phrases that are just quoted verse words, and anything already in the glossary
   (`ContextStore.find_english`). Italicized phrases and phrases a note defines ("X is ...", "X
   refers to ...") rank higher. Keep phrases used in at least N notes (tune N; start at 3).
2. **Chinese:** for each candidate, gather the Chinese notes from the same verses (best) or
   chapters where it appears; give Gemma the English term plus a few short Chinese snippets and
   ask for the rendering used there. Accept only if the proposed Chinese occurs verbatim in those
   snippets (after OpenCC normalising to Taiwan Traditional). Record how many chapters confirm it.
3. **Review list:** write a ranked candidate file to the cache (not committed) with English,
   Chinese, note count, confirmations, and rejects with reasons, so Evan can skim it.
4. **Output:** accepted pairs become a new shipped file `packs/base/footnote_terms.yaml`, every
   entry `review: true`, `category: term`, ids from the English (same rules as `_new_id`), no
   `note`, no `always`. Existing base terms win on conflict; skip duplicates by English.
5. **Tool:** a `python -m cue.tools footnote-terms --notes <vault path>` command (or similar),
   resumable, cache under `packs/user/footnotes-cache/`. Not part of the app or the hot path.

## Things to check while building

- Glossary size vs speed: matching runs on every fragment. Measure hit-finding time with the
  bigger glossary (should stay well under a millisecond per fragment); only hits reach the prompt.
- Overlapping terms: longer matches should win ("judicial redemption and organic salvation" vs
  its parts), as the store already does.
- The Glossary page shows these as "Built in"; consider a small "Needs checking" tag for
  `review: true` entries (builder's call, keep it simple for the interpreters).
- `packs/base/recovery_terms.yaml` header still says overrides live in packs/user/glossary.yaml;
  they now live in packs/edits/glossary.yaml. Fix in passing.

## Next task after this: footnotes in the side panel

Evan wants footnotes shown in the app the way scripture is (the 經文 side panel iframes the
publisher's verse page). Found so far: the site's `/verse/{book}/{chapter}?verse={n}` page has
footnotes turned on by default (`localStorage.showFootnote` is on unless "0"), so the panel may
already show them; check in the app first. The site also has `/ref/:text` and a footnote API
(`getFootnotes`, `getFootnoteLinks`, `note_refs=`). Needs its own brainstorm: what should the
interpreter see, and when. Showing the publisher's own page in a frame is fine; copying footnote
text into Cue's own UI is not.
