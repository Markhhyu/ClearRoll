use super::Failure;
use crate::{files, frame_transport::FramePayload, host, pairs};
use serde_json::{Value, json};
use std::{
    path::{Path, PathBuf},
    sync::Arc,
    time::Duration,
};
use tokio::runtime::Runtime;

pub(super) struct PhotoHost {
    runtime: Runtime,
    manager: Arc<host::HostManager>,
    packs_root: PathBuf,
}

impl PhotoHost {
    pub(super) fn stopped(&self) -> bool {
        self.manager.state()["phase"] != "ready"
    }

    pub(super) fn start(root: &Path) -> Result<Self, Failure> {
        let launch = host::resolve_agent_launch().map_err(Failure::failed)?;
        let runtime = Runtime::new().map_err(|err| Failure::failed(err.to_string()))?;
        let packs_root = root.join("Packs");
        let manager = host::HostManager::new_agent(launch, packs_root.clone());
        runtime.block_on(manager.start());
        let state = manager.state();
        if state["phase"] != "ready" {
            runtime.block_on(manager.shutdown());
            return Err(Failure::failed(
                state["reason"]
                    .as_str()
                    .unwrap_or("ClearRoll service exited."),
            ));
        }
        Ok(Self {
            runtime,
            manager,
            packs_root,
        })
    }

    pub(super) fn configure_retouch(&self, request: &Value) -> Result<(), Failure> {
        let tasks = super::retouch::model_tasks(&request["retouch"]);
        if tasks.is_empty() {
            return Ok(());
        }
        // The headless host has no desktop pack-change listener. Re-read
        // activation under the workspace lease, including removals on warm MCP.
        let mut models = crate::packs::active_ai_models(&self.packs_root);
        models.retain(|model| tasks.contains(&model.task.as_str()));
        self.manager.set_ai_models(models);
        self.request_with_timeout(
            "configure_ai_models",
            self.manager.ai_models_payload(),
            Duration::from_secs(10),
        )?;
        Ok(())
    }

    pub(super) fn probe(&self, path: &Path) -> Result<Value, Failure> {
        self.request("probe", json!({"path": path}))
    }

    pub(super) fn hello(&self) -> Value {
        self.manager.state()["hello"].clone()
    }

    pub(super) fn request(&self, method: &str, params: Value) -> Result<Value, Failure> {
        self.request_payload(method, params)
            .map(|(result, _)| result)
    }

    pub(super) fn request_payload(
        &self,
        method: &str,
        params: Value,
    ) -> Result<(Value, FramePayload), Failure> {
        self.request_with_timeout(method, params, Duration::from_secs(300))
    }

    pub(super) fn request_with_timeout(
        &self,
        method: &str,
        params: Value,
        timeout: Duration,
    ) -> Result<(Value, FramePayload), Failure> {
        let reply =
            self.runtime.block_on(
                self.manager
                    .request(method, params, Vec::new(), timeout, None),
            );
        self.reply(reply)
    }

    pub(super) fn request_with_payload(
        &self,
        method: &str,
        params: Value,
        payload: Vec<u8>,
        timeout: Duration,
    ) -> Result<Value, Failure> {
        let reply =
            self.runtime.block_on(
                self.manager
                    .request(method, params, payload, timeout, None),
            );
        self.reply(reply).map(|(result, _)| result)
    }

    fn reply(
        &self,
        reply: Result<(Value, FramePayload), host::HostError>,
    ) -> Result<(Value, FramePayload), Failure> {
        match reply {
            Ok((header, payload)) if header["ok"] == true => {
                Ok((header["result"].clone(), payload))
            }
            Ok((header, _)) => {
                let error = &header["error"];
                Err(Failure {
                    code: error["code"].as_str().map(str::to_owned),
                    ..Failure::failed(error["message"].as_str().unwrap_or("Service failed"))
                })
            }
            // A rejected LUT was never dispatched. Keep the MCP session alive
            // so the caller can reset the look or retry after installing it.
            Err(error) if error.code == "bad_request" => Err(Failure {
                code: Some("bad_request".into()),
                ..Failure::refused(error.message)
            }),
            Err(error) => {
                // Hold the caller's workspace lease until the child is reaped.
                self.runtime.block_on(self.manager.shutdown());
                Err(Failure {
                    code: Some(error.code),
                    ..Failure::failed(error.message)
                })
            }
        }
    }
}

impl Drop for PhotoHost {
    fn drop(&mut self) {
        let phase = self.manager.state()["phase"].clone();
        if phase != "failed" && phase != "stopped" {
            self.runtime.block_on(self.manager.shutdown());
        }
    }
}

pub(super) fn absolute_photo(raw: &str) -> Result<PathBuf, Failure> {
    let path = absolute(raw)?;
    if !path.is_file() || !(files::is_image(&path) || pairs::is_pair(&path)) {
        return Err(Failure::refused(
            "An existing absolute image path is required",
        ));
    }
    Ok(path)
}

pub(super) fn absolute(raw: &str) -> Result<PathBuf, Failure> {
    let path = if let Some(tail) = raw.strip_prefix("~/") {
        std::env::var_os("USERPROFILE")
            .or_else(|| std::env::var_os("HOME"))
            .map_or_else(
                || PathBuf::from(tail),
                |home| PathBuf::from(home).join(tail),
            )
    } else {
        PathBuf::from(raw)
    };
    std::path::absolute(path).map_err(|err| Failure::refused(err.to_string()))
}

pub(super) fn load_sidecar(root: &Path, path: &Path) -> Result<Value, Failure> {
    files::SidecarStore {
        dir: root.join("Sidecars"),
    }
    .load(path)
    .map(|value| value.unwrap_or(Value::Null))
    .map_err(Failure::refused)
}

pub(super) fn state(raw: &Value) -> &str {
    raw["state"]
        .as_str()
        .or_else(|| {
            raw["state"]
                .as_object()
                .and_then(|fields| fields.keys().next())
                .map(String::as_str)
        })
        .filter(|state| matches!(*state, "unprocessed" | "processed" | "stale"))
        .unwrap_or("unprocessed")
}

pub(super) fn describe(raw: &Value, edit: &Value, path: &Path, mut info: Value) -> Value {
    info["path"] = json!(path);
    info["state"] = json!(state(raw));
    info["noFilm"] = edit["noFilm"].clone();
    info["film"] = edit["params"]["filmStock"].clone();
    info["paper"] = if edit["params"]["scanFilm"] == true {
        Value::Null
    } else {
        edit["params"]["printStock"].clone()
    };
    info
}
