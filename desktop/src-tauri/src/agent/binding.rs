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
    fs,
    path::{Path, PathBuf},
};

const MAX_HASH_FILE: u64 = 4 * 1024 * 1024;
const MAX_TREE_FILES: usize = 4096;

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
    let hash = if meta.len() <= MAX_HASH_FILE {
        fs::read(path).ok().map(|bytes| sha256_hex(&bytes))
    } else {
        None
    };
    json!({
        "exists": true,
        "isFile": true,
        "size": meta.len(),
        "hash": hash,
        "stamp": source_revision::read(path),
    })
}

fn tree_fingerprint(dir: &Path) -> Value {
    if !dir.is_dir() {
        return json!({"exists": false, "isDir": false});
    }
    let mut files_out = Vec::new();
    let mut pending = vec![dir.to_path_buf()];
    while let Some(folder) = pending.pop() {
        let Ok(entries) = fs::read_dir(&folder) else {
            continue;
        };
        for entry in entries.flatten() {
            if files_out.len() >= MAX_TREE_FILES {
                break;
            }
            let path = entry.path();
            let Ok(meta) = fs::symlink_metadata(&path) else {
                continue;
            };
            if meta.file_type().is_symlink() {
                continue;
            }
            if meta.is_dir() {
                pending.push(path);
            } else if meta.is_file() {
                let rel = path
                    .strip_prefix(dir)
                    .map(|p| p.to_string_lossy().replace('\\', "/"))
                    .unwrap_or_default();
                let hash = if meta.len() <= MAX_HASH_FILE {
                    fs::read(&path).ok().map(|bytes| sha256_hex(&bytes))
                } else {
                    None
                };
                files_out.push(json!({
                    "path": rel,
                    "size": meta.len(),
                    "hash": hash,
                    "stamp": source_revision::read(&path),
                }));
            }
        }
    }
    files_out.sort_by(|a, b| a["path"].as_str().cmp(&b["path"].as_str()));
    json!({"exists": true, "isDir": true, "files": files_out})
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
    let content_hash = fs::read(&sidecar_path)
        .map(|bytes| sha256_hex(&bytes))
        .unwrap_or_else(|_| "missing".into());
    let stamp = source_revision::read(&sidecar_path)
        .unwrap_or_else(|| if exists { "present:no-stamp".into() } else { "missing".into() });
    json!({
        "exists": exists,
        "contentHash": content_hash,
        "stamp": stamp,
        "schemaVersion": raw.get("schemaVersion").cloned().unwrap_or(Value::Null),
        "processVersion": raw.get("processVersion").cloned().unwrap_or(json!(1)),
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

fn pack_ref(packs_value: &Value, key: &str) -> Option<packs::PackRefInput> {
    let pin = &packs_value[key];
    let id = pin["id"].as_str().filter(|s| !s.is_empty())?;
    let version = pin["version"].as_str().filter(|s| !s.is_empty())?;
    Some(packs::PackRefInput {
        id: id.to_owned(),
        version: version.to_owned(),
    })
}

fn pack_version_fingerprint(packs_root: &Path, id: &str, version: &str) -> Value {
    let version_dir = packs_root.join(id).join(version);
    let files_dir = version_dir.join("files");
    let root = if files_dir.join("profiles").is_dir() {
        files_dir.join("profiles")
    } else {
        files_dir
    };
    json!({
        "id": id,
        "version": version,
        "manifest": file_fingerprint(&version_dir.join("manifest.json")),
        "payload": tree_fingerprint(&root),
    })
}

fn material(root: &Path, packs_value: &Value, edit: &Value, retouch_ops: &Value) -> Result<Value, String> {
    let packs_root = root.join("Packs");
    let index = file_fingerprint(&packs_root.join("index.json"));
    let refs: Vec<_> = ["film", "print"]
        .into_iter()
        .filter_map(|key| pack_ref(packs_value, key))
        .collect();
    let roots = packs::profile_roots(&packs_root, &refs)?;
    let mut pins = Vec::new();
    for reference in &refs {
        pins.push(pack_version_fingerprint(&packs_root, &reference.id, &reference.version));
    }
    let mut resolved_roots = Vec::new();
    for value in roots {
        let path = PathBuf::from(&value);
        resolved_roots.push(json!({
            "path": files::standardized(&path).to_string_lossy(),
            "tree": tree_fingerprint(&path),
        }));
    }
    let mut active_profiles = Vec::new();
    if let Ok(stocks) = packs::active_profile_stocks(&packs_root) {
        let mut seen = std::collections::BTreeSet::new();
        for stock in stocks {
            let id = stock["pack"]["id"].as_str().unwrap_or_default();
            let version = stock["pack"]["version"].as_str().unwrap_or_default();
            if id.is_empty() || version.is_empty() || !seen.insert((id.to_owned(), version.to_owned())) {
                continue;
            }
            active_profiles.push(pack_version_fingerprint(&packs_root, id, version));
        }
    }
    let mut look = Value::Null;
    let look_pin = &edit["adjustments"]["lookLut"];
    if let (Some(id), Some(version)) = (
        look_pin["id"].as_str().filter(|s| !s.is_empty()),
        look_pin["version"].as_str().filter(|s| !s.is_empty()),
    ) {
        look = json!({
            "id": id,
            "version": version,
            "pack": pack_version_fingerprint(&packs_root, id, version),
        });
    }
    let tasks = retouch::model_tasks(retouch_ops);
    let mut models = Vec::new();
    if !tasks.is_empty() {
        let mut active = packs::active_ai_models(&packs_root);
        active.retain(|model| tasks.contains(&model.task.as_str()));
        active.sort_by(|a, b| a.task.cmp(&b.task));
        for model in active {
            models.push(json!({
                "task": model.task,
                "packId": model.pack_id,
                "backend": model.backend,
                "precision": model.precision,
                "file": file_fingerprint(&model.path),
            }));
        }
    }
    Ok(json!({
        "index": index,
        "pins": pins,
        "roots": resolved_roots,
        "activeProfiles": active_profiles,
        "look": look,
        "models": models,
    }))
}

fn candidate_binding(
    root: &Path,
    candidate: &Value,
) -> Result<Value, String> {
    let material = material(root, &candidate["packs"], &candidate["edit"], &candidate["retouch"])?;
    Ok(json!({
        "patchHash": sha256_value(&candidate["patch"]),
        "packsHash": sha256_value(&candidate["packs"]),
        "retouchHash": sha256_value(&candidate["retouch"]),
        "leaves": candidate["leaves"].clone(),
        "materialHash": sha256_value(&material),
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
    let base_packs = raw.get("packs").cloned().unwrap_or(Value::Null);
    let base_retouch = raw.get("retouch").cloned().unwrap_or(Value::Null);
    let base_material = material(root, &base_packs, base_edit, &base_retouch)?;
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
        "candidate": candidate_binding(root, candidate)?,
    }))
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

pub(crate) fn candidate_digest(candidate: &Value) -> String {
    sha256_value(candidate)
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
