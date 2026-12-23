//! The Python engine: started with a random token, found through its handshake line, watched while
//! the app runs and stopped with it. Requests from the interface reach it through the `engine://`
//! scheme (`proxy`), so the token never leaves this process and the webview needs no CORS.

use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::Arc;
use std::time::Duration;

use base64::Engine as _;
use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter, Manager};
use tokio::io::{AsyncBufReadExt, BufReader};
use tokio::process::{Child, Command};
use tokio::sync::Mutex;

const HANDSHAKE_PREFIX: &str = "COMIC_ENGINE_HANDSHAKE ";
const HANDSHAKE_TIMEOUT: Duration = Duration::from_secs(60);
const READY_TIMEOUT: Duration = Duration::from_secs(120);
/// Restarts after an unexpected exit before giving up (a crash loop needs the user).
const MAX_RESTARTS: u32 = 3;

#[derive(Clone, Debug, Serialize, PartialEq)]
#[serde(tag = "state", rename_all = "camelCase")]
pub enum EngineStatus {
    Starting,
    Ready { port: u16, version: String },
    Failed { message: String },
}

#[derive(Deserialize)]
struct Handshake {
    event: String,
    port: u16,
}

#[derive(Deserialize)]
struct Health {
    status: String,
    version: String,
}

struct Running {
    child: Child,
    port: u16,
}

pub struct EngineManager {
    token: String,
    client: reqwest::Client,
    running: Mutex<Option<Running>>,
    status: std::sync::Mutex<EngineStatus>,
    restarts: std::sync::Mutex<u32>,
    /// Environment from the settings and the secrets (API keys), handed to the engine at launch.
    environment: std::sync::Mutex<Vec<(String, String)>>,
}

fn random_token() -> String {
    let mut bytes = [0u8; 32];
    getrandom::fill(&mut bytes).expect("system random source");
    base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(bytes)
}

/// The engine's directory and interpreter, and whether it is the installed one:
/// `KUTOON_ENGINE_DIR` (a development engine), the runtime the installer carries (the app's
/// `engine/` resource, built by desktop/scripts/bundle_engine.py), else `engine/` next to this
/// source tree (development).
fn locate(app: &AppHandle) -> Result<(PathBuf, PathBuf, bool), String> {
    let venv = |dir: &Path| {
        if cfg!(windows) {
            dir.join(".venv").join("Scripts").join("python.exe")
        } else {
            dir.join(".venv").join("bin").join("python")
        }
    };
    if let Ok(dir) = std::env::var("KUTOON_ENGINE_DIR") {
        let dir = PathBuf::from(dir);
        let python = venv(&dir);
        if python.is_file() {
            return Ok((dir, python, false));
        }
    }
    if let Ok(resources) = app.path().resource_dir() {
        let dir = resources.join("engine");
        let python = if cfg!(windows) {
            dir.join("python").join("python.exe")
        } else {
            dir.join("python").join("bin").join("python3")
        };
        if python.is_file() {
            return Ok((dir, python, true));
        }
    }
    let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../engine");
    let python = venv(&dir);
    if python.is_file() {
        return Ok((dir, python, false));
    }
    Err("未找到引擎。安装版请重新安装；开发时请在 engine/ 目录运行 uv sync".into())
}

impl EngineManager {
    pub fn new() -> Self {
        Self {
            token: random_token(),
            client: reqwest::Client::builder().no_proxy().build().expect("http client"),
            running: Mutex::new(None),
            status: std::sync::Mutex::new(EngineStatus::Starting),
            restarts: std::sync::Mutex::new(0),
            environment: std::sync::Mutex::new(Vec::new()),
        }
    }

    pub fn status(&self) -> EngineStatus {
        self.status.lock().unwrap().clone()
    }

    pub fn set_environment(&self, env: Vec<(String, String)>) {
        *self.environment.lock().unwrap() = env;
    }

    fn set_status(&self, app: &AppHandle, status: EngineStatus) {
        *self.status.lock().unwrap() = status.clone();
        let _ = app.emit("engine-status", status);
    }

    /// Starts the engine (stopping a running one first) and waits until it is ready.
    pub async fn start(self: &Arc<Self>, app: &AppHandle) {
        self.stop().await;
        self.set_status(app, EngineStatus::Starting);
        match self.launch(app).await {
            Ok((port, version)) => {
                *self.restarts.lock().unwrap() = 0;
                self.set_status(app, EngineStatus::Ready { port, version });
            }
            Err(message) => {
                log::error!("engine failed to start: {message}");
                self.stop().await;
                self.set_status(app, EngineStatus::Failed { message });
            }
        }
    }

    async fn launch(self: &Arc<Self>, app: &AppHandle) -> Result<(u16, String), String> {
        let (dir, python, installed) = locate(app)?;
        let mut command = Command::new(&python);
        if installed {
            // The installed folder may be read-only (Program Files, the .app): compiled at build time.
            command.env("PYTHONDONTWRITEBYTECODE", "1").env("PYTHONNOUSERSITE", "1");
        }
        command
            .args(["-m", "kutoon_engine", "--parent-pid", &std::process::id().to_string()])
            .current_dir(&dir)
            .env("COMIC_ENGINE_TOKEN", &self.token)
            .env("PYTHONUNBUFFERED", "1")
            .env("PYTHONUTF8", "1")
            .env_remove("PYTHONHOME")
            .env_remove("PYTHONPATH")
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .kill_on_drop(true);
        for (key, value) in self.environment.lock().unwrap().iter() {
            command.env(key, value);
        }
        #[cfg(windows)]
        {
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            command.creation_flags(CREATE_NO_WINDOW);
        }
        let mut child = command.spawn().map_err(|e| format!("无法启动引擎：{e}"))?;
        let stdout = child.stdout.take().ok_or("引擎没有输出")?;
        let stderr = child.stderr.take().ok_or("引擎没有输出")?;
        let log_path = app.path().app_log_dir().ok().map(|d| d.join("engine.log"));
        let (port_tx, port_rx) = tokio::sync::oneshot::channel::<u16>();
        tokio::spawn(pump(stdout, log_path.clone(), Some(port_tx)));
        tokio::spawn(pump(stderr, log_path, None));

        let port = tokio::time::timeout(HANDSHAKE_TIMEOUT, port_rx)
            .await
            .map_err(|_| "引擎启动超时（没有收到握手）".to_string())?
            .map_err(|_| "引擎启动后立即退出，详见日志".to_string())?;
        *self.running.lock().await = Some(Running { child, port });

        let deadline = tokio::time::Instant::now() + READY_TIMEOUT;
        loop {
            if let Ok(health) = self.health(port).await {
                if health.status == "ready" {
                    self.watch(app.clone());
                    return Ok((port, health.version));
                }
            }
            if tokio::time::Instant::now() >= deadline {
                return Err("引擎没有按时就绪".into());
            }
            tokio::time::sleep(Duration::from_millis(200)).await;
        }
    }

    async fn health(&self, port: u16) -> Result<Health, reqwest::Error> {
        self.client
            .get(format!("http://127.0.0.1:{port}/health"))
            .bearer_auth(&self.token)
            .timeout(Duration::from_secs(5))
            .send()
            .await?
            .json::<Health>()
            .await
    }

    /// Restarts the engine when it exits on its own (a crash), a few times at most.
    fn watch(self: &Arc<Self>, app: AppHandle) {
        let this = Arc::clone(self);
        tokio::spawn(async move {
            loop {
                tokio::time::sleep(Duration::from_secs(1)).await;
                let mut guard = this.running.lock().await;
                let Some(running) = guard.as_mut() else { return };  // stopped on purpose
                match running.child.try_wait() {
                    Ok(None) => continue,
                    Ok(Some(code)) => {
                        *guard = None;
                        drop(guard);
                        let attempt = {
                            let mut n = this.restarts.lock().unwrap();
                            *n += 1;
                            *n
                        };
                        log::warn!("engine exited ({code}); restart {attempt}");
                        if attempt > MAX_RESTARTS {
                            this.set_status(&app, EngineStatus::Failed { message: format!("引擎反复退出（{code}），请查看日志") });
                        } else {
                            this.start(&app).await;
                        }
                        return;
                    }
                    Err(_) => return,
                }
            }
        });
    }

    pub async fn stop(&self) {
        if let Some(mut running) = self.running.lock().await.take() {
            let _ = running.child.start_kill();
            let _ = tokio::time::timeout(Duration::from_secs(5), running.child.wait()).await;
        }
    }

    /// Forwards one interface request to the engine (`engine://localhost/<path>`).
    pub async fn proxy(&self, request: tauri::http::Request<Vec<u8>>) -> tauri::http::Response<Vec<u8>> {
        // On Windows the scheme is http://engine.localhost, another origin than the page: WebView2
        // sends a CORS preflight before every JSON POST. Answered here (the engine has no CORS and
        // would refuse it with 405, failing every request); macOS's engine:// never preflights.
        if request.method() == tauri::http::Method::OPTIONS {
            return tauri::http::Response::builder()
                .status(204)
                .header("access-control-allow-origin", "*")
                .header("access-control-allow-methods", "GET, POST, OPTIONS")
                .header("access-control-allow-headers", "content-type")
                .header("access-control-max-age", "86400")
                .body(Vec::new())
                .unwrap();
        }
        let port = match self.running.lock().await.as_ref() {
            Some(r) => r.port,
            None => return error_response(503, "引擎没有运行"),
        };
        let uri = request.uri();
        let path_and_query = uri.path_and_query().map(|p| p.as_str()).unwrap_or("/");
        let url = format!("http://127.0.0.1:{port}{path_and_query}");
        let method = reqwest::Method::from_bytes(request.method().as_str().as_bytes()).unwrap_or(reqwest::Method::GET);
        let mut outgoing = self.client.request(method, url).bearer_auth(&self.token).timeout(Duration::from_secs(600));
        if let Some(kind) = request.headers().get("content-type") {
            outgoing = outgoing.header("content-type", kind.as_bytes());
        }
        let body = request.into_body();
        if !body.is_empty() {
            outgoing = outgoing.body(body);
        }
        match outgoing.send().await {
            Ok(response) => {
                let status = response.status().as_u16();
                let kind = response
                    .headers()
                    .get("content-type")
                    .and_then(|v| v.to_str().ok())
                    .unwrap_or("application/octet-stream")
                    .to_string();
                let bytes = response.bytes().await.map(|b| b.to_vec()).unwrap_or_default();
                tauri::http::Response::builder()
                    .status(status)
                    .header("content-type", kind)
                    .header("access-control-allow-origin", "*")
                    .body(bytes)
                    .unwrap()
            }
            Err(e) => error_response(502, &format!("引擎请求失败：{e}")),
        }
    }
}

fn error_response(status: u16, message: &str) -> tauri::http::Response<Vec<u8>> {
    let body = serde_json::json!({ "error": { "code": "unavailable", "message": message, "retryable": true } });
    tauri::http::Response::builder()
        .status(status)
        .header("content-type", "application/json")
        .header("access-control-allow-origin", "*")
        .body(body.to_string().into_bytes())
        .unwrap()
}

/// Reads one of the engine's output streams line by line into the log file, forwarding the
/// port of the first handshake line (stdout only).
async fn pump<R: tokio::io::AsyncRead + Unpin + Send + 'static>(
    stream: R,
    log_path: Option<PathBuf>,
    mut handshake: Option<tokio::sync::oneshot::Sender<u16>>,
) {
    use tokio::io::AsyncWriteExt;
    let mut log = match log_path {
        Some(path) => {
            if let Some(dir) = path.parent() {
                let _ = tokio::fs::create_dir_all(dir).await;
            }
            tokio::fs::OpenOptions::new().create(true).append(true).open(path).await.ok()
        }
        None => None,
    };
    let mut lines = BufReader::new(stream).lines();
    while let Ok(Some(line)) = lines.next_line().await {
        if let Some(json) = line.strip_prefix(HANDSHAKE_PREFIX) {
            if let (Some(tx), Ok(h)) = (handshake.as_ref(), serde_json::from_str::<Handshake>(json)) {
                if h.event == "listening" && h.port > 0 {
                    let _ = tx;
                    if let Some(tx) = handshake.take() {
                        let _ = tx.send(h.port);
                    }
                }
            }
        }
        if let Some(file) = log.as_mut() {
            let _ = file.write_all(format!("{line}\n").as_bytes()).await;
        }
    }
}
