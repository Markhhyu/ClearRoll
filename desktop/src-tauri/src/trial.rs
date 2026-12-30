//! Private, read-only film comparisons on the existing background slot.
use serde_json::{json, Value};
use std::sync::Arc;
use tauri::{ipc::Response, State};

use crate::{reply_bytes, timeout_of, AppState};

#[tauri::command]
pub(crate) fn trial_begin(state: State<'_, AppState>) -> Result<u64, String> {
    let _lease = state.workspace.enter()?;
    state.pool.begin_trial(&state.host)
}

fn subject_shape(shape: &Value) -> bool {
    shape["kind"] == "subject" || shape["kind"] == 2
}

fn active_subject(layer: &Value) -> bool {
    layer["enabled"] != false && (subject_shape(layer)
        || layer["components"].as_array().is_some_and(|parts| parts.iter().any(subject_shape)))
}

fn trial_params(method: &str, mut params: Value) -> Result<Value, String> {
    let fields = params.as_object_mut().ok_or("invalid trial parameters")?;
    match method {
        "open" | "render_view" => {
            if !fields.get("profile_roots").is_some_and(Value::is_array) {
                return Err("trial requires its own material roots".into());
            }
            fields.remove("retain_for_reverse");
            if method == "render_view" {
                if let Some(grade) = fields.get("adjustments") {
                    let local = grade["localAdjustments"].as_array().is_some_and(|layers| layers.iter().any(active_subject));
                    // PV1 ignores the optical list. The desktop always sends
                    // an explicit process version with both preview and ROI.
                    let optical = fields.get("process_version").and_then(Value::as_u64) != Some(1)
                        && grade["opticalDodgeBurn"].as_array().is_some_and(|layers|
                            layers.iter().any(|layer| layer["ev"].as_f64().unwrap_or(0.0) != 0.0 && active_subject(layer)));
                    if local || optical { return Err("subject mask requires a single-photo trial".into()); }
                }
                fields.insert("cache_display_frame".into(), json!(false));
            }
        }
        "retouch_sync" => {
            // Replay only sampled edits. Smart removal can spawn another
            // worker, and fast removal or protection can load a model.
            let ops = fields.get("ops").and_then(Value::as_array).ok_or("missing retouch stack")?;
            for op in ops {
                if op.get("enabled").and_then(Value::as_bool) == Some(false) { continue; }
                if !matches!(op.get("mode").and_then(Value::as_str), Some("clone" | "heal"))
                    || op.get("protectSubject").and_then(Value::as_bool).unwrap_or(false)
                    || op.get("protect_subject").and_then(Value::as_bool).unwrap_or(false)
                    || !op.get("source").is_some_and(Value::is_array)
                {
                    return Err("use single-photo trials for this retouch stack".into());
                }
            }
        }
        "hello" | "cancel" | "close" => {}
        _ => return Err("unavailable in a trial".into()),
    }
    Ok(params)
}

#[tauri::command]
pub(crate) async fn trial_request(
    state: State<'_, AppState>, id: u64, method: String, params: Value, timeout_ms: Option<u64>,
) -> Result<Response, String> {
    let params = trial_params(&method, params)?;
    let worker = state.pool.trial_worker(id).ok_or("expired trial")?;
    let lease = if method == "cancel" { None } else { Some(state.workspace.enter()?) };
    let reply = worker.request(&method, params.clone(), Vec::new(), timeout_of(timeout_ms), lease).await;
    // The worker can finish after Esc and after another sheet opened. Drop
    // the response before handing any pixels to the frame transport.
    if !state.pool.trial_worker(id).is_some_and(|current| Arc::ptr_eq(&worker, &current)) {
        return Err("expired trial".into());
    }
    Ok(reply_bytes(reply, &state.frame_transport, &method, &params))
}

#[tauri::command]
pub(crate) async fn trial_end(state: State<'_, AppState>, id: u64) -> Result<(), String> {
    state.pool.end_trial(Some(id)).await;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn trials_reject_subject_components_and_active_pv2_optical_masks() {
        let check = |grade, pv| trial_params("render_view",
            json!({"profile_roots": [], "process_version": pv, "adjustments": grade}));
        for shape in [json!({"kind": "subject", "invert": true}), json!({"kind": 2}),
                      json!({"kind": "radial", "components": [{"kind": "subject", "op": "union"}]})] {
            let mut optical = shape.clone();
            optical["ev"] = json!(-0.5);
            for pv in [1, 2] {
                assert!(check(json!({"localAdjustments": [shape]}), pv).is_err());
                assert_eq!(check(json!({"opticalDodgeBurn": [optical]}), pv).is_err(), pv == 2);
            }
            optical["ev"] = json!(0);
            let mut hidden = shape.clone();
            hidden["enabled"] = json!(false);
            assert!(check(json!({"localAdjustments": [hidden], "opticalDodgeBurn": [optical]}), 2).is_ok());
        }
    }

    #[test]
    fn comparisons_only_replay_active_sampled_edits_without_model_inference() {
        for op in [json!({"mode": "smart"}), json!({"mode": "fast"}), json!({"mode": "clone"}),
                   json!({"mode": "heal", "source": [0.1, 0.2], "protect_subject": true}),
                   json!({"mode": "heal", "source": [0.1, 0.2], "protectSubject": true})] {
            assert!(trial_params("retouch_sync", json!({"ops": [op]})).is_err());
        }
        let stack = json!({"ops": [{"mode": "smart", "enabled": false},
            {"mode": "clone", "source": [0.1, 0.2]}, {"mode": "heal", "source": [0.1, 0.2]}]});
        assert_eq!(trial_params("retouch_sync", stack.clone()).unwrap(), stack);
    }

    #[test]
    fn comparisons_do_not_retain_editor_frames_or_accept_export_commands() {
        for method in ["export_frame", "save", "shutdown", "set_params", "open_pair", "prefetch"] {
            assert!(trial_params(method, json!({})).is_err());
        }
        for method in ["render_view", "open"] {
            assert!(trial_params(method, json!({})).is_err());
            let params = trial_params(method, json!({"profile_roots": ["paper"], "retain_for_reverse": true,
                "cache_display_frame": true, "tier": "full"})).unwrap();
            assert_eq!(params["profile_roots"], json!(["paper"]));
            assert!(params.get("retain_for_reverse").is_none());
            if method == "render_view" {
                assert!(!crate::should_retain_frame_for_cache(method, &params, &json!({})));
            }
        }
    }
}
