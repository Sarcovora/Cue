# Contributing to Cue

Thank you for helping. Cue exists so that one interpreter per language can serve a meeting well,
and the most useful help usually comes from interpreters themselves.

## Ways to help

* **Glossary corrections.** If Cue renders a term, name or book title wrongly, open a
  [glossary issue](../../issues/new?template=glossary.yml) or edit
  `packs/base/recovery_terms.yaml` / `people_and_works.yaml` directly. Entries marked
  `review: true` are unverified first drafts; confirming or fixing them is very welcome.
* **Speech corrections.** Words the recognizer regularly mishears go in `packs/base/asr_fixes.txt`
  (`misheard = correct`, one per line).
* **Testing on other machines,** especially Windows and smaller Macs. Please report the numbers
  from `python -m cue.tools bench-asr` and `python -m cue.tools bench-translate`.
* **Code.** See the roadmap in [CLAUDE.md](CLAUDE.md) and open an issue before starting anything
  large.

## Never commit

This is a public repository. Please never add:

* recordings or transcripts of meetings (people's voices and words);
* Recovery Version verse text or footnotes (copyrighted by Living Stream Ministry; Cue links to the
  publisher's site instead);
* your `config.toml`, downloaded models, or anything under `packs/user/`.

`.gitignore` keeps these out, and `tests/test_repo_hygiene.py` fails if one slips in.

## Development

```bash
python3.12 -m venv .venv && source .venv/bin/activate      # Python 3.11 to 3.13
pip install -e ".[dev]"
python -m pytest                                             # no models or microphone needed
python -m cue.server --asr replay --translator mock          # the screens, with a fake translator
```

To run with real speech recognition and translation, follow the setup in the [README](README.md).

Guidelines:

* **Speed first.** Nothing may slow the path from microphone to screen. Never block the event loop.
* **Tests first.** Write a failing test for a behaviour change, and a regression test for a bug fix.
* **Keep it light and cross-platform.** Mac and Windows, no GPU-only code paths by default, few
  dependencies.
* **Writing style.** Plain language in docs and on screen; no em-dashes in user-facing text.
* **Decisions.** The "Decisions already made" list in [CLAUDE.md](CLAUDE.md) records choices that
  were made deliberately. Please open an issue to discuss before changing one.
