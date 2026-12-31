# Cue handoff (2026-12-31)

`feat/offline-scripture`, based on `067b9ca`. Hold the merge until live acceptance. Keep the
separate test checkout unchanged. Never commit licensed text, private exports or personal settings.

## Reference evaluation

Run [the silent evaluation](VERSE_EVALUATION.md) before changing reference selection. Phase 1
measures navigation only. Target a context-ranked passage with one-tap alternatives, without
an LLM for reference selection. Do not merge the experimental shorthand rules as a shortcut.

## Offline reader and recognition

See [setup, permissions and spoken examples](OFFLINE_SCRIPTURE.md) and [events](protocol.md).
The desktop reader is opt-in. Keep the browser and online mode working independently. Verify the
installed copy against the authorized originals on each device; an import does not enable it.

- `cue/asr/sources.py`: align quiet intervals to word starts. Timing is optional; missing or
  invalid metadata must not suppress transcription. Never infer silence from event arrival times.
- `cue/context/scripture.py`: explicit wording wins over context and pauses. Check chapter-specific
  limits and reject ordinary counts and times. Keep written numbers distinct from spoken compounds.
- `cue/pipeline.py`: only navigation waits for ambiguous tens. Match mentions, not fragment counts:
  “John chapter three” and “verse twenty” can become one reference. Reconcile the final transcript
  without replaying unchanged passages or retranslating committed text.
- Check reconnect, withdrawal and manual selection in both clients. A cross-origin page load does
  not prove content rendered. Keep the desktop online reload action available.

## Silent regression checks

From the repository root with dependencies installed:

```sh
python -B -m pytest -q
node --test app/ui/tests/*.test.js
cargo test --offline --locked --manifest-path app/src-tauri/Cargo.toml -- --test-threads=1
```

Leave hardware playback tests ignored. Use synthetic data and file-only speech input. A passing
suite is not evidence of live microphone quality, interpreter comfort or another device's setup.

## Acceptance before merge

Use the reviewed feature revision, not an older detached checkout. Follow the desktop launch
instructions in the [README](../README.md#desktop-app-in-development). On each approved Mac:

1. Check offline reading, keyboard access to superscripts, inline notes and reading position when
   resizing. Confirm translation size stays independent.
2. In separate contexts try “John twenty one,” “John twenty verse one” and “John three twenty one.”
   Expect 21, 20:1 and 3:21. Try a pause before “one” and an explicit chapter as a control.
3. Try “Romans ten, uh, eight,” another passage, then Romans 10:8 again. Check that a return
   displays promptly and a reconnect does not discard a manually selected passage.
4. If online use is allowed, check the publisher page and reload. Restore the preferred setting.

## Translation baseline

`main` includes the `better-translation` work through `ecf07f2`. The merge and pace decisions are settled. Flowing (`flow`) is the default in the desktop app, engine and example config. Existing saved settings and local `config.toml` override defaults. Keep Balanced available as an explicit choice.

- Interpreters read aloud: text must not change once shown. Keep both Traditional and Simplified. Translation and speech recognition stay local.
- Flowing waits for agreement across three updates. If interpreters fall behind, try Flowing fast (`flow-fast`, two updates) in Settings > Display before tuning. See [measurements, trade-offs and known faults](findings-2026-12-27-flow.md).
- Prompt warm-up uses the model load timeout, not the shorter live request timeout. Don't restart recognition during speech; that previously lost words.

## Live interpretation

Test a live microphone and representative meeting audio with an interpreter. Check readability, lag, terminology and whether any displayed text changes. Compare Flowing fast if needed. Record findings without committing private audio, transcripts, settings or `packs/user/` data. Keep unrelated local glossary edits separate.