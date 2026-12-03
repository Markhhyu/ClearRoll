//! packs.rs - the L1 content-pack installer.
//!
//! The format is `desktop/docs/PACKS.md`. A pack is one zip: a manifest at the
//! root and every payload under `files/`. The install is transactional: the
//! archive is validated and hashed, written to `.staging/`, renamed into
//! `<id>/<version>/`, and only then named by `index.json`. A pack is never read
//! before the index names it.

use std::collections::HashSet;
use std::fs::{self, OpenOptions};
use std::io::{Cursor, Read};
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use tauri::{AppHandle, Manager};
use zip::ZipArchive;

const MAX_FILES: usize = 64;
const MAX_FILE: u64 = 32 * 1024 * 1024;
const MAX_TOTAL: u64 = 64 * 1024 * 1024;
const MAX_PATH: usize = 180;

const KINDS: [&str; 5] = ["profile", "lut", "preset", "border", "watermark-template"];
const LICENSES: [&str; 7] = ["CC-BY-SA-4.0", "CC-BY-4.0", "CC0-1.0", "MIT", "Apache-2.0", "GPL-3.0-or-later", "GPL-3.0-only"];
const PROVENANCE: [&str; 4] = ["measured", "estimated", "community", "unsourced"];

fn packs_root(app: &AppHandle) -> Result<PathBuf, String> {
    let root = app.path().app_data_dir().map_err(|e| e.to_string())?.join("Packs");
    fs::create_dir_all(&root).map_err(|e| format!("{}: {e}", root.display()))?;
    Ok(root)
}

fn hex(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(bytes.len() * 2);
    for b in bytes { out.push_str(&format!("{b:02x}")); }
    out
}

fn sha256_hex(bytes: &[u8]) -> String { hex(&Sha256::digest(bytes)) }

fn iso_now() -> String {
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

fn valid_id(id: &str) -> bool {
    let len = id.len();
    if !(3..=128).contains(&len) || !id.is_ascii() { return false; }
    id.split('.').all(|label| {
        !label.is_empty()
            && !label.starts_with('-')
            && !label.ends_with('-')
            && !label.contains("--")
            && label.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
    })
}

fn valid_version(version: &str) -> bool {
    let core = version.split(['-', '+']).next().unwrap_or("");
    let parts: Vec<&str> = core.split('.').collect();
    parts.len() == 3 && parts.iter().all(|p| !p.is_empty() && p.chars().all(|c| c.is_ascii_digit()))
}

fn text<'a>(v: &'a Value, key: &str) -> Option<&'a str> { v.get(key).and_then(Value::as_str) }

fn required_text<'a>(v: &'a Value, key: &str, what: &str) -> Result<&'a str, String> {
    text(v, key).filter(|s| !s.trim().is_empty()).ok_or_else(|| format!("{what}: missing {key}"))
}

fn safe_rel_path(path: &str) -> bool {
    !path.is_empty()
        && path.len() <= MAX_PATH
        && !path.starts_with('/')
        && !path.contains('\\')
        && !path.contains(':')
        && path.split('/').all(|part| !part.is_empty() && part != "." && part != "..")
        && path.starts_with("files/")
}

fn validate_manifest(manifest: &Value) -> Result<(), String> {
    if manifest.get("schemaVersion").and_then(Value::as_u64) != Some(1) {
        return Err("pack needs a newer SpektraLab (schemaVersion > 1)".into());
    }
    let id = required_text(manifest, "id", "manifest")?;
    if !valid_id(id) { return Err(format!("manifest: invalid id '{id}'")); }
    let name = required_text(manifest, "name", "manifest")?;
    if name.chars().count() > 80 { return Err("manifest: name is longer than 80 characters".into()); }
    let version = required_text(manifest, "version", "manifest")?;
    if !valid_version(version) { return Err(format!("manifest: invalid version '{version}'")); }
    let kind = required_text(manifest, "kind", "manifest")?;
    if !KINDS.contains(&kind) { return Err(format!("manifest: unknown kind '{kind}'")); }
    required_text(manifest, "app", "manifest")?;
    let license = required_text(manifest, "license", "manifest")?;
    let licence_ok = LICENSES.contains(&license) || license.starts_with("LicenseRef-");
    if !licence_ok { return Err(format!("manifest: licence '{license}' is not accepted")); }
    if license.starts_with("LicenseRef-") { required_text(manifest, "licenseFile", "manifest")?; }
    let author = manifest.get("author").ok_or("manifest: missing author")?;
    required_text(author, "name", "manifest.author")?;
    required_text(manifest, "description", "manifest")?;
    let provenance = manifest.get("provenance").ok_or("manifest: missing provenance")?;
    let source = required_text(provenance, "source", "manifest.provenance")?;
    let status = required_text(provenance, "status", "manifest.provenance")?;
    if !PROVENANCE.contains(&status) { return Err(format!("manifest.provenance: unknown status '{status}'")); }
    required_text(provenance, "method", "manifest.provenance")?;
    if status == "unsourced" {
        if source != "none" { return Err("manifest.provenance: unsourced requires source 'none'".into()); }
        if kind == "profile" || kind == "lut" {
            return Err(format!("manifest: a {kind} pack cannot be unsourced"));
        }
    }
    let files = manifest.get("files").and_then(Value::as_array).ok_or("manifest: missing files")?;
    if files.is_empty() || files.len() > MAX_FILES {
        return Err(format!("manifest: files must be 1..={MAX_FILES}"));
    }
    let mut seen = std::collections::HashSet::new();
    for file in files {
        let path = required_text(file, "path", "manifest.files")?;
        if !safe_rel_path(path) { return Err(format!("manifest.files: unsafe path '{path}'")); }
        if !seen.insert(path.to_string()) { return Err(format!("manifest.files: duplicate '{path}'")); }
        let sha = required_text(file, "sha256", "manifest.files")?;
        if sha.len() != 64 || !sha.chars().all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase()) {
            return Err(format!("manifest.files: bad sha256 for '{path}'"));
        }
        let size = file.get("size").and_then(Value::as_u64).ok_or_else(|| format!("manifest.files: missing size for '{path}'"))?;
        if size > MAX_FILE { return Err(format!("manifest.files: '{path}' is larger than 32 MiB")); }
    }
    Ok(())
}

struct LockFile { path: PathBuf }

impl Drop for LockFile {
    fn drop(&mut self) { let _ = fs::remove_file(&self.path); }
}

fn acquire_lock(root: &Path) -> Result<LockFile, String> {
    let path = root.join(".lock");
    OpenOptions::new().write(true).create_new(true).open(&path).map_err(|_| "another pack install is running".to_string())?;
    Ok(LockFile { path })
}

fn read_index(root: &Path) -> Result<Value, String> {
    let path = root.join("index.json");
    match fs::read(&path) {
        Ok(bytes) => serde_json::from_slice(&bytes).map_err(|e| format!("index.json: {e}")),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(json!({ "schemaVersion": 1, "packs": {} })),
        Err(e) => Err(format!("index.json: {e}")),
    }
}

fn write_index(root: &Path, index: &Value) -> Result<(), String> {
    let path = root.join("index.json");
    let temp = root.join(".index.json.tmp");
    let bytes = serde_json::to_vec_pretty(index).map_err(|e| e.to_string())?;
    fs::write(&temp, bytes).map_err(|e| format!("{}: {e}", temp.display()))?;
    // Windows rename does not replace an existing file; the window is one call.
    if path.exists() { fs::remove_file(&path).map_err(|e| format!("{}: {e}", path.display()))?; }
    fs::rename(&temp, &path).map_err(|e| format!("{}: {e}", path.display()))
}

fn stock_id_of(path: &str) -> Option<String> {
    let rest = path.strip_prefix("files/")?;
    let stem = rest.strip_suffix(".json")?;
    if stem.is_empty() || stem.contains('/') { return None; }
    Some(stem.to_string())
}

/** Profile ids another installed pack already provides. */
fn installed_profile_stocks(root: &Path) -> Result<HashSet<String>, String> {
    let mut out = HashSet::new();
    let index = read_index(root)?;
    let empty = serde_json::Map::new();
    let packs = index.get("packs").and_then(Value::as_object).unwrap_or(&empty);
    for (id, entry) in packs {
        let active = entry.get("active").and_then(Value::as_str).unwrap_or_default();
        if active.is_empty() { continue; }
        let path = root.join(id).join(active).join("manifest.json");
        let manifest: Value = match fs::read(&path).ok().and_then(|b| serde_json::from_slice(&b).ok()) {
            Some(m) => m,
            None => continue,
        };
        if manifest.get("kind").and_then(Value::as_str) != Some("profile") { continue; }
        for file in manifest.get("files").and_then(Value::as_array).into_iter().flatten() {
            if let Some(stem) = file.get("path").and_then(Value::as_str).and_then(stock_id_of) { out.insert(stem); }
        }
    }
    Ok(out)
}

fn extract_file(archive: &mut ZipArchive<Cursor<&[u8]>>, name: &str) -> Result<Vec<u8>, String> {
    let mut entry = archive.by_name(name).map_err(|_| format!("archive: missing {name}"))?;
    if entry.size() > MAX_FILE { return Err(format!("archive: {name} is larger than 32 MiB")); }
    let mut data = Vec::with_capacity(entry.size() as usize);
    entry.read_to_end(&mut data).map_err(|e| format!("archive: {name}: {e}"))?;
    Ok(data)
}

/** One install, against a Packs directory. Returns the installed record. */
pub fn install_archive(
    root: &Path,
    bytes: &[u8],
    source_path: &str,
    builtin_stocks: &HashSet<String>,
) -> Result<Value, String> {
    let _lock = acquire_lock(root)?;
    let mut archive = ZipArchive::new(Cursor::new(bytes)).map_err(|e| format!("not a zip: {e}"))?;
    let manifest_bytes = extract_file(&mut archive, "manifest.json")?;
    let manifest: Value = serde_json::from_slice(&manifest_bytes).map_err(|e| format!("manifest.json: {e}"))?;
    validate_manifest(&manifest)?;
    let id = text(&manifest, "id").unwrap().to_string();
    let version = text(&manifest, "version").unwrap().to_string();
    let kind = text(&manifest, "kind").unwrap().to_string();
    let files = manifest.get("files").and_then(Value::as_array).unwrap();
    if kind == "profile" {
        let installed = installed_profile_stocks(root)?;
        let mut seen = HashSet::new();
        for file in files {
            let path = text(file, "path").unwrap();
            let Some(stem) = stock_id_of(path) else {
                return Err(format!("profile payload '{path}' must be files/<stock>.json"));
            };
            if !seen.insert(stem.clone()) { return Err(format!("two payloads claim the stock '{stem}'")); }
            if builtin_stocks.contains(&stem) {
                return Err(format!("profile '{stem}' is built in; a pack cannot replace it"));
            }
            if installed.contains(&stem) {
                return Err(format!("profile '{stem}' is already provided by an installed pack"));
            }
        }
    }
    let mut total: u64 = manifest_bytes.len() as u64;
    let mut payload: Vec<(String, Vec<u8>)> = Vec::new();
    let mut listed = std::collections::HashSet::new();
    for file in files {
        let path = text(file, "path").unwrap();
        let sha = text(file, "sha256").unwrap();
        let size = file.get("size").and_then(Value::as_u64).unwrap();
        listed.insert(path.to_string());
        let data = extract_file(&mut archive, path)?;
        if data.len() as u64 != size { return Err(format!("'{}' is {} bytes, manifest says {size}", path, data.len())); }
        let actual = sha256_hex(&data);
        if actual != sha { return Err(format!("'{}' hash does not match the manifest", path)); }
        total += size;
        if total > MAX_TOTAL { return Err("pack is larger than 64 MiB".into()); }
        payload.push((path.to_string(), data));
    }
    for i in 0..archive.len() {
        let entry = archive.by_index(i).map_err(|e| e.to_string())?;
        let name = entry.name().to_string();
        if entry.is_dir() || name == "manifest.json" { continue; }
        if !listed.contains(&name) { return Err(format!("archive contains an unlisted file '{name}'")); }
    }
    let staging_root = root.join(".staging");
    fs::create_dir_all(&staging_root).map_err(|e| e.to_string())?;
    let staging = staging_root.join(format!("{id}-{version}-{}", SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0)));
    fs::create_dir_all(&staging).map_err(|e| e.to_string())?;
    let staged = (|| -> Result<(), String> {
        fs::write(staging.join("manifest.json"), &manifest_bytes).map_err(|e| e.to_string())?;
        for (path, data) in &payload {
            let target = staging.join(path);
            if let Some(parent) = target.parent() { fs::create_dir_all(parent).map_err(|e| e.to_string())?; }
            fs::write(&target, data).map_err(|e| e.to_string())?;
        }
        Ok(())
    })();
    if let Err(e) = staged { let _ = fs::remove_dir_all(&staging); return Err(e); }
    let id_dir = root.join(&id);
    let destination = id_dir.join(&version);
    if destination.exists() {
        let _ = fs::remove_dir_all(&staging);
        return Err(format!("{id} {version} is already installed"));
    }
    fs::create_dir_all(&id_dir).map_err(|e| e.to_string())?;
    if let Err(e) = fs::rename(&staging, &destination) {
        let _ = fs::remove_dir_all(&staging);
        return Err(format!("cannot move the pack into place: {e}"));
    }
    let mut index = read_index(root)?;
    let packs = index.get_mut("packs").and_then(Value::as_object_mut).ok_or("index.json: packs is not an object")?;
    let entry = packs.entry(id.clone()).or_insert_with(|| json!({ "active": null, "installed": [], "ignoredVersions": [] }));
    entry["active"] = json!(version);
    let record = json!({
        "version": version,
        "installedAt": iso_now(),
        "source": { "kind": "file", "path": source_path },
        "sha256": sha256_hex(bytes),
        "manifestSha256": sha256_hex(&manifest_bytes),
        "size": bytes.len(),
        "provenance": manifest["provenance"]["status"],
        "license": manifest["license"],
        "kind": kind,
        "name": manifest["name"],
        "stocks": [],
    });
    let installed = entry["installed"].as_array_mut().ok_or("index.json: installed is not an array")?;
    installed.retain(|v| v.get("version").and_then(Value::as_str) != Some(version.as_str()));
    installed.push(record.clone());
    write_index(root, &index)?;
    Ok(json!({ "id": id, "version": version, "kind": kind, "name": manifest["name"], "record": record }))
}

/** The stocks a profile pack's payloads declare, read from their `info`. */
fn stocks_of(dir: &Path, manifest: &Value, id: &str, version: &str) -> Vec<Value> {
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

/** Edit presets from the active version of every installed preset pack. */
fn preset_payloads(root: &Path) -> Result<Vec<Value>, String> {
    let index = read_index(root)?;
    let empty = serde_json::Map::new();
    let packs = index.get("packs").and_then(Value::as_object).unwrap_or(&empty);
    let mut out = Vec::new();
    for (id, entry) in packs {
        let active = entry.get("active").and_then(Value::as_str).unwrap_or_default();
        if active.is_empty() { continue; }
        let dir = root.join(id).join(active);
        let manifest: Value = match fs::read(dir.join("manifest.json")).ok().and_then(|b| serde_json::from_slice(&b).ok()) {
            Some(m) => m,
            None => continue,
        };
        if manifest.get("kind").and_then(Value::as_str) != Some("preset") { continue; }
        for file in manifest.get("files").and_then(Value::as_array).into_iter().flatten() {
            let rel = match file.get("path").and_then(Value::as_str) { Some(p) => p, None => continue };
            if !rel.starts_with("files/") || !rel.ends_with(".json") { continue; }
            let payload: Value = match fs::read(dir.join(rel)).ok().and_then(|b| serde_json::from_slice(&b).ok()) {
                Some(v) => v,
                None => continue,
            };
            if payload.get("kind").and_then(Value::as_str) != Some("edit") { continue; }
            out.push(json!({
                "pack": { "id": id, "version": active, "name": manifest.get("name").cloned().unwrap_or(Value::Null) },
                "payload": payload,
            }));
        }
    }
    Ok(out)
}

/** Border styles from the active version of every installed border pack. */
fn border_payloads(root: &Path) -> Result<Vec<Value>, String> {
    let index = read_index(root)?;
    let empty = serde_json::Map::new();
    let packs = index.get("packs").and_then(Value::as_object).unwrap_or(&empty);
    let mut out = Vec::new();
    for (id, entry) in packs {
        let active = entry.get("active").and_then(Value::as_str).unwrap_or_default();
        if active.is_empty() { continue; }
        let dir = root.join(id).join(active);
        let manifest: Value = match fs::read(dir.join("manifest.json")).ok().and_then(|b| serde_json::from_slice(&b).ok()) {
            Some(m) => m,
            None => continue,
        };
        if manifest.get("kind").and_then(Value::as_str) != Some("border") { continue; }
        for file in manifest.get("files").and_then(Value::as_array).into_iter().flatten() {
            let rel = match file.get("path").and_then(Value::as_str) { Some(p) => p, None => continue };
            if !rel.starts_with("files/") || !rel.ends_with(".json") { continue; }
            let payload: Value = match fs::read(dir.join(rel)).ok().and_then(|b| serde_json::from_slice(&b).ok()) {
                Some(v) => v,
                None => continue,
            };
            out.push(json!({
                "pack": { "id": id, "version": active, "name": manifest.get("name").cloned().unwrap_or(Value::Null) },
                "style": payload,
            }));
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
        let active = entry.get("active").and_then(Value::as_str).unwrap_or_default();
        if active.is_empty() { continue; }
        let manifest_path = root.join(id).join(active).join("manifest.json");
        let manifest: Value = fs::read(&manifest_path).ok()
            .and_then(|b| serde_json::from_slice(&b).ok())
            .unwrap_or(Value::Null);
        out.push(json!({
            "id": id,
            "version": active,
            "stocks": stocks_of(&root.join(id).join(active), &manifest, id, active),
            "name": manifest.get("name").cloned().unwrap_or(Value::Null),
            "kind": manifest.get("kind").cloned().unwrap_or(Value::Null),
            "license": manifest.get("license").cloned().unwrap_or(Value::Null),
            "provenance": manifest.get("provenance").and_then(|p| p.get("status")).cloned().unwrap_or(Value::Null),
            "description": manifest.get("description").cloned().unwrap_or(Value::Null),
            "path": manifest_path.to_string_lossy(),
            "installed": entry.get("installed").cloned().unwrap_or(json!([])),
        }));
    }
    out.sort_by(|a, b| a["id"].as_str().cmp(&b["id"].as_str()));
    Ok(json!({ "root": root.to_string_lossy(), "packs": out }))
}

pub fn uninstall(root: &Path, id: &str) -> Result<(), String> {
    if !valid_id(id) { return Err("invalid pack id".into()); }
    let mut index = read_index(root)?;
    if let Some(packs) = index.get_mut("packs").and_then(Value::as_object_mut) {
        if packs.remove(id).is_none() { return Err(format!("{id} is not installed")); }
    }
    write_index(root, &index)?;
    let dir = root.join(id);
    if dir.exists() { fs::remove_dir_all(&dir).map_err(|e| format!("{}: {e}", dir.display()))?; }
    Ok(())
}

/** The profile ids the bundled engine already knows. */
fn builtin_profile_stocks(app: &AppHandle) -> HashSet<String> {
    let mut dirs: Vec<PathBuf> = Vec::new();
    if let Ok(dir) = std::env::var("SPEKTRAFILAB_HOST_DIR") {
        dirs.push(Path::new(&dir).join("engine").join("profiles"));
    }
    if let Ok(res) = app.path().resource_dir() {
        dirs.push(res.join("host").join("engine").join("profiles"));
    }
    // A development build stages the host under the checkout's build/.
    dirs.push(Path::new(env!("CARGO_MANIFEST_DIR")).join("..").join("..").join("build").join("host-win-x64").join("engine").join("profiles"));
    let mut out = HashSet::new();
    for dir in dirs {
        let Ok(entries) = fs::read_dir(&dir) else { continue };
        for entry in entries.flatten() {
            let name = entry.file_name().to_string_lossy().to_string();
            if let Some(stem) = name.strip_suffix(".json") { out.insert(stem.to_string()); }
        }
    }
    out
}

#[tauri::command]
pub fn pack_install(app: AppHandle, path: String) -> Result<Value, String> {
    let root = packs_root(&app)?;
    let bytes = fs::read(&path).map_err(|e| format!("{path}: {e}"))?;
    let builtins = builtin_profile_stocks(&app);
    install_archive(&root, &bytes, &path, &builtins)
}

#[tauri::command]
pub fn pack_list(app: AppHandle) -> Result<Value, String> {
    list(&packs_root(&app)?)
}

#[derive(serde::Deserialize)]
pub struct PackRefInput {
    pub id: String,
    pub version: String,
}

/** The `files` directory of each referenced pack version, oldest first. */
#[tauri::command]
pub fn pack_presets(app: AppHandle) -> Result<Vec<Value>, String> {
    preset_payloads(&packs_root(&app)?)
}

#[tauri::command]
pub fn pack_borders(app: AppHandle) -> Result<Vec<Value>, String> {
    border_payloads(&packs_root(&app)?)
}

#[tauri::command]
pub fn pack_profile_roots(app: AppHandle, refs: Vec<PackRefInput>) -> Result<Vec<String>, String> {
    let root = packs_root(&app)?;
    let mut out = Vec::new();
    for r in refs {
        if !valid_id(&r.id) || !valid_version(&r.version) { continue; }
        let files = root.join(&r.id).join(&r.version).join("files");
        let dir = if files.join("profiles").is_dir() { files.join("profiles") } else { files };
        if dir.is_dir() { out.push(dir.to_string_lossy().into_owned()); }
    }
    Ok(out)
}

#[tauri::command]
pub fn pack_uninstall(app: AppHandle, id: String) -> Result<(), String> {
    uninstall(&packs_root(&app)?, &id)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    use zip::write::SimpleFileOptions;

    fn pack_zip(payload: &[u8], declared_hash: Option<String>) -> Vec<u8> {
        let manifest = json!({
            "schemaVersion": 1,
            "id": "org.example.test-pack",
            "name": "Test pack",
            "version": "1.0.0",
            "kind": "preset",
            "app": ">=2.4 <3",
            "license": "CC0-1.0",
            "author": { "name": "Tests" },
            "description": "A fixture.",
            "provenance": { "source": "none", "status": "unsourced", "method": "fixture" },
            "files": [{ "path": "files/preset.json", "sha256": declared_hash.unwrap_or_else(|| sha256_hex(payload)), "size": payload.len() }],
        });
        let mut writer = zip::ZipWriter::new(Cursor::new(Vec::new()));
        let options = SimpleFileOptions::default();
        writer.start_file("manifest.json", options).unwrap();
        writer.write_all(serde_json::to_string(&manifest).unwrap().as_bytes()).unwrap();
        writer.start_file("files/preset.json", options).unwrap();
        writer.write_all(payload).unwrap();
        writer.finish().unwrap().into_inner()
    }

    fn profile_zip(id: &str, rel: &str, payload: &[u8]) -> Vec<u8> {
        let manifest = json!({
            "schemaVersion": 1, "id": id, "name": "Profile pack", "version": "1.0.0",
            "kind": "profile", "app": ">=2.4 <3", "license": "CC0-1.0",
            "author": { "name": "Tests" }, "description": "A profile fixture.",
            "provenance": { "source": "fixture", "status": "estimated", "method": "fixture" },
            "files": [{ "path": rel, "sha256": sha256_hex(payload), "size": payload.len() }],
        });
        let mut writer = zip::ZipWriter::new(Cursor::new(Vec::new()));
        let options = SimpleFileOptions::default();
        writer.start_file("manifest.json", options).unwrap();
        writer.write_all(serde_json::to_string(&manifest).unwrap().as_bytes()).unwrap();
        writer.start_file(rel, options).unwrap();
        writer.write_all(payload).unwrap();
        writer.finish().unwrap().into_inner()
    }

    fn border_zip(id: &str, payload: &[u8]) -> Vec<u8> {
        let manifest = json!({
            "schemaVersion": 1, "id": id, "name": "Border pack", "version": "1.0.0",
            "kind": "border", "app": ">=2.4 <3", "license": "CC0-1.0",
            "author": { "name": "Tests" }, "description": "A border fixture.",
            "provenance": { "source": "none", "status": "unsourced", "method": "fixture" },
            "files": [{ "path": "files/border.json", "sha256": sha256_hex(payload), "size": payload.len() }],
        });
        let mut writer = zip::ZipWriter::new(Cursor::new(Vec::new()));
        let options = SimpleFileOptions::default();
        writer.start_file("manifest.json", options).unwrap();
        writer.write_all(serde_json::to_string(&manifest).unwrap().as_bytes()).unwrap();
        writer.start_file("files/border.json", options).unwrap();
        writer.write_all(payload).unwrap();
        writer.finish().unwrap().into_inner()
    }

    fn preset_zip(id: &str, payload: &[u8]) -> Vec<u8> {
        let manifest = json!({
            "schemaVersion": 1, "id": id, "name": "Preset pack", "version": "1.0.0",
            "kind": "preset", "app": ">=2.4 <3", "license": "CC0-1.0",
            "author": { "name": "Tests" }, "description": "A preset fixture.",
            "provenance": { "source": "none", "status": "unsourced", "method": "fixture" },
            "files": [{ "path": "files/preset.json", "sha256": sha256_hex(payload), "size": payload.len() }],
        });
        let mut writer = zip::ZipWriter::new(Cursor::new(Vec::new()));
        let options = SimpleFileOptions::default();
        writer.start_file("manifest.json", options).unwrap();
        writer.write_all(serde_json::to_string(&manifest).unwrap().as_bytes()).unwrap();
        writer.start_file("files/preset.json", options).unwrap();
        writer.write_all(payload).unwrap();
        writer.finish().unwrap().into_inner()
    }

    fn temp_root(name: &str) -> PathBuf {
        let root = std::env::temp_dir().join(format!("spk-packs-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        root
    }

    #[test]
    fn installs_a_valid_pack_and_lists_it() {
        let root = temp_root("ok");
        let zip = pack_zip(b"hello", None);
        let record = install_archive(&root, &zip, "C:/tmp/pack.zip", &HashSet::new()).unwrap();
        assert_eq!(record["id"], "org.example.test-pack");
        assert!(root.join("org.example.test-pack/1.0.0/files/preset.json").exists());
        let listed = list(&root).unwrap();
        assert_eq!(listed["packs"].as_array().unwrap().len(), 1);
        assert_eq!(listed["packs"][0]["name"], "Test pack");
    }

    #[test]
    fn refuses_a_bad_hash() {
        let root = temp_root("hash");
        let zip = pack_zip(b"hello", Some("0".repeat(64)));
        assert!(install_archive(&root, &zip, "x", &HashSet::new()).is_err());
        assert!(!root.join("org.example.test-pack/1.0.0").exists());
    }

    #[test]
    fn lists_a_style_from_a_border_pack() {
        let root = temp_root("borders");
        let payload = r#"{"id":"pack-paper","name":{"en":"Pack paper","zh":"包相纸"},"group":"classic","base":[240,230,220],"accent":[230,220,210],"ink":[70,60,50],"pattern":"solid","frequency":0,"duty":0}"#.as_bytes();
        let zip = border_zip("org.example.papers", payload);
        install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
        let borders = border_payloads(&root).unwrap();
        assert_eq!(borders.len(), 1);
        assert_eq!(borders[0]["style"]["id"], "pack-paper");
        assert_eq!(borders[0]["pack"]["id"], "org.example.papers");
    }

    #[test]
    fn lists_edit_presets_from_a_preset_pack() {
        let root = temp_root("presets");
        let payload = br#"{"schemaVersion":1,"kind":"edit","name":"Warm negative","params":{"filmStock":"portra"},"adjustments":{}}"#;
        let zip = preset_zip("org.example.looks", payload);
        install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
        let presets = preset_payloads(&root).unwrap();
        assert_eq!(presets.len(), 1);
        assert_eq!(presets[0]["payload"]["name"], "Warm negative");
        assert_eq!(presets[0]["pack"]["id"], "org.example.looks");
    }

    #[test]
    fn lists_the_stock_a_profile_pack_provides() {
        let root = temp_root("stocks");
        let payload = br#"{"info":{"stock":"portra_pack","name":"Portra pack","stage":"filming","use":"still","type":"negative","channel_model":"color"}}"#;
        let zip = profile_zip("org.example.portra", "files/portra_pack.json", payload);
        install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
        let listed = list(&root).unwrap();
        let stocks = listed["packs"][0]["stocks"].as_array().unwrap();
        assert_eq!(stocks.len(), 1);
        assert_eq!(stocks[0]["id"], "portra_pack");
        assert_eq!(stocks[0]["pack"]["id"], "org.example.portra");
    }

    #[test]
    fn refuses_a_profile_that_shadows_a_builtin() {
        let root = temp_root("builtin");
        let mut builtins = HashSet::new();
        builtins.insert("portra".to_string());
        let zip = profile_zip("org.example.portra", "files/portra.json", b"{}");
        let error = install_archive(&root, &zip, "x", &builtins).unwrap_err();
        assert!(error.contains("built in"), "{error}");
        assert!(!root.join("org.example.portra/1.0.0").exists());
    }

    #[test]
    fn refuses_a_second_pack_claiming_the_same_profile() {
        let root = temp_root("dupe");
        let first = profile_zip("org.example.one", "files/shared.json", b"{}");
        install_archive(&root, &first, "x", &HashSet::new()).unwrap();
        let second = profile_zip("org.example.two", "files/shared.json", b"{}");
        let error = install_archive(&root, &second, "x", &HashSet::new()).unwrap_err();
        assert!(error.contains("already provided"), "{error}");
    }

    #[test]
    fn uninstall_removes_the_pack_and_the_index_entry() {
        let root = temp_root("remove");
        let zip = pack_zip(b"hello", None);
        install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
        uninstall(&root, "org.example.test-pack").unwrap();
        assert!(!root.join("org.example.test-pack").exists());
        assert!(list(&root).unwrap()["packs"].as_array().unwrap().is_empty());
    }
}