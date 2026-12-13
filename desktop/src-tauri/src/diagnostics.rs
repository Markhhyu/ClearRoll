//! User-controlled diagnostics. Cleanup only touches owned regular log files,
//! never a photograph, symlink or the active session; bundles are bounded ZIPs.
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::fs::{self, File, OpenOptions};
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tauri::{AppHandle, Manager, State};

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default)]
pub struct Config {
    pub level: String, pub per_node: bool, pub export_job_log: bool,
    pub days: u32, pub megabytes: u64, pub files: usize, pub directory: Option<PathBuf>,
}
impl Default for Config {
    fn default() -> Self { Self { level: "info".into(), per_node: false, export_job_log: false,
        days: 7, megabytes: 50, files: 15, directory: None } }
}
impl Config {
    fn validate(&self) -> Result<(), String> {
        if !matches!(self.level.as_str(), "error" | "info" | "debug") || !(1..=365).contains(&self.days)
            || !(10..=10_000).contains(&self.megabytes) || !(1..=500).contains(&self.files)
            || self.directory.as_ref().is_some_and(|p| !p.is_absolute()) {
            return Err("Invalid diagnostic settings".into());
        }
        if self.per_node && self.level=="error" {return Err("Per-node timings require Normal or Debug logging.".into());}
        if let Some(dir)=&self.directory { reject_link_directory(dir)?; }
        Ok(())
    }
    fn filter(&self) -> log::LevelFilter { match self.level.as_str() { "error" => log::LevelFilter::Error, "debug" => log::LevelFilter::Debug, _ => log::LevelFilter::Info } }
}
pub struct Diagnostics {
    pub config: Mutex<Config>, config_path: PathBuf,
    pub directory: PathBuf, pub prefix: String, pub cleanup_error: Mutex<Option<String>>,
    pub previous_session: Value, marker: PathBuf,
}
fn stamp() -> u128 { SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_millis() }
fn regular(path: &Path) -> Option<fs::Metadata> {
    let md = fs::symlink_metadata(path).ok()?;
    if !md.is_file() || md.file_type().is_symlink() { return None; }
    #[cfg(windows)] { use std::os::windows::fs::MetadataExt; if md.file_attributes() & 0x400 != 0 { return None; } }
    Some(md)
}
fn reject_link_directory(path:&Path)->Result<(),String> {
    if let Ok(md)=fs::symlink_metadata(path) {
        if md.file_type().is_symlink(){return Err("Log directory must not be a symbolic link.".into());}
        #[cfg(windows)] {use std::os::windows::fs::MetadataExt;if md.file_attributes()&0x400!=0{return Err("Log directory must not be a junction or reparse point.".into());}}
        if !md.is_dir(){return Err("Log directory is not a directory.".into());}
    }
    Ok(())
}
fn digits(s: &str) -> bool { !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit()) }

// tauri-plugin-log appends YYYY-MM-DD_HH-MM-SS, plus a counter when
// multiple rotations happen in one second. Never take an arbitrary suffix.
fn rotation_stamp(s: &str) -> bool {
    let Some(date) = s.get(..19) else { return false };
    let suffix = &s[19..];
    date.bytes().enumerate().all(|(i, b)| match i {
        4 | 7 | 13 | 16 => b == b'-',
        10 => b == b'_',
        _ => b.is_ascii_digit(),
    }) && (suffix.is_empty() || suffix.strip_prefix('_').is_some_and(digits))
}

fn log_files(dir: &Path) -> Vec<(PathBuf, fs::Metadata)> {
    let mut files = Vec::new();
    if let Ok(rd) = fs::read_dir(dir) { for e in rd.flatten() {
        let p = e.path(); let name = e.file_name().to_string_lossy().to_lowercase();
        let normalized = name.strip_suffix(".bak").unwrap_or(&name);
        let stem = normalized.strip_suffix(".log").unwrap_or("");
        let is_app_log = ["clearroll", "spektralab"].into_iter().any(|app_name| {
            let generated = stem.strip_prefix(&format!("{app_name}-")).is_some_and(|s| {
                let (base, rotation) = s.split_once('_').map_or((s, None), |(b, r)| (b, Some(r)));
                base.split_once('-').is_some_and(|(time, pid)| digits(time) && digits(pid))
                    && rotation.is_none_or(rotation_stamp)
            });
            let legacy = stem == app_name || stem.strip_prefix(&format!("{app_name}_")).is_some_and(rotation_stamp);
            generated || legacy
        });
        if is_app_log {
            if let Some(md) = regular(&p) { files.push((p, md)); }
        }
    } }
    files.sort_by_key(|(_, m)| std::cmp::Reverse(m.modified().unwrap_or(UNIX_EPOCH)));
    files
}
fn clean(dir: &Path, config: &Config, keeping: &str, clear: bool) -> Result<usize, String> {
    reject_link_directory(dir)?;
    let current=if keeping.is_empty(){None}else{regular(&dir.join(keeping))};
    let mut bytes = current.as_ref().map(|m|m.len()).unwrap_or(0); let mut count = usize::from(current.is_some()); let mut removed = 0;
    let now = SystemTime::now();
    for (path, md) in log_files(dir) {
        if !keeping.is_empty() && path.file_name().unwrap().to_string_lossy()==keeping { continue; }
        let old = now.duration_since(md.modified().unwrap_or(UNIX_EPOCH)).unwrap_or_default() > Duration::from_secs(u64::from(config.days) * 86400);
        count += 1; bytes += md.len();
        if clear || old || count > config.files || bytes > config.megabytes * 1_000_000 {
            fs::remove_file(&path).map_err(|e| format!("Could not remove {}: {e}", path.display()))?; removed += 1;
        }
    }
    Ok(removed)
}
pub fn initialize(app: &AppHandle) -> Result<(), Box<dyn std::error::Error>> {
    let data = crate::resolve_app_data_dir(app).map_err(std::io::Error::other)?; fs::create_dir_all(&data)?;
    let config_path = data.join("diagnostics.json");
    let config: Config = fs::read(&config_path).ok().and_then(|b| serde_json::from_slice(&b).ok())
        .filter(|c: &Config| c.validate().is_ok()).unwrap_or_default();
    let fallback = crate::resolve_app_log_dir(app).map_err(std::io::Error::other)?;
    let mut directory = config.directory.clone().unwrap_or_else(|| fallback.clone());
    let mut failure = None;
    let writable=(||->std::io::Result<()>{fs::create_dir_all(&directory)?;let p=directory.join(format!(".spk-log-probe-{}-{}",std::process::id(),stamp()));
        let f=OpenOptions::new().write(true).create_new(true).open(&p)?;drop(f);fs::remove_file(p)})();
    if let Err(e) = writable { failure = Some(format!("Log directory unavailable: {e}; using the default folder.")); directory = fallback; fs::create_dir_all(&directory)?; }
    let prefix = format!("clearroll-{}-{}", stamp(), std::process::id());
    if let Err(e) = clean(&directory, &config, "", false) { failure = Some(e); }
    let marker = data.join("diagnostic-session.json");
    let previous_session = fs::read(&marker).ok().and_then(|b| serde_json::from_slice::<Value>(&b).ok()).unwrap_or(Value::Null);
    let _ = crate::files::write_atomic(&marker, &serde_json::to_vec(&json!({"started_ms":stamp(),"clean_exit":false})).unwrap());
    app.plugin(tauri_plugin_log::Builder::new().targets([
        tauri_plugin_log::Target::new(tauri_plugin_log::TargetKind::Stdout),
        tauri_plugin_log::Target::new(tauri_plugin_log::TargetKind::Folder { path: directory.clone(), file_name: Some(prefix.clone()) })
    ]).max_file_size(4 * 1024 * 1024).rotation_strategy(tauri_plugin_log::RotationStrategy::KeepAll)
      .level(log::LevelFilter::Trace).build())?;
    log::set_max_level(config.filter());
    app.manage(Diagnostics { config: Mutex::new(config), config_path, directory, prefix,
        cleanup_error: Mutex::new(failure), previous_session, marker });
    let handle=app.clone();
    tauri::async_runtime::spawn(async move {
        let mut skipped_busy: u8 = 0;
        loop {
            tokio::time::sleep(Duration::from_secs(60)).await;
            if handle.get_webview_window("main").is_none(){break;}
            let busy = handle.try_state::<crate::AppState>().is_some_and(|s|s.host.is_busy());
            if busy && skipped_busy < 4 {
                skipped_busy += 1;
                continue;
            }
            skipped_busy = 0;
            let app=handle.clone();
            let _=tauri::async_runtime::spawn_blocking(move || {let d=app.state::<Diagnostics>();
                let cfg = d.config.lock().unwrap_or_else(|e| e.into_inner()).clone();
                let result=clean(&d.directory,&cfg,&format!("{}.log",d.prefix),false);
                *d.cleanup_error.lock().unwrap_or_else(|e| e.into_inner())=result.err();}).await;
        }
    });
    Ok(())
}
pub fn clean_exit(app: &AppHandle) {
    if let Some(d) = app.try_state::<Diagnostics>() { let _ = crate::files::write_atomic(&d.marker,
        &serde_json::to_vec(&json!({"ended_ms":stamp(),"clean_exit":true})).unwrap()); }
}
pub fn configuration(app: &AppHandle) -> Config {
    app.try_state::<Diagnostics>().map(|d| d.config.lock().unwrap_or_else(|e| e.into_inner()).clone()).unwrap_or_default()
}
fn status(d: &Diagnostics) -> Value {
    json!({"settings":d.config.lock().unwrap_or_else(|e| e.into_inner()).clone(),"directory":d.directory,
      "cleanup_error":d.cleanup_error.lock().unwrap_or_else(|e| e.into_inner()).clone(),"previous_session":d.previous_session})
}
#[tauri::command]
pub fn diagnostics_get(d: State<'_, Diagnostics>) -> Value { status(&d) }
#[tauri::command]
pub fn diagnostics_set(d: State<'_, Diagnostics>, settings: Config) -> Result<Value, String> {
    settings.validate()?;
    crate::files::write_atomic(&d.config_path, &serde_json::to_vec(&settings).map_err(|e|e.to_string())?)?;
    log::set_max_level(settings.filter()); *d.config.lock().unwrap_or_else(|e| e.into_inner()) = settings.clone();
    *d.cleanup_error.lock().unwrap_or_else(|e| e.into_inner())=clean(&d.directory,&settings,&format!("{}.log",d.prefix),false).err(); Ok(status(&d))
}
#[tauri::command]
pub fn diagnostics_clear_logs(d: State<'_, Diagnostics>) -> Result<usize, String> {
    let cfg = d.config.lock().unwrap_or_else(|e| e.into_inner()).clone();
    let result = clean(&d.directory, &cfg, &format!("{}.log",d.prefix), true);
    *d.cleanup_error.lock().unwrap_or_else(|e| e.into_inner()) = result.as_ref().err().cloned(); result
}

// Redact local file paths and image/model filenames in place so error codes,
// timings and HTTP(S) endpoints remain readable in privacy-safe bundles.
fn redact_line(line: &str) -> String {
    const EXT: &[&str] = &[
        ".arw", ".nef", ".nrw", ".cr2", ".cr3", ".crw", ".raf", ".dng", ".rw2", ".orf", ".pef",
        ".iiq", ".3fr", ".srw", ".x3f", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".exr",
        ".heic", ".heif", ".avif", ".webp", ".spektrapair", ".spektra", ".cube", ".icc",
        ".onnx", ".gguf", ".safetensors", ".xmp",
    ];
    let bytes = line.as_bytes();
    let len = bytes.len();
    let mut out = String::with_capacity(len);
    let mut i = 0;

    let is_delim = |b: u8| matches!(b, b' ' | b'\t' | b'"' | b'\'' | b',' | b';' | b')' | b']' | b'}' | b'(' | b'[' | b'{' | b'=');
    let is_url_at = |pos: usize| {
        let rest = &line[pos..];
        rest.starts_with("http://") || rest.starts_with("https://") || rest.starts_with("file://")
    };
    let is_drive_path = |pos: usize| {
        pos + 2 < len
            && bytes[pos].is_ascii_alphabetic()
            && bytes[pos + 1] == b':'
            && (bytes[pos + 2] == b'\\' || bytes[pos + 2] == b'/')
            && (pos == 0 || is_delim(bytes[pos - 1]) || bytes[pos - 1] == b':')
    };
    let is_unc_path = |pos: usize| {
        pos + 2 < len
            && bytes[pos] == b'\\'
            && bytes[pos + 1] == b'\\'
            && (pos == 0 || is_delim(bytes[pos - 1]))
    };
    let is_posix_path = |pos: usize| {
        pos + 1 < len
            && bytes[pos] == b'/'
            && !bytes[pos + 1].is_ascii_whitespace()
            && bytes[pos + 1] != b'/'
            && (pos == 0 || matches!(bytes[pos - 1], b' ' | b'\t' | b'"' | b'\'' | b'=' | b'(' | b'['))
    };

    while i < len {
        // Preserve quoted local paths as a single `<path>` token even when the path contains spaces.
        if (bytes[i] == b'"' || bytes[i] == b'\'') && i + 1 < len {
            let quote = bytes[i];
            if let Some(rel_end) = line[i + 1..].find(quote as char) {
                let inner = &line[i + 1..i + 1 + rel_end];
                let inner_low = inner.to_lowercase();
                let is_http = inner.starts_with("http://") || inner.starts_with("https://");
                let has_local_path = !is_http
                    && (inner.starts_with('/')
                        || inner.starts_with("\\\\")
                        || (inner.len() >= 3
                            && inner.as_bytes()[0].is_ascii_alphabetic()
                            && inner.as_bytes()[1] == b':'
                            && (inner.as_bytes()[2] == b'\\' || inner.as_bytes()[2] == b'/')));
                let has_file_ext = !is_http && EXT.iter().any(|e| inner_low.ends_with(e) || inner_low.contains(&format!("{e}.")));
                if has_local_path || has_file_ext {
                    out.push(quote as char);
                    out.push_str(if has_local_path { "<path>" } else { "<file>" });
                    out.push(quote as char);
                    i = i + 1 + rel_end + 1;
                    continue;
                }
            }
        }

        // Preserve http(s):// URLs intact (do not let `:/` trigger path redaction).
        if is_url_at(i) && !line[i..].starts_with("file://") {
            let mut end = i;
            while end < len && !bytes[end].is_ascii_whitespace() && !matches!(bytes[end], b'"' | b'\'' | b')' | b']' | b'}' | b',') {
                end += 1;
            }
            out.push_str(&line[i..end]);
            i = end;
            continue;
        }

        if line[i..].starts_with("file://") || is_drive_path(i) || is_unc_path(i) || is_posix_path(i) {
            // Host paths may be unquoted and contain spaces, parentheses or
            // apostrophes. Keep the error after ": " and fields after a filename.
            let mut end = i;
            while end < len {
                if matches!(bytes[end], b'"' | b'\t' | b'\r' | b'\n')
                    || (matches!(bytes[end], b':' | b',' | b';') && bytes.get(end + 1) == Some(&b' ')) {
                    break;
                }
                if bytes[end] == b' ' && EXT.iter().any(|ext| {
                    end - i >= ext.len()
                        && bytes[end - ext.len()..end].eq_ignore_ascii_case(ext.as_bytes())
                }) { break; }
                end += 1;
            }
            out.push_str("<path>");
            i = end;
            continue;
        }

        let ch = line[i..].chars().next().unwrap();
        out.push(ch);
        i += ch.len_utf8();
    }

    // Second pass: catch bare filenames (including spaces, e.g. `failed: secret name.IIQ`)
    // that carry a known photo/sidecar/model extension.
    let mut final_out = out;
    loop {
        // All EXT entries are pure ASCII. Match directly on final_out's bytes
        // with ASCII case-folding so Unicode characters whose `.to_lowercase()`
        // changes UTF-8 byte length (e.g. U+0130 `İ`, U+212A `K`) never shift
        // byte offsets and panic in `replace_range`.
        let haystack = final_out.as_bytes();
        let found = EXT.iter().filter_map(|ext| {
            let needle = ext.as_bytes();
            if haystack.len() < needle.len() {
                return None;
            }
            let mut search_from = 0;
            while search_from + needle.len() <= haystack.len() {
                let mut matched = None;
                for pos in search_from..=(haystack.len() - needle.len()) {
                    if haystack[pos] == b'.' && haystack[pos..pos + needle.len()].eq_ignore_ascii_case(needle) {
                        matched = Some(pos);
                        break;
                    }
                }
                let Some(ext_start) = matched else { break; };
                let ext_end = ext_start + needle.len();
                let boundary_after = ext_end == haystack.len()
                    || !haystack[ext_end].is_ascii_alphanumeric();
                // Skip extensions inside http(s):// URLs.
                let prefix = &final_out[..ext_start];
                let token = prefix.rfind(|c: char| c.is_whitespace()).map(|p| &prefix[p + 1..]).unwrap_or(prefix);
                let in_url = token.len() >= 7 && token.as_bytes()[..7].eq_ignore_ascii_case(b"http://")
                    || token.len() >= 8 && token.as_bytes()[..8].eq_ignore_ascii_case(b"https://");
                if boundary_after && !in_url {
                    return Some((ext_start, ext_end));
                }
                search_from = ext_end;
            }
            None
        }).min_by_key(|(s, _)| *s);

        let Some((ext_start, ext_end)) = found else { break; };
        // Walk back to the nearest hard delimiter (`:`, `=`, `"`, `'`, `(`, `[`, `,`, `;`)
        // so space-containing bare filenames like `failed: secret name.IIQ` are completely masked.
        let mut start = ext_start;
        while start > 0 {
            let b = final_out.as_bytes()[start - 1];
            if matches!(b, b':' | b'=' | b'"' | b'\'' | b'(' | b'[' | b'{' | b',' | b';' | b'\t') {
                break;
            }
            start -= 1;
        }
        while start < ext_start && final_out.as_bytes()[start] == b' ' {
            start += 1;
        }
        // `start` may only land on an ASCII delimiter+1 or 0 (always a valid UTF-8 char boundary).
        final_out.replace_range(start..ext_end, "<file>");
    }
    final_out
}

fn redact_logs(text: &str) -> String {
    text.lines().map(|line| format!("{}\n", redact_line(line))).collect()
}

fn redact_summary(value: &mut Value) {
    match value {
        Value::String(s) => *s = redact_line(s),
        Value::Array(items) => items.iter_mut().for_each(redact_summary),
        Value::Object(fields) => fields.values_mut().for_each(redact_summary),
        _ => {}
    }
}
fn crc32(bytes: &[u8]) -> u32 {
    let mut crc = !0u32;
    for &b in bytes { crc ^= u32::from(b); for _ in 0..8 { crc = (crc >> 1) ^ (0xedb88320u32 & 0u32.wrapping_sub(crc & 1)); } }
    !crc
}
fn u16le(out: &mut Vec<u8>, n: u16) { out.extend(n.to_le_bytes()); }
fn u32le(out: &mut Vec<u8>, n: u32) { out.extend(n.to_le_bytes()); }
fn zip(entries: &[(String, Vec<u8>)]) -> Vec<u8> {
    let mut out = Vec::new(); let mut central = Vec::new();
    for (name, data) in entries {
        let offset = out.len() as u32; let crc = crc32(data); let size = data.len() as u32;
        u32le(&mut out, 0x04034b50); for n in [20,0x800,0,0,33] {u16le(&mut out,n);}
        for n in [crc,size,size] {u32le(&mut out,n);} u16le(&mut out,name.len() as u16); u16le(&mut out,0); out.extend(name.as_bytes()); out.extend(data);
        u32le(&mut central,0x02014b50); for n in [20,20,0x800,0,0,33] {u16le(&mut central,n);}
        for n in [crc,size,size] {u32le(&mut central,n);} u16le(&mut central,name.len() as u16);
        for _ in 0..4 {u16le(&mut central,0);} u32le(&mut central,0); u32le(&mut central,offset); central.extend(name.as_bytes());
    }
    let start=out.len() as u32; let len=central.len() as u32; out.extend(central); u32le(&mut out,0x06054b50);
    for n in [0,0,entries.len() as u16,entries.len() as u16] {u16le(&mut out,n);}
    u32le(&mut out,len);u32le(&mut out,start);u16le(&mut out,0);out
}
fn create_whole(path: &Path, bytes: &[u8]) -> Result<(), String> {
    if path.exists() { return Err("The destination already exists; choose another file name.".into()); }
    static SERIAL:std::sync::atomic::AtomicU64=std::sync::atomic::AtomicU64::new(0);
    let serial=SERIAL.fetch_add(1,std::sync::atomic::Ordering::Relaxed);
    let tmp=path.with_extension(format!("partial-{}-{}-{serial}",std::process::id(),stamp()));
    let mut created=false;
    let result=(||->std::io::Result<()>{ let mut f=OpenOptions::new().write(true).create_new(true).open(&tmp)?;created=true; f.write_all(bytes)?;f.sync_all()?; drop(f);
        #[cfg(windows)] {
            use std::os::windows::ffi::OsStrExt;
            #[link(name="kernel32")] unsafe extern "system" { fn MoveFileW(from: *const u16, to: *const u16) -> i32; }
            let from:Vec<u16>=tmp.as_os_str().encode_wide().chain(Some(0)).collect();
            let to:Vec<u16>=path.as_os_str().encode_wide().chain(Some(0)).collect();
            if unsafe {MoveFileW(from.as_ptr(),to.as_ptr())}==0 {return Err(std::io::Error::last_os_error());}
        }
        #[cfg(not(windows))] fs::hard_link(&tmp,path)?;
        Ok(()) })();
    if created {let _=fs::remove_file(&tmp);}result.map_err(|e|e.to_string())
}
#[tauri::command]
pub async fn diagnostics_save_bundle(app: AppHandle, path: PathBuf, summary: Value, include_paths: bool) -> Result<String,String> {
    if !path.is_absolute() || path.extension().and_then(|x|x.to_str()).map(|x|x.eq_ignore_ascii_case("zip"))!=Some(true) {return Err("Choose an absolute ZIP destination.".into())}
    let mut summary = summary;
    if !include_paths { redact_summary(&mut summary); }
    let summary_bytes=serde_json::to_vec_pretty(&summary).map_err(|e|e.to_string())?;
    if summary_bytes.len()>2*1024*1024 {return Err("Diagnostic summary is too large".into())}
    let d=app.state::<Diagnostics>(); let dir=d.directory.clone(); let mut settings=serde_json::to_value(d.config.lock().unwrap().clone()).unwrap();
    let previous=d.previous_session.clone(); if !include_paths {settings["directory"]=Value::String("[omitted]".into());}
    let result_path=path.clone();
    tauri::async_runtime::spawn_blocking(move || {
        reject_link_directory(&dir)?;
        let mut entries=vec![("summary.json".into(),summary_bytes),("settings.json".into(),serde_json::to_vec_pretty(&settings).unwrap()),
            ("previous-session.json".into(),serde_json::to_vec_pretty(&previous).unwrap()),
            ("README.txt".into(),b"ClearRoll Windows diagnostics. Saved locally at the user's request; nothing uploaded. Logs: newest five owned files, last 4 MiB each. With names disabled, local paths and image filenames are redacted in place to <path>/<file> while keeping error codes and timings. No image pixels are included.\n".to_vec())];
        for (i,(p,md)) in log_files(&dir).into_iter().take(5).enumerate() {
            let mut f=File::open(&p).map_err(|e|e.to_string())?; let limit=4*1024*1024u64;
            if md.len()>limit {f.seek(SeekFrom::End(-(limit as i64))).map_err(|e|e.to_string())?;}
            let mut bytes=Vec::new(); f.take(limit).read_to_end(&mut bytes).map_err(|e|e.to_string())?;
            let text=String::from_utf8_lossy(&bytes); let body=if include_paths {text.into_owned()} else {redact_logs(&text)};
            entries.push((format!("logs/session-{}.log",i+1),body.into_bytes()));
        }
        create_whole(&path,&zip(&entries))?; Ok::<_,String>(result_path.display().to_string())
    }).await.map_err(|e|e.to_string())?
}
pub fn write_job_log(result: &Value, params: &Value, elapsed_ms: u128) -> Result<(),String> {
    let path=PathBuf::from(result["path"].as_str().ok_or("Export did not return a path")?);
    if !path.is_absolute() || regular(&path).is_none() {return Err("Export job log needs a completed output file".into())}
    let name=path.file_name().unwrap().to_string_lossy();
    let log=path.with_file_name(format!("{name}.job-{}.json",stamp()));
    let bytes=serde_json::to_vec_pretty(&json!({"completed_ms":stamp(),"elapsed_ms":elapsed_ms,"request":params,"result":result})).map_err(|e|e.to_string())?;
    if bytes.len()>2*1024*1024{return Err("Export job log is too large".into())}
    create_whole(&log,&bytes)
}

pub fn read_recent_logs(dir: &Path, max_lines: usize) -> Result<Value, String> {
    reject_link_directory(dir)?;
    let files = log_files(dir);
    let Some((path, md)) = files.into_iter().next() else {
        return Ok(json!({
            "file": Value::Null,
            "directory": dir,
            "lineCount": 0,
            "lines": [],
        }));
    };
    let mut f = File::open(&path).map_err(|e| e.to_string())?;
    let limit = 256 * 1024u64;
    if md.len() > limit {
        f.seek(SeekFrom::End(-(limit as i64))).map_err(|e| e.to_string())?;
    }
    let mut bytes = Vec::new();
    f.take(limit).read_to_end(&mut bytes).map_err(|e| e.to_string())?;
    let text = String::from_utf8_lossy(&bytes);
    let keep = max_lines.clamp(1, 2000);
    let all_lines: Vec<&str> = text.lines().collect();
    let start = all_lines.len().saturating_sub(keep);
    let tail: Vec<String> = all_lines[start..].iter().map(|s| (*s).to_owned()).collect();
    let name = path.file_name().map(|n| n.to_string_lossy().into_owned());
    Ok(json!({
        "file": name,
        "directory": dir,
        "lineCount": tail.len(),
        "lines": tail,
    }))
}

#[cfg(test)] mod tests {
    use super::*;
    fn dir()->PathBuf { static N:std::sync::atomic::AtomicU64=std::sync::atomic::AtomicU64::new(0); let n=N.fetch_add(1,std::sync::atomic::Ordering::Relaxed);
        let d=std::env::temp_dir().join(format!("spk-diag-{}-{}-{n}",std::process::id(),stamp()));fs::create_dir_all(&d).unwrap();d }
    #[test] fn cleanup_preserves_foreign_files_and_current_session() {
        let d=dir(); for n in ["clearroll-1000-1.log","spektralab-999-1.log","clearroll-1001-1.log","photo.nef","other.log","clearroll-not-owned.log"] {fs::write(d.join(n),b"test").unwrap();}
        assert_eq!(clean(&d,&Config::default(),"clearroll-1001-1.log",true).unwrap(),2);
        for n in ["clearroll-1001-1.log","photo.nef","other.log","clearroll-not-owned.log"] {assert!(d.join(n).exists());}fs::remove_dir_all(d).unwrap();
    }
    #[test] fn zip_crc_and_no_clobber() {
        assert_eq!(crc32(b"123456789"),0xcbf43926);
        let z=zip(&[("hello.txt".into(),b"hello world".to_vec()),("中文.json".into(),b"{}".to_vec())]);
        assert_eq!(&z[0..4],b"PK\x03\x04");assert_eq!(&z[z.len()-22..z.len()-18],b"PK\x05\x06");
        let d=dir();let p=d.join("test.zip");create_whole(&p,&z).unwrap();assert!(create_whole(&p,b"bad").is_err());assert_eq!(fs::read(&p).unwrap(),z);
        if let Some(target)=std::env::var_os("CLEARROLL_DIAGNOSTIC_TEST_ZIP").or_else(||std::env::var_os("SPEKTRALAB_DIAGNOSTIC_TEST_ZIP")) {fs::write(target,&z).unwrap();}fs::remove_dir_all(d).unwrap();
    }
    #[test] fn disabled_names_redact_paths_in_place_and_preserve_errors() {
        let redacted = redact_logs(
            "GPU ready\n\
             opening D:/照片/foo.NEF\n\
             failed: secret name.IIQ\n\
             path=\"/home/me/photo.jpg\"\n\
             open failed (decode_error): D:\\Photos\\Roll1\\IMG_0001.ARW\n\
             pack fetch https://github.com/Markhhyu/ClearRoll/releases/latest failed (503)\n\
             render 250 ms",
        );
        assert!(!redacted.contains("照片") && !redacted.contains("secret") && !redacted.contains("home") && !redacted.contains("Roll1") && !redacted.contains("IMG_0001"));
        assert!(redacted.contains("opening <path>"));
        assert!(redacted.contains("failed: <file>"));
        assert!(redacted.contains("path=\"<path>\""));
        assert!(redacted.contains("open failed (decode_error): <path>"));
        assert!(redacted.contains("https://github.com/Markhhyu/ClearRoll/releases/latest failed (503)"));
        assert!(redacted.contains("render 250 ms"));
    }
    #[test]
    fn unrelated_log_suffixes_are_neither_bundled_nor_cleaned() {
        let root = tempfile::tempdir().unwrap();
        let names = [
            "clearroll-123-456_family.log", "spektralab-1-2_2026-12-11_10-00-00_notes.log",
            "clearroll-123-456_2026-12-11_10-00-00_2.log", "spektralab-1-2.log.bak",
        ];
        for name in names { fs::write(root.path().join(name), b"test").unwrap(); }
        assert_eq!(log_files(root.path()).len(), 2);
        assert_eq!(clean(root.path(), &Config::default(), "", true).unwrap(), 2);
        for name in &names[..2] { assert!(root.path().join(name).is_file()); }
    }

    #[test]
    fn redaction_handles_unquoted_folders_and_sidecars() {
        for line in [
            r"open D:\Users\Lab Guest\PRIVATE_FOLDER\output folder: io_error",
            r"open \\server\Lab Guest\PRIVATE_FOLDER\edit: io_error",
            "open /home/Lab Guest/PRIVATE_FOLDER/output: io_error",
            "sidecar: PRIVATE_FOLDER.xmp: io_error",
        ] {
            let safe = redact_line(line);
            assert!(!safe.contains("PRIVATE_FOLDER") && !safe.contains("Guest"), "{safe}");
            assert!(safe.contains("io_error"), "{safe}");
        }
    }
    #[test]
    fn private_summary_redacts_nested_strings_without_losing_metrics() {
        let mut summary = json!({"events":[{"detail":"failed: E:/Lab Guest/private.ARW 80 ms","ms":80}],"gpu":"RTX 4070"});
        redact_summary(&mut summary);
        assert_eq!(summary["events"][0]["detail"], "failed: <path> 80 ms");
        assert_eq!(summary["events"][0]["ms"], 80);
        assert_eq!(summary["gpu"], "RTX 4070");
    }
    #[test] fn invalid_settings_rejected() {let mut c=Config::default();assert!(c.validate().is_ok());c.files=0;assert!(c.validate().is_err());}
    #[test] fn old_rotations_and_bak_are_evicted_but_active_file_survives() {
        let d=dir();let current="clearroll-1001-1.log";
        for n in [current,"clearroll-1001-1_2026-10-18_01-00-00.log","clearroll-1001-1_2026-10-18_01-00-00.log.bak","clearroll-1000-1.log"]{fs::write(d.join(n),b"log").unwrap();}
        let c=Config{files:1,..Config::default()};assert_eq!(clean(&d,&c,current,false).unwrap(),3);assert!(d.join(current).exists());fs::remove_dir_all(d).unwrap();
    }
    #[test] fn export_job_log_requires_completed_file_and_preserves_pixels() {
        let d=dir();let p=d.join("output.tiff");let result=json!({"path":p,"width":2,"height":1});
        assert!(write_job_log(&result,&json!({}),42).is_err());fs::write(&p,b"pixels").unwrap();
        write_job_log(&result,&json!({"source_path":"input.NEF","quality":92}),42).unwrap();
        let logs:Vec<_>=fs::read_dir(&d).unwrap().flatten().filter(|e|e.file_name().to_string_lossy().contains(".job-")).collect();
        assert_eq!(logs.len(),1);let job:Value=serde_json::from_slice(&fs::read(logs[0].path()).unwrap()).unwrap();
        assert_eq!(job["elapsed_ms"],42);assert_eq!(job["request"]["quality"],92);assert_eq!(fs::read(&p).unwrap(),b"pixels");fs::remove_dir_all(d).unwrap();
    }
    #[test] fn read_recent_logs_returns_newest_tail() {
        let d = dir();
        let empty = read_recent_logs(&d, 50).unwrap();
        assert_eq!(empty["lineCount"], 0);
        assert!(empty["file"].is_null());
        fs::write(d.join("spektralab-1000-1.log"), b"old1\nold2\n").unwrap();
        std::thread::sleep(Duration::from_millis(25));
        fs::write(d.join("clearroll-1002-1.log"), b"line1\nline2\nline3\nline4\n").unwrap();
        let tail = read_recent_logs(&d, 2).unwrap();
        assert_eq!(tail["file"], "clearroll-1002-1.log");
        assert_eq!(tail["lineCount"], 2);
        assert_eq!(tail["lines"], json!(["line3", "line4"]));
        fs::remove_dir_all(d).unwrap();
    }
    #[test] fn redact_line_handles_unicode_case_length_changes_without_panicking() {
        // U+0130 `İ` (2 -> 3 UTF-8 bytes on .to_lowercase()), U+023A `Ⱥ` (2 -> 3),
        // U+212A `K` (3 -> 1) previously shifted byte offsets and panicked in replace_range.
        for sample in ["İa.jpg", "failed: İstanbul photo.ARW", "Ⱥ_roll.PNG", "temp Kfile.tiff"] {
            let redacted = redact_line(sample);
            assert!(redacted.contains("<file>"), "expected redaction for {sample:?}, got {redacted:?}");
            assert!(!redacted.contains(".jpg") && !redacted.contains(".ARW") && !redacted.contains(".PNG") && !redacted.contains(".tiff"));
        }
    }
}
