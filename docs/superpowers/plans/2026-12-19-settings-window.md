# Cue desktop app, plan 2: settings window (Audio, Display)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Handy-style settings window, opened from the main window's gear, where the interpreter
picks the meeting input, sets gain and noise gate against a live meter, calibrates for the room,
turns sound cues on or off, tests the input, and sets the display; plus the fixes deferred from
plan 1's final review, so the app is ready for the first real meeting.

**Architecture:** The Rust shell gains one audio-control lock (meeting, monitor, pipeline), a
"monitor" audio mode (meter only, nothing sent to the engine) used while the settings window shows
Audio, a recording tap on the pipeline (for calibration and the input test, memory only), a small
cpal playback module (sound cues, test playback), and settings updates by patch with an event to
every window. The settings window is plain HTML/JS in `app/ui` like the main window. The engine
binds its own port before loading models and reads the token from stdin.

**Tech Stack:** Tauri 2, Rust (cpal 0.16, tungstenite, rubato, serde), tauri-plugin-opener;
Python 3.12 engine (FastAPI, uvicorn); plain JS with `node --test`.

**Spec:** `docs/superpowers/specs/2026-12-16-desktop-app-design.md` (build-order step 3, section
"Settings window": Audio and Display; About). Deferred items: `CLAUDE.md`, "Deferred minor items
from plan 1's final review".

## Global Constraints

- No audio is written to disk, ever. Calibration and test recordings live in memory and are
  dropped when the command returns.
- Nothing may add latency between microphone and screen. Monitor mode, taps and playback must not
  block the processing thread (a tap is a copy into a Vec; playback runs on its own thread).
- Gain range −12 to +24 dB. Gate threshold in dBFS. Gate hold about 300 ms, look-ahead about 100 ms
  (unchanged).
- Calibration: noise floor = 95th percentile of short-window RMS over 5 s of room quiet; speech
  level = median RMS of windows above (noise floor + 10 dB) over 10 s of speech at the pulpit; gain
  puts the speech median near −20 dBFS, capped at +24 dB; gate = gained noise floor + 6 dB;
  margin = speech − noise: good ≥ 20 dB, usable 12 to 20 dB, poor < 12 dB with advice. Store the
  result and when it was taken.
- Built-in microphones are listed last with the warning "Will hear your own voice. Use the
  meeting microphone feed." They stay selectable.
- Sound cues: a soft chime on the default output at Start meeting and End meeting; on by default.
- Test input: record 5 s to memory, play it back, discard. Not available during a meeting.
- Controls in English, plain words, no em-dashes. Settings window: 150 px sidebar with the
  wordmark, active section in pink; content in cards with rows (Handy). Tokens from `theme.css`.
- Mac now, Windows later: no Mac-only code paths. Windows are created from async commands.
- Public repo: no settings, recordings or tokens committed; `python -m pytest` (hygiene check
  included) passes before each commit. No Claude attribution in commits.

## Review Focus

1. The settings window is open on Audio when a meeting starts or ends: the meter must keep
   running (monitor hands over to the meeting pipeline and back) and nothing is sent to the engine
   outside a meeting. Pinned by `audio_mode_*` tests (Task 5).
2. Calibration with a dead or muted input (all zeros) or with no speech louder than the room: a
   clear message, never NaN or −inf written into settings. Pinned in Task 6.
3. Both windows change settings at once (main window 繁/简 while the settings window drags gain):
   neither overwrites the other's change. Pinned by `patch_keeps_other_fields` (Task 4).
4. A damaged or hand-edited settings value (gain 99, theme "blue"): clamped or reset on load and
   on patch, never passed to the audio path. Pinned by `patch_clamps_and_rejects` (Task 4).
5. The engine crashes twice in an hour-long meeting: it is restarted again, not left dead after
   the first restart; repeated fast crashes still stop, with the reason visible. Pinned by
   `restart_budget_*` (Task 2).

---

### Task 1: Engine binds its port first and takes the token on stdin

Deferred items: "ready line before uvicorn binds the port", "token visible in argv".

**Files:**
- Modify: `cue/server.py` (`main`, `ready_line` call site, new `bind_socket`, `read_token_line`)
- Modify: `docs/protocol.md` (Launch, Ready, Token)
- Test: `tests/test_engine_pcm.py`

**Interfaces:**
- Produces: CLI `--port 0` means "pick a free port"; the ready line carries the real port.
  `--token-stdin`: the first stdin line is the token; the rest of stdin is watched as before.
  `bind_socket(host: str, port: int) -> socket.socket` (bound and listening).
  `read_token_line(stream) -> str` (reads one line, strips it).

- [ ] **Step 1: Failing tests**

```python
def test_bind_socket_listens_before_the_app_starts():
    from cue.server import bind_socket
    s = bind_socket("127.0.0.1", 0)
    port = s.getsockname()[1]
    assert port > 0
    socket.create_connection(("127.0.0.1", port), timeout=1).close()   # queued in the backlog
    s.close()

def test_token_from_stdin_leaves_the_rest_for_watch_parent():
    from cue.server import read_token_line, watch_parent
    r, w = os.pipe()
    os.write(w, b"abc123\n")
    stream = open(r, "rb")
    assert read_token_line(stream) == "abc123"
    fired = threading.Event()
    watch_parent(stream, fired.set)
    assert not fired.wait(0.2)           # pipe still open: the shell is alive
    os.close(w)
    assert fired.wait(2)
```

- [ ] **Step 2:** `python -m pytest tests/test_engine_pcm.py -q`: both fail (ImportError).
- [ ] **Step 3: Implement.** `bind_socket`: `socket.create_server((host, port), reuse_port=False)`
  then return it. In `main`: if `--token-stdin`, `cfg.token = read_token_line(sys.stdin.buffer)`
  before starting `watch_parent` on the same stream. Bind with `bind_socket(cfg.host, cfg.port)`,
  set `cfg.port = sock.getsockname()[1]` before `create_app`, then run
  `uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=[sock])`. The ready line in
  `lifespan` then names the bound port and is printed while the port already accepts connections.
- [ ] **Step 4:** `python -m pytest -q`: all pass. Manual: `python -m cue.server --asr replay
  --translator mock --port 0` prints a ready line with a real port and the screen loads on it.
- [ ] **Step 5:** `docs/protocol.md`: launch line becomes
  `<engine> --asr pcm --watch-parent --token-stdin --host 127.0.0.1 --port 0`; the shell writes
  `TOKEN\n` to stdin first, then holds it open; the engine binds before loading models and reports
  the port in the ready line. Commit `Engine: bind the port first, report it, token on stdin`.

### Task 2: Supervisor: token on stdin, port from the ready line, restart budget, restart command

Deferred items: "one automatic restart per app run; reason not shown", "EngineSupervisor::drop
window", "token in argv" (shell side).

**Files:**
- Modify: `app/src-tauri/src/engine.rs`, `app/src-tauri/src/main.rs`

**Interfaces:**
- Consumes: Task 1's launch contract.
- Produces: `EngineCommand { program, args, cwd, stdin_line: Option<String> }`;
  `EngineCommand::dev(repo_root: &Path, token: &str) -> EngineCommand` (no port);
  `EngineSupervisor::start(make_cmd: impl Fn() -> EngineCommand, ready_timeout, on_state)`;
  `pub fn restart_allowed(exits: &[Instant], now: Instant) -> bool`;
  `EngineState::Failed { reason }` unchanged. Tauri command `restart_engine()` (async).

- [ ] **Step 1: Failing tests** (in `engine.rs`; fakes now bind their own port:
  `s = socket.create_server(('127.0.0.1', 0)); port = s.getsockname()[1]`, and read the token
  line from stdin and print it to a file)

```rust
#[test] fn restart_budget_allows_spaced_crashes() {
    let now = Instant::now();
    assert!(restart_allowed(&[now - Duration::from_secs(3600)], now)); // one an hour ago
    assert!(restart_allowed(&[], now));
}
#[test] fn restart_budget_stops_fast_crash_loops() {
    let now = Instant::now();
    let e = [now - Duration::from_secs(100), now - Duration::from_secs(10)];
    assert!(!restart_allowed(&e, now));            // 2 exits within 5 minutes: stop
}
#[test] fn token_goes_to_stdin_not_argv() { /* dev(): args contain "--token-stdin" and no token;
    stdin_line == Some("tok"); fake engine writes the line it read to a file == "tok" */ }
#[test] fn ready_port_comes_from_the_engine() { /* fake binds port 0; Ready{port} == its port */ }
```

  Update `supervisor_reports_exit`: a fake that exits 0.3 s after ready, three times in a row, ends
  with `Failed { reason }` whose reason contains "stopped 2 times in 5 minutes" (wording below).
- [ ] **Step 2:** `cargo test --manifest-path app/src-tauri/Cargo.toml engine`: new tests fail.
- [ ] **Step 3: Implement.** `restart_allowed`: count exits within the last 300 s; allowed while
  that count is < 2. `run` loops while allowed (replace `ATTEMPTS`), pushing each exit time. Failed
  reasons, exact copy: `"The engine stopped 2 times in 5 minutes."`,
  `"The engine could not start: {e}"`, `"The engine did not become ready in {n} s."`. Write
  `stdin_line` + `\n` to the child's stdin right after spawn and keep the handle in the `Child`.
  Add a comment on `Drop` explaining the spawn-to-slot window and that `--watch-parent` covers it
  (keep the flag). `main.rs`: `restart_engine` drops the old supervisor (if any) and calls
  `start_engine` again; register it.
- [ ] **Step 4:** `cargo test ...`: all pass. Commit `App: engine token on stdin, port from the
  engine, restart budget and restart command`.

### Task 3: Audio fixes: per-window downmix, no fallback device, gate state on the meter, lag

Deferred items: "downmix picks the loudest sample", "pick_device(\"\") fallback", "measure lag".

**Files:**
- Modify: `app/src-tauri/src/audio/dsp.rs`, `audio/capture.rs`, `audio/mod.rs`

**Interfaces:**
- Produces: `downmix(interleaved: &[f32], channels: usize) -> Vec<f32>` (same signature, new rule);
  `NoiseGate::is_open(&self) -> bool`; `Level { db, bars, gate_open: bool }`;
  `pick_device(devices, "")` returns the default or `None`.

- [ ] **Step 1: Failing tests**

```rust
#[test] fn downmix_takes_the_louder_channel_whole() {
    // L: tone at -20 dBFS, R: different tone at -40 dBFS: output is exactly L, no mixing
    let l = sine(440.0, R, 0.05, 0.14); let r = sine(1000.0, R, 0.05, 0.014);
    let x: Vec<f32> = l.iter().zip(&r).flat_map(|(a, b)| [*a, *b]).collect();
    assert_eq!(downmix(&x, 2), l);
}
#[test] fn no_default_means_no_device() {
    let d = [dev("Scarlett 2i2 USB", false)];
    assert_eq!(pick_device(&d, ""), None);
}
#[test] fn gate_reports_open_and_closed() { /* -70 dB noise: !is_open(); then -20 dB tone: is_open() */ }
#[test] fn pipeline_adds_at_most_150_ms() {
    // collector() engine; a source that sends silence, then a single full-scale click at a known
    // time; measure the click's position in the 16 kHz output against its input time.
    // assert delay <= 150 ms (gate window 10 + look-ahead 100 + resampler); print the value.
}
```

  Keep `stereo_one_channel_silent_keeps_level` passing; update `pick_device_prefers_exact_then_substring`
  (empty with a default still picks the default).
- [ ] **Step 2:** `cargo test ... audio`: new tests fail.
- [ ] **Step 3: Implement.** Downmix: per call (one device buffer, about 10 ms), sum squares per
  channel and copy the loudest channel. `is_open`: the last decision window passed
  (`pass_until > n` and `pass_from <= n`, in input indices). `process_loop` sets
  `level.gate_open = gate.is_open()` before `on_level`.
- [ ] **Step 4:** All Rust tests pass; note the measured delay for Task 10. Commit
  `Audio: louder channel per buffer, no device without a default, gate state, lag test`.

### Task 4: Settings by patch, validated, shared with every window

Deferred-adjacent: the main window used to send its whole stale settings object.

**Files:**
- Modify: `app/src-tauri/src/settings.rs`, `app/src-tauri/src/main.rs`

**Interfaces:**
- Produces: new fields `sound_cues: bool` (default `true`) and
  `calibration: Option<Calibration>` (type from Task 6; add the field in Task 6, not here);
  `AppSettings::sanitized(self) -> AppSettings` (clamp gain −12..24, gate −90..0, text_size
  16..80; unknown theme -> "system", unknown script -> "hant"; NaN -> default);
  `AppSettings::patched(&self, patch: &serde_json::Value) -> anyhow::Result<AppSettings>`
  (object merge, then `sanitized`; non-object patch is an error). `load` returns `sanitized()`.
  Tauri command `update_settings(patch: Value) -> Result<AppSettings, String>` replaces
  `set_settings`; it saves, applies to audio (Task 5 wires that), and emits `settings-changed`
  with the full settings to all windows.

- [ ] **Step 1: Failing tests**

```rust
#[test] fn patch_keeps_other_fields() {
    let mut s = AppSettings::default(); s.script = "hans".into();
    let p = s.patched(&json!({"gain_db": 6.0})).unwrap();
    assert_eq!((p.gain_db, p.script.as_str()), (6.0, "hans"));
}
#[test] fn patch_clamps_and_rejects() {
    let s = AppSettings::default();
    let p = s.patched(&json!({"gain_db": 99.0, "gate_db": -200.0, "theme": "blue", "text_size": 3})).unwrap();
    assert_eq!((p.gain_db, p.gate_db, p.theme.as_str(), p.text_size), (24.0, -90.0, "system", 16));
    assert!(s.patched(&json!([1, 2])).is_err());
    assert!(s.patched(&json!({"gain_db": "loud"})).is_err());
}
#[test] fn load_sanitizes_a_hand_edited_file() { /* file with gain_db 50 loads as 24 */ }
#[test] fn sound_cues_default_on() { assert!(AppSettings::default().sound_cues); }
```

- [ ] **Step 2:** fails. **Step 3:** implement as above. **Step 4:** tests pass. Commit with
  Task 5 (the command needs Task 5's audio lock).

### Task 5: One audio-control lock; monitor mode; input state on request; async device list

Deferred items: "pill input state only from events (add get_input_state)", "race set_settings vs
engine restart (one audio-control mutex)", "list_inputs is sync".

**Files:**
- Modify: `app/src-tauri/src/meeting.rs`, `audio/mod.rs`, `main.rs`

**Interfaces:**
- Produces: `pub enum AudioMode { Off, Monitor, Send(u16) }`;
  `pub fn audio_mode(meeting_active: bool, engine_port: Option<u16>, monitor: bool) -> AudioMode`
  (replaces `capture_port`); `AudioPipeline::start(settings, port: Option<u16>, token, on_level,
  on_state)` (None: meter and taps only, no sender, no trailing silence);
  `InputState::Closed` (emitted when the pipeline stops). State `struct AudioCtl { pipeline,
  meeting, monitor, mode }` behind ONE `Mutex`, plus a separate `Mutex<Option<InputState>>` for the
  last input state (written from the capture thread, which must never take the AudioCtl lock:
  `sync_audio` joins that thread while holding it). Commands: `set_monitor(on: bool)`,
  `get_input_state() -> Option<InputState>`, `list_inputs` becomes `async`. `sync_audio` reads
  the engine port inside the AudioCtl lock and restarts the pipeline only if the mode or the input
  device changed. Lock order: AudioCtl, then `Engine.info`.

- [ ] **Step 1: Failing tests**

```rust
#[test] fn audio_mode_meeting_wins_over_monitor() {
    assert_eq!(audio_mode(true, Some(5000), true), AudioMode::Send(5000));
    assert_eq!(audio_mode(true, None, true), AudioMode::Monitor);   // engine restarting
    assert_eq!(audio_mode(false, Some(5000), true), AudioMode::Monitor);
    assert_eq!(audio_mode(false, Some(5000), false), AudioMode::Off);
    assert_eq!(audio_mode(true, None, false), AudioMode::Off);
}
#[test] fn monitor_meters_but_sends_nothing() {
    // collector() engine on a port that is NOT given to the pipeline (port None): levels arrive,
    // the collector never gets a connection.
}
#[test] fn stop_reports_closed() { /* last on_state after stop() is InputState::Closed */ }
```

- [ ] **Step 2:** fails. **Step 3:** implement; `set_monitor` from the settings window (Task 8);
  closing the settings window also turns monitor off (`WindowEvent::Destroyed` for label
  "settings"). `update_settings` (Task 4): under the AudioCtl lock, input change -> resync; else
  `pipeline.update(gain, gate)`.
- [ ] **Step 4:** `cargo test ...` all pass; `npx tauri dev` builds; main window still works
  (Start meeting, mute, End). Commit `App: settings by patch, one audio lock, monitor mode,
  input state on request`.

### Task 6: Recording tap and room calibration

**Files:**
- Create: `app/src-tauri/src/audio/calibrate.rs`
- Modify: `audio/mod.rs` (tap), `settings.rs` (field), `main.rs` (commands)

**Interfaces:**
- Produces: `pub enum Tap { Raw, Gated }` (Raw: mono after downmix, before mute and gain;
  Gated: after gain and gate, what the engine gets, at device rate);
  `pub struct Recording { pub rate: u32, pub samples: Vec<f32> }`;
  `AudioPipeline::record(&self, tap: Tap, secs: f32) -> anyhow::Result<Recording>` (blocking; error
  "No audio from the input." if fewer than half the samples arrive within secs + 2 s);
  `window_db(x: &[f32], rate: u32) -> Vec<f32>` (50 ms windows, floor −90);
  `noise_floor_db(rec: &Recording) -> f32` (95th percentile);
  `speech_level_db(rec: &Recording, noise_db: f32) -> Option<f32>` (median of windows above
  noise + 10; None if fewer than 10 such windows);
  `#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)] pub struct Calibration { noise_db,
  speech_db, margin_db, gain_db, gate_db: f32, rating: String /* good|usable|poor */, taken_at: u64
  /* unix seconds */ }`; `recommend(noise_db: f32, speech_db: f32, taken_at: u64) -> Calibration`
  (gain = clamp(−20 − speech, −12, 24) rounded to 0.5; gate = round(noise + gain + 6) clamped
  −90..0). Settings field `calibration: Option<Calibration>`. Commands (async):
  `calibrate_noise() -> Result<f32, String>` (5 s Raw; keeps the value in AudioCtl),
  `calibrate_speech() -> Result<Calibration, String>` (10 s Raw; needs a noise value first:
  "Measure the room quiet first."; does not save: the UI applies it with `update_settings`).
  Both fail with "Open the Audio page to use the input." when no pipeline runs.

- [ ] **Step 1: Failing tests** (`calibrate.rs`, using `testsig`)

```rust
#[test] fn quiet_room_and_clear_speech_is_good() {
    let n = noise_floor_db(&rec(noise(R, 5.0, -70.0)));
    assert!((n + 70.0).abs() < 1.5, "{n}");
    let speech = mix(sine(220.0, R, 10.0, 0.0447), noise(R, 10.0, -70.0));  // -30 dBFS RMS
    let s = speech_level_db(&rec(speech), n).unwrap();
    assert!((s + 30.0).abs() < 1.0, "{s}");
    let c = recommend(-70.0, -30.0, 1);
    assert_eq!((c.gain_db, c.gate_db, c.margin_db, c.rating.as_str()), (10.0, -54.0, 40.0, "good"));
}
#[test] fn margins_rate_usable_and_poor() {
    assert_eq!(recommend(-50.0, -35.0, 1).rating, "usable");
    assert_eq!(recommend(-45.0, -38.0, 1).rating, "poor");
}
#[test] fn gain_is_capped() { assert_eq!(recommend(-90.0, -60.0, 1).gain_db, 24.0); }
#[test] fn silence_never_gives_nan() {
    let zeros = rec(vec![0.0; R as usize * 5]);
    let n = noise_floor_db(&zeros);
    assert_eq!(n, -90.0);
    assert_eq!(speech_level_db(&zeros, n), None);
}
#[test] fn no_speech_above_the_room_is_none() {
    let n = noise_floor_db(&rec(noise(R, 5.0, -50.0)));
    assert_eq!(speech_level_db(&rec(noise(R, 10.0, -50.0)), n), None);
}
#[test] fn record_taps_the_live_pipeline() { /* live_tone(), port None: record(Tap::Raw, 0.3)
    returns ~0.3 s at 48 kHz with nonzero samples; record on a dead source errs */ }
```

- [ ] **Step 2:** fails. **Step 3:** implement; the tap is an `Arc<Mutex<Option<TapReq>>>` checked
  once per buffer in `process_loop` (copy into its Vec, send on a channel when full).
- [ ] **Step 4:** pass. Commit `Audio: recording tap and room calibration maths`.

### Task 7: Playback: sound cues and the input test

**Files:**
- Create: `app/src-tauri/src/audio/play.rs`
- Modify: `audio/mod.rs`, `main.rs`

**Interfaces:**
- Produces: `chime(rising: bool, rate: u32) -> Vec<f32>` (two soft notes, 0.3 s total: rising
  660 then 880 Hz for Start, falling 880 then 660 Hz for End; 10 ms attack, exponential decay,
  peak 0.2); `resample_linear(x: &[f32], from: u32, to: u32) -> Vec<f32>`;
  `play(samples: Vec<f32>, rate: u32) -> anyhow::Result<()>` (blocking until done, default output,
  mono copied to every channel, resampled to the device rate); `play_async(samples, rate)` (own
  thread, errors logged). `start_meeting` / `end_meeting` call `play_async(chime(..))` when
  `sound_cues` is on. Command `test_input() -> Result<(), String>` (async): refuses during a
  meeting ("End the meeting to test the input."), records 5 s of `Tap::Gated`, emits
  `test-input` `{phase: "recording" | "playing" | "done"}`, plays it back, drops it.

- [ ] **Step 1: Failing tests**

```rust
#[test] fn chime_is_soft_short_and_clickless() {
    let c = chime(true, 48_000);
    assert_eq!(c.len(), 14_400);
    assert!(c.iter().all(|v| v.abs() <= 0.21));
    assert!(c[0].abs() < 0.01 && c[c.len() - 1].abs() < 0.01);
}
#[test] fn chime_rises_for_start_and_falls_for_end() {
    let up = chime(true, 48_000); let (a, b) = up.split_at(7_200);
    assert!(zero_crossings(a) < zero_crossings(b));
    let down = chime(false, 48_000); let (a, b) = down.split_at(7_200);
    assert!(zero_crossings(a) > zero_crossings(b));
}
#[test] fn linear_resample_keeps_duration_and_pitch() {
    let y = resample_linear(&sine(440.0, 44_100, 1.0, 0.5), 44_100, 48_000);
    assert!((y.len() as i64 - 48_000).abs() <= 1);
    assert!((zero_crossings(&y) as i64 - 880).abs() <= 4);
}
```

- [ ] **Step 2:** fails. **Step 3:** implement. **Step 4:** pass; manual: Start meeting in the
  app plays the rising chime in the headphones, End the falling one. Commit
  `App: sound cues at Start and End meeting, input test playback`.

### Task 8: Settings window: shell, Display, About; main window follows settings

Deferred item: "the ↗ link probably does nothing in the Tauri window".

**Files:**
- Create: `app/ui/settings.html`, `app/ui/settings.css`, `app/ui/settings.js`
- Modify: `app/ui/index.html` (enable the gear), `app/ui/main.js`, `app/src-tauri/src/main.rs`,
  `app/src-tauri/Cargo.toml` (tauri-plugin-opener 2), `app/src-tauri/capabilities/default.json`
  (`"windows": ["main", "settings"]`)

**Interfaces:**
- Consumes: `update_settings`, `get_settings`, `settings-changed` (Task 4).
- Produces: command `open_settings(section: Option<String>)` (async; creates window label
  "settings", url `settings.html#<section>`, title "Cue settings", 780 x 560, min 640 x 460, or
  focuses it); command `open_reference(url: String) -> Result<(), String>` (opens in the system
  browser only if `url` starts with `https://www.recoveryversion.com.tw/`). Sidebar sections in this
  plan: Audio, Display, About (later plans add Models, Glossary, This meeting, History).
  Display rows: Theme (System / Light / Dark), Text size (16 to 80, with a sample line in Chinese),
  Default script (繁體 / 简体), Show English under each line (switch), Scripture panel (switch).
  About: "Cue {version}", "Code: MIT license", "Speech model: Nemotron Speech Streaming (NVIDIA
  Open Model License)", "Translation: Gemma 4 (Gemma Terms of Use)", "Recovery Version text belongs
  to Living Stream Ministry. Cue does not store it; references open the publisher's site."

- [ ] **Step 1:** In `main.js`: replace `saveSettings()` with `invoke("update_settings", {patch})`
  of only the changed keys; listen to `settings-changed` and re-apply; gear calls
  `open_settings`; the ↗ link calls `open_reference` and prevents default.
- [ ] **Step 2:** Build the window: same `theme.css`; the settings window applies the theme too.
  Card/row/switch/segmented styles in `settings.css` after Handy (radius card 12, control 10).
- [ ] **Step 3:** `cargo test`, `npm test` pass; manual in `npx tauri dev`: the gear opens one
  window (second click focuses it); changing text size or theme in Settings changes the main
  window at once and the reverse (繁/简 in the main window updates Display); ↗ opens the browser.
- [ ] **Step 4:** Commit `App: settings window with Display and About; ↗ opens the browser`.

### Task 9: Audio page

**Files:**
- Modify: `app/ui/settings.js`, `app/ui/settings.html`, `app/ui/settings.css`, `app/ui/lib.js`
- Test: `app/ui/tests/lib.test.js`

**Interfaces:**
- Consumes: `list_inputs`, `get_input_state`, `input-state`, `audio-level`, `set_monitor`,
  `calibrate_noise`, `calibrate_speech`, `test_input`, `test-input`, `meeting_state`,
  `meeting-state`, `update_settings`.
- Produces (lib.js, pure): `sortInputs(devices) -> devices` (built-in last, otherwise as given);
  `meterPos(db) -> 0..100` (−60 dBFS at 0, 0 dBFS at 100, clamped);
  `ratingText(rating) -> string` ("Good", "Usable", "Poor: move the microphone closer or use the
  sound desk feed.").

Page layout (cards): **Input** (select: "System default" then devices, built-in ones suffixed
"(built-in)"; the warning line under it when the open device is built-in; the device actually
open, from input state). **Level** (horizontal meter 0..100% with a pink fill, a marker at the gate
threshold, the fill dimmed while `gate_open` is false; Gain slider −12..+24 step 0.5 with value
"+6.0 dB"; Noise gate slider −80..−20 step 1 with "−54 dBFS"). **Calibrate for this room** (two
steps with buttons "Measure room quiet (5 s)" and "Measure speech (10 s)", a countdown, the result:
noise, speech, margin and rating, buttons "Use these settings" (patches gain_db, gate_db,
calibration) and "Cancel"; the stored calibration and its date when present). **Sound cues**
(switch). **Test input** (button "Test input (5 s)", phases "Recording…", "Playing back…";
disabled with the reason during a meeting).
Monitor: `set_monitor(true)` while Audio is the shown section and the window is visible
(`visibilitychange`), `false` otherwise.

- [ ] **Step 1: Failing tests** (`lib.test.js`)

```js
test("built-in inputs go last", () => {
  const d = [{ name: "MacBook Pro Microphone", is_builtin: true }, { name: "Scarlett 2i2 USB", is_builtin: false }];
  assert.deepEqual(sortInputs(d).map((x) => x.name), ["Scarlett 2i2 USB", "MacBook Pro Microphone"]);
});
test("meter position", () => {
  assert.equal(meterPos(-60), 0); assert.equal(meterPos(-90), 0);
  assert.equal(meterPos(-30), 50); assert.equal(meterPos(3), 100);
});
test("rating text gives advice when poor", () => {
  assert.match(ratingText("poor"), /closer|sound desk/);
});
```

- [ ] **Step 2:** `cd app && npm test`: fail. **Step 3:** implement. **Step 4:** pass; manual in
  `npx tauri dev`: meter moves with the built-in mic, the gate marker follows the slider, gain
  changes the meter, calibration runs both steps and "Use these settings" moves both sliders,
  test input plays back 5 s, all of it while no meeting runs and the main pill stays "Not started".
  Then Start meeting with Settings open: the meter keeps moving. Commit `App: Audio settings page`.

### Task 10: Main window: "No sound" while quiet, engine reason and restart, input state on load

**Files:**
- Modify: `app/ui/lib.js`, `app/ui/main.js`, `app/ui/main.css`; Test: `app/ui/tests/lib.test.js`

**Interfaces:**
- Produces: `pillState({engine, input, meeting, muted, quiet})` with new state `"quiet"`
  (after `muted`, before `listening`); labels: `"no-input"` -> "No input", `"quiet"` -> "No sound";
  `isQuiet(lastOpenMs, nowMs, limitMs = 20000) -> bool`. Pill title for "quiet": "Nothing above
  the noise gate for 20 s. Check the input and the gate in Settings." For `engine-down` the title
  is the shell's reason, and clicking the pill calls `restart_engine`. On load the main window
  calls `get_input_state`.

- [ ] **Step 1: Failing tests**

```js
test("quiet after 20 s below the gate in a meeting", () => {
  assert.equal(isQuiet(0, 19_999), false); assert.equal(isQuiet(0, 20_000), true);
  assert.equal(pillState({ engine: "ready", input: "listening", meeting: true, muted: false, quiet: true }), "quiet");
  assert.equal(pillState({ engine: "ready", input: "listening", meeting: true, muted: true, quiet: true }), "muted");
  assert.equal(pillLabel("quiet"), "No sound"); assert.equal(pillLabel("no-input"), "No input");
});
```

- [ ] **Step 2:** fail. **Step 3:** implement (`lastOpen` reset at Start meeting and unmute; a
  1 s interval re-renders). **Step 4:** pass. Commit `App: warn when nothing passes the gate;
  engine failure reason and restart`.

### Task 11: Verify end to end, update the notes

**Files:** `CLAUDE.md`, `CLAUDE.local.md`

- [ ] **Step 1:** `python -m pytest -q`, `cargo test --manifest-path app/src-tauri/Cargo.toml`,
  `cd app && npm test`: all pass (paste counts).
- [ ] **Step 2:** In `npx tauri dev`, with the real engine: settings window round trip, calibrate
  on the built-in mic, Start meeting with sound cue, speak, see lines, End meeting with cue,
  engine killed by hand (`kill <pid>`) restarts and the pill recovers.
- [ ] **Step 3:** `CLAUDE.md`: remove the deferred items that are done, record the measured
  pipeline delay, mark plan 2 done, next plan 3 (models). `CLAUDE.local.md`: where we left off.
  Commit `CLAUDE.md: plan 2 done`.
