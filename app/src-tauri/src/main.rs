#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod audio;
mod glossary_files;
mod engine;
mod meeting;
mod settings;

use audio::{AudioPipeline, InputSource, InputState};
use engine::{EngineCommand, EngineState, EngineSupervisor};
use meeting::{AudioMode, Meeting};
use serde::Serialize;
use settings::AppSettings;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tauri::{Emitter, Manager, RunEvent};

const READY_TIMEOUT: Duration = Duration::from_secs(180); // first model load can take 20 s or more

struct Settings {
    dir: PathBuf,
    current: Mutex<AppSettings>,
}

#[derive(Clone, Serialize)]
struct EngineInfo {
    port: u16,
    token: String,
}

/// What the window needs to reach the engine; None until the engine is ready.
struct Engine {
    token: String,
    info: Mutex<Option<EngineInfo>>,
    supervisor: Mutex<Option<EngineSupervisor>>,
}

/// The audio path and what decides it, behind ONE lock, so a meeting change, a settings change
/// and an engine restart can never interleave half-way (lock order: this, then Settings, then
/// Engine.info).
struct AudioCtl {
    pipeline: Option<AudioPipeline>,
    meeting: Meeting,
    /// The settings window shows the Audio page: keep the microphone open for its meter.
    monitor: bool,
    mode: AudioMode,
    device: String,
    /// Room quiet measured by calibration step 1, used by step 2.
    noise_db: Option<f32>,
    /// Listen live: the headphone output and the feed the pipeline copies into.
    listen: Option<(audio::play::LiveOut, audio::live::Feed)>,
}

struct Audio {
    ctl: Mutex<AudioCtl>,
    /// The last input state. Its own lock: the capture thread writes it, and that thread is joined
    /// while AudioCtl is held.
    input: Arc<Mutex<Option<InputState>>>,
}

/// Open, close or keep the audio path to match the meeting, the engine, the settings window and
/// the chosen input. Called with the AudioCtl lock held.
fn sync(app: &tauri::AppHandle, ctl: &mut AudioCtl) {
    let settings = app.state::<Settings>().current.lock().unwrap().clone();
    let port = app.state::<Engine>().info.lock().unwrap().as_ref().map(|i| i.port);
    let mode = meeting::audio_mode(ctl.meeting.active, port, ctl.monitor);
    let same = mode == ctl.mode && settings.input_device == ctl.device && (mode == AudioMode::Off) == ctl.pipeline.is_none();
    if !same {
        drop(ctl.pipeline.take()); // joins the audio threads (a meeting's ends with trailing silence)
        ctl.mode = mode;
        ctl.device = settings.input_device.clone();
        let port = match mode {
            AudioMode::Off => None,
            AudioMode::Monitor => Some(None),
            AudioMode::Send(p) => Some(Some(p)),
        };
        if let Some(port) = port {
            ctl.pipeline = Some(start_pipeline(app, &settings, port));
        }
        match ctl.pipeline.as_ref() {
            Some(p) => p.set_live(ctl.listen.as_ref().map(|(_, f)| f.clone())),
            None => stop_listening(app, ctl),
        }
    }
    if let Some(p) = ctl.pipeline.as_ref() {
        p.update(settings.gain_db, settings.gate_db);
        p.set_muted(ctl.meeting.muted);
    }
}

fn sync_audio(app: &tauri::AppHandle) {
    let audio = app.state::<Audio>();
    let mut ctl = audio.ctl.lock().unwrap();
    sync(app, &mut ctl);
}

fn start_pipeline(app: &tauri::AppHandle, settings: &AppSettings, port: Option<u16>) -> AudioPipeline {
    let token = app.state::<Engine>().token.clone();
    let input = app.state::<Audio>().input.clone();
    let (h1, h2) = (app.clone(), app.clone());
    AudioPipeline::start(
        settings,
        port,
        token,
        move |level| {
            let _ = h1.emit("audio-level", &level);
        },
        move |st| {
            eprintln!("[shell] input {st:?}");
            *input.lock().unwrap() = Some(st.clone());
            let _ = h2.emit("input-state", &st);
        },
    )
}

fn set_meeting(app: &tauri::AppHandle, change: impl FnOnce(&mut Meeting)) -> Meeting {
    let audio = app.state::<Audio>();
    let m = {
        let mut ctl = audio.ctl.lock().unwrap();
        change(&mut ctl.meeting);
        sync(app, &mut ctl);
        ctl.meeting
    };
    let _ = app.emit("meeting-state", &m);
    m
}

#[tauri::command]
fn meeting_state(state: tauri::State<Audio>) -> Meeting {
    state.ctl.lock().unwrap().meeting
}

/// Async: changing the audio path joins audio threads; never on the window's main thread.
#[tauri::command]
async fn start_meeting(app: tauri::AppHandle) -> Meeting {
    let was = app.state::<Audio>().ctl.lock().unwrap().meeting.active;
    let m = set_meeting(&app, |m| m.start());
    if !was {
        sound_cue(&app, true);
    }
    m
}

#[tauri::command]
async fn end_meeting(app: tauri::AppHandle) -> Meeting {
    let was = app.state::<Audio>().ctl.lock().unwrap().meeting.active;
    let m = set_meeting(&app, |m| m.end());
    if was {
        sound_cue(&app, false);
    }
    m
}

/// The soft chime in the headphones at Start meeting (rising) and End meeting (falling).
fn sound_cue(app: &tauri::AppHandle, start: bool) {
    if app.state::<Settings>().current.lock().unwrap().sound_cues {
        audio::play::play_async(audio::play::chime(start, 48_000), 48_000);
    }
}

/// Listen live: play what the engine hears (after gain and gate) in the headphones, also during
/// a meeting, until stop_listen, the Audio page closes or the microphone closes.
#[tauri::command]
async fn start_listen(app: tauri::AppHandle) -> Result<bool, String> {
    let audio = app.state::<Audio>();
    let mut ctl = audio.ctl.lock().unwrap();
    if ctl.listen.is_none() {
        let p = ctl.pipeline.as_ref().ok_or("Open the Audio page to use the input.")?;
        let (out, feed) = audio::play::LiveOut::start().map_err(|e| format!("Could not play sound: {e}"))?;
        p.set_live(Some(feed.clone()));
        ctl.listen = Some((out, feed));
    }
    let _ = app.emit("listen-state", true);
    Ok(true)
}

#[tauri::command]
async fn stop_listen(app: tauri::AppHandle) -> bool {
    let audio = app.state::<Audio>();
    let mut ctl = audio.ctl.lock().unwrap();
    stop_listening(&app, &mut ctl);
    false
}

#[tauri::command]
fn listen_state(state: tauri::State<Audio>) -> bool {
    state.ctl.lock().unwrap().listen.is_some()
}

/// Called with the AudioCtl lock held.
fn stop_listening(app: &tauri::AppHandle, ctl: &mut AudioCtl) {
    if let Some(p) = ctl.pipeline.as_ref() {
        p.set_live(None);
    }
    if ctl.listen.take().is_some() {
        let _ = app.emit("listen-state", false);
    }
}

#[tauri::command]
async fn set_muted(app: tauri::AppHandle, muted: bool) -> Meeting {
    set_meeting(&app, |m| m.muted = muted && m.active)
}

/// The settings window's Audio page is showing (true) or not (false).
#[tauri::command]
async fn set_monitor(app: tauri::AppHandle, on: bool) {
    let audio = app.state::<Audio>();
    let mut ctl = audio.ctl.lock().unwrap();
    ctl.monitor = on;
    if !on {
        stop_listening(&app, &mut ctl);
    }
    sync(&app, &mut ctl);
}

/// The input as last reported, for a window that (re)loads after the event was sent.
#[tauri::command]
fn get_input_state(state: tauri::State<Audio>) -> Option<InputState> {
    state.input.lock().unwrap().clone()
}

/// Async: listing devices is slow on Windows (WASAPI).
#[tauri::command]
async fn list_inputs() -> Vec<audio::capture::InputDevice> {
    audio::CpalSource.devices()
}

const NOISE_SECS: f32 = 5.0;
const SPEECH_SECS: f32 = 10.0;

/// A recorder on the running pipeline, taken without holding the lock while recording.
fn recorder(app: &tauri::AppHandle) -> Result<audio::Recorder, String> {
    let audio = app.state::<Audio>();
    let ctl = audio.ctl.lock().unwrap();
    ctl.pipeline.as_ref().map(|p| p.recorder()).ok_or_else(|| "Open the Audio page to use the input.".to_string())
}

/// Calibration step 1: 5 s of room quiet. Returns the noise floor, dBFS before gain.
#[tauri::command]
async fn calibrate_noise(app: tauri::AppHandle) -> Result<f32, String> {
    let rec = recorder(&app)?.record(audio::Tap::Raw, NOISE_SECS).map_err(|e| e.to_string())?;
    let noise = audio::calibrate::noise_floor_db(&rec);
    app.state::<Audio>().ctl.lock().unwrap().noise_db = Some(noise);
    Ok(noise)
}

/// Calibration step 2: 10 s of speech at the pulpit. Returns the suggestion; nothing is saved
/// until the window applies it with update_settings.
#[tauri::command]
async fn calibrate_speech(app: tauri::AppHandle) -> Result<audio::calibrate::Calibration, String> {
    let noise = app.state::<Audio>().ctl.lock().unwrap().noise_db.ok_or("Measure the room quiet first.")?;
    let rec = recorder(&app)?.record(audio::Tap::Raw, SPEECH_SECS).map_err(|e| e.to_string())?;
    let speech = audio::calibrate::speech_level_db(&rec, noise).ok_or(
        "No speech heard above the room noise. Ask the speaker to talk at the pulpit microphone and try again.",
    )?;
    let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    Ok(audio::calibrate::recommend(noise, speech, now))
}

#[tauri::command]
fn get_settings(state: tauri::State<Settings>) -> AppSettings {
    state.current.lock().unwrap().clone()
}

/// Change only the keys given; save; apply to the audio path; tell every window.
#[tauri::command]
async fn update_settings(app: tauri::AppHandle, patch: serde_json::Value) -> Result<AppSettings, String> {
    let audio = app.state::<Audio>();
    let mut ctl = audio.ctl.lock().unwrap();
    let new = {
        let state = app.state::<Settings>();
        let mut cur = state.current.lock().unwrap();
        let new = cur.patched(&patch).map_err(|e| e.to_string())?;
        new.save(&state.dir).map_err(|e| e.to_string())?;
        *cur = new.clone();
        new
    };
    sync(&app, &mut ctl);
    drop(ctl);
    let _ = app.emit("settings-changed", &new);
    Ok(new)
}

#[tauri::command]
fn engine_info(state: tauri::State<Engine>) -> Option<EngineInfo> {
    state.info.lock().unwrap().clone()
}

/// Settings > Glossary > Export: the system's Save dialog in Documents, then the file.
/// Ok(None) when the interpreter cancels.
#[tauri::command]
async fn export_glossary(app: tauri::AppHandle, text: String, filename: String) -> Result<Option<String>, String> {
    use tauri_plugin_dialog::DialogExt;
    let mut dlg = app.dialog().file().set_file_name(&filename).add_filter("Glossary", &["yaml", "yml"]);
    if let Ok(docs) = app.path().document_dir() {
        dlg = dlg.set_directory(docs);
    }
    let Some(chosen) = dlg.blocking_save_file() else { return Ok(None) };
    let path = chosen.into_path().map_err(|e| e.to_string())?;
    glossary_files::write_export(&path, &text)?;
    Ok(Some(path.to_string_lossy().into_owned()))
}

/// Settings > Glossary > Import: the system's Open dialog, then the file's text.
/// Ok(None) when the interpreter cancels.
#[tauri::command]
async fn import_glossary(app: tauri::AppHandle) -> Result<Option<String>, String> {
    use tauri_plugin_dialog::DialogExt;
    let mut dlg = app.dialog().file().add_filter("Glossary", &["yaml", "yml"]);
    if let Ok(docs) = app.path().document_dir() {
        dlg = dlg.set_directory(docs);
    }
    let Some(chosen) = dlg.blocking_pick_file() else { return Ok(None) };
    let path = chosen.into_path().map_err(|e| e.to_string())?;
    glossary_files::read_import(&path).map(Some)
}

/// The repository root in development builds (release packaging is a later plan).
fn repo_root() -> PathBuf {
    // not canonicalize(): on Windows it gives a \\?\ path, which Python mishandles
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).ancestors().nth(2).map(PathBuf::from).unwrap_or_default()
}

fn start_engine(app: &tauri::AppHandle) {
    let engine = app.state::<Engine>();
    let token = engine.token.clone();
    let root = repo_root();
    let handle = app.clone();
    let settings = app.clone();
    let sup = EngineSupervisor::start(
        move || {
            // read at every (re)start: the model may have been changed since
            let model = settings.state::<Settings>().current.lock().unwrap().translation_model.clone();
            EngineCommand::dev(&root, &token).with_model(&model)
        },
        READY_TIMEOUT,
        move |st: EngineState| {
            eprintln!("[shell] engine {st:?}");
            let engine = handle.state::<Engine>();
            *engine.info.lock().unwrap() = match &st {
                EngineState::Ready { port } => Some(EngineInfo { port: *port, token: engine.token.clone() }),
                _ => None,
            };
            let _ = handle.emit("engine-state", &st);
            sync_audio(&handle); // capture only during a meeting with a ready engine
        },
    );
    *engine.supervisor.lock().unwrap() = Some(sup);
}

/// Start the engine again after it failed (the pill's "Engine stopped" is clickable).
#[tauri::command]
async fn restart_engine(app: tauri::AppHandle) {
    let old = app.state::<Engine>().supervisor.lock().unwrap().take();
    drop(old); // kills a running engine and joins its supervisor thread
    start_engine(&app);
}

/// Open the settings window, or bring it forward if it is already open. Async: creating a window
/// from a synchronous command can deadlock on Windows.
#[tauri::command]
async fn open_settings(app: tauri::AppHandle, section: Option<String>) -> Result<(), String> {
    if let Some(w) = app.get_webview_window("settings") {
        let _ = w.unminimize();
        return w.set_focus().map_err(|e| e.to_string());
    }
    let page = format!("settings.html#{}", section.unwrap_or_else(|| "audio".into()));
    tauri::WebviewWindowBuilder::new(&app, "settings", tauri::WebviewUrl::App(page.into()))
        .title("Cue settings")
        .inner_size(1200.0, 780.0)
        .min_inner_size(640.0, 460.0)
        .build()
        .map(|_| ())
        .map_err(|e| e.to_string())
}

/// The scripture panel's link: the publisher's page in the system browser.
#[tauri::command]
fn open_reference(app: tauri::AppHandle, url: String) -> Result<(), String> {
    use tauri_plugin_opener::OpenerExt;
    if !is_reference_url(&url) {
        return Err("not a Recovery Version page".into());
    }
    app.opener().open_url(url, None::<&str>).map_err(|e| e.to_string())
}

/// Only the publisher's own pages open in the system browser.
fn is_reference_url(url: &str) -> bool {
    url.starts_with("https://www.recoveryversion.com.tw/") && !url.chars().any(|c| c.is_whitespace() || c.is_control())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn repo_root_is_a_plain_path() {
        let root = repo_root();
        assert!(root.join("cue").join("server.py").is_file(), "{root:?}");
        // Path::canonicalize gives \\?\C:\... on Windows, which Python and other programs mishandle
        assert!(!root.to_string_lossy().starts_with(r"\\?\"), "{root:?}");
        assert!(!root.to_string_lossy().contains(".."), "{root:?}");
    }

    #[test]
    fn only_publisher_pages_open() {
        assert!(is_reference_url("https://www.recoveryversion.com.tw/verse/45/8?verse=2"));
        assert!(!is_reference_url("https://www.recoveryversion.com.tw.evil.example/"));
        assert!(!is_reference_url("http://www.recoveryversion.com.tw/verse/45/8"));
        assert!(!is_reference_url("file:///etc/passwd"));
        assert!(!is_reference_url("https://www.recoveryversion.com.tw/a b"));
    }
}

fn main() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_dialog::init())
        .setup(|app| {
            let dir = app.path().app_data_dir()?;
            let current = Mutex::new(AppSettings::load(&dir));
            app.manage(Settings { dir, current });
            app.manage(Audio {
                ctl: Mutex::new(AudioCtl {
                    pipeline: None,
                    meeting: Meeting::default(),
                    monitor: false,
                    mode: AudioMode::Off,
                    device: String::new(),
                    noise_db: None,
                    listen: None,
                }),
                input: Arc::new(Mutex::new(None)),
            });
            app.manage(Engine {
                token: engine::new_token(),
                info: Mutex::new(None),
                supervisor: Mutex::new(None),
            });
            start_engine(app.handle());
            Ok(())
        })
        .on_window_event(|window, event| {
            // the settings window closed: stop monitoring the microphone (off the main thread)
            if window.label() == "settings" && matches!(event, tauri::WindowEvent::Destroyed) {
                let app = window.app_handle().clone();
                tauri::async_runtime::spawn(async move {
                    let audio = app.state::<Audio>();
                    let mut ctl = audio.ctl.lock().unwrap();
                    ctl.monitor = false;
                    sync(&app, &mut ctl);
                });
            }
        })
        .invoke_handler(tauri::generate_handler![
            get_settings, update_settings, engine_info, list_inputs, get_input_state, set_monitor,
            calibrate_noise, calibrate_speech, start_listen, stop_listen, listen_state, open_settings, open_reference,
            meeting_state, start_meeting, end_meeting, set_muted, restart_engine,
            export_glossary, import_glossary
        ])
        .build(tauri::generate_context!())
        .expect("error while building Cue");
    app.run(|app, event| {
        if let RunEvent::Exit = event {
            // Managed state is not dropped on exit: stop the audio and the engine explicitly.
            let p = app.state::<Audio>().ctl.lock().unwrap().pipeline.take();
            drop(p);
            if let Some(sup) = app.state::<Engine>().supervisor.lock().unwrap().take() {
                drop(sup);
            }
        }
    });
}
