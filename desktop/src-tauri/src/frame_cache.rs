//! Bounded persistent display pictures. These bytes are NEVER decoded engine
//! input, negative-cache data, export input, or neutral-picker samples.
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::fs::{self, File, FileTimes, OpenOptions};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

pub(crate) const MAX_IMAGE: usize = 64 * 1024 * 1024;
const MAX_HEADER: usize = 1024 * 1024;
const DEFAULT_CAP: u64 = 16 * 1024 * 1024 * 1024;
const MAX_CAP: u64 = 64 * 1024 * 1024 * 1024;
const CUSTOM_SUBDIR: &str = "ClearRoll-Frames-v1";
static SERIAL: AtomicU64 = AtomicU64::new(0);

#[derive(Clone, Serialize, Deserialize)]
struct Preferences {
    folder: Option<PathBuf>,
    cap_bytes: u64,
}

pub struct FrameCache {
    default_dir: PathBuf,
    preferences_path: PathBuf,
    // Hold this across disk I/O so a switch never races with a cache write.
    preferences: Mutex<Preferences>,
}

struct CacheDirectory {
    dir: PathBuf,
    custom: bool,
}

fn read_settings(path: &Path, limit: u64) -> Option<Vec<u8>> {
    if !fs::symlink_metadata(path).is_ok_and(|m| m.is_file() && plain(&m) && m.len() <= limit) {
        return None;
    }
    fs::read(path).ok()
}

impl FrameCache {
    pub fn new(default_dir: PathBuf, preferences_path: PathBuf) -> Self {
        let preferences = read_settings(&preferences_path, MAX_HEADER as u64)
            .and_then(|bytes| serde_json::from_slice::<Preferences>(&bytes).ok())
            .filter(|p| p.cap_bytes <= MAX_CAP && p.folder.as_ref().map_or(true, |folder| folder.is_absolute()))
            .unwrap_or_else(|| Preferences {
                folder: None,
                cap_bytes: read_settings(&default_dir.join("settings.json"), 4096)
                    .and_then(|bytes| serde_json::from_slice::<Value>(&bytes).ok())
                    .and_then(|v| v["cap_bytes"].as_u64())
                    .filter(|cap| *cap <= MAX_CAP)
                    .unwrap_or(DEFAULT_CAP),
            });
        Self { default_dir, preferences_path, preferences: Mutex::new(preferences) }
    }

    fn directory(&self, preferences: &Preferences) -> CacheDirectory {
        match &preferences.folder {
            Some(folder) => CacheDirectory { dir: folder.join(CUSTOM_SUBDIR), custom: true },
            None => CacheDirectory { dir: self.default_dir.clone(), custom: false },
        }
    }

    fn save_preferences(&self, preferences: &Preferences) -> Result<(), String> {
        let parent = self.preferences_path.parent().ok_or("Cache preferences have no parent directory")?;
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
        let bytes = serde_json::to_vec(preferences).map_err(|e| e.to_string())?;
        atomic_write(&self.preferences_path, &bytes, &[], true)
    }

    pub fn set_directory(&self, folder: Option<PathBuf>) -> Result<(), String> {
        let mut preferences = self.preferences.lock().map_err(|e| e.to_string())?;
        if folder.as_ref().is_some_and(|path| !path.is_absolute()) {
            return Err("Choose an absolute cache folder".into());
        }
        let next = Preferences { folder, cap_bytes: preferences.cap_bytes };
        let directory = self.directory(&next);
        directory.prepare()?;
        // Verify the new directory before persisting the choice.
        let probe = temporary_path(&directory.dir);
        let file = OpenOptions::new().write(true).create_new(true).open(&probe).map_err(|e| e.to_string())?;
        drop(file);
        fs::remove_file(probe).map_err(|e| e.to_string())?;
        directory.trim(next.cap_bytes)?;
        self.save_preferences(&next)?;
        *preferences = next;
        Ok(())
    }

    pub fn status(&self) -> Result<Value, String> {
        let preferences = self.preferences.lock().map_err(|e| e.to_string())?;
        let directory = self.directory(&preferences);
        let entries = directory.entries();
        let (bytes, count) = entries.as_ref().map_or((0, 0), |items| {
            (items.iter().map(|entry| entry.1).sum::<u64>(), items.len())
        });
        Ok(json!({
            "cap_bytes": preferences.cap_bytes, "bytes": bytes, "entries": count,
            "max_entry_bytes": MAX_IMAGE, "path": directory.dir, "custom": directory.custom,
            "error": entries.err()
        }))
    }

    pub fn configure(&self, cap_bytes: u64) -> Result<(), String> {
        if cap_bytes > MAX_CAP { return Err("Cache limit must be between 0 and 64 GiB".into()); }
        let mut preferences = self.preferences.lock().map_err(|e| e.to_string())?;
        let next = Preferences { cap_bytes, ..preferences.clone() };
        self.directory(&next).trim(cap_bytes)?;
        self.save_preferences(&next)?;
        *preferences = next;
        Ok(())
    }

    pub fn clear(&self) -> Result<(), String> {
        let preferences = self.preferences.lock().map_err(|e| e.to_string())?;
        self.directory(&preferences).trim(0)
    }

    /// Apply the saved limit to pre-existing frames after migration. Take the
    /// same lock as writes so a concurrent folder change cannot trim the old path.
    pub fn trim_to_limit(&self) -> Result<(), String> {
        let preferences = self.preferences.lock().map_err(|e| e.to_string())?;
        let directory = self.directory(&preferences);
        if !directory.dir.try_exists().map_err(|e| e.to_string())? {
            return Ok(());
        }
        directory.trim(preferences.cap_bytes)
    }

    pub fn store(&self, key: &str, metadata: &Value, payload: &[u8], category: &str) -> Result<bool, String> {
        if key.len() != 64 || !key.bytes().all(|b| b.is_ascii_hexdigit()) {
            return Err("Invalid cache key".into());
        }
        if !valid_image(metadata, payload.len()) {
            return Ok(false);
        }
        let h = serde_json::to_vec(&json!({
            "version": 1,
            "key": key,
            "category": category,
            "checksum": digest(payload),
            "metadata": metadata
        })).map_err(|e| e.to_string())?;
        if h.len() > MAX_HEADER {
            return Ok(false);
        }
        let mut head = Vec::with_capacity(h.len() + 12);
        head.extend_from_slice(b"SPFC");
        head.extend_from_slice(&(h.len() as u32).to_le_bytes());
        head.extend_from_slice(&(payload.len() as u32).to_le_bytes());
        head.extend_from_slice(&h);

        let preferences = self.preferences.lock().map_err(|e| e.to_string())?;
        let cap = preferences.cap_bytes;
        if cap == 0 || payload.len() as u64 + head.len() as u64 > cap {
            return Ok(false);
        }
        self.directory(&preferences).store_encoded(key, &head, payload, cap)
    }

    /// A hint for the idle library queue only. Never serves pixels or touches
    /// the LRU clock. The real read still checks the entire image digest.
    pub fn probe_camera(&self, descriptors: &[Value]) -> Result<Option<Vec<bool>>, String> {
        if descriptors.len() > 64 { return Err("Too many camera preview descriptors".into()); }
        let dir = {
            let preferences = self.preferences.lock().map_err(|e| e.to_string())?;
            if preferences.cap_bytes == 0 { return Ok(None); }
            self.directory(&preferences)
        };
        dir.prepare()?;
        let hits = descriptors.iter().map(|d| {
            if d["kind"] != "original" || d["configuration"]["embeddedCameraPreview"] != true {
                return false;
            }
            // Use exactly the foreground identity, including the live source
            // revision. Older camera entries may have the "print" eviction tag.
            let Ok(key) = key(d, "embedded-camera-preview-v1") else { return false };
            let path = dir.dir.join(format!("{key}.spfc"));
            let Ok(md) = fs::symlink_metadata(&path) else { return false };
            if !md.is_file() || !plain(&md) { return false; }
            let Ok(mut file) = File::open(path) else { return false };
            read_header(&mut file, md.len(), &key).is_ok()
        }).collect();
        Ok(Some(hits))
    }

    pub fn load(&self, key: &str) -> Result<Option<(Value, Vec<u8>)>, String> {
        let preferences = self.preferences.lock().map_err(|e| e.to_string())?;
        self.directory(&preferences).load(key, preferences.cap_bytes)
    }
}

fn temporary_path(dir: &Path) -> PathBuf {
    dir.join(format!(".frame-{}-{}.partial", std::process::id(), SERIAL.fetch_add(1, Ordering::Relaxed)))
}

fn atomic_write(path: &Path, header: &[u8], payload: &[u8], sync: bool) -> Result<(), String> {
    let temp = temporary_path(path.parent().ok_or("Cache file has no parent directory")?);
    let mut file = OpenOptions::new().write(true).create_new(true).open(&temp).map_err(|e| e.to_string())?;
    let mut written = file.write_all(header).and_then(|_| file.write_all(payload));
    if sync {
        written = written.and_then(|_| file.sync_all());
    }
    drop(file);
    let result = written.and_then(|_| fs::rename(&temp, path));
    if result.is_err() { let _ = fs::remove_file(temp); }
    result.map_err(|e| e.to_string())
}

fn plain(md: &fs::Metadata) -> bool {
    if md.file_type().is_symlink() { return false; }
    #[cfg(windows)]
    { use std::os::windows::fs::MetadataExt; if md.file_attributes() & 0x400 != 0 { return false; } }
    true
}
fn owned(name: &str) -> bool {
    name.len()==69 && name.ends_with(".spfc") && name[..64].bytes().all(|b| b.is_ascii_hexdigit())
}
fn digest(data: &[u8]) -> String {
    Sha256::digest(data).iter().map(|b| format!("{b:02x}")).collect()
}
/// Keys include current filesystem identity, never a stale frontend stat.
pub fn key(descriptor: &Value, engine: &str) -> Result<String,String> {
    let sources=descriptor["sources"].as_array().ok_or("Cache sources are missing")?;
    if sources.is_empty() || sources.len()>3 || engine.is_empty() { return Err("Invalid cache identity".into()); }
    if !matches!(descriptor["kind"].as_str(),Some("print"|"original")) { return Err("Invalid cache kind".into()); }
    let mut identities=Vec::new();
    for source in sources {
        let path=PathBuf::from(source.as_str().ok_or("Invalid cache source")?);
        if !path.is_absolute() { return Err("Cache sources must be absolute".into()); }
        let revision = crate::source_revision::read(&path)
            .ok_or("Cache source revision is unavailable")?;
        identities.push(json!({"path":crate::files::standardized(&path),"revision":revision}));
    }
    // An embedded camera preview is decoded from the RAW's own JPEG/thumbnail;
    // it does not depend on the film engine. Hashing the engine fingerprint
    // here made every host/resource update invalidate the whole library
    // preview cache.
    let engine_identity = if descriptor["configuration"]["embeddedCameraPreview"].as_bool() == Some(true) {
        "embedded-camera-preview-v1"
    } else { engine };
    let bytes=serde_json::to_vec(&json!({"schema":2,"engine":engine_identity,"sources":identities,
        "kind":descriptor["kind"],"configuration":descriptor["configuration"]})).map_err(|e|e.to_string())?;
    if bytes.len()>MAX_HEADER { return Err("Cache key exceeds limit".into()); }
    Ok(digest(&bytes))
}

fn valid_image(header: &Value, bytes: usize) -> bool {
    let image=&header["image"];
    let Some(w)=image["width"].as_u64() else{return false};
    let Some(h)=image["height"].as_u64() else{return false};
    let bpp=match image["format"].as_str(){Some("rgba8")=>4,Some("rgba16")=>8,_=>return false};
    w>0&&h>0&&w<=16384&&h<=16384&&w*h*bpp==bytes as u64&&bytes<=MAX_IMAGE
        &&matches!(image["colorSpace"].as_str(),Some("sRGB"|"Display P3"))
}

// Shared by background presence checks and full reads. Stop before the first
// pixel, including for entries with an untrusted payload length.
fn read_header(file: &mut impl Read, len: u64, key: &str) -> Result<(Value, usize), String> {
    let mut head = [0u8; 12];
    file.read_exact(&mut head).map_err(|e| e.to_string())?;
    if &head[..4] != b"SPFC" { return Err("Cache magic".into()); }
    let h = u32::from_le_bytes(head[4..8].try_into().unwrap()) as usize;
    let p = u32::from_le_bytes(head[8..12].try_into().unwrap()) as usize;
    if h > MAX_HEADER || p > MAX_IMAGE || len != (12 + h + p) as u64 {
        return Err("Cache bounds".into());
    }
    let mut bytes = vec![0; h];
    file.read_exact(&mut bytes).map_err(|e| e.to_string())?;
    let header: Value = serde_json::from_slice(&bytes).map_err(|e| e.to_string())?;
    if header["version"] != 1 || header["key"] != key || !valid_image(&header["metadata"], p)
        || !header["checksum"].as_str().is_some_and(|s| s.len() == 64 && s.bytes().all(|b| b.is_ascii_hexdigit()))
    {
        return Err("Cache schema".into());
    }
    Ok((header, p))
}

fn category(path: &Path) -> &'static str {
    let Ok(mut file) = File::open(path) else { return "print" };
    let mut head = [0u8; 12];
    if file.read_exact(&mut head).is_err() || &head[..4] != b"SPFC" { return "print"; }
    let len = u32::from_le_bytes(head[4..8].try_into().unwrap_or([0; 4])) as usize;
    if len == 0 || len > MAX_HEADER { return "print"; }
    let mut header = vec![0u8; len];
    if file.read_exact(&mut header).is_err() { return "print"; }
    // Only camera previews get priority. A legacy or damaged category must
    // still be evictable by both the size limit and an explicit clear.
    match serde_json::from_slice::<Value>(&header) {
        Ok(v) if v["category"] == "camera" => "camera",
        _ => "print",
    }
}

impl CacheDirectory {
    fn prepare(&self) -> Result<(),String> {
        if self.custom {
            let parent = self.dir.parent().ok_or("Cache folder has no parent directory")?;
            let metadata = fs::symlink_metadata(parent).map_err(|e| e.to_string())?;
            if !metadata.is_dir() || !plain(&metadata) { return Err("Choose an existing cache folder".into()); }
        }
        match fs::symlink_metadata(&self.dir) {
            Ok(metadata) if metadata.is_dir() && plain(&metadata) => Ok(()),
            Ok(_) => Err("Cache root must be a plain directory".into()),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
                let result = if self.custom { fs::create_dir(&self.dir) } else { fs::create_dir_all(&self.dir) };
                result.map_err(|e| e.to_string())
            }
            Err(e) => Err(e.to_string()),
        }
    }
    fn entries(&self)->Result<Vec<(PathBuf,u64,SystemTime)>,String>{
        self.prepare()?;let mut items=Vec::new();
        for e in fs::read_dir(&self.dir).map_err(|e|e.to_string())? {
            let e=e.map_err(|e|e.to_string())?;
            if !owned(&e.file_name().to_string_lossy()){continue;}
            let md=fs::symlink_metadata(e.path()).map_err(|e|e.to_string())?;
            if md.is_file()&&plain(&md){items.push((e.path(),md.len(),md.modified().unwrap_or(UNIX_EPOCH)));}
        }Ok(items)
    }
    fn trim(&self,cap:u64)->Result<(),String>{
        let mut items=self.entries()?;
        let mut bytes: u64=items.iter().map(|i|i.1).sum();
        if bytes<=cap {return Ok(());}
        items.sort_by_key(|i|i.2);
        // Camera previews are cheap to keep and expensive to rebuild after a
        // library open; evict rendered print frames first. Only if the camera
        // entries alone exceed the cap do they become eviction candidates.
        for pass in ["print","camera"] {
            for (path,size,_) in &items {
                if bytes<=cap {return Ok(());}
                if !path.exists() || category(path)!=pass {continue;}
                fs::remove_file(path).map_err(|e|e.to_string())?;
                bytes=bytes.saturating_sub(*size);
            }
        }
        Ok(())
    }
    fn store_encoded(&self, key: &str, head: &[u8], payload: &[u8], cap: u64) -> Result<bool, String> {
        self.prepare()?;
        let path = self.dir.join(format!("{key}.spfc"));
        if fs::symlink_metadata(&path).is_ok_and(|md| !plain(&md)) {
            return Err("Cache entry is not a plain file".into());
        }
        atomic_write(&path, head, payload, false)?;
        self.trim(cap)?;
        // Older camera previews can take priority over this new print.
        path.try_exists().map_err(|e| e.to_string())
    }
    fn load(&self,key:&str,cap:u64)->Result<Option<(Value,Vec<u8>)>,String>{
        if key.len()!=64||!key.bytes().all(|b|b.is_ascii_hexdigit()){return Err("Invalid cache key".into());}
        if cap == 0 {return Ok(None);}
        self.prepare()?;
        let path=self.dir.join(format!("{key}.spfc"));
        let Ok(md)=fs::symlink_metadata(&path)else{return Ok(None)};
        if !md.is_file()||!plain(&md){return Ok(None);}
        let result=(||{
            let mut f=OpenOptions::new().read(true).write(true).open(&path).map_err(|e|e.to_string())?;
            let (header, p) = read_header(&mut f, md.len(), key)?;
            let mut payload=vec![0;p];f.read_exact(&mut payload).map_err(|e|e.to_string())?;
            if header["checksum"].as_str()!=Some(digest(&payload).as_str()){return Err("Cache checksum".to_string());}
            let _=f.set_times(FileTimes::new().set_modified(SystemTime::now()));
            Ok((header["metadata"].clone(),payload))
        })();
        match result{Ok(v)=>Ok(Some(v)),Err(_)=>{let _=fs::remove_file(path);Ok(None)}}
    }
}

/// Fingerprint actual native code and every staged resource. The caller caches
/// this once per application launch; a new build cannot reuse old image data.
pub fn engine_fingerprint(program:&Path,resources:&Path)->Result<String,String>{
    fn walk(root:&Path,files:&mut Vec<PathBuf>)->Result<(),String>{
        for e in fs::read_dir(root).map_err(|e|e.to_string())?{
            let e=e.map_err(|e|e.to_string())?;let md=fs::symlink_metadata(e.path()).map_err(|e|e.to_string())?;
            if !plain(&md){return Err("Reparse resources cannot be fingerprinted".into());}
            // Only render-affecting data belongs in the display-cache key. The
            // 178 MB segmentation model, lens database and fonts are loaded
            // by the host but never change a developed pixel; hashing them
            // made the first cache key take seconds on every launch.
            let name=e.file_name();
            if md.is_dir(){
                if matches!(name.to_str(),Some("segmentation"|"lensfun"|"fonts")){continue;}
                walk(&e.path(),files)?;
            }else if md.is_file(){
                if name=="onnxruntime.dll"||name=="DirectML.dll"{continue;}
                files.push(e.path());
            }
        }Ok(())
    }
    let mut files=vec![program.to_path_buf()];walk(resources,&mut files)?;files.sort();
    let mut hash=Sha256::new();let mut chunk=[0u8;65536];
    for path in files {hash.update(path.to_string_lossy().as_bytes());let mut f=File::open(path).map_err(|e|e.to_string())?;
        loop{let n=f.read(&mut chunk).map_err(|e|e.to_string())?;if n==0{break;}hash.update(&chunk[..n]);}}
    Ok(hash.finalize().iter().map(|b| format!("{b:02x}")).collect())
}

#[cfg(test)]mod tests{
    use super::*;
    #[test]
    fn camera_probe_reads_only_headers_and_preserves_the_foreground_checksum() {
        let root = tempfile::tempdir().unwrap();
        let dir = root.path().join("frames");
        let settings = root.path().join("settings.json");
        let cache = FrameCache::new(dir.clone(), settings.clone());
        let raw = root.path().join("source.arw");
        fs::write(&raw, b"raw").unwrap();
        let d = json!({"kind":"original","sources":[raw],"configuration":{"embeddedCameraPreview":true,"longEdge":2048}});
        let key = key(&d, "engine-build").unwrap();
        let metadata = json!({"image":{"width":2,"height":2,"format":"rgba8","colorSpace":"sRGB"}});
        assert!(cache.store(&key, &metadata, &[1; 16], "print").unwrap());
        let path = dir.join(format!("{key}.spfc"));
        let mut bytes = fs::read(&path).unwrap();
        let mut cursor = std::io::Cursor::new(&bytes);
        let (_, len) = read_header(&mut cursor, bytes.len() as u64, &key).unwrap();
        assert_eq!(cursor.position() as usize, bytes.len() - len);
        let reopened = FrameCache::new(dir.clone(), settings);
        let old = UNIX_EPOCH + std::time::Duration::from_secs(1_700_000_000);
        File::options().write(true).open(&path).unwrap().set_times(FileTimes::new().set_modified(old)).unwrap();
        let mut other = d.clone();
        other["configuration"]["longEdge"] = json!(512);
        assert_eq!(reopened.probe_camera(&[d.clone(), other]).unwrap(), Some(vec![true, false]));
        assert_eq!(path.metadata().unwrap().modified().unwrap(), old);
        *bytes.last_mut().unwrap() ^= 1;
        fs::write(&path, &bytes).unwrap();
        let probe = || reopened.probe_camera(std::slice::from_ref(&d)).unwrap();
        assert_eq!(probe(), Some(vec![true]));
        assert!(reopened.load(&key).unwrap().is_none());
        assert_eq!(probe(), Some(vec![false]));
        fs::write(&path, &bytes[..bytes.len() - 1]).unwrap();
        assert_eq!(probe(), Some(vec![false]));
        assert!(path.exists()); // Only a real read can discard corrupt pixels.
        assert!(reopened.probe_camera(&vec![d.clone(); 65]).is_err());
        reopened.configure(0).unwrap();
        assert_eq!(probe(), None);
    }

    #[test]
    fn camera_probe_rechecks_source_identity_and_directory() {
        let root = tempfile::tempdir().unwrap();
        let cache = FrameCache::new(root.path().join("frames"), root.path().join("settings.json"));
        let raw = root.path().join("source.arw");
        fs::write(&raw, b"raw").unwrap();
        let d = json!({"kind":"original","sources":[raw],"configuration":{"embeddedCameraPreview":true}});
        let id = key(&d, "build").unwrap();
        let metadata = json!({"image":{"width":2,"height":2,"format":"rgba8","colorSpace":"sRGB"}});
        assert!(cache.store(&id, &metadata, &[1; 16], "camera").unwrap());
        let probe = || cache.probe_camera(std::slice::from_ref(&d)).unwrap().unwrap()[0];
        assert!(probe());
        cache.set_directory(Some(root.path().to_owned())).unwrap();
        assert!(!probe());
        cache.set_directory(None).unwrap();
        assert!(probe());
        fs::write(&raw, b"new source").unwrap();
        assert!(!probe());
    }
    #[test]fn persistence_eviction_corruption_and_source_identity(){
        let root=std::env::temp_dir().join(format!("spk-cache-test-{}-{}",std::process::id(),SERIAL.fetch_add(1,Ordering::Relaxed)));
        fs::create_dir_all(&root).unwrap();
        let dir = root.join("cache");
        let settings = root.join("preferences.json");
        let cache = FrameCache::new(dir.clone(), settings.clone());
        let source=root.join("source.raw");fs::write(&source,b"source").unwrap();
        let d=json!({"kind":"print","sources":[source],"configuration":{"film":"a","display":"srgb"}});
        let a=key(&d,"engine-a").unwrap();assert_ne!(a,key(&d,"engine-b").unwrap());
        let camera=json!({"kind":"original","sources":[source],"configuration":{"embeddedCameraPreview":true,"longEdge":2048}});
        assert_eq!(key(&camera,"engine-a").unwrap(),key(&camera,"engine-b").unwrap());
        let metadata=json!({"image":{"width":2,"height":2,"format":"rgba16","colorSpace":"sRGB"},"geometry":{"rotation":0}});
        assert!(cache.store(&a,&metadata,&[17;32],"print").unwrap());
        let reopened = FrameCache::new(dir.clone(), settings);
        assert_eq!(reopened.load(&a).unwrap().unwrap(),(metadata.clone(),vec![17;32]));
        fs::write(dir.join("unrelated.txt"),b"keep").unwrap();
        let mtime = UNIX_EPOCH + std::time::Duration::from_secs(1_700_000_000);
        let restore_mtime = || std::fs::File::options().write(true).open(&source).unwrap()
            .set_times(std::fs::FileTimes::new().set_modified(mtime)).unwrap();
        restore_mtime();
        let before = key(&d, "engine-a").unwrap();
        let changed = vec![b'!'; source.metadata().unwrap().len() as usize];
        std::thread::sleep(std::time::Duration::from_millis(20));
        fs::write(&source, changed).unwrap();
        restore_mtime();
        assert_ne!(before, key(&d, "engine-a").unwrap());
        fs::write(dir.join(format!("{a}.spfc")),b"SPFC\xff\xff\xff\xff\xff\xff\xff\xff").unwrap();
        assert!(cache.load(&a).unwrap().is_none());assert!(!dir.join(format!("{a}.spfc")).exists());
        cache.configure(600).unwrap();
        for i in 0..8{let k=digest(&[i]);cache.store(&k,&metadata,&[i;32],"print").unwrap();}
        assert!(cache.status().unwrap()["bytes"].as_u64().unwrap()<=600);
        cache.clear().unwrap();assert_eq!(cache.status().unwrap()["entries"],0);
        assert_eq!(fs::read(dir.join("unrelated.txt")).unwrap(),b"keep");
        cache.configure(0).unwrap();assert!(!cache.store(&a,&metadata,&[1;32],"print").unwrap());
        assert!(cache.load("../escape").is_err());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn writing_a_frame_evicted_by_the_same_trim_is_not_a_disk_hit() {
        let root = tempfile::tempdir().unwrap();
        let cache = FrameCache::new(root.path().join("frames"), root.path().join("settings.json"));
        let metadata = json!({"image":{"width":2,"height":2,"format":"rgba8","colorSpace":"sRGB"}});
        let camera = digest(b"camera");
        let print = digest(b"print");
        assert!(cache.store(&camera, &metadata, &[1; 16], "camera").unwrap());
        cache.configure(cache.status().unwrap()["bytes"].as_u64().unwrap()).unwrap();
        let stored = cache.store(&print, &metadata, &[2; 16], "print").unwrap();
        assert!(cache.load(&camera).unwrap().is_some());
        assert!(cache.load(&print).unwrap().is_none());
        assert!(!stored);
    }

    #[test]
    fn unknown_categories_are_evictable_and_clearable() {
        let root = tempfile::tempdir().unwrap();
        let cache = FrameCache::new(root.path().join("frames"), root.path().join("settings.json"));
        let metadata = json!({"image":{"width":2,"height":2,"format":"rgba8","colorSpace":"sRGB"}});
        let key = digest(b"legacy");
        assert!(cache.store(&key, &metadata, &[1; 16], "legacy").unwrap());
        cache.configure(1).unwrap();
        assert_eq!(cache.status().unwrap()["bytes"], 0);
        cache.configure(4096).unwrap();
        assert!(cache.store(&key, &metadata, &[1; 16], "legacy").unwrap());
        cache.clear().unwrap();
        assert_eq!(cache.status().unwrap()["entries"], 0);
    }

    #[test]
    fn startup_enforces_migrated_limit_before_any_new_write() {
        let root = std::env::temp_dir().join(format!(
            "spk-cache-startup-{}-{}", std::process::id(), SERIAL.fetch_add(1, Ordering::Relaxed)
        ));
        let dir = root.join("Frames-v1");
        let settings = root.join("display-cache.json");
        let cache = FrameCache::new(dir.clone(), settings.clone());
        let metadata = json!({"image":{"width":2,"height":2,"format":"rgba8","colorSpace":"sRGB"}});
        let camera = digest(b"camera");
        let print = digest(b"print");
        cache.store(&camera, &metadata, &[1; 16], "camera").unwrap();
        let limit = cache.status().unwrap()["bytes"].as_u64().unwrap();
        cache.store(&print, &metadata, &[2; 16], "print").unwrap();
        fs::write(dir.join("settings.json"), json!({"cap_bytes":limit}).to_string()).unwrap();
        fs::write(dir.join("original.spfc"), b"keep").unwrap();
        let reopened = FrameCache::new(dir.clone(), settings.clone());
        reopened.trim_to_limit().unwrap();
        assert_eq!(reopened.status().unwrap()["bytes"], limit);
        assert!(reopened.load(&camera).unwrap().is_some());
        assert!(reopened.load(&print).unwrap().is_none());
        assert!(!settings.exists());
        assert_eq!(fs::read(dir.join("original.spfc")).unwrap(), b"keep");
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn startup_respects_disabled_custom_cache_and_leaves_default_alone() {
        let root = std::env::temp_dir().join(format!(
            "spk-cache-disabled-{}-{}", std::process::id(), SERIAL.fetch_add(1, Ordering::Relaxed)
        ));
        let dir = root.join("Frames-v1");
        let settings = root.join("display-cache.json");
        let custom = root.join("external");
        let managed = custom.join(CUSTOM_SUBDIR);
        let name = format!("{}.spfc", digest(b"old"));
        fs::create_dir_all(&managed).unwrap();
        fs::create_dir(&dir).unwrap();
        for folder in [&managed, &custom, &dir] {
            fs::write(folder.join(&name), b"old").unwrap();
        }
        fs::write(&settings, json!({"folder":custom,"cap_bytes":0}).to_string()).unwrap();
        let reopened = FrameCache::new(dir.clone(), settings);
        reopened.trim_to_limit().unwrap();
        assert_eq!(reopened.status().unwrap()["entries"], 0);
        assert!(!managed.join(&name).exists());
        assert!(custom.join(&name).exists());
        assert!(dir.join(&name).exists());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn directory_choice_preserves_the_limit_and_can_recover_from_a_missing_drive() {
        let root = std::env::temp_dir().join(format!(
            "spk-cache-location-{}-{}", std::process::id(), SERIAL.fetch_add(1, Ordering::Relaxed)
        ));
        let default_dir = root.join("default");
        let custom_folder = root.join("照片缓存");
        let settings = root.join("data").join("display-cache.json");
        fs::create_dir_all(&default_dir).unwrap();
        fs::write(default_dir.join("settings.json"), br#"{"cap_bytes":4096}"#).unwrap();
        fs::create_dir(&custom_folder).unwrap();
        fs::write(custom_folder.join("original.raw"), b"keep").unwrap();

        let cache = FrameCache::new(default_dir.clone(), settings.clone());
        let key = digest(b"frame");
        let image = json!({"image":{"width":2,"height":2,"format":"rgba8","colorSpace":"sRGB"}});
        assert!(cache.store(&key, &image, &[1; 16], "print").unwrap());
        assert!(cache.set_directory(Some(root.join("missing"))).is_err());
        assert!(cache.set_directory(Some(PathBuf::from("relative"))).is_err());
        assert!(!settings.exists());
        assert_eq!(cache.status().unwrap()["path"], json!(default_dir));

        cache.set_directory(Some(custom_folder.clone())).unwrap();
        assert!(cache.load(&key).unwrap().is_none());
        assert!(cache.store(&key, &image, &[2; 16], "print").unwrap());
        let reopened = FrameCache::new(default_dir.clone(), settings.clone());
        let status = reopened.status().unwrap();
        assert_eq!(status["path"], json!(custom_folder.join(CUSTOM_SUBDIR)));
        assert_eq!(status["cap_bytes"], 4096);
        assert_eq!(status["custom"], true);
        assert_eq!(reopened.load(&key).unwrap().unwrap().1, vec![2; 16]);
        assert!(default_dir.join(format!("{key}.spfc")).exists());
        assert_eq!(fs::read(custom_folder.join("original.raw")).unwrap(), b"keep");

        fs::rename(&custom_folder, root.join("disconnected")).unwrap();
        let reopened = FrameCache::new(default_dir.clone(), settings.clone());
        reopened.trim_to_limit().unwrap();
        let status = reopened.status().unwrap();
        assert_eq!(status["path"], json!(custom_folder.join(CUSTOM_SUBDIR)));
        assert!(status["error"].is_string());
        assert!(reopened.store(&key, &image, &[3; 16], "print").is_err());
        assert!(!custom_folder.exists());
        reopened.set_directory(None).unwrap();
        assert_eq!(reopened.load(&key).unwrap().unwrap().1, vec![1; 16]);
        let restored = FrameCache::new(default_dir.clone(), settings).status().unwrap();
        assert_eq!(restored["path"], json!(default_dir));
        assert_eq!(restored["cap_bytes"], 4096);
        assert_eq!(restored["custom"], false);
        fs::remove_dir_all(root).unwrap();
    }
}
