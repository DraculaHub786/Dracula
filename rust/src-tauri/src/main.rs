// Prevents an extra console window on Windows in release builds.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::sync::{Arc, Mutex};

use tauri::{Manager, RunEvent, WebviewUrl, WebviewWindowBuilder};

fn main() {
    if std::env::args().any(|a| a == "--doctor") {
        let report = dracula_server::run_doctor(None);
        println!("{}", serde_json::to_string_pretty(&report).unwrap());
        return;
    }

    if std::env::args().any(|a| a == "--headless") {
        let port: u16 = std::env::var("DRACULA_PORT")
            .ok()
            .and_then(|s| s.parse().ok())
            .unwrap_or(dracula_server::DEFAULT_PORT);
        if let Err(err) = dracula_server::run_blocking(port) {
            eprintln!("dracula-desktop --headless error: {err}");
            std::process::exit(1);
        }
        return;
    }

    let handle_slot: Arc<Mutex<Option<dracula_server::ServerHandle>>> =
        Arc::new(Mutex::new(None));
    let handle_for_exit = handle_slot.clone();

    let app = tauri::Builder::default()
        .setup(move |app| {
            let app_handle_summon = app.handle().clone();
            let app_handle_win = app.handle().clone();
            let server = dracula_server::spawn_server(
                dracula_server::DEFAULT_PORT,
                None,
                Some(Arc::new(move || {
                    if let Some(win) = app_handle_summon.get_webview_window("main") {
                        let _ = win.show();
                        let _ = win.unminimize();
                        let _ = win.set_focus();
                    }
                })),
                Some(Arc::new(move |action: &str| {
                    if let Some(win) = app_handle_win.get_webview_window("main") {
                        match action {
                            "minimize" => {
                                let _ = win.minimize();
                            }
                            "toggle_maximize" => {
                                let maximized = win.is_maximized().unwrap_or(false);
                                if maximized {
                                    let _ = win.unmaximize();
                                } else {
                                    let _ = win.maximize();
                                }
                            }
                            "close" => {
                                let _ = win.close();
                            }
                            _ => {}
                        }
                    }
                })),
            )
            .map_err(|e| std::io::Error::new(std::io::ErrorKind::Other, e))?;

            let url: tauri::Url = server
                .url
                .parse()
                .map_err(|e| std::io::Error::new(std::io::ErrorKind::Other, format!("{e}")))?;

            WebviewWindowBuilder::new(app, "main", WebviewUrl::External(url))
                .title("Dracula")
                .inner_size(1280.0, 800.0)
                .min_inner_size(900.0, 620.0)
                .resizable(true)
                .build()?;

            *handle_slot.lock().unwrap_or_else(|e| e.into_inner()) = Some(server);
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building Dracula Tauri desktop app");

    app.run(move |app_handle, event| match event {
        RunEvent::WindowEvent {
            event: tauri::WindowEvent::CloseRequested { .. },
            ..
        } => {
            if let Some(srv) = handle_for_exit
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .take()
            {
                srv.shutdown();
            }
            app_handle.exit(0);
        }
        RunEvent::Exit => {
            if let Some(srv) = handle_for_exit
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .take()
            {
                srv.shutdown();
            }
        }
        _ => {}
    });
}
