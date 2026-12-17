//! The app's own settings, kept as JSON in the per-OS app data folder (never in the repository).

use serde::{Deserialize, Serialize};
use std::path::Path;

const FILE: &str = "settings.json";

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct AppSettings {
    /// Input device, matched by name (see audio::capture::pick_device). Empty = system default.
    pub input_device: String,
    pub gain_db: f32,
    /// Noise gate threshold in dBFS; sound below it is sent to the engine as silence.
    pub gate_db: f32,
    /// "system" | "light" | "dark"
    pub theme: String,
    /// "hant" | "hans"
    pub script: String,
    pub text_size: u32,
    pub show_english: bool,
    pub scripture_panel: bool,
}

impl Default for AppSettings {
    fn default() -> Self {
        Self {
            input_device: String::new(),
            gain_db: 0.0,
            gate_db: -60.0,
            theme: "system".into(),
            script: "hant".into(),
            text_size: 34,
            show_english: true,
            scripture_panel: true,
        }
    }
}

impl AppSettings {
    /// Never fails: a missing or damaged file gives the defaults.
    pub fn load(dir: &Path) -> AppSettings {
        std::fs::read_to_string(dir.join(FILE))
            .ok()
            .and_then(|s| serde_json::from_str(&s).ok())
            .unwrap_or_default()
    }

    /// Atomic: write a temporary file, then rename it over the old one.
    pub fn save(&self, dir: &Path) -> anyhow::Result<()> {
        std::fs::create_dir_all(dir)?;
        let tmp = dir.join(format!("{FILE}.tmp"));
        std::fs::write(&tmp, serde_json::to_vec_pretty(self)?)?;
        std::fs::rename(&tmp, dir.join(FILE))?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn defaults_when_missing() {
        let dir = tempfile::tempdir().unwrap();
        assert_eq!(AppSettings::load(dir.path()), AppSettings::default());
    }

    #[test]
    fn defaults_when_corrupt() {
        let dir = tempfile::tempdir().unwrap();
        std::fs::write(dir.path().join("settings.json"), "{not json").unwrap();
        assert_eq!(AppSettings::load(dir.path()), AppSettings::default());
    }

    #[test]
    fn round_trip() {
        let dir = tempfile::tempdir().unwrap();
        let mut s = AppSettings::default();
        s.input_device = "Scarlett 2i2 USB".into();
        s.gain_db = 6.0;
        s.gate_db = -48.0;
        s.save(dir.path()).unwrap();
        assert_eq!(AppSettings::load(dir.path()), s);
    }

    #[test]
    fn default_values_match_the_plan() {
        let d = AppSettings::default();
        assert_eq!((d.input_device.as_str(), d.gain_db, d.gate_db), ("", 0.0, -60.0));
        assert_eq!((d.theme.as_str(), d.script.as_str(), d.text_size), ("system", "hant", 34));
        assert!(d.show_english && d.scripture_panel);
    }
}
