//! The audio path: capture, gain, noise gate, meter, resample to 16 kHz, send to the engine.

pub mod dsp;
pub mod resample;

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
