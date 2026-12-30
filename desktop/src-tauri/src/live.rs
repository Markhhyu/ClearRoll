//! Single local mailbox shared by the installed CLI and the running desktop.
//! The desktop owns edits and the normal workspace lease. Never hold that
//! lease while waiting for a render or an editor save in the other process.
use crate::{agent_files, files, pairs, resolve_app_data_dir, source_revision};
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
const ACCESS_CHANGED: &str = "Agent access changed. Check live-state before retrying.";

// Settings replaces access.json atomically. Check both sides of the read so
// even a quick off/on cycle cannot re-authorize an earlier desktop request.
fn access_revision(root: &Path) -> Option<String> {
    let path = root.join("Agents/access.json");
    let stamp = source_revision::read(&path)?;
    (agent_files::enabled(root) && source_revision::read(&path).as_ref() == Some(&stamp))
        .then_some(stamp)
}

fn check_access(root: &Path, access: &str) -> Result<(), String> {
    if access_revision(root).as_deref() != Some(access) {
        return Err(ACCESS_CHANGED.into());
    }
    Ok(())
}

#[tauri::command]
pub fn desktop_check_access(app: AppHandle, access: String) -> Result<(), String> {
    check_access(&resolve_app_data_dir(&app)?, &access)
}

// Review entries can outlive a file replacement at the same path. Read only
// source metadata, never load or migrate a sidecar just to preview a rating.
fn review_source(path: &Path) -> Option<String> {
    if !path.is_absolute() {
        return None;
    }
    if files::is_image(path) {
        return source_revision::read(path);
    }
    if !pairs::is_pair(path) {
        return None;
    }
    let revision = source_revision::read(path)?;
    let pair = pairs::PairStore::load(path).ok()??;
    let mut stamp = revision.clone();
    for side in ["left", "right"] {
        stamp.push('|');
        if let Some(photo) = pair[side]["path"].as_str() {
            stamp.push_str(&source_revision::read(Path::new(photo))?);
        }
    }
    (source_revision::read(path)? == revision).then_some(stamp)
}

#[tauri::command]
pub async fn desktop_review_sources(
    app: AppHandle,
    access: String,
    paths: Vec<String>,
) -> Result<Vec<Option<String>>, String> {
    if paths.len() > 2000 {
        return Err("Select at most 2000 photos".into());
    }
    tauri::async_runtime::spawn_blocking(move || {
        let root = resolve_app_data_dir(&app)?;
        check_access(&root, &access)?;
        let stamps = paths.iter().map(|p| review_source(Path::new(p))).collect();
        check_access(&root, &access)?;
        Ok(stamps)
    })
    .await
    .map_err(|e| e.to_string())?
}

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
    let access = access_revision(root).ok_or("Agent access is disabled or unavailable")?;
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
    let msg = json!({"id":id, "name":name, "args":args, "expires":now()+5000, "access":access});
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
                check_access(root, &access)?;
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
    if !path.is_file() {
        return Ok(None);
    }
    fs::rename(path, dir.join(ACTIVE)).map_err(|e| e.to_string())?;
    let msg = read(&dir.join(ACTIVE), MAX_BYTES)?;
    if !msg["id"].is_string() {
        return Ok(None);
    }
    let access = msg["access"].as_str().unwrap_or_default();
    let validation = if msg["expires"].as_i64().unwrap_or_default() < now() {
        Err("Desktop request expired".into())
    } else {
        check_access(root, access).and_then(|()| {
            crate::agent::validate_live(msg["name"].as_str().ok_or("Missing tool")?, &msg["args"])
        })
    };
    if let Err(error) = validation {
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
    let active = read(&dir.join(ACTIVE), MAX_BYTES)?;
    let id = &active["id"];
    if !id.is_string() || response["id"] != *id {
        return Err("Stale desktop response".into());
    }
    let bytes = if check_access(root, active["access"].as_str().unwrap_or_default()).is_ok() {
        serde_json::to_vec(response).map_err(|e| e.to_string())?
    } else {
        json!({"id":id,"error":ACCESS_CHANGED})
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
    fn review_tracks_same_path_replacements_and_both_half_frame_sources() {
        let home = tempfile::tempdir().unwrap();
        let photo = home.path().join("frame.ARW");
        let other = home.path().join("other.jpg");
        let pair = home.path().join("strip.spektrapair");
        fs::write(&photo, b"raw").unwrap();
        fs::write(&other, b"jpg").unwrap();
        fs::write(&pair, json!({
            "folder":home.path(), "left":{"path":photo}, "right":{"path":other}
        }).to_string()).unwrap();
        let original = review_source(&photo).unwrap();
        let both = review_source(&pair).unwrap();
        assert_eq!(review_source(&pair).unwrap(), both);
        let replacement = home.path().join("new.ARW");
        fs::write(&replacement, b"raw").unwrap();
        fs::rename(replacement, &photo).unwrap();
        assert_ne!(review_source(&photo).unwrap(), original);
        assert_ne!(review_source(&pair).unwrap(), both);
        fs::remove_file(&other).unwrap();
        assert!(review_source(&pair).is_none());
        assert!(review_source(&other).is_none());
        fs::write(&pair, b"invalid").unwrap();
        assert!(review_source(&pair).is_none());
    }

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
    fn access_change_invalidates_queued_requests_and_active_replies() {
        let temp = tempfile::tempdir().unwrap();
        let root = temp.path();
        let dir = root.join("Agents");
        fs::create_dir(&dir).unwrap();
        let set_access = |enabled| {
            files::write_atomic(
                &dir.join("access.json"),
                json!({"enabled":enabled}).to_string().as_bytes(),
            )
            .unwrap();
        };
        for (active, reenable) in [(false, true), (true, true), (false, false), (true, false)] {
            set_access(true);
            std::thread::scope(|s| {
                let client = s.spawn(|| send(root, "live_state", &json!({})));
                for _ in 0..200 {
                    if dir.join(REQUEST).exists() {
                        break;
                    }
                    std::thread::sleep(Duration::from_millis(10));
                }
                let before = active.then(|| take(root).unwrap().unwrap());
                set_access(false);
                if reenable {
                    set_access(true);
                }
                let late = take(root).unwrap();
                if let Some(q) = before.or_else(|| late.clone()) {
                    reply(root, &json!({"id":q["id"],"result":{"count":42}})).unwrap();
                }
                let result = client.join().unwrap();
                assert!(late.is_none(), "dispatched a request from a previous grant");
                assert_eq!(result.unwrap_err(), ACCESS_CHANGED);
            });
            assert!(!dir.join(ACTIVE).exists() && !dir.join(RESPONSE).exists());
        }
    }

    #[test]
    fn live_access_expiry_and_cleanup() {
        let temp = tempfile::tempdir().unwrap();
        let root = temp.path();
        let dir = root.join("Agents");
        fs::create_dir(&dir).unwrap();
        assert!(send(root, "live_state", &json!({})).is_err());
        fs::write(dir.join("access.json"), r#"{"enabled":true}"#).unwrap();
        let access = access_revision(root).unwrap();
        for (expires, stamp, error) in [
            (1, json!(access), "Desktop request expired"),
            (now() + 5000, Value::Null, ACCESS_CHANGED),
        ] {
            let q = json!({"id":"old", "name":"live_state", "args":{}, "expires":expires, "access":stamp});
            fs::write(dir.join(REQUEST), q.to_string()).unwrap();
            assert!(take(root).unwrap().is_none());
            assert_eq!(read(&dir.join(RESPONSE), MAX_BYTES).unwrap(), json!({"id":"old", "error":error}));
        }
        reply(root, &json!({"id":"old", "result":{"count":42}})).unwrap();
        assert_eq!(read(&dir.join(RESPONSE), MAX_BYTES).unwrap(), json!({"id":"old", "error":ACCESS_CHANGED}));
        std::thread::scope(|s| {
            let client = s.spawn(|| send(root, "live_state", &json!({})));
            for _ in 0..200 {
                if dir.join(REQUEST).exists() {
                    break;
                }
                std::thread::sleep(Duration::from_millis(10));
            }
            let q = take(root).unwrap().unwrap();
            assert_eq!(q["access"], access);
            assert!(take(root).unwrap().is_none());
            assert!(reply(root, &json!({"id":"wrong"})).is_err());
            reply(root, &json!({"id":q["id"],"result":{"count":42}})).unwrap();
            assert_eq!(client.join().unwrap().unwrap()["count"], 42);
        });
        assert!(!dir.join(ACTIVE).exists() && !dir.join(RESPONSE).exists());
    }
}
