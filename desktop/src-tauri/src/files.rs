//! The file system the webview may touch, as narrow commands rather than the
//! fs plugin's general access: list a folder's photographs, and read and write
//! a frame's sidecar in the app's own store.
//!
//! Sidecars (ARCHITECTURE.md §7.6, AGENTS.md trap 35) live in
//! `<app data>/Sidecars/<file>-<sha256(path)[:16]>.spektra.json`, never beside
//! the photograph. The JSON is the macOS `Sidecar` shape; the webview owns its
//! contents and this module owns where it goes. A sidecar carries `source`
//! (path, size, inode, volume) so a moved file is recognised; the old
//! `<image>.spektra.json` beside the photo is migrated (moved) on first read.

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

use base64::{engine::general_purpose::STANDARD, Engine as _};
use serde::Serialize;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};

pub const IMAGE_EXTENSIONS: &[&str] = &[
    // RAW (LibRaw)
    "3fr", "ari", "arw", "bay", "cr2", "cr3", "crw", "dcr", "dng", "erf", "fff", "gpr", "iiq", "k25", "kdc", "mef",
    "mos", "mrw", "nef", "nrw", "orf", "pef", "raf", "raw", "rw2", "rwl", "sr2", "srf", "srw", "x3f",
    // rasters
    "tif", "tiff", "jpg", "jpeg", "png", "heic", "heif", "hif", "exr",
];

pub fn is_image(p: &Path) -> bool {
    p.extension()
        .and_then(|e| e.to_str())
        .map(|e| IMAGE_EXTENSIONS.contains(&e.to_ascii_lowercase().as_str()))
        .unwrap_or(false)
}

#[derive(Serialize)]
pub struct Entry {
    pub path: String,
    pub name: String,
    pub size: u64,
    pub mtime_ms: f64,
}

pub(crate) fn entry(p: &Path) -> Option<Entry> {
    let md = fs::metadata(p).ok()?;
    let mtime_ms = md
        .modified()
        .ok()
        .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
        .map(|d| d.as_secs_f64() * 1000.0)
        .unwrap_or(0.0);
    Some(Entry {
        path: p.display().to_string(),
        name: p.file_name()?.to_string_lossy().into_owned(),
        size: md.len(),
        mtime_ms,
    })
}

/// Photographs in the folder and its children, without following links or
/// Windows junctions (a linked parent could otherwise recurse forever).
pub fn list_images(dir: &Path) -> Result<Vec<Entry>, String> {
    let mut pending = vec![dir.to_path_buf()];
    let mut out = Vec::new();
    while let Some(folder) = pending.pop() {
        let rd = fs::read_dir(&folder).map_err(|e| format!("{}: {e}", folder.display()))?;
        for d in rd {
            let d = d.map_err(|e| e.to_string())?;
            if d.file_name().to_string_lossy().starts_with('.') { continue; }
            let md = fs::symlink_metadata(d.path()).map_err(|e| e.to_string())?;
            if md.file_type().is_symlink() { continue; }
            #[cfg(windows)]
            {
                use std::os::windows::fs::MetadataExt;
                // FILE_ATTRIBUTE_REPARSE_POINT or FILE_ATTRIBUTE_HIDDEN.
                if md.file_attributes() & (0x400 | 0x2) != 0 { continue; }
            }
            if md.is_dir() { pending.push(d.path()); }
            else if md.is_file() && is_image(&d.path()) {
                if let Some(e) = entry(&d.path()) { out.push(e); }
            }
        }
    }
    out.sort_by_key(|e| (e.name.to_lowercase(), e.path.to_lowercase()));
    Ok(out)
}

/// Dropped or argv paths → photographs: files kept if they are images, a
/// directory expanded recursively.
pub fn expand(paths: &[String]) -> Vec<Entry> {
    let mut out = Vec::new();
    for p in paths {
        let path = PathBuf::from(p);
        if path.is_dir() {
            if let Ok(mut v) = list_images(&path) {
                out.append(&mut v);
            }
        } else if path.is_file() && (is_image(&path) || crate::pairs::is_pair(&path)) {
            if let Some(e) = entry(&path) {
                out.push(e);
            }
        }
    }
    out
}

/// The path the sidecar key hashes: absolute, `.`/`..` resolved, without
/// following symlinks (as `URL.standardizedFileURL` does on macOS).
pub fn standardized(p: &Path) -> PathBuf {
    let abs = if p.is_absolute() {
        p.to_path_buf()
    } else {
        std::env::current_dir().map(|d| d.join(p)).unwrap_or_else(|_| p.to_path_buf())
    };
    let mut out = PathBuf::new();
    for c in abs.components() {
        match c {
            std::path::Component::CurDir => {}
            std::path::Component::ParentDir => {
                out.pop();
            }
            other => out.push(other),
        }
    }
    out
}

pub fn sidecar_key(image: &Path) -> String {
    let path = standardized(image);
    let digest = Sha256::digest(path.to_string_lossy().as_bytes());
    let hex: String = digest.iter().map(|b| format!("{b:02x}")).collect();
    let name = image.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    format!("{name}-{}.spektra.json", &hex[..16])
}

pub fn identity(image: &Path) -> Value {
    let path = standardized(image).display().to_string();
    let mut v = json!({"path": path});
    if let Ok(md) = fs::metadata(image) {
        v["size"] = json!(md.len());
        #[cfg(unix)]
        {
            use std::os::unix::fs::MetadataExt;
            v["inode"] = json!(md.ino());
            v["volumeID"] = json!(md.dev());
        }
        #[cfg(windows)]
        if let Some((volume, file)) = windows_file_identity(image) {
            // Keep Windows IDs separate from the Mac/Unix integer fields.
            // Strings preserve all 128 bits through the JavaScript sidecar.
            v["windowsVolumeID"] = json!(volume);
            v["windowsFileID"] = json!(file);
        }
    }
    v
}

#[cfg(windows)]
fn windows_file_identity(image: &Path) -> Option<(String, String)> {
    use std::os::windows::fs::OpenOptionsExt;
    use std::os::windows::io::AsRawHandle;

    // FILE_ID_INFO, available since Windows 8; unlike a path or content hash,
    // the volume + ID follows a rename but distinguishes an identical copy.
    #[repr(C)]
    struct FileIdInfo {
        volume_serial_number: u64,
        file_id: [u8; 16],
    }
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn GetFileInformationByHandleEx(
            handle: *mut std::ffi::c_void,
            class: i32,
            information: *mut std::ffi::c_void,
            size: u32,
        ) -> i32;
    }
    // Only attributes are requested, with read/write/delete sharing. Saving
    // an edit must not keep the photograph locked against a later rename.
    let file = fs::OpenOptions::new().access_mode(0x80).share_mode(7).open(image).ok()?;
    let mut info = FileIdInfo { volume_serial_number: 0, file_id: [0; 16] };
    // SAFETY: file owns the live handle; the pointer refers to the correctly
    // sized repr(C) buffer for FileIdInfo (FILE_INFO_BY_HANDLE_CLASS = 18).
    let ok = unsafe {
        GetFileInformationByHandleEx(file.as_raw_handle(), 18,
            (&mut info as *mut FileIdInfo).cast(), std::mem::size_of::<FileIdInfo>() as u32)
    };
    if ok == 0 || info.file_id == [0; 16] { return None; }
    let id = info.file_id.iter().map(|b| format!("{b:02x}")).collect();
    Some((format!("{:016x}", info.volume_serial_number), id))
}

pub(crate) fn source_matches(a: &Value, b: &Value) -> bool {
    let keys = if b.get("windowsFileID").is_some() {
        ["windowsFileID", "windowsVolumeID", "size"]
    } else {
        ["inode", "volumeID", "size"]
    };
    keys.iter().all(|k| a.get(*k).is_some_and(|v| !v.is_null()) && a.get(*k) == b.get(*k))
}

fn canonical_compare_path(path: &Path) -> Result<PathBuf, String> {
    if path.exists() {
        return fs::canonicalize(path).map_err(|e| format!("Cannot resolve {}: {e}", path.display()));
    }
    let parent = path.parent().ok_or_else(|| "Export target has no parent folder".to_string())?;
    let name = path.file_name().ok_or_else(|| "Export target has no file name".to_string())?;
    let parent = fs::canonicalize(parent)
        .map_err(|e| format!("Cannot resolve export folder {}: {e}", parent.display()))?;
    Ok(parent.join(name))
}

fn path_identity_key(path: &Path) -> Result<String, String> {
    let resolved = canonical_compare_path(path)?;
    let text = resolved.to_string_lossy().replace('\\', "/");
    Ok(if cfg!(windows) { text.to_lowercase() } else { text })
}

/// Compare a prospective export target with every protected source (the photo,
/// pair document and both pair holes), resolving aliases, symlinks and file IDs.
pub(crate) fn target_conflicts_source(target: &Path, sources: &[PathBuf]) -> Result<bool, String> {
    let target_key = path_identity_key(target)?;
    let target_identity = target.exists().then(|| identity(target));
    for source in sources {
        let source_path = source.as_path();
        if path_identity_key(source_path)? == target_key {
            return Ok(true);
        }
        if let Some(target_id) = &target_identity {
            let source_id = identity(source_path);
            if source_matches(target_id, &source_id) {
                return Ok(true);
            }
        }
    }
    Ok(false)
}

// Only a missing file permits creating a new edit or looking for a fallback.
// A corrupt document must not be replaced by a neighbouring copy.
fn read_sidecar(path: &Path) -> Result<Option<Value>, String> {
    let bytes = match fs::read(path) {
        Ok(bytes) => bytes,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(format!("Cannot read sidecar {}: {e}", path.display())),
    };
    let value: Value = serde_json::from_slice(&bytes)
        .map_err(|e| format!("Invalid sidecar JSON in {}: {e}", path.display()))?;
    if !value.is_object() {
        return Err(format!("Expected a sidecar object in {}", path.display()));
    }
    Ok(Some(value))
}

/// Write whole: a uniquely named temporary beside the target, then a rename.
pub fn write_atomic(target: &Path, bytes: &[u8]) -> Result<(), String> {
    let tmp = stage_bytes(target, bytes)?;
    if let Err(e) = fs::rename(&tmp, target) {
        let _ = fs::remove_file(&tmp);
        return Err(format!("{}: {e}", target.display()));
    }
    Ok(())
}

fn stage_bytes(target: &Path, bytes: &[u8]) -> Result<PathBuf, String> {
    static TMP_SEQ: AtomicU64 = AtomicU64::new(1);
    stage_bytes_with_sequence(target, bytes, &TMP_SEQ)
}

const STAGE_ATTEMPTS: u64 = 16;

fn stage_bytes_with_sequence(target: &Path, bytes: &[u8], sequence: &AtomicU64) -> Result<PathBuf, String> {
    use std::io::Write;

    if let Some(dir) = target.parent() {
        fs::create_dir_all(dir).map_err(|e| format!("{}: {e}", dir.display()))?;
    }
    let name = target
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_else(|| "file".to_string());
    // A killed process can leave its temporary behind. A later process may
    // reuse that PID and sequence. Never truncate or remove an unowned file.
    let mut attempts = 0;
    let (tmp, mut file) = loop {
        attempts += 1;
        let seq = sequence.fetch_add(1, Ordering::Relaxed);
        let tmp = target.with_file_name(format!(".{name}.partial-{}-{seq}", std::process::id()));
        match fs::OpenOptions::new().create_new(true).write(true).open(&tmp) {
            Ok(file) => break (tmp, file),
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists && attempts < STAGE_ATTEMPTS => continue,
            Err(e) => return Err(format!("{}: {e}", tmp.display())),
        }
    };
    let write_res = file.write_all(bytes).and_then(|_| file.sync_all());
    drop(file);
    if let Err(e) = write_res {
        let _ = fs::remove_file(&tmp);
        return Err(format!("{}: {e}", tmp.display()));
    }
    Ok(tmp)
}

/// A plan is text, never an image export or a general purpose file writer.
#[tauri::command]
pub fn save_plan_markdown(path: String, text: String) -> Result<(), String> {
    let file = PathBuf::from(path);
    let ext = file.extension().and_then(|v| v.to_str()).unwrap_or_default();
    if !file.is_absolute() || !(ext.eq_ignore_ascii_case("md") || ext.eq_ignore_ascii_case("markdown"))
        || text.trim().is_empty() || text.len() > 1024 * 1024 || text.contains('\0') {
        return Err("Expected a Markdown file up to 1 MiB".into());
    }
    write_atomic(&file, text.as_bytes())
}

/// The collage is composed in the webview, so the chosen save path needs one
/// narrow writer. Only the image extensions the composer emits are accepted.
#[tauri::command]
pub fn save_image(path: String, data: String) -> Result<(), String> {
    let bytes = STANDARD.decode(data).map_err(|e| format!("collage PNG is not valid base64: {e}"))?;
    if bytes.is_empty() || bytes.len() > 128 * 1024 * 1024 {
        return Err("collage data is empty or too large".into());
    }
    let target = PathBuf::from(&path);
    let extension = target.extension().and_then(|e| e.to_str()).unwrap_or("").to_ascii_lowercase();
    if !matches!(extension.as_str(), "png" | "jpg" | "jpeg") {
        return Err("collage must be saved as PNG or JPEG".into());
    }
    write_atomic(&target, &bytes)?;
    crate::catalog_db::projects::pending::from_collage(&path, &bytes);
    Ok(())
}

pub struct SidecarStore {
    pub dir: PathBuf,
}

impl SidecarStore {
    pub fn path_for(&self, image: &Path) -> PathBuf {
        self.dir.join(sidecar_key(image))
    }

    /// Resolve a recipe without migrating it. The path identifies the actual
    /// record for revision checks, or the canonical destination if absent.
    pub(crate) fn lookup(&self, image: &Path) -> Result<(Option<Value>, PathBuf), String> {
        let own = self.path_for(image);
        if let Some(v) = read_sidecar(&own)? {
            return Ok((Some(v), own));
        }
        self.lookup_legacy(image, own)
    }

    /// Removing a newly created recipe must not expose and silently migrate
    /// an external record which appeared since the original preview.
    pub(crate) fn has_legacy(&self, image: &Path) -> Result<bool, String> {
        self.lookup_legacy(image, self.path_for(image)).map(|(value, _)| value.is_some())
    }

    fn lookup_legacy(&self, image: &Path, own: PathBuf) -> Result<(Option<Value>, PathBuf), String> {
        // Moved or renamed: a sidecar whose remembered file is gone and whose
        // fingerprint is this file's.
        let wanted = identity(image);
        if wanted.get("inode").is_some() || wanted.get("windowsFileID").is_some() {
            if let Ok(rd) = fs::read_dir(&self.dir) {
                for d in rd.filter_map(Result::ok) {
                    let p = d.path();
                    if p == own || !p.to_string_lossy().ends_with(".spektra.json") {
                        continue;
                    }
                    // Candidates may belong to unrelated photos. Only direct
                    // matches by filename can make this photo unreadable.
                    let Ok(Some(mut v)) = read_sidecar(&p) else { continue };
                    let Some(src) = v.get("source").cloned() else { continue };
                    // Check fingerprint match BEFORE probing the filesystem so
                    // disconnected SMB/USB paths in unrelated sidecars never stall.
                    if !source_matches(&src, &wanted) {
                        continue;
                    }
                    let remembered = src.get("path").and_then(Value::as_str).unwrap_or("");
                    if !remembered.is_empty() && !Path::new(remembered).exists() {
                        v["source"] = wanted.clone();
                        return Ok((Some(v), p));
                    }
                }
            }
        }
        // The old home beside the photograph, in either naming convention.
        let neighbours = [
            image.with_file_name(format!(
                "{}.spektra.json",
                image.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default()
            )),
            image.with_extension("spektra.json"),
        ];
        for n in neighbours {
            if let Some(mut v) = read_sidecar(&n)? {
                v["source"] = wanted.clone();
                return Ok((Some(v), n));
            }
        }
        Ok((None, own))
    }

    /// Opening for editing keeps the existing migration policy. Browsing,
    /// proofs and export must only use lookup.
    pub fn load(&self, image: &Path) -> Result<Option<Value>, String> {
        let (value, path) = self.lookup(image)?;
        if let Some(v) = &value
            && path != self.path_for(image) && self.save(image, v).is_ok()
        {
            let _ = fs::remove_file(path);
        }
        Ok(value)
    }

    fn encode(image: &Path, sidecar: &Value) -> Result<Vec<u8>, String> {
        let mut v = sidecar.clone();
        v["source"] = identity(image);
        serde_json::to_vec_pretty(&v).map_err(|e| e.to_string())
    }

    pub fn save(&self, image: &Path, sidecar: &Value) -> Result<PathBuf, String> {
        let target = self.path_for(image);
        write_atomic(&target, &Self::encode(image, sidecar)?)?;
        Ok(target)
    }

    /// Publish a confirmed legacy edit once, without first moving a record
    /// we might need to reject. A competing canonical file always wins.
    pub(crate) fn save_legacy(
        &self, image: &Path, record: &Path, next: &Value, validate: impl FnOnce() -> Result<(), String>,
    ) -> Result<(), String> {
        let target = self.path_for(image);
        let original = crate::source_revision::read(record).ok_or("EXTERNAL_EDIT_CONFLICT")?;
        let tmp = stage_bytes(&target, &Self::encode(image, next)?)?;
        let result = validate().and_then(|()| {
            // Same-directory hard link installs the complete file only if
            // absent. Never fall back to an overwriting rename on failure.
            fs::hard_link(&tmp, &target).map_err(|e| match e.kind() {
                std::io::ErrorKind::AlreadyExists => "EXTERNAL_EDIT_CONFLICT".to_owned(),
                _ => format!("{}: {e}", target.display()),
            })
        });
        let _ = fs::remove_file(&tmp);
        result?;
        if crate::source_revision::read(record).as_ref() == Some(&original) {
            let _ = fs::remove_file(record);
        }
        Ok(())
    }

    pub fn remove(&self, image: &Path) -> Result<(), String> {
        let p = self.path_for(image);
        if p.exists() {
            fs::remove_file(&p).map_err(|e| e.to_string())?;
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn key_is_name_and_sixteen_hex() {
        // Use an absolute native path: a POSIX root on Windows inherits the
        // current drive, and PathBuf serializes it with backslashes.
        #[cfg(windows)]
        let (input, expected) = (r"C:\photos\a\..\b\DSC_0001.NEF", r"C:\photos\b\DSC_0001.NEF");
        #[cfg(not(windows))]
        let (input, expected) = ("/photos/a/../b/DSC_0001.NEF", "/photos/b/DSC_0001.NEF");
        let k = sidecar_key(Path::new(input));
        assert!(k.starts_with("DSC_0001.NEF-"));
        assert!(k.ends_with(".spektra.json"));
        let hex = &k["DSC_0001.NEF-".len()..k.len() - ".spektra.json".len()];
        assert_eq!(hex.len(), 16);
        // `..` resolved: the same key as the standardized path.
        assert_eq!(k, sidecar_key(Path::new(expected)));
        // Hash the explicit expected path, independently of standardized().
        let d = Sha256::digest(expected.as_bytes());
        let want: String = d.iter().take(8).map(|b| format!("{b:02x}")).collect();
        assert_eq!(hex, want);
    }

    #[test]
    fn save_load_and_neighbour_migration() {
        let root = std::env::temp_dir().join(format!("spk-sidecar-test-{}", std::process::id()));
        let photos = root.join("photos");
        fs::create_dir_all(&photos).unwrap();
        let img = photos.join("x.tif");
        fs::write(&img, b"not really a tiff").unwrap();
        let store = SidecarStore { dir: root.join("Sidecars") };
        assert!(store.load(&img).unwrap().is_none());
        // A neighbour sidecar is migrated into the store.
        fs::write(photos.join("x.tif.spektra.json"), br#"{"schemaVersion":3,"params":{}}"#).unwrap();
        let v = store.load(&img).unwrap().unwrap();
        assert_eq!(v["schemaVersion"], 3);
        assert!(!photos.join("x.tif.spektra.json").exists());
        assert!(store.path_for(&img).exists());
        // Moved: same inode, old path gone.
        let moved = photos.join("y.tif");
        fs::rename(&img, &moved).unwrap();
        #[cfg(any(unix, windows))]
        {
            let v = store.load(&moved).unwrap().unwrap();
            assert_eq!(v["schemaVersion"], 3);
            assert!(store.path_for(&moved).exists());
            assert!(!store.path_for(&img).exists());
            assert_eq!(v["source"]["path"], standardized(&moved).display().to_string());
        }
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn identical_copy_does_not_inherit_moved_edits() {
        let root = std::env::temp_dir().join(format!("spk-file-id-test-{}", std::process::id()));
        fs::create_dir_all(&root).unwrap();
        let original = root.join("原片.tif");
        let copy = root.join("副本.tif");
        fs::write(&original, b"same image bytes").unwrap();
        let store = SidecarStore { dir: root.join("Sidecars") };
        store.save(&original, &json!({"schemaVersion":3,"params":{"exposure":2}})).unwrap();
        fs::copy(&original, &copy).unwrap();
        let first = identity(&original);
        let second = identity(&copy);
        assert!(!source_matches(&first, &second));
        fs::remove_file(&original).unwrap();
        assert!(store.load(&copy).unwrap().is_none());
        assert!(store.path_for(&original).exists());
        let moved = root.join("移动后.tif");
        store.save(&copy, &json!({"schemaVersion":3,"params":{"exposure":-1}})).unwrap();
        fs::rename(&copy, &moved).unwrap();
        assert_eq!(store.load(&moved).unwrap().unwrap()["params"]["exposure"], -1);
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn identity_requires_volume_file_and_size() {
        let original = json!({"windowsFileID":"001122", "windowsVolumeID":"aabb", "size":42});
        assert!(source_matches(&original, &original));
        for changed in [
            json!({"windowsFileID":"001122", "windowsVolumeID":"ccdd", "size":42}),
            json!({"windowsFileID":"001122", "windowsVolumeID":"aabb", "size":43}),
            json!({"windowsFileID":"different", "windowsVolumeID":"aabb", "size":42}),
            json!({"size":42}),
            json!({"inode":null,"volumeID":null,"size":42}),
        ] {
            assert!(!source_matches(&original, &changed));
        }
    }

    #[test]
    fn nested_photos_are_included_and_hidden_folders_skipped() {
        let root = std::env::temp_dir().join(format!("spk-nested-test-{}", std::process::id()));
        fs::create_dir_all(root.join("nested/deeper")).unwrap();
        fs::create_dir_all(root.join(".hidden")).unwrap();
        for p in ["A.ARW", "nested/B.NEF", "nested/deeper/C.JPG", ".hidden/no.png", "nested/no.txt"] {
            fs::write(root.join(p), b"fixture").unwrap();
        }
        let names: Vec<_> = list_images(&root).unwrap().into_iter().map(|e| e.name).collect();
        assert_eq!(names, vec!["A.ARW", "B.NEF", "C.JPG"]);
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn image_filter() {
        assert!(is_image(Path::new("a/B.NEF")));
        assert!(is_image(Path::new("a/b.tiff")));
        assert!(!is_image(Path::new("a/b.xmp")));
        assert!(!is_image(Path::new("a/b.spektra.json")));
    }

    #[test]
    fn markdown_is_utf8_and_only_writes_plan_files() {
        let root = std::env::temp_dir().join(format!("cr-md-{}", std::process::id()));
        fs::create_dir_all(&root).unwrap();
        let path = root.join("计划.md").to_string_lossy().into_owned();
        save_plan_markdown(path.clone(), "# 窗边".into()).unwrap();
        assert_eq!(fs::read_to_string(&path).unwrap(), "# 窗边");
        assert!(save_plan_markdown(path.replace(".md", ".jpg"), "text".into()).is_err());
        assert!(save_plan_markdown("relative.md".into(), "text".into()).is_err());
        assert!(save_plan_markdown(path.clone(), "x".repeat(1024 * 1024 + 1)).is_err());
        fs::remove_file(path).unwrap();
        fs::remove_dir(root).unwrap();
    }

    #[test]
    fn staging_after_pid_reuse_preserves_both_the_old_edit_and_abandoned_files() {
        let dir = tempfile::tempdir().unwrap();
        let target = dir.path().join("photo.spektra.json");
        let abandoned = |seq| dir.path().join(format!(".photo.spektra.json.partial-{}-{seq}", std::process::id()));
        fs::write(&target, b"confirmed").unwrap();
        fs::write(abandoned(1), b"incomplete").unwrap();
        fs::write(abandoned(2), b"unpublished").unwrap();

        let staged = stage_bytes_with_sequence(&target, b"next", &AtomicU64::new(1)).unwrap();
        assert_eq!(fs::read(&staged).unwrap(), b"next");
        assert_eq!(fs::read(&target).unwrap(), b"confirmed");
        assert_eq!(fs::read(abandoned(1)).unwrap(), b"incomplete");
        assert_eq!(fs::read(abandoned(2)).unwrap(), b"unpublished");
        assert_eq!(fs::read_dir(dir.path()).unwrap().count(), 4);
    }

    #[test]
    fn staging_stops_after_bounded_collisions_without_replacing_any_file() {
        let dir = tempfile::tempdir().unwrap();
        let target = dir.path().join("photo.json");
        fs::write(&target, b"confirmed").unwrap();
        let occupied = |seq| dir.path().join(format!(".photo.json.partial-{}-{seq}", std::process::id()));
        for seq in 1..=STAGE_ATTEMPTS {
            fs::write(occupied(seq), seq.to_le_bytes()).unwrap();
        }
        let counter = AtomicU64::new(1);
        assert!(stage_bytes_with_sequence(&target, b"next", &counter).is_err());
        assert_eq!(counter.load(Ordering::Relaxed), STAGE_ATTEMPTS + 1);
        assert_eq!(fs::read(&target).unwrap(), b"confirmed");
        for seq in 1..=STAGE_ATTEMPTS {
            assert_eq!(fs::read(occupied(seq)).unwrap(), seq.to_le_bytes());
        }
    }

    #[test]
    fn write_atomic_uses_unique_temps_and_cleans_up_on_rename_failure() {
        let root = std::env::temp_dir().join(format!("spk-atomic-test-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        let target = root.join("same.json");
        write_atomic(&target, b"v1").unwrap();
        write_atomic(&target, b"v2").unwrap();
        assert_eq!(fs::read(&target).unwrap(), b"v2");

        // Renaming onto an existing directory fails; temp file must be cleaned up.
        let dir_target = root.join("blocked-dir");
        fs::create_dir_all(&dir_target).unwrap();
        assert!(write_atomic(&dir_target, b"nope").is_err());
        let leftovers: Vec<_> = fs::read_dir(&root)
            .unwrap()
            .flatten()
            .filter(|e| e.file_name().to_string_lossy().contains(".partial-"))
            .collect();
        assert!(leftovers.is_empty(), "leftover temp files found: {leftovers:?}");
        let _ = fs::remove_dir_all(&root);
    }
}
