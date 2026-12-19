#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod audio;
mod engine;
mod meeting;
mod settings;

use audio::{AudioPipeline, InputSource};
use engine::{EngineCommand, EngineState, EngineSupervisor};
use meeting::Meeting;
use serde::Serialize;
use settings::AppSettings;
use std::path::PathBuf;
use std::sync::Mutex;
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

/// The running audio path; exists only during a meeting while the engine is ready.
struct Audio {
    pipeline: Mutex<Option<AudioPipeline>>,
    meeting: Mutex<Meeting>,
}

/// Open or close the microphone to match the meeting and the engine.
fn sync_audio(app: &tauri::AppHandle) {
    let m = *app.state::<Audio>().meeting.lock().unwrap();
    let port = app.state::<Engine>().info.lock().unwrap().as_ref().map(|i| i.port);
    stop_audio(app);
    if let Some(port) = meeting::capture_port(m.active, port) {
        start_audio(app, port);
        if let Some(p) = app.state::<Audio>().pipeline.lock().unwrap().as_ref() {
            p.set_muted(m.muted);
        }
    }
}

#[tauri::command]
fn meeting_state(state: tauri::State<Audio>) -> Meeting {
    *state.meeting.lock().unwrap()
}

#[tauri::command]
async fn start_meeting(app: tauri::AppHandle) -> Meeting {
    app.state::<Audio>().meeting.lock().unwrap().start();
    sync_audio(&app);
    let m = *app.state::<Audio>().meeting.lock().unwrap();
    let _ = app.emit("meeting-state", &m);
    m
}

/// Async: stopping sends a short trailing silence and joins the audio threads.
#[tauri::command]
async fn end_meeting(app: tauri::AppHandle) -> Meeting {
    app.state::<Audio>().meeting.lock().unwrap().end();
    sync_audio(&app);
    let m = *app.state::<Audio>().meeting.lock().unwrap();
    let _ = app.emit("meeting-state", &m);
    m
}

#[tauri::command]
fn set_muted(app: tauri::AppHandle, muted: bool) -> Meeting {
    let audio = app.state::<Audio>();
    let m = {
        let mut m = audio.meeting.lock().unwrap();
        m.muted = muted && m.active;
        *m
    };
    if let Some(p) = audio.pipeline.lock().unwrap().as_ref() {
        p.set_muted(m.muted);
    }
    let _ = app.emit("meeting-state", &m);
    m
}

fn start_audio(app: &tauri::AppHandle, port: u16) {
    let settings = app.state::<Settings>().current.lock().unwrap().clone();
    let token = app.state::<Engine>().token.clone();
    let (h1, h2) = (app.clone(), app.clone());
    let p = AudioPipeline::start(
        &settings,
        port,
        token,
        move |level| {
            let _ = h1.emit("audio-level", &level);
        },
        move |st| {
            eprintln!("[shell] input {st:?}");
            let _ = h2.emit("input-state", &st);
        },
    );
    *app.state::<Audio>().pipeline.lock().unwrap() = Some(p);
}

fn stop_audio(app: &tauri::AppHandle) {
    let p = app.state::<Audio>().pipeline.lock().unwrap().take();
    drop(p); // joins the audio threads
}

#[tauri::command]
fn list_inputs() -> Vec<audio::capture::InputDevice> {
    audio::CpalSource.devices()
}

#[tauri::command]
fn get_settings(state: tauri::State<Settings>) -> AppSettings {
    state.current.lock().unwrap().clone()
}

/// Async so that restarting audio after an input change never runs on the window's main thread.
#[tauri::command]
async fn set_settings(app: tauri::AppHandle, s: AppSettings) -> Result<(), String> {
    let state = app.state::<Settings>();
    s.save(&state.dir).map_err(|e| e.to_string())?;
    let old = std::mem::replace(&mut *state.current.lock().unwrap(), s.clone());
    if old.input_device != s.input_device {
        sync_audio(&app); // a different input: reopen capture (only if a meeting is running)
    } else if let Some(p) = app.state::<Audio>().pipeline.lock().unwrap().as_ref() {
        p.update(s.gain_db, s.gate_db);
    }
    Ok(())
}

#[tauri::command]
fn engine_info(state: tauri::State<Engine>) -> Option<EngineInfo> {
    state.info.lock().unwrap().clone()
}

/// The repository root in development builds (release packaging is a later plan).
fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..").canonicalize().unwrap_or_default()
}

fn start_engine(app: &tauri::AppHandle) {
    let engine = app.state::<Engine>();
    let token = engine.token.clone();
    let root = repo_root();
    let handle = app.clone();
    let sup = EngineSupervisor::start(
        move || EngineCommand::dev(&root, &token),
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

fn main() {
    let app = tauri::Builder::default()
        .setup(|app| {
            let dir = app.path().app_data_dir()?;
            let current = Mutex::new(AppSettings::load(&dir));
            app.manage(Settings { dir, current });
            app.manage(Audio { pipeline: Mutex::new(None), meeting: Mutex::new(Meeting::default()) });
            app.manage(Engine {
                token: engine::new_token(),
                info: Mutex::new(None),
                supervisor: Mutex::new(None),
            });
            start_engine(app.handle());
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_settings, set_settings, engine_info, list_inputs,
            meeting_state, start_meeting, end_meeting, set_muted, restart_engine
        ])
        .build(tauri::generate_context!())
        .expect("error while building Cue");
    app.run(|app, event| {
        if let RunEvent::Exit = event {
            // Managed state is not dropped on exit: stop the engine explicitly.
            stop_audio(app);
            if let Some(sup) = app.state::<Engine>().supervisor.lock().unwrap().take() {
                drop(sup);
            }
        }
    });
}
