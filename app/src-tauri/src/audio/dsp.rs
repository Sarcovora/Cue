//! Gain, noise gate and level meter. Pure: no devices, no threads.

use serde::Serialize;
use std::collections::VecDeque;

pub const FLOOR_DB: f32 = -90.0;

pub fn db_to_gain(db: f32) -> f32 {
    10f32.powf(db / 20.0)
}

pub fn apply_gain(buf: &mut [f32], gain: f32) {
    for s in buf {
        *s = (*s * gain).clamp(-1.0, 1.0);
    }
}

/// Interleaved frames to mono: the loudest channel of this buffer (about 10 ms), copied whole. A
/// feed that arrives on one channel of a stereo interface keeps its full level (averaging would
/// lose 6 dB), and two different microphones on L and R are never mixed sample by sample.
pub fn downmix(interleaved: &[f32], channels: usize) -> Vec<f32> {
    if channels <= 1 {
        return interleaved.to_vec();
    }
    let mut energy = vec![0f64; channels];
    for f in interleaved.chunks_exact(channels) {
        for (e, v) in energy.iter_mut().zip(f) {
            *e += (*v as f64) * (*v as f64);
        }
    }
    let loud = (0..channels).fold(0, |best, c| if energy[c] > energy[best] { c } else { best });
    interleaved.chunks_exact(channels).map(|f| f[loud]).collect()
}

fn rms_db(sum_sq: f64, n: usize) -> f32 {
    if n == 0 || sum_sq <= 0.0 {
        return FLOOR_DB;
    }
    let db = 10.0 * (sum_sq / n as f64).log10();
    (db as f32).max(FLOOR_DB)
}

/// Sound below the threshold becomes silence (zeros), so quiet room noise never reaches the
/// translator while the recognizer still sees the pauses. The gate decides on 10 ms windows,
/// stays open `hold` after the level drops, and looks ahead so the start of a word is never cut:
/// output is the input delayed by `delay()` samples.
pub struct NoiseGate {
    threshold_db: f32,
    window: usize,
    hold: usize,
    lookahead: usize,
    line: VecDeque<f32>,   // delay line
    n: usize,              // input samples seen
    win_sum: f64,
    win_len: usize,
    pass_from: usize,      // input indices in [pass_from, pass_until) pass
    pass_until: usize,
}

impl NoiseGate {
    pub const HOLD_MS: u32 = 300;
    pub const LOOKAHEAD_MS: u32 = 100;

    pub fn new(sample_rate: u32, threshold_db: f32) -> NoiseGate {
        NoiseGate::with_timing(sample_rate, threshold_db, Self::HOLD_MS, Self::LOOKAHEAD_MS)
    }

    pub fn with_timing(sample_rate: u32, threshold_db: f32, hold_ms: u32, lookahead_ms: u32) -> NoiseGate {
        let per_ms = sample_rate as usize / 1000;
        let (window, lookahead) = (per_ms * 10, per_ms * lookahead_ms as usize);
        NoiseGate {
            threshold_db,
            window,
            hold: per_ms * hold_ms as usize,
            lookahead,
            line: VecDeque::from(vec![0.0; window + lookahead]),
            n: 0,
            win_sum: 0.0,
            win_len: 0,
            pass_from: 0,
            pass_until: 0,
        }
    }

    pub fn set_threshold(&mut self, threshold_db: f32) {
        self.threshold_db = threshold_db;
    }

    /// Whether the newest input is in an open stretch (above the threshold, or within the hold).
    pub fn is_open(&self) -> bool {
        self.n > 0 && self.n - 1 >= self.pass_from && self.n - 1 < self.pass_until
    }

    /// Samples between an input sample and its place in the output.
    pub fn delay(&self) -> usize {
        self.window + self.lookahead
    }

    pub fn process(&mut self, input: &[f32]) -> Vec<f32> {
        let delay = self.delay();
        let mut out = Vec::with_capacity(input.len());
        for &x in input {
            self.line.push_back(x);
            self.win_sum += (x as f64) * (x as f64);
            self.win_len += 1;
            if self.win_len == self.window {
                let end = self.n + 1; // window covers input [end - window, end)
                if rms_db(self.win_sum, self.win_len) >= self.threshold_db {
                    let start = (end - self.window).saturating_sub(self.lookahead);
                    if start > self.pass_until {
                        self.pass_from = start;
                    }
                    self.pass_until = end + self.hold;
                }
                self.win_sum = 0.0;
                self.win_len = 0;
            }
            let y = self.line.pop_front().unwrap();
            // the sample leaving the delay line is input index n - delay
            let open = self.n >= delay && {
                let m = self.n - delay;
                m >= self.pass_from && m < self.pass_until
            };
            out.push(if open { y } else { 0.0 });
            self.n += 1;
        }
        out
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct Level {
    /// RMS of the last ~33 ms, dBFS (floor -90).
    pub db: f32,
    /// The last nine ~11 ms windows, mapped from -60..0 dBFS onto 0..1, newest last.
    pub bars: [f32; 9],
    /// Whether the noise gate lets the newest sound through (set by the pipeline).
    pub gate_open: bool,
}

/// Drives the recording pill and the settings meter: one reading per ~33 ms of audio.
pub struct LevelMeter {
    bar_len: usize,
    bar_sum: f64,
    bar_n: usize,
    bars: VecDeque<f64>, // mean square per bar window
    since_emit: usize,
    emit_every: usize,
}

impl LevelMeter {
    pub fn new(sample_rate: u32) -> LevelMeter {
        let per_ms = sample_rate as usize / 1000;
        LevelMeter {
            bar_len: per_ms * 11,
            bar_sum: 0.0,
            bar_n: 0,
            bars: VecDeque::from(vec![0.0; 9]),
            since_emit: 0,
            emit_every: per_ms * 33,
        }
    }

    pub fn push(&mut self, input: &[f32]) -> Option<Level> {
        let mut emitted = None;
        for &x in input {
            self.bar_sum += (x as f64) * (x as f64);
            self.bar_n += 1;
            if self.bar_n == self.bar_len {
                self.bars.pop_front();
                self.bars.push_back(self.bar_sum / self.bar_n as f64);
                self.bar_sum = 0.0;
                self.bar_n = 0;
            }
            self.since_emit += 1;
            if self.since_emit >= self.emit_every {
                self.since_emit = 0;
                emitted = Some(self.level());
            }
        }
        emitted
    }

    fn level(&self) -> Level {
        let recent: f64 = self.bars.iter().rev().take(3).sum::<f64>() / 3.0;
        let mut bars = [0f32; 9];
        for (b, ms) in bars.iter_mut().zip(self.bars.iter()) {
            *b = ((rms_db(*ms, 1) + 60.0) / 60.0).clamp(0.0, 1.0);
        }
        Level { db: rms_db(recent, 1), bars, gate_open: false }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::audio::testsig::*;

    const R: u32 = 48_000;
    fn ms(n: u32) -> usize { (R / 1000 * n) as usize }
    fn first_nonzero(x: &[f32]) -> usize { x.iter().position(|v| *v != 0.0).unwrap() }
    fn last_nonzero(x: &[f32]) -> usize { x.iter().rposition(|v| *v != 0.0).unwrap() }

    #[test]
    fn gain_math() {
        assert_eq!(db_to_gain(0.0), 1.0);
        assert!((db_to_gain(6.0) - 1.995).abs() < 0.001);
        let mut b = [0.9, -0.9, 0.1];
        apply_gain(&mut b, 2.0);
        assert_eq!(b, [1.0, -1.0, 0.2]);
    }

    #[test]
    fn stereo_one_channel_silent_keeps_level() {
        let left = sine(440.0, R, 0.1, 0.5);
        let interleaved: Vec<f32> = left.iter().flat_map(|l| [*l, 0.0]).collect();
        let mono = downmix(&interleaved, 2);
        assert_eq!(mono.len(), left.len());
        let peak = mono.iter().fold(0f32, |m, v| m.max(v.abs()));
        assert!((peak - 0.5).abs() < 0.01, "peak {peak}");
    }

    #[test]
    fn downmix_takes_the_louder_channel_whole() {
        // two different mics on L and R: the output is the louder one, never a mix of both
        let l = sine(440.0, R, 0.05, 0.14);
        let r = sine(1000.0, R, 0.05, 0.014);
        let x: Vec<f32> = l.iter().zip(&r).flat_map(|(a, b)| [*a, *b]).collect();
        assert_eq!(downmix(&x, 2), l);
        let x: Vec<f32> = l.iter().zip(&r).flat_map(|(a, b)| [*b, *a]).collect();
        assert_eq!(downmix(&x, 2), l);
    }

    #[test]
    fn gate_reports_open_and_closed() {
        let mut g = NoiseGate::new(R, -50.0);
        g.process(&noise(R, 0.5, -70.0));
        assert!(!g.is_open());
        g.process(&sine(440.0, R, 0.2, 0.14));
        assert!(g.is_open());
        g.process(&noise(R, 0.5, -70.0)); // longer than the 300 ms hold
        assert!(!g.is_open());
    }

    #[test]
    fn gate_silences_noise_below_threshold() {
        let mut g = NoiseGate::new(R, -50.0);
        let out = g.process(&noise(R, 1.0, -70.0));
        assert_eq!(out.len(), ms(1000));
        assert!(out.iter().all(|v| *v == 0.0));
    }

    #[test]
    fn gate_passes_speech_and_onset() {
        // quiet room noise, then speech; the gate's look-ahead lets the moment before through
        let mut input = noise(R, 0.5, -70.0);
        let onset = input.len();
        let tone = sine_phase(440.0, R, 0.5, 0.14, 1.0); // about -20 dBFS
        input.extend(tone.iter().zip(noise(R, 0.5, -70.0)).map(|(a, b)| a + b));
        let mut g = NoiseGate::new(R, -50.0);
        let mut out = g.process(&input);
        out.extend(g.process(&vec![0.0; ms(200)]));
        let first_in = first_nonzero(&out) - g.delay();
        assert!(first_in <= onset, "speech onset clipped: opens at {first_in}, onset {onset}");
        assert!(onset - first_in <= ms(100) + ms(10), "opened {} ms early", (onset - first_in) / ms(1));
    }

    #[test]
    fn gate_holds_300ms() {
        let mut input = sine_phase(440.0, R, 0.5, 0.14, 1.0);
        let end = input.len();
        input.extend(noise(R, 1.0, -70.0));
        let mut g = NoiseGate::new(R, -50.0);
        let out = g.process(&input);
        let last_in = last_nonzero(&out) - g.delay();
        let held = last_in as i64 - end as i64;
        assert!(held >= ms(285) as i64 && held <= ms(325) as i64, "held {} ms", held / ms(1) as i64);
    }

    #[test]
    fn gate_threshold_can_change_live() {
        let mut g = NoiseGate::new(R, -50.0);
        g.set_threshold(-80.0);
        let out = g.process(&noise(R, 0.5, -70.0));
        assert!(out.iter().any(|v| *v != 0.0));
    }

    #[test]
    fn meter_reports_sine_level() {
        let mut m = LevelMeter::new(R);
        let mut last = None;
        let mut count = 0;
        for chunk in sine(1000.0, R, 1.0, 1.0).chunks(ms(10)) {
            if let Some(l) = m.push(chunk) { last = Some(l); count += 1; }
        }
        let l = last.unwrap();
        assert!((l.db + 3.01).abs() < 0.3, "db {}", l.db);
        assert!(l.bars.iter().all(|b| (*b - (57.0 / 60.0)).abs() < 0.02), "{:?}", l.bars);
        assert!((28..=32).contains(&count), "{count} levels per second");
        let mut m = LevelMeter::new(R);
        let quiet = (0..10).filter_map(|_| m.push(&vec![0.0; ms(10)])).last().unwrap();
        assert_eq!(quiet.db, -90.0);
        assert!(quiet.bars.iter().all(|b| *b == 0.0));
    }
}
