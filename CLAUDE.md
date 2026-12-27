# Cue: project notes for Claude Code

## What this is
A live helper for church interpreters at a church in the Lord's recovery (Recovery Version Bible,
ministry of Watchman Nee and Witness Lee). Hall mics carry an English speaker. Today 2 interpreters
per language listen on headphones and interpret into a mic for congregants wearing headsets. Goal:
cut to ONE interpreter per language by showing a running machine translation they can read aloud
and correct on the fly. This is an interpreter teleprompter, not an automatic interpreter: a human
always speaks the output.

## Decisions already made (don't re-litigate without asking)
- Source language is English, almost always. No language detection needed.
- Targets: Mandarin Chinese first (zh). Spanish (es) is wired in but has no testers yet; low priority.
- Chinese interpreters are sometimes mainland, sometimes Taiwanese (Taiwan Mandarin, NOT Hokkien).
  Per-interpreter toggle 繁體 / 简体 on their own screen. Translator writes Taiwan Traditional;
  Simplified is derived with OpenCC tw2sp plus glossary overrides.
- Output is for interpreters only. No congregation captions.
- The app's controls and status words are in English (interpreters read English); the content is
  Chinese: the translation, the 繁/简 switch, scripture references and the publisher's page. English
  controls also let an English -> Spanish interpreter use the same app with the content swapped:
  the target language will be a per-machine setting (Display page, in a later plan; not built). For `es`: hide 繁/简,
  show references with Spanish book names (books.py has none yet), and find a Spanish Recovery
  Version source for the scripture panel (recoveryversion.com.tw is Chinese only).
- Runs locally on one computer in the interpreters' room, with its own microphone input. Mac now,
  Windows later. Multi-device use (interpreter tablets over Wi-Fi) is not a goal for now; the
  server supports it but don't build for it. Smaller machines are out of scope for now.
- Everything runs locally: ASR AND translation. No cloud API keys: don't use or test the anthropic
  backend (kept in the code as an optional extra only).
- Translation model: default `cue-gemma4-e4b` since 2026-12-26 (Evan's choice): `gemma4:e4b` with
  drafting off, a variant Cue makes itself when missing (cue/translate/models.py). Settings > Display
  offers Fast (it), Standard (`gemma4:e4b`) and Large (`gemma4:26b`), switched live. Via Ollama, `openai_prompt = "chat"`,
  `openai_extra = { reasoning_effort = "none" }`. Chosen 2026-12-16 on the sample sermon: E4B
  matched Gemma 4 26B-A4B on quality and was faster (~0.3 s to first characters, ~0.86 s per
  phrase vs 0.55 / 1.2 s) in 6.6 GB instead of 18 GB. Tencent Hy-MT2 7B (8-bit and 4-bit) led the
  published benchmarks but was tested and rejected: it cannot take Cue's standing instructions
  (spoken chapter/verse, Taiwan vocabulary) and made more errors; its models were deleted, the
  `openai_prompt = "hymt"` adapter stays. `gemma4:26b` remains installed as the larger alternative.
- Speed matters a lot: keep it as close to real time as possible. Nothing may slow the hot path.
- Context system: a good shipped base set of Recovery terminology, editable and extendable by users
  over time (user edits stored separately and override base by id). The base set will be reviewed
  and tuned later with native-speaking testers; entries marked `review: true` are unverified.
- Meetings have no single scripture reading (many people share), so don't build features around one.
- Recovery Version verse text is copyrighted (Living Stream Ministry) and NOT bundled, scraped or
  stored, not even "for testing". The maintainer is asking the church elders about permission; if granted,
  verse JSON goes in packs/user/scripture/ (format in its README). Footnotes: the elders allowed
  (2026-12-19) taking glossary TERMS from them; footnote text may be cached locally (gitignored,
  packs/user/footnotes-cache/) for that, but only short term pairs are committed (spec
  2026-12-19-footnote-terms-design.md). Until then, every reference
  links to the publisher's own site (網上聖經恢復本):
  `https://www.recoveryversion.com.tw/verse/{book 1-66}/{chapter}?verse={n}` (`Ref.url`; book
  numbering verified in a browser). The site allows framing; the 經文 sidebar shows it in an iframe.
- The long-term UI is a native, very fast desktop app (not a browser page), cross-platform (Mac
  and Windows): Tauri + Rust or similar, so speed is never limited by a browser. Operator settings:
  input choice, input gain, noise gate, room calibration.

- Interpreters keep pace with the speaker, so text on screen never changes once shown: no drafts that
  are corrected later (2026-12-22, after the first real meeting). "More accurate" was too slow for them.
  Balanced's ~6-word cuts were the main cause of nonsense translations; the Natural pace, then Flowing, answer that.
- Default pace: Flowing (`flow`) since 2026-12-27 (Evan's choice); Flowing fast if interpreters feel behind.

## Architecture
```
mic -> cue/asr/sources.py   Nemotron Speech Streaming en 0.6B (ONNX int8, 560 ms chunks) via sherpa-onnx, CPU
    -> cue/segmenter.py     growing hypothesis -> committed fragments; profiles fast/balanced/natural/accurate
    -> cue/flow.py          profiles flow/flow-fast: no fragments; the whole sentence is translated again at every update,
                               forced to start with the Chinese shown; only what 3 (2) updates agree on is shown
                               (docs/findings-2026-12-27-flow.md: clearly better than the others; `flow` is the default)
    -> cue/pipeline.py      ASR fixes, glossary hits, scripture detection + sidebar preload hints,
                               parallel streaming translation, Hub fan-out
    -> cue/translate/       prompts.py (cacheable system prompt + small per-fragment message; also the
                               Hy-MT2 template), backends.py (openai-compatible/Ollama | mock | anthropic),
                               models.py (the models offered in Settings, live switching)
    -> cue/server.py        FastAPI; /ws feed, / interpreter screen, /context editor, /api/*;
                               warms the model up and keeps it loaded in Ollama
cue/context/store.py        layered glossary (base + import + user + session), ASR corrections, hans overrides
cue/context/scripture.py    reference detection in any order (scan_refs), follow-ups against the open
                               passage ("verse 18", "chapter 4", bare "1:26" / "also in 1 26"), preload_chapters, Ref.url / neighbours; books.py has names + chapter counts
cue/web/interpreter.html    interpreter screen: feed, 繁/简, 經文 sidebar with a pool of preloaded frames
cue/web/context.html        glossary, per-meeting context, ASR corrections, live controls
packs/base/                 shipped context (footnote_terms.yaml: checked against the Chinese notes,
                               docs/findings-2026-12-27-church-terms.md); packs/edits/glossary.yaml is the app's glossary changes
                               (committed); packs/user/ is other local context (gitignored);
                               packs/suggestions/ holds suggested terms (footnote_terms.yaml), never
                               loaded: checked ones are added via Settings > Glossary > Import
app/src-tauri/              desktop app (Tauri 2, Rust): engine supervisor (engine.rs), settings store,
                               audio path in audio/ (cpal capture, gain, noise gate, meter, 16 kHz, sender,
                               calibrate.rs room calibration, play.rs sound cues and Listen live, live.rs its buffer),
                               glossary_files.rs (export/import files behind the system dialogs)
app/ui/                     the app's windows (plain HTML/JS, no bundler): index.html main, settings.html
                               (+ settings-audio.js, settings-glossary.js); pure helpers in lib.js
cue/flame.py                flame graphs of the engine (python -m cue.tools flame); not used by the app
cue/context/transfer.py     glossary export, import preview and apply (for Settings > Glossary)
cue/context/review.py       Settings > Review queue: footnote suggestions + weekly outline terms,
                               rejections in packs/edits/review.yaml (committed); app/ui/settings-review.js
bench/                      translation testbench (bench/README.md): written messages through the real pipeline,
                               speed report, warnings, blind sheet for interpreters; not used by the app.
                               Its messages and results live in packs/user/bench/ (LSM text, never committed)
docs/protocol.md            the shell <-> engine contract (launch, ready line, token, /audio, events)
```

Desktop app design: `docs/superpowers/specs/2026-12-16-desktop-app-design.md`. Plans live in
`docs/superpowers/plans/`: 1 shell, main window, Rust audio (done); 2 settings window: Audio with
calibration, sound cues and input test, Display, About (built); Glossary page with export and
import (built ahead of order, `2026-12-19-glossary-page.md`). Review page (Settings > Review: interpreters vet suggested terms with
G / B / E keys, verse panel; `2026-12-19-review-terms.md`, built). Footnote terms (suggested glossary
pairs from the footnotes, `python -m cue.tools footnote-terms`; `2026-12-19-footnote-terms.md`, built).
Settings > Audio's Listen live (input in the headphones until stopped, also mid-meeting) replaced the
5 s input test (2026-12-20). Next, in the design's build order:
3 models (catalog, downloads, bundled llama-server, switching), 4 meetings and History,
5 This meeting page, 6 packaging (the packaged app passes `--glossary-edits` with a file in its
app data folder).

Shell-to-engine audio lag, measured by a test: 133 ms (gate look-ahead 100 ms + 10 ms window,
20 ms frames, resampler). Keep `--watch-parent` on every engine launch (see EngineSupervisor::drop).

Service context ("This service" on /context): title/speaker/notes go into the per-phrase user
message (`<session_context>`), never the system prompt, so the system prompt stays cacheable.
Quick terms become session glossary entries, used only when their English is heard.

## Status (2026-12-16)
Verified on the development Mac (Apple Silicon M2 Max, 32 GB): all tests pass; Nemotron RTF
0.13-0.14 on 2 threads, worst chunk ~80 ms; local translation with Gemma 4 E4B; live microphone
(built-in mic); interpreter screen with streaming translation; scripture detection, links and the
preloading 經文 sidebar, checked in a browser against the live server and the sample sermon.

NOT yet verified:
1. Real meeting audio (hall mics / sound desk feed, real speakers, accents). Expect to grow
   packs/base/asr_fixes.txt (synthetic test misheard "Brother Lee" as "Brotherly", "Watchman Nee"
   as "Watchmen needs").
2. Translation quality judged by native-speaking interpreters (so far only Claude's reading of an
   8-phrase sample). Known weak spot: Recovery wording like 生命之靈的律 and 追測不盡的豐富 needs
   glossary entries.
3. Interpreter screens on other devices over Wi-Fi (`host = "0.0.0.0"`).
4. Windows.

## Roadmap (ideas partly borrowed from Handy, handy.computer)
Order is a suggestion; check with the maintainer before starting the next item.
Items 5 and 6 are built in the desktop app (plans 1 and 2); 7 is partly done (Handy look).
1. Glossary editing for interpreters: "edit this term" from the interpreter screen, edits tagged
   for review. (Separate operator/interpreter roles only matter once screens are on other devices.)
2. Silence filtering (VAD, e.g. Silero) so pauses and hall noise never reach the translator; it also
   drives a recording light (status pill: mic live + audio level) on the screens.
3. Transcript history per meeting, with low-confidence items flagged for review (ASR: per-token
   log-probs `ys_probs` are already returned by sherpa-onnx, free; translation: logprobs from the
   local server). Logging async, off the hot path.
4. Switchable speech models and translation models from settings.
5. Sound cues (operator only) when the mic starts/stops.
6. Native desktop app for the operator: input selection, gain, noise gate, room calibration
   (measure hall noise and speaker level, set gain and VAD thresholds). Replaces "packaging".
7. Restyle the screens after Handy's look (needs a proper look at its design first).
8. If the elders grant permission: load Recovery Version text locally, show verses inline.
9. Import the week's outline (English + Chinese HWMR translation PDFs) for a meeting: local Gemma
   pairs terms, each confirmed verbatim in both texts, as that meeting's quick terms; keep each
   week's pairs locally (packs/user/outlines/) to promote into the glossary over time. Tried by hand
   2026-12-19 (script kept at packs/user/outlines/outline_terms.py): 129 pairs, ~110 good.
Not wanted: Handy's pre-display transcription hook.

## Traps found on this machine (don't relearn these)
- Homebrew's default `python3` is 3.14, too new for some deps: the venv uses `python3.12`.
- Gemma 4 thinks by default and then returns NOTHING within max_tokens; `reasoning_effort: "none"`
  in `openai_extra` turns it off (`think: false` does not, on Ollama's OpenAI endpoint).
- First load of a model can exceed the 12 s request timeout: warmup uses `load_timeout_s` (180 s).
- Ollama unloads idle models after 5 min and every request resets that timer: the server pings
  `/api/generate` with `keep_alive` every 4 min (`keep_loaded`).
- The system default input changes when AirPods/iPhone connect: `audio_device` is pinned by name.
- Never restart the recognizer in the middle of speech: it lost ~3 words at every 30 s cut. Utterances are cut
  out of one running recognition (AudioASRSource), and a new stream needs 0.6 s of silence first.
- Scripture follow-ups: a reference split across fragments must only be read once. `scan_refs`
  takes `new_from` so older text only completes references ending in the newest fragment
  (regression: "Romans chapter | eight verse two" was later re-read as "Ephesians 3:2").
- Ollama runs a variant and its base (`cue-gemma4-e4b`, `gemma4:e4b`) as one loaded model: unloading one
  unloads both.
- Ollama updates itself and speed changes with it (0.35 -> 0.40 removed most of the gain from drafting
  off): compare models again on the same version, in alternating runs.
- Hy-MT2 prompt: always-on glossary terms must also be listed in the form the speaker used
  (regression: "God's economy" came out as 神の經綸).

## Commands
```
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
python -m cue.tools get-model
ollama pull gemma4:e4b
python -m cue.server --asr replay --translator mock   # no mic, no model
python -m cue.server --asr replay                     # real translation of samples/sermon_en.txt
python -m cue.server                                  # live mic per config.toml
python -m cue.tools devices | bench-asr X.wav | transcribe X.wav --translate
python -m cue.tools bench-translate [--model M] [--prompt chat|hymt] [--extra JSON]
python -m cue.tools flame [--baseline OLD.folded]   # flame graph of the engine's Python (profiles/)
python -m bench run --quick --pace balanced natural   # translation testbench (bench/README.md)
python -m pytest
cd app && npm install && npx tauri dev                 # the desktop app (engine started for you)
cargo test --manifest-path app/src-tauri/Cargo.toml    # app tests; UI: node --test "app/ui/tests/*.test.js"
```

## Conventions
- Public repository: never commit local settings, models, recordings, transcripts, verse text or
  anything else in `packs/user/`. `.gitignore` covers them and `tests/test_repo_hygiene.py` enforces
  it. The exception, on purpose: `packs/edits/glossary.yaml`, the glossary changes made in the app.
- Personal, machine-specific notes go in `CLAUDE.local.md` (gitignored), not here.
- Keep it dependency-light and cross-platform (Mac + Windows). No GPU-only paths as the default.
- Don't use em-dashes in user-facing docs or UI text.
- Never block the event loop: ASR runs on a worker thread; screens that stall must not slow the pipeline.
- Test first for behaviour changes; fix bugs with a regression test.
