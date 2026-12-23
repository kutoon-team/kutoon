//! Kutoon desktop shell (M5 P3): starts and watches the engine, forwards the interface's requests
//! to it, keeps the settings and the API keys.

mod engine;
mod settings;

use std::collections::HashMap;
use std::sync::Arc;

use engine::{EngineManager, EngineStatus};
use settings::Settings;
use tauri::{AppHandle, Manager, State};

type Engine = Arc<EngineManager>;

#[tauri::command]
fn engine_status(engine: State<'_, Engine>) -> EngineStatus {
    engine.status()
}

#[tauri::command]
async fn engine_restart(app: AppHandle, engine: State<'_, Engine>) -> Result<(), String> {
    let engine = Arc::clone(&engine);
    engine.set_environment(settings::environment(&settings::load(&app)));
    engine.start(&app).await;
    Ok(())
}

#[tauri::command]
fn settings_get(app: AppHandle) -> Settings {
    settings::load(&app)
}

/// Saves the settings; the engine restarts only when its environment changes (interface-only
/// settings such as the appearance or the recent works do not touch it).
#[tauri::command]
async fn settings_set(app: AppHandle, engine: State<'_, Engine>, value: Settings) -> Result<(), String> {
    let before = settings::environment(&settings::load(&app));
    settings::save(&app, &value)?;
    let after = settings::environment(&value);
    if after != before {
        let engine = Arc::clone(&engine);
        engine.set_environment(after);
        engine.start(&app).await;
    }
    Ok(())
}

/// Which API keys are set (never their values).
#[tauri::command]
fn secrets_status() -> HashMap<String, bool> {
    settings::SECRETS.iter().map(|(name, _)| ((*name).to_string(), settings::secret(name).is_some())).collect()
}

/// Stores (or, with an empty value, removes) an API key; the engine restarts to use it.
#[tauri::command]
async fn secret_set(app: AppHandle, engine: State<'_, Engine>, name: String, value: String) -> Result<(), String> {
    settings::set_secret(&name, &value)?;
    let engine = Arc::clone(&engine);
    engine.set_environment(settings::environment(&settings::load(&app)));
    engine.start(&app).await;
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let engine: Engine = Arc::new(EngineManager::new());
    let for_protocol = Arc::clone(&engine);
    tauri::Builder::default()
        // Opened again while running: the open window comes forward (a second instance would
        // share the same WebView2 data folder and abort on Windows).
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.unminimize();
                let _ = window.show();
                let _ = window.set_focus();
            }
        }))
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_dialog::init())
        .manage(Arc::clone(&engine))
        .register_asynchronous_uri_scheme_protocol("engine", move |_ctx, request, responder| {
            let engine = Arc::clone(&for_protocol);
            tauri::async_runtime::spawn(async move {
                responder.respond(engine.proxy(request).await);
            });
        })
        .setup(|app| {
            let handle = app.handle().clone();
            settings::init(&handle);
            let engine: Engine = Arc::clone(&app.state::<Engine>());
            engine.set_environment(settings::environment(&settings::load(&handle)));
            tauri::async_runtime::spawn(async move { engine.start(&handle).await });
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            engine_status,
            engine_restart,
            settings_get,
            settings_set,
            secrets_status,
            secret_set
        ])
        .build(tauri::generate_context!())
        .expect("error while building the app")
        .run(|app, event| {
            if let tauri::RunEvent::Exit = event {
                let engine: Engine = Arc::clone(&app.state::<Engine>());
                tauri::async_runtime::block_on(engine.stop());
            }
        });
}
