//! "Listen live" in Settings > Audio: what the engine hears (after gain and noise gate), played on
//! the default output while it is captured. The processing thread pushes, the output device pulls;
//! if the output falls behind, the oldest audio is dropped so the delay stays small.

use std::collections::VecDeque;
use std::sync::{Arc, Mutex};

/// Most audio kept waiting before the oldest is dropped, and what is kept when that happens.
const MAX_MS: u32 = 150;
const TRIM_TO_MS: u32 = 60;
/// After running dry, wait for this much before playing again (no crackle on a slow start).
const PRIME_MS: u32 = 40;

pub struct LiveBuf {
    out_rate: u32,
    q: VecDeque<f32>,
    in_rate: u32,
    /// Linear resampler state: the last input sample and the read position after it (0..1).
    prev: f32,
    t: f64,
    priming: bool,
}

impl LiveBuf {
    pub fn new(out_rate: u32) -> LiveBuf {
        LiveBuf { out_rate, q: VecDeque::new(), in_rate: 0, prev: 0.0, t: 0.0, priming: true }
    }

    fn ms(&self, ms: u32) -> usize {
        (self.out_rate as u64 * ms as u64 / 1000) as usize
    }

    /// Samples waiting to be played.
    #[cfg(test)]
    pub fn buffered(&self) -> usize {
        self.q.len()
    }

    /// Mono audio at `rate` from the pipeline.
    pub fn push(&mut self, x: &[f32], rate: u32) {
        if x.is_empty() || rate == 0 {
            return;
        }
        if rate != self.in_rate {
            self.in_rate = rate;
            self.prev = x[0];
            self.t = 1.0;
        }
        if rate == self.out_rate {
            self.q.extend(x.iter().copied());
        } else {
            // positions are in input samples, counted from `prev` (0) to x[n-1] (n)
            let step = rate as f64 / self.out_rate as f64;
            let n = x.len() as f64;
            let at = |i: usize| if i == 0 { self.prev } else { x[i - 1] };
            let mut t = self.t;
            while t <= n {
                let i = t.floor() as usize;
                let frac = (t - i as f64) as f32;
                let a = at(i);
                let b = if i + 1 <= x.len() { at(i + 1) } else { a };
                self.q.push_back(a + (b - a) * frac);
                t += step;
            }
            self.t = t - n;
            self.prev = x[x.len() - 1];
        }
        if self.q.len() > self.ms(MAX_MS) {
            let drop = self.q.len() - self.ms(TRIM_TO_MS);
            self.q.drain(..drop);
        }
    }

    /// Fill one output buffer (mono); silence where there is nothing to play.
    pub fn pull(&mut self, out: &mut [f32]) {
        if self.priming && self.q.len() < self.ms(PRIME_MS) {
            out.fill(0.0);
            return;
        }
        self.priming = false;
        for v in out.iter_mut() {
            match self.q.pop_front() {
                Some(s) => *v = s,
                None => {
                    *v = 0.0;
                    self.priming = true;
                }
            }
        }
    }
}

/// The shared buffer: the pipeline pushes into it, the output stream pulls from it.
#[derive(Clone)]
pub struct Feed(Arc<Mutex<LiveBuf>>);

impl Feed {
    pub fn new(out_rate: u32) -> Feed {
        Feed(Arc::new(Mutex::new(LiveBuf::new(out_rate))))
    }
    pub fn push(&self, x: &[f32], rate: u32) {
        self.0.lock().unwrap().push(x, rate);
    }
    pub fn pull(&self, out: &mut [f32]) {
        self.0.lock().unwrap().pull(out);
    }
    #[cfg(test)]
    pub fn buffered(&self) -> usize {
        self.0.lock().unwrap().buffered()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::audio::testsig::{sine, zero_crossings};

    fn ramp(n: usize) -> Vec<f32> {
        (0..n).map(|i| i as f32 / n as f32).collect()
    }

    #[test]
    fn same_rate_plays_the_audio_in_order() {
        let mut b = LiveBuf::new(48_000);
        let x = ramp(4_800);
        b.push(&x, 48_000);
        let mut out = vec![0.0; 4_800];
        b.pull(&mut out);
        assert_eq!(out, x);
    }

    #[test]
    fn waits_for_a_little_audio_before_playing() {
        let mut b = LiveBuf::new(48_000);
        b.push(&vec![0.5; 480], 48_000); // 10 ms
        let mut out = vec![1.0; 256];
        b.pull(&mut out);
        assert!(out.iter().all(|v| *v == 0.0));
        b.push(&vec![0.5; 2_400], 48_000);
        b.pull(&mut out);
        assert!(out.iter().all(|v| *v == 0.5));
    }

    #[test]
    fn running_dry_plays_silence() {
        let mut b = LiveBuf::new(48_000);
        b.push(&vec![0.5; 4_800], 48_000);
        let mut out = vec![1.0; 9_600];
        b.pull(&mut out);
        assert!(out[..4_800].iter().all(|v| *v == 0.5));
        assert!(out[4_800..].iter().all(|v| *v == 0.0));
    }

    #[test]
    fn never_falls_far_behind() {
        let mut b = LiveBuf::new(48_000);
        let x = ramp(96_000); // 2 s, nobody pulling
        for c in x.chunks(480) {
            b.push(c, 48_000);
        }
        assert!(b.buffered() <= 48 * MAX_MS as usize, "{} waiting", b.buffered());
        let mut out = vec![0.0; 1];
        b.pull(&mut out);
        assert!(out[0] > 0.9, "plays old audio: {}", out[0]);
    }

    #[test]
    fn converts_the_input_rate_keeping_length_and_pitch() {
        let mut b = LiveBuf::new(48_000);
        let x = sine(440.0, 16_000, 0.1, 0.5);
        let mut got = Vec::new();
        for c in x.chunks(160) {
            b.push(c, 16_000);
            let mut out = vec![0.0; b.buffered()];
            b.priming = false;
            b.pull(&mut out);
            got.extend(out);
        }
        assert!((got.len() as i64 - 4_800).abs() <= 3, "{} samples", got.len());
        let zc = zero_crossings(&got) as i64;
        assert!((zc - 88).abs() <= 2, "{zc} zero crossings");
    }
}
