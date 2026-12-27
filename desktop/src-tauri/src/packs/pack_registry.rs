//! Track installed pack versions, activation and dependencies.

use semver::Version;
use serde_json::{Map, Value, json};
use std::collections::HashSet;
use std::fs::{self, OpenOptions};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};
use super::pack_validate::{
    MAX_FILE,
    MAX_MANIFEST,
    app_compatible,
    requirements,
    stock_id_of,
    text,
    valid_id,
    valid_version,
    validate_border,
    validate_model_descriptor,
    validate_preset,
    validate_watermark,
    version_matches,
};

pub(super) fn iso_now() -> String {
    let secs = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    let days = secs / 86_400;
    let mut rem = secs % 86_400;
    let hour = rem / 3_600; rem %= 3_600;
    let minute = rem / 60; let second = rem % 60;
    // Howard Hinnant's civil_from_days.
    let z = days as i64 + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = (z - era * 146_097) as u64;
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe as i64 + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = if m <= 2 { y + 1 } else { y };
    format!("{y:04}-{m:02}-{d:02}T{hour:02}:{minute:02}:{second:02}Z")
}

pub(super) struct LockFile {
    _file: fs::File,
}

/// OS-owned exclusive lock on `Packs/.lock`: process exit or crash releases it
/// automatically (matching `agent_files::acquire`), preventing permanent pack
/// lockouts if the app is killed mid-install.
pub(super) fn acquire_lock(root: &Path) -> Result<LockFile, String> {
    fs::create_dir_all(root).map_err(|e| format!("{}: {e}", root.display()))?;
    let path = root.join(".lock");
    let mut options = OpenOptions::new();
    options.read(true).write(true).create(true).truncate(false);
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        options.share_mode(0);
    }
    let file = options.open(&path).map_err(|e| {
        #[cfg(windows)]
        if e.raw_os_error() == Some(32) || e.raw_os_error() == Some(33) {
            return "another pack operation is running".to_string();
        }
        format!("{}: {e}", path.display())
    })?;
    #[cfg(unix)]
    {
        use std::os::fd::AsRawFd;
        unsafe extern "C" {
            fn flock(fd: i32, operation: i32) -> i32;
        }
        // LOCK_EX (2) | LOCK_NB (4)
        if unsafe { flock(file.as_raw_fd(), 2 | 4) } != 0 {
            return Err("another pack operation is running".to_string());
        }
    }
    // Sweep stale crash leftovers under the exclusive lock: no other pack
    // staging operation can run while we hold this OS lock.
    let _ = fs::remove_dir_all(root.join(".staging"));
    sweep_stale_downloads(&root.join(".downloads"));
    Ok(LockFile { _file: file })
}

fn sweep_stale_downloads(dir: &Path) {
    let Ok(entries) = fs::read_dir(dir) else { return; };
    let now = SystemTime::now();
    for entry in entries.flatten() {
        let path = entry.path();
        let Ok(meta) = entry.metadata() else { continue; };
        let stale = meta
            .modified()
            .ok()
            .and_then(|t| now.duration_since(t).ok())
            .is_some_and(|age| age.as_secs() >= 24 * 60 * 60);
        if stale {
            let _ = fs::remove_file(&path);
        }
    }
}

const BIREFNET: &str = "app.clearroll.model.birefnet-lite";
const ISNET: &str = "app.spektralab.model.isnet-general-use";

// Change both records in the same locked index commit. Never remove a
// downloaded version or re-enable a model on disable/uninstall.
pub(super) fn disable_other_subject(packs: &mut Map<String, Value>, selected: &str) {
    let other = match selected {
        BIREFNET => ISNET,
        ISNET => BIREFNET,
        _ => return,
    };
    if let Some(entry) = packs.get_mut(other).filter(|e| text(e, "active").is_some()) {
        entry["active"] = Value::Null;
        entry["disabled"] = json!(true);
    }
}

fn read_saved_index(root: &Path) -> Result<Value, String> {
    let path = root.join("index.json");
    match fs::read(&path) {
        Ok(bytes) => serde_json::from_slice(&bytes).map_err(|e| format!("index.json: {e}")),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(json!({ "schemaVersion": 1, "packs": {} })),
        Err(e) => Err(format!("index.json: {e}")),
    }
}

// Older releases could leave both packs enabled. Give every reader (including
// the native CLI) the same selection before the startup write has completed.
fn reconcile_subjects(root: &Path, index: &mut Value) -> bool {
    let Some(packs) = index.get_mut("packs").and_then(Value::as_object_mut) else { return false; };
    let enabled = |id: &str| packs.get(id).filter(|e| !is_disabled(e)).and_then(|e| text(e, "active"));
    let (Some(version), Some(_)) = (enabled(BIREFNET), enabled(ISNET)) else { return false; };
    let selected = if installed_manifest_if_usable(root, packs, BIREFNET, version).is_ok() {
        BIREFNET
    } else {
        ISNET
    };
    disable_other_subject(packs, selected);
    true
}

pub(super) fn read_index(root: &Path) -> Result<Value, String> {
    let mut index = read_saved_index(root)?;
    reconcile_subjects(root, &mut index);
    Ok(index)
}

pub(super) fn migrate_subject_selection(root: &Path) -> Result<(), String> {
    if !root.join(BIREFNET).is_dir() || !root.join(ISNET).is_dir() { return Ok(()); }
    let _lock = acquire_lock(root)?;
    let mut index = read_saved_index(root)?;
    if reconcile_subjects(root, &mut index) { write_index(root, &index)?; }
    Ok(())
}

fn read_installed_manifest(root: &Path, id: &str, version: &str) -> Result<Value, String> {
    read_manifest(root, id, version, None)
}

pub(super) fn read_manifest(
    root: &Path, id: &str, version: &str, expected_sha: Option<&str>,
) -> Result<Value, String> {
    if !valid_id(id) || !valid_version(version) { return Err("invalid installed pack reference".into()); }
    let path = root.join(id).join(version).join("manifest.json");
    let mut bytes = Vec::new();
    fs::File::open(&path).map_err(|e| format!("{id} {version}: {e}"))?.take(MAX_MANIFEST + 1)
        .read_to_end(&mut bytes).map_err(|e| format!("{id} {version}: {e}"))?;
    if bytes.len() as u64 > MAX_MANIFEST { return Err(format!("{id} {version}: manifest too large")); }
    if expected_sha.is_some_and(|sha| sha != super::pack_install::sha256_hex(&bytes)) {
        return Err(format!("{id}@{version}: manifest hash mismatch"));
    }
    let manifest: Value = serde_json::from_slice(&bytes).map_err(|e| format!("{id} {version}: {e}"))?;
    if text(&manifest, "id") != Some(id) || text(&manifest, "version") != Some(version) {
        return Err(format!("{id} {version}: manifest identity does not match installed pack"));
    }
    Ok(manifest)
}

pub(super) fn check_activation(
    root: &Path, packs: &Map<String, Value>, id: &str, manifest: &Value,
    visiting: &mut HashSet<String>, checked: &mut HashSet<String>,
) -> Result<(), String> {
    if checked.contains(id) { return Ok(()); }
    if visiting.len() >= 64 || !visiting.insert(id.to_string()) {
        return Err(format!("pack dependency cycle or depth limit at '{id}'"));
    }
    app_compatible(manifest)?;
    for (required, range) in requirements(manifest)? {
        let active = packs.get(required).and_then(|entry| text(entry, "active"))
            .ok_or_else(|| format!("pack '{id}' needs active dependency '{required}'"))?;
        if let Some(range) = range {
            let version = Version::parse(active).map_err(|_| format!("invalid installed version '{active}'"))?;
            if !version.pre.is_empty() || !version_matches(&version, range)? {
                return Err(format!("pack '{id}' needs '{required}' {range}; active version is {active}"));
            }
        }
        let dep = read_installed_manifest(root, required, active)?;
        check_activation(root, packs, required, &dep, visiting, checked)?;
    }
    visiting.remove(id);
    checked.insert(id.to_string());
    Ok(())
}

pub(super) fn is_disabled(entry: &Value) -> bool { entry["disabled"].as_bool() == Some(true) }

fn known_version(entry: &Value, version: &str) -> bool {
    entry["installed"].as_array().is_some_and(|versions| versions.iter().any(|v| text(v, "version") == Some(version)))
}

pub(super) fn precedence(left: &str, right: &str) -> std::cmp::Ordering {
    match (Version::parse(left), Version::parse(right)) {
        (Ok(left), Ok(right)) => left.cmp_precedence(&right),
        _ => left.cmp(right),
    }
}

pub(super) fn newest_first(versions: &mut [Value]) {
    versions.sort_by(|a, b| precedence(text(b, "version").unwrap_or_default(), text(a, "version").unwrap_or_default()));
}

pub(super) fn installed_manifest_if_usable(
    root: &Path, packs: &Map<String, Value>, id: &str, version: &str,
) -> Result<Value, String> {
    let entry = packs.get(id).ok_or_else(|| format!("pack '{id}' is not installed"))?;
    if is_disabled(entry) { return Err(format!("pack '{id}' is disabled")); }
    if text(entry, "active") != Some(version) && !known_version(entry, version) {
        return Err(format!("pack '{id}' {version} is not installed"));
    }
    let manifest = read_installed_manifest(root, id, version)?;
    check_activation(root, packs, id, &manifest, &mut HashSet::new(), &mut HashSet::new())?;
    Ok(manifest)
}

pub(super) fn write_index(root: &Path, index: &Value) -> Result<(), String> {
    let path = root.join("index.json");
    let temp = root.join(".index.json.tmp");
    let bytes = serde_json::to_vec_pretty(index).map_err(|e| e.to_string())?;
    // The caller holds the OS-owned pack lock, so overwriting a stale regular
    // `.index.json.tmp` from a prior crash is safe while a directory or I/O
    // failure still surfaces as an error.
    let mut writer = OpenOptions::new().create(true).write(true).truncate(true).open(&temp)
        .map_err(|e| format!("{}: {e}", temp.display()))?;
    let written = writer.write_all(&bytes).and_then(|_| writer.sync_all());
    drop(writer);
    // A same-volume replacement leaves the previous index intact on error.
    let result = written.and_then(|_| fs::rename(&temp, &path));
    if result.is_err() { let _ = fs::remove_file(&temp); }
    result.map_err(|e| format!("{}: {e}", path.display()))
}

/** Profile ids another installed pack already provides. */
pub(super) fn installed_profile_stocks(root: &Path, candidate: &str) -> Result<HashSet<String>, String> {
    let mut out = HashSet::new();
    let index = read_index(root)?;
    let empty = serde_json::Map::new();
    let packs = index.get("packs").and_then(Value::as_object).unwrap_or(&empty);
    for (id, entry) in packs {
        if id == candidate { continue; } // An update is allowed to retain its own stock id.
        let versions = text(entry, "active").into_iter().chain(entry["installed"].as_array()
            .into_iter().flatten().filter_map(|record| text(record, "version")));
        let mut seen = HashSet::new();
        for version in versions.filter(|v| seen.insert(*v)) {
            let Ok(manifest) = read_installed_manifest(root, id, version) else { continue; };
            if text(&manifest, "kind") != Some("profile") { continue; }
            for file in manifest["files"].as_array().into_iter().flatten() {
                let path = text(file, "path");
                if path == text(&manifest, "licenseFile") { continue; }
                if let Some(stem) = path.and_then(stock_id_of) { out.insert(stem.to_ascii_lowercase()); }
            }
        }
    }
    Ok(out)
}

/** The stocks a profile pack's payloads declare, read from their `info`. */
pub(super) fn stocks_of(dir: &Path, manifest: &Value, id: &str, version: &str) -> Vec<Value> {
    let mut out = Vec::new();
    for file in manifest.get("files").and_then(Value::as_array).into_iter().flatten() {
        let rel = match file.get("path").and_then(Value::as_str) { Some(p) => p, None => continue };
        if !rel.starts_with("files/") || !rel.ends_with(".json") { continue; }
        let payload: Value = match fs::read(dir.join(rel)).ok().and_then(|b| serde_json::from_slice(&b).ok()) {
            Some(v) => v,
            None => continue,
        };
        let info = match payload.get("info") { Some(i) if i.is_object() => i, _ => continue };
        let stock = info.get("stock").and_then(Value::as_str)
            .or_else(|| rel.strip_prefix("files/").and_then(|s| s.strip_suffix(".json")))
            .unwrap_or_default();
        if stock.is_empty() { continue; }
        out.push(json!({
            "id": stock,
            "name": info.get("name").cloned().unwrap_or(Value::Null),
            "stage": info.get("stage").cloned().unwrap_or(Value::Null),
            "use": info.get("use").cloned().unwrap_or(Value::Null),
            "type": info.get("type").cloned().unwrap_or(Value::Null),
            "targetPrint": info.get("target_print").cloned().unwrap_or(Value::Null),
            "monochrome": info.get("channel_model").and_then(Value::as_str) == Some("bw"),
            "pack": { "id": id, "version": version, "name": manifest.get("name").cloned().unwrap_or(Value::Null) },
        }));
    }
    out
}

pub(crate) fn active_profile_stocks(root: &Path) -> Result<Vec<Value>, String> {
    let index = read_index(root)?;
    let packs = index["packs"].as_object().ok_or("index.json: packs is not an object")?;
    let mut stocks = Vec::new();
    for (id, entry) in packs {
        let Some(version) = text(entry, "active") else { continue; };
        let Ok(manifest) = installed_manifest_if_usable(root, packs, id, version) else { continue; };
        if text(&manifest, "kind") == Some("profile") {
            stocks.extend(stocks_of(&root.join(id).join(version), &manifest, id, version));
        }
    }
    Ok(stocks)
}

/** Active JSON payloads use the same pack identity envelope across kinds. */
pub(super) fn active_json_payloads(root: &Path, kind: &str, filename: &str) -> Result<Vec<Value>, String> {
    let index = read_index(root)?;
    let packs = index["packs"].as_object().ok_or("index.json: packs is not an object")?;
    let mut out = Vec::new();
    for (id, entry) in packs {
        let Some(active) = text(entry, "active") else { continue; };
        let Ok(manifest) = installed_manifest_if_usable(root, packs, id, active) else { continue; };
        if text(&manifest, "kind") != Some(kind) { continue; }
        let path = root.join(id).join(active).join(filename);
        let Some(payload) = fs::read(&path).ok().filter(|bytes| bytes.len() as u64 <= MAX_FILE)
            .and_then(|bytes| serde_json::from_slice::<Value>(&bytes).ok()) else { continue; };
        let valid = match kind {
            "preset" => validate_preset(&payload),
            "watermark-template" => validate_watermark(&payload),
            _ => continue,
        };
        if valid.is_err() { continue; }
        out.push(json!({
            "pack": { "id": id, "version": active, "name": manifest["name"] },
            "payload": payload,
        }));
    }
    Ok(out)
}

pub(super) fn preset_payloads(root: &Path) -> Result<Vec<Value>, String> {
    active_json_payloads(root, "preset", "files/preset.json")
}

#[derive(Clone, Debug, PartialEq)]
pub struct ActiveAiModel {
    pub task: String,
    pub path: PathBuf,
    pub backend: String,
    pub precision: Option<String>,
    pub pack_id: String,
    pub cli_path: Option<PathBuf>,
    pub input_size: Option<u32>,
    pub mean: Option<[f32; 3]>,
    pub std: Option<[f32; 3]>,
    pub activation: Option<String>,
}

/// Returns all active AI model files from installed `model` packs (at most one per task).
pub fn active_ai_models(root: &Path) -> Vec<ActiveAiModel> {
    let Ok(index) = read_index(root) else { return Vec::new(); };
    let Some(packs) = index.get("packs").and_then(Value::as_object) else { return Vec::new(); };
    let mut seen_tasks = HashSet::new();
    let mut out = Vec::new();
    for (id, entry) in packs {
        if is_disabled(entry) { continue; }
        let Some(active) = text(entry, "active") else { continue; };
        let Ok(manifest) = installed_manifest_if_usable(root, packs, id, active) else { continue; };
        if text(&manifest, "kind") != Some("model") { continue; }
        let dir = root.join(id).join(active);
        let Some(desc) = fs::read(dir.join("files/model.json")).ok()
            .and_then(|b| serde_json::from_slice::<Value>(&b).ok())
        else { continue; };
        if validate_model_descriptor(&desc).is_err() { continue; }
        if super::portrait::descriptor(&desc) { continue; } // WebView only
        let Some(task) = text(&desc, "task") else { continue; };
        let Some(file) = text(&desc, "file") else { continue; };
        let candidate = dir.join("files").join(file);
        if !candidate.is_file() { continue; }
        if !seen_tasks.insert(task.to_string()) { continue; }
        let default_backend = if task == "inpaint-smart" { "sd-worker" } else { "onnx" };
        let backend = text(&desc, "backend").unwrap_or(default_backend).to_string();
        let precision = text(&desc, "precision").map(str::to_string);
        let cli_path = text(&desc, "cli")
            .map(|cli| dir.join("files").join(cli))
            .filter(|p| p.is_file());
        let input_size = desc.get("inputSize").and_then(Value::as_u64).map(|n| n as u32);
        let parse_triple = |key: &str| -> Option<[f32; 3]> {
            let a = desc.get(key)?.as_array()?;
            if a.len() != 3 { return None; }
            Some([a[0].as_f64()? as f32, a[1].as_f64()? as f32, a[2].as_f64()? as f32])
        };
        let mean = parse_triple("mean");
        let std = parse_triple("std");
        let activation = text(&desc, "activation").map(str::to_string);
        out.push(ActiveAiModel {
            task: task.to_string(),
            path: candidate,
            backend,
            precision,
            pack_id: id.clone(),
            cli_path,
            input_size,
            mean,
            std,
            activation,
        });
    }
    out
}

/// Returns the active ONNX subject-segmentation model file from an installed `model` pack, if any.
#[cfg(test)]
pub(super) fn active_segmentation_model_path(root: &Path) -> Option<PathBuf> {
    active_ai_models(root)
        .into_iter()
        .find(|m| m.task == "subject-segmentation")
        .map(|m| m.path)
}

/** Active border options and retained style payloads for pinned frames. */
pub(super) fn border_payloads(root: &Path) -> Result<Vec<Value>, String> {
    let index = read_index(root)?;
    let empty = serde_json::Map::new();
    let packs = index.get("packs").and_then(Value::as_object).unwrap_or(&empty);
    let mut out = Vec::new();
    for (id, entry) in packs {
        if !valid_id(id) { continue; }
        let active = entry.get("active").and_then(Value::as_str);
        let versions = active.into_iter().chain(entry.get("installed").and_then(Value::as_array)
            .into_iter().flatten().filter_map(|record| record.get("version").and_then(Value::as_str)));
        let mut seen = HashSet::new();
        for version in versions {
            if !valid_version(version) || !seen.insert(version) { continue; }
            let dir = root.join(id).join(version);
            let Ok(manifest) = installed_manifest_if_usable(root, packs, id, version) else { continue; };
            if manifest.get("kind").and_then(Value::as_str) != Some("border") { continue; }
            for file in manifest.get("files").and_then(Value::as_array).into_iter().flatten() {
                let rel = match file.get("path").and_then(Value::as_str) { Some(p) => p, None => continue };
                if rel != "files/border.json" { continue; }
                let payload: Value = match fs::read(dir.join(rel)).ok().and_then(|b| serde_json::from_slice(&b).ok()) {
                    Some(v) => v,
                    None => continue,
                };
                if validate_border(&payload).is_err() { continue; }
                out.push(json!({
                    "pack": { "id": id, "version": version, "name": manifest.get("name").cloned().unwrap_or(Value::Null) },
                    "active": active == Some(version),
                    "style": payload,
                }));
            }
        }
    }
    Ok(out)
}

pub fn list(root: &Path) -> Result<Value, String> {
    let index = read_index(root)?;
    let empty = serde_json::Map::new();
    let packs = index.get("packs").and_then(Value::as_object).unwrap_or(&empty);
    let mut out = Vec::new();
    for (id, entry) in packs {
        let active = text(entry, "active");
        let mut installed = entry["installed"].as_array().cloned().unwrap_or_default();
        newest_first(&mut installed);
        let Some(version) = active.or_else(|| installed.first().and_then(|v| text(v, "version"))) else { continue; };
        if !valid_id(id) || !valid_version(version) { continue; }
        let manifest_path = root.join(id).join(version).join("manifest.json");
        let manifest = read_installed_manifest(root, id, version).unwrap_or(Value::Null);
        let out_of_range = app_compatible(&manifest).is_err();
        let activation = check_activation(root, packs, id, &manifest, &mut HashSet::new(), &mut HashSet::new());
        let usable = !is_disabled(entry) && active.is_some() && activation.is_ok();
        let stocks = if usable && text(&manifest, "kind") == Some("profile") {
            stocks_of(&root.join(id).join(version), &manifest, id, version)
        } else { Vec::new() };
        let (model_task, model_backend) = if text(&manifest, "kind") == Some("model") {
            let desc: Option<Value> = fs::read(root.join(id).join(version).join("files/model.json")).ok()
                .and_then(|b| serde_json::from_slice(&b).ok());
            if let Some(ref d) = desc {
                let task = text(d, "task").map(str::to_string);
                let default_backend = if task.as_deref() == Some("inpaint-smart") { "sd-worker" } else { "onnx" };
                let backend = text(d, "backend").map(str::to_string).or_else(|| task.as_ref().map(|_| default_backend.to_string()));
                (task, backend)
            } else { (None, None) }
        } else { (None, None) };
        out.push(json!({
            "id": id,
            "version": version,
            "active": if usable { active } else { None },
            "stocks": stocks,
            "modelTask": model_task,
            "modelBackend": model_backend,
            "disabled": is_disabled(entry),
            "outOfRange": out_of_range,
            "blocked": !is_disabled(entry) && !out_of_range && activation.is_err(),
            "activationError": activation.err(),
            "name": manifest.get("name").cloned().unwrap_or(Value::Null),
            "kind": manifest.get("kind").cloned().unwrap_or(Value::Null),
            "license": manifest.get("license").cloned().unwrap_or(Value::Null),
            "provenance": manifest.get("provenance").and_then(|p| p.get("status")).cloned().unwrap_or(Value::Null),
            "description": manifest.get("description").cloned().unwrap_or(Value::Null),
            "path": manifest_path.to_string_lossy(),
            "installed": installed,
            "ignoredVersions": entry["ignoredVersions"].as_array().cloned().unwrap_or_default(),
        }));
    }
    out.sort_by(|a, b| a["id"].as_str().cmp(&b["id"].as_str()));
    Ok(json!({ "root": root.to_string_lossy(), "packs": out }))
}

pub(super) fn set_active(root: &Path, id: &str, version: Option<&str>) -> Result<(), String> {
    if !valid_id(id) { return Err("invalid pack id".into()); }
    let _lock = acquire_lock(root)?;
    let mut index = read_index(root)?;
    let packs = index["packs"].as_object_mut().ok_or("index.json: packs is not an object")?;
    let entry = packs.get(id).ok_or_else(|| format!("{id} is not installed"))?;
    if let Some(version) = version {
        if !valid_version(version) || !known_version(entry, version) {
            return Err(format!("{id} {version} is not installed"));
        }
        let manifest = read_installed_manifest(root, id, version)?;
        check_activation(root, packs, id, &manifest, &mut HashSet::new(), &mut HashSet::new())?;
        disable_other_subject(packs, id);
    }
    index["packs"][id]["active"] = json!(version);
    index["packs"][id]["disabled"] = json!(version.is_none());
    write_index(root, &index)
}

pub(super) fn set_ignored(root: &Path, id: &str, version: &str, ignored: bool) -> Result<(), String> {
    if !valid_id(id) || !valid_version(version) { return Err("invalid pack version reference".into()); }
    let _lock = acquire_lock(root)?;
    let mut index = read_index(root)?;
    let entry = index["packs"].as_object_mut().and_then(|packs| packs.get_mut(id))
        .ok_or_else(|| format!("{id} is not installed"))?;
    let mut versions = entry["ignoredVersions"].as_array().cloned().unwrap_or_default();
    versions.retain(|v| !v.as_str().is_some_and(|v| precedence(v, version).is_eq()));
    if ignored { versions.push(json!(version)); }
    entry["ignoredVersions"] = json!(versions);
    write_index(root, &index)
}

// Change only the in-memory index. Both confirmation preview and commit use
// this function so their definition of "remove one version" cannot diverge.
pub(super) fn remove_from_index(index: &mut Value, id: &str, version: Option<&str>) -> Result<bool, String> {
    if !valid_id(id) { return Err("invalid pack id".into()); }
    let packs = index["packs"].as_object_mut().ok_or("index.json: packs is not an object")?;
    let entry = packs.get_mut(id).ok_or_else(|| format!("{id} is not installed"))?;
    if let Some(version) = version {
        if !valid_version(version) || !known_version(entry, version) {
            return Err(format!("{id} {version} is not installed"));
        }
        let remaining = entry["installed"].as_array_mut().ok_or("index.json: installed is not an array")?;
        remaining.retain(|record| text(record, "version") != Some(version));
        if !remaining.is_empty() {
            // A deliberate selection can be made later; do not implicitly
            // change the look of unpinned frames or block retained exact pins.
            if text(entry, "active") == Some(version) { entry["active"] = Value::Null; }
            return Ok(false);
        }
    }
    packs.remove(id);
    Ok(true)
}

pub(super) fn uninstall_impact(root: &Path, id: &str, version: Option<&str>) -> Result<Vec<String>, String> {
    let before = read_index(root)?;
    let mut after = before.clone();
    remove_from_index(&mut after, id, version)?;
    let old_packs = before["packs"].as_object().ok_or("index.json: packs is not an object")?;
    let new_packs = after["packs"].as_object().ok_or("index.json: packs is not an object")?;
    let mut blocked = Vec::new();
    for (other, entry) in old_packs {
        if other == id { continue; }
        let Some(active) = text(entry, "active") else { continue; };
        if installed_manifest_if_usable(root, old_packs, other, active).is_ok() &&
            installed_manifest_if_usable(root, new_packs, other, active).is_err()
        {
            blocked.push(other.clone());
        }
    }
    blocked.sort_unstable();
    Ok(blocked)
}

fn pack_directory_exists(dir: &Path) -> Result<bool, String> {
    let md = match fs::symlink_metadata(dir) {
        Ok(md) => md,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(false),
        Err(e) => return Err(format!("{}: {e}", dir.display())),
    };
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        if md.file_attributes() & 0x400 != 0 { return Err("cannot uninstall through a reparse point".into()); }
    }
    if !md.is_dir() { return Err(format!("{} is not a pack directory", dir.display())); }
    Ok(true)
}

fn uninstall_target(root: &Path, id: &str, version: Option<&str>) -> Result<(), String> {
    let _lock = acquire_lock(root)?;
    let before = read_index(root)?;
    let mut index = before.clone();
    let whole_pack = remove_from_index(&mut index, id, version)?;
    let mut dir = root.join(id);
    if !pack_directory_exists(&dir)? { return write_index(root, &index); }
    if let Some(v) = version.filter(|_| !whole_pack) {
        dir.push(v);
        if !pack_directory_exists(&dir)? { return write_index(root, &index); }
    }
    // Don't partially delete an installed pack when a mapped Windows DLL
    // cannot be removed. Detach the complete directory under the registry lock.
    let staging = root.join(".staging");
    if !pack_directory_exists(&staging)? { fs::create_dir(&staging).map_err(|e| e.to_string())?; }
    let detached = staging.join(format!("removed-{}-{}", std::process::id(), id));
    write_index(root, &index)?;
    if let Err(e) = fs::rename(&dir, &detached) {
        write_index(root, &before).map_err(|rollback| format!("cannot detach {id}: {e}; restoring index failed: {rollback}"))?;
        return Err(format!("Cannot remove {id}: {e}. Close programs using this pack and retry."));
    }
    if let Err(e) = fs::remove_dir_all(&detached) {
        // acquire_lock sweeps .staging at startup and on the next pack operation.
        log::warn!(target: "packs", "{id} uninstalled, cleanup deferred until next lock: {e}");
    }
    Ok(())
}

pub(super) fn uninstall(root: &Path, id: &str) -> Result<(), String> {
    uninstall_target(root, id, None)
}

pub(super) fn uninstall_version(root: &Path, id: &str, version: &str) -> Result<(), String> {
    uninstall_target(root, id, Some(version))
}
