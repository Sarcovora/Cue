//! The audio path: capture, gain, noise gate, meter, resample to 16 kHz, send to the engine.

pub mod calibrate;
pub mod capture;
pub mod play;
pub mod dsp;
pub mod live;
pub mod resample;
pub mod sender;

pub use capture::{CpalSource, DataFn, ErrFn, InputSource, StreamGuard};
pub use dsp::Level;

use crate::settings::AppSettings;
use serde::Serialize;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, RecvTimeoutError};
use std::sync::{Arc, Mutex};
use std::thread::JoinHandle;
use std::time::Duration;

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "state", rename_all = "kebab-case")]
pub enum InputState {
    Listening { device: String, builtin: bool },
    NoInput { reason: String },
    /// The pipeline stopped (meeting ended, settings closed): the microphone is closed.
    Closed,
}

/// Which point of the pipeline a recording is taken from.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Tap {
    /// Mono, before mute and gain: what the room gives (calibration).
    Raw,
    /// After gain and noise gate, at the device rate: what the engine hears (input test).
    Gated,
}

/// A recording in progress; filled on the processing thread, never written anywhere.
struct TapReq {
    tap: Tap,
    secs: f32,
    want: usize,
    buf: Vec<f32>,
    rate: u32,
    done: mpsc::Sender<calibrate::Recording>,
}

pub struct Recorder(Arc<Mutex<Option<TapReq>>>);

impl Recorder {
    /// See AudioPipeline::record. If the pipeline stops meanwhile, this fails after the timeout.
    pub fn record(&self, tap: Tap, secs: f32) -> anyhow::Result<calibrate::Recording> {
        let (tx, rx) = mpsc::channel();
        *self.0.lock().unwrap() = Some(TapReq { tap, secs, want: 0, buf: Vec::new(), rate: 0, done: tx });
        let got = rx.recv_timeout(Duration::from_secs_f32(secs + 2.0));
        self.0.lock().unwrap().take(); // gave up or done: stop filling
        got.map_err(|_| anyhow::anyhow!("No audio from the input."))
    }
}

/// Silence sent when capture stops; longer than the engine's 1.2 s end-of-speech wait.
const TRAILING_SILENCE_S: f32 = 1.5;

enum Msg {
    Format { rate: u32, channels: usize },
    Data(Vec<f32>),
}

/// Capture -> downmix -> gain -> meter -> noise gate -> 16 kHz -> engine. Two threads: one owns the
/// device (open, watch, reopen), one does the processing, so a slow device never stalls sending.
pub struct AudioPipeline {
    stop: Arc<AtomicBool>,
    muted: Arc<AtomicBool>,
    params: Arc<Mutex<(f32, f32)>>, // (gain_db, gate_db)
    tap: Arc<Mutex<Option<TapReq>>>,
    live: Arc<Mutex<Option<live::Feed>>>,
    threads: Vec<JoinHandle<()>>,
}

impl AudioPipeline {
    pub fn start(
        settings: &AppSettings,
        port: Option<u16>,
        token: String,
        on_level: impl Fn(Level) + Send + 'static,
        on_state: impl Fn(InputState) + Send + 'static,
    ) -> AudioPipeline {
        Self::start_with(Arc::new(CpalSource), settings, port, token, on_level, on_state, Duration::from_secs(2))
    }

    /// `port`: the engine to send to; None = monitor (meter and taps only, nothing sent).
    pub fn start_with(
        source: Arc<dyn InputSource>,
        settings: &AppSettings,
        port: Option<u16>,
        token: String,
        on_level: impl Fn(Level) + Send + 'static,
        on_state: impl Fn(InputState) + Send + 'static,
        retry: Duration,
    ) -> AudioPipeline {
        let stop = Arc::new(AtomicBool::new(false));
        let muted = Arc::new(AtomicBool::new(false));
        let params = Arc::new(Mutex::new((settings.gain_db, settings.gate_db)));
        // bounded: if processing ever falls behind, the audio thread drops buffers instead of blocking
        let (tx, rx) = mpsc::sync_channel::<Msg>(256);
        let wanted = settings.input_device.clone();
        let cap = {
            let stop = stop.clone();
            std::thread::spawn(move || capture_loop(source, wanted, tx, on_state, retry, stop))
        };
        let tap = Arc::new(Mutex::new(None));
        let live = Arc::new(Mutex::new(None));
        let proc = {
            let (stop, params, muted, tap, live) = (stop.clone(), params.clone(), muted.clone(), tap.clone(), live.clone());
            std::thread::spawn(move || process_loop(rx, port, token, params, muted, tap, live, on_level, stop))
        };
        AudioPipeline { stop, muted, params, tap, live, threads: vec![cap, proc] }
    }

    /// Record `secs` seconds from a point of the pipeline, into memory. Blocks until done; fails
    /// with "No audio from the input." if the input does not deliver it in time.
    pub fn record(&self, tap: Tap, secs: f32) -> anyhow::Result<calibrate::Recording> {
        self.recorder().record(tap, secs)
    }

    /// A handle for recording without holding on to the pipeline (or the lock around it).
    pub fn recorder(&self) -> Recorder {
        Recorder(self.tap.clone())
    }

    /// New gain / gate values take effect on the next buffer.
    pub fn update(&self, gain_db: f32, gate_db: f32) {
        *self.params.lock().unwrap() = (gain_db, gate_db);
    }

    /// Listen live: copy what the engine hears (after gain and gate) into `feed`; None stops it.
    pub fn set_live(&self, feed: Option<live::Feed>) {
        *self.live.lock().unwrap() = feed;
    }

    /// Muted: the engine gets silence (so a phrase in progress still finishes) and the meter
    /// reads zero. The device stays open, so unmuting is instant.
    pub fn set_muted(&self, muted: bool) {
        self.muted.store(muted, Ordering::SeqCst);
    }

    /// Stops capture after sending a short silence, so the engine finishes the last phrase.
    pub fn stop(self) {}
}

impl Drop for AudioPipeline {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
        for t in self.threads.drain(..) {
            let _ = t.join();
        }
    }
}

fn no_input(reason: String) -> InputState {
    InputState::NoInput { reason: capture::no_input_reason(reason, cfg!(windows)) }
}

fn capture_loop(
    source: Arc<dyn InputSource>,
    wanted: String,
    tx: mpsc::SyncSender<Msg>,
    on_state: impl Fn(InputState),
    retry: Duration,
    stop: Arc<AtomicBool>,
) {
    let mut last: Option<InputState> = None;
    let mut report = |st: InputState| {
        let same_kind = matches!((&last, &st), (Some(InputState::NoInput { .. }), InputState::NoInput { .. }));
        if last.as_ref() != Some(&st) && !same_kind {
            on_state(st.clone());
        }
        last = Some(st);
    };
    let wait = |d: Duration| {
        let end = std::time::Instant::now() + d;
        while !stop.load(Ordering::SeqCst) && std::time::Instant::now() < end {
            std::thread::sleep(Duration::from_millis(20));
        }
    };
    while !stop.load(Ordering::SeqCst) {
        let devices = source.devices();
        let Some(i) = capture::pick_device(&devices, &wanted) else {
            report(no_input(format!("input {wanted:?} is not connected")));
            wait(retry);
            continue;
        };
        let dev = devices[i].clone();
        let failed = Arc::new(Mutex::new(None::<String>));
        let _ = tx.send(Msg::Format { rate: dev.sample_rate, channels: dev.channels as usize });
        let data_tx = tx.clone();
        let data: DataFn = Box::new(move |x: &[f32]| {
            let _ = data_tx.try_send(Msg::Data(x.to_vec()));
        });
        let f2 = failed.clone();
        let err: ErrFn = Box::new(move |e: String| {
            *f2.lock().unwrap() = Some(e);
        });
        let guard = match source.open(&dev, data, err) {
            Ok(g) => g,
            Err(e) => {
                report(no_input(e.to_string()));
                wait(retry);
                continue;
            }
        };
        report(InputState::Listening { device: dev.name.clone(), builtin: dev.is_builtin });
        // Keep checking which device is wanted: when an unplugged interface comes back (or the
        // system default changes), move to it instead of staying on the built-in microphone.
        let mut next_check = std::time::Instant::now() + retry;
        while !stop.load(Ordering::SeqCst) && failed.lock().unwrap().is_none() {
            std::thread::sleep(Duration::from_millis(20));
            if std::time::Instant::now() >= next_check {
                next_check = std::time::Instant::now() + retry;
                let now = source.devices();
                let picked = capture::pick_device(&now, &wanted).map(|i| now[i].name.clone());
                if picked.is_some() && picked.as_deref() != Some(dev.name.as_str()) {
                    break;
                }
            }
        }
        drop(guard);
        let reason = failed.lock().unwrap().take();
        if let Some(reason) = reason {
            report(no_input(reason));
            wait(retry);
        }
    }
    report(InputState::Closed);
}

/// Copy into a recording in progress at this point of the pipeline; send it when complete.
fn feed_tap(req: &mut Option<TapReq>, at: Tap, x: &[f32], rate: u32) {
    let Some(r) = req.as_mut().filter(|r| r.tap == at) else { return };
    if r.rate != rate {
        // first buffer (or the device changed): (re)start at this rate
        r.rate = rate;
        r.want = (rate as f32 * r.secs) as usize;
        r.buf = Vec::with_capacity(r.want);
    }
    let take = (r.want - r.buf.len()).min(x.len());
    r.buf.extend_from_slice(&x[..take]);
    if r.buf.len() >= r.want {
        let r = req.take().unwrap();
        let _ = r.done.send(calibrate::Recording { rate: r.rate, samples: r.buf });
    }
}

#[allow(clippy::too_many_arguments)]
fn process_loop(
    rx: mpsc::Receiver<Msg>,
    port: Option<u16>,
    token: String,
    params: Arc<Mutex<(f32, f32)>>,
    muted: Arc<AtomicBool>,
    tap: Arc<Mutex<Option<TapReq>>>,
    live: Arc<Mutex<Option<live::Feed>>>,
    on_level: impl Fn(Level),
    stop: Arc<AtomicBool>,
) {
    let mut sender = port.map(|p| sender::PcmSender::lazy(p, &token));
    // (channels, device rate, gate, meter, resampler)
    let mut chain: Option<(usize, u32, dsp::NoiseGate, dsp::LevelMeter, resample::Resampler16k)> = None;
    let mut gate_db = f32::NAN;
    let mut warned = false;
    while !stop.load(Ordering::SeqCst) {
        match rx.recv_timeout(Duration::from_millis(100)) {
            Ok(Msg::Format { rate, channels }) => {
                let gate = params.lock().unwrap().1;
                gate_db = gate;
                chain = resample::Resampler16k::new(rate)
                    .ok()
                    .map(|r| (channels.max(1), rate, dsp::NoiseGate::new(rate, gate), dsp::LevelMeter::new(rate), r));
            }
            Ok(Msg::Data(x)) => {
                let Some((channels, rate, gate, meter, resampler)) = chain.as_mut() else { continue };
                let (gain_db, new_gate) = *params.lock().unwrap();
                if new_gate != gate_db {
                    gate.set_threshold(new_gate);
                    gate_db = new_gate;
                }
                let mut mono = dsp::downmix(&x, *channels);
                let mut tap_req = tap.lock().unwrap();
                feed_tap(&mut tap_req, Tap::Raw, &mono, *rate);
                if muted.load(Ordering::SeqCst) {
                    mono.fill(0.0);
                } else {
                    dsp::apply_gain(&mut mono, dsp::db_to_gain(gain_db));
                }
                let gated = gate.process(&mono);
                feed_tap(&mut tap_req, Tap::Gated, &gated, *rate);
                drop(tap_req);
                if let Some(feed) = live.lock().unwrap().as_ref() {
                    feed.push(&gated, *rate);
                }
                if let Some(mut level) = meter.push(&mono) {
                    level.gate_open = gate.is_open();
                    on_level(level);
                }
                let Some(sender) = sender.as_mut() else { continue }; // monitor: nothing sent
                let out = resampler.process(&gated);
                if let Err(e) = sender.send(&out) {
                    if !warned {
                        eprintln!("[audio] engine not reachable yet: {e}");
                        warned = true;
                    }
                } else {
                    warned = false;
                }
            }
            Err(RecvTimeoutError::Timeout) => {}
            Err(RecvTimeoutError::Disconnected) => break,
        }
    }
    // End of capture: push silence through the gate and resampler (which also releases the audio
    // they still hold), long enough for the engine's end-of-speech detection (1.2 s) to finish
    // the last phrase.
    if let (Some((_, rate, gate, _, resampler)), Some(sender)) = (chain.as_mut(), sender.as_mut()) {
        let tail = (*rate as f32 * TRAILING_SILENCE_S) as usize;
        let silence = vec![0.0f32; gate.delay() + tail];
        let out = resampler.process(&gate.process(&silence));
        let _ = sender.send(&out);
        let _ = sender.send(&resampler.flush());
    }
}

#[cfg(test)]
pub(crate) mod testsig {
    /// A sine wave: `secs` seconds at `rate`, peak `amp`, starting at the given phase (radians).
    pub fn sine(freq: f32, rate: u32, secs: f32, amp: f32) -> Vec<f32> {
        sine_phase(freq, rate, secs, amp, 0.0)
    }
    pub fn sine_phase(freq: f32, rate: u32, secs: f32, amp: f32, phase: f32) -> Vec<f32> {
        let n = (rate as f32 * secs) as usize;
        (0..n).map(|i| amp * (2.0 * std::f32::consts::PI * freq * i as f32 / rate as f32 + phase).sin()).collect()
    }
    /// Deterministic white noise with the given RMS level in dBFS.
    pub fn noise(rate: u32, secs: f32, db: f32) -> Vec<f32> {
        let n = (rate as f32 * secs) as usize;
        let amp = 10f32.powf(db / 20.0) * 3f32.sqrt(); // uniform in [-a, a] has RMS a/sqrt(3)
        let mut x: u32 = 12345;
        (0..n).map(|_| {
            x ^= x << 13; x ^= x >> 17; x ^= x << 5;
            amp * ((x as f32 / u32::MAX as f32) * 2.0 - 1.0)
        }).collect()
    }
    pub fn zero_crossings(x: &[f32]) -> usize {
        x.windows(2).filter(|w| (w[0] < 0.0) != (w[1] < 0.0)).count()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::audio::capture::{InputDevice, InputSource};
    use crate::settings::AppSettings;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::sync::{Arc, Mutex};
    use std::time::{Duration, Instant};

    /// A fake microphone: fails to open `fail_opens` times, then delivers a tone. The first
    /// `breaks` streams it opens report an error after `break_after` buffers (like a USB unplug).
    struct FakeSource { fail_opens: AtomicUsize, breaks: AtomicUsize, break_after: usize }

    impl InputSource for FakeSource {
        fn devices(&self) -> Vec<InputDevice> {
            vec![InputDevice { name: "Scarlett 2i2 USB".into(), channels: 1, sample_rate: 48_000, is_builtin: false, is_default: true }]
        }
        fn open(&self, _d: &InputDevice, mut data: DataFn, mut err: ErrFn) -> anyhow::Result<StreamGuard> {
            if self.fail_opens.load(Ordering::SeqCst) > 0 {
                self.fail_opens.fetch_sub(1, Ordering::SeqCst);
                anyhow::bail!("device not available");
            }
            let break_after = if self.breaks.load(Ordering::SeqCst) > 0 {
                self.breaks.fetch_sub(1, Ordering::SeqCst);
                Some(self.break_after)
            } else {
                None
            };
            std::thread::spawn(move || {
                let tone = crate::audio::testsig::sine(440.0, 48_000, 0.01, 0.3);
                for i in 0..50 {
                    if break_after == Some(i) { err("device unplugged".into()); return; }
                    data(&tone);
                    std::thread::sleep(Duration::from_millis(10));
                }
            });
            Ok(Box::new(()))
        }
    }

    fn run(src: FakeSource, secs: u64, until: impl Fn(&[String]) -> bool) -> (Vec<String>, usize) {
        let states = Arc::new(Mutex::new(Vec::<String>::new()));
        let levels = Arc::new(AtomicUsize::new(0));
        let (s2, l2) = (states.clone(), levels.clone());
        let p = AudioPipeline::start_with(
            Arc::new(src), &AppSettings::default(), Some(crate::engine::free_port()), "t".into(),
            move |_lv| { l2.fetch_add(1, Ordering::SeqCst); },
            move |st| s2.lock().unwrap().push(match st {
                InputState::Listening { .. } => "listening".to_string(),
                InputState::NoInput { .. } => "no-input".to_string(),
                InputState::Closed => "closed".to_string(),
            }),
            Duration::from_millis(50),
        );
        let end = Instant::now() + Duration::from_secs(secs);
        while !until(&states.lock().unwrap()) && Instant::now() < end {
            std::thread::sleep(Duration::from_millis(20));
        }
        std::thread::sleep(Duration::from_millis(150)); // let a few level readings arrive
        p.stop();
        let v = states.lock().unwrap().clone();
        (v, levels.load(Ordering::SeqCst))
    }

    /// A fake whose device list can change while running, like plugging in a USB interface.
    struct SwitchingSource { devices: Mutex<Vec<InputDevice>> }

    impl InputSource for SwitchingSource {
        fn devices(&self) -> Vec<InputDevice> { self.devices.lock().unwrap().clone() }
        fn open(&self, _d: &InputDevice, mut data: DataFn, _err: ErrFn) -> anyhow::Result<StreamGuard> {
            let stop = Arc::new(std::sync::atomic::AtomicBool::new(false));
            let s2 = stop.clone();
            std::thread::spawn(move || {
                let tone = crate::audio::testsig::sine(440.0, 48_000, 0.01, 0.3);
                // Paced by the clock, like a real device: a late wake-up (a busy CI runner can
                // sleep 40 ms for 10) sends every buffer it owes instead of falling behind.
                let start = Instant::now();
                let mut sent: u128 = 0;
                while !s2.load(Ordering::SeqCst) {
                    while sent <= start.elapsed().as_millis() / 10 { data(&tone); sent += 1; }
                    std::thread::sleep(Duration::from_millis(10));
                }
            });
            struct StopOnDrop(Arc<std::sync::atomic::AtomicBool>);
            impl Drop for StopOnDrop { fn drop(&mut self) { self.0.store(true, Ordering::SeqCst); } }
            Ok(Box::new(StopOnDrop(stop)))
        }
    }

    fn input(name: &str, default: bool) -> InputDevice {
        InputDevice { name: name.into(), channels: 1, sample_rate: 48_000,
                      is_builtin: crate::audio::capture::is_builtin(name), is_default: default }
    }

    #[test]
    fn follows_the_default_back_to_the_interface_when_it_returns() {
        // Review finding: with no input chosen, an unplug moves capture to the built-in mic; when
        // the interface comes back, capture must move back to it (not keep hearing the interpreter).
        let src = Arc::new(SwitchingSource { devices: Mutex::new(vec![input("MacBook Pro Microphone", true)]) });
        let states = Arc::new(Mutex::new(Vec::<InputState>::new()));
        let s2 = states.clone();
        let p = AudioPipeline::start_with(src.clone(), &AppSettings::default(), Some(crate::engine::free_port()), "t".into(),
            |_| {}, move |st| s2.lock().unwrap().push(st), Duration::from_millis(50));
        std::thread::sleep(Duration::from_millis(200));
        *src.devices.lock().unwrap() = vec![input("MacBook Pro Microphone", false), input("Scarlett 2i2 USB", true)];
        let end = Instant::now() + Duration::from_secs(3);
        let on_interface = |v: &[InputState]| v.iter().any(|s| matches!(s, InputState::Listening { device, .. } if device == "Scarlett 2i2 USB"));
        while !on_interface(&states.lock().unwrap()) && Instant::now() < end { std::thread::sleep(Duration::from_millis(20)); }
        p.stop();
        let v = states.lock().unwrap().clone();
        assert!(matches!(&v[0], InputState::Listening { device, builtin: true } if device == "MacBook Pro Microphone"), "{v:?}");
        assert!(on_interface(&v), "never moved back to the interface: {v:?}");
    }

    /// A stand-in engine that records every 16 kHz sample it is sent, in order.
    fn collector() -> (u16, Arc<Mutex<Vec<f32>>>) {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let got = Arc::new(Mutex::new(Vec::new()));
        let g = got.clone();
        std::thread::spawn(move || {
            let (stream, _) = listener.accept().unwrap();
            let mut ws = tungstenite::accept(stream).unwrap();
            while let Ok(msg) = ws.read() {
                if let tungstenite::Message::Binary(b) = msg {
                    g.lock().unwrap().extend(b.chunks_exact(4).map(|c| f32::from_le_bytes([c[0], c[1], c[2], c[3]])));
                }
            }
        });
        (port, got)
    }

    fn live_tone() -> Arc<SwitchingSource> {
        Arc::new(SwitchingSource { devices: Mutex::new(vec![input("Scarlett 2i2 USB", true)]) })
    }

    #[test]
    fn mute_sends_silence_and_flattens_the_meter() {
        let (port, got) = collector();
        let levels = Arc::new(Mutex::new(Vec::<Level>::new()));
        let l2 = levels.clone();
        let p = AudioPipeline::start_with(live_tone(), &AppSettings::default(), Some(port), "t".into(),
            move |lv| l2.lock().unwrap().push(lv), |_| {}, Duration::from_millis(50));
        std::thread::sleep(Duration::from_millis(500));
        assert!(got.lock().unwrap().iter().any(|v| *v != 0.0), "tone never reached the engine");
        assert!(levels.lock().unwrap().last().unwrap().gate_open, "a loud tone must open the gate");
        p.set_muted(true);
        std::thread::sleep(Duration::from_millis(300));      // let the gate's look-ahead drain
        let mark = got.lock().unwrap().len();
        let lv_mark = levels.lock().unwrap().len();
        std::thread::sleep(Duration::from_millis(500));
        let after: Vec<f32> = got.lock().unwrap()[mark..].to_vec();
        assert!(after.len() >= 3200, "audio stopped flowing while muted ({} samples)", after.len());
        assert!(after.iter().all(|v| *v == 0.0), "sound sent while muted");
        assert!(levels.lock().unwrap()[lv_mark..].iter().all(|l| l.bars.iter().all(|b| *b == 0.0)));
        assert!(!levels.lock().unwrap().last().unwrap().gate_open, "muted: the gate is closed");
        p.set_muted(false);
        std::thread::sleep(Duration::from_millis(500));
        assert!(got.lock().unwrap()[mark + after.len()..].iter().any(|v| *v != 0.0), "no sound after unmute");
    }

    #[test]
    fn stopping_sends_trailing_silence_so_the_last_phrase_finishes() {
        let (port, got) = collector();
        let p = AudioPipeline::start_with(live_tone(), &AppSettings::default(), Some(port), "t".into(),
            |_| {}, |_| {}, Duration::from_millis(50));
        std::thread::sleep(Duration::from_millis(500));
        p.stop();
        std::thread::sleep(Duration::from_millis(200));
        let v = got.lock().unwrap().clone();
        let trailing = v.iter().rev().take_while(|x| **x == 0.0).count();
        assert!(trailing >= 16_000 * 13 / 10, "only {trailing} samples of silence after stop");
    }

    /// A source that sends real-time 10 ms buffers of silence and, once, a 20 ms burst; it records
    /// when the burst was handed to the pipeline.
    struct BurstSource { sent_at: Arc<Mutex<Option<Instant>>> }

    impl InputSource for BurstSource {
        fn devices(&self) -> Vec<InputDevice> { vec![input("Scarlett 2i2 USB", true)] }
        fn open(&self, _d: &InputDevice, mut data: DataFn, _err: ErrFn) -> anyhow::Result<StreamGuard> {
            let stop = Arc::new(std::sync::atomic::AtomicBool::new(false));
            let (s2, at) = (stop.clone(), self.sent_at.clone());
            std::thread::spawn(move || {
                let quiet = vec![0.0f32; 480];
                let burst = crate::audio::testsig::sine(440.0, 48_000, 0.01, 0.5);
                let start = Instant::now();
                let mut i: u32 = 0;
                while !s2.load(Ordering::SeqCst) {
                    if i == 50 || i == 51 {
                        if i == 50 { *at.lock().unwrap() = Some(Instant::now()); }
                        data(&burst);
                    } else {
                        data(&quiet);
                    }
                    i += 1;
                    let next = start + Duration::from_millis(10 * i as u64);
                    if let Some(d) = next.checked_duration_since(Instant::now()) { std::thread::sleep(d); }
                }
            });
            struct StopOnDrop(Arc<std::sync::atomic::AtomicBool>);
            impl Drop for StopOnDrop { fn drop(&mut self) { self.0.store(true, Ordering::SeqCst); } }
            Ok(Box::new(StopOnDrop(stop)))
        }
    }

    #[test]
    fn pipeline_adds_little_lag() {
        // Wall-clock time from the device handing over a sound to the engine receiving it. The
        // gate's look-ahead (100 ms) and decision window (10 ms) are the floor; framing and the
        // resampler must add little on top.
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let got_at = Arc::new(Mutex::new(None::<Instant>));
        let g = got_at.clone();
        std::thread::spawn(move || {
            let (stream, _) = listener.accept().unwrap();
            let mut ws = tungstenite::accept(stream).unwrap();
            while let Ok(msg) = ws.read() {
                if let tungstenite::Message::Binary(b) = msg {
                    let loud = b.chunks_exact(4).any(|c| f32::from_le_bytes([c[0], c[1], c[2], c[3]]).abs() > 0.1);
                    if loud && g.lock().unwrap().is_none() { *g.lock().unwrap() = Some(Instant::now()); }
                }
            }
        });
        let sent_at = Arc::new(Mutex::new(None::<Instant>));
        let p = AudioPipeline::start_with(Arc::new(BurstSource { sent_at: sent_at.clone() }), &AppSettings::default(),
            Some(port), "t".into(), |_| {}, |_| {}, Duration::from_millis(50));
        let end = Instant::now() + Duration::from_secs(3);
        while got_at.lock().unwrap().is_none() && Instant::now() < end { std::thread::sleep(Duration::from_millis(5)); }
        p.stop();
        let (s, r) = (sent_at.lock().unwrap().unwrap(), got_at.lock().unwrap().expect("burst never arrived"));
        let lag = r.duration_since(s);
        eprintln!("pipeline lag: {} ms", lag.as_millis());
        assert!(lag <= Duration::from_millis(160), "lag {} ms", lag.as_millis());
    }

    #[test]
    fn monitor_meters_but_sends_nothing() {
        // an engine listening, but the pipeline is not given its port: nothing may reach it
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        listener.set_nonblocking(true).unwrap();
        let levels = Arc::new(AtomicUsize::new(0));
        let l2 = levels.clone();
        let p = AudioPipeline::start_with(live_tone(), &AppSettings::default(), None, "t".into(),
            move |_| { l2.fetch_add(1, Ordering::SeqCst); }, |_| {}, Duration::from_millis(50));
        std::thread::sleep(Duration::from_millis(400));
        p.stop();
        assert!(levels.load(Ordering::SeqCst) > 0, "monitor must drive the meter");
        assert!(listener.accept().is_err(), "monitor connected to the engine");
    }

    #[test]
    fn stop_reports_closed() {
        let states = Arc::new(Mutex::new(Vec::<InputState>::new()));
        let s2 = states.clone();
        let p = AudioPipeline::start_with(live_tone(), &AppSettings::default(), None, "t".into(),
            |_| {}, move |st| s2.lock().unwrap().push(st), Duration::from_millis(50));
        std::thread::sleep(Duration::from_millis(200));
        p.stop();
        let v = states.lock().unwrap().clone();
        assert!(matches!(v.first(), Some(InputState::Listening { .. })), "{v:?}");
        assert_eq!(v.last(), Some(&InputState::Closed));
    }

    #[test]
    fn record_taps_the_live_pipeline() {
        let p = AudioPipeline::start_with(live_tone(), &AppSettings::default(), None, "t".into(),
            |_| {}, |_| {}, Duration::from_millis(50));
        let raw = p.record(Tap::Raw, 0.3).unwrap();
        assert_eq!((raw.rate, raw.samples.len()), (48_000, 14_400));
        assert!(raw.samples.iter().any(|v| *v != 0.0));
        let gated = p.record(Tap::Gated, 0.3).unwrap();
        assert_eq!(gated.samples.len(), 14_400);
        assert!(gated.samples.iter().any(|v| *v != 0.0), "a loud tone passes the gate");
        p.stop();
    }

    #[test]
    fn live_listening_gets_the_gated_audio_until_detached() {
        let mut s = AppSettings::default();
        s.gain_db = 6.0;
        let p = AudioPipeline::start_with(live_tone(), &s, None, "t".into(), |_| {}, |_| {}, Duration::from_millis(50));
        let feed = live::Feed::new(48_000);
        p.set_live(Some(feed.clone()));
        std::thread::sleep(Duration::from_millis(300));
        assert!(feed.buffered() > 0, "nothing reached the live feed");
        let mut out = vec![0.0; feed.buffered()];
        feed.pull(&mut out);
        let peak = out.iter().fold(0f32, |m, v| m.max(v.abs()));
        assert!(peak > 0.5, "peak {peak}: the live feed must be after gain");
        p.set_live(None);
        std::thread::sleep(Duration::from_millis(100));
        let left = feed.buffered();
        std::thread::sleep(Duration::from_millis(200));
        assert_eq!(feed.buffered(), left, "still fed after detaching");
        p.stop();
    }

    #[test]
    fn record_raw_is_before_gain() {
        let mut s = AppSettings::default();
        s.gain_db = 12.0;
        let p = AudioPipeline::start_with(live_tone(), &s, None, "t".into(), |_| {}, |_| {}, Duration::from_millis(50));
        let raw = p.record(Tap::Raw, 0.2).unwrap();
        let peak = raw.samples.iter().fold(0f32, |m, v| m.max(v.abs()));
        assert!((peak - 0.3).abs() < 0.01, "raw peak {peak}: gain must not apply");
        p.stop();
    }

    #[test]
    fn record_without_audio_fails() {
        let src = FakeSource { fail_opens: AtomicUsize::new(1000), breaks: AtomicUsize::new(0), break_after: 0 };
        let p = AudioPipeline::start_with(Arc::new(src), &AppSettings::default(), None, "t".into(),
            |_| {}, |_| {}, Duration::from_millis(50));
        let t = Instant::now();
        let e = p.record(Tap::Raw, 0.2).unwrap_err();
        assert_eq!(e.to_string(), "No audio from the input.");
        assert!(t.elapsed() < Duration::from_secs(3));
        p.stop();
    }

    #[test]
    fn reopen_after_device_error() {
        let src = FakeSource { fail_opens: AtomicUsize::new(2), breaks: AtomicUsize::new(0), break_after: 0 };
        let (states, levels) = run(src, 5, |v| v.contains(&"listening".to_string()));
        assert_eq!(states.first().map(String::as_str), Some("no-input"));
        assert!(states.contains(&"listening".to_string()), "{states:?}");
        assert!(levels > 0, "no level readings once listening");
    }

    #[test]
    fn reopen_after_stream_error_and_meter_runs() {
        let src = FakeSource { fail_opens: AtomicUsize::new(0), breaks: AtomicUsize::new(1), break_after: 5 };
        let (states, levels) = run(src, 5, |v| v.iter().filter(|s| *s == "listening").count() >= 2);
        assert_eq!(&states[..3], ["listening", "no-input", "listening"], "{states:?}");
        assert!(levels > 0, "no level readings");
    }
}
