//! Single local mailbox shared by the installed CLI and the running desktop.
//! The desktop owns edits and the normal workspace lease. Never hold that
//! lease while waiting for a render or an editor save in the other process.
use crate::{agent_files, files, resolve_app_data_dir};
use serde_json::{Value, json};
use std::{
    fs::{self, File},
    path::Path,
    time::{Duration, Instant},
};
use tauri::AppHandle;

const REQUEST: &str = "desktop-request.json";
const ACTIVE: &str = "desktop-active.json";
const RESPONSE: &str = "desktop-response.json";
const MAX_BYTES: usize = 2 * 1024 * 1024;

fn now() -> i64 {
    chrono::Utc::now().timestamp_millis()
}

fn read(path: &Path, limit: usize) -> Result<Value, String> {
    use std::io::Read;
    let mut buf = Vec::new();
    File::open(path)
        .map_err(|e| e.to_string())?
        .take((limit + 1) as u64)
        .read_to_end(&mut buf)
        .map_err(|e| e.to_string())?;
    if buf.len() > limit {
        return Err("Desktop message too large".into());
    }
    serde_json::from_slice(&buf).map_err(|e| e.to_string())
}

fn clear(dir: &Path) {
    for name in [REQUEST, ACTIVE, RESPONSE] {
        let _ = fs::remove_file(dir.join(name));
    }
}

pub(crate) fn send(root: &Path, name: &str, args: &Value) -> Result<Value, String> {
    if !agent_files::enabled(root) {
        return Err("Agent access is disabled".into());
    }
    let dir = root.join("Agents");
    let lock = File::options()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(dir.join("desktop.lock"))
        .map_err(|e| e.to_string())?;
    lock.try_lock()
        .map_err(|_| "Another desktop call is active")?;
    clear(&dir);
    let id = format!("{}-{}", std::process::id(), now());
    let msg = json!({"id":id, "name":name, "args":args, "expires":now()+5000});
    let bytes = serde_json::to_vec(&msg).map_err(|e| e.to_string())?;
    if bytes.len() > MAX_BYTES {
        return Err("Desktop request too large".into());
    }
    files::write_atomic(&dir.join(REQUEST), &bytes)?;
    let start = Instant::now();
    let result = loop {
        if dir.join(RESPONSE).exists() {
            break read(&dir.join(RESPONSE), 32 * 1024 * 1024).and_then(|mut r| {
                if r["id"] != id {
                    return Err("Mismatched desktop reply".into());
                }
                if let Some(err) = r["error"].as_str() {
                    return Err(err.into());
                }
                Ok(r["result"].take())
            });
        }
        if start.elapsed() > Duration::from_secs(5) && dir.join(REQUEST).exists() {
            break Err(
                "No response. Open the matching ClearRoll desktop with Agents enabled.".into(),
            );
        }
        if start.elapsed() > Duration::from_secs(120) {
            break Err("Desktop call timed out. Check live-state before retrying.".into());
        }
        std::thread::sleep(Duration::from_millis(25));
    };
    clear(&dir);
    result
}

fn take(root: &Path) -> Result<Option<Value>, String> {
    let dir = root.join("Agents");
    let path = dir.join(REQUEST);
    if !path.is_file() || !agent_files::enabled(root) {
        return Ok(None);
    }
    fs::rename(path, dir.join(ACTIVE)).map_err(|e| e.to_string())?;
    let msg = read(&dir.join(ACTIVE), MAX_BYTES)?;
    if msg["expires"].as_i64().unwrap_or_default() < now() {
        return Ok(None);
    }
    let name = msg["name"].as_str().ok_or("Missing tool")?;
    if let Err(error) = crate::agent::validate_live(name, &msg["args"]) {
        reply(root, &json!({"id":msg["id"],"error":error}))?;
        return Ok(None);
    }
    Ok(Some(msg))
}

#[tauri::command]
pub fn desktop_take(app: AppHandle) -> Result<Option<Value>, String> {
    take(&resolve_app_data_dir(&app)?)
}

fn reply(root: &Path, response: &Value) -> Result<(), String> {
    let dir = root.join("Agents");
    let id = read(&dir.join(ACTIVE), MAX_BYTES)?["id"].clone();
    if !id.is_string() || response["id"] != id {
        return Err("Stale desktop response".into());
    }
    let bytes = if agent_files::enabled(root) {
        serde_json::to_vec(response).map_err(|e| e.to_string())?
    } else {
        json!({"id":id,"error":"Agent access disabled"})
            .to_string()
            .into_bytes()
    };
    files::write_atomic(&dir.join(RESPONSE), &bytes)
}

#[tauri::command]
pub fn desktop_reply(app: AppHandle, response: Value) -> Result<(), String> {
    reply(&resolve_app_data_dir(&app)?, &response)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn validate_before_dispatch() {
        use crate::agent::validate_live;
        assert!(validate_live("live_grade", &json!({"exposure":-35})).is_ok());
        assert!(validate_live("live_grade", &json!({"autoPortrait":{}, "paths":["a"]})).is_ok());
        assert!(validate_live("live_grade", &json!({"autoPortrait":{"amount":101}})).is_err());
        assert!(
            validate_live(
                "live_grade",
                &json!({"portrait":{"x":50,"y":30,"width":25,"style":"fresh"}})
            )
            .is_ok()
        );
        assert!(
            validate_live(
                "live_grade",
                &json!({"portrait":{"x":101,"y":30,"width":25}})
            )
            .is_err()
        );
        assert!(validate_live("live_grade", &json!({"portrait":{"x":30,"y":30}})).is_err());
        assert!(validate_live("live_grade", &json!({"exposure":-301})).is_err());
        assert!(validate_live("live_grade", &json!({"personal":["relative.jpg"]})).is_err());
        assert!(validate_live("live_mark", &json!({"paths":["a"],"flag":"delete"})).is_err());
        assert!(validate_live("live_apply", &json!({"paths":["a"]})).is_err());
        assert!(validate_live("live_state", &json!({"unexpected":true})).is_err());
        assert!(validate_live("live_samples", &json!({"action":"tag","paths":["p"],"tag":"窗边"})).is_ok());
        assert!(validate_live("live_plan", &json!({"action":"import","restoreLinks":true})).is_ok());
        assert!(validate_live("live_plan", &json!({"action":"delete"})).is_err());
        assert!(validate_live("review_project", &json!({})).is_err());
    }

    #[test]
    fn live_access_expiry_and_cleanup() {
        let temp = tempfile::tempdir().unwrap();
        let root = temp.path();
        let dir = root.join("Agents");
        fs::create_dir(&dir).unwrap();
        assert!(send(root, "live_state", &json!({})).is_err());
        fs::write(dir.join("access.json"), r#"{"enabled":true}"#).unwrap();
        fs::write(dir.join(REQUEST), r#"{"expires":1}"#).unwrap();
        assert!(take(root).unwrap().is_none());
        std::thread::scope(|s| {
            let client = s.spawn(|| send(root, "live_state", &json!({})));
            for _ in 0..200 {
                if dir.join(REQUEST).exists() {
                    break;
                }
                std::thread::sleep(Duration::from_millis(10));
            }
            let q = take(root).unwrap().unwrap();
            assert!(take(root).unwrap().is_none());
            assert!(reply(root, &json!({"id":"wrong"})).is_err());
            reply(root, &json!({"id":q["id"],"result":{"count":42}})).unwrap();
            assert_eq!(client.join().unwrap().unwrap()["count"], 42);
        });
        assert!(!dir.join(ACTIVE).exists() && !dir.join(RESPONSE).exists());
    }
}
