//! Any input rate to 16 kHz mono, which the recognizer expects.

use rubato::{FftFixedIn, Resampler};

const OUT_RATE: usize = 16_000;
const CHUNK: usize = 1024;

/// Streams arbitrary buffer sizes through a fixed-chunk FFT resampler. The resampler's own start-up
/// delay is dropped, so output sample k lines up with input time k / 16000 s.
pub struct Resampler16k {
    inner: Option<FftFixedIn<f32>>, // None: input is already 16 kHz
    pending: Vec<f32>,
    skip: usize,
    in_seen: usize,
    out_made: usize,
    in_rate: usize,
}

impl Resampler16k {
    pub fn new(in_rate: u32) -> anyhow::Result<Resampler16k> {
        let in_rate = in_rate as usize;
        let inner = if in_rate == OUT_RATE {
            None
        } else {
            Some(FftFixedIn::<f32>::new(in_rate, OUT_RATE, CHUNK, 2, 1)?)
        };
        let skip = inner.as_ref().map_or(0, |r| r.output_delay());
        Ok(Resampler16k { inner, pending: Vec::new(), skip, in_seen: 0, out_made: 0, in_rate })
    }

    pub fn process(&mut self, mono: &[f32]) -> Vec<f32> {
        let Some(r) = self.inner.as_mut() else {
            return mono.to_vec();
        };
        self.in_seen += mono.len();
        self.pending.extend_from_slice(mono);
        let mut out = Vec::new();
        while self.pending.len() >= CHUNK {
            let chunk: Vec<f32> = self.pending.drain(..CHUNK).collect();
            if let Ok(mut y) = r.process(&[chunk], None) {
                out.append(&mut y[0]);
            }
        }
        self.trim(out)
    }

    /// Push out whatever is buffered (end of stream), padded with silence and cut to length, so
    /// the total output is exactly the input's duration at 16 kHz.
    pub fn flush(&mut self) -> Vec<f32> {
        if self.inner.is_none() {
            return Vec::new();
        }
        let want = self.in_seen * OUT_RATE / self.in_rate;
        let mut rest = std::mem::take(&mut self.pending);
        let mut out = Vec::new();
        for _ in 0..8 {
            if self.out_made >= want {
                break;
            }
            rest.resize(CHUNK, 0.0);
            let chunk = std::mem::take(&mut rest);
            let y = match self.inner.as_mut().unwrap().process(&[chunk], None) {
                Ok(mut y) => std::mem::take(&mut y[0]),
                Err(_) => break,
            };
            out.extend(self.trim(y));
        }
        let made_before = self.out_made - out.len();
        out.truncate(want.saturating_sub(made_before));
        self.out_made = made_before + out.len();
        out
    }

    fn trim(&mut self, mut out: Vec<f32>) -> Vec<f32> {
        let drop = self.skip.min(out.len());
        self.skip -= drop;
        out.drain(..drop);
        if self.inner.is_some() {
            self.out_made += out.len();
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::audio::testsig::*;

    fn one_second_at(rate: u32) -> Vec<f32> {
        let mut r = Resampler16k::new(rate).unwrap();
        let input = sine(440.0, rate, 1.0, 0.5);
        let mut out = Vec::new();
        for chunk in input.chunks(rate as usize / 100) { // 10 ms device buffers
            out.extend(r.process(chunk));
        }
        out.extend(r.flush());
        out
    }

    #[test]
    fn resamples_44100_and_96000() {
        for rate in [44_100, 48_000, 96_000] {
            let out = one_second_at(rate);
            assert!((out.len() as i64 - 16_000).abs() <= 160, "{rate}: {} samples", out.len());
            let zc = zero_crossings(&out[400..out.len() - 400]) as f32 / ((out.len() - 800) as f32 / 16_000.0);
            assert!((zc - 880.0).abs() <= 10.0, "{rate}: {zc} crossings/s");
        }
    }

    #[test]
    fn passes_16k_through() {
        let mut r = Resampler16k::new(16_000).unwrap();
        let x = sine(440.0, 16_000, 0.1, 0.5);
        assert_eq!(r.process(&x), x);
        assert!(r.flush().is_empty());
    }
}
