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
    /// The scripture panel's share of the window width (the divider can be dragged).
    pub side_width: f32,
    /// A soft chime in the headphones at Start meeting and End meeting.
    pub sound_cues: bool,
    /// Translation pace: "fast" | "balanced" | "natural" | "flow-fast" | "flow" | "accurate" (how many words make a phrase; longer
    /// phrases give the translator more context). Sent to the engine, which can switch it live.
    pub profile: String,
    /// Translation model chosen in Settings > Display (an id from cue/translate/models.py).
    /// Empty = the engine's own default.
    pub translation_model: String,
    /// The last room calibration, if any (what was measured, what was suggested, when).
    pub calibration: Option<crate::audio::calibrate::Calibration>,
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
            side_width: 0.5,
            sound_cues: true,
            profile: "flow".into(),
            translation_model: String::new(),
            calibration: None,
        }
    }
}

pub const GAIN_DB: (f32, f32) = (-12.0, 24.0);
pub const GATE_DB: (f32, f32) = (-90.0, 0.0);
pub const TEXT_SIZE: (u32, u32) = (16, 80);
pub const SIDE_WIDTH: (f32, f32) = (0.25, 0.7);

fn clamp_db(v: f32, (lo, hi): (f32, f32), default: f32) -> f32 {
    if v.is_finite() { v.clamp(lo, hi) } else { default }
}

impl AppSettings {
    /// Never fails: a missing or damaged file gives the defaults; odd values are brought in range.
    pub fn load(dir: &Path) -> AppSettings {
        std::fs::read_to_string(dir.join(FILE))
            .ok()
            .and_then(|s| serde_json::from_str::<AppSettings>(&s).ok())
            .unwrap_or_default()
            .sanitized()
    }

    /// Values the audio path and the windows can trust: ranges clamped, unknown words replaced.
    pub fn sanitized(mut self) -> AppSettings {
        let d = AppSettings::default();
        self.gain_db = clamp_db(self.gain_db, GAIN_DB, d.gain_db);
        self.gate_db = clamp_db(self.gate_db, GATE_DB, d.gate_db);
        self.text_size = self.text_size.clamp(TEXT_SIZE.0, TEXT_SIZE.1);
        self.side_width = clamp_db(self.side_width, SIDE_WIDTH, d.side_width);
        if !["system", "light", "dark"].contains(&self.theme.as_str()) {
            self.theme = d.theme;
        }
        if !["hant", "hans"].contains(&self.script.as_str()) {
            self.script = d.script;
        }
        if !["fast", "balanced", "natural", "flow-fast", "flow", "accurate"].contains(&self.profile.as_str()) {
            self.profile = d.profile;
        }
        self
    }

    /// These settings with the keys of `patch` (a JSON object) replaced, then sanitized. Each
    /// window sends only what it changed, so two windows never undo each other's changes.
    pub fn patched(&self, patch: &serde_json::Value) -> anyhow::Result<AppSettings> {
        let serde_json::Value::Object(changes) = patch else {
            anyhow::bail!("settings patch must be an object");
        };
        let mut v = serde_json::to_value(self)?;
        let obj = v.as_object_mut().expect("settings serialize to an object");
        for (k, val) in changes {
            obj.insert(k.clone(), val.clone());
        }
        Ok(serde_json::from_value::<AppSettings>(v)?.sanitized())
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
    use serde_json::json;

    #[test]
    fn patch_keeps_other_fields() {
        // two windows change settings at once: a patch only touches its own keys
        let mut s = AppSettings::default();
        s.script = "hans".into();
        let p = s.patched(&json!({"gain_db": 6.0})).unwrap();
        assert_eq!((p.gain_db, p.script.as_str()), (6.0, "hans"));
    }

    #[test]
    fn patch_clamps_and_rejects() {
        let s = AppSettings::default();
        let p = s.patched(&json!({"gain_db": 99.0, "gate_db": -200.0, "theme": "blue", "text_size": 3, "script": "x"})).unwrap();
        assert_eq!((p.gain_db, p.gate_db, p.theme.as_str(), p.text_size, p.script.as_str()), (24.0, -90.0, "system", 16, "hant"));
        assert!(s.patched(&json!([1, 2])).is_err());
        assert!(s.patched(&json!({"gain_db": "loud"})).is_err());
    }

    #[test]
    fn load_sanitizes_a_hand_edited_file() {
        let dir = tempfile::tempdir().unwrap();
        std::fs::write(dir.path().join("settings.json"), r#"{"gain_db": 50, "text_size": 500}"#).unwrap();
        let s = AppSettings::load(dir.path());
        assert_eq!((s.gain_db, s.text_size), (24.0, 80));
    }

    #[test]
    fn calibration_is_stored_by_patch() {
        let s = AppSettings::default();
        assert_eq!(s.calibration, None);
        let c = crate::audio::calibrate::recommend(-70.0, -30.0, 1_766_000_000);
        let p = s.patched(&json!({"gain_db": c.gain_db, "gate_db": c.gate_db, "calibration": c})).unwrap();
        assert_eq!((p.gain_db, p.gate_db), (10.0, -54.0));
        assert_eq!(p.calibration, Some(c));
    }

    #[test]
    fn sound_cues_default_on() {
        assert!(AppSettings::default().sound_cues);
    }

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

    #[test]
    fn scripture_panel_width_defaults_to_half_and_stays_usable() {
        assert_eq!(AppSettings::default().side_width, 0.5);
        let s = AppSettings::default();
        assert_eq!(s.patched(&json!({"side_width": 0.95})).unwrap().side_width, SIDE_WIDTH.1);
        assert_eq!(s.patched(&json!({"side_width": 0.01})).unwrap().side_width, SIDE_WIDTH.0);
        assert_eq!(s.patched(&json!({"side_width": 0.42})).unwrap().side_width, 0.42);
        let mut bad = AppSettings::default();
        bad.side_width = f32::NAN;
        assert_eq!(bad.sanitized().side_width, 0.5);
    }

    #[test]
    fn translation_pace_defaults_to_flowing_and_takes_only_known_words() {
        let s = AppSettings::default();
        assert_eq!(s.profile, "flow");
        assert_eq!(s.patched(&json!({"profile": "balanced"})).unwrap().profile, "balanced");
        assert_eq!(s.patched(&json!({"profile": "fast"})).unwrap().profile, "fast");
        assert_eq!(s.patched(&json!({"profile": "accurate"})).unwrap().profile, "accurate");
        assert_eq!(s.patched(&json!({"profile": "natural"})).unwrap().profile, "natural");
        assert_eq!(s.patched(&json!({"profile": "flow"})).unwrap().profile, "flow");
        assert_eq!(s.patched(&json!({"profile": "flow-fast"})).unwrap().profile, "flow-fast");
        assert_eq!(s.patched(&json!({"profile": "warp"})).unwrap().profile, "flow");
    }
}
