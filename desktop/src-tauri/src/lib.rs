//! ClearRoll's Tauri core: the window, the engine host process, and the
//! narrow file commands the webview needs. Everything else — the interface,
//! the session, the menus — is the TypeScript app in `desktop/src`.

pub mod catalog;
pub mod catalog_db;
pub mod packs;
pub mod pack_repository;
pub mod pack_install_job;
pub mod files;
pub mod frame_transport;
pub mod framing;
pub mod host;
pub mod pairs;
pub mod pool;
mod trial;
pub mod shm_ring;
pub mod frame_cache;
pub mod agent_files;
mod live;
pub mod agent;
pub mod workspace;
pub mod diagnostics;
mod display_profile;
pub mod legacy_migration;
mod source_revision;
mod updates;
mod window_state;

use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde_json::{json, Value};
use tauri::ipc::{InvokeBody, Request, Response};
use tauri::{AppHandle, Emitter, Manager, State};

use host::HostManager;

struct AppState {
    host: Arc<HostManager>,
    /// Background hosts for pooled batch rendering (no interactive sessions).
    pool: Arc<pool::HostPool>,
    sidecars: files::SidecarStore,
    /// Paths from the command line (open-with) not yet taken by the webview.
    launch_paths: Mutex<Vec<String>>,
    frames: Arc<frame_cache::FrameCache>,
    frame_transport: Arc<frame_transport::FrameTransport>,
    cache_fingerprint: Arc<Mutex<Option<String>>>,
    workspace: Arc<workspace::Workspace>,
}

/// Determine whether a large frame response can later be saved to the on-disk
/// display cache via `frame_cache_write_ref`. Transient `live` scrubbing frames
/// and one-shot `render_proof` replies are never persisted by `displayCache.ts`,
/// so skipping retention eliminates an unconditional full-frame memcpy (up to
/// 144 MiB per frame) and up to 288 MiB of 15-second RSS overhang.
fn should_retain_frame_for_cache(method: &str, params: &Value, header: &Value) -> bool {
    if matches!(method, "render_proof" | "preview_image" | "mask_preview") {
        return false;
    }
    if method == "render_view" && params.get("cache_display_frame").and_then(Value::as_bool) == Some(false) {
        return false;
    }
    let req_tier = params.get("tier").and_then(Value::as_str);
    let res_tier = header.get("result").and_then(|r| r.get("tier")).and_then(Value::as_str);
    req_tier != Some("live") && res_tier != Some("live")
}

fn reply_bytes(
    reply: host::Reply,
    frames: &frame_transport::FrameTransport,
    method: &str,
    params: &Value,
) -> Response {
    match reply {
        Ok((header, payload)) => {
            catalog_db::projects::pending::from_host(method, params, &header, payload.len());
            if header["ok"] == json!(true) && payload.len() >= frame_transport::PROTOCOL_THRESHOLD_BYTES {
                let retain = payload.len() <= frame_cache::MAX_IMAGE && should_retain_frame_for_cache(method, params, &header);
                let id = frames.insert_with_policy(payload, retain);
                let h = json!({"ok": true, "result": header["result"], "_frame_id": id});
                return Response::new(framing::encode(&h, &[]));
            }
            // Keep only what the webview reads: ok + result/error.
            let h = if header["ok"] == json!(true) {
                json!({"ok": true, "result": header["result"]})
            } else {
                json!({"ok": false, "error": header["error"]})
            };
            let owned = payload.into_vec();
            Response::new(framing::encode(&h, &owned))
        }
        Err(e) => Response::new(framing::encode(&e.to_header(), &[])),
    }
}

fn timeout_of(ms: Option<u64>) -> Duration {
    Duration::from_millis(ms.unwrap_or(120_000).clamp(1_000, 3_600_000))
}

/// One host request. The reply is the protocol's framing (header + pixels) as
/// one binary response; `src/host/client.ts` splits it.
#[tauri::command]
async fn host_request(
    state: State<'_, AppState>,
    method: String,
    params: Value,
    timeout_ms: Option<u64>,
) -> Result<Response, String> {
    let lease=if matches!(method.as_str(),"cancel"|"ping"|"shutdown"|"memory_report"){None}else{Some(state.workspace.enter()?)};
    let req_params = params.clone();
    let reply = state.host.request(&method, params, Vec::new(), timeout_of(timeout_ms), lease).await;
    Ok(reply_bytes(reply, &state.frame_transport, &method, &req_params))
}

/// A request that carries a binary payload (an image to write). The body is a
/// frame: `{method, params, timeout_ms?}` + payload.
#[tauri::command]
async fn host_request_upload(state: State<'_, AppState>, request: Request<'_>) -> Result<Response, String> {
    let lease=state.workspace.enter()?;
    let InvokeBody::Raw(bytes) = request.body() else {
        return Err("host_request_upload takes a raw body".into());
    };
    let (header, payload) = framing::decode_one(bytes)?;
    let method = header["method"].as_str().ok_or("missing method")?.to_string();
    let params = header.get("params").cloned().unwrap_or(json!({}));
    let req_params = params.clone();
    let timeout = timeout_of(header.get("timeout_ms").and_then(Value::as_u64));
    let reply = state.host.request(&method, params, payload.to_vec(), timeout, Some(lease)).await;
    Ok(reply_bytes(reply, &state.frame_transport, &method, &req_params))
}

#[tauri::command]
fn host_state(state: State<'_, AppState>) -> Value {
    state.host.state()
}

#[tauri::command]
fn host_diagnostics(state: State<'_, AppState>) -> Value {
    state.host.diagnostics()
}

#[tauri::command]
async fn host_restart(state: State<'_, AppState>) -> Result<(), String> {
    let lease=state.workspace.enter()?;
    let host = Arc::clone(&state.host);
    tauri::async_runtime::spawn(async move { let _lease=lease;host.restart().await });
    Ok(())
}

/// The editor's current frame's pack roots; every request carries them.
#[tauri::command]
fn host_set_profile_roots(state: State<'_, AppState>, roots: Vec<String>) -> Result<(), String> {
    state.host.set_profile_roots(roots);
    Ok(())
}


/// Rename one photograph on disk. The sidecar store follows a moved file by
/// its fingerprint, so the edit history and the catalog entry are migrated by
/// the caller (sidecar_load on the new path); thumbs are keyed by path and are
/// migrated by the front end.
#[tauri::command]
fn rename_image(from: String, to: String) -> Result<(), String> {
    let source = PathBuf::from(&from);
    let target = PathBuf::from(&to);
    if !source.exists() { return Err(format!("unknown_path: {from}")); }
    if target.exists() { return Err(format!("already_exists: {to}")); }
    std::fs::rename(&source, &target).map_err(|e| format!("io_error: {e}"))?;
    Ok(())
}

#[tauri::command]
fn list_images(dir: String) -> Result<Vec<files::Entry>, String> {
    files::list_images(&PathBuf::from(dir))
}

#[tauri::command]
fn expand_paths(paths: Vec<String>) -> Vec<files::Entry> {
    files::expand(&paths)
}

#[tauri::command]
async fn sidecar_preview(app: AppHandle, image: String, snapshot: Option<bool>) -> Result<Option<Value>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let _lease = state.workspace.enter()?;
        state.workspace.preview(&state.sidecars, std::path::Path::new(&image), snapshot == Some(true))
    }).await.map_err(|e| e.to_string())?
}

#[tauri::command]
async fn sidecar_load(app: AppHandle, image: String, snapshot: Option<bool>) -> Result<Option<Value>,String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let _lease = state.workspace.enter()?;
        let path = std::path::Path::new(&image);
        let result = if snapshot == Some(true) {
            state.workspace.snapshot(&state.sidecars, path).map(Some)
        } else {
            state.workspace.load(&state.sidecars, path)
        };
        result.inspect_err(|e| {
            log::warn!(target: "sidecar", "sidecar_load failed for {image}: {e}");
        })
    }).await.map_err(|e| e.to_string())?
}

#[tauri::command]
async fn sidecar_save(app: AppHandle, image: String, sidecar: Value, receipt: Option<bool>) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let _lease = state.workspace.enter()?;
        state.workspace.save(&state.sidecars, std::path::Path::new(&image), &sidecar)
            .map(|saved| if receipt == Some(true) { json!(saved) } else { json!(saved.path.display().to_string()) })
            .inspect_err(|e| log::error!(target: "sidecar", "sidecar_save failed for {image}: {e}"))
    }).await.map_err(|e| e.to_string())?
}

#[tauri::command]
fn portrait_swap(
    app: AppHandle, state: State<'_, AppState>, image: String, expected: String,
    next: Option<Value>, access: Option<String>,
) -> Result<String, String> {
    let _lease = state.workspace.enter()?;
    // Check each live row here, after the lease and IPC handoff. The manual
    // portrait panel runs independently of the Agent switch.
    if let Some(access) = access {
        live::desktop_check_access(app, access).map_err(|_| "AGENT_ACCESS_CHANGED")?;
    }
    state.workspace.portrait_swap(&state.sidecars, std::path::Path::new(&image), &expected, next)
}

#[tauri::command]
fn sidecar_path(state: State<'_, AppState>, image: String) -> String {
    state.sidecars.path_for(&PathBuf::from(image)).display().to_string()
}

#[tauri::command]
fn sidecar_remove(state: State<'_, AppState>, image: String) -> Result<(), String> {
    let _lease=state.workspace.enter()?;
    state.sidecars.remove(&PathBuf::from(image))
}

fn pair_store(state: &AppState) -> pairs::PairStore {
    pairs::PairStore { dir: state.sidecars.dir.join("Pairs") }
}

#[tauri::command]
fn pair_create(state: State<'_, AppState>, folder: String, value: Value) -> Result<files::Entry, String> {
    let _lease=state.workspace.enter()?;
    pair_store(&state).create(&PathBuf::from(folder), &value)
}
#[tauri::command]
fn pair_load(path: String) -> Result<Option<Value>, String> {
    pairs::PairStore::load(&PathBuf::from(path))
}
#[tauri::command]
fn pair_save(state: State<'_, AppState>, path: String, value: Value, receipt: Value) -> Result<Value, String> {
    let _lease = state.workspace.enter()?;
    state.workspace.save_pair(&state.sidecars, &pair_store(&state), &PathBuf::from(path), &value, &receipt)
        .map(|token| json!({"token": token}))
}
#[tauri::command]
fn pair_list(state: State<'_, AppState>, folder: String) -> Result<Vec<files::Entry>, String> {
    pair_store(&state).list(&PathBuf::from(folder))
}
#[tauri::command]
fn pair_delete(state: State<'_, AppState>, path: String) -> Result<(), String> {
    let _lease=state.workspace.enter()?;
    pair_store(&state).delete(&PathBuf::from(path))
}

#[tauri::command]
async fn frame_cache_key(app: AppHandle, state: State<'_, AppState>, descriptor: Value) -> Result<String,String> {
    let launch=host::resolve_launch(&app)?;
    if launch.mock { return Err("Persistent native image cache is unavailable for a mock host".into()); }
    if descriptor["configuration"]["embeddedCameraPreview"].as_bool() == Some(true) {
        // Camera previews are the RAW's own JPEG; they do not need the engine
        // fingerprint walk at all.
        return frame_cache::key(&descriptor, "embedded-camera-preview-v1");
    }
    let i=launch.args.iter().position(|a|a=="--resources").ok_or("Host resource path is missing")?;
    let resources=PathBuf::from(launch.args.get(i+1).ok_or("Host resource path is missing")?);
    let fingerprint=Arc::clone(&state.cache_fingerprint);
    tauri::async_runtime::spawn_blocking(move || {
        let mut saved=fingerprint.lock().map_err(|e|e.to_string())?;
        if saved.is_none(){
            let hash = frame_cache::engine_fingerprint(&launch.program,&resources)?;
            log::info!(target: "host", "render build fingerprint={:.16}", hash);
            *saved=Some(hash);
        }
        frame_cache::key(&descriptor,saved.as_ref().unwrap())
    }).await.map_err(|e|e.to_string())?
}

#[tauri::command]
async fn frame_cache_probe_camera(app: AppHandle, state: State<'_, AppState>, descriptors: Vec<Value>) -> Result<Option<Vec<bool>>, String> {
    if host::resolve_launch(&app)?.mock { return Ok(None); }
    let cache = Arc::clone(&state.frames);
    tauri::async_runtime::spawn_blocking(move || cache.probe_camera(&descriptors)).await.map_err(|e| e.to_string())?
}

#[tauri::command]
async fn frame_cache_read(state: State<'_, AppState>, key: String) -> Result<Response,String> {
    let cache=Arc::clone(&state.frames);
    tauri::async_runtime::spawn_blocking(move || {
        let (metadata,payload)=match cache.load(&key)?{Some((m,p))=>(json!({"hit":true,"metadata":m}),p),None=>(json!({"hit":false}),Vec::new())};
        Ok(Response::new(framing::encode(&metadata,&payload)))
    }).await.map_err(|e|e.to_string())?
}

#[tauri::command]
async fn frame_cache_write(state: State<'_, AppState>, request: Request<'_>) -> Result<bool,String> {
    let InvokeBody::Raw(bytes)=request.body()else{return Err("Frame cache requires a raw body".into())};
    let (header,payload)=framing::decode_one(bytes)?;
    let key=header["key"].as_str().ok_or("Cache key missing")?.to_string();
    let metadata=header["metadata"].clone();
    let category=header["category"].as_str().unwrap_or("print").to_string();
    let payload=payload.to_vec();let cache=Arc::clone(&state.frames);
    tauri::async_runtime::spawn_blocking(move || cache.store(&key,&metadata,&payload,&category)).await.map_err(|e|e.to_string())?
}

#[tauri::command]
async fn frame_cache_write_ref(
    state: State<'_, AppState>,
    frame_id: u64,
    key: String,
    category: String,
    metadata: Value,
) -> Result<bool, String> {
    let Some(payload) = state.frame_transport.take_retained(frame_id) else {
        return Ok(false);
    };
    let cache = Arc::clone(&state.frames);
    tauri::async_runtime::spawn_blocking(move || cache.store(&key, &metadata, &payload, &category))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn frame_cache_status(state: State<'_, AppState>) -> Result<Value,String> {
    let cache=Arc::clone(&state.frames);
    tauri::async_runtime::spawn_blocking(move || cache.status()).await.map_err(|e|e.to_string())?
}
#[tauri::command]
async fn frame_cache_configure(state: State<'_, AppState>, cap_bytes: u64) -> Result<(),String> {
    let cache=Arc::clone(&state.frames);
    tauri::async_runtime::spawn_blocking(move || cache.configure(cap_bytes)).await.map_err(|e|e.to_string())?
}
#[tauri::command]
async fn frame_cache_set_directory(state: State<'_, AppState>, folder: Option<PathBuf>) -> Result<(), String> {
    let cache = Arc::clone(&state.frames);
    tauri::async_runtime::spawn_blocking(move || cache.set_directory(folder)).await.map_err(|e| e.to_string())?
}
#[tauri::command]
async fn frame_cache_clear(state: State<'_, AppState>) -> Result<(),String> {
    let cache=Arc::clone(&state.frames);
    tauri::async_runtime::spawn_blocking(move || cache.clear()).await.map_err(|e|e.to_string())?
}

/// Small JSON documents the app keeps beside its sidecars (export recipes, a
/// folder's order). `name` is a bare file name inside `<app data>/<area>/`.
#[tauri::command]
fn store_read(app: AppHandle, area: String, name: String) -> Result<Option<Value>, String> {
    let p = store_path(&app, &area, &name)?;
    if area == "Export" && name == "pending-review.json" {
        return read_export_review(&p);
    }
    Ok(std::fs::read(&p).ok().and_then(|b| serde_json::from_slice(&b).ok()))
}

// Only absence means there are no reminders. Do not overwrite an unreadable
// review list on the next export. Ordinary preferences keep their fallback.
fn read_export_review(path: &std::path::Path) -> Result<Option<Value>, String> {
    use std::io::{ErrorKind, Read};
    let file = match std::fs::File::open(path) {
        Err(e) if e.kind() == ErrorKind::NotFound => return Ok(None),
        other => other.map_err(|e| e.to_string())?,
    };
    const LIMIT: u64 = 1024 * 1024;
    let mut bytes = Vec::new();
    file.take(LIMIT + 1).read_to_end(&mut bytes).map_err(|e| e.to_string())?;
    if bytes.len() as u64 > LIMIT {
        return Err("Export review list too large".into());
    }
    let list: Vec<Value> = serde_json::from_slice(&bytes).map_err(|e| e.to_string())?;
    Ok(Some(Value::Array(list)))
}

#[test]
fn export_review_only_missing_is_absent() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("pending-review.json");
    assert_eq!(read_export_review(&path).unwrap(), None);
    for invalid in ["null", "[", "{}", &format!("[]{}", " ".repeat(1024 * 1024))] {
        std::fs::write(&path, invalid).unwrap();
        assert!(read_export_review(&path).is_err());
    }
    std::fs::write(&path, "[]").unwrap();
    assert_eq!(read_export_review(&path).unwrap(), Some(json!([])));
    assert!(read_export_review(dir.path()).is_err());
}

#[tauri::command]
fn store_write(app: AppHandle, state: State<'_, AppState>, area: String, name: String, value: Value) -> Result<(), String> {
    let _lease=state.workspace.enter()?;
    let p = store_path(&app, &area, &name)?;
    files::write_atomic(&p, &serde_json::to_vec_pretty(&value).map_err(|e| e.to_string())?)
}

#[tauri::command]
fn workspace_begin(state: State<'_,AppState>)->Result<u64,String>{state.workspace.begin()}
#[tauri::command]
fn workspace_end(state: State<'_,AppState>,token:u64)->Result<(),String>{state.workspace.end(token)}
#[tauri::command]
fn agent_changes(app:AppHandle)->Result<Value,String>{
    let root=resolve_app_data_dir(&app)?;
    Ok(std::fs::read(root.join("Agents/changed.json")).ok().filter(|b|b.len()<128*1024).and_then(|b|serde_json::from_slice(&b).ok()).unwrap_or(Value::Null))
}

fn store_path(app: &AppHandle, area: &str, name: &str) -> Result<PathBuf, String> {
    let ok = |s: &str| !s.is_empty() && s.chars().all(|c| c.is_ascii_alphanumeric() || "-_.".contains(c)) && !s.starts_with('.');
    if !ok(area) || !ok(name) {
        return Err("bad store name".into());
    }
    Ok(resolve_app_data_dir(app)?.join(area).join(name))
}

#[tauri::command]
fn path_exists(path: String) -> bool {
    PathBuf::from(path).exists()
}

/// Make an export folder (and its parents). Only absolute paths.
#[tauri::command]
fn ensure_dir(path: String) -> Result<(), String> {
    let p = PathBuf::from(&path);
    if !p.is_absolute() {
        return Err(format!("{path} is not absolute"));
    }
    std::fs::create_dir_all(&p).map_err(|e| format!("{path}: {e}"))
}

#[tauri::command]
fn take_launch_paths(state: State<'_, AppState>) -> Vec<String> {
    std::mem::take(&mut *state.launch_paths.lock().unwrap())
}

#[tauri::command]
fn app_paths(app: AppHandle, state: State<'_, AppState>) -> Value {
    let p = app.path();
    let app_data = resolve_app_data_dir(&app)
        .map(|d| d.display().to_string())
        .unwrap_or_default();
    json!({
        "appData": app_data,
        "sidecars": state.sidecars.dir.display().to_string(),
        "logs": app.try_state::<diagnostics::Diagnostics>().map(|d|d.directory.display().to_string()).unwrap_or_default(),
        "home": p.home_dir().map(|d| d.display().to_string()).unwrap_or_default(),
        "pictures": p.picture_dir().map(|d| d.display().to_string()).unwrap_or_default(),
        "os": std::env::consts::OS,
        "version": app.package_info().version.to_string(),
    })
}

fn resolve_test_data_root_from(bridge: Option<&str>, dir: Option<&str>) -> Option<PathBuf> {
    if bridge != Some("1") {
        return None;
    }
    let raw = dir?.trim();
    if raw.is_empty() {
        return None;
    }
    let path = PathBuf::from(raw);
    if path.is_absolute() { Some(path) } else { None }
}

pub fn test_bridge_enabled() -> bool {
    std::env::var("CLEARROLL_TEST_BRIDGE").ok().as_deref() == Some("1")
}

pub fn test_data_root() -> Option<PathBuf> {
    let bridge = std::env::var("CLEARROLL_TEST_BRIDGE").ok();
    let dir = std::env::var("CLEARROLL_TEST_DATA_DIR").ok();
    resolve_test_data_root_from(bridge.as_deref(), dir.as_deref())
}

fn isolated_subdir(name: &str) -> Result<Option<PathBuf>, String> {
    let Some(root) = test_data_root() else {
        return Ok(None);
    };
    let dir = root.join(name);
    std::fs::create_dir_all(&dir).map_err(|e| format!("{}: {e}", dir.display()))?;
    Ok(Some(dir))
}

pub fn resolve_app_data_dir<R: tauri::Runtime>(app: &AppHandle<R>) -> Result<PathBuf, String> {
    if let Some(dir) = isolated_subdir("data")? {
        return Ok(dir);
    }
    app.path().app_data_dir().map_err(|e| e.to_string())
}

fn desktop_build_hash() -> std::io::Result<String> {
    use sha2::{Digest, Sha256};
    use std::io::Read;
    let mut file = std::fs::File::open(std::env::current_exe()?)?;
    let mut hash = Sha256::new();
    let mut buf = [0; 65536];
    loop {
        let len = file.read(&mut buf)?;
        if len == 0 { break; }
        hash.update(&buf[..len]);
    }
    Ok(hash.finalize().iter().map(|b| format!("{b:02x}")).collect())
}

pub fn resolve_app_cache_dir<R: tauri::Runtime>(app: &AppHandle<R>) -> Result<PathBuf, String> {
    if let Some(dir) = isolated_subdir("cache")? {
        return Ok(dir);
    }
    app.path().app_cache_dir().map_err(|e| e.to_string())
}

pub fn resolve_app_log_dir<R: tauri::Runtime>(app: &AppHandle<R>) -> Result<PathBuf, String> {
    if let Some(dir) = isolated_subdir("logs")? {
        return Ok(dir);
    }
    app.path().app_log_dir().map_err(|e| e.to_string())
}

#[tauri::command]
fn test_bridge_config() -> Value {
    json!({
        "enabled": test_bridge_enabled(),
        "dataDir": test_data_root().map(|p| p.display().to_string()),
    })
}

#[tauri::command]
fn test_bridge_read_logs(d: State<'_, diagnostics::Diagnostics>, max_lines: Option<usize>) -> Result<Value, String> {
    if !test_bridge_enabled() {
        return Err("Test bridge is disabled".into());
    }
    diagnostics::read_recent_logs(&d.directory, max_lines.unwrap_or(200))
}

/// Make sure the render pool has `count` ready background hosts. Called at the
/// start of a batch, not on app launch: the extra GPU memory is held only
/// while the batch runs.
#[tauri::command]
async fn pool_ensure(state: State<'_, AppState>, count: usize) -> Result<Value, String> {
    state.pool.ensure(&state.host, count).await
}

#[tauri::command]
fn pool_state(state: State<'_, AppState>) -> Value {
    state.pool.states()
}

#[tauri::command]
async fn pool_restart(state: State<'_, AppState>, worker: usize) -> Result<(), String> {
    state.pool.restart(worker).await
}

/// One request to a specific pool worker. The reply is the protocol's framing,
/// exactly like `host_request`, so the webview reuses one decoder.
#[tauri::command]
async fn pool_request(
    state: State<'_, AppState>,
    worker: usize,
    method: String,
    params: Value,
    timeout_ms: Option<u64>,
) -> Result<Response, String> {
    let lease = if matches!(method.as_str(), "cancel" | "ping" | "shutdown" | "memory_report") {
        None
    } else {
        Some(state.workspace.enter()?)
    };
    let manager = state
        .pool
        .worker(worker)
        .ok_or_else(|| format!("no render-pool worker {worker} (the pool is stopped)"))?;
    let req_params = params.clone();
    let reply = manager.request(&method, params, Vec::new(), timeout_of(timeout_ms), lease).await;
    Ok(reply_bytes(reply, &state.frame_transport, &method, &req_params))
}

#[tauri::command]
async fn pool_shutdown(state: State<'_, AppState>) -> Result<(), String> {
    state.pool.shutdown().await;
    Ok(())
}

fn file_args(argv: &[String]) -> Vec<String> {
    argv.iter()
        .skip(1)
        .filter(|a| !a.starts_with('-'))
        .filter(|a| PathBuf::from(a).exists())
        .cloned()
        .collect()
}

pub fn sync_ai_models(app: &AppHandle) {
    let Ok(root) = packs::packs_root(app) else { return; };
    let models = packs::active_ai_models(&root);
    let state = app.state::<AppState>();
    state.host.set_ai_models(models);
    for host in [Some(Arc::clone(&state.host)), state.pool.worker(0)].into_iter().flatten() {
        if host.state().get("phase").and_then(Value::as_str) != Some("ready") { continue; }
        let payload = host.ai_models_payload();
        tauri::async_runtime::spawn(async move {
            match host
                .request("configure_ai_models", payload, Vec::new(), Duration::from_secs(10), None)
                .await
            {
                Ok((header, _)) if header["ok"] == json!(true) => {}
                Ok((header, _)) => {
                    let msg = header["error"]["message"].as_str().unwrap_or("unknown error");
                    log::warn!(target: "ai", "sync_ai_models refused by host: {msg}");
                }
                Err(e) => {
                    log::warn!(target: "ai", "sync_ai_models failed: {}", e.message);
                }
            }
        });
    }
}

pub fn sync_segmentation_model(app: &AppHandle) {
    sync_ai_models(app);
}

pub fn run() {
    let migration_entries = if test_bridge_enabled() {
        Vec::new()
    } else {
        legacy_migration::migrate_default_app_dirs()
    };
    let migration_summary = std::sync::Mutex::new(Some(migration_entries));
    let mut builder = tauri::Builder::default();

    // Single instance first, as the plugin requires: a second launch (a file
    // opened from the file manager) hands its paths to the running window.
    // Disabled when running an isolated test-bridge instance alongside a user window.
    #[cfg(any(target_os = "linux", windows))]
    if !test_bridge_enabled() {
        builder = builder.plugin(tauri_plugin_single_instance::init(|app, argv, _cwd| {
            let paths = file_args(&argv);
            if let Some(w) = app.get_webview_window("main") {
                let _ = w.unminimize();
                let _ = w.set_focus();
            }
            if !paths.is_empty() {
                let _ = app.emit("open-paths", paths);
            }
        }));
    }

    builder = builder
        .register_uri_scheme_protocol("spkframe", |ctx, request| {
            let id = request.uri().path().trim_start_matches('/').parse::<u64>().ok();
            let payload = id.and_then(|fid| {
                ctx.app_handle()
                    .try_state::<AppState>()
                    .and_then(|s| s.frame_transport.take(fid))
            });
            match payload {
                Some(bytes) => tauri::http::Response::builder()
                    .status(200)
                    .header("Content-Type", "application/octet-stream")
                    .header("Cache-Control", "no-store")
                    .header("Access-Control-Allow-Origin", "*")
                    .body(bytes)
                    .unwrap_or_else(|_| tauri::http::Response::new(Vec::new())),
                None => {
                    use std::sync::atomic::{AtomicU64, Ordering};
                    static LAST_404_MS: AtomicU64 = AtomicU64::new(0);
                    let now_ms = std::time::SystemTime::now()
                        .duration_since(std::time::UNIX_EPOCH)
                        .map(|d| d.as_millis() as u64)
                        .unwrap_or(0);
                    let prev = LAST_404_MS.load(Ordering::Relaxed);
                    if now_ms.saturating_sub(prev) >= 5_000
                        && LAST_404_MS.compare_exchange(prev, now_ms, Ordering::Relaxed, Ordering::Relaxed).is_ok()
                    {
                        log::warn!(target: "frame_transport", "spkframe 404 for id={id:?}");
                    }
                    tauri::http::Response::builder()
                        .status(404)
                        .header("Access-Control-Allow-Origin", "*")
                        .body(Vec::new())
                        .unwrap_or_else(|_| tauri::http::Response::new(Vec::new()))
                }
            }
        })
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init());

    if !test_bridge_enabled() {
        builder = window_state::install(builder, tauri_plugin_window_state::Builder::default());
    }

    builder
        .setup(move |app| {
            let handle = app.handle().clone();
            diagnostics::initialize(&handle)?;
            if let Err(err) = agent_files::refresh_managed_cli() {
                log::warn!(target: "agent", "Could not update the installed CLI wrapper: {err}");
            }
            let prev_hook = std::panic::take_hook();
            std::panic::set_hook(Box::new(move |info| {
                let loc = info
                    .location()
                    .map(|l| format!("{}:{}:{}", l.file(), l.line(), l.column()))
                    .unwrap_or_else(|| "unknown".into());
                let msg = info
                    .payload()
                    .downcast_ref::<&str>()
                    .copied()
                    .or_else(|| info.payload().downcast_ref::<String>().map(String::as_str))
                    .unwrap_or("<non-string panic>");
                log::error!(target: "panic", "Rust panic at {loc}: {msg}");
                prev_hook(info);
            }));
            if let Some(entries) = migration_summary.lock().unwrap().take() {
                for entry in entries {
                    match entry.outcome {
                        Ok(legacy_migration::MigrationOutcome::NoLegacy) => {}
                        Ok(outcome) => {
                            log::info!(
                                "legacy migration ({}): {:?} ({} -> {})",
                                entry.kind,
                                outcome,
                                entry.legacy.display(),
                                entry.target.display()
                            );
                        }
                        Err(err) => {
                            log::warn!(
                                "legacy migration ({}) skipped due to error ({} -> {}): {}",
                                entry.kind,
                                entry.legacy.display(),
                                entry.target.display(),
                                err
                            );
                        }
                    }
                }
            }
            let data_dir = resolve_app_data_dir(&handle).map_err(std::io::Error::other)?;
            let cache_dir = resolve_app_cache_dir(&handle).map_err(std::io::Error::other)?;
            let sidecar_dir = data_dir.join("Sidecars");
            let host = HostManager::new(handle.clone());
            let argv: Vec<String> = std::env::args().collect();
            app.manage(updates::Updates::default());
            app.manage(Arc::new(catalog_db::CatalogDbPool::default()));
            let frames = Arc::new(frame_cache::FrameCache::new(
                cache_dir.join("Frames-v1"),
                data_dir.join("display-cache.json"),
            ));
            let startup_cache = Arc::clone(&frames);
            tauri::async_runtime::spawn_blocking(move || {
                if let Err(err) = startup_cache.trim_to_limit() {
                    log::warn!("Could not enforce display cache limit at startup: {err}");
                }
            });
            app.manage(AppState {
                host: Arc::clone(&host),
                pool: pool::HostPool::new(),
                sidecars: files::SidecarStore { dir: sidecar_dir },
                launch_paths: Mutex::new(file_args(&argv)),
                frames,
                frame_transport: Arc::new(frame_transport::FrameTransport::new()),
                cache_fingerprint: Arc::new(Mutex::new(None)),
                workspace: workspace::Workspace::new(data_dir),
            });
            log::info!("ClearRoll {} starting on {}", app.package_info().version, std::env::consts::OS);
            let packs_dir = packs::packs_root(&handle);
            tauri::async_runtime::spawn_blocking(move || {
                if let Ok(root) = packs_dir { packs::retry_deferred_cleanup(&root); }
                if let Ok(hash) = desktop_build_hash() {
                    log::info!("desktop build sha256={hash:.16}");
                }
            });
            host.set_retouch_cache_dir(cache_dir.join("Retouch-v1"));
            sync_ai_models(&handle);
            tauri::async_runtime::spawn(async move { host.start().await });
            Ok(())
        })
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::Destroyed = event {
                if window.label() == "main" {
                    let state = window.state::<AppState>();
                    let host = Arc::clone(&state.host);
                    let pool = Arc::clone(&state.pool);
                    tauri::async_runtime::block_on(async move {
                        pool.end_trial(None).await;
                        pool.shutdown().await;
                        host.shutdown().await;
                    });
                    diagnostics::clean_exit(window.app_handle());
                }
            }
        })
        .invoke_handler(tauri::generate_handler![
            updates::download_update,
            updates::install_update,
            display_profile::display_profile,
            display_profile::test_display_monitor,
            host_request,
            host_request_upload,
            host_state,
            host_diagnostics,
            host_restart,
            host_set_profile_roots,
            pool_ensure,
            pool_state,
            pool_restart,
            pool_request,
            pool_shutdown,
            trial::trial_begin,
            trial::trial_request,
            trial::trial_end,
            diagnostics::diagnostics_get,
            diagnostics::diagnostics_set,
            diagnostics::diagnostics_clear_logs,
            diagnostics::diagnostics_save_bundle,
            list_images,
            expand_paths,
            rename_image,
            sidecar_preview,
            sidecar_load,
            sidecar_save,
            portrait_swap,
            sidecar_path,
            sidecar_remove,
            pair_create,
            pair_load,
            pair_save,
            pair_list,
            pair_delete,
            files::save_image,
            files::save_plan_markdown,
            catalog::catalog_xmp_read,
            catalog::catalog_xmp_write,
            catalog::catalog_thumb_save,
            catalog::catalog_thumb_read,
            catalog::catalog_thumb_remove,
            catalog::catalog_thumb_clear,
            catalog_db::catalog_db_load,
            catalog_db::projects::catalog_agent_revision,
            catalog_db::projects::catalog_output_status,
            catalog_db::projects::pending::catalog_pending_output_status,
            catalog_db::catalog_db_save,
            catalog_db::catalog_db_upsert_entries,
            catalog_db::catalog_db_delete_entries,
            catalog_db::catalog_db_query,
            packs::pack_install,
            packs::pack_install_tracked,
            packs::pack_cancel_install,
            packs::pack_list,
            packs::portrait::pack_portrait,
            pack_repository::pack_repository_list,
            pack_repository::pack_repository_install,
            pack_repository::pack_repository_install_tracked,
            packs::pack_uninstall,
            packs::pack_uninstall_impact,
            packs::pack_profile_roots,
            packs::pack_presets,
            packs::pack_watermarks,
            packs::pack_set_active,
            packs::pack_set_ignored,
            packs::pack_borders,
            packs::pack_lut,
            frame_cache_key,
            frame_cache_probe_camera,
            frame_cache_read,
            frame_cache_write,
            frame_cache_write_ref,
            frame_cache_status,
            frame_cache_configure,
            frame_cache_set_directory,
            frame_cache_clear,
            workspace_begin,
            workspace_end,
            agent_changes,
            live::desktop_take,
            live::desktop_check_access,
            live::desktop_review_sources,
            live::desktop_reply,
            agent_files::agent_access_get,
            agent_files::agent_access_set,
            agent_files::agent_rendering_set,
            agent_files::agent_cli_install,
            agent_files::agent_cli_uninstall,
            store_read,
            store_write,
            take_launch_paths,
            path_exists,
            ensure_dir,
            app_paths,
            test_bridge_config,
            test_bridge_read_logs,
        ])
        .run(tauri::generate_context!())
        .expect("error while running ClearRoll");
}

#[cfg(test)]
mod test_bridge_tests {
    use super::resolve_test_data_root_from;

    #[test]
    fn requires_bridge_opt_in_and_absolute_data_dir() {
        let abs = if cfg!(windows) { r"C:\Temp\clearroll-test" } else { "/tmp/clearroll-test" };
        assert_eq!(resolve_test_data_root_from(None, Some(abs)), None);
        assert_eq!(resolve_test_data_root_from(Some("0"), Some(abs)), None);
        assert_eq!(resolve_test_data_root_from(Some("1"), None), None);
        assert_eq!(resolve_test_data_root_from(Some("1"), Some("relative/path")), None);
        assert_eq!(resolve_test_data_root_from(Some("1"), Some("  ")), None);
        assert_eq!(
            resolve_test_data_root_from(Some("1"), Some(abs)),
            Some(std::path::PathBuf::from(abs))
        );
    }

    #[test]
    fn retains_only_frames_eligible_for_display_cache() {
        use serde_json::json;
        use super::should_retain_frame_for_cache;

        assert!(!should_retain_frame_for_cache("render_view", &json!({"tier": "live"}), &json!({"result": {"tier": "live"}})));
        assert!(!should_retain_frame_for_cache("render_view", &json!({}), &json!({"result": {"tier": "live"}})));
        assert!(!should_retain_frame_for_cache("render_proof", &json!({}), &json!({"result": {}})));
        assert!(!should_retain_frame_for_cache("render_view", &json!({"tier": "full", "cache_display_frame": false}), &json!({"result": {"tier": "full"}})));
        assert!(should_retain_frame_for_cache("render_view", &json!({"tier": "full", "cache_display_frame": true}), &json!({"result": {"tier": "full"}})));
        assert!(should_retain_frame_for_cache("render_view", &json!({"tier": "full"}), &json!({"result": {"tier": "full"}})));
        assert!(should_retain_frame_for_cache("render_view", &json!({"tier": "preview"}), &json!({"result": {"tier": "preview"}})));
        assert!(should_retain_frame_for_cache("original", &json!({}), &json!({"result": {}})));
    }
}
