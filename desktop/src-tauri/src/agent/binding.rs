//! Shared compare-preview binding for the native agent and the Node reference.
//! The Rust file service computes and verifies bindings under the workspace
//! lease so neither runtime trusts client-supplied revision values.
use super::{photo, recipe, retouch};
use crate::{
    agent_files::{self, RenderPreferences},
    files, packs, pairs, source_revision,
};
use base64::Engine;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeMap,
    fs::{self, File},
    io::Read,
    path::{Component, Path, PathBuf},
};

const MAX_PACK_FILES: usize = 256;

fn sha256_hex(bytes: &[u8]) -> String {
    let digest = Sha256::digest(bytes);
    digest.iter().map(|b| format!("{b:02x}")).collect()
}

fn canonical(value: &Value) -> Value {
    match value {
        Value::Object(map) => {
            let mut entries: Vec<_> = map.iter().collect();
            entries.sort_by(|a, b| a.0.cmp(b.0));
            let mut out = serde_json::Map::new();
            for (key, item) in entries {
                out.insert(key.clone(), canonical(item));
            }
            Value::Object(out)
        }
        Value::Array(items) => Value::Array(items.iter().map(canonical).collect()),
        other => other.clone(),
    }
}

fn canonical_string(value: &Value) -> String {
    serde_json::to_string(&canonical(value)).unwrap_or_default()
}

fn sha256_value(value: &Value) -> String {
    sha256_hex(canonical_string(value).as_bytes())
}

fn file_fingerprint(path: &Path) -> Value {
    let Ok(meta) = fs::metadata(path) else {
        return json!({"exists": false, "isFile": false});
    };
    if !meta.is_file() {
        return json!({
            "exists": true, "isFile": false, "isDir": meta.is_dir(),
            "stamp": source_revision::read(path),
        });
    }
    let hash = fs::read(path).ok().map(|bytes| sha256_hex(&bytes));
    json!({
        "exists": true,
        "isFile": true,
        "size": meta.len(),
        "hash": hash,
        "stamp": source_revision::read(path),
    })
}

fn normalized_packs(value: &Value) -> Result<Value, String> {
    if value.is_null() {
        return Ok(Value::Null);
    }
    let object = value
        .as_object()
        .ok_or_else(|| "Invalid candidate pack pins".to_string())?;
    if object.is_empty() {
        Ok(Value::Null)
    } else {
        Ok(Value::Object(object.clone()))
    }
}

fn normalized_retouch(value: &Value) -> Value {
    match value {
        Value::Null => Value::Null,
        Value::Array(items) if items.is_empty() => Value::Null,
        other => other.clone(),
    }
}

fn normalized_process_version(value: &Value) -> Value {
    let version = value
        .as_u64()
        .or_else(|| {
            value
                .as_f64()
                .filter(|n| n.is_finite() && n.fract() == 0.0 && *n >= 0.0)
                .map(|n| n as u64)
        })
        .unwrap_or(1);
    json!(version)
}

fn normalized_leaves(value: &Value) -> Vec<String> {
    let mut leaves = std::collections::BTreeSet::new();
    for item in value.as_array().into_iter().flatten() {
        if let Some(text) = item.as_str() {
            leaves.insert(text.to_owned());
        }
    }
    leaves.into_iter().collect()
}

fn effective_active_variant(raw: &Value) -> String {
    let variants = raw["variants"].as_array().map_or(&[][..], Vec::as_slice);
    let valid = |v: &&Value| {
        v["recipe"].is_object() && v["id"].as_str().is_some_and(|id| !id.is_empty())
    };
    variants
        .iter()
        .filter(valid)
        .find(|v| v["id"] == raw["activeVariantId"])
        .or_else(|| variants.iter().find(valid))
        .and_then(|v| v["id"].as_str())
        .unwrap_or("original")
        .to_owned()
}

fn source_context(path: &Path) -> Value {
    let canonical_path = files::standardized(path).to_string_lossy().into_owned();
    let identity = files::identity(path);
    let revision = source_revision::read(path);
    let mut source = json!({
        "path": canonical_path,
        "kind": if pairs::is_pair(path) { "pair" } else { "photo" },
        "identityHash": sha256_value(&identity),
        "revision": revision,
    });
    if pairs::is_pair(path) {
        let doc_hash = fs::read(path).ok().map(|bytes| sha256_hex(&bytes));
        let doc_stamp = source_revision::read(path);
        let mut holes = Vec::new();
        match pairs::PairStore::load(path) {
            Ok(Some(pair)) => {
                for side in ["left", "right"] {
                    if let Some(hole) = pair[side]["path"].as_str() {
                        let hole_path = Path::new(hole);
                        holes.push(json!({
                            "side": side,
                            "path": files::standardized(hole_path).to_string_lossy(),
                            "identityHash": sha256_value(&files::identity(hole_path)),
                            "revision": source_revision::read(hole_path),
                        }));
                    } else {
                        holes.push(json!({"side": side, "path": null}));
                    }
                }
                source["pair"] = json!({
                    "valid": true, "documentHash": doc_hash, "documentStamp": doc_stamp, "holes": holes,
                });
            }
            _ => {
                source["pair"] = json!({
                    "valid": false, "documentHash": doc_hash, "documentStamp": doc_stamp, "holes": holes,
                });
            }
        }
    }
    source
}

fn sidecar_state(root: &Path, path: &Path, raw: &Value) -> Value {
    let store = files::SidecarStore {
        dir: root.join("Sidecars"),
    };
    let sidecar_path = store.path_for(path);
    let exists = sidecar_path.is_file();
    let content_hash = if exists {
        sha256_value(raw)
    } else {
        "missing".into()
    };
    let stamp = source_revision::read(&sidecar_path)
        .unwrap_or_else(|| if exists { "present:no-stamp".into() } else { "missing".into() });
    json!({
        "exists": exists,
        "contentHash": content_hash,
        "stamp": stamp,
        "schemaVersion": raw.get("schemaVersion").cloned().unwrap_or(Value::Null),
        "processVersion": normalized_process_version(raw.get("processVersion").unwrap_or(&json!(1))),
    })
}

fn access_state(root: &Path) -> Value {
    let path = root.join("Agents/access.json");
    json!({
        "enabled": agent_files::enabled(root),
        "fingerprint": file_fingerprint(&path),
    })
}

fn rendering_state(root: &Path, preferences: &RenderPreferences) -> Value {
    let path = root.join("Agents/rendering.json");
    json!({
        "recalculateEffectsAfterCrop": preferences.recalculate_effects_after_crop,
        "diBlueCompensation": preferences.di_blue_compensation,
        "fingerprint": file_fingerprint(&path),
    })
}

fn valid_pack_ref(id: &str, version: &str) -> Result<(), String> {
    if !packs::valid_id(id)
        || id.contains('/')
        || id.contains('\\')
        || id == "."
        || id == ".."
    {
        return Err(format!("Invalid pack id: {id}"));
    }
    semver::Version::parse(version).map_err(|_| format!("Invalid pack version: {version}"))?;
    if version.contains('/') || version.contains('\\') || version == "." || version == ".." {
        return Err(format!("Invalid pack version: {version}"));
    }
    Ok(())
}

fn has_reparse(path: &Path) -> bool {
    let Ok(meta) = fs::symlink_metadata(path) else {
        return true;
    };
    if meta.file_type().is_symlink() {
        return true;
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        if meta.file_attributes() & 0x400 != 0 {
            return true;
        }
    }
    false
}

fn packs_root_canonical(root: &Path) -> Result<PathBuf, String> {
    let packs_root = root.join("Packs");
    let canonical = fs::canonicalize(&packs_root)
        .map_err(|e| format!("Pack root unavailable: {e}"))?;
    if !canonical.is_dir() {
        return Err("Pack root is not a directory".into());
    }
    Ok(canonical)
}

fn version_dir_canonical(
    packs_root: &Path,
    root_canon: &Path,
    id: &str,
    version: &str,
) -> Result<PathBuf, String> {
    valid_pack_ref(id, version)?;
    let dir = packs_root.join(id).join(version);
    if has_reparse(&dir) {
        return Err(format!("{id}@{version}: pack folder is unavailable or a link"));
    }
    let canonical =
        fs::canonicalize(&dir).map_err(|e| format!("{id}@{version}: {e}"))?;
    if !canonical.starts_with(root_canon) {
        return Err(format!("{id}@{version}: pack folder escapes the pack root"));
    }
    Ok(canonical)
}

fn contained_file(
    version_dir: &Path,
    root_canon: &Path,
    relative: &str,
) -> Result<PathBuf, String> {
    if relative.is_empty() || relative.contains('\0') {
        return Err("Invalid pack file path".into());
    }
    let rel = Path::new(relative);
    if rel.is_absolute()
        || rel
            .components()
            .any(|component| !matches!(component, Component::Normal(_)))
    {
        return Err(format!("Invalid pack file path: {relative}"));
    }
    let mut current = version_dir.to_path_buf();
    for component in rel.components() {
        current.push(component.as_os_str());
        if has_reparse(&current) {
            return Err(format!("Pack file path uses a link or reparse point: {relative}"));
        }
    }
    let canonical = fs::canonicalize(&current)
        .map_err(|e| format!("Pack file unavailable {relative}: {e}"))?;
    if !canonical.starts_with(version_dir) || !canonical.starts_with(root_canon) {
        return Err(format!("Pack file escapes the verified pack root: {relative}"));
    }
    let meta = fs::metadata(&canonical).map_err(|e| format!("Pack file unavailable {relative}: {e}"))?;
    if !meta.is_file() {
        return Err(format!("Pack file is not a regular file: {relative}"));
    }
    Ok(canonical)
}

fn sha256_file(path: &Path) -> Result<(u64, String), String> {
    let mut file = File::open(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut hasher = Sha256::new();
    let mut buffer = [0_u8; 65536];
    let mut total = 0_u64;
    loop {
        let read = file
            .read(&mut buffer)
            .map_err(|e| format!("{}: {e}", path.display()))?;
        if read == 0 {
            break;
        }
        total += read as u64;
        hasher.update(&buffer[..read]);
    }
    let digest: String = hasher.finalize().iter().map(|b| format!("{b:02x}")).collect();
    Ok((total, digest))
}

fn read_manifest(
    version_dir: &Path,
    root_canon: &Path,
    id: &str,
    version: &str,
    kind: &str,
) -> Result<(Value, String), String> {
    let path = contained_file(version_dir, root_canon, "manifest.json")?;
    let bytes = fs::read(&path).map_err(|e| format!("{id}@{version} manifest: {e}"))?;
    let (_, hash) = sha256_file(&path)?;
    let manifest: Value = serde_json::from_slice(&bytes)
        .map_err(|e| format!("{id}@{version} manifest: {e}"))?;
    if manifest["id"].as_str() != Some(id) || manifest["version"].as_str() != Some(version) {
        return Err(format!("{id}@{version}: manifest identity mismatch"));
    }
    if manifest["kind"].as_str() != Some(kind) {
        return Err(format!("{id}@{version}: manifest kind is not {kind}"));
    }
    Ok((manifest, hash))
}

fn manifest_files(
    version_dir: &Path,
    root_canon: &Path,
    manifest: &Value,
    id: &str,
    version: &str,
    skip_license: bool,
) -> Result<Value, String> {
    let files = manifest["files"]
        .as_array()
        .ok_or_else(|| format!("{id}@{version}: manifest files are missing"))?;
    if files.is_empty() || files.len() > MAX_PACK_FILES {
        return Err(format!("{id}@{version}: manifest file list cannot be verified"));
    }
    let license = manifest["licenseFile"].as_str();
    let mut verified = Vec::new();
    for item in files {
        let relative = item["path"]
            .as_str()
            .ok_or_else(|| format!("{id}@{version}: manifest file path is missing"))?;
        if skip_license && Some(relative) == license {
            continue;
        }
        let path = contained_file(version_dir, root_canon, relative)?;
        let (size, hash) = sha256_file(&path)?;
        if let Some(expected) = item["size"].as_u64()
            && expected != size
        {
            return Err(format!("{id}@{version} {relative}: size mismatch"));
        }
        if let Some(expected) = item["sha256"].as_str()
            && expected != hash
        {
            return Err(format!("{id}@{version} {relative}: digest mismatch"));
        }
        verified.push(json!({
            "path": relative.replace('\\', "/"),
            "size": size,
            "hash": hash,
        }));
    }
    if verified.is_empty() {
        return Err(format!("{id}@{version}: no verifiable payload files"));
    }
    verified.sort_by(|a, b| a["path"].as_str().cmp(&b["path"].as_str()));
    Ok(Value::Array(verified))
}

fn profile_dependency(
    packs_root: &Path,
    root_canon: &Path,
    id: &str,
    version: &str,
) -> Result<Value, String> {
    valid_pack_ref(id, version)?;
    let roots = packs::profile_roots(
        packs_root,
        &[packs::PackRefInput {
            id: id.to_owned(),
            version: version.to_owned(),
        }],
    )?;
    if roots.len() != 1 {
        return Err(format!("Pinned profile pack unavailable: {id}@{version}"));
    }
    let dir = version_dir_canonical(packs_root, root_canon, id, version)?;
    let (manifest, manifest_hash) = read_manifest(&dir, root_canon, id, version, "profile")?;
    let files = manifest_files(&dir, root_canon, &manifest, id, version, true)?;
    Ok(json!({
        "id": id,
        "version": version,
        "kind": "profile",
        "manifestHash": manifest_hash,
        "files": files,
    }))
}

fn look_dependency(
    packs_root: &Path,
    root_canon: &Path,
    id: &str,
    version: &str,
) -> Result<Value, String> {
    valid_pack_ref(id, version)?;
    // Reuse the existing signed repository LUT validation before hashing files.
    packs::resolve_lut(packs_root, id, version)?;
    let dir = version_dir_canonical(packs_root, root_canon, id, version)?;
    let (manifest, manifest_hash) = read_manifest(&dir, root_canon, id, version, "lut")?;
    let files = manifest_files(&dir, root_canon, &manifest, id, version, true)?;
    Ok(json!({
        "id": id,
        "version": version,
        "kind": "lut",
        "manifestHash": manifest_hash,
        "files": files,
    }))
}

fn model_dependencies(
    packs_root: &Path,
    root_canon: &Path,
    retouch_ops: &Value,
) -> Result<Vec<Value>, String> {
    let tasks = retouch::model_tasks(retouch_ops);
    if tasks.is_empty() {
        return Ok(Vec::new());
    }
    let active = packs::active_ai_models(packs_root);
    let mut needed: Vec<&str> = tasks;
    needed.sort_unstable();
    needed.dedup();
    let mut models = Vec::new();
    let mut cache: BTreeMap<(String, String), Value> = BTreeMap::new();
    for task in needed {
        let model = active
            .iter()
            .find(|model| model.task == task)
            .ok_or_else(|| format!("Required retouch model unavailable: {task}"))?;
        let model_canon = fs::canonicalize(&model.path)
            .map_err(|e| format!("Retouch model unavailable: {e}"))?;
        if !model_canon.starts_with(root_canon) {
            return Err("Retouch model escapes the pack root".into());
        }
        let relative = model_canon
            .strip_prefix(root_canon)
            .map_err(|_| "Retouch model escapes the pack root".to_string())?;
        let components: Vec<_> = relative.components().collect();
        if components.len() < 3 {
            return Err("Retouch model has an invalid pack path".into());
        }
        let id = components[0].as_os_str().to_string_lossy().into_owned();
        let version = components[1].as_os_str().to_string_lossy().into_owned();
        if id != model.pack_id {
            return Err("Retouch model pack identity mismatch".into());
        }
        valid_pack_ref(&id, &version)?;
        let dir = version_dir_canonical(packs_root, root_canon, &id, &version)?;
        let (manifest, manifest_hash) = read_manifest(&dir, root_canon, &id, &version, "model")?;
        let model_rel = model_canon
            .strip_prefix(&dir)
            .map_err(|_| "Retouch model escapes its pack folder".to_string())?
            .to_string_lossy()
            .replace('\\', "/");
        let listed = manifest["files"].as_array().is_some_and(|files| {
            files
                .iter()
                .any(|file| file["path"].as_str().map(|p| p.replace('\\', "/")) == Some(model_rel.clone()))
        });
        if !listed {
            return Err("Retouch model is not listed by its verified manifest".into());
        }
        let key = (id.clone(), version.clone());
        if !cache.contains_key(&key) {
            let files = manifest_files(&dir, root_canon, &manifest, &id, &version, true)?;
            cache.insert(
                key.clone(),
                json!({
                    "id": id,
                    "version": version,
                    "kind": "model",
                    "manifestHash": manifest_hash,
                    "files": files,
                }),
            );
        }
        models.push(json!({
            "task": task,
            "packId": id,
            "version": version,
            "backend": model.backend,
            "precision": model.precision,
            "pack": cache.get(&key).cloned().unwrap_or(Value::Null),
        }));
    }
    models.sort_by(|a, b| a["task"].as_str().cmp(&b["task"].as_str()));
    Ok(models)
}

fn material(
    root: &Path,
    packs_value: &Value,
    edit: &Value,
    retouch_ops: &Value,
    process_version: &Value,
) -> Result<Value, String> {
    let packs_root = root.join("Packs");
    let root_canon = if packs_root.exists() {
        Some(packs_root_canonical(root)?)
    } else {
        None
    };
    let mut cache: BTreeMap<(String, String), Value> = BTreeMap::new();
    let mut dependency = |id: &str, version: &str| -> Result<Value, String> {
        let root_canon = root_canon
            .as_ref()
            .ok_or_else(|| "Pinned content pack unavailable: pack root is missing".to_string())?;
        let key = (id.to_owned(), version.to_owned());
        if let Some(value) = cache.get(&key) {
            return Ok(value.clone());
        }
        let value = profile_dependency(&packs_root, root_canon, id, version)?;
        cache.insert(key, value.clone());
        Ok(value)
    };
    let mut pins = Vec::new();
    for slot in ["film", "print"] {
        let pin = &packs_value[slot];
        if pin.is_null() {
            continue;
        }
        let id = pin["id"]
            .as_str()
            .filter(|value| !value.is_empty())
            .ok_or_else(|| format!("Invalid {slot} pack pin"))?;
        let version = pin["version"]
            .as_str()
            .filter(|value| !value.is_empty())
            .ok_or_else(|| format!("Invalid {slot} pack pin"))?;
        pins.push(json!({"slot": slot, "pack": dependency(id, version)?}));
    }
    let mut stocks = Vec::new();
    let active = if root_canon.is_some() {
        packs::active_profile_stocks(&packs_root)?
    } else {
        Vec::new()
    };
    for slot in ["filmStock", "printStock"] {
        let Some(stock_id) = edit["params"][slot].as_str().filter(|value| !value.is_empty()) else {
            continue;
        };
        let Some(found) = active.iter().find(|stock| stock["id"].as_str() == Some(stock_id)) else {
            continue;
        };
        let id = found["pack"]["id"]
            .as_str()
            .filter(|value| !value.is_empty())
            .ok_or_else(|| format!("Invalid active pack id for {stock_id}"))?;
        let version = found["pack"]["version"]
            .as_str()
            .filter(|value| !value.is_empty())
            .ok_or_else(|| format!("Invalid active pack version for {stock_id}"))?;
        stocks.push(json!({"slot": slot, "stock": stock_id, "pack": dependency(id, version)?}));
    }
    let mut look = Value::Null;
    let look_pin = &edit["adjustments"]["lookLut"];
    let look_strength = look_pin["strength"].as_f64().unwrap_or(0.0);
    let look_enabled = edit["adjustments"]["enabled"] == true;
    if process_version.as_u64() == Some(2) && look_enabled && look_strength > 0.0 {
        let id = look_pin["id"]
            .as_str()
            .filter(|value| !value.is_empty())
            .ok_or("Active look LUT pin is incomplete")?;
        let version = look_pin["version"]
            .as_str()
            .filter(|value| !value.is_empty())
            .ok_or("Active look LUT pin is incomplete")?;
        let root_canon = root_canon
            .as_ref()
            .ok_or_else(|| "Active look LUT pack root is missing".to_string())?;
        look = json!({
            "id": id,
            "version": version,
            "pack": look_dependency(&packs_root, root_canon, id, version)?,
        });
    }
    let models = if retouch::model_tasks(retouch_ops).is_empty() {
        Vec::new()
    } else {
        let root_canon = root_canon
            .as_ref()
            .ok_or_else(|| "Required retouch model pack root is missing".to_string())?;
        model_dependencies(&packs_root, root_canon, retouch_ops)?
    };
    Ok(json!({
        "pins": pins,
        "stocks": stocks,
        "look": look,
        "models": models,
    }))
}

fn normalize_candidate(candidate: &Value) -> Result<Value, String> {
    let packs = normalized_packs(candidate.get("packs").unwrap_or(&Value::Null))?;
    let retouch = normalized_retouch(candidate.get("retouch").unwrap_or(&Value::Null));
    let leaves = normalized_leaves(candidate.get("leaves").unwrap_or(&Value::Null));
    let process_version =
        normalized_process_version(candidate.get("processVersion").unwrap_or(&json!(1)));
    Ok(json!({
        "patch": candidate.get("patch").cloned().unwrap_or(Value::Null),
        "edit": candidate.get("edit").cloned().unwrap_or(Value::Null),
        "packs": packs,
        "retouch": retouch,
        "leaves": leaves,
        "processVersion": process_version,
    }))
}

fn candidate_binding(root: &Path, candidate: &Value) -> Result<Value, String> {
    let candidate = normalize_candidate(candidate)?;
    let material = material(
        root,
        &candidate["packs"],
        &candidate["edit"],
        &candidate["retouch"],
        &candidate["processVersion"],
    )?;
    Ok(json!({
        "patchHash": sha256_value(&candidate["patch"]),
        "packsHash": sha256_value(&candidate["packs"]),
        "retouchHash": sha256_value(&candidate["retouch"]),
        "leaves": candidate["leaves"],
        "processVersion": candidate["processVersion"],
        "materialHash": sha256_value(&material),
    }))
}

pub(crate) fn compute_base(
    root: &Path,
    path: &Path,
    raw: &Value,
    base_edit: &Value,
    preferences: &RenderPreferences,
) -> Result<Value, String> {
    let base_packs = normalized_packs(raw.get("packs").unwrap_or(&Value::Null))?;
    let base_retouch = normalized_retouch(raw.get("retouch").unwrap_or(&Value::Null));
    let process_version =
        normalized_process_version(raw.get("processVersion").unwrap_or(&json!(1)));
    let base_material = material(
        root,
        &base_packs,
        base_edit,
        &base_retouch,
        &process_version,
    )?;
    Ok(json!({
        "version": 1,
        "source": source_context(path),
        "activeVariantId": effective_active_variant(raw),
        "base": sidecar_state(root, path, raw),
        "context": {
            "accessHash": sha256_value(&access_state(root)),
            "renderingHash": sha256_value(&rendering_state(root, preferences)),
            "baseMaterialHash": sha256_value(&base_material),
        },
    }))
}

pub(crate) fn compute_with_base(
    root: &Path,
    path: &Path,
    base: &Value,
    candidate: &Value,
) -> Result<Value, String> {
    if base["version"] != 1 || base["source"]["path"].as_str().is_none() {
        return Err("Invalid binding snapshot".into());
    }
    let canonical_path = files::standardized(path).to_string_lossy().into_owned();
    if base["source"]["path"].as_str() != Some(canonical_path.as_str()) {
        return Err("Binding snapshot belongs to another photograph".into());
    }
    Ok(json!({
        "version": 1,
        "source": base["source"],
        "activeVariantId": base["activeVariantId"],
        "base": base["base"],
        "context": base["context"],
        "candidate": candidate_binding(root, candidate)?,
    }))
}

pub(crate) fn compute(
    root: &Path,
    path: &Path,
    raw: &Value,
    base_edit: &Value,
    candidate: &Value,
    preferences: &RenderPreferences,
) -> Result<Value, String> {
    let base = compute_base(root, path, raw, base_edit, preferences)?;
    compute_with_base(root, path, &base, candidate)
}

pub(crate) fn token_for(binding: &Value) -> String {
    let payload = canonical_string(binding);
    let signature = sha256_hex(format!("clearroll-compare-preview-v1\n{payload}").as_bytes());
    format!(
        "cvr1.{}.{}",
        base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(payload.as_bytes()),
        signature
    )
}

pub(crate) fn parse_token(token: &str) -> Result<Value, String> {
    let rest = token
        .strip_prefix("cvr1.")
        .ok_or("Invalid compare preview token")?;
    let (payload, signature) = rest.split_once('.').ok_or("Invalid compare preview token")?;
    let bytes = base64::engine::general_purpose::URL_SAFE_NO_PAD
        .decode(payload)
        .map_err(|_| "Invalid compare preview token")?;
    let text = String::from_utf8(bytes).map_err(|_| "Invalid compare preview token")?;
    let expected = sha256_hex(format!("clearroll-compare-preview-v1\n{text}").as_bytes());
    if signature != expected {
        return Err("Invalid compare preview token".into());
    }
    let value: Value = serde_json::from_str(&text).map_err(|_| "Invalid compare preview token")?;
    if value["version"] != 1 || value["source"]["path"].as_str().is_none() {
        return Err("Invalid compare preview token".into());
    }
    Ok(value)
}

pub(crate) fn verify_token(
    root: &Path,
    path: &Path,
    token: &str,
    candidate: &Value,
) -> Result<Value, String> {
    let binding = parse_token(token)?;
    let raw = photo::load_sidecar(root, path).map_err(|error| error.message)?;
    let base_edit = recipe::editable(&raw, &mut 1);
    let preferences = agent_files::rendering_preferences(root)?;
    let fresh = compute(root, path, &raw, &base_edit, candidate, &preferences)?;
    if fresh != binding {
        return Err(
            "Stale or mismatched compare preview. Run compare_preview again before editing."
                .into(),
        );
    }
    Ok(binding)
}

pub(crate) fn snapshot_from_disk(root: &Path, path: &Path) -> Result<Value, String> {
    let raw = photo::load_sidecar(root, path).map_err(|error| error.message)?;
    let base_edit = recipe::editable(&raw, &mut 1);
    let preferences = agent_files::rendering_preferences(root)?;
    compute_base(root, path, &raw, &base_edit, &preferences)
}

pub(crate) fn compute_from_disk(
    root: &Path,
    path: &Path,
    candidate: &Value,
) -> Result<(String, Value), String> {
    let raw = photo::load_sidecar(root, path).map_err(|error| error.message)?;
    let base_edit = recipe::editable(&raw, &mut 1);
    let preferences = agent_files::rendering_preferences(root)?;
    let binding = compute(root, path, &raw, &base_edit, candidate, &preferences)?;
    let token = token_for(&binding);
    Ok((token, binding))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn candidate_normalization_matches_empty_packs_and_sorted_leaves() {
        let a = json!({
            "patch": {"adjustments": {"exposure": 0.15}},
            "edit": {"params": {}},
            "packs": {},
            "retouch": [],
            "leaves": ["z", "a"],
            "processVersion": 2.0,
        });
        let b = json!({
            "patch": {"adjustments": {"exposure": 0.15}},
            "edit": {"params": {}},
            "packs": null,
            "retouch": null,
            "leaves": ["a", "z"],
            "processVersion": 2,
        });
        assert_eq!(normalize_candidate(&a).unwrap(), normalize_candidate(&b).unwrap());
        assert_eq!(sha256_value(&normalize_candidate(&a).unwrap()), sha256_value(&normalize_candidate(&b).unwrap()));
    }

    #[test]
    fn pack_dependencies_reject_invalid_ids_and_traversal_manifests() {
        let root = tempfile::tempdir().unwrap();
        let packs_root = root.path().join("Packs");
        fs::create_dir_all(&packs_root).unwrap();
        assert!(profile_dependency(&packs_root, &fs::canonicalize(&packs_root).unwrap(), "../escape", "1.0.0").is_err());
        assert!(profile_dependency(&packs_root, &fs::canonicalize(&packs_root).unwrap(), "example.pack", "../1").is_err());
        let id = "example.pack";
        let version = "1.0.0";
        let dir = packs_root.join(id).join(version);
        fs::create_dir_all(dir.join("files")).unwrap();
        fs::write(dir.join("files/a.json"), b"{}").unwrap();
        fs::write(dir.join("manifest.json"), json!({
            "id": id, "version": version, "kind": "profile", "app": ">=3.5.0",
            "files": [{"path": "../outside.json"}]
        }).to_string()).unwrap();
        fs::write(packs_root.join("index.json"), json!({
            "schemaVersion": 1,
            "packs": {id: {"active": version, "installed": [{"version": version}]}}
        }).to_string()).unwrap();
        let err = profile_dependency(&packs_root, &fs::canonicalize(&packs_root).unwrap(), id, version).unwrap_err();
        assert!(err.contains("Invalid pack file path"), "{err}");
    }

    #[test]
    fn snapshot_freezes_preferences_and_detects_drift() {
        let root = tempfile::tempdir().unwrap();
        fs::create_dir_all(root.path().join("Agents")).unwrap();
        fs::write(root.path().join("Agents/access.json"), b"{\"enabled\":true}").unwrap();
        let image = root.path().join("frame.png");
        fs::write(&image, b"fixture").unwrap();
        let store = files::SidecarStore {
            dir: root.path().join("Sidecars"),
        };
        store
            .save(
                &image,
                &json!({"schemaVersion": 3, "params": {}, "adjustments": {}, "geometry": {}, "decode": {}}),
            )
            .unwrap();
        let base = snapshot_from_disk(root.path(), &image).unwrap();
        let raw = photo::load_sidecar(root.path(), &image).unwrap();
        let edit = recipe::editable(&raw, &mut 1);
        let candidate = json!({
            "patch": {},
            "edit": edit,
            "packs": null,
            "retouch": null,
            "leaves": [],
            "processVersion": 1,
        });
        let binding = compute_with_base(root.path(), &image, &base, &candidate).unwrap();
        let token = token_for(&binding);
        verify_token(root.path(), &image, &token, &candidate).unwrap();
        fs::write(
            root.path().join("Agents/rendering.json"),
            b"{\"recalculateEffectsAfterCrop\":true,\"diBlueCompensation\":true}",
        )
        .unwrap();
        assert!(verify_token(root.path(), &image, &token, &candidate).is_err());
    }
}
