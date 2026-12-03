// ToneX One NAM editor: the window, its commands and events. All pedal work happens in
// tonex-core's worker thread; commands queue jobs there and wait for the answer.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use base64::Engine;
use serde_json::{json, Value};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;
use tauri::{AppHandle, Emitter, Manager, State};
use tonex_core::library::{self, Library};
use tonex_core::pedal::{Job, Pedal, Sink, UsbConnector};

struct EventSink(AppHandle);

impl Sink for EventSink {
    fn state(&self, s: &Value) {
        let _ = self.0.emit("state", s);
    }
    fn meters(&self, m: &Value) {
        let _ = self.0.emit("meters", m);
    }
    fn spectrum(&self, f: &Value) {
        let _ = self.0.emit("spectrum", f);
    }
}

struct App {
    pedal: Pedal,
    lib: Arc<Library>,
}

async fn run(app: &App, job: Job, secs: u64) -> Result<Value, String> {
    let rx = app.pedal.submit(job);
    tauri::async_runtime::spawn_blocking(move || rx.recv_timeout(Duration::from_secs(secs)).map_err(|_| "the pedal did not answer in time".to_string())?)
        .await
        .map_err(|e| e.to_string())?
}

fn b64(data: &str) -> Result<Vec<u8>, String> {
    base64::engine::general_purpose::STANDARD.decode(data).map_err(|e| format!("file data: {e}"))
}

#[tauri::command]
fn get_state(app: State<'_, App>) -> Value {
    app.pedal.snapshot()
}
#[tauri::command]
async fn set_param(app: State<'_, App>, name: String, value: f64) -> Result<Value, String> {
    run(&app, Job::Param(name, value), 8).await
}
#[tauri::command]
async fn set_mode(app: State<'_, App>, mode: String) -> Result<Value, String> {
    run(&app, Job::Mode(mode), 10).await
}
#[tauri::command]
async fn set_bypass(app: State<'_, App>, on: bool) -> Result<Value, String> {
    run(&app, Job::Bypass(on), 8).await
}
#[tauri::command]
async fn set_mute(app: State<'_, App>, muted: bool) -> Result<Value, String> {
    run(&app, Job::Mute(muted), 8).await
}
#[tauri::command]
async fn set_output(app: State<'_, App>, db: f64) -> Result<Value, String> {
    run(&app, Job::Output(db), 5).await
}
#[tauri::command]
#[allow(clippy::too_many_arguments)]
async fn set_amp(app: State<'_, App>, slot: usize, input_db: Option<f64>, output_db: Option<f64>, bass_db: Option<f64>, treble_db: Option<f64>, native: Option<bool>) -> Result<Value, String> {
    run(&app, Job::Amp { slot, input_db, output_db, bass_db, treble_db, native: native.unwrap_or(false) }, 8).await
}
#[tauri::command]
async fn fx_reset(app: State<'_, App>) -> Result<Value, String> {
    run(&app, Job::FxReset, 10).await
}
#[tauri::command]
async fn save_settings(app: State<'_, App>) -> Result<Value, String> {
    run(&app, Job::SaveSettings, 20).await
}
#[tauri::command]
async fn save_to_pedal(app: State<'_, App>) -> Result<Value, String> {
    let kit = kit_dir().ok_or("the desk kit folder (with flash_install.py) was not found; see app/README.md")?;
    let python = find_python().ok_or("Python was not found (the pedal installer is a Python tool from the desk kit)")?;
    run(&app, Job::SaveToPedal { kit, python }, 900).await
}
#[tauri::command]
async fn load_slot(app: State<'_, App>, slot: usize, id: String) -> Result<Value, String> {
    run(&app, Job::LoadSlot { slot, id }, 300).await
}
#[tauri::command]
async fn remove_slot(app: State<'_, App>, slot: usize) -> Result<Value, String> {
    run(&app, Job::RemoveSlot(slot), 20).await
}
#[tauri::command]
async fn rename_capture(app: State<'_, App>, id: String, name: String) -> Result<Value, String> {
    run(&app, Job::Rename { id, name }, 60).await
}
#[tauri::command]
fn delete_capture(app: State<'_, App>, id: String) -> Result<(), String> {
    app.lib.remove(&id)
}
#[tauri::command]
async fn add_capture(app: State<'_, App>, filename: String, data: String) -> Result<Value, String> {
    let lib = app.lib.clone();
    let raw = b64(&data)?;
    tauri::async_runtime::spawn_blocking(move || lib.add(&raw, &filename)).await.map_err(|e| e.to_string())?
}
#[tauri::command]
async fn add_ir(app: State<'_, App>, filename: String, data: String) -> Result<Value, String> {
    let lib = app.lib.clone();
    let raw = b64(&data)?;
    tauri::async_runtime::spawn_blocking(move || lib.add_ir(&raw, &filename)).await.map_err(|e| e.to_string())?
}
#[tauri::command]
async fn ir_load(app: State<'_, App>, slot: usize, id: String) -> Result<Value, String> {
    run(&app, Job::IrLoad { slot, id }, 60).await
}
#[tauri::command]
async fn ir_remove(app: State<'_, App>, slot: usize) -> Result<Value, String> {
    run(&app, Job::IrRemove(slot), 20).await
}
#[tauri::command]
async fn ir_rename(app: State<'_, App>, id: String, name: String) -> Result<Value, String> {
    run(&app, Job::IrRename { id, name }, 60).await
}
#[tauri::command]
fn ir_delete(app: State<'_, App>, id: String) -> Result<(), String> {
    app.lib.remove_ir(&id)
}
#[tauri::command]
async fn ir_response(app: State<'_, App>, id: String, freqs: Vec<f64>) -> Result<Vec<Vec<f64>>, String> {
    let lib = app.lib.clone();
    tauri::async_runtime::spawn_blocking(move || lib.ir_response(&id, &freqs)).await.map_err(|e| e.to_string())?
}
#[tauri::command]
async fn back_to_tonex(app: State<'_, App>) -> Result<Value, String> {
    run(&app, Job::BackToTonex, 40).await
}
#[tauri::command]
async fn spectrum(app: State<'_, App>, on: bool) -> Result<Value, String> {
    run(&app, Job::Spectrum(on), 5).await
}
#[tauri::command]
async fn refresh(app: State<'_, App>) -> Result<Value, String> {
    run(&app, Job::Refresh, 5).await
}
#[tauri::command]
async fn calibrate_measure(app: State<'_, App>, seconds: f64) -> Result<Value, String> {
    run(&app, Job::CalibrateMeasure(seconds), 20).await
}
#[tauri::command]
async fn calibrate_apply(app: State<'_, App>, gain_db: i32) -> Result<Value, String> {
    run(&app, Job::CalibrateApply(gain_db), 15).await
}
#[tauri::command]
fn help_markdown() -> &'static str {
    include_str!("../../../docs/GESTURES.md")
}
#[tauri::command]
fn kit_info(app: State<'_, App>) -> Value {
    json!({
        "kit": kit_dir().map(|p| p.display().to_string()),
        "python": find_python().map(|p| p.display().to_string()),
        "library": app.lib.root.display().to_string(),
        "version": env!("CARGO_PKG_VERSION"),
    })
}
#[tauri::command]
fn reload_library(app: State<'_, App>) -> Value {
    app.lib.reload();
    app.pedal.snapshot()
}

/// The desk kit folder (flash_install.py and its files) used by Save amps to pedal
fn kit_dir() -> Option<PathBuf> {
    let mut c: Vec<PathBuf> = Vec::new();
    if let Some(k) = std::env::var_os("TONEX_KIT") {
        c.push(PathBuf::from(k));
    }
    if let Some(h) = std::env::var_os("USERPROFILE").or_else(|| std::env::var_os("HOME")) {
        c.push(PathBuf::from(h).join("tonex"));
    }
    c.into_iter().find(|d| d.join("flash_install.py").exists())
}

fn find_python() -> Option<PathBuf> {
    if let Some(p) = std::env::var_os("TONEX_PYTHON") {
        return Some(PathBuf::from(p));
    }
    if let Some(la) = std::env::var_os("LOCALAPPDATA") {
        let base = PathBuf::from(la).join("Programs").join("Python");
        if let Ok(rd) = std::fs::read_dir(&base) {
            let mut v: Vec<PathBuf> = rd.filter_map(|e| e.ok().map(|e| e.path().join("python.exe"))).filter(|p| p.exists()).collect();
            v.sort();
            if let Some(p) = v.pop() {
                return Some(p);
            }
        }
    }
    let names: &[&str] = if cfg!(windows) { &["python.exe", "python3.exe"] } else { &["python3", "python"] };
    let path = std::env::var_os("PATH")?;
    for dir in std::env::split_paths(&path) {
        for n in names {
            let p = dir.join(n);
            if p.exists() && !p.to_string_lossy().contains("WindowsApps") {
                return Some(p);
            }
        }
    }
    None
}

fn main() {
    tauri::Builder::default()
        .setup(|app| {
            let lib = Arc::new(Library::open(library::default_root()).map_err(|e| e.to_string())?);
            let sink = Arc::new(EventSink(app.handle().clone()));
            let pedal = Pedal::start(lib.clone(), Box::new(UsbConnector), sink);
            app.manage(App { pedal, lib });
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_state, set_param, set_mode, set_bypass, set_mute, set_output, set_amp, fx_reset, save_settings, save_to_pedal,
            load_slot, remove_slot, rename_capture, delete_capture, add_capture, add_ir, ir_load, ir_remove, ir_rename, ir_delete,
            ir_response, back_to_tonex, spectrum, refresh, calibrate_measure, calibrate_apply, help_markdown, kit_info, reload_library
        ])
        .run(tauri::generate_context!())
        .expect("error while running the app");
}
