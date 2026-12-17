# Cue desktop app: design

Date: 2026-12-16. Status: draft for the maintainer's approval.
Covers roadmap items 5 (settings, model switching, sound cues), 6 (native desktop app) and 7
(Handy-style look), plus the parts of items 2 and 3 they depend on (noise gate, meeting log).

## Intent

Cue today is a Python server plus a browser page. It works, but the interpreter has to start a
server from a terminal, open a localhost address, and edit `config.toml` to pick a microphone; the
microphone permission belongs to the terminal; and there is nowhere for audio settings, a level
meter or room calibration.

The goal is a real desktop app that an interpreter can install and use alone in the interpreters'
room: one window to read from during the meeting, settings touched before it, and setup that is a
matter of pressing Download. It must run on Mac now and Windows later, and its speed must never be
limited by a browser.

Who uses it: the interpreter (or two), alone in the room, eyes and voice busy during the meeting.
No separate operator. One computer.

Audio setup (from the maintainer): the interpreters' room is behind glass. Cue's input is a feed of
the meeting-room microphones connected to the computer (for example through a USB audio
interface), so it carries the speaker and not the interpreter. The computer's built-in microphone
must not be used: it would hear the interpreter's own voice and send it to the English recognizer.

## Goals

1. A native, cross-platform (macOS, Windows) desktop app with its own windows and icon. No browser,
   no terminal, no localhost address for the user.
2. The main window is the interpreter's teleprompter (layout A below), styled after Handy.
3. A settings window, Handy-style, with: Audio (input, gain, noise gate, level meter, room
   calibration, sound cues, input test), Display, Models (download and switch), Glossary, This
   meeting, History, About.
4. Audio capture, gain, noise gate, level metering and calibration are built in Rust from the start.
5. One-click model setup on any supported machine: every model has a Download button; after it
   finishes, the model is usable with nothing else installed.
6. Manual meetings: a Start meeting / End meeting button. History keeps a log per meeting (details,
   glossary changes, flagged uncertain words with short context), never a transcript.

## Non-goals

- Interpreter screens on other devices (tablets over Wi-Fi). The engine still supports it, but
  nothing in this project builds for it.
- Congregation captions.
- Cloud translation or API keys.
- Optimizing for small machines (16 GB and below).
- Rewriting the engine (speech recognition, segmenter, translation prompts, glossary, scripture
  detection) in Rust now.
- Automatic meeting detection.
- Interpreter glossary editing from the main window ("edit this term", roadmap item 1): later.

## Anti-goals (a failure even if everything else works)

- Anything that adds latency between microphone and screen.
- Saving audio or transcripts. Cue is a tool for interpreters, not recording software. Nothing of
  what was said is written to disk except the short context kept with a flagged word (below).
- Copying or storing Recovery Version verse text.
- Setup that requires a terminal, Homebrew, Python, or a separately installed model server.
- Text changing under the interpreter's eyes once a line is done (existing rule).

## Constraints

- macOS (Apple Silicon) now; Windows 10/11 x64 must work later without redesign.
- Public MIT repository: models, settings, glossary edits, meeting logs and recordings never enter
  git (`.gitignore` + `tests/test_repo_hygiene.py`). App data lives in the per-OS app data folder.
- The existing Python engine and its 64 tests remain the source of truth for engine behaviour.
- No em-dashes in UI text. Plain language.
- The 經文 panel frames `https://www.recoveryversion.com.tw/` (their site allows framing); the app's
  content security policy must allow that origin in frames and nothing broader.
- macOS microphone permission must belong to the app (usage description in the bundle).

## Approaches considered

- **A. Tauri app around the existing Python engine.** Rust shell, windows drawn by the system web
  engine (WebKit / WebView2, not a browser), Python engine bundled as a hidden helper process.
  Reuses all working, tested code; fastest to a real app; larger download (~200 MB before models).
- **B. Tauri app with the engine rewritten in Rust.** Leanest result, instant startup, but rewrites
  ~3,000 tested lines for little user-visible speed (the models set the speed).
- **C. A, migrating piece by piece toward B.** Clean protocol between shell and engine; new audio
  features born in Rust; the rest moves only when measurements justify it.

Rejected: Electron (bundles a browser), SwiftUI + WinUI (two apps), Qt for Python (heavy, hard to
style), pure-Rust UI toolkits such as egui/Slint (CJK text quality and polish fall short).

**Chosen: A, structured as C.** Picked by the maintainer: a real app soon on working code; the new
audio features are written once, in Rust; the engine stays in Python behind a documented boundary.

## Architecture

```
                      ┌──────────────────────── Tauri app (Rust) ───────────────────────────┐
 microphone ──► cpal capture ─► gain ─► noise gate ─► resample 16 kHz mono ──► engine (audio) │
                      │            └──► level meter / calibration ──► UI events              │
                      │  windows: main (teleprompter), settings      sound cues (rodio)      │
                      │  settings store (app data dir)  model manager (downloads, catalog)   │
                      │  process supervisor: starts/stops the engine and the model server     │
                      └───────────────────────────────────────────────────────────────────────┘
                                   │ spawn + local socket                │ spawn
                                   ▼                                     ▼
                    Python engine (frozen sidecar)            llama.cpp llama-server (sidecar)
                    cue.server: segmenter, ASR (sherpa-onnx),  OpenAI-compatible API on 127.0.0.1,
                    glossary, scripture, prompts, translation  serves the active GGUF model
                    ─► JSON events over WebSocket ─► main window
```

- **Shell (Rust, Tauri v2).** Owns windows, the audio path, settings persistence, model downloads,
  sound cues, and the lifecycle of the two helper processes.
- **Engine (Python, existing code).** Runs as a frozen one-folder sidecar (PyInstaller or similar).
  It no longer opens the microphone in the app; it receives PCM from the shell. It keeps serving the
  existing event feed (`segment`, `delta`, `partial`, `scripture`, `scripture_preload`, ...) and the
  `/api/context/*` endpoints, bound to 127.0.0.1 on a port chosen by the shell, with a per-launch
  token. `python -m cue.server` with `config.toml` keeps working for development and the CLI.
- **Model server.** llama.cpp's `llama-server`, bundled per platform (Metal on macOS; the Vulkan
  build on Windows, which covers NVIDIA, AMD and Intel GPUs; a CUDA build can be added later if
  measurements justify it). Cue's existing `openai` translator backend talks to it unchanged.
  Ollama stays supported as an alternative endpoint for people who already run it.
- **Protocol (the C boundary).** Document it in `docs/protocol.md`: how the shell starts the engine
  (args, port, token, settings handed over), audio frames (16 kHz mono float32, binary messages on
  an engine endpoint such as `/audio`), control messages (start/stop listening, switch models,
  reload context, start/end meeting), and the event feed. Any future Rust engine implements the
  same protocol.
- **Settings.** Stored by the shell as JSON in the app data folder and passed to the engine at
  launch and on change. `config.toml` remains for the CLI only.

## Main window: layout A (chosen)

```
┌ cue  (●▁▃▆▃▅▂▄▁ 聆聽中)        [Start meeting]   [繁|简]  A−A+  ⚙︎ ┐
│ 這就是神的經綸，                          │ 經文  羅馬書 8:2 ↗       │
│   This is God's economy,                   │ [羅 8:2] [弗 3:8-11]    │
│ 請跟我一同翻到羅馬書八章二節。            │ ┌─────────────────────┐ │
│   Turn with me to Romans chapter eight…    │ │ publisher's page,   │ │
│ ░生命之靈的律，已經釋放了我們▌░            │ │ cited verse         │ │
│   The law of the Spirit of life has freed  │ │ highlighted         │ │
│ 🎙 Amen! We are being trans…               │ └─────────────────────┘ │
└────────────────────────────────────────────┴─────────────────────────┘
```

- Top bar: `cue` wordmark; the recording pill; Start meeting / End meeting; 繁/简; text size; ⚙︎.
- Recording pill (from Handy's overlay): 7 px pink dot that pulses while listening, 9 pink level bars
  driven by the shell's meter (Handy's formula: bar height `max(3, min(18, 3 + v^0.7 * 15))` px,
  smoothed `prev*0.7 + new*0.3`), and a short state word: 聆聽中 listening, 未開始 not started,
  "no sound" warning when the input has been below the gate for a long time while a meeting runs,
  and a model-loading state.
- Text column and 經文 panel behave as today (streaming lines, English underneath, live line
  highlight with a pink caret, older lines fade; references, chips, preloaded frames, links).
- Before Start meeting the microphone is closed and the pill reads 未開始. End meeting closes it.
  What is on screen stays visible until the next Start meeting, and is never written to disk.

## Languages and machines (builder's calls, settled by the designer)

- One target language per machine, chosen in Display (default Chinese; Spanish available but
  unpolished). The engine's multi-target support stays, but the app runs one target, so a second
  language never adds latency to the first. Two interpreters of different languages use two
  machines.
- The cloud (Anthropic) backend stays in the Python code as an optional extra for CLI users and is
  not exposed anywhere in the app.
- Supported machines: Apple Silicon Macs with 16 GB or more (32 GB recommended); Windows 10/11 x64
  with a Vulkan-capable GPU with 8 GB or more of video memory. The Models page offers Gemma 4 26B-A4B
  only where memory allows (32 GB or more on a Mac, 20 GB or more of video memory on Windows).
- `models.json` is bundled with each release (no runtime fetch); changing the catalog is a release.

## Settings window

Separate window from ⚙︎, Handy's layout: 150 px sidebar with the wordmark and sections, the active
one highlighted in pink; content on the right in cards with rows.

- **Audio**
  - Input: device list; the choice is stored by device name (AirPods or a phone must not take over).
    Built-in microphones are listed last with a warning ("will hear your own voice; use the meeting
    microphone feed"), and the main window's pill shows a warning while one is in use during a
    meeting. They stay selectable for testing at a desk.
  - Level meter: live, with the gate threshold drawn on it.
  - Gain: −12 to +24 dB.
  - Noise gate: threshold in dBFS. Sound below it is sent to the engine as silence (zeros), so the
    recognizer's own end-of-speech detection still works and quiet room noise never reaches the
    translator. Use a short hold (about 300 ms) and a small look-ahead (about 100 ms) so word
    beginnings and endings are not clipped.
  - Calibrate for this room: step 1, 5 s of room quiet (noise floor = 95th percentile of short-window
    RMS); step 2, someone speaks at the pulpit for 10 s (speech level = median RMS of frames above the
    noise floor + 10 dB). Set gain so the speech median sits near −20 dBFS (capped at +24 dB) and the
    gate 6 dB above the gained noise floor. Report the margin (speech minus noise): good ≥ 20 dB,
    usable 12 to 20 dB, poor < 12 dB with advice ("move the mic closer / use the sound desk feed").
    Store the result and when it was taken.
  - Sound cues: on/off. A soft chime on the default output (the interpreter's headphones) at Start
    meeting and End meeting.
  - Test input: record 5 s to memory, play it back, discard.
- **Display**: theme (system / light / dark, Handy's two palettes), text size, 繁/简 default, show
  English, 經文 panel on/off.
- **Models**: two lists, speech and translation. Each model: name, size, license link, status
  (not downloaded / downloading with progress / ready / active), Download, Use, Delete. A catalog
  file in the repo (`models.json`: id, kind, display name, URLs, size, sha256, license URL, engine
  settings such as "thinking off") defines what can be downloaded. Downloads are resumable, checked
  against the hash, and stored in the app data folder. Switching models during a meeting must not
  end the meeting; a short pause of a few seconds is acceptable, nothing may crash or be lost from
  what is already on screen. Latency profile (fast / balanced / accurate) also lives here.
  Initial catalog: Nemotron Speech Streaming 0.6B (current); Gemma 4 E4B (default) and Gemma 4
  26B-A4B as GGUF files for llama-server.
- **Glossary**: the current `/context` glossary editor and speech corrections, rebuilt in the app's
  style on the same `/api/context/*` endpoints.
- **This meeting**: title, speaker, notes, quick terms (the current session box).
- **History**: one entry per meeting (see below), newest first.
- **About**: version, licenses (code MIT; model licenses; Recovery Version note), links.

## Meetings and History

- A meeting runs from Start meeting to End meeting (manual; the interpreter knows when).
- Each meeting record (JSON in the app data folder) holds:
  - start and end time;
  - the This meeting details as they were (title, speaker, notes, quick terms);
  - glossary and speech-correction changes made during the meeting (added / edited / removed, with
    before and after);
  - flagged items: a word or term the recognizer or translator was unsure of, with its kind (speech
    or translation), a confidence score, and context: the two lines before, the line itself and the
    two lines after, each as English and Chinese. A flag is completed once the two following lines
    exist, or at End meeting.
- No other text of the meeting is stored. No audio is stored anywhere, ever.
- Flags are resolved from History: add to glossary, add a speech correction, or dismiss. Resolved
  flags are removed (the meeting record keeps the glossary change it produced).
- What a flag points at (designer's call): a speech flag is the English word(s) with low token
  confidence; "add a speech correction" prefills `heard = ?`. A translation flag is the low-confidence
  Chinese span, shown highlighted in its line; it is not aligned back to English automatically.
  "Add to glossary" opens the glossary editor prefilled with that Chinese span and the English line,
  and the interpreter picks the English term.
- Confidence sources: recognizer per-token log-probabilities (`ys_probs`, already returned by
  sherpa-onnx) and translator token log-probabilities (`logprobs` from llama-server). Flagging runs
  after a line is final, off the hot path; thresholds are tuned later with real meetings.

## Look (after Handy)

Use Handy's tokens (from `cjpais/Handy` `src/styles/theme.css` and `App.css`), adapted:
- Light: background `#fbfbfb`, text `#0f0f0f`, pink `#faa2ca`, plum `#382731`.
  Dark: background `#2c2b29`, text `#fbfbfb`, pink `#f28cbb`. Deeper UI pink `#da5893`.
  Ink at 60% for secondary text, mid-gray `#808080` lines at 20%, washes at 10%.
- Radii: panel 16, card 12, control 10, chip 6 px. Root 15 px / 24 px line height.
- Fonts: display `ui-rounded, "SF Pro Rounded", system-ui, "Segoe UI Variable Display"`; UI
  `system-ui, -apple-system, "Segoe UI Variable Text"`; Chinese `"PingFang TC"/"PingFang SC"`,
  `"Microsoft JhengHei"/"Microsoft YaHei"` by script.
- Motion: Handy's glide easing `cubic-bezier(0.22, 1, 0.36, 1)`; nothing animated in the text column
  that could distract a reader.
- `cue` wordmark in pink with a plum outline (dark theme: pink with a light outline). Cue's own
  identity: same family as Handy, not a copy of its logo or mascot.
- Contrast for the reading text must meet WCAG AA in both themes.

## Suggested build order (builder may reorder)

1. Tauri shell that starts the engine sidecar from a dev venv, shows the main window (layout A, new
   look) on the existing event feed, with the engine still opening the mic itself.
2. Audio in Rust: capture, gain, gate, meter, pill; the engine receives PCM from the shell.
3. Settings window: Audio (with calibration, sound cues, test), Display.
4. Models: catalog, downloads, bundled llama-server, switching.
5. Meetings: Start/End, History with flags and glossary changes.
6. Glossary and This meeting pages in the app.
7. Packaging: macOS app bundle; Windows build; the engine frozen as a sidecar. Unsigned for now
   (ad-hoc signed on macOS; the user opens it once with "Open anyway"), installed by hand, no
   auto-update. Accepted consequence: macOS may ask for microphone permission again after an
   update. Developer ID signing, notarization, a Windows certificate and auto-update come later,
   before other churches use it.

## Left to the builder

- UI implementation inside the webview (plain HTML/CSS/JS or a small framework); keep it light.
- How the engine is frozen, how sidecars are located, and the exact local transport details,
  as long as `docs/protocol.md` describes them.
- Exact llama-server flags for Gemma 4 with thinking off (verify; the Ollama equivalent was
  `reasoning_effort: "none"`), and which GGUF repositories the catalog points at.
- Resampling method, meter windows, gate envelope details within the behaviour described above.
- Tests: keep the Python suite green; add Rust unit tests for gain/gate/calibration maths and the
  model catalog/downloader; a smoke test that the shell starts both sidecars.
