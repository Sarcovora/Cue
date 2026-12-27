# Cue handoff (2026-12-27)

## Current state

`main` includes the `better-translation` work through `ecf07f2`. The merge and pace decisions are settled. Flowing (`flow`) is the default in the desktop app, engine and example config. Existing saved settings and local `config.toml` override defaults. Keep Balanced available as an explicit choice.

- Interpreters read aloud: text must not change once shown. Keep both Traditional and Simplified. Translation and speech recognition stay local.
- Flowing waits for agreement across three updates. If interpreters fall behind, try Flowing fast (`flow-fast`, two updates) in Settings > Display before tuning. See [measurements, trade-offs and known faults](findings-2026-12-27-flow.md).
- Prompt warm-up uses the model load timeout, not the shorter live request timeout. Don't restart recognition during speech; that previously lost words.

## Verification

Python: 253 passed. UI: 40 passed. Rust: 71 passed, 2 ignored when run serially. The wall-clock audio lag test failed once during concurrent suite runs; recheck timing under realistic load before drawing conclusions.

Desktop smoke tests with fresh and saved settings used Flowing with the local model on a sample sermon. Displayed text stayed stable. This does not validate live audio, visual layout or interpreter experience.

## Next step

Test a live microphone and representative meeting audio with an interpreter. Check readability, lag, terminology and whether any displayed text changes. Compare Flowing fast if needed. Record findings without committing private audio, transcripts, settings or `packs/user/` data. Keep unrelated local glossary edits separate.
