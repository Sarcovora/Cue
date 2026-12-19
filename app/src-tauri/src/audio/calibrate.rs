//! Room calibration (spec, "Calibrate for this room"): measure the room's quiet and the speaker's
//! level, then suggest gain and noise gate. Pure maths; the recordings come from the pipeline's tap
//! and stay in memory.

use serde::{Deserialize, Serialize};

/// Audio captured from the pipeline, in memory only.
#[derive(Debug)]
pub struct Recording {
    pub rate: u32,
    pub samples: Vec<f32>,
}

/// The result of a calibration, stored in the settings with when it was taken.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Calibration {
    /// Room quiet, dBFS before gain (95th percentile of 50 ms windows).
    pub noise_db: f32,
    /// Speaker's level, dBFS before gain (median of windows 10 dB above the room).
    pub speech_db: f32,
    /// speech - noise.
    pub margin_db: f32,
    /// Suggested gain and gate.
    pub gain_db: f32,
    pub gate_db: f32,
    /// "good" (20 dB or more), "usable" (12 to 20 dB) or "poor" (under 12 dB).
    pub rating: String,
    /// Unix time, seconds.
    pub taken_at: u64,
}

const WINDOW_MS: u32 = 50;
const FLOOR_DB: f32 = super::dsp::FLOOR_DB;
/// Where the gained speech median should sit.
const TARGET_DB: f32 = -20.0;
/// Windows this far above the room count as speech.
const SPEECH_ABOVE_NOISE_DB: f32 = 10.0;
/// The gate sits this far above the gained room noise.
const GATE_ABOVE_NOISE_DB: f32 = 6.0;
/// Fewer speech windows than this (half a second) is "no speech heard".
const MIN_SPEECH_WINDOWS: usize = 10;

/// RMS level of each whole 50 ms window, dBFS, never below -90 (so silence is never -inf).
pub fn window_db(x: &[f32], rate: u32) -> Vec<f32> {
    let n = (rate / 1000 * WINDOW_MS) as usize;
    if n == 0 {
        return Vec::new();
    }
    x.chunks_exact(n)
        .map(|w| {
            let ms = w.iter().map(|v| (*v as f64) * (*v as f64)).sum::<f64>() / n as f64;
            if ms <= 0.0 { FLOOR_DB } else { ((10.0 * ms.log10()) as f32).max(FLOOR_DB) }
        })
        .collect()
}

fn sorted(mut v: Vec<f32>) -> Vec<f32> {
    v.sort_by(|a, b| a.total_cmp(b));
    v
}

/// The room's quiet: the 95th percentile of the window levels (-90 for an empty recording).
pub fn noise_floor_db(rec: &Recording) -> f32 {
    let w = sorted(window_db(&rec.samples, rec.rate));
    if w.is_empty() {
        return FLOOR_DB;
    }
    let i = ((w.len() as f32 * 0.95).ceil() as usize).clamp(1, w.len()) - 1;
    w[i]
}

/// The speaker's level: the median of windows at least 10 dB above the room. None when there is
/// too little of that (nobody spoke, or the speech is no louder than the room).
pub fn speech_level_db(rec: &Recording, noise_db: f32) -> Option<f32> {
    let loud = sorted(window_db(&rec.samples, rec.rate).into_iter().filter(|d| *d >= noise_db + SPEECH_ABOVE_NOISE_DB).collect());
    if loud.len() < MIN_SPEECH_WINDOWS {
        return None;
    }
    Some(loud[loud.len() / 2])
}

/// Gain puts the speech median near -20 dBFS (-12 to +24 dB, in 0.5 dB steps); the gate sits
/// 6 dB above the gained room noise (whole dB).
pub fn recommend(noise_db: f32, speech_db: f32, taken_at: u64) -> Calibration {
    let (lo, hi) = crate::settings::GAIN_DB;
    let gain_db = ((TARGET_DB - speech_db).clamp(lo, hi) * 2.0).round() / 2.0;
    let (glo, ghi) = crate::settings::GATE_DB;
    let gate_db = (noise_db + gain_db + GATE_ABOVE_NOISE_DB).round().clamp(glo, ghi);
    let margin_db = speech_db - noise_db;
    let rating = if margin_db >= 20.0 { "good" } else if margin_db >= 12.0 { "usable" } else { "poor" };
    Calibration { noise_db, speech_db, margin_db, gain_db, gate_db, rating: rating.into(), taken_at }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::audio::testsig::*;

    const R: u32 = 48_000;
    fn rec(samples: Vec<f32>) -> Recording { Recording { rate: R, samples } }
    fn mix(a: Vec<f32>, b: Vec<f32>) -> Vec<f32> { a.iter().zip(&b).map(|(x, y)| x + y).collect() }

    #[test]
    fn quiet_room_and_clear_speech_is_good() {
        let n = noise_floor_db(&rec(noise(R, 5.0, -70.0)));
        assert!((n + 70.0).abs() < 1.5, "{n}");
        let speech = mix(sine(220.0, R, 10.0, 0.0447), noise(R, 10.0, -70.0)); // -30 dBFS RMS
        let s = speech_level_db(&rec(speech), n).unwrap();
        assert!((s + 30.0).abs() < 1.0, "{s}");
        let c = recommend(-70.0, -30.0, 1);
        assert_eq!((c.gain_db, c.gate_db, c.margin_db, c.rating.as_str()), (10.0, -54.0, 40.0, "good"));
        assert_eq!((c.noise_db, c.speech_db, c.taken_at), (-70.0, -30.0, 1));
    }

    #[test]
    fn margins_rate_usable_and_poor() {
        assert_eq!(recommend(-50.0, -30.0, 1).rating, "good"); // exactly 20 dB
        assert_eq!(recommend(-50.0, -35.0, 1).rating, "usable");
        assert_eq!(recommend(-50.0, -38.0, 1).rating, "usable"); // exactly 12 dB
        assert_eq!(recommend(-45.0, -38.0, 1).rating, "poor");
    }

    #[test]
    fn gain_is_capped_and_rounded() {
        assert_eq!(recommend(-90.0, -60.0, 1).gain_db, 24.0);
        assert_eq!(recommend(-60.0, -5.0, 1).gain_db, -12.0);
        assert_eq!(recommend(-70.0, -31.3, 1).gain_db, 11.5);
    }

    #[test]
    fn silence_never_gives_nan() {
        let zeros = rec(vec![0.0; R as usize * 5]);
        let n = noise_floor_db(&zeros);
        assert_eq!(n, -90.0);
        assert_eq!(speech_level_db(&zeros, n), None);
        assert_eq!(noise_floor_db(&rec(Vec::new())), -90.0);
        let c = recommend(n, -30.0, 1);
        assert!(c.gate_db.is_finite() && c.gain_db.is_finite());
    }

    #[test]
    fn no_speech_above_the_room_is_none() {
        let n = noise_floor_db(&rec(noise(R, 5.0, -50.0)));
        assert_eq!(speech_level_db(&rec(noise(R, 10.0, -50.0)), n), None);
    }

    #[test]
    fn window_db_uses_50_ms_windows() {
        let w = window_db(&sine(440.0, R, 1.0, 1.0), R);
        assert_eq!(w.len(), 20);
        assert!(w.iter().all(|d| (d + 3.01).abs() < 0.1), "{w:?}");
    }
}
