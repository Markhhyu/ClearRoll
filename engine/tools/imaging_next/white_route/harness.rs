//! Isolated harness around verbatim mainline 824f5f5e pack modules.
//! Only pack validation, local install, registry and profile_roots are exposed.
use super::pack_install::{hash_local_archive, install_archive_file};
use super::pack_registry::{
    active_profile_stocks, installed_manifest_if_usable, list, read_index, set_active, set_ignored,
    uninstall, uninstall_version,
};
use super::pack_validate::{validate_manifest, validate_payload};
use super::{profile_roots, PackRefInput};
use crate::pack_install_job::InstallControl;
use serde_json::{json, Value};
use std::collections::HashSet;
use std::fs;
use std::path::Path;

fn read_builtins(path: &Path) -> Result<HashSet<String>, String> {
    let raw = fs::read(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let items: Vec<String> = serde_json::from_slice(&raw).map_err(|e| format!("builtins: {e}"))?;
    Ok(items.into_iter().collect())
}

fn pack_row(root: &Path, id: &str) -> Result<Value, String> {
    let listed = list(root)?;
    let packs = listed["packs"].as_array().cloned().unwrap_or_default();
    Ok(packs.into_iter().find(|p| p["id"] == id).unwrap_or(Value::Null))
}

fn summary(root: &Path) -> Result<Value, String> {
    let listed = list(root)?;
    let packs = listed["packs"].as_array().cloned().unwrap_or_default();
    let rows: Vec<Value> = packs
        .into_iter()
        .map(|p| {
            let versions: Vec<Value> = p["installed"]
                .as_array()
                .into_iter()
                .flatten()
                .map(|r| r["version"].clone())
                .collect();
            json!({
                "id": p["id"],
                "active": p["active"],
                "disabled": p["disabled"],
                "blocked": p["blocked"],
                "outOfRange": p["outOfRange"],
                "kind": p["kind"],
                "installed": versions,
                "stocks": p["stocks"],
            })
        })
        .collect();
    Ok(json!({"packs": rows}))
}

fn resolve_root(root: &Path, id: &str, version: &str, stock: &str) -> Result<Value, String> {
    let roots = profile_roots(
        root,
        &[PackRefInput {
            id: id.to_string(),
            version: version.to_string(),
        }],
    )?;
    if roots.is_empty() {
        return Ok(json!({"ok": true, "blocked": "no-usable-root", "roots": roots}));
    }
    let chosen = roots[0].clone();
    let dir = Path::new(&chosen);
    let mut profile_path = dir.join(format!("{stock}.json"));
    if !profile_path.is_file() {
        profile_path = dir.join("profiles").join(format!("{stock}.json"));
    }
    if !profile_path.is_file() {
        return Ok(json!({"ok": true, "blocked": "profile-file-missing", "roots": roots, "root": chosen}));
    }
    let raw = fs::read(&profile_path).map_err(|e| format!("{}: {e}", profile_path.display()))?;
    let doc: Value = serde_json::from_slice(&raw).map_err(|e| format!("profile json: {e}"))?;
    let stock_field = doc["info"]["stock"].as_str();
    let reference = doc["info"]["reference_illuminant"].as_str();
    let manifest_path = dir.parent().map(|p| p.join("manifest.json"));
    let manifest_version = manifest_path
        .as_ref()
        .and_then(|p| fs::read(p).ok())
        .and_then(|b| serde_json::from_slice::<Value>(&b).ok())
        .and_then(|m| m["version"].as_str().map(str::to_string));
    Ok(json!({
        "ok": true,
        "blocked": Value::Null,
        "roots": roots,
        "root": chosen,
        "profile_path": profile_path.to_string_lossy(),
        "info_stock": stock_field,
        "reference_illuminant": reference,
        "reference_present": reference.is_some(),
        "manifest_version": manifest_version,
        "stock_matches": stock_field == Some(stock),
        "profile_bytes": raw.len(),
    }))
}

pub fn dispatch(root: &Path, command: &str, args: &[String]) -> Result<Value, String> {
    match command {
        "install" => {
            if args.len() != 2 {
                return Err("install needs <zip> <builtins.json>".into());
            }
            let zip = Path::new(&args[0]);
            let builtins = read_builtins(Path::new(&args[1]))?;
            let control = InstallControl::default();
            let (size, sha) = hash_local_archive(&zip.to_string_lossy(), &control)?;
            let record =
                install_archive_file(root, zip, size, &sha, &zip.to_string_lossy(), &builtins, &control)?;
            Ok(json!({"ok": true, "record": record, "state": summary(root)?}))
        }
        "list" => list(root),
        "state" => summary(root),
        "pack" => {
            if args.len() != 1 {
                return Err("pack needs <id>".into());
            }
            Ok(json!({"ok": true, "row": pack_row(root, &args[0])?}))
        }
        "set_active" => {
            if args.len() != 2 {
                return Err("set_active needs <id> <version|->".into());
            }
            let version = if args[1] == "-" { None } else { Some(args[1].as_str()) };
            set_active(root, &args[0], version)?;
            Ok(json!({"ok": true, "state": summary(root)?}))
        }
        "set_ignored" => {
            if args.len() != 3 {
                return Err("set_ignored needs <id> <version> <true|false>".into());
            }
            let ignored = match args[2].as_str() {
                "true" => true,
                "false" => false,
                _ => return Err("ignored must be true or false".into()),
            };
            set_ignored(root, &args[0], &args[1], ignored)?;
            Ok(json!({"ok": true, "state": summary(root)?}))
        }
        "uninstall_version" => {
            if args.len() != 2 {
                return Err("uninstall_version needs <id> <version>".into());
            }
            uninstall_version(root, &args[0], &args[1])?;
            Ok(json!({"ok": true, "state": summary(root)?}))
        }
        "uninstall" => {
            if args.len() != 1 {
                return Err("uninstall needs <id>".into());
            }
            uninstall(root, &args[0])?;
            Ok(json!({"ok": true, "state": summary(root)?}))
        }
        "profile_roots" => {
            if args.len() != 2 {
                return Err("profile_roots needs <id> <version>".into());
            }
            let roots = profile_roots(
                root,
                &[PackRefInput {
                    id: args[0].clone(),
                    version: args[1].clone(),
                }],
            )?;
            Ok(json!({"ok": true, "roots": roots}))
        }
        "resolve_ref" => {
            if args.len() != 3 {
                return Err("resolve_ref needs <id> <version> <stock>".into());
            }
            resolve_root(root, &args[0], &args[1], &args[2])
        }
        "active_stock" => {
            if args.len() != 1 {
                return Err("active_stock needs <stock>".into());
            }
            let stocks = active_profile_stocks(root)?;
            let found = stocks.into_iter().find(|s| s["id"] == args[0].as_str());
            let Some(entry) = found else {
                return Ok(json!({"ok": true, "blocked": "not-in-active-catalog"}));
            };
            let id = entry["pack"]["id"].as_str().ok_or("active stock without pack id")?;
            let version = entry["pack"]["version"].as_str().ok_or("active stock without pack version")?;
            let mut out = resolve_root(root, id, version, &args[0])?;
            out["catalog_entry"] = entry;
            Ok(out)
        }
        "usable" => {
            if args.len() != 2 {
                return Err("usable needs <id> <version>".into());
            }
            let index = read_index(root)?;
            let packs = index["packs"].as_object().ok_or("index.json: packs is not an object")?;
            let manifest = installed_manifest_if_usable(root, packs, &args[0], &args[1])?;
            Ok(json!({"ok": true, "id": manifest["id"], "version": manifest["version"], "kind": manifest["kind"]}))
        }
        "validate_profile" => {
            if args.len() != 2 {
                return Err("validate_profile needs <relative_path> <file>".into());
            }
            let raw = fs::read(&args[1]).map_err(|e| format!("{}: {e}", args[1]))?;
            validate_payload("profile", &args[0], &raw)?;
            Ok(json!({"ok": true}))
        }
        "validate_manifest" => {
            if args.len() != 1 {
                return Err("validate_manifest needs <file>".into());
            }
            let raw = fs::read(&args[0]).map_err(|e| format!("{}: {e}", args[0]))?;
            let manifest: Value = serde_json::from_slice(&raw).map_err(|e| format!("manifest json: {e}"))?;
            validate_manifest(&manifest)?;
            Ok(json!({"ok": true}))
        }
        "read_index" => read_index(root),
        other => Err(format!("unknown harness command '{other}'")),
    }
}
