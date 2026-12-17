#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod audio;
mod engine;
mod settings;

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

#[tauri::command]
fn get_settings(state: tauri::State<Settings>) -> AppSettings {
    state.current.lock().unwrap().clone()
}

#[tauri::command]
fn set_settings(state: tauri::State<Settings>, s: AppSettings) -> Result<(), String> {
    s.save(&state.dir).map_err(|e| e.to_string())?;
    *state.current.lock().unwrap() = s;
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
            app.manage(Engine {
                token: engine::new_token(),
                info: Mutex::new(None),
                supervisor: Mutex::new(None),
            });
            start_engine(app.handle());
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![get_settings, set_settings, engine_info])
        .build(tauri::generate_context!())
        .expect("error while building Cue");
    app.run(|app, event| {
        if let RunEvent::Exit = event {
            // Managed state is not dropped on exit: stop the engine explicitly.
            if let Some(sup) = app.state::<Engine>().supervisor.lock().unwrap().take() {
                drop(sup);
            }
        }
    });
}
