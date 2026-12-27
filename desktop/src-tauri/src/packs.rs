//! packs.rs - the L1 content-pack installer.
//!
//! The format is `desktop/docs/PACKS.md`. A pack is one zip: a manifest at the
//! root and every payload under `files/`. The install is transactional: the
//! archive is validated and hashed, written to `.staging/`, renamed into
//! `<id>/<version>/`, and only then named by `index.json`. A pack is never read
//! before the index names it.

mod pack_install;
pub(crate) mod portrait;
mod pack_lut;
pub(crate) use pack_lut::{render_lut, resolve_lut};
mod pack_registry;
mod pack_validate;
#[cfg(test)]
mod tests;
#[cfg(test)]
pub(crate) use tests::versioned_lut;

#[cfg(test)]
pub(crate) fn profile_fixture(id: &str, stock: &str) -> Vec<u8> {
    tests::profile_zip(id, &format!("files/{stock}.json"), &tests::valid_profile(stock))
}

use crate::pack_install_job::{self, CancelStatus, InstallJob, InstallProgress};
use pack_install::{hash_local_archive, install_archive_file};
pub(crate) use pack_install::install_repository_file;
use pack_registry::{
    active_json_payloads,
    border_payloads,
    installed_manifest_if_usable,
    preset_payloads,
    read_index,
    set_active,
    set_ignored,
    uninstall,
    uninstall_impact,
    uninstall_version,
};
pub use pack_registry::{ActiveAiModel, active_ai_models, list};
pub(crate) use pack_registry::active_profile_stocks;
use pack_validate::text;
pub(crate) use pack_validate::{legacy_model, valid_id, version_matches};
use serde_json::Value;
use std::collections::HashSet;
use std::fs;
use std::path::{Path, PathBuf};
use tauri::{AppHandle, Manager};
use tauri::ipc::Channel;

pub(crate) fn packs_root(app: &AppHandle) -> Result<PathBuf, String> {
    let root = crate::resolve_app_data_dir(app)?.join("Packs");
    fs::create_dir_all(&root).map_err(|e| format!("{}: {e}", root.display()))?;
    Ok(root)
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
pub async fn pack_lut(app: AppHandle, id: String, version: String) -> Result<tauri::ipc::Response, String> {
    let root = packs_root(&app)?;
    tauri::async_runtime::spawn_blocking(move || resolve_lut(&root, &id, &version))
        .await.map_err(|err| err.to_string())?.map(tauri::ipc::Response::new)
}

#[tauri::command]
pub fn pack_borders(app: AppHandle) -> Result<Vec<Value>, String> {
    border_payloads(&packs_root(&app)?)
}

#[derive(serde::Deserialize)]
pub struct RequiredStock {
    stock: String,
    stage: String,
}

#[tauri::command]
pub fn pack_profile_roots(app: AppHandle, refs: Vec<PackRefInput>, required: Option<RequiredStock>) -> Result<Vec<String>, String> {
    let root = packs_root(&app)?;
    match required {
        Some(stock) => matching_profile_roots(&root, &refs, Some(&stock)),
        None => profile_roots(&root, &refs),
    }
}

pub(crate) fn profile_roots(root: &Path, refs: &[PackRefInput]) -> Result<Vec<String>, String> {
    matching_profile_roots(root, refs, None)
}

fn matching_profile_roots(root: &Path, refs: &[PackRefInput], required: Option<&RequiredStock>) -> Result<Vec<String>, String> {
    let index = read_index(root)?;
    let packs = index["packs"].as_object().ok_or("index.json: packs is not an object")?;
    let mut out = Vec::new();
    for r in refs {
        let Ok(manifest) = installed_manifest_if_usable(root, packs, &r.id, &r.version) else { continue; };
        if text(&manifest, "kind") != Some("profile") { continue; }
        let version_dir = root.join(&r.id).join(&r.version);
        if let Some(want) = required {
            // A retained version may supply different stocks from the active catalogue.
            let stocks = pack_registry::stocks_of(&version_dir, &manifest, &r.id, &r.version);
            if !stocks.iter().any(|s| s["id"] == want.stock && s["stage"] == want.stage) {
                continue;
            }
        }
        let files = version_dir.join("files");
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
    // Also reconcile after a failed registry rollback.
    crate::sync_segmentation_model(&app);
    res
}

#[tauri::command]
pub fn pack_uninstall_impact(app: AppHandle, id: String, version: Option<String>) -> Result<Vec<String>, String> {
    uninstall_impact(&packs_root(&app)?, &id, version.as_deref())
}

pub(crate) fn retry_deferred_cleanup(root: &Path) {
    if let Err(error) = pack_registry::migrate_subject_selection(root) {
        log::warn!(target: "packs", "subject model selection migration postponed: {error}");
    }
    if root.join(".staging").exists() {
        // Only the lock holder may sweep leftovers. Never touch live installs.
        if let Err(error) = pack_registry::acquire_lock(root) {
            log::info!(target: "packs", "deferred cleanup postponed: {error}");
        }
    }
}
