#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod audio;
mod engine;
mod settings;

use audio::{AudioPipeline, InputSource};
use engine::{EngineCommand, EngineState, EngineSupervisor};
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

/// The running audio path; exists only while the engine is ready.
struct Audio {
    pipeline: Mutex<Option<AudioPipeline>>,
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
        // a different input: reopen capture on the engine's current port
        let port = app.state::<Engine>().info.lock().unwrap().as_ref().map(|i| i.port);
        stop_audio(&app);
        if let Some(port) = port {
            start_audio(&app, port);
        }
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
        move |port| EngineCommand::dev(&root, port, &token),
        READY_TIMEOUT,
        move |st: EngineState| {
            eprintln!("[shell] engine {st:?}");
            let engine = handle.state::<Engine>();
            *engine.info.lock().unwrap() = match &st {
                EngineState::Ready { port } => Some(EngineInfo { port: *port, token: engine.token.clone() }),
                _ => None,
            };
            let _ = handle.emit("engine-state", &st);
            match st {
                EngineState::Ready { port } => start_audio(&handle, port),
                _ => stop_audio(&handle),
            }
        },
    );
    *engine.supervisor.lock().unwrap() = Some(sup);
}

fn main() {
    let app = tauri::Builder::default()
        .setup(|app| {
            let dir = app.path().app_data_dir()?;
            let current = Mutex::new(AppSettings::load(&dir));
            app.manage(Settings { dir, current });
            app.manage(Audio { pipeline: Mutex::new(None) });
            app.manage(Engine {
                token: engine::new_token(),
                info: Mutex::new(None),
                supervisor: Mutex::new(None),
            });
            start_engine(app.handle());
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![get_settings, set_settings, engine_info, list_inputs])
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
