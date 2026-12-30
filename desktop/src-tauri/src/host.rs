//! The engine host as a child process (HOST-PROTOCOL.md).
//!
//! One `clearroll-host` per app. The core owns its lifetime: it spawns it,
//! says `hello`, relays requests from the webview with a request-id map, turns
//! unsolicited frames into Tauri events, and restarts it when it dies — a GPU
//! driver fault takes down the host, not the window holding the user's edits.
//!
//! Pixels never pass through JSON. A reply goes back to the webview as one
//! binary `tauri::ipc::Response` in the protocol's own framing (header JSON +
//! payload), which `src/shared/framing.ts` splits on the other side.
//!
//! The state the webview sees is a small JSON value (`HostState` in
//! `src/shared/protocol.ts`): `starting`, `ready` (with the `hello` reply),
//! `restarting`, or `failed` (with the reason and the tail of the host's
//! stderr, which is where "no Vulkan device" shows up).

use std::collections::{HashMap, VecDeque};
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use std::future::Future;
use std::pin::Pin;

use tauri::{AppHandle, Emitter, Manager, Runtime, Wry};
use tokio::io::{AsyncBufReadExt, AsyncWrite, AsyncWriteExt, BufReader};
use tokio::process::{Child, ChildStdin, Command};
use tokio::sync::{oneshot, watch};

/// Bind every spawned host process to a process-wide Windows Job Object with
/// `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` so a hard crash or Task Manager kill
/// of ClearRoll never leaves orphan `clearroll-host` / `inpaint-worker`
/// processes holding Vulkan VRAM or file locks (`AGENTS.md §5`).
#[cfg(windows)]
mod child_job {
    use std::ffi::c_void;
    use std::ptr::null;
    use std::sync::OnceLock;

    type Handle = *mut c_void;
    const JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS: u32 = 9;
    const JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE: u32 = 0x0000_2000;

    #[repr(C)]
    #[derive(Default)]
    struct JobObjectBasicLimitInformation {
        per_process_user_time_limit: i64,
        per_job_user_time_limit: i64,
        limit_flags: u32,
        minimum_working_set_size: usize,
        maximum_working_set_size: usize,
        active_process_limit: u32,
        affinity: usize,
        priority_class: u32,
        scheduling_class: u32,
    }

    #[repr(C)]
    #[derive(Default)]
    struct IoCounters {
        read_operation_count: u64,
        write_operation_count: u64,
        other_operation_count: u64,
        read_transfer_count: u64,
        write_transfer_count: u64,
        other_transfer_count: u64,
    }

    #[repr(C)]
    #[derive(Default)]
    pub(super) struct JobObjectExtendedLimitInformation {
        basic_limit_information: JobObjectBasicLimitInformation,
        io_info: IoCounters,
        process_memory_limit: usize,
        job_memory_limit: usize,
        peak_process_memory_used: usize,
        peak_job_memory_used: usize,
    }

    unsafe extern "system" {
        fn CreateJobObjectW(lp_job_attributes: *const c_void, lp_name: *const u16) -> Handle;
        fn SetInformationJobObject(
            h_job: Handle,
            job_object_information_class: u32,
            lp_job_object_information: *const c_void,
            cb_job_object_information_length: u32,
        ) -> i32;
        fn AssignProcessToJobObject(h_job: Handle, h_process: Handle) -> i32;
        fn CloseHandle(h_object: Handle) -> i32;
    }

    static JOB: OnceLock<Option<usize>> = OnceLock::new();

    pub(super) fn init_job() -> Option<Handle> {
        let raw = *JOB.get_or_init(|| unsafe {
            let job = CreateJobObjectW(null(), null());
            if job.is_null() {
                log::warn!(target: "host", "CreateJobObjectW failed: {}", std::io::Error::last_os_error());
                return None;
            }
            let mut info = JobObjectExtendedLimitInformation::default();
            info.basic_limit_information.limit_flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            let ok = SetInformationJobObject(
                job,
                JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                (&info as *const JobObjectExtendedLimitInformation).cast(),
                std::mem::size_of::<JobObjectExtendedLimitInformation>() as u32,
            );
            if ok == 0 {
                log::warn!(target: "host", "SetInformationJobObject failed: {}", std::io::Error::last_os_error());
                CloseHandle(job);
                return None;
            }
            Some(job as usize)
        });
        raw.map(|v| v as Handle)
    }

    pub(super) fn assign(child: &tokio::process::Child) {
        let Some(job) = init_job() else { return; };
        let Some(handle) = child.raw_handle() else { return; };
        let ok = unsafe { AssignProcessToJobObject(job, handle.cast()) };
        if ok == 0 {
            log::debug!(
                target: "host",
                "AssignProcessToJobObject skipped: {}",
                std::io::Error::last_os_error()
            );
        }
    }
}

use crate::frame_transport::FramePayload;
use crate::{framing, shm_ring::ShmRing};

/// How many restarts inside `RESTART_WINDOW` before the core gives up and
/// shows the failure instead of looping on a host that cannot start.
const MAX_RESTARTS: usize = 3;
const RESTART_WINDOW: Duration = Duration::from_secs(120);
const HELLO_TIMEOUT: Duration = Duration::from_secs(45);
/// Wire generation this app speaks. `hello` must name it: the packaged sidecar
/// and the shell ship together, so a mismatch means a stale or foreign host and
/// the render would be wrong in ways no later request can recover from.
const HOST_PROTOCOL: u64 = 1;
const STDERR_TAIL: usize = 80;
// Ordinary requests contain small JSON frames. Legacy pixel uploads may be
// larger, but a non-reading child must not hold the connection lock forever.
const WRITE_TIMEOUT: Duration = Duration::from_secs(30);

/// A reply as the core hands it on: the full response header and the payload.
pub type Reply = Result<(Value, FramePayload), HostError>;

#[derive(Debug, Clone)]
pub struct HostError {
    pub code: String,
    pub message: String,
}

impl HostError {
    pub fn new(code: &str, message: impl Into<String>) -> Self {
        Self { code: code.into(), message: message.into() }
    }
    pub fn to_header(&self) -> Value {
        json!({"ok": false, "error": {"code": self.code, "message": self.message}})
    }
}

/// What to launch, and how it was found (shown in diagnostics).
#[derive(Debug, Clone)]
pub struct Launch {
    pub program: PathBuf,
    pub args: Vec<String>,
    pub mock: bool,
    pub origin: String,
}

struct Conn {
    stdin: ChildStdin,
    generation: u64,
    stop: oneshot::Sender<()>,
    exited: oneshot::Receiver<()>,
}

/// The caller may stop waiting before the native operation stops running.
/// Keep its workspace lease with the operation, including after a timeout or
/// a failed receiver. Only a response or an observed child exit completes it.
struct Pending {
    waiter: oneshot::Sender<Reply>,
    _lease: Option<Arc<crate::workspace::Guard>>,
}

#[derive(Default)]
struct Requests(HashMap<(u64, u32), Pending>);
impl Requests {
    fn complete(&mut self, generation: u64, id: u32, reply: Reply) {
        if let Some(pending) = self.0.remove(&(generation, id)) {
            let _ = pending.waiter.send(reply);
        }
    }
    fn exited(&mut self, generation: u64, reason: &str) {
        let ids: Vec<_> = self.0.keys().filter(|(g, _)| *g == generation).copied().collect();
        for (_, id) in ids {
            self.complete(generation, id, Err(HostError::new("host_exited", reason)));
        }
    }
}

async fn wait_child(mut child: Child, stop_requested: oneshot::Receiver<()>) -> std::io::Result<std::process::ExitStatus> {
    tokio::select! {
        result = child.wait() => result,
        _ = stop_requested => {
            // A cancelled stop sender also means its owner went away.
            // Dropping stdin has already asked the host to quit; give it a
            // moment to do that on its own so the exit status stays 0 and the
            // process is not reported as terminated. Only kill it if it is
            // still running after the grace period.
            let deadline = tokio::time::Instant::now() + Duration::from_millis(700);
            loop {
                match child.try_wait()? {
                    Some(status) => return Ok(status),
                    None if tokio::time::Instant::now() < deadline => {
                        tokio::time::sleep(Duration::from_millis(10)).await;
                    }
                    None => {
                        let _ = child.start_kill();
                        return child.wait().await;
                    }
                }
            }
        }
    }
}

async fn write_frame<W: AsyncWrite + Unpin>(writer: &mut W, frame: &[u8], deadline: tokio::time::Instant) -> std::io::Result<()> {
    tokio::time::timeout_at(deadline, async {
        writer.write_all(frame).await?;
        writer.flush().await
    }).await.unwrap_or_else(|_| Err(std::io::Error::new(std::io::ErrorKind::TimedOut, "engine host stopped accepting requests")))
}

#[derive(Clone)]
enum HostClient {
    Desktop(AppHandle<Wry>),
    Agent { launch: Launch, packs_root: PathBuf },
}

impl HostClient {
    fn app(&self) -> Option<&AppHandle<Wry>> {
        match self {
            Self::Desktop(app) => Some(app),
            Self::Agent { .. } => None,
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum HostMode {
    Editor,
    Agent,
    Background,
    // Trial session ids and UI events are only valid for one process.
    Trial(u64),
}

pub struct HostManager {
    client: HostClient,
    /// Distinguishes the interactive host from a render-pool worker in logs
    /// and diagnostics; it never reaches the engine protocol.
    label: String,
    mode: HostMode,
    conn: tokio::sync::Mutex<Option<Conn>>,
    pending: Mutex<Requests>,
    transition: tokio::sync::Mutex<()>,
    stopping: tokio::sync::Mutex<()>,
    next_id: AtomicU32,
    generation: AtomicU64,
    shutting_down: AtomicBool,
    stderr_tail: Mutex<VecDeque<String>>,
    restarts: Mutex<Vec<Instant>>,
    state_tx: watch::Sender<Value>,
    launch: Mutex<Option<Launch>>,
    /// Per-frame pack profile roots, sent with every request so the host's
    /// engine always reads the stock version the sidecar names.
    profile_roots: Mutex<Vec<String>>,
    /// Active installed models shared by interactive and background hosts.
    ai_models: Arc<Mutex<Vec<crate::packs::ActiveAiModel>>>,
    /// Disk cache directory for pre-film retouch patches, shared with pool workers.
    retouch_cache_dir: Arc<Mutex<Option<PathBuf>>>,
}

fn verify_ai_configuration(request: &Value, reply: &Value) -> Result<(), String> {
    if reply["ok"] != json!(true) {
        return Err(reply["error"]["message"].as_str().unwrap_or("configuration refused").to_owned());
    }
    let runtime = &reply["result"]["ai_runtime"];
    for (task, expected) in request["models"].as_object().into_iter().flatten() {
        let configured = runtime["configured_tasks"].as_array()
            .is_some_and(|tasks| tasks.iter().any(|value| value.as_str() == Some(task.as_str())));
        if !configured {
            return Err(format!("model for {task} was not registered"));
        }
        if task == "inpaint-smart" && expected["backend"] == "sd-worker" && runtime["smart_worker_configured"] != json!(true) {
            return Err("smart inpaint worker was not configured".into());
        }
    }
    Ok(())
}

/// Map a host stderr line to its Rust log level, supporting both current
/// `clearroll-host` and legacy `spektralab-host` prefixes.
fn classify_host_stderr(line: &str) -> log::Level {
    let rest = line
        .strip_prefix("clearroll-host ")
        .or_else(|| line.strip_prefix("spektralab-host "));
    if let Some(rest) = rest {
        if rest.starts_with("error:") {
            return log::Level::Error;
        }
        if rest.starts_with("warn:") || rest.starts_with("warning:") {
            return log::Level::Warn;
        }
        if rest.starts_with("debug:") {
            return log::Level::Debug;
        }
    }
    log::Level::Info
}

fn validate_hello(result: &Value) -> Result<(), String> {
    match result.get("protocol").and_then(Value::as_u64) {
        Some(HOST_PROTOCOL) => Ok(()),
        Some(other) => Err(format!(
            "the engine host speaks protocol {other}; this app needs {HOST_PROTOCOL}"
        )),
        None => Err("the engine host hello did not name its protocol".into()),
    }
}

/// The `cancel` request that settles a timed-out request, or `None` when the
/// request carries no `progress_id` (hello, open, exports); the host can only
/// cancel work that named a progress id, and `session` may be empty for pool
/// work.
fn cancel_params(params: &Value) -> Option<Value> {
    let progress = params.get("progress_id").and_then(Value::as_str)?;
    if progress.is_empty() {
        return None;
    }
    let session = params.get("session").and_then(Value::as_str).unwrap_or("");
    Some(json!({"session": session, "progress_id": progress}))
}

impl HostManager {
    pub fn new(app: AppHandle<Wry>) -> Arc<Self> {
        Self::new_named(HostClient::Desktop(app), "host", HostMode::Editor, Arc::default(), Arc::default())
    }

    pub(crate) fn new_agent(launch: Launch, packs_root: PathBuf) -> Arc<Self> {
        Self::new_named(HostClient::Agent { launch, packs_root }, "agent", HostMode::Agent, Arc::default(), Arc::default())
    }

    /// A second host process for the render pool. It shares resolution, AI
    /// model configuration, and retouch cache directory with the interactive
    /// host but stays out of the UI's state stream.
    pub fn new_render_worker(&self) -> Arc<Self> {
        self.background_worker("pool-0", HostMode::Background)
    }

    pub fn new_trial_worker(&self, id: u64) -> Arc<Self> {
        self.background_worker("trial", HostMode::Trial(id))
    }

    fn background_worker(&self, label: &str, mode: HostMode) -> Arc<Self> {
        Self::new_named(
            self.client.clone(),
            label,
            mode,
            Arc::clone(&self.ai_models),
            // A comparison must neither populate nor prune the editor's
            // on-disk retouch cache. Its worker can reuse in-memory results.
            if matches!(mode, HostMode::Trial(_)) { Arc::default() } else { Arc::clone(&self.retouch_cache_dir) },
        )
    }

    fn new_named(
        client: HostClient,
        label: &str,
        mode: HostMode,
        ai_models: Arc<Mutex<Vec<crate::packs::ActiveAiModel>>>,
        retouch_cache_dir: Arc<Mutex<Option<PathBuf>>>,
    ) -> Arc<Self> {
        let (state_tx, _) = watch::channel(json!({"phase": "starting"}));
        Arc::new(Self {
            client,
            label: label.to_string(),
            mode,
            conn: tokio::sync::Mutex::new(None),
            pending: Mutex::new(Requests::default()),
            transition: tokio::sync::Mutex::new(()),
            stopping: tokio::sync::Mutex::new(()),
            next_id: AtomicU32::new(1),
            generation: AtomicU64::new(0),
            shutting_down: AtomicBool::new(false),
            stderr_tail: Mutex::new(VecDeque::new()),
            restarts: Mutex::new(Vec::new()),
            state_tx,
            launch: Mutex::new(None),
            profile_roots: Mutex::new(Vec::new()),
            ai_models,
            retouch_cache_dir,
        })
    }

    pub fn state(&self) -> Value {
        self.state_tx.borrow().clone()
    }
    pub fn is_busy(&self) -> bool { !self.pending.lock().unwrap_or_else(|e| e.into_inner()).0.is_empty() }

    pub fn set_profile_roots(&self, roots: Vec<String>) {
        *self.profile_roots.lock().unwrap_or_else(|e| e.into_inner()) = roots;
    }

    pub fn set_ai_models(&self, models: Vec<crate::packs::ActiveAiModel>) {
        *self.ai_models.lock().unwrap_or_else(|e| e.into_inner()) = models;
    }

    pub fn set_retouch_cache_dir(&self, dir: PathBuf) {
        *self.retouch_cache_dir.lock().unwrap_or_else(|e| e.into_inner()) = Some(dir);
    }

    fn resolve_worker_path(&self) -> Option<PathBuf> {
        let name = worker_exe_name();
        let candidates = [
            self.client.app().and_then(|app| app.path().resource_dir().ok()).map(|r| r.join("host").join(name)),
            self.launch.lock().unwrap_or_else(|e| e.into_inner()).as_ref().and_then(|l| l.program.parent().map(|d| d.join(name))),
            std::env::current_exe().ok().and_then(|p| p.parent().map(|d| d.join(name))),
        ];
        candidates.into_iter().flatten().find(|p| p.is_file())
    }

    pub fn ai_models_payload(&self) -> Value {
        let guard = self.ai_models.lock().unwrap_or_else(|e| e.into_inner());
        let mut map = serde_json::Map::new();
        for m in guard.iter() {
            let mut entry = serde_json::Map::new();
            entry.insert("path".into(), json!(m.path.to_string_lossy().into_owned()));
            entry.insert("backend".into(), json!(m.backend));
            if let Some(ref p) = m.precision {
                entry.insert("precision".into(), json!(p));
            }
            if let Some(ref cli) = m.cli_path {
                entry.insert("cli_path".into(), json!(cli.to_string_lossy().into_owned()));
            }
            if let Some(sz) = m.input_size {
                entry.insert("input_size".into(), json!(sz));
            }
            if let Some(mean) = m.mean {
                entry.insert("mean".into(), json!(mean));
            }
            if let Some(std) = m.std {
                entry.insert("std".into(), json!(std));
            }
            if let Some(ref act) = m.activation {
                entry.insert("activation".into(), json!(act));
            }
            entry.insert("pack_id".into(), json!(m.pack_id));
            map.insert(m.task.clone(), Value::Object(entry));
        }
        let mut payload = serde_json::Map::new();
        payload.insert("models".into(), Value::Object(map));
        if let Some(worker) = self.resolve_worker_path() {
            payload.insert("worker_path".into(), json!(worker.to_string_lossy().into_owned()));
        }
        Value::Object(payload)
    }

    fn holds_background_slot(&self) -> bool {
        matches!(self.mode, HostMode::Background | HostMode::Trial(_))
    }

    fn set_state(&self, v: Value) {
        if self.holds_background_slot() && self.shutting_down.load(Ordering::SeqCst) { return; }
        log::info!(target: "host", "{} state -> {}", self.label, v["phase"]);
        self.state_tx.send_replace(v.clone());
        if let Some(app) = self.client.app() {
            match self.mode {
                HostMode::Editor => { let _ = app.emit("host-state", v); }
                HostMode::Trial(id) if v["phase"] == "failed" => { let _ = app.emit("trial-failed", id); }
                _ => {}
            }
        }
    }

    pub fn diagnostics(&self) -> Value {
        let launch = self.launch.lock().unwrap_or_else(|e| e.into_inner()).clone();
        json!({
            "label": self.label,
            "pool_worker": self.mode != HostMode::Editor,
            "state": self.state(),
            "launch": launch.map(|l| json!({
                "program": l.program.display().to_string(),
                "args": l.args,
                "mock": l.mock,
                "origin": l.origin,
            })),
            "stderr_tail": self.stderr_tail.lock().unwrap_or_else(|e| e.into_inner()).iter().cloned().collect::<Vec<_>>(),
        })
    }

    /// Spawn the host and say hello. Errors land in the state, not the caller.
    /// Boxed: the exit watcher restarts through here, and a boxed future is
    /// what breaks the start → watcher → start type cycle.
    pub fn start(self: &Arc<Self>) -> Pin<Box<dyn Future<Output = ()> + Send + 'static>> {
        self.start_generation(None)
    }

    fn start_generation(self: &Arc<Self>, expected: Option<u64>) -> Pin<Box<dyn Future<Output = ()> + Send + 'static>> {
        let me = Arc::clone(self);
        Box::pin(async move {
            let _transition = me.transition.lock().await;
            if expected.is_some_and(|g| me.generation.load(Ordering::SeqCst) != g) { return; }
            me.start_inner().await
        })
    }

    async fn start_inner(self: &Arc<Self>) {
        if self.shutting_down.load(Ordering::SeqCst) { return; }
        let resolved = match &self.client {
            HostClient::Desktop(app) => resolve_launch(app),
            HostClient::Agent { launch, .. } => Ok(launch.clone()),
        };
        let launch = match resolved {
            Ok(l) => l,
            Err(reason) => {
                self.set_state(json!({"phase": "failed", "reason": reason, "detail": ""}));
                return;
            }
        };
        log::info!(target: "host", "launching {:?} {:?} ({})", launch.program, launch.args, launch.origin);
        *self.launch.lock().unwrap_or_else(|e| e.into_inner()) = Some(launch.clone());

        let generation = self.generation.fetch_add(1, Ordering::SeqCst) + 1;
        let shm = if !launch.mock && self.mode == HostMode::Editor {
            match ShmRing::create(&self.label, generation) {
                Ok(ring) => Some(Arc::new(ring)),
                Err(e) => {
                    log::warn!(target: "host", "shared memory ring unavailable, using pipe fallback: {e}");
                    None
                }
            }
        } else {
            None
        };

        let mut cmd = Command::new(&launch.program);
        cmd.args(&launch.args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .env_remove("CLEARROLL_SHM_NAME")
            .env_remove("CLEARROLL_SHM_PATH")
            .env_remove("SPEKTRALAB_SHM_NAME")
            .env_remove("SPEKTRALAB_SHM_PATH")
            .kill_on_drop(true);
        if let Some(ref ring) = shm {
            let (k, v) = ring.env_var();
            cmd.env(k, v);
        }
        if !launch.mock {
            let config = self.client.app().map(crate::diagnostics::configuration).unwrap_or_default();
            cmd.args(["--log-level", &config.level]);
            if self.mode != HostMode::Editor && self.client.app().is_some() {
                cmd.arg("--pipeline");
            }
            if config.per_node { cmd.env("SPEKTRAFILM_NODE_TIMINGS", "1"); }
            else { cmd.env_remove("SPEKTRAFILM_NODE_TIMINGS"); }
            if let Some(seg) = self.ai_models.lock().unwrap_or_else(|e| e.into_inner()).iter().find(|m| m.task == "subject-segmentation") {
                cmd.env("CLEARROLL_SEGMENTATION_MODEL", &seg.path);
                cmd.env("SPEKTRALAB_SEGMENTATION_MODEL", &seg.path);
            } else {
                cmd.env_remove("CLEARROLL_SEGMENTATION_MODEL");
                cmd.env_remove("SPEKTRALAB_SEGMENTATION_MODEL");
            }
            if let Some(cache_dir) = self.retouch_cache_dir.lock().unwrap_or_else(|e| e.into_inner()).clone() {
                cmd.env("CLEARROLL_RETOUCH_CACHE_DIR", cache_dir);
            } else {
                cmd.env_remove("CLEARROLL_RETOUCH_CACHE_DIR");
            }
        }
        #[cfg(windows)]
        {
            // CREATE_NO_WINDOW: the host is a console program; without this a
            // console window flashes up beside the app on every start.
            cmd.creation_flags(0x0800_0000);
        }
        #[cfg(target_os = "linux")]
        unsafe {
            // Ensure hard termination of the parent desktop process reaps host
            // children on Linux (`AGENTS.md §5`).
            const PR_SET_PDEATHSIG: i32 = 1;
            const SIGKILL: usize = 9;
            unsafe extern "C" {
                fn prctl(option: i32, arg2: usize, arg3: usize, arg4: usize, arg5: usize) -> i32;
            }
            cmd.pre_exec(|| {
                unsafe {
                    prctl(PR_SET_PDEATHSIG, SIGKILL, 0, 0, 0);
                }
                Ok(())
            });
        }
        let mut child: Child = match cmd.spawn() {
            Ok(c) => c,
            Err(e) => {
                self.set_state(json!({
                    "phase": "failed",
                    "reason": format!("could not start the engine host: {e}"),
                    "detail": launch.program.display().to_string(),
                }));
                return;
            }
        };
        #[cfg(windows)]
        child_job::assign(&child);
        let stdin = child.stdin.take().expect("piped stdin");
        let mut stdout = child.stdout.take().expect("piped stdout");
        let stderr = child.stderr.take().expect("piped stderr");
        let (stop, stop_requested) = oneshot::channel();
        let (exited, exit_received) = oneshot::channel();
        *self.conn.lock().await = Some(Conn { stdin, generation, stop, exited: exit_received });

        // stderr: a free-form log, one line per entry. Read raw bytes and decode
        // lossily so non-UTF-8 CRT/driver/GBK messages on Windows never abort
        // the reader task or close the host's stderr pipe.
        {
            let me = Arc::clone(self);
            tauri::async_runtime::spawn(async move {
                let mut reader = BufReader::new(stderr);
                let mut buf = Vec::with_capacity(256);
                const MAX_LINE_BYTES: usize = 64 * 1024;
                loop {
                    buf.clear();
                    match reader.read_until(b'\n', &mut buf).await {
                        Ok(0) => break,
                        Ok(_) => {
                            if buf.len() > MAX_LINE_BYTES {
                                buf.truncate(MAX_LINE_BYTES);
                            }
                            while matches!(buf.last(), Some(b'\n' | b'\r')) {
                                buf.pop();
                            }
                            let line = String::from_utf8_lossy(&buf).into_owned();
                            let level = classify_host_stderr(&line);
                            log::log!(target: "host", level, "[{}] {line}", me.label);
                            if me.client.app().is_none() {
                                eprintln!("{line}");
                            }
                            let mut tail = me.stderr_tail.lock().unwrap_or_else(|e| e.into_inner());
                            if tail.len() >= STDERR_TAIL {
                                tail.pop_front();
                            }
                            tail.push_back(line);
                        }
                        Err(e) => {
                            log::debug!(target: "host", "[{}] stderr reader stopped: {e}", me.label);
                            break;
                        }
                    }
                }
            });
        }

        // stdout: frames. A response settles its waiter; an event is emitted.
        {
            let me = Arc::clone(self);
            let shm_reader = shm.clone();
            tauri::async_runtime::spawn(async move {
                loop {
                    match framing::read_frame(&mut stdout).await {
                        Ok(Some((mut header, payload))) => {
                            let frame_payload = if payload.is_empty() {
                                if let Some(meta) = header.get("_shm").and_then(Value::as_object) {
                                    let slot = meta.get("slot").and_then(Value::as_u64);
                                    let len = meta.get("len").and_then(Value::as_u64);
                                    match (shm_reader.as_ref(), slot, len) {
                                        (Some(ring), Some(s), Some(l)) => match ring.take_lease(s as usize, l as usize) {
                                            Ok(lease) => {
                                                if let Some(obj) = header.as_object_mut() {
                                                    obj.remove("_shm");
                                                }
                                                FramePayload::Shm(lease)
                                            }
                                            Err(e) => {
                                                log::error!(target: "host", "shared memory lease failed: {e}");
                                                break;
                                            }
                                        },
                                        _ => {
                                            log::error!(target: "host", "host sent _shm descriptor without an active ring");
                                            break;
                                        }
                                    }
                                } else {
                                    FramePayload::Owned(payload)
                                }
                            } else {
                                FramePayload::Owned(payload)
                            };
                            me.dispatch(generation, header, frame_payload);
                        }
                        Ok(None) => break,
                        Err(e) => {
                            log::error!(target: "host", "protocol error reading the host: {e}");
                            break;
                        }
                    }
                }
                // A closed/corrupt protocol cannot complete pending work.
                // Reap the matching child so no abandoned leases remain.
                me.stop_generation(Some(generation)).await;
            });
        }

        // The exit watcher owns the child.
        {
            let me = Arc::clone(self);
            tauri::async_runtime::spawn(async move {
                let status = wait_child(child, stop_requested).await;
                let status = status.map(|s| s.to_string()).unwrap_or_else(|e| e.to_string());
                // Serialize against a request still writing its frame. It
                // must be registered before this generation is drained, and
                // no new request may attach to the already exited child.
                let mut connection = me.conn.lock().await;
                if connection.as_ref().is_some_and(|c| c.generation == generation) { *connection = None; }
                drop(connection);
                me.pending.lock().unwrap_or_else(|e| e.into_inner()).exited(generation, &format!("the engine host exited ({status})"));
                let _ = exited.send(());
                me.on_exit(generation, status).await;
            });
        }

        // A worker can be dismissed between the initial check and publishing
        // the connection. The watcher is installed now, so we can reap it.
        if self.holds_background_slot() && self.shutting_down.load(Ordering::SeqCst) {
            self.stop_child().await;
            return;
        }
        // hello
        match self.request_inner("hello", json!({}), Vec::new(), HELLO_TIMEOUT, None).await {
            Ok((header, _)) if header["ok"] == json!(true) => {
                if let Err(reason) = validate_hello(&header["result"]) {
                    self.fail_and_kill(reason).await;
                    return;
                }
                if let Some(ref ring) = shm {
                    ring.unlink_path();
                }
                let mut hello = header["result"].clone();
                if launch.mock {
                    hello["mock"] = json!(true);
                } else {
                    let ai_payload = self.ai_models_payload();
                    let requires_models = self.mode != HostMode::Editor && ai_payload["models"].as_object().is_some_and(|models| !models.is_empty());
                    let configuration = self
                        .request_inner("configure_ai_models", ai_payload.clone(), Vec::new(), Duration::from_secs(5), None)
                        .await;
                    if requires_models {
                        let result = match &configuration {
                            Ok((header, _)) => verify_ai_configuration(&ai_payload, header),
                            Err(error) => Err(error.message.clone()),
                        };
                        if let Err(reason) = result {
                            self.fail_and_kill(format!("could not configure render-pool AI models: {reason}")).await;
                            return;
                        }
                    }
                    match &configuration {
                        Ok((header, _)) => {
                            if header["ok"] != json!(true) {
                                let msg = header["error"]["message"].as_str().unwrap_or("unknown error");
                                log::warn!(target: "host", "[{}] configure_ai_models refused: {msg}", self.label);
                            } else if let Some(rt) = header["result"].get("ai_runtime") {
                                hello["ai_runtime"] = rt.clone();
                            }
                        }
                        Err(e) => {
                            log::warn!(target: "host", "[{}] configure_ai_models failed: {}", self.label, e.message);
                        }
                    }
                }
                self.set_state(json!({"phase": "ready", "hello": hello}));
            }
            Ok((header, _)) => {
                let msg = header["error"]["message"].as_str().unwrap_or("hello refused").to_string();
                self.fail_and_kill(format!("the engine host refused to start: {msg}")).await;
            }
            Err(e) => {
                // The exit watcher may already have reported the death.
                if self.generation.load(Ordering::SeqCst) == generation
                    && self.state()["phase"] != json!("failed")
                {
                    self.fail_and_kill(format!("the engine host did not answer: {}", e.message)).await;
                }
            }
        }
    }

    async fn fail_and_kill(self: &Arc<Self>, reason: String) {
        let detail = self.stderr_tail.lock().unwrap_or_else(|e| e.into_inner()).iter().cloned().collect::<Vec<_>>().join("\n");
        // Bump the generation first so the exit watcher does not restart it.
        self.generation.fetch_add(1, Ordering::SeqCst);
        self.stop_child().await;
        self.set_state(json!({"phase": "failed", "reason": reason, "detail": detail}));
    }

    fn dispatch(&self, generation: u64, header: Value, payload: FramePayload) {
        if let Some(id) = header.get("id").and_then(Value::as_u64) {
            self.pending.lock().unwrap_or_else(|e| e.into_inner()).complete(generation, id as u32, Ok((header, payload)));
        } else if let Some(ev) = header.get("event").and_then(Value::as_str) {
            if generation != self.generation.load(Ordering::SeqCst) { return; }
            if ev == "log" {
                let msg = header["message"].as_str().unwrap_or("");
                match header["level"].as_str().unwrap_or("info") {
                    "error" => log::error!(target: "host", "{msg}"),
                    "warn" | "warning" => log::warn!(target: "host", "{msg}"),
                    _ => log::info!(target: "host", "{msg}"),
                }
            }
            if let Some(app) = self.client.app().filter(|_| !matches!(self.mode, HostMode::Trial(_))) {
                let _ = app.emit("host-event", header);
            }
        } else {
            log::warn!(target: "host", "frame with neither id nor event");
        }
    }

    async fn stop_child(&self) {
        self.stop_generation(None).await;
    }

    async fn stop_generation(&self, expected: Option<u64>) {
        // Reader EOF and a user restart may arrive together. A second stop
        // must wait for the first one's child to be reaped, even when that
        // first caller has already taken the connection out of the slot.
        let _stopping = self.stopping.lock().await;
        let mut current = self.conn.lock().await;
        if expected.is_some_and(|g| current.as_ref().map_or(true, |c| c.generation != g)) { return; }
        let connection = current.take();
        drop(current);
        if let Some(conn) = connection {
            let _ = conn.stop.send(());
            drop(conn.stdin);
            // The watcher releases this generation's leases only after wait.
            let _ = conn.exited.await;
        }
    }

    async fn on_exit(self: &Arc<Self>, generation: u64, status: String) {
        // Publish lifecycle state under the same lock as user restarts. A
        // superseded exit must not replace a new host's ready state with its
        // delayed restarting banner. The watcher already signalled/reaped
        // the child before entering here, so this cannot block stop_child.
        let transition = self.transition.lock().await;
        if self.generation.load(Ordering::SeqCst) != generation {
            return; // superseded (restart or fail_and_kill)
        }
        let reason = format!("the engine host exited ({status})");
        if self.shutting_down.load(Ordering::SeqCst) {
            // A clean quit is the expected end of a shutdown; do not report it
            // as a warning, and never restart it.
            log::info!(target: "host", "{reason}");
            return;
        }
        log::warn!(target: "host", "{reason}");
        if matches!(self.mode, HostMode::Trial(_)) {
            // Never replay a queued trial operation on a new generation.
            self.set_state(json!({"phase": "failed", "reason": reason}));
            return;
        }
        let attempt = {
            let mut r = self.restarts.lock().unwrap_or_else(|e| e.into_inner());
            let now = Instant::now();
            r.retain(|t| now.duration_since(*t) < RESTART_WINDOW);
            r.push(now);
            r.len()
        };
        if attempt > MAX_RESTARTS {
            let detail = self.stderr_tail.lock().unwrap_or_else(|e| e.into_inner()).iter().cloned().collect::<Vec<_>>().join("\n");
            self.set_state(json!({
                "phase": "failed",
                "reason": format!("{reason}; it was restarted {MAX_RESTARTS} times and keeps failing"),
                "detail": detail,
            }));
            return;
        }
        self.set_state(json!({"phase": "restarting", "reason": reason, "attempt": attempt}));
        drop(transition);
        tokio::time::sleep(Duration::from_millis(400 * attempt as u64)).await;
        self.start_generation(Some(generation)).await;
    }

    /// Restart on request (menu: Restart Render Service). Resets the budget.
    pub async fn restart(self: &Arc<Self>) {
        let _transition = self.transition.lock().await;
        self.restarts.lock().unwrap_or_else(|e| e.into_inner()).clear();
        self.generation.fetch_add(1, Ordering::SeqCst);
        self.stop_child().await;
        self.set_state(json!({"phase": "restarting", "reason": "restart requested", "attempt": 0}));
        self.start_inner().await;
    }

    pub async fn shutdown(&self) {
        self.shutting_down.store(true, Ordering::SeqCst);
        // A background reservation must outlive startup, even if Esc arrives
        // while spawn has not yet published a connection. Interrupt a pending
        // handshake before waiting for the launch transition to complete.
        let _startup = if self.holds_background_slot() {
            if self.state()["phase"] == "starting" { self.stop_child().await; }
            Some(self.transition.lock().await)
        } else {
            None
        };
        let _ = tokio::time::timeout(
            Duration::from_secs(2),
            self.request_inner("shutdown", json!({}), Vec::new(), Duration::from_secs(2), None),
        )
        .await;
        self.stop_child().await;
        // Publish a terminal phase so any concurrent readiness waiter unblocks
        // immediately instead of hanging for the full 60 s startup timeout.
        // The desktop UI has no error to display on an intentional exit.
        self.state_tx.send_replace(json!({"phase": "stopped"}));
        log::info!(target: "host", "{} state -> stopped (shutdown)", self.label);
    }

    /// A request from the webview: waits for the host to be ready first, so a
    /// call made during a restart lands on the new host instead of failing.
    pub async fn request(&self, method: &str, params: Value, payload: Vec<u8>, timeout: Duration,
                         lease: Option<crate::workspace::Guard>) -> Reply {
        let lease = lease.map(Arc::new);
        let mut rx = self.state_tx.subscribe();
        let ready = tokio::time::timeout(Duration::from_secs(60), async {
            loop {
                let phase = rx.borrow().get("phase").and_then(Value::as_str).unwrap_or("").to_string();
                match phase.as_str() {
                    "ready" => return Ok(()),
                    "failed" | "stopped" => return Err(HostError::new("not_running", "the engine host is not running")),
                    _ => {}
                }
                if rx.changed().await.is_err() {
                    return Err(HostError::new("not_running", "the engine host is gone"));
                }
            }
        })
        .await
        .unwrap_or_else(|_| Err(HostError::new("timeout", "the engine host did not become ready")));
        ready?;
        let job = matches!(method, "export_frame" | "export_cineon")
            && self.client.app().is_some_and(|app| crate::diagnostics::configuration(app).export_job_log);
        let snapshot = if job { Some(params.clone()) } else { None };
        let started = Instant::now();
        let (params, payload) = if params.get("look_lut").is_some() {
            let client = self.client.clone();
            let name = method.to_owned();
            tauri::async_runtime::spawn_blocking(move || {
                let mut params = params;
                let root = match client {
                    HostClient::Desktop(app) => crate::packs::packs_root(&app)?,
                    HostClient::Agent { packs_root, .. } => packs_root,
                };
                let rgb = crate::packs::render_lut(&root, &name, &mut params, &payload)?;
                Ok::<_, String>((params, rgb))
            }).await.map_err(|e| HostError::new("internal", e.to_string()))?
                .map_err(|e| HostError::new("bad_request", e))?
        } else {
            (params, payload)
        };
        let reply = self.request_inner(method, params, payload, timeout, lease.clone()).await;
        if let (Some(snapshot), Ok((header, _))) = (snapshot, &reply) {
            if header["ok"] == json!(true) {
                let result = header["result"].clone();
                let elapsed = started.elapsed().as_millis();
                // Saving the requested log is part of this job's completion.
                // A log failure must not hide a successfully written image.
                let log_result = tauri::async_runtime::spawn_blocking(move || crate::diagnostics::write_job_log(&result, &snapshot, elapsed)).await;
                if !matches!(log_result, Ok(Ok(()))) { log::warn!(target:"export", "Export succeeded but writing its job log failed: {log_result:?}"); }
            }
        }
        reply
    }

    async fn request_inner(&self, method: &str, params: Value, payload: Vec<u8>, timeout: Duration,
                           lease: Option<Arc<crate::workspace::Guard>>) -> Reply {
        let started = tokio::time::Instant::now();
        let deadline = started + timeout;
        let write_deadline = started + timeout.min(WRITE_TIMEOUT);
        let id = self.next_id.fetch_add(1, Ordering::SeqCst);
        let (tx, rx) = oneshot::channel();
        let mut params = params;
        if let Some(object) = params.as_object_mut() {
            // An explicit per-request list wins: batch exports go through pool
            // workers, whose own state is not the frame's.
            if !object.contains_key("profile_roots") {
                object.insert("profile_roots".into(), json!(self.profile_roots.lock().unwrap_or_else(|e| e.into_inner()).clone()));
            }
        }
        let cancel_target = cancel_params(&params);
        let frame = framing::encode(&json!({"id": id, "method": method, "params": params}), &payload);
        let generation;
        let write_error = {
            let mut guard = match tokio::time::timeout_at(write_deadline, self.conn.lock()).await {
                Ok(guard) => guard,
                // No bytes or pending operation exist yet for this request.
                Err(_) => {
                    log::warn!(target: "host", "[{}] {method} timed out waiting for connection lock", self.label);
                    return Err(HostError::new("timeout", "waiting to write to the engine host timed out"));
                }
            };
            let Some(conn) = guard.as_mut() else {
                return Err(HostError::new("not_running", "the engine host is not running"));
            };
            generation = conn.generation;
            // Capture the connection generation under the same lock as its
            // write. A restart cannot attach an old request to a new child.
            self.pending.lock().unwrap_or_else(|e| e.into_inner()).0.insert((conn.generation, id), Pending { waiter: tx, _lease: lease });
            write_frame(&mut conn.stdin, &frame, write_deadline).await.err()
        };
        if let Some(e) = write_error {
            // A partial frame may already have reached the child. Kill and
            // reap this generation; do not accidentally stop a new host.
            log::error!(target: "host", "[{}] writing {method} frame failed ({e}); stopping host generation {generation}", self.label);
            self.stop_generation(Some(generation)).await;
            let code = if e.kind() == std::io::ErrorKind::TimedOut { "timeout" } else { "host_exited" };
            return Err(HostError::new(code, format!("writing to the engine host failed: {e}")));
        }
        // Writing consumes the caller's original budget; it never starts a
        // second full timeout after a slow/large upload.
        match tokio::time::timeout_at(deadline, rx).await {
            Ok(Ok(reply)) => reply,
            Ok(Err(_)) => Err(HostError::new("host_exited", "the engine host went away")),
            Err(_) => {
                // The caller has stopped waiting, but the host is still
                // working through its one worker thread. Tell it to drop the
                // request so the next one is not stuck behind it.
                let has_cancel = cancel_target.is_some();
                log::warn!(target: "host", "[{}] {method} timed out after {} s (cancel_sent={has_cancel})", self.label, timeout.as_secs());
                if let Some(target) = cancel_target {
                    self.cancel_timed_out(generation, target).await;
                }
                Err(HostError::new("timeout", format!("{method} took longer than {} s", timeout.as_secs())))
            }
        }
    }

    /// Best-effort `cancel` for a request whose caller already timed out.
    /// Scoped strictly to `generation`; if writing the cancel frame fails or
    /// times out, partial bytes may have entered `stdin`, so tear down that
    /// generation rather than leaving the wire framing permanently desynced.
    async fn cancel_timed_out(&self, generation: u64, target: Value) {
        let id = self.next_id.fetch_add(1, Ordering::SeqCst);
        let frame = framing::encode(&json!({"id": id, "method": "cancel", "params": target}), &[]);
        let deadline = tokio::time::Instant::now() + Duration::from_millis(250);
        let write_err = {
            let Ok(mut guard) = tokio::time::timeout_at(deadline, self.conn.lock()).await else { return; };
            let Some(conn) = guard.as_mut() else { return; };
            if conn.generation != generation {
                return;
            }
            write_frame(&mut conn.stdin, &frame, deadline).await.err()
        };
        if let Some(e) = write_err {
            log::warn!(
                target: "host",
                "[{}] writing cancel frame failed ({e}); stopping host generation {generation}",
                self.label
            );
            self.stop_generation(Some(generation)).await;
        }
    }
}

fn env_first(primary: &str, legacy: &str) -> Option<String> {
    std::env::var(primary)
        .ok()
        .filter(|v| !v.is_empty())
        .or_else(|| std::env::var(legacy).ok().filter(|v| !v.is_empty()))
}

fn exe_name() -> &'static str {
    if cfg!(windows) {
        "clearroll-host.exe"
    } else {
        "clearroll-host"
    }
}

fn worker_exe_name() -> &'static str {
    if cfg!(windows) {
        "clearroll-inpaint-worker.exe"
    } else {
        "clearroll-inpaint-worker"
    }
}

fn legacy_exe_name() -> &'static str {
    if cfg!(windows) {
        "spektralab-host.exe"
    } else {
        "spektralab-host"
    }
}

fn host_binary_in(dir: &Path) -> Option<PathBuf> {
    let primary = dir.join(exe_name());
    if primary.is_file() {
        return Some(primary);
    }
    let legacy = dir.join(legacy_exe_name());
    if legacy.is_file() {
        return Some(legacy);
    }
    None
}

fn platform_dir() -> &'static str {
    if cfg!(windows) {
        "host-win-x64"
    } else {
        "host-linux-x64"
    }
}

fn launch_with_resources(program: PathBuf, resources: PathBuf, origin: &str) -> Launch {
    let mut args = vec!["--resources".to_string(), resources.display().to_string()];
    if let Some(device) = env_first("CLEARROLL_HOST_DEVICE", "SPEKTRALAB_HOST_DEVICE") {
        args.push("--device".into());
        args.push(device);
    }
    Launch { program, args, mock: false, origin: origin.into() }
}

fn launch_in_dir(dir: &Path, origin: &str) -> Option<Launch> {
    Some(launch_with_resources(host_binary_in(dir)?, dir.join("engine"), origin))
}

/// The headless launcher uses the existing agent overrides and packaged paths.
/// It never selects the development Node mock.
pub(crate) fn resolve_agent_launch() -> Result<Launch, String> {
    let exe = std::env::current_exe().map_err(|err| err.to_string())?;
    let exe_dir = exe.parent().ok_or("Application directory unavailable")?;
    let dir = env_first("CLEARROLL_HOST_DIR", "SPEKTRALAB_HOST_DIR").map(PathBuf::from);
    let dir = dir.as_deref().unwrap_or(exe_dir);
    let program = env_first("CLEARROLL_AGENT_HOST", "SPEKTRALAB_AGENT_HOST").map(PathBuf::from)
        .or_else(|| host_binary_in(dir)).ok_or_else(|| format!("Missing engine host in {}", dir.display()))?;
    let mut candidates = vec![dir.join("engine"), dir.join("host/engine")];
    #[cfg(target_os = "linux")]
    {
        let prefix = std::env::var_os("APPDIR").map(PathBuf::from).unwrap_or_else(|| PathBuf::from("/"));
        for name in ["clearroll", "ClearRoll", "app.clearroll.desktop", "spektralab", "SpektraLab", "app.spektralab.desktop"] {
            candidates.push(prefix.join("usr/lib").join(name).join("host/engine"));
        }
    }
    let resources = env_first("CLEARROLL_AGENT_RESOURCES", "SPEKTRALAB_AGENT_RESOURCES").map(PathBuf::from)
        .or_else(|| candidates.drain(..).find(|path| path.is_dir()))
        .ok_or("Engine resources are missing. Reinstall the complete application.")?;
    Ok(launch_with_resources(program, resources, "agent"))
}

fn checkout_launch(start: &Path, use_cmake_build: bool) -> Option<Launch> {
    for checkout in start.ancestors() {
        let build = checkout.join("build");
        if use_cmake_build {
            let engine = build.join("windows").join("engine");
            let resources = engine.join("resources");
            if resources.join("profiles").is_dir() && resources.join("vulkan").is_dir() {
                let host_dir = engine.join("host");
                let program = host_binary_in(&host_dir).or_else(|| {
                    ["Debug", "RelWithDebInfo", "Release", "MinSizeRel"].into_iter()
                        .find_map(|configuration| host_binary_in(&host_dir.join(configuration)))
                });
                if let Some(program) = program {
                    return Some(launch_with_resources(program, resources, "checkout CMake build"));
                }
            }
        }
        if let Some(staged) = launch_in_dir(&build.join(platform_dir()), "checkout build/") {
            return Some(staged);
        }
    }
    None
}

/// Where the host is, in order:
///
/// 1. `CLEARROLL_MOCK_HOST=1` (or `SPEKTRALAB_MOCK_HOST=1`) — the TypeScript mock
///    (`desktop/mock-host`), run with `node`; `CLEARROLL_MOCK_HOST_SCRIPT` overrides the script.
/// 2. `CLEARROLL_HOST_DIR` (or `SPEKTRALAB_HOST_DIR`) — a staged host directory (development).
/// 3. The bundled sidecar: `clearroll-host[.exe]` beside the app's own
///    executable (Tauri `externalBin`), resources at `<resource_dir>/host/engine`.
/// 4. For a Windows debug app, a checkout's CMake host under `build/windows/engine/host/`.
/// 5. A checkout's staged `build/host-<os>-x64/` above the executable.
///
/// Only bundled resources are passed at launch. Content-pack versions are
/// per-request inputs, so an active version cannot shadow a frame's pin.
pub fn resolve_launch<R: Runtime>(app: &AppHandle<R>) -> Result<Launch, String> {
    if env_first("CLEARROLL_MOCK_HOST", "SPEKTRALAB_MOCK_HOST").as_deref() == Some("1") {
        let script = env_first("CLEARROLL_MOCK_HOST_SCRIPT", "SPEKTRALAB_MOCK_HOST_SCRIPT")
            .map(PathBuf::from)
            .unwrap_or_else(|| {
                PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join("mock-host").join("main.ts")
            });
        let node = env_first("CLEARROLL_NODE", "SPEKTRALAB_NODE").unwrap_or_else(|| "node".into());
        return Ok(Launch {
            program: PathBuf::from(node),
            args: vec![script.display().to_string()],
            mock: true,
            origin: "CLEARROLL_MOCK_HOST".into(),
        });
    }
    if let Some(dir) = env_first("CLEARROLL_HOST_DIR", "SPEKTRALAB_HOST_DIR") {
        return launch_in_dir(Path::new(&dir), "CLEARROLL_HOST_DIR")
            .ok_or_else(|| format!("CLEARROLL_HOST_DIR={dir} has no {}", exe_name()));
    }
    let exe_dir = std::env::current_exe().ok().and_then(|p| p.parent().map(Path::to_path_buf));
    if let Some(dir) = &exe_dir {
        if let Some(program) = host_binary_in(dir) {
            let resources = app
                .path()
                .resource_dir()
                .map(|r| r.join("host").join("engine"))
                .unwrap_or_else(|_| dir.join("engine"));
            return Ok(launch_with_resources(program, resources, "bundled sidecar"));
        }
        if let Some(launch) = checkout_launch(dir, cfg!(all(windows, debug_assertions))) {
            return Ok(launch);
        }
    }
    Err(format!(
        "ClearRoll could not find its engine host ({}). Reinstall the app, or set CLEARROLL_HOST_DIR.",
        exe_name()
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn trial_does_not_inherit_editor_retouch_storage() {
        let launch = Launch { program: PathBuf::new(), args: vec![], mock: false, origin: "test".into() };
        let editor = HostManager::new_agent(launch, PathBuf::new());
        editor.set_retouch_cache_dir(PathBuf::from("editor-cache"));
        let worker = editor.new_render_worker();
        let trial = editor.new_trial_worker(1);
        editor.set_retouch_cache_dir(PathBuf::from("another-cache"));
        assert_eq!(*worker.retouch_cache_dir.lock().unwrap(), Some(PathBuf::from("another-cache")));
        assert!(trial.retouch_cache_dir.lock().unwrap().is_none());
    }

    #[tokio::test]
    async fn worker_close_waits_for_incomplete_startup_and_rejects_late_ready() {
        let launch = Launch { program: PathBuf::new(), args: vec![], mock: false, origin: "test".into() };
        let editor = HostManager::new_agent(launch, PathBuf::new());
        for worker in [editor.new_trial_worker(1), editor.new_render_worker()] {
            let launching = worker.transition.lock().await;
            let closing = worker.shutdown();
            tokio::pin!(closing);
            assert!(tokio::time::timeout(Duration::from_millis(20), &mut closing).await.is_err());
            assert!(worker.shutting_down.load(Ordering::SeqCst));
            worker.set_state(json!({"phase": "ready"}));
            assert_eq!(worker.state()["phase"], "starting");
            drop(launching);
            tokio::time::timeout(Duration::from_secs(1), closing).await.unwrap();
            assert_eq!(worker.state()["phase"], "stopped");
        }
    }

    #[tokio::test]
    async fn trial_exit_is_terminal_without_reusing_the_session_number() {
        let launch = Launch { program: PathBuf::new(), args: vec![], mock: false, origin: "test".into() };
        let editor = HostManager::new_agent(launch, PathBuf::new());
        let trial = editor.new_trial_worker(1);
        trial.on_exit(0, "test end".into()).await;
        assert_eq!(trial.state()["phase"], "failed");
        assert_eq!(trial.generation.load(Ordering::SeqCst), 0);
        assert_eq!(editor.state()["phase"], "starting");
    }

    #[tokio::test]
    async fn intentional_shutdown_is_terminal_without_reporting_failure() {
        let launch = Launch { program: PathBuf::new(), args: vec![], mock: false, origin: "test".into() };
        let host = HostManager::new_agent(launch, PathBuf::new());
        host.shutdown().await;
        assert_eq!(host.state()["phase"], "stopped");
        let request = host.request("hello", json!({}), vec![], Duration::from_secs(1), None);
        let result = tokio::time::timeout(Duration::from_secs(1), request).await.unwrap();
        assert!(matches!(result, Err(e) if e.code == "not_running"));
    }

    #[test]
    fn debug_checkout_uses_complete_cmake_build_before_staged_host() {
        use std::fs::{create_dir_all, remove_dir_all, write};

        let (root, _) = workspace();
        let app_dir = root.join("desktop/src-tauri/target/debug");
        let staged = root.join("build").join(platform_dir());
        let engine = root.join("build/windows/engine");
        let host_dir = engine.join("host");
        let resources = engine.join("resources");
        for dir in [&app_dir, &staged, &host_dir.join("Debug"), &resources.join("profiles")] {
            create_dir_all(dir).unwrap();
        }
        let staged_host = staged.join(exe_name());
        let multi_config_host = host_dir.join("Debug").join(exe_name());
        let single_config_host = host_dir.join(exe_name());
        write(&staged_host, []).unwrap();
        write(&multi_config_host, []).unwrap();

        assert_eq!(checkout_launch(&app_dir, true).unwrap().program, staged_host);
        create_dir_all(resources.join("vulkan")).unwrap();
        let launch = checkout_launch(&app_dir, true).unwrap();
        assert_eq!(launch.program, multi_config_host);
        assert_eq!(launch.args[0], "--resources");
        assert_eq!(Path::new(&launch.args[1]), resources);
        write(&single_config_host, []).unwrap();
        assert_eq!(checkout_launch(&app_dir, true).unwrap().program, single_config_host);
        assert_eq!(checkout_launch(&app_dir, false).unwrap().program, staged_host);
        remove_dir_all(root).unwrap();
    }

    #[test]
    fn classify_host_stderr_maps_current_and_legacy_prefixes() {
        assert_eq!(classify_host_stderr("clearroll-host error: boom"), log::Level::Error);
        assert_eq!(classify_host_stderr("clearroll-host warn: slow"), log::Level::Warn);
        assert_eq!(classify_host_stderr("clearroll-host warning: slow"), log::Level::Warn);
        assert_eq!(classify_host_stderr("clearroll-host debug: detail"), log::Level::Debug);
        assert_eq!(classify_host_stderr("clearroll-host info: ready"), log::Level::Info);
        assert_eq!(classify_host_stderr("spektralab-host error: old"), log::Level::Error);
        assert_eq!(classify_host_stderr("spektralab-host debug: old"), log::Level::Debug);
        assert_eq!(classify_host_stderr("vulkan dispatch: batched"), log::Level::Info);
    }

    #[test]
    fn hello_must_name_the_protocol_this_app_speaks() {
        assert!(validate_hello(&json!({"protocol": 1})).is_ok());
        assert_eq!(
            validate_hello(&json!({"protocol": 2})).unwrap_err(),
            "the engine host speaks protocol 2; this app needs 1"
        );
        assert_eq!(
            validate_hello(&json!({})).unwrap_err(),
            "the engine host hello did not name its protocol"
        );
        assert!(validate_hello(&json!({"protocol": "1"})).is_err());
    }

    #[test]
    fn render_pool_requires_the_configured_inpaint_tasks_before_ready() {
        let request = json!({"models": {
            "inpaint-fast": {"backend": "onnx"},
            "inpaint-smart": {"backend": "sd-worker"},
        }});
        let mut reply = json!({"ok": true, "result": {"ai_runtime": {
            "configured_tasks": ["inpaint-fast"], "smart_worker_configured": false,
        }}});
        assert_eq!(verify_ai_configuration(&request, &reply).unwrap_err(), "model for inpaint-smart was not registered");
        let runtime = &mut reply["result"]["ai_runtime"];
        runtime["configured_tasks"] = json!(["inpaint-fast", "inpaint-smart"]);
        assert_eq!(verify_ai_configuration(&request, &reply).unwrap_err(), "smart inpaint worker was not configured");
        reply["result"]["ai_runtime"]["smart_worker_configured"] = json!(true);
        assert!(verify_ai_configuration(&request, &reply).is_ok());
    }
    use crate::{agent_files, workspace::Workspace};

    fn workspace() -> (PathBuf, Arc<Workspace>) {
        let root = std::env::temp_dir().join(format!("spk-host-lease-{}-{}", std::process::id(),
            std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos()));
        (root.clone(), Workspace::new(root))
    }

    #[tokio::test]
    async fn timeout_keeps_os_lease_until_native_completion() {
        let (root, workspace) = workspace();
        let (tx, rx) = oneshot::channel();
        let mut requests = Requests::default();
        requests.0.insert((4, 7), Pending { waiter: tx, _lease: Some(Arc::new(workspace.enter().unwrap())) });
        assert!(tokio::time::timeout(Duration::from_millis(5), rx).await.is_err());
        // The GUI has already received its timeout. Its actual native job is
        // still running and a second process must remain excluded.
        assert!(agent_files::acquire(&root).is_err());
        requests.complete(3, 7, Ok((json!({"ok":true}), vec![].into())));
        assert!(agent_files::acquire(&root).is_err());
        requests.complete(4, 7, Ok((json!({"ok":true}), vec![].into())));
        drop(agent_files::acquire(&root).unwrap());
        std::fs::remove_dir_all(root).unwrap();
    }

    #[tokio::test]
    async fn partial_write_times_out_without_releasing_the_operation() {
        let (root, workspace) = workspace();
        let (tx, rx) = oneshot::channel();
        drop(rx);
        let mut requests = Requests::default();
        requests.0.insert((5, 3), Pending { waiter: tx, _lease: Some(Arc::new(workspace.enter().unwrap())) });
        // The peer remains alive but never drains its eight-byte pipe. This
        // reproduces a stalled child, including the dangerous partial frame.
        let (mut writer, mut peer) = tokio::io::duplex(8);
        let error = write_frame(&mut writer, &[7; 128], tokio::time::Instant::now() + Duration::from_millis(5)).await.unwrap_err();
        assert_eq!(error.kind(), std::io::ErrorKind::TimedOut);
        let mut received = [0; 8];
        tokio::io::AsyncReadExt::read_exact(&mut peer, &mut received).await.unwrap();
        assert_eq!(received, [7; 8]);
        assert!(agent_files::acquire(&root).is_err());
        // The write failure itself is not completion. Production kills and
        // waits for the child before calling this generation-exit boundary.
        requests.exited(5, "partial writer's child was reaped");
        drop(agent_files::acquire(&root).unwrap());
        std::fs::remove_dir_all(root).unwrap();
    }

    #[tokio::test]
    async fn old_generation_exit_does_not_release_new_host_work() {
        let (root, workspace) = workspace();
        let mut requests = Requests::default();
        let (old_tx, old_rx) = oneshot::channel();
        let (new_tx, mut new_rx) = oneshot::channel();
        requests.0.insert((11, 1), Pending { waiter: old_tx, _lease: Some(Arc::new(workspace.enter().unwrap())) });
        requests.0.insert((12, 1), Pending { waiter: new_tx, _lease: Some(Arc::new(workspace.enter().unwrap())) });
        drop(old_rx); // receiver cancellation must not release its job
        assert!(agent_files::acquire(&root).is_err());
        requests.exited(11, "old host was reaped");
        assert_eq!(requests.0.len(), 1);
        assert!(new_rx.try_recv().is_err());
        assert!(agent_files::acquire(&root).is_err());
        // Late output from the old process must not settle the new request.
        requests.complete(11, 1, Ok((json!({"ok":true}), vec![].into())));
        assert!(new_rx.try_recv().is_err());
        requests.exited(12, "new host was reaped");
        assert_eq!(new_rx.await.unwrap().unwrap_err().code, "host_exited");
        drop(agent_files::acquire(&root).unwrap());
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    #[ignore = "child process fixture for stop_reaps_child_before_releasing_leases"]
    fn sleeping_child_fixture() { std::thread::sleep(Duration::from_secs(60)); }

    #[tokio::test]
    async fn stop_reaps_child_before_releasing_leases() {
        let (root, workspace) = workspace();
        let (tx, rx) = oneshot::channel();
        drop(rx);
        let mut requests = Requests::default();
        requests.0.insert((9, 2), Pending { waiter: tx, _lease: Some(Arc::new(workspace.enter().unwrap())) });
        let mut command = Command::new(std::env::current_exe().unwrap());
        command.args(["--exact", "host::tests::sleeping_child_fixture", "--ignored"])
            .stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).kill_on_drop(true);
        #[cfg(windows)] command.creation_flags(0x0800_0000);
        let child = command.spawn().unwrap();
        let (stop, stopped) = oneshot::channel();
        let task = tokio::spawn(wait_child(child, stopped));
        assert!(agent_files::acquire(&root).is_err());
        stop.send(()).unwrap();
        let status = tokio::time::timeout(Duration::from_secs(5), task).await.unwrap().unwrap().unwrap();
        assert!(!status.success());
        assert!(agent_files::acquire(&root).is_err());
        requests.exited(9, "wait confirmed child termination");
        drop(agent_files::acquire(&root).unwrap());
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn worker_binary_name_matches_platform() {
        if cfg!(windows) {
            assert_eq!(worker_exe_name(), "clearroll-inpaint-worker.exe");
        } else {
            assert_eq!(worker_exe_name(), "clearroll-inpaint-worker");
        }
    }

    #[test]
    fn a_timed_out_request_names_a_cancel_target_only_with_a_progress_id() {
        assert_eq!(
            cancel_params(&json!({"session": "s", "progress_id": "p"})),
            Some(json!({"session": "s", "progress_id": "p"}))
        );
        assert_eq!(cancel_params(&json!({"session": "s"})), None);
        assert_eq!(cancel_params(&json!({"progress_id": ""})), None);
        // Pool work passes an empty session; the host still accepts it.
        assert_eq!(
            cancel_params(&json!({"progress_id": "p"})),
            Some(json!({"session": "", "progress_id": "p"}))
        );
    }

    #[cfg(windows)]
    #[test]
    fn windows_job_object_initializes_with_expected_abi_size() {
        #[cfg(target_pointer_width = "64")]
        assert_eq!(std::mem::size_of::<child_job::JobObjectExtendedLimitInformation>(), 144);
        assert!(child_job::init_job().is_some(), "CreateJobObjectW / SetInformationJobObject should succeed");
    }
}
