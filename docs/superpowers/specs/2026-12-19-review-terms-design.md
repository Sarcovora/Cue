# Review terms: interpreters vet suggested glossary pairs in the app

Status: approved by Evan 2026-12-19 (approach A, screen as sketched below).

## Why
Cue now produces suggested term pairs in bulk (1,417 from the footnotes, about 100 a week from
the outlines). Evan cannot read Chinese, so native-speaking interpreters decide which are right.
They need a fast, polished screen in the desktop app (Evan strongly prefers the app to browser
pages): one pair at a time, Good / Bad / Edit, each with a key.

Goals: an interpreter can work through hundreds of pairs alone, confidently, and nothing they
approve or reject has to be redone. Non-goals: reviewing on other devices; editing footnote text;
showing verse or footnote text copied into Cue. Anti-goals: an accidental key press that cannot be
undone; a rejected pair coming back; a suggestion being used in translation before someone
approves it.

## Approaches
- **A. A Review page in the Settings window (chosen).** Next to Glossary, reuses its saving and
  checks, kept away from the live meeting screen. Needs a larger default window for the panel.
- B. A review mode in the main window: room and a scripture panel already, but it is the live
  meeting screen. Rejected.
- C. A web page served by the engine: would allow other devices, but multi-device is not a goal
  and Evan prefers the desktop app. Rejected.

## The screen
```
 Review terms        [Footnotes ▾]           | publisher's verse page (frame)
 Likely right · 12 of 449 · 1,405 left       |
   law of the Spirit of life                 |
   生命之靈的律          简体: 生命之灵的律    |
   Found in 9 of 10 chapters                 |
   Show where it's used (W) ›                |  ‹ Rom 8:2 · 1 of 3 ›
 [✓ Good G]  [✗ Bad B]  [✎ Edit E]   Skip S  Undo U
```
- Sources menu: "Footnotes" (packs/suggestions/footnote_terms.yaml) and one entry per week's
  outline (packs/user/outlines/<folder>/terms.txt), each with how many are left.
- Order: footnotes by group (likely, possible, doubtful), then as in the file. Outline terms in
  file order; they have no publisher page, so the card names the outline instead.
- Both scripts: Traditional large, Simplified under it (cue.chinese).
- Evidence: the group and "Found in X of Y chapters" (footnotes only).
- Show where it's used: the publisher's verse page (`Ref.url` form) in a frame beside the card,
  up to 3 verses with ‹ › to step through. Never copied text.
- Good: adds the pair to the glossary (same save as Settings > Glossary: packs/edits/glossary.yaml,
  live at once), category term, not marked review.
- Bad: remembered in packs/edits/review.yaml (committed, next to the glossary edits) so it never
  comes back on any computer.
- Edit: English and Chinese become editable, with Glossary's duplicate check and 繁/简 preview;
  Save adds it like Good.
- Skip: next pair, nothing stored (it comes back next time). Undo: takes back the last Good, Bad
  or Edit (deletes the added term, or forgets the rejection) and shows that pair again.
- Keys: G, B, E, S, U (and Cmd/Ctrl+Z), W, ← → for verses; never while typing in Edit.
- Pairs whose English is already in the glossary (active or turned off) are left out.
- Settings window opens larger (about 1200 x 780) and stays resizable.

## Left to the builder
Exact layout and styling (match the Glossary page and theme), the shape of the engine API, how
the suggestions file carries its evidence (fields that Import ignores are fine).
