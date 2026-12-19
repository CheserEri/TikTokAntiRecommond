use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::{BufRead, BufReader};
use std::net::TcpStream;
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};
use tauri::{AppHandle, Emitter};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x08000000;

fn repo_root() -> PathBuf {
    if let Ok(root) = std::env::var("QINGLANG_ROOT") {
        if !root.trim().is_empty() {
            return PathBuf::from(root);
        }
    }
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .map(|path| path.to_path_buf())
        .unwrap_or_default()
        .parent()
        .map(|path| path.to_path_buf())
        .unwrap_or_default()
}

fn python_command() -> String {
    std::env::var("QINGLANG_PYTHON").unwrap_or_else(|_| "python".to_string())
}

fn bundled_cli() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    let dir = exe.parent()?;
    for name in ["qinglang-cli.exe", "qinglang-cli-x86_64-pc-windows-msvc.exe"] {
        let path = dir.join(name);
        if path.is_file() {
            return Some(path);
        }
    }
    None
}

fn qinglang_command(args: &[String]) -> Command {
    if let Some(cli) = bundled_cli() {
        let mut cmd = Command::new(cli);
        cmd.args(args);
        cmd.env("PYTHONIOENCODING", "utf-8");
        cmd.env("QINGLANG_FORCE_UTF8", "1");
        #[cfg(windows)]
        cmd.creation_flags(CREATE_NO_WINDOW);
        return cmd;
    }
    let root = repo_root();
    let pythonpath = root.join("src");
    let mut cmd = Command::new(python_command());
    cmd.args(["-m", "qinglang"]);
    cmd.args(args);
    cmd.env("PYTHONPATH", &pythonpath);
    cmd.env("PYTHONIOENCODING", "utf-8");
    cmd.env("QINGLANG_FORCE_UTF8", "1");
    cmd.current_dir(&root);
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
    cmd
}

static RESULT_CACHE: OnceLock<Mutex<HashMap<String, (Instant, Value)>>> = OnceLock::new();

fn cache_store() -> &'static Mutex<HashMap<String, (Instant, Value)>> {
    RESULT_CACHE.get_or_init(|| Mutex::new(HashMap::new()))
}

fn clear_cache() {
    if let Ok(mut guard) = cache_store().lock() {
        guard.clear();
    }
}

fn cached_qinglang(key: &str, ttl_secs: u64, args: &[String]) -> Result<Value, String> {
    if let Ok(guard) = cache_store().lock() {
        if let Some((at, value)) = guard.get(key) {
            if at.elapsed() < Duration::from_secs(ttl_secs) {
                return Ok(value.clone());
            }
        }
    }
    let value = run_qinglang(args)?;
    if let Ok(mut guard) = cache_store().lock() {
        guard.insert(key.to_string(), (Instant::now(), value.clone()));
    }
    Ok(value)
}

fn read_config_file() -> Value {
    let path = qinglang_home().join("config.json");
    std::fs::read_to_string(path)
        .ok()
        .and_then(|text| serde_json::from_str::<Value>(&text).ok())
        .unwrap_or_else(|| json!({}))
}

fn get_prefs_direct() -> Value {
    let raw = read_config_file();
    let positive = raw
        .get("positive_tags")
        .cloned()
        .unwrap_or_else(|| json!(["健康科普", "生活技巧", "文化艺术", "社会知识"]));
    let negative = raw
        .get("negative_tags")
        .cloned()
        .unwrap_or_else(|| {
            json!([
                "虚假健康信息",
                "焦虑营销",
                "商业诱导",
                "金融风险",
                "低质内容",
                "情绪操纵"
            ])
        });
    json!({
        "positive_tags": positive,
        "negative_tags": negative,
        "blocked_tags": raw.get("blocked_tags").cloned().unwrap_or_else(|| json!([])),
        "min_confidence": raw.get("min_confidence").and_then(Value::as_f64).unwrap_or(0.6),
    })
}

fn get_ai_status_direct() -> Value {
    let raw = read_config_file();
    let text = |key: &str| {
        raw.get(key)
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string()
    };
    let api_key = text("ai_api_key");
    json!({
        "ai_base_url": text("ai_base_url"),
        "ai_model": text("ai_model"),
        "ai_api_key_configured": !api_key.trim().is_empty(),
        "ai_timeout": raw.get("ai_timeout").and_then(Value::as_f64).unwrap_or(60.0),
        "ai_max_retries": raw.get("ai_max_retries").and_then(Value::as_u64).unwrap_or(2),
        "ai_retry_delay": raw.get("ai_retry_delay").and_then(Value::as_f64).unwrap_or(1.0),
        "min_confidence": raw.get("min_confidence").and_then(Value::as_f64).unwrap_or(0.6),
    })
}

fn run_qinglang(args: &[String]) -> Result<Value, String> {
    let output = qinglang_command(args)
        .output()
        .map_err(|err| format!("启动识别程序失败：{err}"))?;

    let stdout = String::from_utf8_lossy(&output.stdout).to_string();
    let stderr = String::from_utf8_lossy(&output.stderr).to_string();
    if !output.status.success() {
        let detail = if stderr.trim().is_empty() { stdout } else { stderr };
        return Err(format!("命令执行失败：{}", detail.trim()));
    }
    serde_json::from_str::<Value>(&stdout).map_err(|err| {
        let preview: String = stdout.chars().take(500).collect();
        format!("解析 JSON 失败：{err}；原始输出：{preview}")
    })
}

fn run_qinglang_streaming(args: &[String], app: &AppHandle) -> Result<Value, String> {
    let mut cmd = qinglang_command(args);
    let mut child = cmd
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|err| format!("启动识别程序失败：{err}"))?;

    let stderr = child.stderr.take().ok_or_else(|| "无法读取进程输出".to_string())?;
    let app_handle = app.clone();
    let stderr_thread = std::thread::spawn(move || {
        let reader = BufReader::new(stderr);
        let mut tail: Vec<String> = Vec::new();
        for line in reader.lines().map_while(Result::ok) {
            if let Some(payload) = line.strip_prefix("@@PROGRESS@@ ") {
                if let Ok(value) = serde_json::from_str::<Value>(payload) {
                    let _ = app_handle.emit("auto-progress", value);
                }
            } else if !line.trim().is_empty() {
                tail.push(line);
                if tail.len() > 30 {
                    tail.remove(0);
                }
            }
        }
        tail
    });

    let output = child
        .wait_with_output()
        .map_err(|err| format!("执行失败：{err}"))?;
    let stderr_tail = stderr_thread.join().unwrap_or_default();
    let stdout = String::from_utf8_lossy(&output.stdout).to_string();
    if !output.status.success() {
        let detail = if stderr_tail.is_empty() {
            stdout.trim().to_string()
        } else {
            stderr_tail.join("\n")
        };
        return Err(format!("命令执行失败：{detail}"));
    }
    serde_json::from_str::<Value>(&stdout).map_err(|err| {
        let preview: String = stdout.chars().take(500).collect();
        format!("解析 JSON 失败：{err}；原始输出：{preview}")
    })
}

fn run_qinglang_text(args: &[String]) -> Result<String, String> {
    let output = qinglang_command(args)
        .output()
        .map_err(|err| format!("启动识别程序失败：{err}"))?;
    let stdout = String::from_utf8_lossy(&output.stdout).to_string();
    let stderr = String::from_utf8_lossy(&output.stderr).to_string();
    if !output.status.success() {
        let detail = if stderr.trim().is_empty() { stdout } else { stderr };
        return Err(detail.trim().to_string());
    }
    Ok(stdout.trim().to_string())
}

fn qinglang_home() -> PathBuf {
    if let Ok(home) = std::env::var("QINGLANG_HOME") {
        if !home.trim().is_empty() {
            return PathBuf::from(home);
        }
    }
    let base = std::env::var("USERPROFILE")
        .or_else(|_| std::env::var("HOME"))
        .unwrap_or_default();
    PathBuf::from(base).join(".qinglang")
}

fn text_arg(value: impl Into<String>) -> String {
    value.into()
}

#[tauri::command]
fn get_setup_status() -> Value {
    let profile = qinglang_home().join("douyin-profile");
    let browser_running = TcpStream::connect_timeout(
        &"127.0.0.1:9222".parse().expect("valid socket address"),
        Duration::from_millis(350),
    )
    .is_ok();
    let python_ok = bundled_cli().is_some()
        || Command::new(python_command())
            .arg("--version")
            .output()
            .map(|out| out.status.success())
            .unwrap_or(false);
    json!({
        "browser_running": browser_running,
        "profile_exists": profile.exists(),
        "python_ok": python_ok,
        "profile_path": profile.to_string_lossy(),
    })
}

#[tauri::command]
async fn launch_login() -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(|| {
        run_qinglang_text(&[text_arg("login")])
    })
    .await
    .map_err(|err| format!("任务执行失败：{err}"))?
}

#[tauri::command]
async fn run_probe() -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(|| {
        let result = run_qinglang(&[
            text_arg("probe"),
            text_arg("--json"),
            text_arg("--no-detail"),
        ]);
        if result.is_ok() {
            clear_cache();
        }
        result
    })
    .await
    .map_err(|err| format!("任务执行失败：{err}"))?
}

#[tauri::command]
async fn run_auto(
    app: AppHandle,
    max_videos: u32,
    dwell: f64,
    execute: bool,
    max_actions: u32,
    daily_actions: Option<u32>,
) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let mut args = vec![
            text_arg("auto"),
            text_arg("--max-videos"),
            max_videos.max(1).to_string(),
            text_arg("--dwell"),
            dwell.max(0.0).to_string(),
            text_arg("--max-actions"),
            max_actions.max(1).to_string(),
            text_arg("--json"),
        ];
        if execute {
            args.push(text_arg("--execute"));
        }
        if let Some(limit) = daily_actions {
            args.push(text_arg("--daily-actions"));
            args.push(limit.max(1).to_string());
        }
        let result = run_qinglang_streaming(&args, &app);
        if result.is_ok() {
            clear_cache();
        }
        result
    })
    .await
    .map_err(|err| format!("任务执行失败：{err}"))?
}

#[tauri::command]
fn get_dashboard(days: u32) -> Result<Value, String> {
    cached_qinglang(
        &format!("dashboard:{days}"),
        30,
        &[
            text_arg("stats"),
            text_arg("--days"),
            days.to_string(),
            text_arg("--json"),
        ],
    )
}

#[tauri::command]
fn get_rank(limit: u32) -> Result<Value, String> {
    cached_qinglang(
        &format!("rank:{limit}"),
        30,
        &[
            text_arg("rank"),
            text_arg("--limit"),
            limit.to_string(),
            text_arg("--json"),
        ],
    )
}

#[tauri::command]
fn get_prefs() -> Result<Value, String> {
    Ok(get_prefs_direct())
}

#[tauri::command]
fn update_prefs(positive: Vec<String>, negative: Vec<String>) -> Result<Value, String> {
    let result = run_qinglang(&[
        text_arg("prefs"),
        text_arg("set"),
        text_arg("--positive"),
        positive.join(","),
        text_arg("--negative"),
        negative.join(","),
        text_arg("--json"),
    ]);
    if result.is_ok() {
        clear_cache();
    }
    result
}

#[tauri::command]
fn block_tag(tag: String) -> Result<Value, String> {
    let result = run_qinglang(&[
        text_arg("block"),
        text_arg("add"),
        tag,
        text_arg("--json"),
    ]);
    if result.is_ok() {
        clear_cache();
    }
    result
}

#[tauri::command]
fn unblock_tag(tag: String) -> Result<Value, String> {
    let result = run_qinglang(&[
        text_arg("block"),
        text_arg("remove"),
        tag,
        text_arg("--json"),
    ]);
    if result.is_ok() {
        clear_cache();
    }
    result
}

#[tauri::command]
fn get_tags() -> Result<Value, String> {
    cached_qinglang(
        "tags",
        300,
        &[text_arg("tags"), text_arg("--json")],
    )
}

#[tauri::command]
fn get_suggest(limit: u32) -> Result<Value, String> {
    cached_qinglang(
        &format!("suggest:{limit}"),
        30,
        &[
            text_arg("suggest"),
            text_arg("--limit"),
            limit.to_string(),
            text_arg("--json"),
        ],
    )
}

#[tauri::command]
fn get_guide() -> Result<Value, String> {
    cached_qinglang(
        "guide",
        30,
        &[text_arg("guide"), text_arg("--json")],
    )
}

#[tauri::command]
fn get_report(days: u32) -> Result<Value, String> {
    cached_qinglang(
        &format!("report:{days}"),
        30,
        &[
            text_arg("report"),
            text_arg("--days"),
            days.to_string(),
            text_arg("--json"),
        ],
    )
}

#[tauri::command]
fn get_ai_status() -> Result<Value, String> {
    Ok(get_ai_status_direct())
}

#[tauri::command]
fn open_url(url: String) -> Result<(), String> {
    if !url.starts_with("https://www.douyin.com/") {
        return Err("只允许打开抖音站内链接".to_string());
    }
    Command::new("cmd")
        .args(["/C", "start", "", &url])
        .spawn()
        .map_err(|err| format!("打开链接失败：{err}"))?;
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![
            get_setup_status,
            launch_login,
            run_probe,
            run_auto,
            get_dashboard,
            get_rank,
            get_prefs,
            update_prefs,
            block_tag,
            unblock_tag,
            get_tags,
            get_suggest,
            get_guide,
            get_report,
            get_ai_status,
            open_url
        ])
        .run(tauri::generate_context!())
        .expect("运行清朗推荐桌面客户端失败");
}
