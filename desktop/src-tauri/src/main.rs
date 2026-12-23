//! SkellyClicker desktop app (docs/rewrite/components/11 §Packaging).
//!
//! The shell owns the frozen Python backend (bundled as the `backend/` resource) through the
//! SDK's `BackendProcess`: it starts it, waits for its ready line (a loopback URL on a free
//! port) and then shows the backend's own page in the window. So the page, its API and its
//! WebSocket share one origin, exactly as in a browser with `skellyclicker serve`. On exit the
//! backend is asked to shut down (and killed if it doesn't).
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use freemocap_desktop::BackendProcess;
use std::{sync::Mutex, thread, time::Duration, time::Instant};
use tauri::{Manager, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

/// First launches can be slow: the OS scans the new executables (macOS Gatekeeper, Windows
/// Defender) before the backend's imports even start.
const STARTUP_TIMEOUT: Duration = Duration::from_secs(180);

struct Backend(Mutex<Option<BackendProcess>>);

fn backend_executable(app: &tauri::AppHandle) -> tauri::Result<std::path::PathBuf> {
    let name = if cfg!(windows) {
        "skellyclicker-backend.exe"
    } else {
        "skellyclicker-backend"
    };
    Ok(app.path().resource_dir()?.join("backend").join(name))
}

fn log_hint() -> String {
    let home = std::env::var_os("SKELLYCLICKER_HOME")
        .map(std::path::PathBuf::from)
        .or_else(|| {
            std::env::var_os(if cfg!(windows) { "USERPROFILE" } else { "HOME" })
                .map(|h| std::path::PathBuf::from(h).join(".skellyclicker"))
        });
    match home {
        Some(home) => format!("The log is in {}", home.join("logs").join("desktop.log").display()),
        None => String::new(),
    }
}

/// Replace the startup page's text (the window shows `startup/index.html` until then).
fn show_message(window: &WebviewWindow, message: &str) {
    // Rust's Debug escaping of a string is a valid JavaScript string literal.
    let _ = window.eval(&format!(
        "document.body.style.whiteSpace='pre-wrap'; document.body.innerText = {message:?};"
    ));
}

fn start_backend(app: tauri::AppHandle, window: WebviewWindow) {
    thread::spawn(move || {
        let started = Instant::now();
        let result = backend_executable(&app)
            .map_err(|e| e.to_string())
            .and_then(|exe| {
                BackendProcess::spawn(&exe, &[], STARTUP_TIMEOUT)
                    .map_err(|e| format!("{}: {e}", exe.display()))
            });
        match result {
            Ok(backend) => {
                let url = backend.base_url().to_owned();
                eprintln!("Backend ready at {url} in {:.1}s", started.elapsed().as_secs_f32());
                *app.state::<Backend>().0.lock().unwrap() = Some(backend);
                match Url::parse(&url) {
                    Ok(parsed) => {
                        if let Err(e) = window.navigate(parsed) {
                            show_message(&window, &format!("Couldn't open {url}: {e}"));
                        }
                    }
                    Err(e) => show_message(&window, &format!("The backend gave a bad address ({url}): {e}")),
                }
            }
            Err(error) => {
                eprintln!("Backend failed to start: {error}");
                show_message(
                    &window,
                    &format!(
                        "SkellyClicker couldn't start its backend after {:.0}s.\n\n{error}\n\n{}",
                        started.elapsed().as_secs_f32(),
                        log_hint()
                    ),
                );
            }
        }
    });
}

fn main() {
    // WebKitGTK's DMA-BUF renderer fails on many NVIDIA setups ("Failed to create GBM buffer:
    // Permission denied") and the window stays blank while the page runs. The fallback renderer
    // works everywhere. Must be set before GTK starts; a user's own value wins.
    #[cfg(target_os = "linux")]
    if std::env::var_os("WEBKIT_DISABLE_DMABUF_RENDERER").is_none() {
        std::env::set_var("WEBKIT_DISABLE_DMABUF_RENDERER", "1");
    }

    let app = tauri::Builder::default()
        // Native file dialogs for the page (the frontend's PathPicker in desktop mode).
        .plugin(tauri_plugin_dialog::init())
        .manage(Backend(Mutex::new(None)))
        .setup(|app| {
            let window = WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                .title("SkellyClicker")
                .inner_size(1440.0, 960.0)
                .min_inner_size(900.0, 600.0)
                .build()?;
            start_backend(app.handle().clone(), window);
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("Unable to start the SkellyClicker desktop app");
    app.run(|handle, event| {
        if let tauri::RunEvent::Exit = event {
            if let Some(mut backend) = handle.state::<Backend>().0.lock().ok().and_then(|mut b| b.take()) {
                if let Err(error) = backend.shutdown() {
                    eprintln!("Backend shutdown failed: {error}");
                }
            }
        }
    });
}
