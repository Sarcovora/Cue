//! Input devices: listing, choosing by name, and opening a capture stream.

use serde::Serialize;

/// Called on the audio thread with interleaved f32 samples.
pub type DataFn = Box<dyn FnMut(&[f32]) + Send + 'static>;
/// Called when the stream fails (for example the device was unplugged).
pub type ErrFn = Box<dyn FnMut(String) + Send + 'static>;
/// Keeps a stream running until dropped.
pub type StreamGuard = Box<dyn std::any::Any>;

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct InputDevice {
    pub name: String,
    pub channels: u16,
    pub sample_rate: u32,
    /// The computer's own microphone: it would hear the interpreter, not the meeting feed.
    pub is_builtin: bool,
    pub is_default: bool,
}

pub fn is_builtin(name: &str) -> bool {
    let n = name.to_lowercase();
    ["macbook", "built-in", "microphone array", "internal mic"].iter().any(|k| n.contains(k))
}

/// Exact name first, then a case-insensitive part of the name; empty means the system default.
pub fn pick_device(devices: &[InputDevice], wanted: &str) -> Option<usize> {
    if wanted.is_empty() {
        return devices.iter().position(|d| d.is_default);
    }
    devices.iter().position(|d| d.name == wanted).or_else(|| {
        let w = wanted.to_lowercase();
        devices.iter().position(|d| d.name.to_lowercase().contains(&w))
    })
}

/// The reason shown for a missing input. When Windows' privacy setting keeps desktop apps from the
/// microphone, devices vanish from the list or fail with E_ACCESSDENIED: say where to look.
pub fn no_input_reason(reason: String, windows: bool) -> String {
    if windows && (reason.ends_with("is not connected") || reason.contains("0x80070005")) {
        return format!(
            "{reason}. If it is plugged in, let desktop apps use the microphone: Windows Settings > Privacy & security > Microphone."
        );
    }
    reason
}

/// Where audio comes from: the real devices (cpal), or a fake in tests.
pub trait InputSource: Send + Sync + 'static {
    fn devices(&self) -> Vec<InputDevice>;
    fn open(&self, device: &InputDevice, data: DataFn, err: ErrFn) -> anyhow::Result<StreamGuard>;
}

pub struct CpalSource;

impl InputSource for CpalSource {
    fn devices(&self) -> Vec<InputDevice> {
        use cpal::traits::{DeviceTrait, HostTrait};
        let host = cpal::default_host();
        let default_name = host.default_input_device().and_then(|d| d.name().ok());
        let Ok(devs) = host.input_devices() else { return Vec::new() };
        devs.filter_map(|d| {
            let name = d.name().ok()?;
            let cfg = d.default_input_config().ok()?;
            Some(InputDevice {
                is_builtin: is_builtin(&name),
                is_default: default_name.as_deref() == Some(name.as_str()),
                channels: cfg.channels(),
                sample_rate: cfg.sample_rate().0,
                name,
            })
        })
        .collect()
    }

    fn open(&self, device: &InputDevice, mut data: DataFn, mut err: ErrFn) -> anyhow::Result<StreamGuard> {
        use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
        let host = cpal::default_host();
        let dev = host
            .input_devices()?
            .find(|d| d.name().ok().as_deref() == Some(device.name.as_str()))
            .ok_or_else(|| anyhow::anyhow!("input {:?} is not connected", device.name))?;
        let cfg = dev.default_input_config()?;
        let config: cpal::StreamConfig = cfg.clone().into();
        let on_err = move |e: cpal::StreamError| err(e.to_string());
        let stream = match cfg.sample_format() {
            cpal::SampleFormat::F32 => dev.build_input_stream(&config, move |x: &[f32], _: &_| data(x), on_err, None)?,
            cpal::SampleFormat::I16 => dev.build_input_stream(
                &config,
                move |x: &[i16], _: &_| data(&x.iter().map(|v| *v as f32 / 32768.0).collect::<Vec<_>>()),
                on_err,
                None,
            )?,
            cpal::SampleFormat::I32 => dev.build_input_stream(
                &config,
                move |x: &[i32], _: &_| data(&x.iter().map(|v| *v as f32 / 2147483648.0).collect::<Vec<_>>()),
                on_err,
                None,
            )?,
            f => anyhow::bail!("unsupported sample format {f:?}"),
        };
        stream.play()?;
        Ok(Box::new(stream))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn dev(name: &str, default: bool) -> InputDevice {
        InputDevice { name: name.into(), channels: 2, sample_rate: 48_000, is_builtin: is_builtin(name), is_default: default }
    }

    #[test]
    fn pick_device_prefers_exact_then_substring() {
        let d = [dev("MacBook Pro Microphone", true), dev("Scarlett 2i2 USB", false), dev("Scarlett 2i2 USB (2)", false)];
        assert_eq!(pick_device(&d, "Scarlett 2i2 USB"), Some(1));
        assert_eq!(pick_device(&d, "Scarlett 2i2 USB (2)"), Some(2));
        assert_eq!(pick_device(&d, "scarlett"), Some(1));
        assert_eq!(pick_device(&d, "Zoom"), None);
        assert_eq!(pick_device(&d, ""), Some(0)); // empty: the system default
    }

    #[test]
    fn no_default_means_no_device() {
        // never fall back to some other input (it could be the built-in mic)
        let d = [dev("Scarlett 2i2 USB", false)];
        assert_eq!(pick_device(&d, ""), None);
    }

    #[test]
    fn windows_privacy_setting_is_named_where_it_may_be_the_cause() {
        let gone = "input \"\" is not connected".to_string();
        assert!(no_input_reason(gone.clone(), true).contains("Privacy & security"));
        assert!(no_input_reason("Access is denied. (0x80070005)".into(), true).contains("Privacy & security"));
        assert_eq!(no_input_reason("device unplugged".into(), true), "device unplugged");
        assert_eq!(no_input_reason(gone.clone(), false), gone);
    }

    #[test]
    fn builtin_detection() {
        assert!(is_builtin("Internal Microphone (Conexant SmartAudio HD)"));
        assert!(is_builtin("MacBook Pro Microphone"));
        assert!(is_builtin("MacBook Air Microphone"));
        assert!(is_builtin("Microphone Array (Realtek(R) Audio)"));
        assert!(is_builtin("Built-in Microphone"));
        assert!(!is_builtin("Scarlett 2i2 USB"));
        assert!(!is_builtin("Evan's AirPods Pro 3"));
    }
}
