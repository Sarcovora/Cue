#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod settings;

use settings::AppSettings;
use std::path::PathBuf;
use std::sync::Mutex;
use tauri::Manager;

struct Settings {
    dir: PathBuf,
    current: Mutex<AppSettings>,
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

fn main() {
    tauri::Builder::default()
        .setup(|app| {
            let dir = app.path().app_data_dir()?;
            let current = Mutex::new(AppSettings::load(&dir));
            app.manage(Settings { dir, current });
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![get_settings, set_settings])
        .run(tauri::generate_context!())
        .expect("error while running Cue");
}
