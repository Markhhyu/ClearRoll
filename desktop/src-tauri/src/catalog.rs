//! Catalog thumbnails: the library view keeps one small JPEG per imported
//! photograph under `<app data>/Catalog/thumbs`, named by the SHA-256 of the
//! original's absolute path. Metadata (paths, ratings, keywords) lives in
//! `<app data>/Catalog/catalog.json` through the generic `store_read`/
//! `store_write` commands. The originals are never touched.

use std::fs;
use std::io::{Read, Write};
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
const MAX_XMP_BYTES: usize = 1024 * 1024;
static THUMB_SAVE_COUNTER: AtomicUsize = AtomicUsize::new(0);

fn catalog_dir(app: &AppHandle) -> Result<PathBuf, String> {
    Ok(crate::resolve_app_data_dir(app)?.join("Catalog"))
}

fn xmp_path(path: &str) -> Result<&Path, String> {
    let path = Path::new(path);
    if !path.is_absolute() || !path.extension().and_then(|ext| ext.to_str()).is_some_and(|ext| ext.eq_ignore_ascii_case("xmp"))
        || path.file_name().is_some_and(|name| name.to_string_lossy().contains(':'))
    {
        return Err("Choose an absolute .xmp file path".into());
    }
    Ok(path)
}

#[tauri::command]
pub fn catalog_xmp_read(path: String) -> Result<String, String> {
    let file = fs::File::open(xmp_path(&path)?).map_err(|error| error.to_string())?;
    let mut bytes = Vec::new();
    file.take(MAX_XMP_BYTES as u64 + 1).read_to_end(&mut bytes).map_err(|error| error.to_string())?;
    if bytes.len() > MAX_XMP_BYTES {
        return Err("XMP exceeds 1 MiB".into());
    }
    String::from_utf8(bytes).map_err(|error| error.to_string())
}

#[tauri::command]
pub fn catalog_xmp_write(path: String, text: String) -> Result<(), String> {
    let target = xmp_path(&path)?;
    if text.is_empty() || text.len() > MAX_XMP_BYTES {
        return Err("XMP must have 1 byte to 1 MiB of data".into());
    }
    // A sidecar from another editor can carry fields this app does not own.
    // create_new also rejects an existing symlink or hard link.
    let mut file = fs::OpenOptions::new().write(true).create_new(true).open(target).map_err(|error| error.to_string())?;
    let result = file.write_all(text.as_bytes()).and_then(|()| file.sync_all());
    drop(file);
    if let Err(error) = result {
        let _ = fs::remove_file(target);
        return Err(error.to_string());
    }
    Ok(())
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
    fn xmp_writes_new_sidecars_without_replacing_existing_files() {
        let root = std::env::temp_dir().join(format!("clearroll-xmp-{}-{:?}", std::process::id(), std::thread::current().id()))
            .with_extension("fixture");
        fs::create_dir_all(&root).unwrap();
        let sidecar = root.join("test.XMP").to_string_lossy().into_owned();
        let photo = root.join("test.ARW").to_string_lossy().into_owned();
        fs::write(&photo, b"original").unwrap();
        catalog_xmp_write(sidecar.clone(), "ä &amp; <test/>".into()).unwrap();
        assert!(catalog_xmp_write(sidecar.clone(), "overwrite".into()).is_err());
        assert_eq!(catalog_xmp_read(sidecar.clone()).unwrap(), "ä &amp; <test/>");
        assert!(catalog_xmp_write(photo.clone(), "data".into()).is_err());
        assert_eq!(fs::read(&photo).unwrap(), b"original");
        fs::write(sidecar, vec![b'a'; MAX_XMP_BYTES + 1]).unwrap();
        assert!(catalog_xmp_read(root.join("test.XMP").to_string_lossy().into_owned()).is_err());
        fs::remove_dir_all(root).unwrap();
    }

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
