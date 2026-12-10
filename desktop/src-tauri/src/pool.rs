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

struct PoolInner {
    host: Option<Arc<HostManager>>,
    lanes: usize,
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
            inner: Mutex::new(PoolInner { host: None, lanes: 0 }),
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

    /// Make sure the shared pipelined background host is running with `count`
    /// logical lanes.
    pub async fn ensure(&self, interactive: &HostManager, count: usize) -> Result<Value, String> {
        let count = count.clamp(1, MAX_WORKERS);
        let _gate = self.gate.lock().await;
        let manager = {
            let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
            let existing = guard.host.clone().filter(|host| {
                host.state().get("phase").and_then(Value::as_str) != Some("failed")
            });
            let manager = match existing {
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
                "failed" => {
                    let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
                    if guard.host.as_ref().is_some_and(|h| Arc::ptr_eq(h, &manager)) {
                        guard.host = None;
                        guard.lanes = 0;
                    }
                    let reason = phase
                        .get("reason")
                        .and_then(Value::as_str)
                        .unwrap_or("the engine host failed to start")
                        .to_string();
                    return Err(format!("pool worker failed to start: {reason}"));
                }
                _ if Instant::now() >= deadline => {
                    {
                        let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
                        if guard.host.as_ref().is_some_and(|h| Arc::ptr_eq(h, &manager)) {
                            guard.host = None;
                            guard.lanes = 0;
                        }
                    }
                    let _ = tokio::time::timeout(Duration::from_secs(2), manager.shutdown()).await;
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
    pub async fn shutdown(&self) {
        let host = {
            let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
            guard.lanes = 0;
            guard.host.take()
        };
        if let Some(worker) = host {
            let _ = tokio::time::timeout(Duration::from_secs(5), worker.shutdown()).await;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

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
