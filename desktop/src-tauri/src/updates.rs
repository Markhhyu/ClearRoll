//! Windows updates. The webview can request a version, never a URL, hash or path.
use reqwest::{redirect::Policy, Client, Response, Url};
use semver::Version;
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::{
    fs::{self, File},
    io::{Read, Write},
    path::{Path, PathBuf},
    time::Duration,
};
use tauri::{ipc::Channel, AppHandle, State};

const MAX_SIZE: u64 = 1024 * 1024 * 1024;
type Result<T> = std::result::Result<T, &'static str>;
#[derive(Clone)]
struct Package {
    version: String,
    bytes: u64,
    sha: String,
}
impl Package {
    fn name(&self) -> String {
        filename(&self.version)
    }
    fn url(&self) -> String {
        format!("https://github.com/Markhhyu/ClearRoll/releases/download/v{}/{}", self.version, self.name())
    }
}
fn filename(v: &str) -> String {
    format!("ClearRoll-{v}-x64-setup.exe")
}
fn newer(v: &str, current: &str) -> bool {
    let (Ok(version), Ok(installed)) = (Version::parse(v), Version::parse(current)) else {
        return false;
    };
    version.pre.is_empty() && version.build.is_empty() && version > installed
}

fn parse(v: &str, release: &Value) -> Result<Package> {
    if release["tag_name"] != format!("v{v}") || release["draft"] != false || release["prerelease"] != false {
        return Err("release");
    }
    let a = release["assets"]
        .as_array()
        .and_then(|list| list.iter().find(|a| a["name"] == filename(v) && a["state"] == "uploaded"))
        .ok_or("release")?;
    let sha = a["digest"]
        .as_str()
        .and_then(|s| s.strip_prefix("sha256:"))
        .filter(|s| s.len() == 64 && s.bytes().all(|b| b.is_ascii_hexdigit()))
        .ok_or("integrity")?;
    let bytes = a["size"].as_u64().filter(|n| (1..=MAX_SIZE).contains(n)).ok_or("release")?;
    let package = Package { version: v.into(), bytes, sha: sha.to_ascii_lowercase() };
    if a["browser_download_url"] != package.url() {
        return Err("release");
    }
    Ok(package)
}
fn allowed(url: &Url) -> bool {
    url.scheme() == "https"
        && url.username().is_empty()
        && url.password().is_none()
        && url.port().is_none()
        && matches!(
            url.host_str(),
            Some("github.com" | "release-assets.githubusercontent.com" | "objects.githubusercontent.com")
        )
}

fn client() -> Result<Client> {
    Client::builder()
        .user_agent("ClearRoll-Desktop")
        .https_only(true)
        .referer(false)
        .connect_timeout(Duration::from_secs(12))
        .read_timeout(Duration::from_secs(45))
        .timeout(Duration::from_secs(1800))
        .redirect(Policy::custom(|a| {
            if a.previous().len() >= 4
                || !allowed(a.url())
                || a.previous().first().and_then(Url::host_str) != Some("github.com")
            {
                a.error("unexpected release redirect")
            } else {
                a.follow()
            }
        }))
        .build()
        .map_err(|_| "network")
}
async fn resolve(client: &Client, v: &str) -> Result<Package> {
    let url = format!("https://api.github.com/repos/Markhhyu/ClearRoll/releases/tags/v{v}");
    let mut response =
        client.get(url).timeout(Duration::from_secs(20)).send().await.map_err(|_| "network")?;
    if response.status() != 200 {
        return Err("network");
    }
    let mut metadata = Vec::new();
    while let Some(data) = response.chunk().await.map_err(|_| "network")? {
        if metadata.len() + data.len() > 2 * 1024 * 1024 {
            return Err("release");
        }
        metadata.extend_from_slice(&data);
    }
    parse(v, &serde_json::from_slice(&metadata).map_err(|_| "release")?)
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn regular(meta: &fs::Metadata) -> bool {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        if meta.file_attributes() & 0x400 != 0 {
            return false;
        }
    }
    !meta.is_symlink()
}
fn cache_dir(app: &AppHandle) -> Result<PathBuf> {
    let dir = crate::resolve_app_cache_dir(app).map_err(|_| "storage")?.join("Updates-v1");
    fs::create_dir_all(&dir).map_err(|_| "storage")?;
    let meta = dir.symlink_metadata().map_err(|_| "storage")?;
    if !meta.is_dir() || !regular(&meta) {
        return Err("storage");
    }
    Ok(dir)
}

// Retain the read handle until Windows accepts the launch. Deny writes and
// deletion while checking the file and handing it to the installer.
fn verified(path: &Path, p: &Package) -> Result<File> {
    if !path.symlink_metadata().is_ok_and(|m| m.is_file() && regular(&m)) {
        return Err("integrity");
    }
    let mut options = File::options();
    options.read(true);
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        options.share_mode(1);
    }
    let mut file = options.open(path).map_err(|_| "integrity")?;
    if file.metadata().map_err(|_| "integrity")?.len() != p.bytes {
        return Err("integrity");
    }
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 65536];
    loop {
        let n = file.read(&mut buf).map_err(|_| "storage")?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    if hex(&hasher.finalize()) != p.sha {
        return Err("integrity");
    }
    Ok(file)
}

// Only remove older ClearRoll installers in our own cache after a successful replacement.
fn prune_older(dir: &Path, version: &str) {
    let Ok(entries) = fs::read_dir(dir) else { return };
    for entry in entries.flatten() {
        let name = entry.file_name();
        let Some(old) =
            name.to_str().and_then(|s| s.strip_prefix("ClearRoll-")?.strip_suffix("-x64-setup.exe"))
        else {
            continue;
        };
        if newer(version, old) && entry.path().symlink_metadata().is_ok_and(|m| m.is_file() && regular(&m)) {
            let _ = fs::remove_file(entry.path());
        }
    }
}

struct Partial(PathBuf);
impl Drop for Partial {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
}

async fn save(mut response: Response, dir: &Path, p: &Package, mut progress: impl FnMut(u8)) -> Result<()> {
    if response.status() != 200 {
        return Err("network");
    }
    if response.content_length().is_some_and(|n| n != p.bytes) {
        return Err("integrity");
    }
    let partial = Partial(dir.join("download.part"));
    let _ = fs::remove_file(&partial.0);
    let mut file = File::create_new(&partial.0).map_err(|_| "storage")?;
    let mut hash = Sha256::new();
    let (mut received, mut last) = (0u64, 0);
    while let Some(chunk) = response.chunk().await.map_err(|_| "network")? {
        received += chunk.len() as u64;
        if received > p.bytes {
            return Err("integrity");
        }
        file.write_all(&chunk).map_err(|_| "storage")?;
        hash.update(&chunk);
        let percent = (received * 100 / p.bytes).min(99) as u8;
        if percent > last {
            progress(percent);
            last = percent;
        }
    }
    if received != p.bytes || hex(&hash.finalize()) != p.sha {
        return Err("integrity");
    }
    file.sync_all().map_err(|_| "storage")?;
    drop(file);
    fs::rename(&partial.0, dir.join(p.name())).map_err(|_| "storage")?;
    prune_older(dir, &p.version);
    progress(100);
    Ok(())
}

#[derive(Default)]
pub struct Updates(tokio::sync::Mutex<Option<Package>>);

#[tauri::command]
pub async fn download_update(
    app: AppHandle,
    state: State<'_, Updates>,
    version: String,
    cached_only: bool,
    progress: Channel<u8>,
) -> Result<bool> {
    if !cfg!(windows) || !newer(&version, &app.package_info().version.to_string()) {
        return Err("release");
    }
    let mut ready = state.0.try_lock().map_err(|_| "busy")?;
    let dir = cache_dir(&app)?;
    let file = dir.join(filename(&version));
    if cached_only && !file.is_file() {
        return Ok(false);
    }
    let http = client()?;
    let package = resolve(&http, &version).await?;
    if file.is_file() {
        let p = package.clone();
        if tauri::async_runtime::spawn_blocking(move || verified(&file, &p).is_ok())
            .await
            .map_err(|_| "storage")?
        {
            *ready = Some(package);
            return Ok(true);
        }
    }
    if cached_only {
        return Ok(false);
    }
    let response = http.get(package.url()).send().await.map_err(|_| "network")?;
    save(response, &dir, &package, |n| {
        let _ = progress.send(n);
    })
    .await?;
    *ready = Some(package);
    Ok(true)
}

fn handoff(dir: &Path, p: &Package, launch: impl FnOnce(&Path) -> Result<()>) -> Result<()> {
    let path = dir.join(p.name());
    let _guard = verified(&path, p)?;
    launch(&path)
}

#[cfg(windows)]
fn launch(path: &Path) -> Result<()> {
    use std::os::windows::ffi::OsStrExt;
    use std::ptr::null;
    #[link(name = "shell32")]
    unsafe extern "system" {
        fn ShellExecuteW(
            hwnd: isize,
            op: *const u16,
            file: *const u16,
            args: *const u16,
            dir: *const u16,
            show: i32,
        ) -> isize;
    }
    let file: Vec<_> = path.as_os_str().encode_wide().chain([0]).collect();
    // Open the verified local EXE with its normal interactive installation UI.
    // SAFETY: file is NUL-terminated and stays alive for the call.
    if unsafe { ShellExecuteW(0, null(), file.as_ptr(), null(), null(), 1) } > 32 {
        Ok(())
    } else {
        Err("launch")
    }
}
#[cfg(not(windows))]
fn launch(_: &Path) -> Result<()> {
    Err("launch")
}

#[tauri::command]
pub async fn install_update(app: AppHandle, state: State<'_, Updates>, version: String) -> Result<()> {
    let mut ready = state.0.try_lock().map_err(|_| "busy")?;
    let p = ready.as_ref().filter(|p| p.version == version).ok_or("integrity")?.clone();
    let dir = cache_dir(&app)?;
    tauri::async_runtime::spawn_blocking(move || handoff(&dir, &p, launch)).await.map_err(|_| "launch")??;
    *ready = None;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn asset() -> Package {
        let bytes = b"inert software update test fixture";
        Package { version: "4.0.0".into(), bytes: bytes.len() as u64, sha: hex(&Sha256::digest(bytes)) }
    }

    fn release() -> Value {
        let p = asset();
        json!({"tag_name":"v4.0.0","draft":false,"prerelease":false,"assets":[{
            "name":p.name(),"size":p.bytes,"state":"uploaded","digest":format!("sha256:{}",p.sha),
            "browser_download_url":p.url()
        }]})
    }

    #[test]
    fn only_new_official_stable_installers() {
        for v in ["3.5.0", "1.0.0", "4.0.0-rc.1", "4.0.0+other", "../4.0.0", "v4.0.0"] {
            assert!(!newer(v, "3.5.0"));
        }
        assert!(newer("4.0.0", "4.0.0-rc.1"));
        assert!(parse("4.0.0", &release()).is_ok());
        for (key, value) in
            [("draft", json!(true)), ("prerelease", json!(true)), ("tag_name", json!("v4.1.0"))]
        {
            let mut r = release();
            r[key] = value;
            assert!(parse("4.0.0", &r).is_err());
        }
        for (key, value) in [
            ("size", json!(0)),
            ("size", json!(MAX_SIZE + 1)),
            ("digest", json!("sha256:1234")),
            ("name", json!("ClearRoll-4.0.1-x64-setup.exe")),
            ("browser_download_url", json!("https://example.org/setup.exe")),
            ("state", json!("pending")),
        ] {
            let mut r = release();
            r["assets"][0][key] = value;
            assert!(parse("4.0.0", &r).is_err());
        }
        for url in [
            "http://github.com/",
            "https://github.com.evil.test/",
            "https://github.com:8443/",
            "https://other@github.com/",
            "https://example.org/",
        ] {
            assert!(!allowed(&Url::parse(url).unwrap()));
        }
        assert!(allowed(
            &Url::parse("https://release-assets.githubusercontent.com/gh/a?token=fixture").unwrap()
        ));
    }

    #[tokio::test]
    #[ignore = "opt-in check of a public ClearRoll installer; does not execute it"]
    async fn published_asset_download() {
        let version = std::env::var("CLEARROLL_TEST_RELEASE").unwrap();
        assert!(newer(&version, "0.0.0"));
        let http = client().unwrap();
        let p = resolve(&http, &version).await.unwrap();
        let response = http.get(p.url()).send().await.unwrap();
        let dir = std::env::temp_dir().join(format!("clearroll-release-test-{}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let path = dir.join(p.name());
        let result = save(response, &dir, &p, |_| {}).await.and_then(|_| verified(&path, &p).map(drop));
        if path.exists() {
            fs::remove_file(path).unwrap();
        }
        fs::remove_dir(dir).unwrap();
        result.unwrap();
        println!("Verified {} bytes sha256={}", p.bytes, p.sha);
    }

    #[tokio::test]
    async fn streamed_file_is_verified_twice_and_never_auto_started() {
        let dir = std::env::temp_dir().join(format!("clearroll-update-test-{}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let p = asset();
        let target = dir.join(p.name());
        let bytes = b"inert software update test fixture".to_vec();
        let response = |body: Vec<u8>| Response::from(tauri::http::Response::new(body));
        let mut progress = Vec::new();
        let previous = dir.join(filename("3.8.0"));
        fs::write(&previous, &bytes).unwrap();
        for bad in [vec![0; bytes.len()], vec![0; bytes.len() - 1], vec![0; bytes.len() + 1]] {
            assert_eq!(save(response(bad), &dir, &p, |_| {}).await, Err("integrity"));
            assert!(!target.exists() && !dir.join("download.part").exists());
        }
        assert!(previous.is_file());
        save(response(bytes.clone()), &dir, &p, |n| progress.push(n)).await.unwrap();
        assert!(!previous.exists());
        assert_eq!(progress.last(), Some(&100));
        assert!(verified(&target, &p).is_ok());
        assert!(handoff(&dir, &p, |path| {
            assert_eq!(path, target);
            Ok(())
        })
        .is_ok());
        fs::write(&target, vec![1; bytes.len()]).unwrap();
        assert_eq!(handoff(&dir, &p, |_| panic!("modified installer launched")), Err("integrity"));
        fs::remove_file(target).unwrap();
        fs::remove_dir(dir).unwrap();
    }
}
