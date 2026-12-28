//! Narrow file service for the bundled CLI. Shares sidecar identity/migration
//! with the GUI; it never accepts an arbitrary write destination.
use crate::files::{self, SidecarStore};
use crate::packs::{self, PackRefInput};
use serde_json::{json, Value};
use std::fs::{self, File, OpenOptions};
use std::io::{BufRead, Write};
use std::path::{Path, PathBuf};
use tauri::AppHandle;

#[derive(Debug, Default, serde::Deserialize, serde::Serialize, PartialEq)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct RenderPreferences {
    pub(crate) recalculate_effects_after_crop: bool,
    pub(crate) di_blue_compensation: bool,
}
pub(crate) fn rendering_preferences(root: &Path) -> Result<RenderPreferences, String> {
    let bytes = match fs::read(root.join("Agents/rendering.json")) {
        Ok(bytes) => bytes,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(RenderPreferences::default()),
        Err(e) => return Err(format!("Cannot read saved rendering preferences: {e}")),
    };
    serde_json::from_slice(&bytes).map_err(|e| format!("Invalid saved rendering preferences: {e}"))
}

pub(crate) fn saved_recipes(root: &Path) -> Value {
    fs::read(root.join("Export/recipes.json")).ok()
        .and_then(|bytes| serde_json::from_slice(&bytes).ok()).unwrap_or(Value::Null)
}

fn write_journal(root: &Path, path: &Path) -> Result<(), String> {
    let journal = root.join("Agents/changed.json");
    let prior = fs::read(&journal)
        .ok()
        .and_then(|b| serde_json::from_slice::<Value>(&b).ok())
        .unwrap_or(Value::Null);
    let mut paths = prior["paths"].as_array().cloned().unwrap_or_default();
    let current = json!(path);
    paths.retain(|v| v != &current);
    paths.push(current);
    let overflow = prior["all"].as_bool().unwrap_or(false) || paths.len() > 64;
    if paths.len() > 64 {
        paths.drain(..paths.len() - 64);
    }
    let revision = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos()
        .to_string();
    let record = serde_json::to_vec(&json!({"paths": paths, "all": overflow, "revision": revision}))
        .map_err(|e| e.to_string())?;
    files::write_atomic(&journal, &record)
}

/// Called while holding the OS workspace lease, including by the native
/// agent. The GUI uses the journal to pick up external sidecar updates.
/// Returns Err only before any sidecar mutation; a committed sidecar with a
/// failed journal or readback is reported in the structured outcome.
pub(crate) fn save_agent_sidecar(
    root: &Path,
    store: &SidecarStore,
    path: &Path,
    value: &Value,
) -> Result<Value, String> {
    if !value.is_object() {
        return Err("Sidecar must be an object".into());
    }
    // A direct agent write can arrive without a prior read. Check the
    // current document before replacing it or publishing a journal entry.
    store.load(path)?;
    let mut expected = value.clone();
    expected["source"] = files::identity(path);
    let dest = store.save(path, value)?;
    let journal_path = root.join("Agents/changed.json");
    let mut outcome = json!({
        "path": dest.to_string_lossy(),
        "state": "saved",
        "sidecar": {
            "state": "saved",
            "path": dest.to_string_lossy(),
            "readBack": true,
        },
        "journal": {
            "state": "not_written",
            "path": journal_path.to_string_lossy(),
        },
    });
    let readback = fs::read(&dest)
        .ok()
        .and_then(|bytes| serde_json::from_slice::<Value>(&bytes).ok());
    match readback {
        Some(applied) if applied == expected => {}
        Some(_) => {
            outcome["state"] = json!("unknown");
            outcome["sidecar"]["state"] = json!("unknown");
            outcome["sidecar"]["readBack"] = json!(false);
            outcome["sidecar"]["error"] = json!("Saved sidecar readback did not match the committed edit");
            return Ok(outcome);
        }
        None => {
            outcome["state"] = json!("unknown");
            outcome["sidecar"]["state"] = json!("unknown");
            outcome["sidecar"]["readBack"] = json!(false);
            outcome["sidecar"]["error"] = json!("Cannot read back the saved sidecar");
            return Ok(outcome);
        }
    }
    match write_journal(root, path) {
        Ok(()) => {
            outcome["journal"]["state"] = json!("written");
        }
        Err(error) => {
            outcome["journal"]["state"] = json!("failed");
            outcome["journal"]["error"] = json!(error);
        }
    }
    Ok(outcome)
}
#[tauri::command]
pub fn agent_rendering_set(app: AppHandle, preferences: RenderPreferences) -> Result<(), String> {
    let root = crate::resolve_app_data_dir(&app)?;
    // Only app-wide booleans; no image/sidecar access and no workspace lease.
    files::write_atomic(&root.join("Agents/rendering.json"), &serde_json::to_vec(&preferences).map_err(|e| e.to_string())?)
}

pub fn data_dir() -> Result<PathBuf, String> {
    if let Some(root) = crate::test_data_root() { return Ok(root.join("data")); }
    #[cfg(windows)] let root = std::env::var_os("APPDATA").map(PathBuf::from);
    #[cfg(not(windows))] let root = std::env::var_os("XDG_DATA_HOME").map(PathBuf::from).or_else(|| std::env::var_os("HOME").map(|h| PathBuf::from(h).join(".local/share")));
    root.map(|p| p.join("app.clearroll.desktop")).ok_or_else(|| "Application data directory is unavailable".into())
}
pub fn enabled(root: &Path) -> bool {
    fs::read(root.join("Agents/access.json")).ok().and_then(|b| serde_json::from_slice::<Value>(&b).ok()).and_then(|v| v["enabled"].as_bool()).unwrap_or(false)
}
/// OS-owned lock: process exit releases it, including a killed CLI. No stale
/// PID guesses or deletion of another process's lease file.
pub fn acquire(root: &Path) -> Result<File, String> {
    fs::create_dir_all(root.join("Agents")).map_err(|e| e.to_string())?;
    let mut options = OpenOptions::new(); options.read(true).write(true).create(true).truncate(false);
    #[cfg(windows)] { use std::os::windows::fs::OpenOptionsExt; options.share_mode(0); }
    let file = options.open(root.join("Agents/workspace.lock")).map_err(|_| "An application batch or agent operation is running. Try again when it finishes.".to_string())?;
    #[cfg(unix)] {
        use std::os::fd::AsRawFd;
        unsafe extern "C" { fn flock(fd: i32, operation: i32) -> i32; }
        if unsafe { flock(file.as_raw_fd(), 2 | 4) } != 0 { return Err("An application batch or agent operation is running.".into()); }
    }
    Ok(file)
}
fn installed_path() -> Result<PathBuf, String> {
    let home = std::env::var_os(if cfg!(windows) {"USERPROFILE"} else {"HOME"}).ok_or("Home directory unavailable")?;
    Ok(PathBuf::from(home).join(".local/bin").join(if cfg!(windows) {"clearroll.cmd"} else {"clearroll"}))
}
fn legacy_installed_path() -> Result<PathBuf, String> {
    let home = std::env::var_os(if cfg!(windows) {"USERPROFILE"} else {"HOME"}).ok_or("Home directory unavailable")?;
    Ok(PathBuf::from(home).join(".local/bin").join(if cfg!(windows) {"spektralab.cmd"} else {"spektralab"}))
}
fn launcher() -> Result<PathBuf, String> {
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    let root = exe.parent().ok_or("Application directory unavailable")?;
    Ok(root.join(if cfg!(windows) { "clearroll-cli.exe" } else { "clearroll-cli" }))
}

pub fn status(root: &Path) -> Result<Value, String> {
    let cli = launcher()?;
    let installed = installed_path()?;
    Ok(json!({
        "enabled": enabled(root), "runtime_available": cli.is_file(),
        "executable": installed, "command": format!("\"{}\"", cli.display()),
        "mcp_config": {"mcpServers": {"clearroll": {"command": cli, "args": ["--mcp"]}}}
    }))
}
#[tauri::command]
pub fn agent_access_get(app: AppHandle) -> Result<Value, String> { status(&crate::resolve_app_data_dir(&app)?) }
#[tauri::command]
pub fn agent_access_set(app: AppHandle, enabled: bool) -> Result<Value, String> {
    let root=crate::resolve_app_data_dir(&app)?;
    files::write_atomic(&root.join("Agents/access.json"), &serde_json::to_vec(&json!({"enabled":enabled})).unwrap())?;
    status(&root)
}
const MARKER: &str = "ClearRoll managed CLI wrapper";
const LEGACY_MARKER: &str = "SpektraLab managed CLI wrapper";
fn is_managed_wrapper(text: &str) -> bool {
    text.contains(MARKER) || text.contains(LEGACY_MARKER)
}
fn write_wrapper(target: &Path, cli: &Path) -> Result<(), String> {
    let path = cli.to_string_lossy();
    let text = if cfg!(windows) {
        format!("@echo off\r\nsetlocal DisableDelayedExpansion\r\nrem {MARKER}\r\n\"{}\" %*\r\n", path.replace('%', "%%"))
    } else {
        format!("#!/bin/sh\n# {MARKER}\nexec '{}' \"$@\"\n", path.replace('\'', "'\\''"))
    };
    files::write_atomic(target, text.as_bytes())?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(target, fs::Permissions::from_mode(0o755)).map_err(|e| e.to_string())?;
    }
    Ok(())
}

pub(crate) fn refresh_managed_cli() -> Result<(), String> {
    let cli = launcher()?;
    if !cli.is_file() {
        return Ok(());
    }
    let target = installed_path()?;
    let current = match fs::read_to_string(&target) {
        Ok(text) => text,
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => return Ok(()),
        Err(err) => return Err(err.to_string()),
    };
    let former_script = cli.with_file_name("agents").join("agent.mjs");
    let path = former_script.to_string_lossy();
    let from_this_install = if cfg!(windows) {
        current.to_lowercase().contains(&path.replace('%', "%%").to_lowercase())
    } else {
        current.contains(&path.replace('\'', "'\\''"))
    };
    if is_managed_wrapper(&current) && from_this_install {
        write_wrapper(&target, &cli)?;
    }
    Ok(())
}

#[tauri::command]
pub fn agent_cli_install() -> Result<String,String> {
    let cli = launcher()?;
    if !cli.is_file() {
        return Err("This build does not include the agent runtime.".into());
    }
    let target = installed_path()?;
    if target.exists() && !is_managed_wrapper(&fs::read_to_string(&target).map_err(|e| e.to_string())?) {
        return Err("The command path contains another program; it was left unchanged.".into());
    }
    write_wrapper(&target, &cli)?;
    Ok(target.display().to_string())
}
#[tauri::command]
pub fn agent_cli_uninstall() -> Result<(),String> {
    let p=installed_path()?;
    if p.exists() {
        if !is_managed_wrapper(&fs::read_to_string(&p).map_err(|e|e.to_string())?){return Err("The command is not ClearRoll's; it was left unchanged.".into())}
        fs::remove_file(p).map_err(|e|e.to_string())?;
    }
    if let Ok(legacy) = legacy_installed_path() {
        if legacy.exists() {
            if let Ok(text) = fs::read_to_string(&legacy) {
                if is_managed_wrapper(&text) {
                    let _ = fs::remove_file(legacy);
                }
            }
        }
    }
    Ok(())
}
pub fn serve() -> i32 {
    let _ = crate::legacy_migration::migrate_default_app_dirs();
    let root=match data_dir(){Ok(p)=>p,Err(e)=>{eprintln!("{e}");return 1}};
    let store=SidecarStore{dir:root.join("Sidecars")}; let mut lease:Option<File>=None;
    for line in std::io::stdin().lock().lines() {
        let line=match line {Ok(s)=>s,Err(_)=>return 1};
        if line.len()>2*1024*1024 {return 2}
        let q:Value=match serde_json::from_str(&line){Ok(v)=>v,Err(_)=>{println!("{{\"ok\":false,\"error\":\"Invalid JSON\"}}");continue}};
        let method = q["method"].as_str().unwrap_or_default();
        let p = &q["params"];
        let result: Result<Value, Value> = if method == "creative" {
            if !enabled(&root) {
                Err(json!({"message": "Command line and agent access is off. Enable Settings > Agents.", "refused": true}))
            } else if lease.is_none() {
                Err(json!({"message": "A workspace operation lease is required", "refused": true}))
            } else {
                crate::agent::creative_call(&root, p)
            }
        } else {
            (|| -> Result<Value, String> {
                if method=="status" {let mut s=status(&root)?;s["appData"]=json!(root);return Ok(s)}
                if method=="end" {lease=None;return Ok(json!({}))}
                if !enabled(&root) {return Err("Command line and agent access is off. Enable Settings > Agents.".into())}
                if method=="begin" {if lease.is_some(){return Err("A workspace lease is already held".into())} lease=Some(acquire(&root)?);return Ok(json!({}))}
                if method=="live" && lease.is_none() {
                    return crate::agent::live_call(&root,p["name"].as_str().ok_or("Missing tool")?,&p["args"]);
                }
                if lease.is_none(){return Err("A workspace operation lease is required".into())}
                match method {
                    "track_export" => crate::agent::track_export(&root,p),
                    "rendering" => serde_json::to_value(rendering_preferences(&root)?).map_err(|e|e.to_string()),
                    "profile_stocks" => Ok(json!(packs::active_profile_stocks(&root.join("Packs"))?)),
                    "profile_roots" => {
                        let refs: Vec<PackRefInput> = serde_json::from_value(p["refs"].clone())
                            .map_err(|e| format!("Invalid profile pack references: {e}"))?;
                        // A recipe references at most one film and one paper.
                        if refs.len() > 2 { return Err("At most two profile pack references are allowed".into()); }
                        Ok(json!(packs::profile_roots(&root.join("Packs"), &refs)?))
                    }
                    "sidecar_load" => {
                        let path=PathBuf::from(p["path"].as_str().ok_or("Missing image path")?);
                        if !path.is_absolute()||!path.is_file()||(!files::is_image(&path)&&!crate::pairs::is_pair(&path)){return Err("An existing absolute image path is required".into())}
                        Ok(store.load(&path)?.unwrap_or(Value::Null))
                    }
                    "sidecar_save" => {
                        let path=PathBuf::from(p["path"].as_str().ok_or("Missing image path")?);
                        if !path.is_absolute()||!path.is_file()||(!files::is_image(&path)&&!crate::pairs::is_pair(&path)){return Err("An existing absolute image path is required".into())}
                        let token = p["token"].as_str().filter(|value| !value.is_empty());
                        if let Some(token) = token {
                            let candidate = p.get("candidate").cloned().unwrap_or(Value::Null);
                            if let Err(error) = crate::agent::binding::verify_token(&root, &path, token, &candidate) {
                                return Ok(json!({
                                    "state": "not_written",
                                    "code": "stale_preview",
                                    "error": error,
                                    "sidecar": {"state": "not_written"},
                                    "journal": {"state": "not_written"},
                                }));
                            }
                        }
                        Ok(match save_agent_sidecar(&root, &store, &path, &p["value"]) {
                            Ok(outcome) => outcome,
                            Err(error) => json!({
                                "state": "not_written",
                                "error": error,
                                "sidecar": {"state": "not_written"},
                                "journal": {"state": "not_written"},
                            }),
                        })
                    }
                    "compare_binding" => {
                        let path=PathBuf::from(p["path"].as_str().ok_or("Missing image path")?);
                        if !path.is_absolute()||!path.is_file()||(!files::is_image(&path)&&!crate::pairs::is_pair(&path)){return Err("An existing absolute image path is required".into())}
                        let candidate = p.get("candidate").cloned().unwrap_or(Value::Null);
                        let (token, binding) = if let Some(snapshot) = p.get("snapshot").filter(|value| value.is_object()) {
                            let binding = crate::agent::binding::compute_with_base(&root, &path, snapshot, &candidate)?;
                            (crate::agent::binding::token_for(&binding), binding)
                        } else {
                            crate::agent::binding::compute_from_disk(&root, &path, &candidate)?
                        };
                        Ok(json!({"token": token, "binding": binding}))
                    }
                    "binding_snapshot" => {
                        let path=PathBuf::from(p["path"].as_str().ok_or("Missing image path")?);
                        if !path.is_absolute()||!path.is_file()||(!files::is_image(&path)&&!crate::pairs::is_pair(&path)){return Err("An existing absolute image path is required".into())}
                        crate::agent::binding::snapshot_from_disk(&root, &path)
                    }
                    "verify_binding" => {
                        let path=PathBuf::from(p["path"].as_str().ok_or("Missing image path")?);
                        if !path.is_absolute()||!path.is_file()||(!files::is_image(&path)&&!crate::pairs::is_pair(&path)){return Err("An existing absolute image path is required".into())}
                        let token = p["token"].as_str().ok_or("Missing compare preview token")?;
                        let candidate = p.get("candidate").cloned().unwrap_or(Value::Null);
                        match crate::agent::binding::verify_token(&root, &path, token, &candidate) {
                            Ok(_) => Ok(json!({"ok": true})),
                            Err(error) => Ok(json!({"ok": false, "code": "stale_preview", "error": error})),
                        }
                    }
                    "recipes" => Ok(saved_recipes(&root)),
                    "export_target_check" => {
                        let target = PathBuf::from(p["target"].as_str().ok_or("Missing export target")?);
                        if !target.is_absolute() { return Err("Export target must be absolute".into()); }
                        let sources = p["sources"].as_array().ok_or("Missing protected sources")?;
                        let mut protected = Vec::new();
                        for source in sources {
                            let raw = source.as_str().ok_or("Invalid protected source")?;
                            let path = PathBuf::from(raw);
                            if !path.is_absolute() { return Err("Protected source must be absolute".into()); }
                            protected.push(path);
                        }
                        if protected.is_empty() { return Err("Missing protected sources".into()); }
                        let conflict = files::target_conflicts_source(&target, &protected)?;
                        Ok(json!({"conflict": conflict}))
                    }
                    _=>Err("Unknown agent file operation".into())
                }
            })().map_err(|message| json!({"message": message, "refused": true}))
        };
        let response=match result{Ok(v)=>json!({"id":q["id"],"ok":true,"result":v}),Err(e)=>json!({"id":q["id"],"ok":false,"error":e})};
        println!("{response}");let _=std::io::stdout().flush();
    }
    0
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rendering_defaults_only_when_absent_and_preserves_both_switches() {
        let root=std::env::temp_dir().join(format!("spk-agent-prefs-{}-{}",std::process::id(),std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos()));
        assert_eq!(rendering_preferences(&root).unwrap(),RenderPreferences::default());
        fs::create_dir_all(root.join("Agents")).unwrap();
        let file=root.join("Agents/rendering.json");
        fs::write(&file,br#"{"recalculateEffectsAfterCrop":true,"diBlueCompensation":true}"#).unwrap();
        assert_eq!(rendering_preferences(&root).unwrap(),RenderPreferences{recalculate_effects_after_crop:true,di_blue_compensation:true});
        for invalid in [br#"{"diBlueCompensation":false}"#.as_slice(),br#"{"recalculateEffectsAfterCrop":"yes","diBlueCompensation":false}"#.as_slice(),b"broken"] {
            fs::write(&file,invalid).unwrap();assert!(rendering_preferences(&root).is_err());
        }
        fs::remove_file(&file).unwrap();fs::create_dir(&file).unwrap();assert!(rendering_preferences(&root).is_err());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn journal_directory_fault_keeps_the_saved_sidecar_and_reports_it() {
        let root = std::env::temp_dir().join(format!(
            "spk-agent-journal-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        let photos = root.join("photos");
        fs::create_dir_all(&photos).unwrap();
        let image = photos.join("frame.png");
        fs::write(&image, b"fixture").unwrap();
        let agents = root.join("Agents");
        fs::create_dir_all(&agents).unwrap();
        fs::create_dir(agents.join("changed.json")).unwrap();
        let store = SidecarStore {
            dir: root.join("Sidecars"),
        };
        let value = json!({"schemaVersion": 3, "params": {"exposureCompensationEV": 0.5}});
        let outcome = save_agent_sidecar(&root, &store, &image, &value).unwrap();
        assert_eq!(outcome["state"], "saved");
        assert_eq!(outcome["sidecar"]["state"], "saved");
        assert_eq!(outcome["sidecar"]["readBack"], true);
        assert_eq!(outcome["journal"]["state"], "failed");
        assert!(outcome["journal"]["error"].is_string());
        let saved = store.load(&image).unwrap().unwrap();
        assert_eq!(saved["params"]["exposureCompensationEV"], 0.5);
        assert!(!image.with_file_name("frame.png.spektra.json").exists());
        let _ = fs::remove_dir_all(root);
    }
}
