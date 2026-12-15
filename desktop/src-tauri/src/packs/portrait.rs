//! The two data files used by the WebView. No code is loaded from the pack.
use super::{installed_manifest_if_usable, pack_install::sha256_hex, packs_root, read_index, text};
use serde_json::Value;
use std::{fs::File, io::Read, path::Path};
use tauri::{ipc::Response, AppHandle};

pub(super) const ID: &str = "app.clearroll.model.portrait";
const DETECTOR: &str = "files/yunet.onnx";
const LANDMARKER: &str = "files/face_landmarker.task";
const WEIGHTS: [(&str, u64, &str); 2] = [
    (
        DETECTOR,
        232589,
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    ),
    (
        LANDMARKER,
        3758596,
        "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff",
    ),
];

pub(super) fn descriptor(value: &Value) -> bool {
    value
        == &serde_json::json!({
            "task": "portrait", "backend": "web", "file": "yunet.onnx", "landmarker": "face_landmarker.task"
        })
}

pub(super) fn validate(
    id: &str,
    files: &[Value],
    license: Option<&str>,
    desc: &Value,
) -> Result<(), String> {
    let portrait = descriptor(desc);
    if portrait != (id == ID)
        || portrait != files.iter().any(|f| text(f, "path") == Some(LANDMARKER))
    {
        return Err("portrait pack identity or model pair mismatch".into());
    }
    if portrait
        && (license.is_none()
            || files.len() != 4
            || !WEIGHTS.iter().all(|&(path, size, sha)| {
                files.iter().any(|f| {
                    text(f, "path") == Some(path)
                        && f["size"] == size
                        && text(f, "sha256") == Some(sha)
                })
            }))
    {
        return Err("expected licensed YuNet and Face Landmarker weights".into());
    }
    Ok(())
}

pub(super) fn read(root: &Path, part: &str) -> Result<Vec<u8>, String> {
    let index = read_index(root)?;
    let packs = index["packs"].as_object().ok_or("missing pack index")?;
    let version = text(&index["packs"][ID], "active").ok_or("portrait pack not active")?;
    if version != "1.0.0" {
        return Err("unsupported portrait pack version".into());
    }
    let manifest = installed_manifest_if_usable(root, packs, ID, version)?;
    if text(&manifest, "kind") != Some("model") {
        return Err("expected portrait model".into());
    }
    let dir = root.join(ID).join(version);
    // Recheck activation on each use, including when the inference sessions are warm.
    let (path, size, sha) = match part {
        "active" if WEIGHTS.iter().all(|(p, _, _)| dir.join(p).is_file()) => return Ok(Vec::new()),
        "detector" => WEIGHTS[0],
        "landmarker" => WEIGHTS[1],
        _ => return Err("missing portrait part".into()),
    };
    let mut bytes = Vec::new();
    File::open(dir.join(path))
        .and_then(|f| f.take(size + 1).read_to_end(&mut bytes))
        .map_err(|e| e.to_string())?;
    if bytes.len() as u64 != size || sha256_hex(&bytes) != sha {
        return Err("portrait checksum mismatch".into());
    }
    Ok(bytes)
}

#[tauri::command]
pub async fn pack_portrait(app: AppHandle, part: String) -> Result<Response, String> {
    let root = packs_root(&app)?;
    tauri::async_runtime::spawn_blocking(move || read(&root, &part).map(Response::new))
        .await
        .map_err(|e| e.to_string())?
}
