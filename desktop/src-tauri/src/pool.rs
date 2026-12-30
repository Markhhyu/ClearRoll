//! pool.rs — single pipelined background render host serving concurrent lanes.
//!
//! Previously, spawning up to 4 separate `spektralab-host` child processes
//! multiplied Vulkan devices, shader caches, and GPU scratch allocations by
//! `N`. Instead, the pool now keeps **one** background `spektralab-host`
//! launched with `--pipeline` (parallel CPU RAW decode -> serialized single-GPU
//! Vulkan render -> parallel CPU encode/write) and multiplexes all logical
//! lanes over that single process, retaining 3x+ CPU overlap while cutting batch
//! VRAM footprint to 1x.

use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde_json::{json, Value};

use crate::host::HostManager;

/// Maximum logical pipeline lanes exposed to `runPooled`. Backed by 1 shared
/// GPU process.
pub const MAX_WORKERS: usize = 4;
const READY_TIMEOUT: Duration = Duration::from_secs(60);

struct Trial {
    id: u64,
    worker: Arc<HostManager>,
    stopping: bool,
}

struct PoolInner {
    host: Option<Arc<HostManager>>,
    lanes: usize,
    // Trials need stateful sessions, so they cannot borrow a batch lane
    // (even between two frames). Never expose this worker via worker(0).
    trial: Option<Trial>,
    serial: u64,
    draining: usize,
    closing: bool,
}

pub struct HostPool {
    inner: Mutex<PoolInner>,
    /// Serialises `ensure` calls so concurrent callers reuse the same shared
    /// background host rather than spawning duplicates.
    gate: tokio::sync::Mutex<()>,
}

impl HostPool {
    pub fn new() -> Arc<Self> {
        Arc::new(Self {
            inner: Mutex::new(PoolInner {
                host: None, lanes: 0, trial: None, serial: 0, draining: 0, closing: false,
            }),
            gate: tokio::sync::Mutex::new(()),
        })
    }

    fn snapshot(&self) -> (Option<Arc<HostManager>>, usize) {
        let guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        (guard.host.clone(), guard.lanes)
    }

    fn states_of(host: Option<&Arc<HostManager>>, lanes: usize) -> Value {
        let Some(manager) = host else {
            return json!({ "workers": 0, "max": MAX_WORKERS, "processes": 0, "states": [] });
        };
        let busy = manager.is_busy();
        let state = manager.state();
        let diagnostics = manager.diagnostics();
        let states: Vec<Value> = (0..lanes)
            .map(|index| {
                json!({
                    "index": index,
                    "busy": busy,
                    "state": state,
                    "diagnostics": diagnostics,
                })
            })
            .collect();
        json!({
            "workers": lanes,
            "max": MAX_WORKERS,
            "processes": 1,
            "states": states,
        })
    }

    pub fn states(&self) -> Value {
        let (host, lanes) = self.snapshot();
        Self::states_of(host.as_ref(), lanes)
    }

    pub fn worker(&self, index: usize) -> Option<Arc<HostManager>> {
        let (host, lanes) = self.snapshot();
        if index < lanes { host } else { None }
    }

    /// Reserve the entire background slot. Return immediately so Esc can
    /// release it even while the worker is still starting up.
    pub fn begin_trial(&self, interactive: &HostManager) -> Result<u64, String> {
        let _gate = self.gate.try_lock().map_err(|_| "background host busy")?;
        let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        if guard.host.is_some() || guard.trial.is_some() || guard.draining != 0 || guard.closing {
            return Err("background host busy".into());
        }
        guard.serial = guard.serial.checked_add(1).ok_or("no trial ids")?;
        let id = guard.serial;
        let worker = interactive.new_trial_worker(id);
        guard.trial = Some(Trial { id, worker: Arc::clone(&worker), stopping: false });
        tauri::async_runtime::spawn(worker.start());
        Ok(id)
    }

    pub fn trial_worker(&self, id: u64) -> Option<Arc<HostManager>> {
        let guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        guard.trial.as_ref().filter(|t| t.id == id && !t.stopping && !guard.closing).map(|t| Arc::clone(&t.worker))
    }

    /// Only main-window destruction may end a trial without its own id.
    pub async fn end_trial(&self, id: Option<u64>) {
        // A batch startup may own the gate for a minute. Do not wait for
        // its handshake on an ordinary window close or a retired request.
        {
            let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
            if id.is_none() { guard.closing = true; }
            if guard.trial.is_none() { return; }
        }
        let _gate = self.gate.lock().await;
        let worker = {
            let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
            let Some(trial) = guard.trial.as_mut() else { return; };
            if id.is_some_and(|key| key != trial.id) { return; }
            trial.stopping = true;
            Arc::clone(&trial.worker)
        };
        worker.shutdown().await;
        self.inner.lock().unwrap_or_else(|e| e.into_inner()).trial = None;
    }

    /// Make sure the shared pipelined background host is running with `count`
    /// logical lanes.
    pub async fn ensure(self: &Arc<Self>, interactive: &HostManager, count: usize) -> Result<Value, String> {
        let count = count.clamp(1, MAX_WORKERS);
        let _gate = self.gate.lock().await;
        let (previous, _) = self.snapshot();
        if let Some(failed) = previous.filter(|host| host.state()["phase"] == "failed") {
            self.retire(Some(&failed), Duration::from_secs(2)).await;
        }
        let manager = {
            let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
            if guard.trial.is_some() || guard.draining != 0 || guard.closing {
                return Err("background host unavailable".into());
            }
            let manager = match guard.host.clone() {
                Some(live) => live,
                None => {
                    let created = interactive.new_render_worker();
                    tauri::async_runtime::spawn(created.start());
                    guard.host = Some(Arc::clone(&created));
                    created
                }
            };
            guard.lanes = guard.lanes.max(count);
            manager
        };

        let deadline = Instant::now() + READY_TIMEOUT;
        loop {
            let phase = manager.state();
            match phase.get("phase").and_then(Value::as_str).unwrap_or("") {
                "ready" => return Ok(self.states()),
                "failed" | "stopped" => {
                    self.retire(Some(&manager), Duration::from_secs(2)).await;
                    let reason = phase
                        .get("reason")
                        .and_then(Value::as_str)
                        .unwrap_or("the engine host failed to start")
                        .to_string();
                    return Err(format!("pool worker failed to start: {reason}"));
                }
                _ if Instant::now() >= deadline => {
                    self.retire(Some(&manager), Duration::from_secs(2)).await;
                    return Err(format!("pool host did not become ready in {} s", READY_TIMEOUT.as_secs()));
                }
                _ => tokio::time::sleep(Duration::from_millis(25)).await,
            }
        }
    }

    /// Restart the shared background host after a crash, preserving the logical
    /// lane shape.
    pub async fn restart(&self, index: usize) -> Result<(), String> {
        let worker = self.worker(index).ok_or_else(|| format!("no pool worker {index}"))?;
        worker.restart().await;
        Ok(())
    }

    /// Stop the shared background host. `ensure` can start a fresh one later.
    pub async fn shutdown(self: &Arc<Self>) {
        self.retire(None, Duration::from_secs(5)).await;
    }

    async fn retire(self: &Arc<Self>, expected: Option<&Arc<HostManager>>, wait: Duration) {
        let host = {
            let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
            let Some(worker) = guard.host.as_ref() else { return };
            if expected.is_some_and(|h| !Arc::ptr_eq(h, worker)) { return; }
            guard.lanes = 0;
            guard.draining += 1;
            guard.host.take()
        };
        if let Some(worker) = host {
            // Preserve the caller's bounded wait. A slow shutdown still
            // owns the background slot until the child has actually exited.
            let pool = Arc::clone(self);
            let stop = tauri::async_runtime::spawn(async move {
                worker.shutdown().await;
                pool.inner.lock().unwrap_or_else(|e| e.into_inner()).draining -= 1;
            });
            let _ = tokio::time::timeout(wait, stop).await;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn editor() -> Arc<HostManager> {
        let launch = crate::host::Launch {
            program: Default::default(), args: vec![], mock: false, origin: "test".into(),
        };
        HostManager::new_agent(launch, Default::default())
    }

    #[tokio::test]
    async fn close_without_a_trial_does_not_wait_for_an_import() {
        let pool = HostPool::new();
        let starting = pool.gate.lock().await;
        tokio::time::timeout(Duration::from_millis(100), pool.end_trial(None)).await.unwrap();
        drop(starting);
        assert!(pool.begin_trial(&editor()).is_err());
    }

    #[tokio::test]
    async fn trial_never_uses_a_batch_worker_or_its_startup_and_drain_windows() {
        let pool = HostPool::new();
        let editor = editor();
        let gate = pool.gate.lock().await;
        assert!(pool.begin_trial(&editor).is_err());
        drop(gate);
        let worker = editor.new_render_worker();
        {
            let mut inner = pool.inner.lock().unwrap();
            inner.host = Some(Arc::clone(&worker));
            inner.lanes = 2;
        }
        assert!(pool.begin_trial(&editor).is_err());
        assert!(Arc::ptr_eq(&worker, &pool.worker(1).unwrap()));
        pool.retire(Some(&editor.new_render_worker()), Duration::ZERO).await;
        pool.end_trial(Some(1)).await;
        assert!(Arc::ptr_eq(&worker, &pool.worker(0).unwrap()));
        pool.shutdown().await;
        pool.inner.lock().unwrap().draining = 1;
        assert!(pool.begin_trial(&editor).is_err());
        assert!(pool.ensure(&editor, 1).await.is_err());
    }

    #[tokio::test]
    async fn failed_batch_start_leaves_room_for_a_trial_after_reaping() {
        let pool = HostPool::new();
        let editor = editor();
        // The fixture has no launch program, so startup must fail.
        let result = tokio::time::timeout(Duration::from_secs(5), pool.ensure(&editor, 2)).await.unwrap();
        assert!(result.unwrap_err().contains("failed to start"));
        assert!(pool.worker(0).is_none());
        let trial = pool.begin_trial(&editor).unwrap();
        pool.end_trial(Some(trial)).await;
    }

    #[tokio::test]
    async fn retired_ids_cannot_reach_a_reopened_trial_or_the_editor() {
        let pool = HostPool::new();
        let editor = editor();
        let first = pool.begin_trial(&editor).unwrap();
        assert!(pool.begin_trial(&editor).is_err());
        assert!(pool.ensure(&editor, 2).await.is_err());
        assert!(pool.worker(0).is_none());
        assert!(pool.restart(0).await.is_err());
        pool.shutdown().await;
        let old = pool.trial_worker(first).unwrap();
        assert!(!Arc::ptr_eq(&editor, &old));
        pool.end_trial(Some(first)).await;
        assert_eq!(old.state()["phase"], "stopped");
        let second = pool.begin_trial(&editor).unwrap();
        assert_ne!(first, second);
        let live = pool.trial_worker(second).unwrap();
        assert!(pool.trial_worker(first).is_none());
        pool.end_trial(Some(first)).await;
        assert!(Arc::ptr_eq(&live, &pool.trial_worker(second).unwrap()));
        pool.end_trial(None).await;
        assert_eq!(live.state()["phase"], "stopped");
        assert!(pool.trial_worker(second).is_none());
        assert!(pool.begin_trial(&editor).is_err());
    }

    #[test]
    fn empty_pool_reports_zero_processes_and_no_lanes() {
        let pool = HostPool::new();
        assert!(pool.worker(0).is_none());
        let state = pool.states();
        assert_eq!(state["workers"], 0);
        assert_eq!(state["processes"], 0);
        assert_eq!(state["max"], MAX_WORKERS);
        assert_eq!(state["states"].as_array().unwrap().len(), 0);
    }
}
