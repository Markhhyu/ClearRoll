//! Catalog thumbnails: the library view keeps one small JPEG per imported
//! photograph under `<app data>/Catalog/thumbs`, named by the SHA-256 of the
//! original's absolute path. Metadata (paths, ratings, keywords) lives in
//! `<app data>/Catalog/catalog.json` through the generic `store_read`/
//! `store_write` commands. The originals are never touched.

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::SystemTime;

use base64::engine::general_purpose::STANDARD;
use base64::Engine as _;
use sha2::{Digest, Sha256};
use tauri::AppHandle;

/// Upper bounds for the local `<app data>/Catalog/thumbs` cache (`AGENTS.md §5`).
const THUMBS_MAX_BYTES: u64 = 512 * 1024 * 1024;
const THUMBS_MAX_FILES: usize = 10_000;
const THUMBS_PRUNE_INTERVAL: usize = 64;
static THUMB_SAVE_COUNTER: AtomicUsize = AtomicUsize::new(0);

fn catalog_dir(app: &AppHandle) -> Result<PathBuf, String> {
    Ok(crate::resolve_app_data_dir(app)?.join("Catalog"))
}

/// Evict the oldest cached `.jpg` thumbnails when the directory exceeds
/// `max_bytes` or `max_files`. Never touches foreign files or symlinks.
fn prune_thumbs_dir(dir: &Path, max_bytes: u64, max_files: usize, keep: Option<&Path>) {
    let Ok(entries) = fs::read_dir(dir) else { return; };
    let mut files: Vec<(PathBuf, u64, SystemTime)> = Vec::new();
    let mut total_bytes: u64 = 0;
    for entry in entries.flatten() {
        let path = entry.path();
        let Ok(md) = fs::symlink_metadata(&path) else { continue; };
        if !md.is_file() || md.file_type().is_symlink() {
            continue;
        }
        let is_jpg = path
            .extension()
            .and_then(|s| s.to_str())
            .is_some_and(|e| e.eq_ignore_ascii_case("jpg"));
        if !is_jpg {
            continue;
        }
        let size = md.len();
        let mtime = md.modified().unwrap_or(SystemTime::UNIX_EPOCH);
        total_bytes = total_bytes.saturating_add(size);
        files.push((path, size, mtime));
    }
    if total_bytes <= max_bytes && files.len() <= max_files {
        return;
    }
    files.sort_by_key(|(_, _, mtime)| *mtime);
    let mut remaining = files.len();
    for (path, size, _) in files {
        if total_bytes <= max_bytes && remaining <= max_files {
            break;
        }
        if keep.is_some_and(|k| k == path) {
            continue;
        }
        if fs::remove_file(&path).is_ok() {
            total_bytes = total_bytes.saturating_sub(size);
            remaining = remaining.saturating_sub(1);
        }
    }
}

/// Stable file name for a photograph's cached preview.
pub fn thumb_key(image: &str) -> String {
    let mut hasher = Sha256::new();
    hasher.update(image.as_bytes());
    hasher.finalize().iter().map(|b| format!("{b:02x}")).collect()
}

#[tauri::command]
pub fn catalog_thumb_save(app: AppHandle, image: String, data: Vec<u8>) -> Result<String, String> {
    if data.is_empty() || data.len() > 4 * 1024 * 1024 {
        return Err("thumbnail data is empty or too large".into());
    }
    let dir = catalog_dir(&app)?.join("thumbs");
    fs::create_dir_all(&dir).map_err(|e| format!("{}: {e}", dir.display()))?;
    let key = thumb_key(&image);
    let target = dir.join(format!("{key}.jpg"));
    crate::files::write_atomic(&target, &data)?;
    if THUMB_SAVE_COUNTER.fetch_add(1, Ordering::Relaxed) % THUMBS_PRUNE_INTERVAL == 0 {
        prune_thumbs_dir(&dir, THUMBS_MAX_BYTES, THUMBS_MAX_FILES, Some(&target));
    }
    Ok(key)
}

/// Returns the cached JPEG as base64, or `None` when the photograph was never
/// (or no longer) imported with a preview.
#[tauri::command]
pub fn catalog_thumb_read(app: AppHandle, image: String) -> Result<Option<String>, String> {
    let target = catalog_dir(&app)?
        .join("thumbs")
        .join(format!("{}.jpg", thumb_key(&image)));
    match fs::read(&target) {
        Ok(bytes) => Ok(Some(STANDARD.encode(bytes))),
        Err(_) => Ok(None),
    }
}

#[tauri::command]
pub fn catalog_thumb_remove(app: AppHandle, image: String) -> Result<(), String> {
    let target = catalog_dir(&app)?
        .join("thumbs")
        .join(format!("{}.jpg", thumb_key(&image)));
    match fs::remove_file(target) {
        Ok(()) => Ok(()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(e.to_string()),
    }
}

/// Forget every cached preview (used when the catalog itself is reset).
#[tauri::command]
pub fn catalog_thumb_clear(app: AppHandle) -> Result<(), String> {
    let dir = catalog_dir(&app)?.join("thumbs");
    match fs::remove_dir_all(dir) {
        Ok(()) => Ok(()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(e.to_string()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn prune_thumbs_dir_enforces_byte_and_file_caps_without_touching_foreign_files() {
        let dir = std::env::temp_dir().join(format!(
            "clearroll-thumb-prune-{}",
            std::process::id()
        ));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let p1 = dir.join("a.jpg");
        let p2 = dir.join("b.jpg");
        let p3 = dir.join("c.jpg");
        let foreign = dir.join("keep.txt");
        fs::write(&p1, vec![1u8; 40]).unwrap();
        std::thread::sleep(std::time::Duration::from_millis(15));
        fs::write(&p2, vec![2u8; 40]).unwrap();
        std::thread::sleep(std::time::Duration::from_millis(15));
        fs::write(&p3, vec![3u8; 40]).unwrap();
        fs::write(&foreign, b"foreign").unwrap();

        prune_thumbs_dir(&dir, 85, 2, Some(&p3));
        assert!(!p1.exists(), "oldest jpg should be evicted");
        assert!(p2.exists() || p3.exists());
        assert!(p3.exists(), "protected newest jpg must survive");
        assert!(foreign.exists(), "non-jpg foreign file must never be deleted");
        let _ = fs::remove_dir_all(&dir);
    }
}
