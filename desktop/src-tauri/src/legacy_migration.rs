//! Automatic one-time migration from `app.spektralab.desktop` to `app.clearroll.desktop`.
//!
//! Runs before Tauri opens SQLite catalogs, sidecars, packs, or logs so existing
//! users preserve their library, edits, installed content packs, and caches
//! across the brand unification without losing data or clobbering existing state.

use serde_json::json;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

pub const LEGACY_APP_ID: &str = "app.spektralab.desktop";
pub const CURRENT_APP_ID: &str = "app.clearroll.desktop";
pub const RECEIPT_NAME: &str = ".migrated-from-spektralab.json";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MigrationOutcome {
    NoLegacy,
    TargetAlreadyHasData,
    Renamed,
    Copied,
}

#[derive(Debug)]
pub struct MigrationEntry {
    pub kind: &'static str,
    pub legacy: PathBuf,
    pub target: PathBuf,
    pub outcome: Result<MigrationOutcome, String>,
}

fn now_ms() -> u128 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis()
}

fn is_reparse_or_symlink(md: &fs::Metadata) -> bool {
    if md.file_type().is_symlink() {
        return true;
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        if md.file_attributes() & 0x400 != 0 {
            return true;
        }
    }
    false
}

fn dir_has_meaningful_data(dir: &Path) -> Result<bool, String> {
    let entries = fs::read_dir(dir).map_err(|e| format!("{}: {e}", dir.display()))?;
    for entry in entries {
        let entry = entry.map_err(|e| format!("{}: {e}", dir.display()))?;
        let name = entry.file_name();
        if name.eq_ignore_ascii_case("logs") {
            let md = fs::symlink_metadata(entry.path())
                .map_err(|e| format!("{}: {e}", entry.path().display()))?;
            if md.is_dir() && !is_reparse_or_symlink(&md) {
                let mut inner = fs::read_dir(entry.path())
                    .map_err(|e| format!("{}: {e}", entry.path().display()))?;
                if inner.next().is_none() {
                    continue;
                }
            }
        }
        return Ok(true);
    }
    Ok(false)
}

fn is_transient_lockfile(name: &std::ffi::OsStr) -> bool {
    let lower = name.to_string_lossy().to_ascii_lowercase();
    matches!(lower.as_str(), ".lock" | "workspace.lock" | "lockfile" | "lock")
}

fn copy_dir_contents(src: &Path, dst: &Path) -> Result<(), String> {
    fs::create_dir_all(dst).map_err(|e| format!("create {}: {e}", dst.display()))?;
    let entries = fs::read_dir(src).map_err(|e| format!("read {}: {e}", src.display()))?;
    for entry in entries {
        let entry = entry.map_err(|e| format!("read {}: {e}", src.display()))?;
        let name = entry.file_name();
        let from = entry.path();
        let to = dst.join(&name);
        let md = fs::symlink_metadata(&from).map_err(|e| format!("stat {}: {e}", from.display()))?;
        if is_reparse_or_symlink(&md) {
            continue;
        }
        if md.is_dir() {
            copy_dir_contents(&from, &to)?;
        } else if md.is_file() {
            if is_transient_lockfile(&name) {
                continue;
            }
            fs::copy(&from, &to)
                .map_err(|e| format!("copy {} -> {}: {e}", from.display(), to.display()))?;
        }
    }
    Ok(())
}

fn write_receipt(dir: &Path, method: &str) {
    let payload = json!({
        "from": LEGACY_APP_ID,
        "to": CURRENT_APP_ID,
        "method": method,
        "timestamp_ms": now_ms(),
    });
    if let Ok(bytes) = serde_json::to_vec_pretty(&payload) {
        let _ = fs::write(dir.join(RECEIPT_NAME), bytes);
    }
}

pub fn migrate_dir_if_needed(legacy: &Path, target: &Path) -> Result<MigrationOutcome, String> {
    let legacy_md = match fs::symlink_metadata(legacy) {
        Ok(md) => md,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(MigrationOutcome::NoLegacy),
        Err(e) => return Err(format!("stat {}: {e}", legacy.display())),
    };
    if !legacy_md.is_dir() || is_reparse_or_symlink(&legacy_md) {
        return Ok(MigrationOutcome::NoLegacy);
    }

    match fs::symlink_metadata(target) {
        Ok(target_md) => {
            if !target_md.is_dir() || is_reparse_or_symlink(&target_md) {
                return Err(format!(
                    "target {} exists and is not a regular directory",
                    target.display()
                ));
            }
            if dir_has_meaningful_data(target)? {
                return Ok(MigrationOutcome::TargetAlreadyHasData);
            }
            fs::remove_dir_all(target)
                .map_err(|e| format!("remove empty {}: {e}", target.display()))?;
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
        Err(e) => return Err(format!("stat {}: {e}", target.display())),
    }

    let parent = target
        .parent()
        .ok_or_else(|| format!("target {} has no parent directory", target.display()))?;
    fs::create_dir_all(parent).map_err(|e| format!("create {}: {e}", parent.display()))?;

    if fs::rename(legacy, target).is_ok() {
        write_receipt(target, "rename");
        return Ok(MigrationOutcome::Renamed);
    }

    let staging = parent.join(format!(
        "{CURRENT_APP_ID}.migrating-{}-{}",
        std::process::id(),
        now_ms()
    ));
    let copy_res = (|| -> Result<(), String> {
        copy_dir_contents(legacy, &staging)?;
        write_receipt(&staging, "copy");
        fs::rename(&staging, target)
            .map_err(|e| format!("finalize {} -> {}: {e}", staging.display(), target.display()))?;
        Ok(())
    })();
    if let Err(err) = copy_res {
        let _ = fs::remove_dir_all(&staging);
        return Err(err);
    }
    Ok(MigrationOutcome::Copied)
}

fn default_base_dirs() -> Vec<(&'static str, PathBuf)> {
    let mut dirs = Vec::new();
    #[cfg(windows)]
    {
        if let Some(p) = std::env::var_os("APPDATA").filter(|v| !v.is_empty()) {
            dirs.push(("roaming_data", PathBuf::from(p)));
        }
        if let Some(p) = std::env::var_os("LOCALAPPDATA").filter(|v| !v.is_empty()) {
            dirs.push(("local_data", PathBuf::from(p)));
        }
    }
    #[cfg(not(windows))]
    {
        let home = std::env::var_os("HOME").filter(|v| !v.is_empty()).map(PathBuf::from);
        if let Some(p) = std::env::var_os("XDG_DATA_HOME")
            .filter(|v| !v.is_empty())
            .map(PathBuf::from)
            .or_else(|| home.as_ref().map(|h| h.join(".local/share")))
        {
            dirs.push(("data", p));
        }
        if let Some(p) = std::env::var_os("XDG_CACHE_HOME")
            .filter(|v| !v.is_empty())
            .map(PathBuf::from)
            .or_else(|| home.as_ref().map(|h| h.join(".cache")))
        {
            dirs.push(("cache", p));
        }
        if let Some(p) = std::env::var_os("XDG_CONFIG_HOME")
            .filter(|v| !v.is_empty())
            .map(PathBuf::from)
            .or_else(|| home.as_ref().map(|h| h.join(".config")))
        {
            dirs.push(("config", p));
        }
    }
    dirs
}

pub fn migrate_default_app_dirs() -> Vec<MigrationEntry> {
    default_base_dirs()
        .into_iter()
        .map(|(kind, base)| {
            let legacy = base.join(LEGACY_APP_ID);
            let target = base.join(CURRENT_APP_ID);
            let outcome = migrate_dir_if_needed(&legacy, &target);
            MigrationEntry { kind, legacy, target, outcome }
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_root(tag: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "clearroll-mig-{tag}-{}-{}",
            std::process::id(),
            now_ms()
        ));
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn noop_when_legacy_absent() {
        let root = temp_root("absent");
        let res = migrate_dir_if_needed(&root.join(LEGACY_APP_ID), &root.join(CURRENT_APP_ID));
        assert_eq!(res.unwrap(), MigrationOutcome::NoLegacy);
        assert!(!root.join(CURRENT_APP_ID).exists());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn migrates_legacy_dir_via_rename_and_writes_receipt() {
        let root = temp_root("rename");
        let legacy = root.join(LEGACY_APP_ID);
        let target = root.join(CURRENT_APP_ID);
        fs::create_dir_all(legacy.join("Sidecars")).unwrap();
        fs::write(legacy.join("Sidecars/photo.spektra.json"), b"{}").unwrap();

        let res = migrate_dir_if_needed(&legacy, &target).unwrap();
        assert_eq!(res, MigrationOutcome::Renamed);
        assert!(!legacy.exists());
        assert_eq!(
            fs::read(target.join("Sidecars/photo.spektra.json")).unwrap(),
            b"{}"
        );
        assert!(target.join(RECEIPT_NAME).is_file());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn skips_when_target_already_has_data_without_clobbering() {
        let root = temp_root("keep");
        let legacy = root.join(LEGACY_APP_ID);
        let target = root.join(CURRENT_APP_ID);
        fs::create_dir_all(legacy.join("Sidecars")).unwrap();
        fs::write(legacy.join("Sidecars/old.spektra.json"), b"old").unwrap();
        fs::create_dir_all(target.join("Sidecars")).unwrap();
        fs::write(target.join("Sidecars/new.spektra.json"), b"new").unwrap();

        let res = migrate_dir_if_needed(&legacy, &target).unwrap();
        assert_eq!(res, MigrationOutcome::TargetAlreadyHasData);
        assert!(legacy.join("Sidecars/old.spektra.json").is_file());
        assert_eq!(
            fs::read(target.join("Sidecars/new.spektra.json")).unwrap(),
            b"new"
        );
        assert!(!target.join(RECEIPT_NAME).exists());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn migrates_over_empty_target_or_empty_logs_dir() {
        let root = temp_root("empty-target");
        let legacy = root.join(LEGACY_APP_ID);
        let target = root.join(CURRENT_APP_ID);
        fs::create_dir_all(legacy.join("Catalog")).unwrap();
        fs::write(legacy.join("Catalog/catalog.sqlite"), b"db").unwrap();
        fs::create_dir_all(target.join("logs")).unwrap();

        let res = migrate_dir_if_needed(&legacy, &target).unwrap();
        assert_eq!(res, MigrationOutcome::Renamed);
        assert!(!legacy.exists());
        assert_eq!(
            fs::read(target.join("Catalog/catalog.sqlite")).unwrap(),
            b"db"
        );
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn copy_fallback_skips_lockfiles_preserves_legacy_and_writes_receipt() {
        let root = temp_root("copy");
        let legacy = root.join(LEGACY_APP_ID);
        let target = root.join(CURRENT_APP_ID);
        fs::create_dir_all(legacy.join("Agents")).unwrap();
        fs::create_dir_all(legacy.join("Packs/org.clearroll.p")).unwrap();
        fs::write(legacy.join("Agents/access.json"), br#"{"enabled":true}"#).unwrap();
        fs::write(legacy.join("Agents/workspace.lock"), b"").unwrap();
        fs::write(legacy.join("lockfile"), b"").unwrap();
        fs::write(legacy.join("Packs/org.clearroll.p/manifest.json"), b"{}").unwrap();

        copy_dir_contents(&legacy, &target).unwrap();
        write_receipt(&target, "copy");

        assert_eq!(
            fs::read(target.join("Agents/access.json")).unwrap(),
            br#"{"enabled":true}"#
        );
        assert!(!target.join("Agents/workspace.lock").exists());
        assert!(!target.join("lockfile").exists());
        assert!(target.join("Packs/org.clearroll.p/manifest.json").is_file());
        assert!(target.join(RECEIPT_NAME).is_file());
        assert!(legacy.join("Agents/workspace.lock").is_file());
        fs::remove_dir_all(root).unwrap();
    }
}
