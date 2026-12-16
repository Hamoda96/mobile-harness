#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde::{Deserialize, Serialize};
use std::{
    env,
    io::{BufRead, BufReader, Read},
    process::{Child, Command, Stdio},
    sync::{mpsc, Arc, Mutex},
    thread,
    time::{Duration, Instant},
};
use tauri::{Manager, RunEvent};

#[derive(Clone, Serialize, Deserialize)]
struct Session {
    url: String,
    token: String,
}

impl Session {
    fn valid(&self) -> bool {
        self.url
            .strip_prefix("http://127.0.0.1:")
            .and_then(|s| s.parse::<u16>().ok())
            .is_some_and(|p| p > 0)
            && self.token.len() == 43
            && self
                .token
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
    }
}

struct Backend {
    child: Child,
    session: Option<Session>,
}

impl Drop for Backend {
    fn drop(&mut self) {
        // Closing the private pipe lets Python stop its own process groups first.
        drop(self.child.stdin.take());
        let end = Instant::now() + Duration::from_secs(15);
        while Instant::now() < end {
            if let Ok(Some(_)) = self.child.try_wait() {
                return;
            }
            thread::sleep(Duration::from_millis(50));
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn start() -> Result<Backend, String> {
    let mut cmd = Command::new("mobile-harness");
    // GUI sessions often lack the shell's pipx / uv and Homebrew paths.
    let mut paths: Vec<_> = env::split_paths(&env::var_os("PATH").unwrap_or_default())
        .filter(|p| p.is_absolute())
        .collect();
    if let Some(home) = env::home_dir() {
        paths.push(home.join(".local/bin"));
        paths.push(home.join(".cargo/bin"));
        cmd.current_dir(home);
    }
    #[cfg(unix)]
    paths.extend(["/opt/homebrew/bin".into(), "/usr/local/bin".into()]);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08000000);
    }
    let child = cmd
        .args(["ui", "--serve", "--port", "0"])
        .env("PATH", env::join_paths(paths).map_err(|_| "Invalid PATH")?)
        .env("MOBILE_HARNESS_UI_DESKTOP", "1")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| "The mobile-harness command was not found.")?;
    let mut backend = Backend {
        child,
        session: None,
    };
    let stdout = backend
        .child
        .stdout
        .take()
        .ok_or("Startup pipe unavailable")?;
    let (tx, rx) = mpsc::channel();
    thread::spawn(move || {
        let mut line = String::new();
        let mut reader = BufReader::new(stdout);
        let _ = reader.by_ref().take(4096).read_line(&mut line);
        let _ = tx.send(
            serde_json::from_str::<Session>(&line)
                .ok()
                .filter(Session::valid),
        );
        let _ = std::io::copy(&mut reader, &mut std::io::sink());
    });
    let session = rx
        .recv_timeout(Duration::from_secs(15))
        .ok()
        .flatten()
        .ok_or("Could not start the local office. Check your mobile-harness version.")?;
    backend.session = Some(session);
    Ok(backend)
}

type Service = Arc<Mutex<Option<Backend>>>;

#[tauri::command]
async fn backend(
    window: tauri::WebviewWindow,
    service: tauri::State<'_, Service>,
) -> Result<Session, String> {
    let url = window.url().map_err(|_| "Window unavailable")?;
    if window.label() != "main"
        || !matches!(
            (url.scheme(), url.host_str()),
            ("tauri", Some("localhost")) | ("http", Some("tauri.localhost"))
        )
    {
        return Err("Local window required".into());
    }
    let service = Arc::clone(service.inner());
    tauri::async_runtime::spawn_blocking(move || {
        let mut slot = service.lock().map_err(|_| "Service unavailable")?;
        if let Some(process) = slot.as_mut() {
            if let Ok(None) = process.child.try_wait() {
                return process
                    .session
                    .clone()
                    .ok_or_else(|| "Starting".to_string());
            }
        }
        let process = start()?;
        let session = process.session.clone().ok_or("Missing session")?;
        *slot = Some(process);
        Ok(session)
    })
    .await
    .map_err(|_| "Startup interrupted")?
}

fn main() {
    tauri::Builder::default()
        .manage(Service::default())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_notification::init())
        .invoke_handler(tauri::generate_handler![backend])
        .build(tauri::generate_context!())
        .expect("Could not initialize Mobile Harness")
        .run(|app, event| {
            if matches!(
                event,
                RunEvent::Exit
                    | RunEvent::WindowEvent {
                        event: tauri::WindowEvent::Destroyed,
                        ..
                    }
            ) {
                if let Ok(mut slot) = app.state::<Service>().lock() {
                    drop(slot.take());
                }
            }
        });
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_loopback_handshakes() {
        for (url, ok) in [
            ("http://127.0.0.1:4567", true),
            ("http://127.0.0.1:0", false),
            ("http://127.0.0.1:80@example.org", false),
            ("https://localhost:42", false),
        ] {
            assert_eq!(
                Session {
                    url: url.into(),
                    token: "a".repeat(43)
                }
                .valid(),
                ok
            );
        }
    }
}
