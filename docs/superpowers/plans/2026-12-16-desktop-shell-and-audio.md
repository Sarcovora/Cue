# Cue desktop app, plan 1: shell, main window, Rust audio

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Tauri desktop app that starts the Python engine itself, shows the interpreter's
teleprompter (layout A, Handy look) in its own window, and feeds the engine audio captured,
gained, gated and metered in Rust, with the recording pill driven by the live level.

**Architecture:** Rust shell (Tauri v2) in `app/src-tauri` owns the window, the engine process and
the audio path (cpal capture, gain, noise gate, meter, resample to 16 kHz mono, binary WebSocket
frames to the engine). The engine is the existing Python `cue.server`, started by the shell with a
new `pcm` audio source, a port and a per-launch token. The window is plain HTML/CSS/JS in `app/ui`
(no bundler) that talks to the engine's existing event feed and to Rust through Tauri events.

**Tech Stack:** Tauri 2.x, Rust stable (≥ 1.85; run `rustup update stable`), cpal 0.15, rubato,
tokio, tokio-tungstenite, serde/serde_json, anyhow; Python 3.12 engine (FastAPI, existing);
Node ≥ 20 only for `node --test` of pure UI helpers.

**Spec:** `docs/superpowers/specs/2026-12-16-desktop-app-design.md` (build-order steps 1 and 2).

## Global Constraints

- macOS Apple Silicon now; nothing Mac-only in Rust or UI code paths (Windows comes next).
- No audio is ever written to disk. No transcript is ever written to disk.
- Nothing may add latency between microphone and screen: audio frames go out as soon as they are
  processed (100 ms frames), never batched behind UI work.
- UI text: plain language, no em-dashes. Chinese UI strings in Traditional with Simplified variants
  where the screen follows 繁/简.
- Handy tokens (spec "Look"): light `#fbfbfb` / text `#0f0f0f` / pink `#faa2ca` / plum `#382731`;
  dark `#2c2b29` / `#fbfbfb` / pink `#f28cbb`; UI pink `#da5893`; radii panel 16, card 12,
  control 10, chip 6 px; root 15 px / 24 px; glide easing `cubic-bezier(0.22, 1, 0.36, 1)`.
- The window's CSP allows frames from `https://www.recoveryversion.com.tw` only, and connections to
  `ws://127.0.0.1:*` and `http://127.0.0.1:*` only.
- Public repo: no settings, models, recordings or tokens committed; the hygiene test must stay green.
- Existing behaviour stays: `python -m cue.server` with `config.toml` works as before; all existing
  Python tests pass.

## Review Focus

1. The engine crashes or is killed during a meeting: the pill must say so (state `engine-down`),
   and the shell restarts it once automatically. Test: Task 4, `supervisor_reports_exit`.
2. The USB audio interface is unplugged mid-meeting: no crash, the pill shows `no-input`, and capture
   reopens by name when the device returns. Test: Task 6, `reopen_after_device_error`.
3. Interfaces that are not 48 kHz mono (44.1 kHz, 96 kHz, 2 channels with the feed on one channel):
   speech reaches the engine at 16 kHz at the right speed and level. Test: Task 5,
   `stereo_one_channel_silent_keeps_level` and `resamples_44100_and_96000`.
4. The first model load takes 20 s or more: the window shows a loading state, never a blank or an
   error, until the engine is ready (timeout 180 s). Test: Task 4, `waits_for_slow_ready_line`.
5. A previous engine is still holding a port, or two launches overlap: the shell picks a free port
   each launch and the engine child dies with the app. Test: Task 4, `child_killed_on_drop` and
   `free_port_is_bindable`.

---

## File structure

```
cue/asr/sources.py         + PcmFeed, pcm_chunks()          (engine side of audio frames)
cue/server.py              + "pcm" source, /audio endpoint, --token, ready line
docs/protocol.md           shell <-> engine contract (new)
tests/test_engine_pcm.py   engine pcm + token + ready line tests (new)
app/
  package.json             only scripts: "test": "node --test ui/tests"; devDependency @tauri-apps/cli
  ui/index.html            main window markup (layout A)
  ui/theme.css             Handy tokens, light/dark
  ui/main.css              layout A styles
  ui/main.js               feed rendering, 經文 panel + preload pool (ported), pill wiring
  ui/lib.js                pure helpers (pill bars, smoothing, state labels), ES module
  ui/tests/lib.test.js     node --test for lib.js
  src-tauri/
    Cargo.toml, build.rs, tauri.conf.json, capabilities/default.json, Info.plist (mic usage)
    src/main.rs            app setup: settings, supervisor, audio, commands, events
    src/settings.rs        AppSettings load/save (JSON in app data dir)
    src/engine.rs          EngineSupervisor: spawn, ready line, restart once, kill on drop
    src/audio/mod.rs       AudioPipeline: capture -> dsp -> resample -> sender; level events
    src/audio/capture.rs   cpal device listing, open by name, downmix
    src/audio/dsp.rs       gain, NoiseGate, LevelMeter (pure)
    src/audio/resample.rs  Resampler16k (rubato wrapper)
    src/audio/sender.rs    PcmSender: WebSocket client to the engine /audio
.github/workflows/ci.yml   + rust (macos, windows) and node jobs
```

---

### Task 1: Engine accepts audio frames over WebSocket

**Files:**
- Modify: `cue/asr/sources.py` (add `PcmFeed`, `pcm_chunks`)
- Modify: `cue/server.py` (source kind `"pcm"`, `@app.websocket("/audio")`)
- Test: `tests/test_engine_pcm.py`

**Interfaces:**
- Produces (Python):
  - `class PcmFeed: put(frame: np.ndarray) -> None; get(timeout: float) -> np.ndarray | None; clear() -> None` (thread-safe, bounded at 600 frames, drops oldest when full).
  - `def pcm_chunks(feed: PcmFeed, stop: threading.Event) -> Iterator[np.ndarray]` (yields until stop).
  - `App.pcm: PcmFeed`; `App.start_source("pcm")` runs `AudioASRSource` on `pcm_chunks(self.pcm, stop)`.
  - WebSocket `/audio`: binary messages, each a float32 little-endian, 16 kHz mono block of any length (the shell sends 1600 samples = 100 ms). Messages whose byte length is not a multiple of 4 are ignored. Frames received while the source is not `"pcm"` are dropped.
  - `--asr pcm` CLI value.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_engine_pcm.py
import threading, numpy as np
from fastapi.testclient import TestClient
from cue.asr.sources import PcmFeed, pcm_chunks
from cue.config import Config
from cue.server import create_app

def test_pcm_feed_is_fifo_and_bounded():
    f = PcmFeed(maxlen=3)
    for i in range(5):
        f.put(np.full(4, i, np.float32))
    assert [int(f.get(0.01)[0]) for _ in range(3)] == [2, 3, 4]
    assert f.get(0.01) is None

def test_pcm_chunks_stops():
    f, stop = PcmFeed(), threading.Event()
    f.put(np.ones(1600, np.float32))
    it = pcm_chunks(f, stop)
    assert len(next(it)) == 1600
    stop.set()
    assert list(it) == []

def test_audio_endpoint_delivers_frames_in_order():
    app = create_app(Config(asr="none", translator="mock"))
    core = app.state.core
    core.source_name = "pcm"            # as if started; the endpoint checks this
    with TestClient(app) as c, c.websocket_connect("/audio") as ws:
        ws.send_bytes(np.arange(1600, dtype="<f4").tobytes())
        ws.send_bytes(b"\x00\x01\x02")               # not a multiple of 4: ignored
        ws.send_bytes(np.full(1600, 7, "<f4").tobytes())
    a, b = core.pcm.get(1), core.pcm.get(1)
    assert a[0] == 0 and a[-1] == 1599 and b[0] == 7 and core.pcm.get(0.05) is None

def test_audio_dropped_when_not_listening():
    app = create_app(Config(asr="none", translator="mock"))
    with TestClient(app) as c, c.websocket_connect("/audio") as ws:
        ws.send_bytes(np.ones(1600, "<f4").tobytes())
    assert app.state.core.pcm.get(0.05) is None
```

- [ ] **Step 2: Run them and see them fail**

Run: `.venv/bin/python -m pytest tests/test_engine_pcm.py -q`
Expected: FAIL (`ImportError: cannot import name 'PcmFeed'`).

- [ ] **Step 3: Implement** `PcmFeed` (deque + `threading.Condition`), `pcm_chunks`, the `"pcm"` branch of `App.start_source` (loads `SherpaEngine` like `"sherpa"`, clears the feed first), and the `/audio` endpoint (receive bytes until disconnect; `np.frombuffer(data, "<f4")`; put only when `core.source_name == "pcm"`). `lifespan` starts the `"pcm"` source when `cfg.asr == "pcm"`. Do not import `sounddevice` on this path.

- [ ] **Step 4: Run all Python tests**

Run: `.venv/bin/python -m pytest -q`
Expected: all pass (existing 64 + 4 new).

- [ ] **Step 5: Commit**

```bash
git add cue/asr/sources.py cue/server.py tests/test_engine_pcm.py
git commit -m "Engine: accept 16 kHz PCM frames from the shell over /audio"
```

---

### Task 2: Engine launch contract (token, ready line) and protocol doc

**Files:**
- Modify: `cue/server.py` (`--token`, token check, ready line)
- Create: `docs/protocol.md`
- Test: `tests/test_engine_pcm.py` (append)

**Interfaces:**
- Produces:
  - CLI: `python -m cue.server --asr pcm --host 127.0.0.1 --port <N> --token <T>`.
  - When `cfg.token` is non-empty, every HTTP route and WebSocket (`/ws`, `/audio`, `/api/*`, `/`, `/context`) requires `?token=<T>` or header `X-Cue-Token: <T>`; otherwise HTTP 403 / WebSocket close code 4403. Empty token keeps today's behaviour.
  - After warmup and source start, the engine prints exactly one line to stdout and flushes: `CUE_ENGINE_READY {"port": <N>, "version": "<cue.__version__ or 0.1.0>"}`.
  - `Config.token: str = ""`.

- [ ] **Step 1: Write the failing tests**

```python
def test_token_required_when_set():
    app = create_app(Config(asr="none", translator="mock", token="s3cret"))
    with TestClient(app) as c:
        assert c.get("/api/state").status_code == 403
        assert c.get("/api/state?token=s3cret").status_code == 200
        assert c.get("/api/state", headers={"X-Cue-Token": "s3cret"}).status_code == 200

def test_ready_line_format(capsys):
    from cue.server import ready_line
    assert ready_line(51234).startswith('CUE_ENGINE_READY {"port": 51234')
```

(WebSocket rejection with code 4403 is covered by the Rust smoke test in Task 4.)

- [ ] **Step 2: Run and see them fail**

Run: `.venv/bin/python -m pytest tests/test_engine_pcm.py -q`
Expected: FAIL (403 not returned; `ready_line` missing).

- [ ] **Step 3: Implement** `ready_line(port: int) -> str`, a FastAPI middleware for HTTP and a check at the top of each WebSocket handler, `--token` in `main()`, and print + flush `ready_line` at the end of `lifespan` startup.

- [ ] **Step 4: Write `docs/protocol.md`**: launch arguments, ready line, token rules, `/audio` frame format, the event feed types emitted on `/ws` (`hello`, `snapshot`, `segment`, `delta`, `partial`, `scripture`, `scripture_preload`, `clear`) with their fields as they exist in `cue/pipeline.py`, and that any future engine must honour the same contract.

- [ ] **Step 5: Run all Python tests, then commit**

Run: `.venv/bin/python -m pytest -q` (all pass)
```bash
git add cue/server.py cue/config.py tests/test_engine_pcm.py docs/protocol.md
git commit -m "Engine: per-launch token, ready line, and the shell/engine protocol doc"
```

---

### Task 3: Tauri app skeleton with the main window

**Files:**
- Create: `app/package.json`, `app/src-tauri/{Cargo.toml,build.rs,tauri.conf.json,capabilities/default.json,Info.plist}`, `app/src-tauri/src/main.rs`, `app/src-tauri/src/settings.rs`, `app/ui/{index.html,theme.css,main.css,main.js,lib.js}`, `app/ui/tests/lib.test.js`
- Modify: `.github/workflows/ci.yml`, `.gitignore` (already ignores `target/`, `node_modules/`), `README.md` (developer section: `cd app && npm install && npx tauri dev`)

**Interfaces:**
- Produces (Rust):
  - `settings::AppSettings { input_device: String, gain_db: f32, gate_db: f32, theme: String, script: String, text_size: u32, show_english: bool, scripture_panel: bool }` with `Default` = `{"", 0.0, -60.0, "system", "hant", 34, true, true}`; `AppSettings::load(dir: &Path) -> AppSettings` (missing or corrupt file => default, never panics) and `save(&self, dir: &Path) -> anyhow::Result<()>` (atomic write to `settings.json`).
  - Tauri command `get_settings() -> AppSettings`; `set_settings(s: AppSettings)`.
- Produces (JS, `app/ui/lib.js`, ES module):
  - `barHeight(v: number) -> number` = `Math.max(3, Math.min(18, 3 + Math.pow(v, 0.7) * 15))`.
  - `smooth(prev: number[], next: number[]) -> number[]` = `prev*0.7 + next*0.3` elementwise.
  - `pillLabel(state: "idle"|"loading"|"listening"|"no-input"|"engine-down", script: "hant"|"hans") -> string` with Traditional: `未開始`, `載入中`, `聆聽中`, `沒有聲音`, `引擎已停止`; Simplified: `未开始`, `载入中`, `聆听中`, `没有声音`, `引擎已停止`.
  - `dbToLevel(db: number) -> number` mapping −60 dBFS..0 dBFS to 0..1, clamped.

- [ ] **Step 1: Write the failing JS tests**

```js
// app/ui/tests/lib.test.js
import { test } from "node:test"; import assert from "node:assert/strict";
import { barHeight, smooth, pillLabel, dbToLevel } from "../lib.js";
test("bars", () => { assert.equal(barHeight(0), 3); assert.equal(barHeight(1), 18); assert.equal(barHeight(5), 18); });
test("smooth", () => { assert.deepEqual(smooth([1, 0], [0, 1]).map(x => +x.toFixed(2)), [0.7, 0.3]); });
test("labels", () => { assert.equal(pillLabel("listening", "hant"), "聆聽中"); assert.equal(pillLabel("idle", "hans"), "未开始"); });
test("db", () => { assert.equal(dbToLevel(-90), 0); assert.equal(dbToLevel(0), 1); assert.equal(dbToLevel(-30), 0.5); });
```

- [ ] **Step 2: Run and see them fail**

Run: `cd app && node --test ui/tests` — Expected: FAIL (module not found).

- [ ] **Step 3: Write the failing Rust settings test** in `settings.rs`:
  `defaults_when_missing` (empty temp dir => `AppSettings::default()`), `defaults_when_corrupt` (file contains `{not json` => default), `round_trip` (save then load equals). Run `cargo test --manifest-path app/src-tauri/Cargo.toml` — Expected: FAIL to compile.

- [ ] **Step 4: Implement** `lib.js`; `settings.rs`; the Tauri v2 skeleton (`npx tauri init`-equivalent files written by hand): identifier `org.cue.app`, product name `Cue`, one window `main` (1200×800, min 800×500, title `Cue`) loading `ui/index.html`, CSP exactly as in Global Constraints, `Info.plist` with `NSMicrophoneUsageDescription` = "Cue listens to the meeting microphone feed to show the interpreter a live translation. Nothing is recorded." Port `cue/web/interpreter.html` into `ui/` as layout A in Handy's look (spec "Main window"): top bar with wordmark, pill (dot + 9 bars + label), 繁|简, A−/A+, ⚙︎ (disabled until plan 2), the text column and 經文 panel with its preload pool unchanged in behaviour. The engine URL comes from the Rust command `engine_info() -> {port, token}`, added in Task 4; until then (and whenever the call fails or returns nothing) the pill shows `loading` and the UI retries every second.

- [ ] **Step 5: Run tests**

Run: `cd app && node --test ui/tests` (4 pass) and `cargo test --manifest-path app/src-tauri/Cargo.toml` (3 pass).

- [ ] **Step 6: CI**: add jobs `rust` (macos-latest, windows-latest: `cargo test --manifest-path app/src-tauri/Cargo.toml`) and `ui` (ubuntu-latest: `cd app && node --test ui/tests`).

- [ ] **Step 7: Commit**

```bash
git add app .github/workflows/ci.yml README.md
git commit -m "App: Tauri skeleton, settings store, main window in layout A with Handy look"
```

---

### Task 4: Engine supervisor in Rust

**Files:**
- Create: `app/src-tauri/src/engine.rs`
- Modify: `app/src-tauri/src/main.rs` (start supervisor at setup; `engine_info` command; emit `engine-state` events)
- Test: unit + integration tests in `engine.rs` using a fake engine script

**Interfaces:**
- Consumes: Task 2 CLI and ready line.
- Produces:
  - `pub enum EngineState { Starting, Ready { port: u16 }, Exited { code: Option<i32> }, Failed(String) }` (serde, tag = "state", lowercase).
  - `pub struct EngineCommand { program: PathBuf, args: Vec<String>, cwd: PathBuf }`; `EngineCommand::dev(repo_root: &Path, port: u16, token: &str) -> EngineCommand` uses `.venv/bin/python` (Windows `.venv\Scripts\python.exe`) and `-m cue.server --asr pcm --host 127.0.0.1 --port <port> --token <token>`; env var `CUE_ENGINE_CMD` (whitespace-split) overrides program and leading args.
  - `pub fn parse_ready_line(line: &str) -> Option<u16>`.
  - `pub fn free_port() -> u16` (bind 127.0.0.1:0, read port, drop).
  - `pub fn new_token() -> String` (32 random hex chars).
  - `pub struct EngineSupervisor`; `EngineSupervisor::start(cmd: EngineCommand, ready_timeout: Duration, on_state: impl Fn(EngineState) + Send + 'static) -> EngineSupervisor`; restarts once after an unexpected exit (with a fresh port), then reports `Failed`; `Drop` kills the child.
  - Tauri command `engine_info() -> Option<{port: u16, token: String}>`; event `engine-state` with `EngineState`.

- [ ] **Step 1: Write the failing tests** (fake engine = a small Python script written to a temp dir by the test, run with the system `python3`/`python`):
  - `parse_ready_line("CUE_ENGINE_READY {\"port\": 51234, \"version\": \"0.1.0\"}") == Some(51234)`; garbage => `None`.
  - `free_port_is_bindable`: two calls return ports that can each be bound.
  - `reports_ready`: fake prints the ready line => states `[Starting, Ready{port}]`.
  - `waits_for_slow_ready_line`: fake sleeps 2 s then prints => `Ready` within a 10 s timeout; a fake that never prints => `Failed("engine did not become ready in 1s")` with a 1 s timeout.
  - `supervisor_reports_exit`: fake prints ready, exits 3 => `Exited{code: Some(3)}` then a restart (`Starting`, `Ready`), and after a second exit `Failed`.
  - `child_killed_on_drop`: fake prints ready and its PID then sleeps; drop the supervisor; the PID is gone within 2 s.

- [ ] **Step 2: Run and see them fail**

Run: `cargo test --manifest-path app/src-tauri/Cargo.toml engine` — Expected: FAIL to compile.

- [ ] **Step 3: Implement** with `std::process::Command` (stdout piped, read on a thread; stderr inherited so engine logs show in `tauri dev`), `rand` for the token. Wire into `main.rs`: on setup, repo root = `CARGO_MANIFEST_DIR/../..` in debug builds (release packaging is a later plan), start the supervisor, store `{port, token}` in managed state on `Ready`, emit `engine-state`. The UI shows `loading` until `Ready`, `engine-down` on `Exited`/`Failed`, and reconnects its WebSocket after a restart.

- [ ] **Step 4: Run tests**

Run: `cargo test --manifest-path app/src-tauri/Cargo.toml` — all pass.

- [ ] **Step 5: Manual smoke**: `cd app && npx tauri dev` with `config.toml` using the mock translator (`translator = "mock"`): the window opens, the pill goes `載入中` then `聆聽中`... (it will show `未開始`/no level until Task 6; feed connects). Kill the engine process from Activity Monitor: the pill shows `引擎已停止`, then recovers once.

- [ ] **Step 6: Commit**

```bash
git add app/src-tauri/src/engine.rs app/src-tauri/src/main.rs app/src-tauri/Cargo.toml app/ui/main.js
git commit -m "App: start, watch and restart the Python engine; connect the window to it"
```

---

### Task 5: Audio DSP and resampling (pure Rust)

**Files:**
- Create: `app/src-tauri/src/audio/dsp.rs`, `app/src-tauri/src/audio/resample.rs`, `app/src-tauri/src/audio/mod.rs` (module declarations only in this task)
- Test: unit tests in both files

**Interfaces:**
- Produces:
  - `pub fn db_to_gain(db: f32) -> f32` (`10^(db/20)`); `pub fn apply_gain(buf: &mut [f32], gain: f32)` (multiply, clamp to ±1.0).
  - `pub fn downmix(interleaved: &[f32], channels: usize) -> Vec<f32>`: for each frame take the channel sample with the largest absolute value (a feed on one channel of a stereo interface keeps its level).
  - `pub struct NoiseGate`; `NoiseGate::new(sample_rate: u32, threshold_db: f32, hold_ms: u32 = 300, lookahead_ms: u32 = 100)`; `process(&mut self, input: &[f32]) -> Vec<f32>` returns the same number of samples, delayed by the look-ahead, with samples zeroed while closed. Opens when the RMS of a 10 ms window ≥ threshold; stays open for `hold_ms` after the level drops; because of the look-ahead, the 100 ms before the opening window pass through.
  - `pub struct LevelMeter`; `LevelMeter::new(sample_rate: u32)`; `push(&mut self, input: &[f32]) -> Option<Level>` emits once per 33 ms of audio; `pub struct Level { db: f32, bars: [f32; 9] }` (serde) where `db` is RMS dBFS of the last 33 ms (floor −90) and `bars` are the dB-to-0..1 levels (−60..0 dBFS) of the last 9 RMS windows of 11 ms each, newest last.
  - `pub struct Resampler16k`; `Resampler16k::new(in_rate: u32) -> anyhow::Result<Self>`; `process(&mut self, mono: &[f32]) -> Vec<f32>` (rubato sinc; pass-through when `in_rate == 16000`).

- [ ] **Step 1: Write the failing tests** (sine helper `sine(freq, rate, secs, amp) -> Vec<f32>`):
  - `gain_math`: `db_to_gain(0.0) == 1.0`; `db_to_gain(6.0)` ≈ 1.995; `apply_gain` clamps 0.9×2 to 1.0.
  - `stereo_one_channel_silent_keeps_level`: interleaved L = sine amp 0.5, R = 0 => downmix peak ≈ 0.5.
  - `gate_silences_noise_below_threshold`: 1 s of white noise at −70 dBFS, gate −50 => output all zeros (after the look-ahead delay).
  - `gate_passes_speech_and_onset`: 0.5 s silence, then 0.5 s sine at −20 dBFS; output has non-zero samples starting no later than 100 ms before the sine's first sample position, i.e. onset is not clipped.
  - `gate_holds_300ms`: sine then silence => output stays open (non-zero or passes input) for 300 ms ± 15 ms after the sine ends, then zeros.
  - `meter_reports_sine_level`: full-scale sine amp 1.0 => `db` ≈ −3.0 ± 0.3; silence => `db == -90.0`; emits ~30 levels per second of input.
  - `resamples_44100_and_96000`: 1 s of 440 Hz at 44.1 kHz and at 96 kHz => 16000 ± 160 samples each, dominant frequency still ≈ 440 Hz (zero-crossing count 880 ± 10).

- [ ] **Step 2: Run and see them fail** — `cargo test ... audio` fails to compile.

- [ ] **Step 3: Implement** as specified (pure functions/structs, no allocation per sample beyond output buffers).

- [ ] **Step 4: Run tests** — all pass.

- [ ] **Step 5: Commit**

```bash
git add app/src-tauri/src/audio app/src-tauri/Cargo.toml
git commit -m "Audio: gain, noise gate with hold and look-ahead, level meter, 16 kHz resampler"
```

---

### Task 6: Capture, send to the engine, drive the pill

**Files:**
- Create: `app/src-tauri/src/audio/capture.rs`, `app/src-tauri/src/audio/sender.rs`
- Modify: `app/src-tauri/src/audio/mod.rs` (`AudioPipeline`), `app/src-tauri/src/main.rs` (start pipeline when the engine is `Ready`; commands), `app/ui/main.js` (pill)
- Test: unit tests in `capture.rs`, integration test in `sender.rs` with an in-process WebSocket server, a pipeline test with a fake input

**Interfaces:**
- Consumes: Task 5 (`apply_gain`, `downmix`, `NoiseGate`, `LevelMeter`, `Resampler16k`), Task 4 (`Ready{port}` + token), Task 1 (`/audio` frame format), Task 3 (`AppSettings`).
- Produces:
  - `pub struct InputDevice { name: String, channels: u16, sample_rate: u32, is_builtin: bool }` (serde); `pub fn list_inputs() -> Vec<InputDevice>`; `pub fn pick_device(devices: &[InputDevice], wanted: &str) -> Option<usize>` (exact name first, then case-insensitive substring; empty `wanted` => the system default's index, or None). `is_builtin` = name contains "MacBook", "Built-in" or "Microphone Array" (case-insensitive).
  - `pub struct PcmSender`; `PcmSender::connect(port: u16, token: &str) -> anyhow::Result<PcmSender>`; `send(&mut self, samples_16k: &[f32]) -> anyhow::Result<()>` sends whole 1600-sample frames (buffers the remainder), little-endian f32; reconnects on the next send after an error.
  - `pub struct AudioPipeline`; `AudioPipeline::start(settings: &AppSettings, port: u16, token: String, on_level: impl Fn(Level) + Send + 'static, on_state: impl Fn(InputState) + Send + 'static) -> AudioPipeline`; `pub enum InputState { Listening { device: String, builtin: bool }, NoInput(String) }`; `stop(self)`; `update(&self, gain_db: f32, gate_db: f32)` (takes effect on the next buffer).
  - On a stream error the pipeline reports `NoInput`, retries `pick_device` + open every 2 s, and reports `Listening` again when it succeeds.
  - Tauri: commands `list_inputs() -> Vec<InputDevice>`; events `audio-level` (`Level`) and `input-state` (`InputState`). UI: pill bars from `audio-level` through `smooth` + `barHeight`; label from `input-state` and `engine-state`; a built-in device shows the warning label `內建麥克風` / `内建麦克风` in amber (`#d97706` light, `#fbbf24` dark).

- [ ] **Step 1: Write the failing tests**
  - `pick_device_prefers_exact_then_substring`: devices `["MacBook Pro Microphone", "Scarlett 2i2 USB", "Scarlett 2i2 USB (2)"]`; `"Scarlett 2i2 USB"` => 1; `"scarlett"` => 1; `"Zoom"` => None.
  - `builtin_detection`: `"MacBook Pro Microphone"` and `"Microphone Array (Realtek)"` are built-in; `"Scarlett 2i2 USB"` is not.
  - `sender_frames_are_contiguous_f32le` (tokio test, in-process server on `free_port()` that checks `?token=`): send 4000 samples in uneven pieces (700, 1300, 2000) of a ramp `i as f32`; the server receives exactly two 6400-byte messages whose decoded samples are `0..3200` in order.
  - `reopen_after_device_error`: with a fake input source trait (`trait InputSource { fn open(&self, name: &str) -> anyhow::Result<Stream> }`) that fails twice then succeeds, the pipeline reports `NoInput` then `Listening` without panicking (use a 50 ms retry interval in the test constructor).

- [ ] **Step 2: Run and see them fail** — compile failure.

- [ ] **Step 3: Implement**: cpal input stream callback pushes interleaved buffers into a lock-free ring (or `crossbeam_channel` bounded at 64); a processing thread does downmix → gain → `NoiseGate` (threshold `gate_db`) → `Resampler16k` → `PcmSender`, and feeds the pre-gate, post-gain signal to `LevelMeter` (so the meter shows the gate's effect relative to the real level). In `main.rs`, start the pipeline on engine `Ready` with the saved settings, restart it with the new port after an engine restart, and emit the events.

- [ ] **Step 4: Run tests** — `cargo test --manifest-path app/src-tauri/Cargo.toml` all pass; `cd app && node --test ui/tests` pass; `.venv/bin/python -m pytest -q` pass.

- [ ] **Step 5: Live check (manual, real models)**: set `config.toml` back to the local translator; `cd app && npx tauri dev`; macOS asks for microphone permission for Cue (not the terminal); speak: the pill bars move, English partials appear, Chinese streams in; with a built-in mic selected (`settings.json` `input_device: "MacBook Pro Microphone"`) the amber `內建麥克風` label shows; unplug and replug a USB input if available: `沒有聲音` then recovery. Compare lag to the browser version (the screen's lag readout); it must not be worse.

- [ ] **Step 6: Commit**

```bash
git add app cue
git commit -m "App: capture audio in Rust, gate and meter it, stream it to the engine; live pill"
```

---

## Self-review notes

- Spec coverage for plan 1 (build-order steps 1-2): shell + window (Task 3), engine lifecycle (Task 4), Rust audio with gain/gate/meter (Tasks 5-6), built-in mic warning (Task 6), CSP and mic usage text (Task 3), protocol doc (Task 2). Settings window, calibration UI, sound cues, models/llama-server, meetings/history, glossary pages and packaging are later plans (spec build-order steps 3-7).
- Settings are edited in `settings.json` by hand until plan 2 adds the settings window.
