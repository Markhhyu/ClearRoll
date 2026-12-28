//! Explicit downloads from the release's pinned pack repository. A successful
//! HTTPS request is not proof of who signed the index: verify its exact bytes
//! with the out-of-band publisher key before interpreting anything it says.

use std::collections::HashSet;
use std::io::Write;
use std::path::PathBuf;
use std::{fs, sync::Arc, time::{Duration, SystemTime, UNIX_EPOCH}};

use ed25519_dalek::{Signature, VerifyingKey};
use reqwest::{header::RETRY_AFTER, redirect::Policy, Client, Response, StatusCode, Url};
use semver::Version;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};
use tauri::{ipc::Channel, AppHandle};

use crate::packs::{self, valid_id, version_matches};
use crate::pack_install_job::{InstallControl, InstallJob, InstallProgress, ProgressStage, INSTALL_CANCELLED};

const MAX_INDEX: u64 = 4 << 20;
const MAX_PACK: u64 = 2 << 30;
const MAX_RECORDS: usize = 4096;
const DEFAULT_PACK_INDEX_URL: &str = "https://github.com/Markhhyu/ClearRoll/raw/main/packs/index.json";
const DEFAULT_PACK_INDEX_PUBLIC_KEY: &str = "9228ed2c3d44f7db3afdc00b5f6a6a0f5f7e5bd182e4732381077c1f47474025";
const GITHUB_REDIRECT_HOSTS: [&str; 4] = [
    "raw.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "objects.githubusercontent.com",
    "github-releases.githubusercontent.com",
];

struct Repository {
    index_url: Url,
    signature_url: Url,
    key: VerifyingKey,
}

fn allowed_url(origin: &Url, target: &Url) -> bool {
    target.scheme() == "https" && target.host().is_some()
        && target.origin() == origin.origin() && target.username().is_empty()
        && target.password().is_none() && target.fragment().is_none()
}

fn allowed_redirect_url(origin: &Url, target: &Url) -> bool {
    if allowed_url(origin, target) {
        return true;
    }
    if origin.scheme() == "https"
        && origin.host_str() == Some("github.com")
        && origin.port().is_none()
        && target.scheme() == "https"
        && target.port().is_none()
        && target.username().is_empty()
        && target.password().is_none()
        && target.fragment().is_none()
    {
        return target
            .host_str()
            .is_some_and(|host| GITHUB_REDIRECT_HOSTS.contains(&host));
    }
    false
}

fn hex32(s: &str) -> Option<[u8; 32]> {
    if s.len() != 64 || !s.bytes().all(|c| c.is_ascii_hexdigit()) { return None; }
    let mut bytes = [0; 32];
    for (slot, pair) in bytes.iter_mut().zip(s.as_bytes().chunks_exact(2)) {
        *slot = u8::from_str_radix(std::str::from_utf8(pair).ok()?, 16).ok()?;
    }
    Some(bytes)
}

fn repository_from(url: Option<&str>, public_key: Option<&str>) -> Result<Option<Repository>, String> {
    match (url, public_key) {
        (None, None) => Ok(None),
        (Some(url), Some(public_key)) => {
            let index_url = Url::parse(url).map_err(|_| "invalid configured pack index URL")?;
            if !allowed_url(&index_url, &index_url) || index_url.query().is_some()
                || index_url.path_segments().and_then(|mut segments| segments.next_back()) != Some("index.json")
            {
                return Err("pack repository must be a credential-free HTTPS index.json URL".into());
            }
            let signature_url = index_url.join("index.json.sig").map_err(|_| "invalid signature URL")?;
            let key = hex32(public_key).and_then(|bytes| VerifyingKey::from_bytes(&bytes).ok())
                .filter(|key| !key.is_weak()).ok_or("invalid pinned Ed25519 public key")?;
            Ok(Some(Repository { index_url, signature_url, key }))
        }
        _ => Err("pack repository needs both a URL and a pinned signing key".into()),
    }
}

fn configured_repository() -> Result<Option<Repository>, String> {
    let url = option_env!("CLEARROLL_PACK_INDEX_URL");
    let key = option_env!("CLEARROLL_PACK_INDEX_PUBLIC_KEY");
    match (url, key) {
        (None, None) => repository_from(Some(DEFAULT_PACK_INDEX_URL), Some(DEFAULT_PACK_INDEX_PUBLIC_KEY)),
        (Some(""), _) | (_, Some("")) => Ok(None),
        _ => repository_from(url, key),
    }
}

impl Repository {
    fn client(&self) -> Result<Client, String> {
        let origin = self.index_url.clone();
        Client::builder().https_only(true).referer(false)
            .timeout(Duration::from_secs(1800)).connect_timeout(Duration::from_secs(15))
            .read_timeout(Duration::from_secs(60))
            .no_gzip().no_deflate().no_brotli().no_zstd()
            .redirect(Policy::custom(move |attempt| {
                if attempt.previous().len() >= 5 || !allowed_redirect_url(&origin, attempt.url()) {
                    attempt.error("pack repository redirect is off-origin or exceeds the redirect limit")
                } else { attempt.follow() }
            }))
            .build().map_err(|e| e.to_string())
    }

    fn http_error(&self, stage: &str, response: &Response) -> String {
        // Never include a signed release URL or a private repository address.
        let host = match response.url().host_str() {
            Some(host) if host == "github.com" || GITHUB_REDIRECT_HOSTS.contains(&host) => host,
            _ => "configured repository",
        };
        format!("pack repository {stage} returned HTTP {} ({host})", response.status())
    }

    async fn metadata<F: Future<Output = reqwest::Result<Response>>>(
        &self,
        url: &Url,
        cap: u64,
        send: &mut impl FnMut(Url) -> F,
        delays: &mut impl Iterator<Item = u64>,
    ) -> Result<Vec<u8>, String> {
        if !allowed_url(&self.index_url, url) { return Err("pack download URL is off-origin".into()); }
        let stage = if url == &self.index_url { "index" } else { "signature" };
        let mut response = loop {
            let response = send(url.clone()).await.map_err(|e| format!("pack repository {stage}: {}", e.without_url()))?;
            if !allowed_redirect_url(&self.index_url, response.url()) { return Err("pack download left the configured origin".into()); }
            if response.status().is_success() { break response; }
            let error = self.http_error(stage, &response);
            if response.status() != StatusCode::SERVICE_UNAVAILABLE { return Err(error); }
            let Some(delay) = delays.next() else { return Err(error); };
            // A date, malformed hint or longer wait needs a later manual attempt.
            for value in response.headers().get_all(RETRY_AFTER) {
                let seconds = value.to_str().ok().and_then(|v| v.parse::<u64>().ok());
                if seconds.is_none_or(|s| s > delay) { return Err(error); }
            }
            drop(response);
            log::warn!(target: "packs", "{error}, retrying in {delay}s");
            tokio::time::sleep(Duration::from_secs(delay)).await;
        };
        if response.content_length().is_some_and(|length| length > cap) {
            return Err("pack repository response exceeds its byte limit".into());
        }
        let mut bytes = Vec::new();
        while let Some(chunk) = response.chunk().await.map_err(|e| format!("pack repository {stage}: {}", e.without_url()))? {
            if bytes.len() as u64 + chunk.len() as u64 > cap {
                return Err("pack repository response exceeds its byte limit".into());
            }
            bytes.extend_from_slice(&chunk);
        }
        Ok(bytes)
    }

    async fn download_to_file(
        &self,
        client: &Client,
        url: Url,
        dest: &std::path::Path,
        cap: u64,
        control: &InstallControl,
    ) -> Result<(u64, String), String> {
        if !allowed_url(&self.index_url, &url) { return Err("pack download URL is off-origin".into()); }
        let mut response = client.get(url).send().await.map_err(|e| format!("pack repository archive: {}", e.without_url()))?;
        if !allowed_redirect_url(&self.index_url, response.url()) { return Err("pack download left the configured origin".into()); }
        if !response.status().is_success() { return Err(self.http_error("archive", &response)); }
        if response.content_length().is_some_and(|length| length > cap) {
            return Err("pack repository response exceeds its byte limit".into());
        }
        if let Some(parent) = dest.parent() {
            fs::create_dir_all(parent).map_err(|e| e.to_string())?;
        }
        let mut file = fs::File::create(dest).map_err(|e| e.to_string())?;
        let mut hasher = Sha256::new();
        let mut written = 0u64;
        let mut reported = 0u64;
        while let Some(chunk) = response.chunk().await.map_err(|e| format!("pack repository archive: {}", e.without_url()))? {
            let next = written.saturating_add(chunk.len() as u64);
            if next > cap {
                return Err("pack repository response exceeds its byte limit".into());
            }
            file.write_all(&chunk).map_err(|e| e.to_string())?;
            hasher.update(&chunk);
            written = next;
            control.check()?;
            if written - reported >= 1024 * 1024 || written == cap {
                reported = written;
                control.progress(ProgressStage::Downloading, Some(reported), Some(cap))?;
            }
        }
        file.flush().map_err(|e| e.to_string())?;
        let sha = hasher.finalize().iter().map(|b| format!("{b:02x}")).collect::<String>();
        Ok((written, sha))
    }

    async fn get_index(&self, client: &Client) -> Result<RepositoryIndex, String> {
        self.get_index_with(|url| client.get(url).send()).await
    }

    async fn get_index_with<F: Future<Output = reqwest::Result<Response>>>(
        &self, mut send: impl FnMut(Url) -> F,
    ) -> Result<RepositoryIndex, String> {
        // One budget per user action, shared across both files. No detached retries:
        // cancelling the install drops the request or sleep along with this future.
        let mut delays = [1, 3].into_iter();
        let index = self.metadata(&self.index_url, MAX_INDEX, &mut send, &mut delays).await?;
        let signature = self.metadata(&self.signature_url, 64, &mut send, &mut delays).await?;
        verified_index(&index, &signature, &self.key)
    }
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct RepositoryIndex {
    schema_version: u32,
    packs: Vec<RepositoryPack>,
}

#[derive(Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RepositoryPack {
    id: String,
    name: String,
    version: String,
    kind: String,
    app: String,
    license: String,
    author: String,
    provenance: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    published_at: Option<String>,
    #[serde(skip_serializing)]
    status: String,
    #[serde(default, skip_serializing)]
    yanked: bool,
    #[serde(skip_serializing)]
    sha256: String,
    size: u64,
    #[serde(skip_serializing)]
    url: Option<String>,
}

#[derive(Serialize)]
pub struct RepositoryPacks {
    configured: bool,
    packs: Vec<RepositoryPack>,
}

fn verified_index(bytes: &[u8], signature: &[u8], key: &VerifyingKey) -> Result<RepositoryIndex, String> {
    if bytes.len() as u64 > MAX_INDEX { return Err("pack repository index is too large".into()); }
    let signature = Signature::from_slice(signature).map_err(|_| "pack repository signature must be exactly 64 bytes")?;
    key.verify_strict(bytes, &signature).map_err(|_| "pack repository signature verification failed")?;
    let index: RepositoryIndex = serde_json::from_slice(bytes).map_err(|e| format!("signed pack repository index: {e}"))?;
    if index.schema_version != 1 || index.packs.len() > MAX_RECORDS {
        return Err("unsupported or oversized pack repository index".into());
    }
    Ok(index)
}

#[cfg(test)]
fn digest(bytes: &[u8]) -> String {
    Sha256::digest(bytes).iter().map(|b| format!("{b:02x}")).collect()
}

fn verify_download_meta(actual_size: u64, actual_sha256: &str, expected_size: u64, expected_sha256: &str) -> Result<(), String> {
    if expected_size > MAX_PACK || actual_size != expected_size {
        return Err("pack download size does not match the signed repository index".into());
    }
    if !actual_sha256.eq_ignore_ascii_case(expected_sha256) {
        return Err("pack download SHA-256 does not match the signed repository index".into());
    }
    Ok(())
}

#[cfg(test)]
fn verify_archive(bytes: &[u8], size: u64, sha256: &str) -> Result<(), String> {
    verify_download_meta(bytes.len() as u64, &digest(bytes), size, sha256)
}

fn local_has_version(local: &Value, pack: &RepositoryPack, version: &Version) -> bool {
    let Some(row) = local["packs"].as_array().and_then(|rows| {
        rows.iter().find(|row| row["id"].as_str() == Some(pack.id.as_str()))
    }) else { return false; };
    let same_version = |v: &Value| v.as_str().and_then(|s| Version::parse(s).ok())
        .is_some_and(|installed| version.cmp_precedence(&installed).is_eq());
    row["ignoredVersions"].as_array().is_some_and(|versions| versions.iter().any(same_version))
        || row["installed"].as_array().is_some_and(|versions| versions.iter().any(|r| same_version(&r["version"])))
}

fn eligible_packs(index: RepositoryIndex, origin: &Url, local: &Value) -> Result<Vec<RepositoryPack>, String> {
    let app = Version::parse(env!("CARGO_PKG_VERSION")).map_err(|e| e.to_string())?;
    let mut out = Vec::new();
    let mut identities = HashSet::new();
    for pack in index.packs {
        let Ok(mut version) = Version::parse(&pack.version) else { continue; };
        if !valid_id(&pack.id) || pack.version.len() > 128 || !version.pre.is_empty() { continue; }
        version.build = semver::BuildMetadata::EMPTY;
        if !identities.insert((pack.id.clone(), version.clone())) {
            return Err("signed pack repository has duplicate pack versions".into());
        }
        let compatible = version_matches(&app, &pack.app).unwrap_or(false)
            || packs::legacy_model(&app, &pack.id, &pack.kind, &pack.version, &pack.app)
                .and_then(|pin| pin.archive) == Some(pack.sha256.as_str());
        if pack.status != "active" || pack.yanked || !compatible
            || pack.size == 0 || pack.size > MAX_PACK || hex32(&pack.sha256).is_none()
            || !matches!(pack.kind.as_str(), "profile" | "preset" | "border" | "watermark-template" | "lut" | "model")
            || !pack.url.as_ref().and_then(|url| origin.join(url).ok()).is_some_and(|url| allowed_url(origin, &url))
            || local_has_version(local, &pack, &version)
        { continue; }
        out.push((version, pack));
    }
    out.sort_unstable_by(|(a, pa), (b, pb)| pa.id.cmp(&pb.id).then_with(|| b.cmp_precedence(a)));
    Ok(out.into_iter().map(|(_, pack)| pack).collect())
}

#[tauri::command]
pub async fn pack_repository_list(app: AppHandle) -> Result<RepositoryPacks, String> {
    let Some(repo) = configured_repository()? else { return Ok(RepositoryPacks { configured: false, packs: vec![] }); };
    let root = packs::packs_root(&app)?;
    let client = repo.client()?;
    let index = repo.get_index(&client).await.map_err(|e| {
        log::warn!(target: "packs", "repository index fetch failed: {e}");
        e
    })?;
    let packs = tauri::async_runtime::spawn_blocking(move || eligible_packs(index, &repo.index_url, &packs::list(&root)?))
        .await.map_err(|e| e.to_string())??;
    Ok(RepositoryPacks { configured: true, packs })
}

#[tauri::command]
pub async fn pack_repository_install(app: AppHandle, id: String, version: String) -> Result<Value, String> {
    pack_repository_install_with_progress(app, id, version, None, None).await
}

#[tauri::command]
pub async fn pack_repository_install_tracked(
    app: AppHandle, id: String, version: String, operation_id: String, progress: Channel<InstallProgress>,
) -> Result<Value, String> {
    pack_repository_install_with_progress(app, id, version, Some(operation_id), Some(progress)).await
}

async fn pack_repository_install_with_progress(
    app: AppHandle, id: String, version: String, operation_id: Option<String>, progress: Option<Channel<InstallProgress>>,
) -> Result<Value, String> {
    let job = InstallJob::register(operation_id)?;
    if let Some(progress) = progress { job.control.set_reporter(move |update| { let _ = progress.send(update); }); }
    let id_log = id.clone();
    let ver_log = version.clone();
    log::info!(target: "packs", "repository pack install started: {id_log}@{ver_log}");
    let result = install_from_repository(app, id, version, job.control.clone()).await;
    match &result {
        Ok(_) => log::info!(target: "packs", "repository pack installed: {id_log}@{ver_log}"),
        Err(e) if e.contains("cancelled") => log::warn!(target: "packs", "repository pack install cancelled: {id_log}@{ver_log}"),
        Err(e) => log::error!(target: "packs", "repository pack install failed ({id_log}@{ver_log}): {e}"),
    }
    job.control.finish(result)
}

async fn install_from_repository(
    app: AppHandle, id: String, version: String, control: Arc<InstallControl>,
) -> Result<Value, String> {
    control.progress(ProgressStage::FetchingIndex, None, None)?;
    let repo = configured_repository()?.ok_or("no signed pack repository is configured for this build")?;
    let root = packs::packs_root(&app)?;
    let client = repo.client()?;
    let index = tokio::select! {
        biased;
        _ = control.cancelled() => return Err(INSTALL_CANCELLED.into()),
        result = repo.get_index(&client) => result?,
    };
    let origin = repo.index_url.clone();
    let check_root = root.clone();
    let pack = tauri::async_runtime::spawn_blocking(move || {
        eligible_packs(index, &origin, &packs::list(&check_root)?)?.into_iter()
            .find(|pack| pack.id == id && pack.version == version)
            .ok_or_else(|| "that pack version is not installable from the signed repository".to_string())
    }).await.map_err(|e| e.to_string())??;
    let url = repo.index_url.join(pack.url.as_deref().ok_or("signed pack has no download URL")?).map_err(|e| e.to_string())?;
    struct TempDownload(PathBuf);
    impl Drop for TempDownload {
        fn drop(&mut self) { let _ = fs::remove_file(&self.0); }
    }
    let stamp = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0);
    let temp_file = root.join(".downloads").join(format!("{}-{}-{}.part", pack.id, pack.version, stamp));
    let _temp_guard = TempDownload(temp_file.clone());
    control.progress(ProgressStage::Downloading, Some(0), Some(pack.size))?;
    let (dl_size, dl_sha) = tokio::select! {
        biased;
        _ = control.cancelled() => return Err(INSTALL_CANCELLED.into()),
        result = repo.download_to_file(&client, url, &temp_file, pack.size, &control) => result?,
    };
    let app_clone = app.clone();
    let temp_clone = temp_file.clone();
    let res = tauri::async_runtime::spawn_blocking(move || {
        control.progress(ProgressStage::Verifying, None, None)?;
        verify_download_meta(dl_size, &dl_sha, pack.size, &pack.sha256)?;
        let builtins = packs::builtin_profile_stocks(&app_clone);
        packs::install_repository_file(&root, &temp_clone, dl_size, &dl_sha, repo.index_url.as_str(), &builtins,
            (&pack.id, &pack.version, &pack.kind), &control)
    }).await.map_err(|e| e.to_string())?;
    if res.is_ok() { crate::sync_segmentation_model(&app); }
    res
}

#[cfg(test)]
mod tests {
    use super::*;
    use ed25519_dalek::{Signer, SigningKey};

    fn origin() -> Url { Url::parse("https://packs.example.invalid/index.json").unwrap() }

    fn fixture_repo() -> Repository {
        repository_from(Some(DEFAULT_PACK_INDEX_URL), Some(DEFAULT_PACK_INDEX_PUBLIC_KEY)).unwrap().unwrap()
    }

    async fn fetch(repo: &Repository, mut mock: impl FnMut(Url) -> Response) -> Result<RepositoryIndex, String> {
        repo.get_index_with(|url| std::future::ready(Ok(mock(url)))).await
    }

    fn reply(url: Url, status: u16, retry: Option<&str>, bytes: &[u8]) -> Response {
        use reqwest::ResponseBuilderExt;
        let mut builder = tauri::http::Response::builder().url(url).status(status);
        if let Some(value) = retry { builder = builder.header(RETRY_AFTER, value); }
        builder.body(bytes.to_vec()).unwrap().into()
    }

    #[tokio::test]
    async fn transient_metadata_failures_retry_only_the_failed_file_and_verify_both() {
        let repo = fixture_repo();
        let mut calls = Vec::new();
        let index = include_bytes!("../../../packs/index.json");
        let signature = include_bytes!("../../../packs/index.json.sig");
        let result = fetch(&repo, |url| {
            calls.push(url.clone());
            match calls.len() {
                1 | 3 => reply(url, 503, Some("1"), b"unavailable"),
                2 => reply(url, 200, None, index),
                4 => reply(url, 200, None, signature),
                _ => panic!("unexpected request"),
            }
        }).await.unwrap();
        assert!(!result.packs.is_empty());
        assert_eq!(calls, [repo.index_url.clone(), repo.index_url, repo.signature_url.clone(), repo.signature_url]);
    }

    #[tokio::test]
    async fn metadata_retry_budget_is_shared_and_errors_identify_the_failing_hop() {
        let repo = fixture_repo();
        let mut calls = 0;
        let error = fetch(&repo, |url| {
            calls += 1;
            if calls == 2 { return reply(url, 200, None, b"{}"); }
            assert!(calls <= 4);
            let redirected = Url::parse("https://raw.githubusercontent.com/catalog?token=private").unwrap();
            reply(redirected, 503, None, b"")
        }).await.err().unwrap();
        assert_eq!(calls, 4);
        assert_eq!(error, "pack repository signature returned HTTP 503 Service Unavailable (raw.githubusercontent.com)");
    }

    #[tokio::test]
    async fn permanent_failures_server_waits_and_untrusted_data_are_not_retried() {
        let repo = fixture_repo();
        for (status, wait) in [(404, None), (429, None), (503, Some("60")), (503, Some("Wed, 21 Oct 2037 07:28:00 GMT"))] {
            let mut calls = 0;
            let error = fetch(&repo, |url| {
                calls += 1;
                reply(url, status, wait, b"")
            }).await.err().unwrap();
            assert_eq!(calls, 1);
            assert!(error.contains(&format!("index returned HTTP {status}")));
        }
        let mut calls = 0;
        let error = fetch(&repo, |url| {
            calls += 1;
            reply(url, 200, None, &[0; 64])
        }).await.err().unwrap();
        assert_eq!(calls, 2);
        assert!(error.contains("signature verification failed"));
    }

    #[tokio::test]
    async fn dropping_the_catalog_request_cancels_its_backoff() {
        let repo = fixture_repo();
        let mut calls = 0;
        let request = fetch(&repo, |url| {
            calls += 1;
            reply(url, 503, None, b"")
        });
        assert!(tokio::time::timeout(Duration::from_millis(30), request).await.is_err());
        assert_eq!(calls, 1);
    }

    #[test]
    fn configuration_requires_a_separately_pinned_public_key() {
        let correct = "https://packs.example.invalid/catalog/index.json";
        let key = SigningKey::from_bytes(&[42; 32]).verifying_key();
        let hex = key.as_bytes().iter().map(|b| format!("{b:02x}")).collect::<String>();
        assert!(repository_from(None, None).unwrap().is_none());
        assert!(repository_from(Some(correct), None).is_err());
        assert!(repository_from(Some(correct), Some("bad-key")).is_err());
        assert!(repository_from(Some("file:///tmp/index.json"), Some(&hex)).is_err());
        let repo = repository_from(Some(correct), Some(&hex)).unwrap().unwrap();
        assert_eq!(repo.signature_url.as_str(), "https://packs.example.invalid/catalog/index.json.sig");
        assert_eq!(repo.key, key);
    }

    #[test]
    fn rejects_tampered_or_wrong_key_index_before_reading_json() {
        let key = SigningKey::from_bytes(&[22; 32]);
        let other = SigningKey::from_bytes(&[33; 32]);
        let data = br#"{"schemaVersion":1,"packs":[]}"#;
        let sig = key.sign(data).to_bytes();
        assert!(verified_index(data, &sig, &key.verifying_key()).unwrap().packs.is_empty());
        assert!(verified_index(br#"{"schemaVersion":1,"packs":[{}]}"#, &sig, &key.verifying_key()).is_err());
        assert!(verified_index(data, &sig, &other.verifying_key()).is_err());
        assert!(verified_index(data, &sig[..63], &key.verifying_key()).is_err());
    }

    struct Fixture(PathBuf);

    impl Drop for Fixture {
        fn drop(&mut self) { let _ = fs::remove_dir_all(&self.0); }
    }

    fn install_signed_fixture(id: &str, kind: &str, archive: Vec<u8>) -> Fixture {
        use serde_json::json;
        let origin = origin();
        let archive_sha = digest(&archive);
        let bytes = serde_json::to_vec(&json!({
            "schemaVersion": 1, "packs": [{
                "id": id, "name": "Fixture pack", "version": "1.0.0", "kind": kind,
                "app": ">=3 <5", "license": "CC0-1.0", "author": "Tests",
                "provenance": "estimated", "status": "active",
                "url": "fixture.zip", "sha256": archive_sha, "size": archive.len(),
            }]
        })).unwrap();
        let signing = SigningKey::from_bytes(&[43; 32]);
        let signature = signing.sign(&bytes).to_bytes();
        let index = verified_index(&bytes, &signature, &signing.verifying_key()).unwrap();
        let eligible = eligible_packs(index, &origin, &json!([])).unwrap();
        let entry = &eligible[0];
        assert!(verify_download_meta(archive.len() as u64, &digest(b"tampered"), entry.size, &entry.sha256).is_err());
        verify_download_meta(archive.len() as u64, &archive_sha, entry.size, &entry.sha256).unwrap();

        let path = std::env::temp_dir().join(format!(
            "clearroll-signed-{kind}-{}-{}", std::process::id(),
            SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos()
        ));
        fs::create_dir(&path).unwrap();
        let fixture = Fixture(path);
        let download = fixture.0.join("fixture.zip");
        let root = fixture.0.join("Packs");
        fs::write(&download, &archive).unwrap();
        packs::install_repository_file(
            &root, &download, entry.size, &entry.sha256, origin.as_str(),
            &HashSet::new(), (&entry.id, &entry.version, &entry.kind), &InstallControl::default(),
        ).unwrap();

        fixture
    }

    #[test]
    fn signed_lut_preserves_file_order_and_rechecks_installed_bytes() {
        let id = "org.example.lut";
        let cube = format!("TITLE \"signed\"\n# test\nDOMAIN_MIN -1 0 0\nLUT_3D_SIZE 17\n\
            -0.5 0.25 1.5 # origin\n1 0 0\n{}", "0 0 0\n".repeat(17usize.pow(3) - 2));
        let descriptor = br#"{"schemaVersion":1,"kind":"lut","title":"Example","input":"linear",
            "output":"srgb","domainMin":[-1,0,0],"domainMax":[1,1,1]}"#;
        let archive = packs::versioned_lut("1.0.0", cube.as_bytes(), descriptor);
        let fixture = install_signed_fixture(id, "lut", archive);
        let root = fixture.0.join("Packs");
        let read = || packs::resolve_lut(&root, id, "1.0.0");
        let bytes = read().unwrap();
        let (header, payload) = crate::framing::decode_one(&bytes).unwrap();
        assert_eq!(header["id"], id);
        assert_eq!(header["input"], "linear");
        assert_eq!(header["output"], "srgb");
        assert_eq!(header["domainMin"][0], -1.0);
        let expected = [-0.5_f32, 0.25, 1.5, 1.0, 0.0, 0.0].map(f32::to_le_bytes);
        assert_eq!(&payload[..24], expected.as_flattened());
        for file in ["files/lut.json", "files/sample.cube", "manifest.json"] {
            let path = root.join(id).join("1.0.0").join(file);
            let original = fs::read(&path).unwrap();
            let mut altered = original.clone();
            altered[0] ^= 1;
            fs::write(&path, altered).unwrap();
            assert!(read().unwrap_err().contains("mismatch"));
            fs::remove_file(&path).unwrap();
            assert!(read().is_err());
            fs::write(&path, original).unwrap();
        }
        assert_eq!(read().unwrap(), bytes);
    }

    #[test]
    fn signed_profile_install_is_visible_to_the_native_agent_registry() {
        let id = "org.example.cli-profile";
        let stock = "agent_signed_profile";
        let fixture = install_signed_fixture(id, "profile", packs::profile_fixture(id, stock));
        let root = fixture.0.join("Packs");
        let stocks = packs::active_profile_stocks(&root).unwrap();
        assert_eq!(stocks[0]["id"], stock);
        assert_eq!(stocks[0]["pack"]["id"], id);
        assert_eq!(stocks[0]["pack"]["version"], "1.0.0");
        let paths = packs::profile_roots(&root, &[packs::PackRefInput {
            id: id.into(), version: "1.0.0".into(),
        }]).unwrap();
        assert_eq!(paths.len(), 1);
        assert!(PathBuf::from(&paths[0]).join(format!("{stock}.json")).is_file());
    }

    #[test]
    fn restricts_remote_downloads_to_configured_origin() {
        let original = origin();
        for url in [
            "http://packs.example.invalid/file.zip",
            "https://elsewhere.example.invalid/file.zip",
            "https://packs.example.invalid:8080/file.zip",
            "https://someone@packs.example.invalid/file.zip",
        ] {
            assert!(!allowed_url(&original, &Url::parse(url).unwrap()));
        }
        assert!(allowed_url(&original, &original.join("packs/file.zip").unwrap()));
    }

    #[test]
    fn verifies_both_archive_size_and_digest() {
        let data = b"fixture zip bytes";
        let sha256 = digest(data);
        assert!(verify_archive(data, data.len() as u64, &sha256).is_ok());
        assert!(verify_archive(data, data.len() as u64 + 1, &sha256).unwrap_err().contains("size"));
        assert!(verify_archive(b"other archive!!!!", data.len() as u64, &sha256).unwrap_err().contains("SHA-256"));
    }

    #[test]
    fn index_never_offers_unsafe_or_unavailable_versions() {
        let pack = |version: &str| serde_json::json!({
            "id":"org.clearroll.smoke","name":"Test","version":version,"kind":"preset","app":">=3 <5",
            "license":"MIT","author":"Test","provenance":"community","status":"active",
            "sha256":"00".repeat(32),"size":100,"url":"packs/preset.zip"
        });
        let mut yanked = pack("8.0.0");
        yanked["yanked"] = true.into();
        let mut incompatible = pack("9.0.0");
        incompatible["app"] = ">=2.4 <3".into();
        let mut withdrawn = pack("10.0.0");
        withdrawn["status"] = "withdrawn".into();
        withdrawn["url"] = serde_json::Value::Null;
        let index = serde_json::from_value::<RepositoryIndex>(serde_json::json!({
            "schemaVersion":1,"packs":[pack("1.0.0"),pack("2.0.0-rc.1"),pack("3.0.0"),
                pack("4.0.0"),pack("5.0.0"),yanked,incompatible,withdrawn]
        })).unwrap();
        let local = serde_json::json!({"packs":[{"id":"org.clearroll.smoke",
            "installed":[{"version":"3.0.0+local"}],"ignoredVersions":["4.0.0"]}
        ]});
        let packs = eligible_packs(index, &origin(), &local).unwrap();
        assert_eq!(packs.iter().map(|p| p.version.as_str()).collect::<Vec<_>>(), ["5.0.0","1.0.0"]);
    }

    #[test]
    fn allows_github_release_asset_redirects_only_for_github_origin() {
        let github = Url::parse("https://github.com/Markhhyu/ClearRoll/raw/main/packs/index.json").unwrap();
        assert!(allowed_redirect_url(&github, &Url::parse("https://raw.githubusercontent.com/Markhhyu/ClearRoll/main/packs/index.json").unwrap()));
        assert!(allowed_redirect_url(&github, &Url::parse("https://release-assets.githubusercontent.com/asset/model.zip?token=abc").unwrap()));
        assert!(!allowed_redirect_url(&github, &Url::parse("https://evil.example.com/model.zip").unwrap()));
        assert!(!allowed_redirect_url(&github, &Url::parse("https://raw.githubusercontent.com:8443/a").unwrap()));
        assert!(!allowed_redirect_url(&origin(), &Url::parse("https://release-assets.githubusercontent.com/asset/model.zip").unwrap()));
    }

    #[test]
    fn default_repository_configuration_verifies_committed_pack_index() {
        let repo = configured_repository().unwrap().expect("default pack repository");
        let packs_dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("..").join("..").join("packs");
        let index_bytes = std::fs::read(packs_dir.join("index.json")).expect("packs/index.json");
        let sig_bytes = std::fs::read(packs_dir.join("index.json.sig")).expect("packs/index.json.sig");
        let index = verified_index(&index_bytes, &sig_bytes, &repo.key).expect("signature valid");
        let local = serde_json::json!({"packs":[]});
        let eligible = eligible_packs(index, &repo.index_url, &local).unwrap();
        let model = eligible.iter().find(|p| p.id == "app.spektralab.model.isnet-general-use")
            .expect("model pack in signed index");
        assert_eq!(model.kind, "model");
        assert!(model.size > 0);
        for id in ["app.clearroll.model.portrait", "app.clearroll.model.birefnet-lite", "app.clearroll.model.big-lama-fp16", "app.clearroll.model.sd15-inpaint-q8"] {
            assert!(eligible.iter().any(|p| p.id == id), "missing signed model {id}");
        }
        let mut changed = verified_index(&index_bytes, &sig_bytes, &repo.key).unwrap();
        changed.packs.retain(|p| p.id == model.id && p.version == "1.0.0");
        assert_eq!(changed.packs.len(), 1);
        changed.packs[0].sha256 = "a".repeat(64);
        assert!(eligible_packs(changed, &repo.index_url, &local).unwrap().is_empty());
    }
}
