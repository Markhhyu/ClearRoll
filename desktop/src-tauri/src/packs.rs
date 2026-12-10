//! packs.rs - the L1 content-pack installer.
//!
//! The format is `desktop/docs/PACKS.md`. A pack is one zip: a manifest at the
//! root and every payload under `files/`. The install is transactional: the
//! archive is validated and hashed, written to `.staging/`, renamed into
//! `<id>/<version>/`, and only then named by `index.json`. A pack is never read
//! before the index names it.

use std::collections::HashSet;
use std::fs::{self, OpenOptions};
use std::io::{Cursor, Read, Seek, Write};
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use semver::Version;
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use tauri::{ipc::Channel, AppHandle, Manager};
use zip::ZipArchive;
use crate::pack_install_job::{self, CancelStatus, InstallControl, InstallJob, InstallProgress, ProgressStage};

const MAX_FILES: usize = 64;
const MAX_FILE: u64 = 32 * 1024 * 1024;
const MAX_MODEL_BIN: u64 = 128 * 1024 * 1024;
const MAX_MODEL: u64 = 2 * 1024 * 1024 * 1024;
const MAX_PROFILE: u64 = 4 * 1024 * 1024; // minilab.cpp's read_bytes limit
const MAX_MANIFEST: u64 = 256 * 1024;
const MAX_PREVIEW: u64 = 1024 * 1024;
const MAX_ENTRIES: usize = 128;
const MAX_TOTAL: u64 = MAX_MODEL + 256 * 1024 * 1024;
const MAX_PATH: usize = 180;

const MODEL_RUNTIME_DLLS: [&str; 17] = [
    "files/onnxruntime.dll",
    "files/directml.dll",
    "files/msvcp140.dll",
    "files/msvcp140_1.dll",
    "files/vcruntime140.dll",
    "files/vcruntime140_1.dll",
    "files/stable-diffusion.dll",
    "files/ggml.dll",
    "files/ggml-base.dll",
    "files/ggml-vulkan.dll",
    "files/ggml-cpu.dll",
    "files/ggml-cuda.dll",
    "files/libggml.so",
    "files/libwebp.dll",
    "files/libwebpdemux.dll",
    "files/libwebpmux.dll",
    "files/libsharpyuv.dll",
];

const SMART_WORKER_CLI_NAMES: [&str; 4] = ["sd-cli.exe", "sd.exe", "sd-cli", "sd"];

fn is_model_runtime_dll(path: &str) -> bool {
    let lower = path.to_ascii_lowercase();
    if MODEL_RUNTIME_DLLS.iter().any(|allowed| *allowed == lower) || lower == "files/webm.dll" {
        return true;
    }
    lower.strip_prefix("files/").is_some_and(|name| {
        !name.contains('/')
            && name.starts_with("ggml-cpu-")
            && (name.ends_with(".dll") || name.ends_with(".so"))
    })
}

fn is_model_cli_binary(path: &str) -> bool {
    let lower = path.to_ascii_lowercase();
    lower.strip_prefix("files/").is_some_and(|name| SMART_WORKER_CLI_NAMES.contains(&name))
}

fn is_model_weight_path(path: &str) -> bool {
    let lower = path.to_ascii_lowercase();
    lower.ends_with(".onnx") || lower.ends_with(".gguf") || lower.ends_with(".safetensors")
}

const KINDS: [&str; 6] = ["profile", "lut", "preset", "border", "watermark-template", "model"];
const LICENSES: [&str; 7] = ["CC-BY-SA-4.0", "CC-BY-4.0", "CC0-1.0", "MIT", "Apache-2.0", "GPL-3.0-or-later", "GPL-3.0-only"];
const PROVENANCE: [&str; 4] = ["measured", "estimated", "community", "unsourced"];

pub(crate) fn packs_root(app: &AppHandle) -> Result<PathBuf, String> {
    let root = crate::resolve_app_data_dir(app)?.join("Packs");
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

pub(crate) fn valid_id(id: &str) -> bool {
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
    version.len() <= 128 && Version::parse(version).is_ok()
}

pub(crate) fn version_matches(version: &Version, range: &str) -> Result<bool, String> {
    let invalid = || format!("invalid version range '{range}'");
    if range.is_empty() || range.len() > 120 { return Err(invalid()); }
    let current = [version.major, version.minor, version.patch];
    let mut any = false;
    for clause in range.split(" || ") {
        let mut all = true;
        for token in clause.split(' ') {
            let (operator, operand) = [">=", "<=", ">", "<", "="].into_iter()
                .find_map(|op| token.strip_prefix(op).map(|value| (op, value))).unwrap_or(("=", token));
            let mut target = [0u64; 3];
            let mut width = 0;
            for part in operand.split('.') {
                if width == 3 || part.is_empty() || !part.bytes().all(|b| b.is_ascii_digit())
                    || part.len() > 1 && part.starts_with('0')
                {
                    return Err(invalid());
                }
                target[width] = part.parse().map_err(|_| invalid())?;
                width += 1;
            }
            use std::cmp::Ordering::{Equal, Greater, Less};
            all &= match (operator, current[..width].cmp(&target[..width])) {
                ("=", Equal) | (">", Greater) | ("<", Less)
                | (">=", Equal | Greater) | ("<=", Equal | Less) => true,
                _ => false,
            };
        }
        // Parse every alternative even if a previous clause matched.
        any |= all;
    }
    Ok(any)
}

fn app_compatible(manifest: &Value) -> Result<(), String> {
    let app = Version::parse(env!("CARGO_PKG_VERSION")).expect("application version is SemVer");
    let range = required_text(manifest, "app", "manifest")?;
    // The range evaluator compares the numeric core, allowing app betas.
    if !version_matches(&app, range)? {
        return Err(format!("pack requires app {range}; running app is {app}"));
    }
    Ok(())
}

fn requirements(manifest: &Value) -> Result<Vec<(&str, Option<&str>)>, String> {
    let Some(raw) = manifest.get("requires") else { return Ok(Vec::new()); };
    let list = raw.as_array().filter(|a| a.len() <= 16).ok_or("manifest.requires must have at most 16 entries")?;
    let mut seen = HashSet::new();
    let mut out = Vec::with_capacity(list.len());
    for requirement in list {
        let id = required_text(requirement, "id", "manifest.requires")?;
        if !valid_id(id) || text(manifest, "id") == Some(id) || !seen.insert(id) {
            return Err(format!("manifest.requires: invalid, self or duplicate dependency '{id}'"));
        }
        let range = requirement.get("version").map(|r| {
            let range = r.as_str().ok_or("manifest.requires.version must be a range string")?;
            version_matches(&Version::new(0, 0, 0), range)?;
            Ok::<_, String>(range)
        }).transpose()?;
        out.push((id, range));
    }
    Ok(out)
}

fn text<'a>(v: &'a Value, key: &str) -> Option<&'a str> { v.get(key).and_then(Value::as_str) }

fn required_text<'a>(v: &'a Value, key: &str, what: &str) -> Result<&'a str, String> {
    text(v, key).filter(|s| !s.trim().is_empty()).ok_or_else(|| format!("{what}: missing {key}"))
}

fn safe_segment(segment: &str) -> bool {
    if segment.is_empty() || segment.ends_with('.')
        || !segment.bytes().all(|c| c.is_ascii_alphanumeric() || matches!(c, b'.' | b'_' | b'-'))
    {
        return false;
    }
    let stem = segment.split('.').next().unwrap_or("").to_ascii_uppercase();
    !matches!(stem.as_str(), "CON" | "PRN" | "AUX" | "NUL")
        && !["COM", "LPT"].iter().any(|prefix| {
            stem.strip_prefix(prefix).is_some_and(|n| n.len() == 1 && matches!(n.as_bytes()[0], b'1'..=b'9'))
        })
}

fn safe_rel_path(path: &str) -> bool {
    path.len() <= MAX_PATH && path.strip_prefix("files/").is_some_and(|rest| {
        rest.split('/').count() <= 4 && rest.split('/').all(safe_segment)
    })
}

fn payload_limit(kind: &str, path: &str) -> (u64, &'static str) {
    match (kind, path) {
        ("profile", _) if stock_id_of(path).is_some() => (MAX_PROFILE, "4 MiB"),
        ("border", "files/preview.png") => (MAX_PREVIEW, "1 MiB"),
        ("model", p) if is_model_weight_path(p) => (MAX_MODEL, "2 GiB"),
        ("model", p) if is_model_runtime_dll(p) || is_model_cli_binary(p) => (MAX_MODEL_BIN, "128 MiB"),
        _ => (MAX_FILE, "32 MiB"),
    }
}

fn validate_manifest(manifest: &Value) -> Result<(), String> {
    if manifest.get("schemaVersion").and_then(Value::as_u64) != Some(1) {
        return Err("pack needs a newer ClearRoll (schemaVersion > 1)".into());
    }
    let id = required_text(manifest, "id", "manifest")?;
    if !valid_id(id) { return Err(format!("manifest: invalid id '{id}'")); }
    let name = required_text(manifest, "name", "manifest")?;
    if name.chars().count() > 80 { return Err("manifest: name is longer than 80 characters".into()); }
    let version = required_text(manifest, "version", "manifest")?;
    if !valid_version(version) { return Err(format!("manifest: invalid version '{version}'")); }
    let kind = required_text(manifest, "kind", "manifest")?;
    if !KINDS.contains(&kind) { return Err(format!("manifest: unknown kind '{kind}'")); }
    app_compatible(manifest)?;
    requirements(manifest)?;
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
        if !seen.insert(path.to_ascii_lowercase()) { return Err(format!("manifest.files: duplicate '{path}'")); }
        let sha = required_text(file, "sha256", "manifest.files")?;
        if sha.len() != 64 || !sha.chars().all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase()) {
            return Err(format!("manifest.files: bad sha256 for '{path}'"));
        }
        let size = file.get("size").and_then(Value::as_u64).ok_or_else(|| format!("manifest.files: missing size for '{path}'"))?;
        let (limit, label) = payload_limit(kind, path);
        if size > limit { return Err(format!("manifest.files: '{path}' is larger than {label}")); }
    }
    if let Some(license_file) = manifest.get("licenseFile") {
        let path = license_file.as_str().ok_or("manifest: invalid licenseFile")?;
        if !files.iter().any(|file| text(file, "path") == Some(path)) {
            return Err("manifest: licenseFile must name a listed payload".into());
        }
        let name = path.rsplit('/').next().unwrap_or_default().to_ascii_lowercase();
        if name.contains('.') && !name.ends_with(".txt") && !name.ends_with(".md") {
            return Err("manifest: licenseFile must be a plain text file".into());
        }
    }
    Ok(())
}

/// OS-owned exclusive lock on `Packs/.lock`: process exit or crash releases it
/// automatically (matching `agent_files::acquire`), preventing permanent pack
/// lockouts if the app is killed mid-install.
struct LockFile {
    _file: fs::File,
}

fn acquire_lock(root: &Path) -> Result<LockFile, String> {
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

fn read_index(root: &Path) -> Result<Value, String> {
    let path = root.join("index.json");
    match fs::read(&path) {
        Ok(bytes) => serde_json::from_slice(&bytes).map_err(|e| format!("index.json: {e}")),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(json!({ "schemaVersion": 1, "packs": {} })),
        Err(e) => Err(format!("index.json: {e}")),
    }
}

fn read_installed_manifest(root: &Path, id: &str, version: &str) -> Result<Value, String> {
    if !valid_id(id) || !valid_version(version) { return Err("invalid installed pack reference".into()); }
    let path = root.join(id).join(version).join("manifest.json");
    let mut bytes = Vec::new();
    fs::File::open(&path).map_err(|e| format!("{id} {version}: {e}"))?.take(MAX_MANIFEST + 1)
        .read_to_end(&mut bytes).map_err(|e| format!("{id} {version}: {e}"))?;
    if bytes.len() as u64 > MAX_MANIFEST { return Err(format!("{id} {version}: manifest too large")); }
    let manifest: Value = serde_json::from_slice(&bytes).map_err(|e| format!("{id} {version}: {e}"))?;
    if text(&manifest, "id") != Some(id) || text(&manifest, "version") != Some(version) {
        return Err(format!("{id} {version}: manifest identity does not match installed pack"));
    }
    Ok(manifest)
}

fn check_activation(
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

fn is_disabled(entry: &Value) -> bool { entry["disabled"].as_bool() == Some(true) }

fn known_version(entry: &Value, version: &str) -> bool {
    entry["installed"].as_array().is_some_and(|versions| versions.iter().any(|v| text(v, "version") == Some(version)))
}

fn precedence(left: &str, right: &str) -> std::cmp::Ordering {
    match (Version::parse(left), Version::parse(right)) {
        (Ok(left), Ok(right)) => left.cmp_precedence(&right),
        _ => left.cmp(right),
    }
}

fn newest_first(versions: &mut [Value]) {
    versions.sort_by(|a, b| precedence(text(b, "version").unwrap_or_default(), text(a, "version").unwrap_or_default()));
}

pub(crate) fn installed_manifest_if_usable(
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

fn write_index(root: &Path, index: &Value) -> Result<(), String> {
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

fn stock_id_of(path: &str) -> Option<String> {
    let rest = path.strip_prefix("files/")?;
    let stem = rest.strip_suffix(".json")?;
    if stem.is_empty() || stem.len() > 96 ||
        !stem.bytes().all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'-')) { return None; }
    Some(stem.to_string())
}

/** Profile ids another installed pack already provides. */
fn installed_profile_stocks(root: &Path, candidate: &str) -> Result<HashSet<String>, String> {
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

fn archived_entry_kind(mode: Option<u32>, is_dir: bool) -> bool {
    // ZIP writers are allowed to omit Unix type bits. If they supply them,
    // accept only the file type that agrees with the entry name.
    matches!((mode.unwrap_or_default() & 0o170000, is_dir),
        (0, _) | (0o040000, true) | (0o100000, false))
}

fn inspect_container<R: Read + Seek>(archive: &mut ZipArchive<R>, names: &HashSet<&str>) -> Result<(), String> {
    if archive.len() > MAX_ENTRIES { return Err("archive: more than 128 entries".into()); }
    if !archive.comment().is_empty() { return Err("archive: ZIP comments are not allowed".into()); }
    let mut seen = HashSet::new();
    for i in 0..archive.len() {
        let entry = archive.by_index_raw(i).map_err(|e| format!("archive: {e}"))?;
        let name = entry.name().map_err(|e| format!("archive: {e}"))?;
        let name = name.as_ref();
        let is_dir = entry.is_dir();
        if !archived_entry_kind(entry.unix_mode(), is_dir) {
            return Err(format!("archive: '{name}' is not a regular file or directory"));
        }
        if entry.encrypted() || !matches!(entry.compression(), zip::CompressionMethod::Stored | zip::CompressionMethod::Deflated) {
            return Err(format!("archive: '{name}' must be stored or deflated and unencrypted"));
        }
        if !seen.insert(name.trim_end_matches('/').to_ascii_lowercase()) {
            return Err(format!("archive: duplicate entry '{name}'"));
        }
        if entry.size() > entry.compressed_size().saturating_mul(100) {
            return Err(format!("archive: compression ratio exceeds 100:1 for '{name}'"));
        }
        if is_dir {
            let directory = name.strip_suffix('/').unwrap_or_default();
            if entry.size() != 0 || name != "files/" && !safe_rel_path(directory) {
                return Err(format!("archive: invalid directory '{name}'"));
            }
        } else if name != "manifest.json" && !names.contains(name) {
            return Err(format!("archive contains an unlisted file '{name}'"));
        }
    }
    Ok(())
}

fn extract_file<R: Read + Seek>(
    archive: &mut ZipArchive<R>, name: &str, limit: u64, label: &str,
) -> Result<Vec<u8>, String> {
    let entry = archive.by_name(name).map_err(|e| format!("archive: {name}: {e}"))?;
    if entry.is_dir() || !archived_entry_kind(entry.unix_mode(), false) {
        return Err(format!("archive: '{name}' is not a regular file"));
    }
    if entry.encrypted() || !matches!(entry.compression(), zip::CompressionMethod::Stored | zip::CompressionMethod::Deflated) {
        return Err(format!("archive: '{name}' must be stored or deflated and unencrypted"));
    }
    let size = entry.size();
    if size > limit { return Err(format!("archive: {name} is larger than {label}")); }
    if size > entry.compressed_size().saturating_mul(100) {
        return Err(format!("archive: compression ratio exceeds 100:1 for '{name}'"));
    }
    let mut data = Vec::with_capacity(size as usize);
    entry.take(limit + 1).read_to_end(&mut data).map_err(|e| format!("archive: {name}: {e}"))?;
    if data.len() as u64 > limit { return Err(format!("archive: {name} is larger than {label}")); }
    Ok(data)
}

struct StreamedEntry {
    size: u64,
    sha256: String,
    head: Vec<u8>,
    full: Option<Vec<u8>>,
}

fn stream_entry_to_file<R: Read + Seek>(
    archive: &mut ZipArchive<R>,
    name: &str,
    limit: u64,
    label: &str,
    dest: &Path,
    keep_bytes: bool,
    control: &InstallControl,
) -> Result<StreamedEntry, String> {
    let mut entry = archive.by_name(name).map_err(|e| format!("archive: {name}: {e}"))?;
    if entry.is_dir() || !archived_entry_kind(entry.unix_mode(), false) {
        return Err(format!("archive: '{name}' is not a regular file"));
    }
    if entry.encrypted() || !matches!(entry.compression(), zip::CompressionMethod::Stored | zip::CompressionMethod::Deflated) {
        return Err(format!("archive: '{name}' must be stored or deflated and unencrypted"));
    }
    let declared_size = entry.size();
    if declared_size > limit { return Err(format!("archive: {name} is larger than {label}")); }
    if declared_size > entry.compressed_size().saturating_mul(100) {
        return Err(format!("archive: compression ratio exceeds 100:1 for '{name}'"));
    }
    if let Some(parent) = dest.parent() { fs::create_dir_all(parent).map_err(|e| e.to_string())?; }
    let mut out = fs::File::create(dest).map_err(|e| e.to_string())?;
    let mut hasher = Sha256::new();
    let mut head = Vec::with_capacity(4096);
    let mut full = if keep_bytes { Some(Vec::with_capacity(declared_size.min(MAX_FILE) as usize)) } else { None };
    let mut buf = vec![0u8; 256 * 1024];
    let mut written = 0u64;
    loop {
        control.check()?;
        let n = entry.read(&mut buf).map_err(|e| format!("archive: {name}: {e}"))?;
        if n == 0 { break; }
        let next = written.saturating_add(n as u64);
        if next > limit {
            return Err(format!("archive: {name} is larger than {label}"));
        }
        let slice = &buf[..n];
        out.write_all(slice).map_err(|e| e.to_string())?;
        hasher.update(slice);
        if head.len() < 4096 {
            let take_head = (4096 - head.len()).min(n);
            head.extend_from_slice(&slice[..take_head]);
        }
        if let Some(ref mut captured) = full {
            captured.extend_from_slice(slice);
        }
        written = next;
    }
    out.flush().map_err(|e| e.to_string())?;
    Ok(StreamedEntry {
        size: written,
        sha256: hex(&hasher.finalize()),
        head,
        full,
    })
}

fn numeric_array(value: &Value, expected: usize) -> bool {
    value.as_array().is_some_and(|a| a.len() == expected && a.iter().all(|v| v.is_number() || v.is_null()))
}

fn matrix(value: &Value, rows: usize, cols: usize) -> bool {
    value.as_array().is_some_and(|a| a.len() == rows && a.iter().all(|row| numeric_array(row, cols)))
}

fn validate_profile(value: &Value, stem: &str) -> Result<(), String> {
    if !value["metadata"].is_object() { return Err("metadata must be an object".into()); }
    let info = &value["info"];
    if text(info, "stock") != Some(stem) { return Err("info.stock must match the filename".into()); }
    if let Some(v) = info.get("type") {
        if !matches!(v.as_str(), Some("negative" | "positive")) { return Err("invalid info.type".into()); }
    }
    let data = &value["data"];
    // The engine uses JSON null as missing spectral data (NaN); the axes,
    // unlike spectral samples, must consist of finite ordered coordinates.
    if !data["wavelengths"].as_array().is_some_and(|a| a.len() == 81 && a.iter().enumerate().all(|(i, v)| {
        v.as_f64() == Some((380 + 5 * i) as f64)
    })) {
        return Err("data.wavelengths must be 380 through 780 nm at 5 nm intervals".into());
    }
    for field in ["log_sensitivity", "channel_density"] {
        if !matrix(&data[field], 81, 3) { return Err(format!("data.{field} must be 81 × 3")); }
    }
    if !numeric_array(&data["base_density"], 81) { return Err("data.base_density must have 81 values".into()); }
    if data.get("midscale_neutral_density").is_some_and(|v| !numeric_array(v, 81)) {
        return Err("data.midscale_neutral_density must have 81 values".into());
    }
    let axis = data["log_exposure"].as_array().filter(|a| a.len() >= 2 && a.iter().all(Value::is_number)
        && a.windows(2).all(|p| p[0].as_f64() < p[1].as_f64()))
        .ok_or("data.log_exposure must be an increasing numeric array")?;
    if !matrix(&data["density_curves"], axis.len(), 3) { return Err("data.density_curves must match log_exposure × 3".into()); }
    if data.get("density_curves_layers").is_some_and(|v| {
        !v.as_array().is_some_and(|layers| layers.len() == axis.len() && layers.iter().all(|layer| matrix(layer, 3, 3)))
    }) {
        return Err("data.density_curves_layers must match log_exposure × 3 × 3".into());
    }
    if let Some(grain) = info.get("grain_structure") {
        if !grain.is_object() { return Err("info.grain_structure must be an object".into()); }
        if let Some(clump) = grain.get("clump_sigma_um") {
            if !clump.as_array().is_some_and(|a| a.len() == 3 && a.iter().all(|v| v.as_f64().is_some_and(|n| n > 0.0)))
                || grain.get("amplitude_scale").is_some_and(|v| !v.as_f64().is_some_and(|n| n > 0.0))
            {
                return Err("info.grain_structure values must be positive".into());
            }
        } else {
            required_text(grain, "status", "info.grain_structure")?;
        }
    }
    if let Some(reciprocity) = info.get("reciprocity") {
        let points = reciprocity["points"].as_array().filter(|a| a.len() >= 2)
            .ok_or("info.reciprocity needs at least two points")?;
        let mut previous = 0.0;
        for point in points {
            let pair = point.as_array().filter(|v| v.len() == 2).ok_or("invalid reciprocity point")?;
            let time = pair[0].as_f64().filter(|n| *n > previous).ok_or("reciprocity times must increase")?;
            if !pair[1].as_f64().is_some_and(|n| n >= 0.0) { return Err("invalid reciprocity stops".into()); }
            previous = time;
        }
    }
    if let Some(bandpass) = data.get("hanatos2025_adaptation_window_params") {
        if ![0, 4, 8].iter().any(|n| numeric_array(bandpass, *n)) {
            return Err("invalid data.hanatos2025_adaptation_window_params".into());
        }
    }
    if let Some(model) = data.get("density_curves_model") {
        let centers = model["centers"].as_array().filter(|v| !v.is_empty())
            .ok_or("data.density_curves_model requires centers")?;
        let cols = centers[0].as_array().filter(|v| !v.is_empty())
            .ok_or("data.density_curves_model centers must be a matrix")?.len();
        for key in ["centers", "amplitudes", "sigmas"] {
            if !matrix(&model[key], centers.len(), cols) {
                return Err(format!("data.density_curves_model.{key} does not match centers"));
            }
        }
    }
    if let Some(edr) = data.get("edr_tone_map") {
        let domain = edr["domain_log2_y"].as_array().filter(|v| v.len() == 2 && v.iter().all(Value::is_number));
        let target = edr["target_log2_y"].as_array().filter(|v| v.len() >= 2 && v.iter().all(Value::is_number));
        let toe = edr["toe_y"].as_f64().filter(|v| *v > 0.0);
        let shoulder = edr.get("shoulder_y").map_or(Some(1.0), Value::as_f64);
        if edr["version"].as_u64() != Some(1) || target.is_none()
            || !domain.is_some_and(|v| v[0].as_f64() < v[1].as_f64())
            || !toe.zip(shoulder).is_some_and(|(toe, shoulder)| toe < shoulder)
        {
            return Err("invalid data.edr_tone_map".into());
        }
    }
    Ok(())
}

fn validate_watermark(value: &Value) -> Result<(), String> {
    if !value["text"].as_str().is_some_and(|s| !s.trim().is_empty() && s.len() <= 200 && !s.chars().any(char::is_control)) {
        return Err("watermark text must be 1..200 bytes of printable UTF-8".into());
    }
    if value.get("font").is_some() && !matches!(text(value, "font"), Some("sans" | "hand" | "cjk")) {
        return Err("watermark font must name a bundled font: sans, hand or cjk".into());
    }
    if !matches!(text(value, "position"), Some("bottom-right" | "bottom-left" | "top-right" | "top-left" | "center")) {
        return Err("invalid watermark position".into());
    }
    if !in_range(&value["opacity"], 0.05, 1.0) || !in_range(&value["size"], 0.01, 0.20) {
        return Err("watermark opacity or size is outside the allowed range".into());
    }
    Ok(())
}

fn in_range(value: &Value, low: f64, high: f64) -> bool {
    value.as_f64().is_some_and(|n| (low..=high).contains(&n))
}

fn validate_preset(value: &Value) -> Result<(), String> {
    if value["schemaVersion"].as_u64() != Some(1) { return Err("preset schemaVersion must be 1".into()); }
    required_text(value, "name", "preset")?;
    match text(value, "kind") {
        Some("edit") => {
            if !value["params"].is_object() { return Err("edit preset params must be an object".into()); }
            if value.get("adjustments").is_some_and(|v| !v.is_object()) {
                return Err("edit preset adjustments must be an object".into());
            }
            for field in ["filmStock", "printStock"] {
                if value["params"].get(field).is_some_and(|v| !v.as_str().is_some_and(|s| !s.trim().is_empty())) {
                    return Err(format!("edit preset params.{field} must be a stock id"));
                }
            }
            if ["geometry", "crop", "masks"].iter().any(|k| value.get(k).is_some()) {
                return Err("edit presets cannot contain frame geometry or masks".into());
            }
        }
        Some("export") => {
            let recipe = &value["recipe"];
            if !recipe.is_object() || ["id", "name", "folder"].iter().any(|k| recipe.get(k).is_some()) {
                return Err("export preset recipe must omit id, name and folder".into());
            }
            if !matches!(text(recipe, "format"), Some("jpeg" | "png" | "tiff" | "di"))
                || !matches!(recipe["bitDepth"].as_u64(), Some(8 | 16))
                || !matches!(text(recipe, "colorSpace"), Some("sRGB" | "display-p3" | "prophoto" | "adobe-rgb" | "rec2020"))
                || !in_range(&recipe["quality"], 1.0, 100.0) || recipe["longEdge"].as_u64().is_none()
                || !matches!(text(recipe, "existing"), Some("addSuffix" | "overwrite" | "skip"))
                || !recipe["subfolder"].as_str().is_some_and(|s| s.is_empty() || (
                    !s.contains(['/', '\\', ':']) && s != "." && s != ".."))
                || !recipe["naming"]["separator"].is_string()
            {
                return Err("invalid export preset recipe".into());
            }
            for field in ["order", "tokens"] {
                if !recipe["naming"][field].as_array().is_some_and(|v| v.iter().all(|t|
                    matches!(t.as_str(), Some("originalName" | "filmStock" | "printStock" | "date"))))
                {
                    return Err(format!("invalid export preset naming.{field}"));
                }
            }
            if recipe.get("tiffCompression").is_some_and(|v| !matches!(v.as_str(), Some("none" | "lzw" | "deflate")))
                || ["embedsPreview", "instantFrame"].iter().any(|k| recipe.get(k).is_some_and(|v| !v.is_boolean()))
            {
                return Err("invalid export preset TIFF or instant-frame options".into());
            }
            if let Some(watermark) = recipe.get("watermark") { validate_watermark(watermark)?; }
        }
        _ => return Err("preset kind must be edit or export".into()),
    }
    Ok(())
}

fn validate_border(value: &Value) -> Result<(), String> {
    required_text(value, "id", "border")?;
    required_text(&value["name"], "en", "border.name")?;
    required_text(&value["name"], "zh", "border.name")?;
    if value.get("auto").is_some() || value.get("pack").is_some() {
        return Err("border must not contain built-in or runtime markers".into());
    }
    if !matches!(text(value, "group"), Some("classic" | "color" | "pattern" | "metal")) {
        return Err("unknown border group".into());
    }
    if !matches!(text(value, "pattern"), Some("solid" | "gradient" | "stripes" | "rainbow" | "dots" | "checker" | "pinstripe")) {
        return Err("unknown border pattern".into());
    }
    for color in ["base", "accent", "ink"] {
        if !value[color].as_array().is_some_and(|arr| arr.len() == 3 &&
            arr.iter().all(|v| v.as_u64().is_some_and(|n| n <= 255)))
        {
            return Err(format!("border {color} must be three integers from 0 to 255"));
        }
    }
    if !value["frequency"].as_u64().is_some_and(|n| n <= 255) || !in_range(&value["duty"], 0.0, 1.0) {
        return Err("border frequency or duty is outside the host range".into());
    }
    Ok(())
}

fn lut_triple(mut values: std::str::SplitAsciiWhitespace<'_>) -> Option<[f64; 3]> {
    let mut out = [0.0_f64; 3];
    for value in &mut out { *value = values.next()?.parse().ok()?; }
    (values.next().is_none() && out.iter().all(|v| v.is_finite())).then_some(out)
}

fn validate_cube(bytes: &[u8]) -> Result<(), String> {
    let source = std::str::from_utf8(bytes).map_err(|e| format!("invalid cube text: {e}"))?;
    let mut size: Option<usize> = None;
    let mut samples = 0;
    for raw in source.lines() {
        let line = raw.split('#').next().unwrap_or("").trim();
        let mut words = line.split_ascii_whitespace();
        let Some(first) = words.next() else { continue; };
        match first {
            "TITLE" if samples == 0 && words.next().is_some() => {}
            "DOMAIN_MIN" | "DOMAIN_MAX" if samples == 0 && lut_triple(words.clone()).is_some() => {}
            "LUT_3D_SIZE" if samples == 0 && size.is_none() => {
                size = words.next().and_then(|n| n.parse().ok()).filter(|n| matches!(n, 17 | 33 | 65));
                if size.is_none() || words.next().is_some() { return Err("LUT_3D_SIZE must be 17, 33 or 65".into()); }
            }
            _ => {
                let side = size.ok_or("cube needs LUT_3D_SIZE before any samples")?;
                if lut_triple(line.split_ascii_whitespace()).is_none() {
                    return Err("cube sample must be three finite numbers".into());
                }
                samples += 1;
                if samples > side.pow(3) { return Err(format!("cube must contain exactly {} samples", side.pow(3))); }
            }
        }
    }
    let expected = size.ok_or("cube is missing LUT_3D_SIZE")?.pow(3);
    if samples != expected { return Err(format!("cube contains {samples} samples; expected {expected}")); }
    Ok(())
}

fn validate_lut_descriptor(value: &Value) -> Result<(), String> {
    if text(value, "kind") != Some("lut") || value["schemaVersion"].as_u64() != Some(1) {
        return Err("LUT descriptor must have kind 'lut' and schemaVersion 1".into());
    }
    required_text(value, "title", "LUT descriptor")?;
    for key in ["input", "output"] {
        if !matches!(text(value, key), Some("srgb" | "display-p3" | "prophoto" | "linear" | "cineon" | "log3")) {
            return Err(format!("unknown LUT descriptor {key} encoding"));
        }
    }
    let triple = |key: &str| value[key].as_array().filter(|a| a.len() == 3 && a.iter().all(Value::is_number));
    if !triple("domainMin").zip(triple("domainMax")).is_some_and(|(lo, hi)| {
        lo.iter().zip(hi).all(|(lo, hi)| lo.as_f64() < hi.as_f64())
    }) {
        return Err("LUT descriptor domains must be increasing numeric triples".into());
    }
    Ok(())
}

fn validate_model_descriptor(value: &Value) -> Result<(), String> {
    let task = required_text(value, "task", "model descriptor")?;
    if !matches!(task, "subject-segmentation" | "inpaint-fast" | "inpaint-smart") {
        return Err("model descriptor 'task' must be 'subject-segmentation', 'inpaint-fast', or 'inpaint-smart'".into());
    }
    let default_backend = if task == "inpaint-smart" { "sd-worker" } else { "onnx" };
    let backend = match value.get("backend") {
        Some(raw) => raw.as_str().filter(|b| matches!(*b, "onnx" | "sd-worker"))
            .ok_or("model descriptor 'backend' must be 'onnx' or 'sd-worker'")?,
        None => default_backend,
    };
    if task == "subject-segmentation" && backend != "onnx" {
        return Err("model descriptor 'subject-segmentation' requires 'onnx' backend".into());
    }
    let file = required_text(value, "file", "model descriptor")?;
    let lower = file.to_ascii_lowercase();
    let ext_ok = match backend {
        "onnx" => lower.ends_with(".onnx"),
        "sd-worker" => lower.ends_with(".gguf") || lower.ends_with(".safetensors"),
        _ => false,
    };
    if !safe_segment(file) || !ext_ok {
        return Err(match backend {
            "onnx" => "model descriptor 'file' must be a single-segment .onnx filename".into(),
            _ => "model descriptor 'file' must be a single-segment .gguf or .safetensors filename".into(),
        });
    }
    if let Some(precision) = value.get("precision") {
        if !matches!(precision.as_str(), Some("fp16" | "fp32" | "q4" | "q5" | "q8" | "fp8")) {
            return Err("model descriptor 'precision' must be 'fp16', 'fp32', 'q4', 'q5', 'q8', or 'fp8'".into());
        }
    }
    if let Some(size) = value.get("inputSize") {
        if !size.as_u64().is_some_and(|n| (64..=4096).contains(&n)) {
            return Err("model descriptor 'inputSize' must be an integer between 64 and 4096".into());
        }
    }
    let check_triple = |key: &str, positive: bool| -> Result<(), String> {
        let Some(raw) = value.get(key) else { return Ok(()); };
        let arr = raw.as_array().filter(|a| a.len() == 3)
            .ok_or_else(|| format!("model descriptor '{key}' must be a 3-number array"))?;
        for item in arr {
            let v = item.as_f64()
                .ok_or_else(|| format!("model descriptor '{key}' entries must be finite numbers"))?;
            if !v.is_finite() || (positive && !(v > 1e-6)) {
                return Err(format!("model descriptor '{key}' contains an invalid value"));
            }
        }
        Ok(())
    };
    check_triple("mean", false)?;
    check_triple("std", true)?;
    if let Some(act) = value.get("activation") {
        if !matches!(act.as_str(), Some("minmax" | "sigmoid")) {
            return Err("model descriptor 'activation' must be 'minmax' or 'sigmoid'".into());
        }
    }
    if let Some(cli) = value.get("cli") {
        if task != "inpaint-smart" || backend != "sd-worker" {
            return Err("model descriptor 'cli' is only valid for inpaint-smart sd-worker packs".into());
        }
        let name = cli.as_str().map(str::to_ascii_lowercase).ok_or("model descriptor 'cli' must be a filename")?;
        if !SMART_WORKER_CLI_NAMES.contains(&name.as_str()) {
            return Err("model descriptor 'cli' must be sd-cli(.exe) or sd(.exe)".into());
        }
    }
    Ok(())
}

fn validate_binary_or_weight_head(kind: &str, path: &str, head: &[u8], len: u64) -> Result<bool, String> {
    if kind == "model" && (is_model_runtime_dll(path) || is_model_cli_binary(path)) {
        let lower = path.to_ascii_lowercase();
        let needs_pe = lower.ends_with(".dll") || lower.ends_with(".exe");
        if len < 1024 || (needs_pe && !head.starts_with(b"MZ")) || (!needs_pe && !head.starts_with(b"\x7fELF")) {
            return Err(format!("model binary '{path}' must be a valid native executable/library, not an LFS pointer or stub"));
        }
        return Ok(true);
    }
    if kind == "model" && path != "files/model.json" {
        if len < 1024 || head.starts_with(b"version https://git-lfs.github.com/spec/v1") {
            return Err("model payload must be a valid model weight file, not an LFS pointer or stub".into());
        }
        return Ok(true);
    }
    Ok(false)
}

fn validate_payload(kind: &str, path: &str, bytes: &[u8]) -> Result<(), String> {
    if kind == "lut" && path != "files/lut.json" { return validate_cube(bytes); }
    if validate_binary_or_weight_head(kind, path, bytes, bytes.len() as u64)? {
        return Ok(());
    }
    if kind == "border" && path == "files/preview.png" {
        if !bytes.starts_with(b"\x89PNG\r\n\x1a\n\0\0\0\x0dIHDR")
            || !bytes.get(16..24).is_some_and(|dims| dims.chunks_exact(4).all(|dim| {
                (1..=1024).contains(&u32::from_be_bytes(dim.try_into().unwrap()))
            }))
        {
            return Err("preview.png must have PNG dimensions at most 1024 × 1024".into());
        }
        return Ok(());
    }
    let value: Value = serde_json::from_slice(bytes).map_err(|err| format!("invalid JSON: {err}"))?;
    match kind {
        "profile" => validate_profile(&value, &stock_id_of(path).ok_or("invalid profile filename")?),
        "preset" => validate_preset(&value),
        "border" => validate_border(&value),
        "watermark-template" => validate_watermark(&value),
        "lut" => validate_lut_descriptor(&value),
        "model" => validate_model_descriptor(&value),
        _ => unreachable!(),
    }
}

fn validate_payload_names(kind: &str, files: &[Value], license: Option<&str>) -> Result<(), String> {
    let payload: Vec<_> = files.iter().filter_map(|f| text(f, "path")).filter(|p| Some(*p) != license).collect();
    let valid = match kind {
        "profile" => payload.len() == 1 && stock_id_of(payload[0]).is_some(),
        "preset" => payload == ["files/preset.json"],
        "border" => payload.contains(&"files/border.json") && payload.iter().all(|p| matches!(*p, "files/border.json" | "files/preview.png")),
        "watermark-template" => payload == ["files/watermark.json"],
        "lut" => payload.len() == 2 && payload.contains(&"files/lut.json")
            && payload.iter().any(|p| p.to_ascii_lowercase().ends_with(".cube")),
        "model" => {
            let weight_count = payload.iter().filter(|p| is_model_weight_path(p)).count();
            payload.contains(&"files/model.json")
                && weight_count == 1
                && payload.iter().all(|p| *p == "files/model.json"
                    || is_model_weight_path(p)
                    || is_model_runtime_dll(p)
                    || is_model_cli_binary(p))
        }
        _ => false,
    };
    if !valid { return Err(format!("invalid {kind} payload file set")); }
    Ok(())
}

/** One install, against a Packs directory. Returns the installed record. */
pub fn install_archive(
    root: &Path,
    bytes: &[u8],
    source_path: &str,
    builtin_stocks: &HashSet<String>,
) -> Result<Value, String> {
    install_archive_as(root, bytes, json!({ "kind": "file", "path": source_path }), builtin_stocks, None, &InstallControl::default())
}

#[cfg(test)]
pub(crate) fn install_repository_archive(
    root: &Path, bytes: &[u8], index_url: &str, builtin_stocks: &HashSet<String>,
    expected: (&str, &str, &str), control: &InstallControl,
) -> Result<Value, String> {
    install_archive_as(root, bytes, json!({ "kind": "repository", "url": index_url }), builtin_stocks, Some(expected), control)
}

pub(crate) fn install_repository_file(
    root: &Path, archive_path: &Path, archive_size: u64, archive_sha256: &str, index_url: &str,
    builtin_stocks: &HashSet<String>, expected: (&str, &str, &str), control: &InstallControl,
) -> Result<Value, String> {
    let file = fs::File::open(archive_path).map_err(|e| format!("{}: {e}", archive_path.display()))?;
    install_archive_reader(
        root,
        file,
        archive_size,
        archive_sha256,
        json!({ "kind": "repository", "url": index_url }),
        builtin_stocks,
        Some(expected),
        control,
    )
}

pub fn install_archive_file(
    root: &Path,
    archive_path: &Path,
    archive_size: u64,
    archive_sha256: &str,
    source_path: &str,
    builtin_stocks: &HashSet<String>,
    control: &InstallControl,
) -> Result<Value, String> {
    let file = fs::File::open(archive_path).map_err(|e| format!("{}: {e}", archive_path.display()))?;
    install_archive_reader(
        root,
        file,
        archive_size,
        archive_sha256,
        json!({ "kind": "file", "path": source_path }),
        builtin_stocks,
        None,
        control,
    )
}

/// Cleans up only the directory created by this install, never earlier
/// versions. After rename, ownership switches from staging to destination.
struct InstallDirectory(Option<PathBuf>);

impl Drop for InstallDirectory {
    fn drop(&mut self) {
        if let Some(path) = &self.0 { let _ = fs::remove_dir_all(path); }
    }
}

fn install_archive_as(
    root: &Path, bytes: &[u8], source: Value, builtin_stocks: &HashSet<String>,
    expected: Option<(&str, &str, &str)>, control: &InstallControl,
) -> Result<Value, String> {
    let sha = sha256_hex(bytes);
    install_archive_reader(root, Cursor::new(bytes), bytes.len() as u64, &sha, source, builtin_stocks, expected, control)
}

fn install_archive_reader<R: Read + Seek>(
    root: &Path,
    reader: R,
    archive_size: u64,
    archive_sha256: &str,
    source: Value,
    builtin_stocks: &HashSet<String>,
    expected: Option<(&str, &str, &str)>,
    control: &InstallControl,
) -> Result<Value, String> {
    control.progress(ProgressStage::Verifying, None, None)?;
    if archive_size > MAX_TOTAL { return Err(format!("archive is larger than {} MiB", MAX_TOTAL / (1024 * 1024))); }
    let _lock = acquire_lock(root)?;
    let mut archive = ZipArchive::new(reader).map_err(|e| format!("not a zip: {e}"))?;
    let manifest_bytes = extract_file(&mut archive, "manifest.json", MAX_MANIFEST, "256 KiB")?;
    let manifest: Value = serde_json::from_slice(&manifest_bytes).map_err(|e| format!("manifest.json: {e}"))?;
    validate_manifest(&manifest)?;
    let id = text(&manifest, "id").unwrap().to_string();
    let version = text(&manifest, "version").unwrap().to_string();
    let kind = text(&manifest, "kind").unwrap().to_string();
    if expected.is_some_and(|expected| expected != (id.as_str(), version.as_str(), kind.as_str())) {
        return Err("pack manifest identity does not match the signed repository index".into());
    }
    let files = manifest.get("files").and_then(Value::as_array).unwrap();
    let license = text(&manifest, "licenseFile");
    validate_payload_names(&kind, files, license)?;
    let listed = files.iter().filter_map(|f| text(f, "path")).collect();
    inspect_container(&mut archive, &listed)?;
    let mut index = read_index(root)?;
    let packs = index.get("packs").and_then(Value::as_object).ok_or("index.json: packs is not an object")?;
    let existing = packs.get(&id);
    if expected.is_some() && existing.and_then(|e| e["ignoredVersions"].as_array()).is_some_and(|versions| {
        versions.iter().any(|v| v.as_str().is_some_and(|old| precedence(old, &version).is_eq()))
    }) {
        return Err(format!("{id} {version} is ignored"));
    }
    let previous = existing.and_then(|entry| text(entry, "active"));
    let activate = existing.is_none() || (!existing.is_some_and(is_disabled) &&
        previous.is_some_and(|v| precedence(v, &version).is_lt()));
    if activate { check_activation(root, packs, &id, &manifest, &mut HashSet::new(), &mut HashSet::new())?; }
    control.check()?;
    let sha = archive_sha256.to_string();
    if let Some(old) = existing.and_then(|entry| entry["installed"].as_array())
        .and_then(|versions| versions.iter().find(|record| {
            text(record, "version").is_some_and(|old_version| precedence(old_version, &version).is_eq())
        }))
    {
        if text(old, "sha256") != Some(&sha) {
            return Err(format!("{id} {version} is already installed with different bytes"));
        }
        control.check()?;
        return Ok(json!({ "id": id, "version": old["version"], "kind": kind, "name": manifest["name"], "record": old }));
    }
    if existing.is_some_and(|entry| !entry["installed"].is_array()) {
        return Err("index.json: installed is not an array".into());
    }
    if kind == "profile" {
        let installed = installed_profile_stocks(root, &id)?;
        let mut seen = HashSet::new();
        for file in files {
            let path = text(file, "path").unwrap();
            if Some(path) == license { continue; }
            let Some(stem) = stock_id_of(path) else {
                return Err(format!("profile payload '{path}' must be files/<stock>.json"));
            };
            if !seen.insert(stem.clone()) { return Err(format!("two payloads claim the stock '{stem}'")); }
            if builtin_stocks.iter().any(|s| s.eq_ignore_ascii_case(&stem)) {
                return Err(format!("profile '{stem}' is built in; a pack cannot replace it"));
            }
            if installed.contains(&stem.to_ascii_lowercase()) {
                return Err(format!("profile '{stem}' is already provided by an installed pack"));
            }
        }
    }
    let mut total: u64 = manifest_bytes.len() as u64;
    for file in files {
        let size = file.get("size").and_then(Value::as_u64).unwrap();
        total = total.saturating_add(size);
        if total > MAX_TOTAL { return Err(format!("pack is larger than {} MiB", MAX_TOTAL / (1024 * 1024))); }
    }
    let staging_root = root.join(".staging");
    let total_files = files.len() as u64;
    let staged_files = total_files + 1;
    control.progress(ProgressStage::Staging, Some(0), Some(staged_files))?;
    fs::create_dir_all(&staging_root).map_err(|e| e.to_string())?;
    let staging = staging_root.join(format!("{id}-{version}-{}", SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0)));
    fs::create_dir(&staging).map_err(|e| e.to_string())?;
    let mut remove = InstallDirectory(Some(staging.clone()));
    fs::write(staging.join("manifest.json"), &manifest_bytes).map_err(|e| e.to_string())?;
    control.progress(ProgressStage::Staging, Some(1), Some(staged_files))?;
    control.check()?;

    let mut model_json_bytes: Option<Vec<u8>> = None;
    control.progress(ProgressStage::Verifying, Some(0), Some(total_files))?;
    for (position, file) in files.iter().enumerate() {
        control.check()?;
        let path = text(file, "path").unwrap();
        let expected_sha = text(file, "sha256").unwrap();
        let expected_size = file.get("size").and_then(Value::as_u64).unwrap();
        let (limit, label) = payload_limit(&kind, path);
        let needs_in_mem = Some(path) == license
            || (kind == "model" && path == "files/model.json")
            || kind != "model";
        let streamed = stream_entry_to_file(
            &mut archive,
            path,
            limit,
            label,
            &staging.join(path),
            needs_in_mem,
            control,
        )?;
        if streamed.size != expected_size {
            return Err(format!("'{}' is {} bytes, manifest says {expected_size}", path, streamed.size));
        }
        if streamed.sha256 != expected_sha {
            return Err(format!("'{}' hash does not match the manifest", path));
        }
        if Some(path) == license {
            let data = streamed.full.as_deref().unwrap_or_default();
            if !std::str::from_utf8(data).ok().is_some_and(|s| !s.trim().is_empty() && !s.contains('\0')) {
                return Err(format!("{path}: licenseFile must contain UTF-8 text"));
            }
        } else if let Some(ref data) = streamed.full {
            validate_payload(&kind, path, data).map_err(|err| format!("{path}: {err}"))?;
            if kind == "model" && path == "files/model.json" {
                model_json_bytes = Some(data.clone());
            }
        } else {
            validate_binary_or_weight_head(&kind, path, &streamed.head, streamed.size)
                .map_err(|err| format!("{path}: {err}"))?;
        }
        control.progress(ProgressStage::Verifying, Some(position as u64 + 1), Some(total_files))?;
        control.progress(ProgressStage::Staging, Some(position as u64 + 2), Some(staged_files))?;
        control.check()?;
    }
    if kind == "model" {
        let model_json = model_json_bytes.as_deref()
            .and_then(|bytes| serde_json::from_slice::<Value>(bytes).ok())
            .ok_or_else(|| "missing files/model.json".to_string())?;
        let expected_rel = format!("files/{}", text(&model_json, "file").unwrap_or_default());
        if !staging.join(&expected_rel).is_file() {
            return Err(format!("files/model.json references missing file '{expected_rel}'"));
        }
        if let Some(cli) = text(&model_json, "cli").filter(|c| !c.is_empty()) {
            let cli_rel = format!("files/{cli}");
            if !staging.join(&cli_rel).is_file() {
                return Err(format!("files/model.json references missing cli '{cli_rel}'"));
            }
        }
    }
    let packs = index.get_mut("packs").and_then(Value::as_object_mut).ok_or("index.json: packs is not an object")?;
    let entry = packs.entry(id.clone()).or_insert_with(|| json!({ "active": null, "installed": [], "ignoredVersions": [] }));
    if activate { entry["active"] = json!(version); }
    let record = json!({
        "version": version,
        "installedAt": iso_now(),
        "source": source,
        "sha256": sha,
        "manifestSha256": sha256_hex(&manifest_bytes),
        "size": archive_size,
        "provenance": manifest["provenance"]["status"],
        "license": manifest["license"],
        "kind": kind,
        "name": manifest["name"],
        "stocks": [],
    });
    let installed = entry["installed"].as_array_mut().ok_or("index.json: installed is not an array")?;
    installed.push(record.clone());
    newest_first(installed);
    let id_dir = root.join(&id);
    let destination = id_dir.join(&version);
    control.begin_commit()?;
    fs::create_dir_all(&id_dir).map_err(|e| e.to_string())?;
    // There was no matching index record under the lock. A directory here
    // is a leftover from an interrupted commit or an uninstall whose file
    // cleanup failed. Move it out of the live pack paths before retrying.
    match fs::symlink_metadata(&destination) {
        Ok(_) => {
            let orphan = staging_root.join(format!(".orphan-{}", staging.file_name().unwrap().to_string_lossy()));
            fs::rename(&destination, &orphan).map_err(|e| {
                format!("could not move pack files left by a previous operation at {}: {e}", destination.display())
            })?;
            if let Err(e) = fs::remove_dir_all(&orphan) {
                log::warn!("Retained unindexed pack files at {}: {e}", orphan.display());
            }
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
        Err(e) => return Err(format!("{}: {e}", destination.display())),
    }
    fs::rename(&staging, &destination).map_err(|e| format!("cannot move the pack into place: {e}"))?;
    remove.0 = Some(destination);
    write_index(root, &index)?;
    remove.0 = None;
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

/** Active JSON payloads use the same pack identity envelope across kinds. */
fn active_json_payloads(root: &Path, kind: &str, filename: &str) -> Result<Vec<Value>, String> {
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

fn preset_payloads(root: &Path) -> Result<Vec<Value>, String> {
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
pub fn active_segmentation_model_path(root: &Path) -> Option<PathBuf> {
    active_ai_models(root)
        .into_iter()
        .find(|m| m.task == "subject-segmentation")
        .map(|m| m.path)
}

/** Active border options and retained style payloads for pinned frames. */
fn border_payloads(root: &Path) -> Result<Vec<Value>, String> {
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

fn set_active(root: &Path, id: &str, version: Option<&str>) -> Result<(), String> {
    if !valid_id(id) { return Err("invalid pack id".into()); }
    let _lock = acquire_lock(root)?;
    let mut index = read_index(root)?;
    let packs = index["packs"].as_object().ok_or("index.json: packs is not an object")?;
    let entry = packs.get(id).ok_or_else(|| format!("{id} is not installed"))?;
    if let Some(version) = version {
        if !valid_version(version) || !known_version(entry, version) {
            return Err(format!("{id} {version} is not installed"));
        }
        let manifest = read_installed_manifest(root, id, version)?;
        check_activation(root, packs, id, &manifest, &mut HashSet::new(), &mut HashSet::new())?;
    }
    index["packs"][id]["active"] = json!(version);
    index["packs"][id]["disabled"] = json!(version.is_none());
    write_index(root, &index)
}

fn set_ignored(root: &Path, id: &str, version: &str, ignored: bool) -> Result<(), String> {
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
fn remove_from_index(index: &mut Value, id: &str, version: Option<&str>) -> Result<bool, String> {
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

fn uninstall_impact(root: &Path, id: &str, version: Option<&str>) -> Result<Vec<String>, String> {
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

fn uninstall_target(root: &Path, id: &str, version: Option<&str>) -> Result<(), String> {
    let _lock = acquire_lock(root)?;
    let mut index = read_index(root)?;
    let whole_pack = remove_from_index(&mut index, id, version)?;
    write_index(root, &index)?;
    let dir = if whole_pack { root.join(id) } else { root.join(id).join(version.unwrap()) };
    match fs::remove_dir_all(&dir) {
        Ok(()) => Ok(()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(format!("Removed from the pack index, but could not clean up {}: {e}", dir.display())),
    }
}

pub fn uninstall(root: &Path, id: &str) -> Result<(), String> {
    uninstall_target(root, id, None)
}

fn uninstall_version(root: &Path, id: &str, version: &str) -> Result<(), String> {
    uninstall_target(root, id, Some(version))
}

/** The profile ids the bundled engine already knows. */
pub(crate) fn builtin_profile_stocks(app: &AppHandle) -> HashSet<String> {
    let mut dirs: Vec<PathBuf> = Vec::new();
    for env_key in ["CLEARROLL_HOST_DIR", "SPEKTRALAB_HOST_DIR"] {
        if let Ok(dir) = std::env::var(env_key) {
            if !dir.is_empty() {
                dirs.push(Path::new(&dir).join("engine").join("profiles"));
            }
        }
    }
    if let Ok(res) = app.path().resource_dir() {
        dirs.push(res.join("host").join("engine").join("profiles"));
    }
    // A development build stages the host under the checkout's build/.
    let host_dir = if cfg!(windows) { "host-win-x64" } else { "host-linux-x64" };
    dirs.push(Path::new(env!("CARGO_MANIFEST_DIR")).join("..").join("..").join("build").join(host_dir).join("engine").join("profiles"));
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

fn hash_local_archive(path: &str, control: &InstallControl) -> Result<(u64, String), String> {
    control.check()?;
    let mut file = fs::File::open(path).map_err(|e| format!("{path}: {e}"))?;
    let total = file.metadata().ok().map(|m| m.len());
    if total.is_some_and(|size| size > MAX_TOTAL) { return Err(format!("archive is larger than {} MiB", MAX_TOTAL / (1024 * 1024))); }
    control.progress(ProgressStage::Reading, Some(0), total)?;
    let mut hasher = Sha256::new();
    let mut buffer = vec![0u8; 256 * 1024];
    let mut read_bytes = 0u64;
    let mut reported = 0u64;
    loop {
        control.check()?;
        let count = file.read(&mut buffer).map_err(|e| format!("{path}: {e}"))?;
        if count == 0 { break; }
        read_bytes = read_bytes.saturating_add(count as u64);
        if read_bytes > MAX_TOTAL { return Err(format!("archive is larger than {} MiB", MAX_TOTAL / (1024 * 1024))); }
        hasher.update(&buffer[..count]);
        if read_bytes - reported >= 1024 * 1024 {
            reported = read_bytes;
            control.progress(ProgressStage::Reading, Some(reported), total.filter(|t| *t >= reported))?;
        }
    }
    control.progress(ProgressStage::Reading, Some(read_bytes), Some(read_bytes))?;
    Ok((read_bytes, hex(&hasher.finalize())))
}

#[tauri::command]
pub async fn pack_install(app: AppHandle, path: String) -> Result<Value, String> {
    pack_install_with_progress(app, path, None, None).await
}

#[tauri::command]
pub async fn pack_install_tracked(
    app: AppHandle, path: String, operation_id: String, progress: Channel<InstallProgress>,
) -> Result<Value, String> {
    pack_install_with_progress(app, path, Some(operation_id), Some(progress)).await
}

async fn pack_install_with_progress(
    app: AppHandle, path: String, operation_id: Option<String>, progress: Option<Channel<InstallProgress>>,
) -> Result<Value, String> {
    let job = InstallJob::register(operation_id)?;
    if let Some(progress) = progress { job.control.set_reporter(move |update| { let _ = progress.send(update); }); }
    let control = job.control.clone();
    let app_clone = app.clone();
    let result = tauri::async_runtime::spawn_blocking(move || {
        let root = packs_root(&app_clone)?;
        let (size, sha) = hash_local_archive(&path, &control)?;
        let builtins = builtin_profile_stocks(&app_clone);
        install_archive_file(&root, Path::new(&path), size, &sha, &path, &builtins, &control)
    }).await.map_err(|e| e.to_string()).and_then(|result| result);
    match &result {
        Ok(installed) => {
            log::info!(
                target: "packs",
                "pack installed: {}@{}",
                installed["id"].as_str().unwrap_or("?"),
                installed["version"].as_str().unwrap_or("?")
            );
            crate::sync_segmentation_model(&app);
        }
        Err(err) if err.contains("cancelled") => {
            log::warn!(target: "packs", "local pack install cancelled");
        }
        Err(err) => {
            log::error!(target: "packs", "local pack install failed: {err}");
        }
    }
    job.control.finish(result)
}

#[tauri::command]
pub fn pack_cancel_install(operation_id: String) -> Result<CancelStatus, String> {
    pack_install_job::cancel_install(&operation_id)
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
pub fn pack_watermarks(app: AppHandle) -> Result<Vec<Value>, String> {
    active_json_payloads(&packs_root(&app)?, "watermark-template", "files/watermark.json")
}

#[tauri::command]
pub fn pack_borders(app: AppHandle) -> Result<Vec<Value>, String> {
    border_payloads(&packs_root(&app)?)
}

#[tauri::command]
pub fn pack_profile_roots(app: AppHandle, refs: Vec<PackRefInput>) -> Result<Vec<String>, String> {
    let root = packs_root(&app)?;
    let index = read_index(&root)?;
    let packs = index["packs"].as_object().ok_or("index.json: packs is not an object")?;
    let mut out = Vec::new();
    for r in refs {
        let Ok(manifest) = installed_manifest_if_usable(&root, packs, &r.id, &r.version) else { continue; };
        if text(&manifest, "kind") != Some("profile") { continue; }
        let files = root.join(&r.id).join(&r.version).join("files");
        let dir = if files.join("profiles").is_dir() { files.join("profiles") } else { files };
        if dir.is_dir() { out.push(dir.to_string_lossy().into_owned()); }
    }
    Ok(out)
}

#[tauri::command]
pub fn pack_set_active(app: AppHandle, id: String, version: Option<String>) -> Result<(), String> {
    set_active(&packs_root(&app)?, &id, version.as_deref())?;
    crate::sync_segmentation_model(&app);
    Ok(())
}

#[tauri::command]
pub fn pack_set_ignored(app: AppHandle, id: String, version: String, ignored: bool) -> Result<(), String> {
    set_ignored(&packs_root(&app)?, &id, &version, ignored)
}

#[tauri::command]
pub fn pack_uninstall(app: AppHandle, id: String, version: Option<String>) -> Result<(), String> {
    let root = packs_root(&app)?;
    let res = match version.as_deref() {
        Some(v) => uninstall_version(&root, &id, v),
        None => uninstall(&root, &id),
    };
    match &res {
        Ok(()) => log::info!(target: "packs", "pack uninstalled: {id} ({:?})", version),
        Err(e) => log::error!(target: "packs", "pack uninstall failed for {id} ({:?}): {e}", version),
    }
    res?;
    crate::sync_segmentation_model(&app);
    Ok(())
}

#[tauri::command]
pub fn pack_uninstall_impact(app: AppHandle, id: String, version: Option<String>) -> Result<Vec<String>, String> {
    uninstall_impact(&packs_root(&app)?, &id, version.as_deref())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    use zip::write::SimpleFileOptions;

    const VALID_PRESET: &[u8] =
        br#"{"schemaVersion":1,"kind":"edit","name":"Valid look","params":{}}"#;

    fn valid_profile(stock: &str) -> Vec<u8> {
        let mut value: Value = serde_json::from_slice(include_bytes!(
            "../../../engine/resources/profiles/kodak_gold_200.json"
        )).unwrap();
        value["info"]["stock"] = json!(stock);
        serde_json::to_vec(&value).unwrap()
    }

    #[test]
    fn accepts_only_regular_zip_entry_kinds() {
        assert!(archived_entry_kind(None, false));
        assert!(archived_entry_kind(Some(0o100644), false));
        assert!(archived_entry_kind(Some(0o040755), true));
        for special_type in [0o010000, 0o020000, 0o060000, 0o120000, 0o140000] {
            assert!(!archived_entry_kind(Some(special_type), false));
            assert!(!archived_entry_kind(Some(special_type), true));
        }
    }

    fn pack_zip(payload: &[u8], declared_hash: Option<String>) -> Vec<u8> {
        let manifest = json!({
            "schemaVersion": 1,
            "id": "org.example.test-pack",
            "name": "Test pack",
            "version": "1.0.0",
            "kind": "preset",
            "app": ">=3 <4",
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
            "kind": "profile", "app": ">=3 <4", "license": "CC0-1.0",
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
            "kind": "border", "app": ">=3 <4", "license": "CC0-1.0",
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
            "kind": "preset", "app": ">=3 <4", "license": "CC0-1.0",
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
    fn repository_install_requires_the_signed_manifest_identity_before_commit() {
        let root = temp_root("repository-identity");
        let payload = br#"{"schemaVersion":1,"kind":"edit","name":"Example","params":{}}"#;
        let id = "org.example.repository-fixture";
        let bytes = preset_zip(id, payload);
        let origin = "https://packs.example.invalid/index.json";
        for expected in [(id, "2.0.0", "preset"), ("org.example.wrong", "1.0.0", "preset"), (id, "1.0.0", "border")] {
            let error = install_repository_archive(&root, &bytes, origin, &HashSet::new(), expected, &InstallControl::default()).unwrap_err();
            assert!(error.contains("manifest identity"));
            assert!(!root.join("index.json").exists());
        }
        let installed = install_repository_archive(&root, &bytes, origin, &HashSet::new(), (id, "1.0.0", "preset"), &InstallControl::default()).unwrap();
        assert_eq!(installed["record"]["source"], json!({"kind":"repository","url":origin}));
    }

    #[test]
    fn rejects_an_invalid_preset_before_installing() {
        let root = temp_root("invalid-preset");
        let zip = pack_zip(br#"{"schemaVersion":1,"kind":"edit","name":"Not a recipe","params":[]}"#, None);
        let err = install_archive(&root, &zip, "x", &HashSet::new()).unwrap_err();
        assert!(err.contains("params"), "{err}");
        assert!(!root.join("index.json").exists());
    }

    #[test]
    fn rejects_invalid_border_colors_before_installing() {
        let root = temp_root("invalid-border");
        let payload = br#"{"id":"paper","name":{"en":"Paper","zh":"Paper"},"group":"classic","base":[240,230,256],"accent":[230,220,210],"ink":[70,60,50],"pattern":"solid","frequency":0,"duty":0}"#;
        let err = install_archive(&root, &border_zip("org.example.papers", payload), "x", &HashSet::new()).unwrap_err();
        assert!(err.contains("base"), "{err}");
        assert!(!root.join("index.json").exists());
    }

    #[test]
    fn rejects_a_profile_without_render_data_before_installing() {
        let root = temp_root("invalid-profile");
        let payload = br#"{"metadata":{},"info":{"stock":"custom_stock"},"data":{}}"#;
        let zip = profile_zip("org.example.test", "files/custom_stock.json", payload);
        let err = install_archive(&root, &zip, "x", &HashSet::new()).unwrap_err();
        assert!(err.contains("wavelengths"), "{err}");
        assert!(!root.join("index.json").exists());
    }

    #[test]
    fn rejects_an_oversized_profile_before_reading_it() {
        let root = temp_root("oversized-profile");
        let payload = vec![b' '; (4 * 1024 * 1024) + 1];
        let zip = profile_zip("org.example.test", "files/custom_stock.json", &payload);
        let err = install_archive(&root, &zip, "x", &HashSet::new()).unwrap_err();
        assert!(err.contains("4 MiB"), "{err}");
        assert!(!root.join("index.json").exists());
    }

    fn test_pack(id: &str, version: &str, app: &str, kind: &str, requires: Value, file: &str, payload: &[u8]) -> Vec<u8> {
        let manifest = json!({
            "schemaVersion": 1, "id": id, "name": "Compatibility fixture", "version": version,
            "kind": kind, "app": app, "license": "CC0-1.0", "requires": requires,
            "author": { "name": "Tests" }, "description": "A fixture.",
            "provenance": { "source": "none", "status": "unsourced", "method": "fixture" },
            "files": [{ "path": file, "sha256": sha256_hex(payload), "size": payload.len() }],
        });
        let mut writer = zip::ZipWriter::new(Cursor::new(Vec::new()));
        writer.start_file("manifest.json", SimpleFileOptions::default()).unwrap();
        writer.write_all(&serde_json::to_vec(&manifest).unwrap()).unwrap();
        writer.start_file(file, SimpleFileOptions::default()).unwrap();
        writer.write_all(payload).unwrap();
        writer.finish().unwrap().into_inner()
    }

    #[test]
    fn rejects_out_of_range_app_before_activating() {
        let root = temp_root("incompatible-app");
        for range in [">=2.4 <3", ">=99 <100"] {
            let zip = test_pack("org.example.incompatible", "1.0.0", range, "preset", json!([]), "files/preset.json", VALID_PRESET);
            let err = install_archive(&root, &zip, "x", &HashSet::new()).unwrap_err();
            assert!(err.contains(range) && err.contains(env!("CARGO_PKG_VERSION")), "{err}");
            assert!(!root.join("index.json").exists());
        }
    }

    #[test]
    fn rejects_missing_dependency_and_rechecks_after_uninstall() {
        let root = temp_root("dependencies");
        let keys = test_pack("org.example.keys", "1.0.0", ">=1 <99", "preset", json!([]), "files/preset.json", VALID_PRESET);
        let dependent = test_pack("org.example.dependent", "1.0.0", ">=1 <99", "preset",
            json!([{"id":"org.example.keys","version":">=1 <2"}]), "files/preset.json", VALID_PRESET);
        let err = install_archive(&root, &dependent, "x", &HashSet::new()).unwrap_err();
        assert!(err.contains("org.example.keys"), "{err}");
        install_archive(&root, &keys, "x", &HashSet::new()).unwrap();
        install_archive(&root, &dependent, "x", &HashSet::new()).unwrap();
        assert_eq!(preset_payloads(&root).unwrap().len(), 2);
        uninstall(&root, "org.example.keys").unwrap();
        assert!(preset_payloads(&root).unwrap().is_empty());
        assert_eq!(list(&root).unwrap()["packs"][0]["blocked"], true);
        assert!(root.join("org.example.dependent/1.0.0").exists());
    }

    #[test]
    fn lists_export_presets_with_the_same_envelope_as_edit_presets() {
        let root = temp_root("export-preset");
        let payload = br#"{"schemaVersion":1,"kind":"export","name":"Delivery",
          "recipe":{"format":"jpeg","bitDepth":8,"colorSpace":"sRGB","quality":92,"longEdge":0,
            "subfolder":"Delivery","existing":"skip",
            "naming":{"order":["originalName"],"tokens":["originalName"],"separator":"_"}}}"#;
        let zip = test_pack("org.example.delivery", "1.0.0", ">=1 <99", "preset", json!([]), "files/preset.json", payload);
        install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
        assert_eq!(preset_payloads(&root).unwrap()[0]["payload"]["kind"], "export");
    }

    #[test]
    fn rejects_malformed_optional_profile_data() {
        let root = temp_root("invalid-model");
        let mut profile: Value = serde_json::from_slice(&valid_profile("test_stock")).unwrap();
        profile["data"]["density_curves_model"]["sigmas"] = json!([[1]]);
        let zip = profile_zip("org.example.bad-model", "files/test_stock.json", &serde_json::to_vec(&profile).unwrap());
        let err = install_archive(&root, &zip, "x", &HashSet::new()).unwrap_err();
        assert!(err.contains("density_curves_model"), "{err}");
    }

    #[test]
    fn lists_validated_watermark_templates() {
        let root = temp_root("watermark");
        let payload = br#"{"text":"Credit","position":"bottom-right","opacity":0.5,"size":0.03}"#;
        let zip = test_pack("org.example.credit", "1.0.0", ">=1 <99", "watermark-template", json!([]), "files/watermark.json", payload);
        install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
        let rows = active_json_payloads(&root, "watermark-template", "files/watermark.json").unwrap();
        assert_eq!(rows[0]["payload"]["text"], "Credit");
    }

    #[test]
    fn roll_back_disable_and_ignore_without_deleting_pinned_versions() {
        let root = temp_root("version-controls");
        let id = "org.example.versioned";
        for version in ["1.0.0", "2.0.0"] {
            let zip = test_pack(id, version, ">=1 <99", "preset", json!([]), "files/preset.json", VALID_PRESET);
            install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
        }
        set_ignored(&root, id, "2.0.0", true).unwrap();
        set_active(&root, id, Some("1.0.0")).unwrap();
        let row = &list(&root).unwrap()["packs"][0];
        assert_eq!(row["active"], "1.0.0");
        assert_eq!(row["ignoredVersions"], json!(["2.0.0"]));
        assert_eq!(row["installed"][0]["version"], "2.0.0");
        let index = read_index(&root).unwrap();
        let packs = index["packs"].as_object().unwrap();
        assert!(installed_manifest_if_usable(&root, packs, id, "2.0.0").is_ok());

        set_active(&root, id, None).unwrap();
        let zip = test_pack(id, "3.0.0", ">=1 <99", "preset", json!([]), "files/preset.json", VALID_PRESET);
        install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
        let row = &list(&root).unwrap()["packs"][0];
        assert_eq!(row["active"], Value::Null);
        assert_eq!(row["disabled"], true);
        assert_eq!(row["installed"].as_array().unwrap().len(), 3);
        assert!(root.join(id).join("2.0.0").is_dir());
        assert!(preset_payloads(&root).unwrap().is_empty());

        set_active(&root, id, Some("2.0.0")).unwrap();
        assert_eq!(list(&root).unwrap()["packs"][0]["active"], "2.0.0");
        set_ignored(&root, id, "2.0.0", false).unwrap();
        assert_eq!(list(&root).unwrap()["packs"][0]["ignoredVersions"], json!([]));
    }

    #[test]
    fn reinstall_same_pack_is_idempotent_but_different_bytes_conflict() {
        let root = temp_root("same-version");
        let zip = pack_zip(VALID_PRESET, None);
        install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
        install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
        let other = pack_zip(br#"{"schemaVersion":1,"kind":"edit","name":"Other","params":{}}"#, None);
        let err = install_archive(&root, &other, "x", &HashSet::new()).unwrap_err();
        assert!(err.contains("different bytes"), "{err}");
    }

    #[test]
    fn range_grammar_is_strict_and_compares_the_app_numeric_core() {
        let app = Version::parse("2.4.0-beta.3").unwrap();
        for matched in ["2.4", ">=2.4 <3", ">=1 <2 || >=2.4 <3", "<=2.4"] {
            assert_eq!(version_matches(&app, matched), Ok(true), "{matched}");
        }
        for unmatched in ["=2.4.1", ">2.4", "<2.4", ">=3"] {
            assert_eq!(version_matches(&app, unmatched), Ok(false), "{unmatched}");
        }
        for invalid in [">=2.3 || ^3", ">= 2", "2.x", "2.4.0-rc.1", "2.4 || ", "2.4.0.1", "2..4"] {
            assert!(version_matches(&app, invalid).is_err(), "{invalid}");
        }
    }

    fn lut_zip(cube: &[u8], descriptor: &[u8]) -> Vec<u8> {
        let files: [(&str, &[u8]); 2] = [("files/sample.cube", cube), ("files/lut.json", descriptor)];
        let manifest = json!({
            "schemaVersion": 1, "id": "org.example.lut", "name": "LUT fixture", "version": "1.0.0",
            "kind": "lut", "app": ">=3 <4", "license": "CC0-1.0",
            "author": {"name": "Tests"}, "description": "Format-only LUT fixture.",
            "provenance": {"source": "fixture", "status": "estimated", "method": "fixture"},
            "files": files.iter().map(|(path, bytes)| json!({
                "path": path, "sha256": sha256_hex(bytes), "size": bytes.len(),
            })).collect::<Vec<_>>(),
        });
        let mut writer = zip::ZipWriter::new(Cursor::new(Vec::new()));
        let options = SimpleFileOptions::default().compression_method(zip::CompressionMethod::Stored);
        writer.start_file("manifest.json", options).unwrap();
        writer.write_all(&serde_json::to_vec(&manifest).unwrap()).unwrap();
        for (path, data) in files {
            writer.start_file(path, options).unwrap();
            writer.write_all(data).unwrap();
        }
        writer.finish().unwrap().into_inner()
    }

    const LUT_DESCRIPTOR: &[u8] = br#"{"schemaVersion":1,"kind":"lut","title":"Example","input":"srgb","output":"srgb","domainMin":[0,0,0],"domainMax":[1,1,1]}"#;

    #[test]
    fn rejects_lut_with_incomplete_3d_table() {
        let root = temp_root("lut-incomplete");
        let zip = lut_zip(b"LUT_3D_SIZE 17\n0 0 0\n", LUT_DESCRIPTOR);
        let err = install_archive(&root, &zip, "x", &HashSet::new()).unwrap_err();
        assert!(err.contains("4913"), "{err}");
    }

    #[test]
    fn installs_3d_lut_with_matching_size_and_descriptor() {
        let root = temp_root("lut-complete");
        let payload = format!("LUT_3D_SIZE 17\n{}", "0 0 0\n".repeat(17usize.pow(3)));
        let zip = lut_zip(payload.as_bytes(), LUT_DESCRIPTOR);
        let info = install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
        assert_eq!(info["kind"], "lut");
    }

    #[test]
    fn cancelling_at_local_read_has_no_install_side_effects() {
        use crate::pack_install_job::{CancelStatus, ProgressStage, INSTALL_CANCELLED};
        use std::sync::Arc;
        let root = temp_root("read-cancellation");
        let path = root.join("sample.zip");
        fs::write(&path, pack_zip(VALID_PRESET, None)).unwrap();
        let job = Arc::new(InstallControl::default());
        let control = Arc::downgrade(&job);
        job.set_reporter(move |progress| {
            if progress.stage == ProgressStage::Reading && progress.completed == Some(0) {
                assert_eq!(control.upgrade().unwrap().cancel(), CancelStatus::Accepted);
            }
        });
        assert_eq!(hash_local_archive(&path.to_string_lossy(), &job).unwrap_err(), INSTALL_CANCELLED);
        assert!(!root.join(".staging").exists());
        assert!(!root.join("index.json").exists());
    }

    #[test]
    fn cancelling_after_staged_write_leaves_previous_install_unchanged() {
        use crate::pack_install_job::{CancelStatus, ProgressStage, INSTALL_CANCELLED};
        use std::sync::Arc;
        let root = temp_root("stage-cancellation");
        let id = "org.example.cancel";
        let pack = |version| test_pack(id, version, ">=1 <99", "preset", json!([]), "files/preset.json", VALID_PRESET);
        install_archive(&root, &pack("1.0.0"), "x", &HashSet::new()).unwrap();
        let before = fs::read(root.join("index.json")).unwrap();
        let job = Arc::new(InstallControl::default());
        let control = Arc::downgrade(&job);
        job.set_reporter(move |progress| {
            if progress.stage == ProgressStage::Staging && progress.completed == Some(1) {
                assert_eq!(control.upgrade().unwrap().cancel(), CancelStatus::Accepted);
            }
        });
        let failure = install_archive_as(&root, &pack("2.0.0"), json!({}), &HashSet::new(), None, &job).unwrap_err();
        assert_eq!(failure, INSTALL_CANCELLED);
        assert_eq!(fs::read(root.join("index.json")).unwrap(), before);
        assert!(root.join(id).join("1.0.0/files/preset.json").exists());
        assert!(!root.join(id).join("2.0.0").exists());
        assert_eq!(fs::read_dir(root.join(".staging")).unwrap().count(), 0);
        // OS-owned lock is released on drop, so a subsequent lock succeeds immediately.
        assert!(acquire_lock(&root).is_ok());
    }

    #[test]
    fn cancellation_at_commit_is_too_late_and_does_not_falsely_cancel_success() {
        use crate::pack_install_job::{CancelStatus, ProgressStage};
        use std::sync::Arc;
        let root = temp_root("late-cancellation");
        let zip = pack_zip(VALID_PRESET, None);
        let job = Arc::new(InstallControl::default());
        let control = Arc::downgrade(&job);
        job.set_reporter(move |progress| {
            if progress.stage == ProgressStage::Committing {
                assert!(!progress.cancellable);
                assert_eq!(control.upgrade().unwrap().cancel(), CancelStatus::TooLate);
            }
        });
        let installed = install_archive_as(&root, &zip, json!({}), &HashSet::new(), None, &job).unwrap();
        assert_eq!(list(&root).unwrap()["packs"][0]["active"], installed["version"]);
    }

    #[test]
    fn failed_index_write_rolls_back_new_payload_without_touching_active_version() {
        use crate::pack_install_job::ProgressStage;
        let root = temp_root("commit-failure");
        let id = "org.example.install-recovery";
        let pack = |version| test_pack(id, version, ">=1 <99", "preset", json!([]), "files/preset.json", VALID_PRESET);
        install_archive(&root, &pack("1.0.0"), "x", &HashSet::new()).unwrap();
        let before = fs::read(root.join("index.json")).unwrap();
        let job = InstallControl::default();
        let fake_failure = root.join(".index.json.tmp");
        job.set_reporter(move |progress| {
            if progress.stage == ProgressStage::Committing {
                fs::create_dir(&fake_failure).unwrap();
            }
        });
        assert!(install_archive_as(&root, &pack("2.0.0"), json!({}), &HashSet::new(), None, &job).is_err());
        assert_eq!(fs::read(root.join("index.json")).unwrap(), before);
        assert!(root.join(id).join("1.0.0").exists());
        assert!(!root.join(id).join("2.0.0").exists());
        assert_eq!(fs::read_dir(root.join(".staging")).unwrap().count(), 0);
    }

    #[test]
    fn installs_a_valid_pack_and_lists_it() {
        let root = temp_root("ok");
        let zip = pack_zip(VALID_PRESET, None);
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
        let zip = pack_zip(VALID_PRESET, Some("0".repeat(64)));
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
        let zip = profile_zip("org.example.portra", "files/portra_pack.json", &valid_profile("portra_pack"));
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
        let first = profile_zip("org.example.one", "files/shared.json", &valid_profile("shared"));
        install_archive(&root, &first, "x", &HashSet::new()).unwrap();
        let second = profile_zip("org.example.two", "files/shared.json", b"{}");
        let error = install_archive(&root, &second, "x", &HashSet::new()).unwrap_err();
        assert!(error.contains("already provided"), "{error}");
    }

    #[test]
    fn install_initializes_root_and_reports_lock_failures_distinctly() {
        let parent = temp_root("first-install-root");
        let root = parent.join("Packs");
        let zip = pack_zip(VALID_PRESET, None);
        install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
        let _lock = acquire_lock(&root).unwrap();
        let busy = install_archive(&root, &zip, "x", &HashSet::new()).unwrap_err();
        assert!(busy.contains("another pack operation"), "{busy}");

        let not_a_directory = parent.join("file");
        fs::write(&not_a_directory, b"not a directory").unwrap();
        let error = install_archive(&not_a_directory.join("Packs"), &zip, "x", &HashSet::new()).unwrap_err();
        assert!(error.contains("Packs") && !error.contains("another pack operation"), "{error}");
    }

    #[test]
    fn uninstalling_active_version_preserves_exact_pins_and_never_selects_a_replacement() {
        let root = temp_root("remove-version");
        let id = "org.example.remove-version";
        let dependent = "org.example.dependent";
        let pack = |version| test_pack(id, version, ">=1 <99", "preset", json!([]), "files/preset.json", VALID_PRESET);
        let needs_pack = test_pack(dependent, "1.0.0", ">=1 <99", "preset", json!([{ "id": id }]), "files/preset.json", VALID_PRESET);
        for version in ["1.0.0", "2.0.0", "3.0.0"] {
            install_archive(&root, &pack(version), "x", &HashSet::new()).unwrap();
        }
        install_archive(&root, &needs_pack, "x", &HashSet::new()).unwrap();
        assert_eq!(uninstall_impact(&root, id, Some("3.0.0")).unwrap(), vec![dependent.to_string()]);
        assert!(uninstall_impact(&root, id, Some("2.0.0")).unwrap().is_empty());

        fs::create_dir(root.join(".index.json.tmp")).unwrap();
        assert!(uninstall_version(&root, id, "3.0.0").is_err());
        assert!(root.join(id).join("3.0.0").is_dir());
        assert_eq!(read_index(&root).unwrap()["packs"][id]["active"], "3.0.0");
        fs::remove_dir(root.join(".index.json.tmp")).unwrap();
        uninstall_version(&root, id, "3.0.0").unwrap();
        let index = read_index(&root).unwrap();
        let packs = index["packs"].as_object().unwrap();
        assert!(packs[id]["active"].is_null());
        assert!(!root.join(id).join("3.0.0").exists());
        assert!(installed_manifest_if_usable(&root, packs, id, "1.0.0").is_ok());
        assert!(installed_manifest_if_usable(&root, packs, id, "2.0.0").is_ok());
        assert!(installed_manifest_if_usable(&root, packs, id, "3.0.0").is_err());
        assert!(installed_manifest_if_usable(&root, packs, dependent, "1.0.0").is_err());

        install_archive(&root, &pack("4.0.0"), "x", &HashSet::new()).unwrap();
        assert!(read_index(&root).unwrap()["packs"][id]["active"].is_null());
        set_active(&root, id, Some("2.0.0")).unwrap();
        let index = read_index(&root).unwrap();
        assert!(installed_manifest_if_usable(&root, index["packs"].as_object().unwrap(), dependent, "1.0.0").is_ok());
    }

    #[test]
    fn reinstall_recovers_an_unindexed_directory_left_by_uninstall_cleanup() {
        let root = temp_root("reinstall-orphan");
        let id = "org.example.orphan";
        let pack = |version| test_pack(id, version, ">=1 <99", "preset", json!([]), "files/preset.json", VALID_PRESET);
        for version in ["1.0.0", "2.0.0"] {
            install_archive(&root, &pack(version), "x", &HashSet::new()).unwrap();
        }
        // Model a committed uninstall whose directory cleanup did not run.
        let mut index = read_index(&root).unwrap();
        assert!(!remove_from_index(&mut index, id, Some("2.0.0")).unwrap());
        write_index(&root, &index).unwrap();
        let old_file = root.join(id).join("2.0.0/files/preset.json");
        fs::write(&old_file, b"leftover bytes").unwrap();

        install_archive(&root, &pack("2.0.0"), "x", &HashSet::new()).unwrap();
        assert_eq!(fs::read(old_file).unwrap(), VALID_PRESET);
        assert!(root.join(id).join("1.0.0/files/preset.json").is_file());
        assert!(read_index(&root).unwrap()["packs"][id]["active"].is_null());
        assert_eq!(fs::read_dir(root.join(".staging")).unwrap().count(), 0);
    }

    #[test]
    fn uninstall_removes_the_pack_and_the_index_entry() {
        let root = temp_root("remove");
        let zip = pack_zip(VALID_PRESET, None);
        install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
        uninstall(&root, "org.example.test-pack").unwrap();
        assert!(!root.join("org.example.test-pack").exists());
        assert!(list(&root).unwrap()["packs"].as_array().unwrap().is_empty());
    }

    fn model_zip(id: &str, onnx_name: &str, onnx_bytes: &[u8], descriptor: &[u8]) -> Vec<u8> {
        let onnx_path = format!("files/{onnx_name}");
        let mut files: Vec<(&str, &[u8])> = vec![(&onnx_path, onnx_bytes), ("files/model.json", descriptor)];
        files.extend_from_slice(&[]);
        model_zip_with_files(id, &files)
    }

    fn model_zip_with_files(id: &str, files: &[(&str, &[u8])]) -> Vec<u8> {
        let manifest = json!({
            "schemaVersion": 1, "id": id, "name": "ISNet FP16", "version": "1.0.0",
            "kind": "model", "app": ">=3 <4", "license": "Apache-2.0",
            "author": {"name": "Tests"}, "description": "Subject segmentation model pack.",
            "provenance": {"source": "fixture", "status": "measured", "method": "fp16"},
            "files": files.iter().map(|(path, bytes)| json!({
                "path": path, "sha256": sha256_hex(bytes), "size": bytes.len(),
            })).collect::<Vec<_>>(),
        });
        let mut writer = zip::ZipWriter::new(Cursor::new(Vec::new()));
        let options = SimpleFileOptions::default().compression_method(zip::CompressionMethod::Stored);
        writer.start_file("manifest.json", options).unwrap();
        writer.write_all(&serde_json::to_vec(&manifest).unwrap()).unwrap();
        for (path, data) in files {
            writer.start_file(path, options).unwrap();
            writer.write_all(data).unwrap();
        }
        writer.finish().unwrap().into_inner()
    }

    #[test]
    fn model_pack_installs_resolves_active_path_and_rejects_lfs_or_bad_task() {
        let root = temp_root("model-pack");
        let desc = br#"{"task":"subject-segmentation","file":"isnet-general-use-fp16.onnx","precision":"fp16"}"#;
        let payload = vec![0x42u8; 2048];
        let zip = model_zip("app.spektralab.model.isnet", "isnet-general-use-fp16.onnx", &payload, desc);
        let info = install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
        assert_eq!(info["kind"], "model");
        let active = active_segmentation_model_path(&root).expect("model pack path");
        assert!(active.ends_with("isnet-general-use-fp16.onnx") && active.is_file());

        set_active(&root, "app.spektralab.model.isnet", None).unwrap();
        assert!(active_segmentation_model_path(&root).is_none());
        set_active(&root, "app.spektralab.model.isnet", Some("1.0.0")).unwrap();
        assert!(active_segmentation_model_path(&root).is_some());

        let mut lfs = b"version https://git-lfs.github.com/spec/v1\n".to_vec();
        lfs.resize(2048, b'0');
        let bad_lfs = model_zip("app.spektralab.model.lfs", "isnet-general-use-fp16.onnx", &lfs, desc);
        assert!(install_archive(&root, &bad_lfs, "x", &HashSet::new()).unwrap_err().contains("LFS"));

        let bad_task = br#"{"task":"upscale","file":"isnet-general-use-fp16.onnx"}"#;
        let bad_zip = model_zip("app.spektralab.model.task", "isnet-general-use-fp16.onnx", &payload, bad_task);
        assert!(install_archive(&root, &bad_zip, "x", &HashSet::new()).unwrap_err().contains("subject-segmentation"));
    }

    #[test]
    fn model_pack_allows_whitelisted_runtime_dlls_and_rejects_unlisted_or_stub_dlls() {
        let root = temp_root("model-pack-dlls");
        let desc = br#"{"task":"subject-segmentation","file":"isnet-general-use-fp16.onnx","precision":"fp16"}"#;
        let onnx_payload = vec![0x42u8; 2048];
        let mut pe_stub = b"MZ\x90\x00".to_vec();
        pe_stub.resize(2048, 0u8);

        let with_runtime = model_zip_with_files(
            "app.spektralab.model.with-rt",
            &[
                ("files/model.json", desc),
                ("files/isnet-general-use-fp16.onnx", &onnx_payload),
                ("files/onnxruntime.dll", &pe_stub),
                ("files/DirectML.dll", &pe_stub),
            ],
        );
        let info = install_archive(&root, &with_runtime, "x", &HashSet::new()).unwrap();
        assert_eq!(info["kind"], "model");
        let active = active_segmentation_model_path(&root).expect("model pack path");
        assert!(active.parent().unwrap().join("onnxruntime.dll").is_file());
        assert!(active.parent().unwrap().join("DirectML.dll").is_file());

        let unlisted = model_zip_with_files(
            "app.spektralab.model.bad-dll",
            &[
                ("files/model.json", desc),
                ("files/isnet-general-use-fp16.onnx", &onnx_payload),
                ("files/evil.dll", &pe_stub),
            ],
        );
        assert!(install_archive(&root, &unlisted, "x", &HashSet::new()).unwrap_err().contains("payload"));

        let stub_dll = model_zip_with_files(
            "app.spektralab.model.stub-dll",
            &[
                ("files/model.json", desc),
                ("files/isnet-general-use-fp16.onnx", &onnx_payload),
                ("files/onnxruntime.dll", &onnx_payload),
            ],
        );
        assert!(install_archive(&root, &stub_dll, "x", &HashSet::new()).unwrap_err().contains("valid native executable/library"));
    }

    #[test]
    fn model_packs_support_multiple_tasks_and_smart_backends() {
        let root = temp_root("model-pack-multi");
        let seg_desc = br#"{"task":"subject-segmentation","file":"isnet-general-use-fp16.onnx","precision":"fp16"}"#;
        let fast_desc = br#"{"task":"inpaint-fast","file":"big-lama-fp16.onnx","precision":"fp16","inputSize":512}"#;
        let smart_desc = br#"{"task":"inpaint-smart","backend":"sd-worker","file":"powerpaint-q4.gguf","precision":"q4"}"#;
        let payload = vec![0x42u8; 2048];

        install_archive(&root, &model_zip("app.clearroll.model.isnet", "isnet-general-use-fp16.onnx", &payload, seg_desc), "x", &HashSet::new()).unwrap();
        install_archive(&root, &model_zip("app.clearroll.model.lama", "big-lama-fp16.onnx", &payload, fast_desc), "x", &HashSet::new()).unwrap();
        install_archive(&root, &model_zip("app.clearroll.model.smart", "powerpaint-q4.gguf", &payload, smart_desc), "x", &HashSet::new()).unwrap();

        let models = active_ai_models(&root);
        assert_eq!(models.len(), 3);
        let listed = list(&root).unwrap();
        let packs_arr = listed["packs"].as_array().unwrap();
        let lama_entry = packs_arr.iter().find(|p| p["id"] == "app.clearroll.model.lama").unwrap();
        assert_eq!(lama_entry["modelTask"], "inpaint-fast");
        assert_eq!(lama_entry["modelBackend"], "onnx");
        assert_eq!(models[0].task, "subject-segmentation");
        assert_eq!(models[0].backend, "onnx");
        assert_eq!(models[1].task, "inpaint-fast");
        assert_eq!(models[1].backend, "onnx");
        assert_eq!(models[2].task, "inpaint-smart");
        assert_eq!(models[2].backend, "sd-worker");

        set_active(&root, "app.clearroll.model.lama", None).unwrap();
        let after_disable = active_ai_models(&root);
        assert_eq!(after_disable.len(), 2);
        assert!(after_disable.iter().all(|m| m.task != "inpaint-fast"));
        assert!(active_segmentation_model_path(&root).is_some());

        // Reject mismatched file extension / backend combos.
        let bad_ext = br#"{"task":"inpaint-fast","backend":"onnx","file":"model.gguf"}"#;
        let bad_ext_zip = model_zip("app.clearroll.model.badext", "model.gguf", &payload, bad_ext);
        assert!(install_archive(&root, &bad_ext_zip, "x", &HashSet::new()).unwrap_err().contains(".onnx"));

        let bad_seg_backend = br#"{"task":"subject-segmentation","backend":"sd-worker","file":"model.gguf"}"#;
        let bad_seg_zip = model_zip("app.clearroll.model.badseg", "model.gguf", &payload, bad_seg_backend);
        assert!(install_archive(&root, &bad_seg_zip, "x", &HashSet::new()).unwrap_err().contains("onnx"));
    }

    #[test]
    fn smart_inpaint_pack_accepts_allowlisted_cli_and_ggml_dll_and_rejects_unlisted_exe() {
        let root = temp_root("smart-pack");
        let mut pe_stub = b"MZ\x90\x00".to_vec();
        pe_stub.resize(2048, 0u8);
        let weight = vec![0x42u8; 2048];
        let desc = br#"{"task":"inpaint-smart","backend":"sd-worker","file":"powerpaint-q4.gguf","precision":"q4","cli":"sd-cli.exe"}"#;

        let ok_zip = model_zip_with_files(
            "app.clearroll.model.smart-cli",
            &[
                ("files/model.json", desc.as_slice()),
                ("files/powerpaint-q4.gguf", weight.as_slice()),
                ("files/sd-cli.exe", pe_stub.as_slice()),
                ("files/stable-diffusion.dll", pe_stub.as_slice()),
                ("files/ggml.dll", pe_stub.as_slice()),
                ("files/ggml-base.dll", pe_stub.as_slice()),
                ("files/ggml-vulkan.dll", pe_stub.as_slice()),
                ("files/ggml-cpu-x64.dll", pe_stub.as_slice()),
                ("files/libwebp.dll", pe_stub.as_slice()),
                ("files/libwebpdemux.dll", pe_stub.as_slice()),
                ("files/libwebpmux.dll", pe_stub.as_slice()),
                ("files/libsharpyuv.dll", pe_stub.as_slice()),
                ("files/webm.dll", pe_stub.as_slice()),
            ],
        );
        let zip_path = root.join("smart-cli.zip");
        fs::write(&zip_path, &ok_zip).unwrap();
        let (sz, sha) = hash_local_archive(&zip_path.to_string_lossy(), &InstallControl::default()).unwrap();
        install_archive_file(&root, &zip_path, sz, &sha, "x", &HashSet::new(), &InstallControl::default()).unwrap();
        let active = active_ai_models(&root);
        assert_eq!(active.len(), 1);
        assert!(active[0].cli_path.as_ref().is_some_and(|p| p.ends_with("sd-cli.exe")));

        // Reject unlisted .exe names.
        let bad_zip = model_zip_with_files(
            "app.clearroll.model.badcli",
            &[
                ("files/model.json", desc.as_slice()),
                ("files/powerpaint-q4.gguf", weight.as_slice()),
                ("files/evil.exe", pe_stub.as_slice()),
            ],
        );
        assert!(install_archive(&root, &bad_zip, "x", &HashSet::new()).is_err());
    }

    #[test]
    fn segmentation_pack_supports_birefnet_preprocess_metadata_and_rejects_invalid_norm() {
        let root = temp_root("birefnet-meta");
        let payload = vec![0x42u8; 2048];
        let ok_desc = br#"{"task":"subject-segmentation","file":"birefnet-lite-fp16.onnx","precision":"fp16","inputSize":1024,"mean":[0.485,0.456,0.406],"std":[0.229,0.224,0.225],"activation":"sigmoid"}"#;
        let ok_zip = model_zip("app.clearroll.model.birefnet-lite", "birefnet-lite-fp16.onnx", &payload, ok_desc);
        install_archive(&root, &ok_zip, "x", &HashSet::new()).unwrap();
        let active = active_ai_models(&root);
        assert_eq!(active.len(), 1);
        assert_eq!(active[0].input_size, Some(1024));
        assert_eq!(active[0].mean, Some([0.485, 0.456, 0.406]));
        assert_eq!(active[0].std, Some([0.229, 0.224, 0.225]));
        assert_eq!(active[0].activation.as_deref(), Some("sigmoid"));

        let bad_std = br#"{"task":"subject-segmentation","file":"birefnet.onnx","std":[0.229,0.0,0.225]}"#;
        let bad_std_zip = model_zip("app.clearroll.model.badstd", "birefnet.onnx", &payload, bad_std);
        assert!(install_archive(&root, &bad_std_zip, "x", &HashSet::new()).unwrap_err().contains("std"));

        let bad_act = br#"{"task":"subject-segmentation","file":"birefnet.onnx","activation":"softmax"}"#;
        let bad_act_zip = model_zip("app.clearroll.model.badact", "birefnet.onnx", &payload, bad_act);
        assert!(install_archive(&root, &bad_act_zip, "x", &HashSet::new()).unwrap_err().contains("activation"));
    }

    #[test]
    fn orphan_lock_staging_and_index_tmp_recover_automatically_and_missing_cli_is_rejected() {
        let root = temp_root("crash-recovery");
        fs::create_dir_all(root.join(".staging/crashed-install")).unwrap();
        fs::write(root.join(".staging/crashed-install/partial.bin"), b"garbage").unwrap();
        // Simulate unowned crash-leftover `.lock` and `.index.json.tmp` files.
        fs::write(root.join(".lock"), b"").unwrap();
        fs::write(root.join(".index.json.tmp"), b"truncated").unwrap();

        let zip = pack_zip(VALID_PRESET, None);
        install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
        assert!(!root.join(".staging/crashed-install").exists(), "stale .staging subdir should be swept under OS lock");

        // Model pack referencing a missing optional `cli` must fail validation at staging.
        let payload = vec![0x42u8; 2048];
        let missing_cli = br#"{"task":"inpaint-smart","backend":"sd-worker","file":"model.gguf","cli":"sd-cli.exe"}"#;
        let bad_zip = model_zip("app.clearroll.model.missingcli", "model.gguf", &payload, missing_cli);
        assert!(install_archive(&root, &bad_zip, "x", &HashSet::new()).unwrap_err().contains("missing cli"));
    }
}