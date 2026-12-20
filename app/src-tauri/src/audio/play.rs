//! Playback on the default output (the interpreter's headphones): sound cues and Listen live.

use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

const NOTE_S: f32 = 0.15;
const PEAK: f32 = 0.2;
const ATTACK_S: f32 = 0.01;
const DECAY_TAU_S: f32 = 0.025;

/// A soft two-note chime, 0.3 s: rising (660 then 880 Hz) for Start meeting, falling for End.
pub fn chime(rising: bool, rate: u32) -> Vec<f32> {
    let notes = if rising { [660.0, 880.0] } else { [880.0, 660.0] };
    let n = (rate as f32 * NOTE_S) as usize;
    let mut out = Vec::with_capacity(2 * n);
    for f in notes {
        for i in 0..n {
            let t = i as f32 / rate as f32;
            let env = if t < ATTACK_S { t / ATTACK_S } else { (-(t - ATTACK_S) / DECAY_TAU_S).exp() };
            out.push(PEAK * env * (2.0 * std::f32::consts::PI * f * t).sin());
        }
    }
    out
}

/// Linear interpolation from one rate to another: plenty for cues and a spoken test recording.
pub fn resample_linear(x: &[f32], from: u32, to: u32) -> Vec<f32> {
    if from == to || x.is_empty() {
        return x.to_vec();
    }
    let n = (x.len() as u64 * to as u64 / from as u64) as usize;
    let step = from as f64 / to as f64;
    (0..n)
        .map(|i| {
            let pos = i as f64 * step;
            let j = pos.floor() as usize;
            let frac = (pos - j as f64) as f32;
            let a = x[j.min(x.len() - 1)];
            let b = x[(j + 1).min(x.len() - 1)];
            a + (b - a) * frac
        })
        .collect()
}

/// Open the default output; `fill` writes mono samples, copied to every channel.
fn open_output(
    mut fill: impl FnMut(&mut [f32]) + Send + 'static,
    on_err: impl FnMut(cpal::StreamError) + Send + 'static,
) -> anyhow::Result<(cpal::Stream, u32)> {
    use cpal::traits::{DeviceTrait, HostTrait};
    let dev = cpal::default_host().default_output_device().ok_or_else(|| anyhow::anyhow!("no audio output"))?;
    let cfg = dev.default_output_config()?;
    let channels = cfg.channels() as usize;
    let out_rate = cfg.sample_rate().0;
    let config: cpal::StreamConfig = cfg.clone().into();
    let mut mono: Vec<f32> = Vec::new();
    let stream = match cfg.sample_format() {
        cpal::SampleFormat::F32 => dev.build_output_stream(
            &config,
            move |out: &mut [f32], _: &_| {
                mono.resize(out.len() / channels, 0.0);
                fill(&mut mono);
                for (frame, v) in out.chunks_mut(channels).zip(&mono) {
                    frame.fill(*v);
                }
            },
            on_err,
            None,
        )?,
        cpal::SampleFormat::I16 => dev.build_output_stream(
            &config,
            move |out: &mut [i16], _: &_| {
                mono.resize(out.len() / channels, 0.0);
                fill(&mut mono);
                for (frame, v) in out.chunks_mut(channels).zip(&mono) {
                    frame.fill((v.clamp(-1.0, 1.0) * 32767.0) as i16);
                }
            },
            on_err,
            None,
        )?,
        f => anyhow::bail!("unsupported output format {f:?}"),
    };
    Ok((stream, out_rate))
}

/// Play mono samples on the default output, every channel the same; returns when done.
pub fn play(samples: Vec<f32>, rate: u32) -> anyhow::Result<()> {
    use cpal::traits::StreamTrait;
    // the output rate is only known once the device is open: resample into a slot filled after
    let data: Arc<std::sync::OnceLock<Vec<f32>>> = Arc::new(std::sync::OnceLock::new());
    let pos = Arc::new(AtomicUsize::new(0));
    let failed = Arc::new(AtomicBool::new(false));
    let fill = {
        let (data, pos) = (data.clone(), pos.clone());
        move |out: &mut [f32]| {
            let Some(d) = data.get() else { return out.fill(0.0) };
            for v in out.iter_mut() {
                let i = pos.fetch_add(1, Ordering::Relaxed);
                *v = d.get(i).copied().unwrap_or(0.0);
            }
        }
    };
    let f2 = failed.clone();
    let on_err = move |e: cpal::StreamError| {
        eprintln!("[audio] playback: {e}");
        f2.store(true, Ordering::SeqCst);
    };
    let (stream, out_rate) = open_output(fill, on_err)?;
    let _ = data.set(resample_linear(&samples, rate, out_rate));
    stream.play()?;
    let len = data.get().map_or(0, |d| d.len());
    let deadline = Instant::now() + Duration::from_secs_f32(len as f32 / out_rate as f32 + 1.0);
    while pos.load(Ordering::Relaxed) < len && !failed.load(Ordering::SeqCst) && Instant::now() < deadline {
        std::thread::sleep(Duration::from_millis(20));
    }
    std::thread::sleep(Duration::from_millis(50)); // let the device play out its last buffer
    Ok(())
}

/// "Listen live": plays a Feed on the default output until dropped. The stream lives on a thread
/// of its own (cpal streams cannot move between threads on every platform).
pub struct LiveOut {
    stop: Arc<AtomicBool>,
    thread: Option<std::thread::JoinHandle<()>>,
}

impl LiveOut {
    /// Opens the output; returns the player and the feed to push audio into.
    pub fn start() -> anyhow::Result<(LiveOut, super::live::Feed)> {
        let stop = Arc::new(AtomicBool::new(false));
        let (tx, rx) = std::sync::mpsc::channel();
        let thread = {
            let stop = stop.clone();
            std::thread::spawn(move || {
                use cpal::traits::StreamTrait;
                let slot: Arc<std::sync::OnceLock<super::live::Feed>> = Arc::new(std::sync::OnceLock::new());
                let fill = {
                    let slot = slot.clone();
                    move |out: &mut [f32]| match slot.get() {
                        Some(f) => f.pull(out),
                        None => out.fill(0.0),
                    }
                };
                let failed = Arc::new(AtomicBool::new(false));
                let f2 = failed.clone();
                let on_err = move |e: cpal::StreamError| {
                    eprintln!("[audio] live playback: {e}");
                    f2.store(true, Ordering::SeqCst);
                };
                let opened = open_output(fill, on_err).and_then(|(stream, rate)| {
                    let feed = super::live::Feed::new(rate);
                    let _ = slot.set(feed.clone());
                    stream.play()?;
                    Ok((stream, feed))
                });
                let stream = match opened {
                    Ok((stream, feed)) => {
                        let _ = tx.send(Ok(feed));
                        stream
                    }
                    Err(e) => {
                        let _ = tx.send(Err(e));
                        return;
                    }
                };
                while !stop.load(Ordering::SeqCst) && !failed.load(Ordering::SeqCst) {
                    std::thread::sleep(Duration::from_millis(50));
                }
                drop(stream);
            })
        };
        let feed = rx.recv().map_err(|_| anyhow::anyhow!("no audio output"))??;
        Ok((LiveOut { stop, thread: Some(thread) }, feed))
    }
}

impl Drop for LiveOut {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
        if let Some(t) = self.thread.take() {
            let _ = t.join();
        }
    }
}

/// Play on a thread of its own; problems are logged, never shown (a cue is a nicety).
pub fn play_async(samples: Vec<f32>, rate: u32) {
    std::thread::spawn(move || {
        if let Err(e) = play(samples, rate) {
            eprintln!("[audio] could not play: {e}");
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::audio::testsig::*;

    #[test]
    fn chime_is_soft_short_and_clickless() {
        let c = chime(true, 48_000);
        assert_eq!(c.len(), 14_400);
        assert!(c.iter().all(|v| v.abs() <= 0.21));
        assert!(c[0].abs() < 0.01 && c[c.len() - 1].abs() < 0.01);
        assert!(c.iter().any(|v| v.abs() > 0.1), "audible");
    }

    #[test]
    fn chime_rises_for_start_and_falls_for_end() {
        let up = chime(true, 48_000);
        let (a, b) = up.split_at(7_200);
        assert!(zero_crossings(a) < zero_crossings(b));
        let down = chime(false, 48_000);
        let (a, b) = down.split_at(7_200);
        assert!(zero_crossings(a) > zero_crossings(b));
    }

    #[test]
    fn linear_resample_keeps_duration_and_pitch() {
        let y = resample_linear(&sine(440.0, 44_100, 1.0, 0.5), 44_100, 48_000);
        assert!((y.len() as i64 - 48_000).abs() <= 1, "{}", y.len());
        assert!((zero_crossings(&y) as i64 - 880).abs() <= 4);
        let x = vec![0.25f32; 100];
        assert_eq!(resample_linear(&x, 48_000, 48_000), x);
        assert!(resample_linear(&[], 16_000, 48_000).is_empty());
    }

    /// Plays on the real default output: run by hand with `cargo test plays_ -- --ignored`.
    #[test]
    #[ignore]
    fn plays_on_the_default_output() {
        let t = Instant::now();
        play(chime(true, 48_000), 48_000).unwrap();
        assert!(t.elapsed() >= Duration::from_millis(300), "returned before the sound was played");
    }

    /// Plays a tone through LiveOut on the real default output: `cargo test live_out -- --ignored`.
    #[test]
    #[ignore]
    fn live_out_plays_a_feed_until_dropped() {
        let (out, feed) = LiveOut::start().unwrap();
        for c in sine(440.0, 48_000, 0.5, 0.2).chunks(480) {
            feed.push(c, 48_000);
            std::thread::sleep(Duration::from_millis(10));
        }
        std::thread::sleep(Duration::from_millis(100));
        assert!(feed.buffered() < 4_800, "the output is not pulling");
        drop(out);
    }
}
