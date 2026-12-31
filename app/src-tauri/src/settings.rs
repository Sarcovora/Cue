//! The app's own settings, kept as JSON in the per-OS app data folder (never in the repository).

use serde::{Deserialize, Serialize};
use std::io::ErrorKind;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, MutexGuard, PoisonError};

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
    pub scripture_size: u32,
    /// Show chapters from the database on this computer (scripture.rs) and never load the
    /// publisher's pages. Off unless the interpreter turns it on, even when a database is there.
    pub scripture_offline: bool,
    /// Show the offline database's notes. Its own choice, off by default.
    pub scripture_notes: bool,
    /// "tooltip" | "inline"
    pub scripture_note_style: String,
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
    /// Free the translation model's memory when Cue quits (see quit_cleanup.rs). Off by default:
    /// other apps may be using the same model.
    pub unload_on_quit: bool,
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
            scripture_size: 26,
            scripture_offline: false,
            scripture_notes: false,
            scripture_note_style: "tooltip".into(),
            side_width: 0.5,
            sound_cues: true,
            profile: "flow".into(),
            translation_model: String::new(),
            unload_on_quit: false,
            calibration: None,
        }
    }
}

pub const GAIN_DB: (f32, f32) = (-12.0, 24.0);
pub const GATE_DB: (f32, f32) = (-90.0, 0.0);
pub const TEXT_SIZE: (u32, u32) = (16, 128);
pub const SCRIPTURE_SIZE: (u32, u32) = (16, 80);
pub const SIDE_WIDTH: (f32, f32) = (0.25, 0.7);

fn clamp_db(v: f32, (lo, hi): (f32, f32), default: f32) -> f32 {
    if v.is_finite() { v.clamp(lo, hi) } else { default }
}

impl AppSettings {
    /// The saved settings, or None when there is a file that cannot be read or understood. No file
    /// at all is a fresh install (the defaults); keys an older version did not write get theirs.
    fn read(dir: &Path) -> Option<AppSettings> {
        let path = dir.join(FILE);
        match std::fs::read_to_string(&path) {
            Ok(text) => {
                // serde would also take a JSON list for the settings
                serde_json::from_str::<serde_json::Map<String, serde_json::Value>>(&text).ok()?;
                serde_json::from_str::<AppSettings>(&text).ok().map(AppSettings::sanitized)
            }
            Err(e) if e.kind() == ErrorKind::NotFound && is_missing(&path) && !was_set_aside(dir) => {
                Some(AppSettings::default())
            }
            Err(_) => None,
        }
    }

    /// Values the audio path and the windows can trust: ranges clamped, unknown words replaced.
    pub fn sanitized(mut self) -> AppSettings {
        let d = AppSettings::default();
        self.gain_db = clamp_db(self.gain_db, GAIN_DB, d.gain_db);
        self.gate_db = clamp_db(self.gate_db, GATE_DB, d.gate_db);
        self.text_size = self.text_size.clamp(TEXT_SIZE.0, TEXT_SIZE.1);
        self.scripture_size = self.scripture_size.clamp(SCRIPTURE_SIZE.0, SCRIPTURE_SIZE.1);
        if !["tooltip", "inline"].contains(&self.scripture_note_style.as_str()) {
            self.scripture_note_style = d.scripture_note_style;
        }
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
        let tmp = self.write_new(dir)?;
        std::fs::rename(&tmp, dir.join(FILE))?;
        Ok(())
    }

    fn write_new(&self, dir: &Path) -> anyhow::Result<PathBuf> {
        std::fs::create_dir_all(dir)?;
        let tmp = dir.join(format!("{FILE}.tmp"));
        std::fs::write(&tmp, serde_json::to_vec_pretty(self)?)?;
        Ok(tmp)
    }

    /// Save in place of a damaged file, which is kept beside the new one under another name.
    fn save_over_damaged(&self, dir: &Path) -> anyhow::Result<()> {
        let (tmp, path) = (self.write_new(dir)?, dir.join(FILE));
        let aside = (1..).map(|n| dir.join(aside_name(n))).find(|p| std::fs::symlink_metadata(p).is_err());
        let aside = aside.expect("an unused name");
        match std::fs::rename(&path, &aside) {
            Err(e) if e.kind() != ErrorKind::NotFound => return Err(e.into()),
            _ => {} // moved, or already set aside by a recovery that was cut off
        }
        if let Err(e) = std::fs::rename(&tmp, &path) {
            let _ = std::fs::rename(&aside, &path);
            return Err(e.into());
        }
        Ok(())
    }
}

/// Shared by all windows. The store owns both recovery state and the session revision.
pub struct Settings(Mutex<Store>);

impl Settings {
    pub fn load(dir: PathBuf) -> Self {
        Self(Mutex::new(Store::open(dir)))
    }

    /// Usable even after a panic elsewhere (the value is only ever replaced whole), so that
    /// quitting always gets as far as stopping the engine.
    pub fn lock(&self) -> MutexGuard<'_, Store> {
        self.0.lock().unwrap_or_else(PoisonError::into_inner)
    }

    pub fn view(&self) -> View {
        self.lock().view()
    }

    pub fn get(&self) -> AppSettings {
        self.lock().settings().clone()
    }

    /// Change the keys in `patch`, save, and `publish` the result. Publishing happens under the
    /// lock, so changes are published in the order they were made; `publish` must not use the store.
    pub fn update(&self, patch: &serde_json::Value, publish: impl FnOnce(&View)) -> anyhow::Result<View> {
        let mut store = self.lock();
        let view = store.update(patch)?;
        publish(&view);
        Ok(view)
    }
}

/// Where damaged settings files are kept: settings.damaged.json, settings.damaged-2.json, ...
const ASIDE: &str = "settings.damaged";

fn aside_name(n: u32) -> String {
    if n == 1 { format!("{ASIDE}.json") } else { format!("{ASIDE}-{n}.json") }
}

/// Really nothing there: not even a link that leads nowhere.
fn is_missing(path: &Path) -> bool {
    matches!(std::fs::symlink_metadata(path), Err(e) if e.kind() == ErrorKind::NotFound)
}

/// A damaged file was set aside here. With no settings file beside it, a recovery was cut off
/// before the new one was in place, so this is no fresh install.
fn was_set_aside(dir: &Path) -> bool {
    match std::fs::read_dir(dir) {
        Ok(mut files) => files.any(|f| f.map_or(true, |f| f.file_name().to_string_lossy().starts_with(ASIDE))),
        Err(e) => e.kind() != ErrorKind::NotFound,
    }
}

/// The settings as the windows receive them.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct View {
    #[serde(flatten)]
    pub settings: AppSettings,
    /// The settings file could not be read: `settings` holds only defaults, both scripture sources
    /// are closed, and nothing is saved until the interpreter chooses one (Store::update).
    pub settings_damaged: bool,
    /// Higher after every saved change, so a window can drop an answer older than what it has.
    pub revision: u64,
}

/// The settings in use and the file they are kept in.
pub struct Store {
    dir: PathBuf,
    current: AppSettings,
    damaged: bool,
    revision: u64,
}

impl Store {
    /// Never fails: a damaged file gives the defaults for sound and display, but no scripture, as
    /// the lost choice may have been to stay off the publisher's site.
    pub fn open(dir: PathBuf) -> Store {
        let saved = AppSettings::read(&dir);
        Store { damaged: saved.is_none(), current: saved.unwrap_or_default(), revision: 0, dir }
    }

    pub fn settings(&self) -> &AppSettings {
        &self.current
    }

    pub fn view(&self) -> View {
        View { settings: self.current.clone(), settings_damaged: self.damaged, revision: self.revision }
    }

    pub fn is_damaged(&self) -> bool {
        self.damaged
    }

    /// May the publisher's pages be opened?
    pub fn publisher_allowed(&self) -> bool {
        !self.damaged && !self.current.scripture_offline
    }

    /// May chapters be read from the database on this computer?
    pub fn offline_allowed(&self) -> bool {
        !self.damaged && self.current.scripture_offline
    }

    /// Change only the keys given, and save. Nothing changes when saving fails. Damaged settings
    /// take only a patch that chooses the scripture source: any other save would write defaults
    /// over the file and so make that choice by accident.
    pub fn update(&mut self, patch: &serde_json::Value) -> anyhow::Result<View> {
        let chooses = patch.get("scripture_offline").is_some_and(|v| v.is_boolean());
        if self.damaged && !chooses {
            anyhow::bail!("the saved settings are damaged; choose a scripture source in Settings first");
        }
        let new = self.current.patched(patch)?;
        if self.damaged { new.save_over_damaged(&self.dir)? } else { new.save(&self.dir)? }
        self.current = new;
        self.damaged = false;
        self.revision += 1;
        Ok(self.view())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::sync::mpsc;
    use std::time::Duration;

    #[test]
    fn changes_are_published_in_the_order_they_were_made() {
        // two windows save at once; the first one's publishing is slow
        let dir = tempfile::tempdir().unwrap();
        let store = Settings::load(dir.path().to_path_buf());
        let seen = Mutex::new(Vec::new());
        let (publishing, first_is_publishing) = mpsc::channel();
        std::thread::scope(|s| {
            s.spawn(|| {
                store.update(&json!({"unload_on_quit": true}), |r| {
                    publishing.send(()).unwrap();
                    std::thread::sleep(Duration::from_millis(200));
                    seen.lock().unwrap().push(r.settings.unload_on_quit);
                }).unwrap();
            });
            first_is_publishing.recv().unwrap();
            store.update(&json!({"unload_on_quit": false}), |r| seen.lock().unwrap().push(r.settings.unload_on_quit)).unwrap();
        });
        // the windows keep what they were told last: it must be what is saved
        assert_eq!(*seen.lock().unwrap(), [true, false]);
        assert!(!AppSettings::read(dir.path()).unwrap().unload_on_quit);
    }

    #[test]
    fn every_change_gets_a_higher_revision_next_to_the_plain_settings() {
        let dir = tempfile::tempdir().unwrap();
        let store = Settings::load(dir.path().to_path_buf());
        let before = store.view().revision;
        let one = store.update(&json!({"text_size": 40}), |_| {}).unwrap();
        let two = store.update(&json!({"text_size": 41}), |_| {}).unwrap();
        assert!(before < one.revision && one.revision < two.revision, "{before} {} {}", one.revision, two.revision);
        let sent = serde_json::to_value(store.view()).unwrap(); // as the windows see it
        assert_eq!((&sent["text_size"], &sent["revision"]), (&json!(41), &json!(two.revision)));
        assert!(!std::fs::read_to_string(dir.path().join(FILE)).unwrap().contains("revision"));
    }

    #[test]
    fn a_change_that_cannot_be_saved_is_neither_kept_nor_published() {
        let dir = tempfile::tempdir().unwrap();
        let blocked = dir.path().join("a-file");
        let store = Settings::load(blocked.clone());
        std::fs::write(&blocked, "").unwrap(); // not a folder: saving fails
        let before = store.view();
        let result = store.update(&json!({"unload_on_quit": true}), |r| panic!("published {r:?}"));
        assert!(result.is_err());
        assert_eq!(store.view(), before);
    }

    #[test]
    fn recovery_publishes_the_returned_view_and_keeps_offline_across_quit_changes() {
        let dir = temp_dir();
        std::fs::write(file(dir.path()), "{").unwrap();
        let store = Settings::load(dir.path().into());
        assert!(store.view().settings_damaged);
        assert!(store.update(&json!({"unload_on_quit": true}), |_| panic!("published")).is_err());
        let mut event = None;
        let result = store.update(&json!({"scripture_offline": true}), |v| event = Some(v.clone())).unwrap();
        assert_eq!(event.as_ref(), Some(&result));
        assert_eq!(result.revision, 1);
        assert!(!result.settings_damaged && !result.settings.unload_on_quit);
        store.update(&json!({"unload_on_quit": true}), |_| {}).unwrap();
        let saved = Settings::load(dir.path().into()).get();
        assert!(saved.unload_on_quit && saved.scripture_offline);
    }

    /// Inside the build folder, so the tests write nothing elsewhere.
    fn temp_dir() -> tempfile::TempDir {
        let target = Path::new(env!("CARGO_MANIFEST_DIR")).join("target");
        std::fs::create_dir_all(&target).unwrap();
        tempfile::tempdir_in(target).unwrap()
    }

    fn load(dir: &Path) -> AppSettings {
        Store::open(dir.into()).settings().clone()
    }

    fn file(dir: &Path) -> PathBuf {
        dir.join("settings.json")
    }

    /// Settings files Cue must not guess about, each as bytes on disk.
    fn damaged_files() -> Vec<(&'static str, Vec<u8>)> {
        vec![
            ("cut short", br#"{"scripture_offline": true, "gain_db": 6"#.to_vec()),
            ("empty", vec![]),
            ("not text", vec![0xff, 0xfe, 0x00]),
            ("not an object", b"[]".to_vec()),
            ("null", b"null".to_vec()),
            ("a wrong type", br#"{"scripture_offline": "yes"}"#.to_vec()),
            ("a wrong type elsewhere", br#"{"scripture_offline": true, "text_size": "big"}"#.to_vec()),
        ]
    }

    fn set_aside(dir: &Path) -> Vec<Vec<u8>> {
        let mut names: Vec<_> = std::fs::read_dir(dir).unwrap().map(|e| e.unwrap().path())
            .filter(|p| p.file_name().unwrap().to_string_lossy().starts_with("settings.damaged")).collect();
        names.sort();
        names.iter().map(|p| std::fs::read(p).unwrap()).collect()
    }

    #[test]
    fn damaged_settings_close_both_scripture_sources() {
        for (what, bytes) in damaged_files() {
            let dir = temp_dir();
            std::fs::write(file(dir.path()), &bytes).unwrap();
            let s = Store::open(dir.path().into());
            assert!(!s.publisher_allowed(), "{what}: the publisher's pages");
            assert!(!s.offline_allowed(), "{what}: the local text");
            assert_eq!(serde_json::to_value(s.view()).unwrap()["settings_damaged"], json!(true), "{what}");
        }
    }

    #[test]
    fn settings_that_cannot_be_read_are_not_taken_for_missing_ones() {
        let dir = temp_dir();
        std::fs::create_dir(file(dir.path())).unwrap(); // something is there, but it cannot be read
        assert!(!Store::open(dir.path().into()).publisher_allowed());
        #[cfg(unix)]
        {
            let dir = temp_dir();
            std::os::unix::fs::symlink(dir.path().join("gone"), file(dir.path())).unwrap();
            assert!(!Store::open(dir.path().into()).publisher_allowed(), "a link to nothing");
        }
    }

    #[test]
    fn unrelated_saves_leave_damaged_settings_as_they_are() {
        for (what, bytes) in damaged_files() {
            let dir = temp_dir();
            std::fs::write(file(dir.path()), &bytes).unwrap();
            let mut s = Store::open(dir.path().into());
            let unrelated = [json!({"gain_db": 3.0}), json!({"scripture_notes": true}), json!({"scripture_panel": false}),
                             json!({"scripture_size": 36}), json!({"scripture_note_style": "inline"}),
                             json!({"scripture_offline": null}), json!({})];
            for patch in unrelated {
                assert!(s.update(&patch).is_err(), "{what}: {patch}");
            }
            assert_eq!(std::fs::read(file(dir.path())).unwrap(), bytes, "{what}");
            assert!(!s.publisher_allowed() && !s.offline_allowed(), "{what}");
            assert!(!Store::open(dir.path().into()).publisher_allowed(), "{what}: after a restart");
        }
    }

    #[test]
    fn choosing_a_scripture_source_recovers_and_keeps_the_damaged_file() {
        for offline in [true, false] {
            let dir = temp_dir();
            for n in 1..=2 { // damaged twice: the second copy does not replace the first
                let bytes = format!("{{damaged {n}").into_bytes();
                std::fs::write(file(dir.path()), &bytes).unwrap();
                let mut s = Store::open(dir.path().into());
                s.update(&json!({"scripture_offline": offline})).unwrap();
                assert_eq!((s.publisher_allowed(), s.offline_allowed()), (!offline, offline));
                assert_eq!(set_aside(dir.path()).len(), n);
                assert!(set_aside(dir.path()).contains(&bytes));
                // unrelated changes are saved again, also after a restart
                s.update(&json!({"gain_db": 3.0})).unwrap();
                let again = Store::open(dir.path().into());
                assert_eq!((again.offline_allowed(), again.settings().gain_db), (offline, 3.0));
            }
        }
    }

    #[test]
    fn a_recovery_cut_off_half_way_is_not_a_fresh_install() {
        // the damaged file was set aside, and Cue stopped before the new one was in place
        let dir = temp_dir();
        std::fs::write(dir.path().join("settings.damaged.json"), "{").unwrap();
        let mut s = Store::open(dir.path().into());
        assert!(!s.publisher_allowed() && !s.offline_allowed());
        s.update(&json!({"scripture_offline": false})).unwrap();
        assert!(Store::open(dir.path().into()).publisher_allowed());
    }

    #[test]
    fn a_fresh_install_and_older_settings_work_as_before() {
        let dir = temp_dir();
        // no folder yet, then a file from before offline scripture existed
        let fresh = Store::open(dir.path().join("new"));
        std::fs::write(file(dir.path()), r#"{"text_size": 40, "from_the_future": 1}"#).unwrap();
        let mut legacy = Store::open(dir.path().into());
        for s in [&fresh, &legacy] {
            assert_eq!(s.settings().scripture_size, 26);
            assert_eq!(json!(s.view())["scripture_note_style"], "tooltip");
            assert!(!s.settings().scripture_notes);
            assert!(s.publisher_allowed() && !s.offline_allowed());
            assert_eq!(serde_json::to_value(s.view()).unwrap()["settings_damaged"], json!(false));
        }
        assert_eq!(legacy.settings().text_size, 40);
        legacy.update(&json!({"gain_db": 3.0})).unwrap();
        assert_eq!(Store::open(dir.path().into()).settings().text_size, 40);
        assert!(set_aside(dir.path()).is_empty());
    }

    #[test]
    fn a_failed_save_changes_nothing_in_use() {
        let dir = temp_dir();
        let blocked = dir.path().join("a-file");
        let mut s = Store::open(blocked.clone());
        std::fs::write(&blocked, "").unwrap(); // the settings folder cannot be made here
        let before = s.view();
        assert!(s.update(&json!({"scripture_offline": true})).is_err());
        assert_eq!(s.view(), before);
    }

    #[test]
    fn every_saved_change_has_a_higher_revision() {
        // windows use it to drop an answer that arrives after a newer one
        let dir = temp_dir();
        let mut s = Store::open(dir.path().into());
        let a = s.view().revision;
        let b = s.update(&json!({"gain_db": 1.0})).unwrap().revision;
        assert!(s.update(&json!({"gain_db": "loud"})).is_err());
        let c = s.update(&json!({"gain_db": 2.0})).unwrap().revision;
        assert!(a < b && b < c, "{a} {b} {c}");
    }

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
        let dir = temp_dir();
        std::fs::write(dir.path().join("settings.json"), r#"{"gain_db": 50, "text_size": 500}"#).unwrap();
        let s = load(dir.path());
        assert_eq!((s.gain_db, s.text_size), (24.0, 128));
    }

    #[test]
    fn display_sizes_have_independent_limits() {
        let s = AppSettings::default();
        for (text, scripture, expected) in [
            (128, 16, (128, 16)), (129, 15, (128, 16)),
            (16, 80, (16, 80)), (15, 81, (16, 80)),
        ] {
            let p = s.patched(&json!({"text_size": text, "scripture_size": scripture})).unwrap();
            assert_eq!((p.text_size, p.scripture_size), expected);
        }
        assert!(s.patched(&json!({"scripture_size": -1})).is_err());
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

    /// The setting as the windows and settings.json see it.
    fn unload(s: &AppSettings) -> serde_json::Value {
        serde_json::to_value(s).unwrap()["unload_on_quit"].clone()
    }

    #[test]
    fn a_settings_file_from_before_unload_on_quit_keeps_its_values_and_gets_off() {
        let dir = tempfile::tempdir().unwrap();
        std::fs::write(dir.path().join("settings.json"), r#"{"gain_db": 6.0, "theme": "dark"}"#).unwrap();
        let s = load(dir.path());
        assert_eq!((s.gain_db, s.theme.as_str()), (6.0, "dark"));
        assert_eq!(unload(&s), json!(false));
    }

    #[test]
    fn unload_on_quit_is_kept_across_restarts_and_other_changes() {
        let dir = tempfile::tempdir().unwrap();
        let on = AppSettings::default().patched(&json!({"unload_on_quit": true})).unwrap();
        on.save(dir.path()).unwrap();
        let s = load(dir.path());
        assert_eq!(unload(&s), json!(true));
        assert_eq!(unload(&s.patched(&json!({"text_size": 40})).unwrap()), json!(true));
        assert_eq!(unload(&s.patched(&json!({"unload_on_quit": false})).unwrap()), json!(false));
        assert!(s.patched(&json!({"unload_on_quit": "yes"})).is_err());
    }

    #[test]
    fn defaults_when_missing() {
        let dir = temp_dir();
        assert_eq!(load(dir.path()), AppSettings::default());
    }

    #[test]
    fn defaults_when_corrupt() {
        let dir = temp_dir();
        std::fs::write(dir.path().join("settings.json"), "{not json").unwrap();
        assert_eq!(load(dir.path()), AppSettings::default());
    }

    #[test]
    fn round_trip() {
        let dir = temp_dir();
        let mut s = AppSettings::default();
        s.input_device = "Scarlett 2i2 USB".into();
        s.gain_db = 6.0;
        s.gate_db = -48.0;
        s.save(dir.path()).unwrap();
        assert_eq!(load(dir.path()), s);
    }

    #[test]
    fn default_values_match_the_plan() {
        let d = AppSettings::default();
        assert_eq!((d.input_device.as_str(), d.gain_db, d.gate_db), ("", 0.0, -60.0));
        assert_eq!((d.theme.as_str(), d.script.as_str(), d.text_size), ("system", "hant", 34));
        assert!(d.show_english && d.scripture_panel);
    }

    #[test]
    fn offline_scripture_and_its_notes_are_two_choices_both_off() {
        let v = |s: &AppSettings| {
            let v = serde_json::to_value(s).unwrap();
            (v["scripture_offline"].clone(), v["scripture_notes"].clone())
        };
        let s = AppSettings::default();
        assert_eq!(v(&s), (json!(false), json!(false)));
        // turning on the text does not turn on the notes
        let on = s.patched(&json!({"scripture_offline": true})).unwrap();
        assert_eq!(v(&on), (json!(true), json!(false)));
        assert_eq!(v(&on.patched(&json!({"scripture_notes": true})).unwrap()), (json!(true), json!(true)));
        // settings saved before this existed stay online
        let dir = temp_dir();
        std::fs::write(dir.path().join("settings.json"), r#"{"text_size": 40}"#).unwrap();
        let old = load(dir.path());
        assert_eq!((old.text_size, v(&old)), (40, (json!(false), json!(false))));
    }

    #[test]
    fn scripture_display_survives_restart_and_failed_save() {
        let dir = tempfile::tempdir().unwrap();
        std::fs::write(file(dir.path()), r#"{"scripture_offline":true,"text_size":80}"#).unwrap();
        let store = Settings::load(dir.path().into());
        store.update(&json!({"scripture_size": 45, "scripture_note_style": "inline"}), |_| {}).unwrap();
        store.update(&json!({"text_size": 112}), |_| {}).unwrap();
        let reopened = Settings::load(dir.path().into());
        let before = reopened.view();
        assert_eq!((before.settings.text_size, before.settings.scripture_size), (112, 45));
        assert_eq!(json!(before)["scripture_note_style"], "inline");
        assert!(reopened.lock().offline_allowed() && !before.settings.scripture_notes);

        // Block the temporary write without disturbing the last saved settings.
        std::fs::create_dir(dir.path().join("settings.json.tmp")).unwrap();
        let patch = json!({"text_size": 34, "scripture_size": 26, "scripture_note_style": "tooltip"});
        assert!(reopened.update(&patch, |_| panic!("published")).is_err());
        assert_eq!(reopened.view(), before);
        assert_eq!(load(dir.path()), before.settings);
    }

    #[test]
    fn scripture_note_style_rejects_wrong_types_and_defaults_unknown_words() {
        let s = AppSettings::default().patched(&json!({"scripture_note_style": "inline"})).unwrap();
        assert!(s.patched(&json!({"scripture_note_style": false})).is_err());
        let p = s.patched(&json!({"scripture_note_style": "other"})).unwrap();
        assert_eq!(json!(p)["scripture_note_style"], "tooltip");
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
