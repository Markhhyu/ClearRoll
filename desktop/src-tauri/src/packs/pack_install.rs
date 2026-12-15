//! Validate and stage archive contents, then register the installed version.

use crate::pack_install_job::{InstallControl, ProgressStage};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::collections::HashSet;
use std::fs;
#[cfg(test)]
use std::io::Cursor;
use std::io::{Read, Seek, Write};
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};
use zip::ZipArchive;
use super::pack_registry::{
    acquire_lock,
    check_activation,
    disable_other_subject,
    installed_profile_stocks,
    is_disabled,
    iso_now,
    newest_first,
    precedence,
    read_index,
    write_index,
};
use super::pack_validate::{
    MAX_FILE,
    MAX_MANIFEST,
    MAX_MODEL,
    payload_limit,
    safe_rel_path,
    stock_id_of,
    text,
    validate_binary_or_weight_head,
    validate_manifest,
    validate_payload,
    validate_payload_names,
};

const MAX_ENTRIES: usize = 128;
const MAX_TOTAL: u64 = MAX_MODEL + 256 * 1024 * 1024;

fn hex(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(bytes.len() * 2);
    for b in bytes { out.push_str(&format!("{b:02x}")); }
    out
}

pub(super) fn sha256_hex(bytes: &[u8]) -> String { hex(&Sha256::digest(bytes)) }

pub(super) fn archived_entry_kind(mode: Option<u32>, is_dir: bool) -> bool {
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

/** One install, against a Packs directory. Returns the installed record. */
#[cfg(test)]
pub(super) fn install_archive(
    root: &Path,
    bytes: &[u8],
    source_path: &str,
    builtin_stocks: &HashSet<String>,
) -> Result<Value, String> {
    install_archive_as(root, bytes, json!({ "kind": "file", "path": source_path }), builtin_stocks, None, &InstallControl::default())
}

#[cfg(test)]
pub(super) fn install_repository_archive(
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

pub(super) fn install_archive_file(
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

#[cfg(test)]
pub(super) fn install_archive_as(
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

    let mut lut = (kind == "lut").then(super::pack_lut::LutFiles::default);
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
            if let Some(lut) = &mut lut {
                lut.add(path, data)
            } else {
                validate_payload(&kind, path, data)
            }.map_err(|err| format!("{path}: {err}"))?;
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
    if let Some(lut) = lut { lut.finish()?; }
    if kind == "model" {
        let model_json = model_json_bytes.as_deref()
            .and_then(|bytes| serde_json::from_slice::<Value>(bytes).ok())
            .ok_or_else(|| "missing files/model.json".to_string())?;
        super::portrait::validate(&id, files, license, &model_json)?;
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
    if activate { disable_other_subject(packs, &id); }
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

pub(super) fn hash_local_archive(path: &str, control: &InstallControl) -> Result<(u64, String), String> {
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
