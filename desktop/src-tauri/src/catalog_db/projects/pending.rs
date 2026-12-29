//! Pre-registration checks accept only recent outputs of this desktop process.
//! The webview cannot supply a destination or proof to populate this list.
use super::{Value, content};
use sha2::{Digest, Sha256};
use std::{
    collections::VecDeque,
    path::Path,
    sync::Mutex,
    time::{Duration, Instant},
};

const CAPACITY: usize = 4096;
const LIFETIME: Duration = Duration::from_secs(2 * 60 * 60);
static WRITES: Mutex<VecDeque<Receipt>> = Mutex::new(VecDeque::new());

struct Receipt {
    alias: [u8; 32],
    path: [u8; 32],
    digest: String,
    expires: Instant,
}

fn remember(path: &str, digest: &str) {
    if !Path::new(path).is_absolute() || !content::valid_digest(digest) {
        return;
    }
    // Fixed-size keys keep even long Windows paths within a small memory budget.
    let alias = Sha256::digest(content::key(path).as_bytes()).into();
    let exact = Sha256::digest(path.as_bytes()).into();
    let Ok(mut writes) = WRITES.lock() else {
        return;
    };
    let now = Instant::now();
    writes.retain(|entry| entry.alias != alias && entry.expires > now);
    if writes.len() == CAPACITY {
        writes.pop_front();
    }
    writes.push_back(Receipt {
        alias,
        path: exact,
        digest: digest.to_owned(),
        expires: now + LIFETIME,
    });
}

pub(crate) fn from_host(method: &str, params: &Value, header: &Value, payload_len: usize) {
    if !matches!(method, "export_frame" | "export_cineon")
        || payload_len != 0
        || header["ok"] != true
    {
        return;
    }
    let result = &header["result"];
    let (Some(requested), Some(written), Some(digest)) = (
        params["path"].as_str(),
        result["path"].as_str(),
        result["content_sha256"].as_str(),
    ) else {
        return;
    };
    if Path::new(requested) == Path::new(written)
        && ["width", "height", "bytes"].iter().all(|field| {
            result[*field]
                .as_f64()
                .is_some_and(|n| n.fract() == 0. && (1.0..=9_007_199_254_740_991.0).contains(&n))
        })
    {
        remember(requested, digest);
    }
}

pub(crate) fn from_collage(path: &str, bytes: &[u8]) {
    let digest: String = Sha256::digest(bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    remember(path, &digest);
}

fn authorized(file: &Value) -> Option<Instant> {
    let key: [u8; 32] = Sha256::digest(file["path"].as_str()?.as_bytes()).into();
    let digest = file["contentSha256"].as_str()?;
    WRITES
        .lock()
        .ok()?
        .iter()
        .rev()
        .find(|r| r.path == key && r.digest == digest && r.expires > Instant::now())
        .map(|r| r.expires)
}

fn check(file: &Value) -> &'static str {
    let Some(grant) = authorized(file) else {
        return content::UNKNOWN;
    };
    // A later write may revoke the grant while this thread hashes the file.
    let status = content::status(file);
    if authorized(file) == Some(grant) {
        status
    } else {
        content::UNKNOWN
    }
}

#[tauri::command]
pub async fn catalog_pending_output_status(files: Vec<Value>) -> Result<Vec<&'static str>, String> {
    if files.len() > 64 {
        return Err("Invalid project output batch".into());
    }
    tauri::async_runtime::spawn_blocking(move || files.iter().map(check).collect::<Vec<_>>())
        .await
        .map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::fs;
    const HASH: &str = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";

    #[test]
    fn only_successful_exports_grant_the_exact_target_and_bytes() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("a.jpg");
        let other = dir.path().join("b.jpg");
        fs::write(&path, b"abc").unwrap();
        fs::write(&other, b"abc").unwrap();
        let file = json!({"path":path,"contentSha256":HASH});
        let header = json!({"ok":true,"result":{"path":path,"width":1,"height":1,"bytes":3,"content_sha256":HASH}});
        from_host("export_frame", &json!({"path":other}), &header, 0);
        from_host("export_frame", &file, &header, 3);
        from_host("preview_image", &file, &header, 0);
        let mut invalid = header.clone();
        invalid["result"]["bytes"] = json!(0);
        from_host("export_frame", &file, &invalid, 0);
        invalid = header.clone();
        invalid["ok"] = json!(false);
        from_host("export_frame", &file, &invalid, 0);
        assert_eq!(check(&file), "unknown");
        from_host("export_frame", &file, &header, 0);
        assert_eq!(check(&file), "matched");
        assert_eq!(
            check(&json!({"path":other,"contentSha256":HASH})),
            "unknown"
        );
        assert_eq!(
            check(&json!({"path":path,"contentSha256":"0".repeat(64)})),
            "unknown"
        );
        fs::write(&path, b"xyz").unwrap();
        assert_eq!(check(&file), "changed");
        from_collage(path.to_str().unwrap(), b"xyz");
        fs::write(&path, b"abc").unwrap();
        assert_eq!(check(&file), "unknown");
        from_host("export_cineon", &file, &header, 0);
        assert_eq!(check(&file), "matched");
        let key: [u8; 32] = Sha256::digest(path.to_str().unwrap().as_bytes()).into();
        WRITES
            .lock()
            .unwrap()
            .iter_mut()
            .find(|r| r.path == key)
            .unwrap()
            .expires = Instant::now();
        assert_eq!(check(&file), "unknown");
    }

    #[test]
    fn collage_authorizes_only_the_bytes_successfully_written() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("collage.png");
        let file = json!({"path":path,"contentSha256":HASH});
        crate::files::save_image(path.to_str().unwrap().to_owned(), "YWJj".into()).unwrap();
        assert_eq!(check(&file), "matched");
        fs::write(&path, b"another").unwrap();
        assert_eq!(check(&file), "changed");
    }
}
