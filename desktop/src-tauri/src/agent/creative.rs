use super::{Failure, Workspace, photo, recipe, save};
use crate::{agent_files, catalog_db::projects, files::SidecarStore};
use base64::Engine;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{path::Path, sync::LazyLock};

pub(super) static TOOLS: LazyLock<Vec<Value>> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../../agent/project-tools.json")).expect("creative tools")
});
pub(super) fn known(name: &str) -> bool {
    TOOLS.iter().any(|t| t["name"] == name)
}

/// Only the small JSON Schema subset used by project-tools.json. Reject unknown keys at every depth.
pub(super) fn validate(s: &Value, v: &Value, key: &str) -> Result<(), Failure> {
    let bad = || Failure::refused(format!("Invalid {key}"));
    match s["type"].as_str() {
        Some("object") => {
            let fields = v.as_object().ok_or_else(bad)?;
            for field in s["required"].as_array().unwrap() {
                let field = field.as_str().unwrap();
                if !fields.contains_key(field) {
                    return Err(Failure::refused(format!("Missing {key}.{field}")));
                }
            }
            for (k, val) in fields {
                validate(&s["properties"][k], val, &format!("{key}.{k}"))?;
            }
        }
        Some("array") => {
            let items = v.as_array().ok_or_else(bad)?;
            if !(s["minItems"].as_u64().unwrap()..=s["maxItems"].as_u64().unwrap())
                .contains(&(items.len() as u64))
            {
                return Err(bad());
            }
            for (i, item) in items.iter().enumerate() {
                validate(&s["items"], item, &format!("{key}[{i}]"))?;
            }
        }
        Some("boolean") if v.is_boolean() => {}
        Some("integer") => {
            if !(s["minimum"].as_i64().unwrap()..=s["maximum"].as_i64().unwrap())
                .contains(&v.as_i64().ok_or_else(bad)?)
            {
                return Err(bad());
            }
        }
        Some("string") => {
            let value = v.as_str().ok_or_else(bad)?;
            if value.contains('\0')
                || (s["minLength"] == 1 && value.trim().is_empty())
                || s["enum"].as_array().is_some_and(|list| !list.contains(v))
            {
                return Err(bad());
            }
        }
        _ => return Err(bad()),
    }
    Ok(())
}

pub(super) fn call(ws: &mut Workspace<'_>, name: &str, a: &Value) -> Result<Value, Failure> {
    let tool = TOOLS
        .iter()
        .find(|t| t["name"] == name)
        .ok_or_else(|| Failure::refused("Unknown project tool"))?;
    validate(&tool["inputSchema"], a, "arguments")?;
    if matches!(name, "photo_versions" | "save_photo_version") {
        return versions(ws.root, name, a);
    }
    let mut body = projects::call(ws.root, name, a).map_err(Failure::refused)?;
    if name == "preview_project" {
        if ws.photo.is_none() {
            ws.photo = Some(photo::PhotoHost::start(ws.root)?);
        }
        let host = ws.photo.as_ref().unwrap();
        let result = sheet(host, &mut body, a["edge"].as_u64().unwrap_or(320) as usize);
        if host.stopped() {
            ws.photo = None;
        }
        result?;
        if a["kind"] == "outputs" {
            // The thumbnail request reads by name. Recheck the same project
            // revision and content before handing the contact sheet out.
            projects::call(ws.root, name, a).map_err(Failure::refused)?;
        }
    }
    Ok(body)
}

fn sheet(host: &photo::PhotoHost, body: &mut Value, edge: usize) -> Result<(), Failure> {
    let items = body["items"].as_array().unwrap();
    let columns = items.len().min(3);
    let width = edge * columns;
    let height = edge * items.len().div_ceil(columns);
    let mut rgb = vec![32u8; width * height * 3];
    for (index, file) in items.iter().enumerate() {
        let path = file["path"]
            .as_str()
            .ok_or_else(|| Failure::refused("Invalid project path"))?;
        if !Path::new(path).is_absolute() || !Path::new(path).is_file() {
            return Err(Failure::refused("Missing project photograph"));
        }
        let (reply, payload) = host.request_payload(
            "thumbnail",
            json!({"path":path,"long_edge":edge,"embedded_only":false}),
        )?;
        let image = &reply["image"];
        let w = image["width"].as_u64().unwrap_or(0) as usize;
        let h = image["height"].as_u64().unwrap_or(0) as usize;
        let bytes = payload.into_vec();
        if image["format"] != "rgba8"
            || w == 0
            || h == 0
            || w > edge
            || h > edge
            || bytes.len() != w * h * 4
        {
            return Err(Failure::failed(format!("Invalid thumbnail: {image}")));
        }
        let x = index % columns * edge + (edge - w) / 2;
        let y = index / columns * edge + (edge - h) / 2;
        for (i, pixel) in bytes.as_chunks::<4>().0.iter().enumerate() {
            let start = ((y + i / w) * width + x + i % w) * 3;
            rgb[start..start + 3].copy_from_slice(&pixel[..3]);
        }
    }
    let mut bytes = vec![];
    let mut encoder = png::Encoder::new(&mut bytes, width as u32, height as u32);
    encoder.set_color(png::ColorType::Rgb);
    encoder.set_depth(png::BitDepth::Eight);
    encoder
        .write_header()
        .and_then(|mut w| w.write_image_data(&rgb))
        .map_err(|e| Failure::failed(e.to_string()))?;
    body["columns"] = json!(columns);
    body["edge"] = json!(edge);
    body["contactSheet"] = json!(base64::engine::general_purpose::STANDARD.encode(bytes));
    Ok(())
}

fn active(raw: &Value) -> (&str, &str) {
    let variants = raw["variants"].as_array().map_or(&[][..], Vec::as_slice);
    let valid =
        |v: &&Value| v["recipe"].is_object() && v["id"].as_str().is_some_and(|id| !id.is_empty());
    let row = variants
        .iter()
        .filter(valid)
        .find(|v| v["id"] == raw["activeVariantId"])
        .or_else(|| variants.iter().find(valid));
    row.map_or(("original", ""), |v| {
        (
            v["id"].as_str().unwrap(),
            v["name"].as_str().unwrap_or_default(),
        )
    })
}

pub(super) fn track(
    root: &Path,
    path: &Path,
    raw: &Value,
    edit: &Value,
    out: &Value,
) -> Result<Value, String> {
    if !root.join("Catalog/catalog.sqlite").is_file() {
        return Ok(json!({
            "state": "not_applicable",
            "reason": "no_catalog",
            "readBack": {"state": "not_applicable"},
        }));
    }
    if out["kind"] != "written"
        || !out["path"]
            .as_str()
            .is_some_and(|s| Path::new(s).is_absolute())
        || ["width", "height"]
            .iter()
            .any(|k| out[k].as_u64().unwrap_or(0) == 0)
    {
        return Err("Invalid export".into());
    }
    let (id, name) = active(raw);
    let film = edit["noFilm"] != true;
    let paper = film && edit["params"]["scanFilm"] != true && out["carriesEdits"] == true;
    projects::record(
        root,
        json!({"source":path.to_string_lossy().to_lowercase(),"path":out["path"],"width":out["width"],"height":out["height"],
        "contentSha256":out["contentSha256"],
        "grade":{"id":id,"name":name,"film":film.then_some(&edit["params"]["filmStock"]),"paper":paper.then_some(&edit["params"]["printStock"])}}),
    )
}

fn revision(raw: &Value) -> String {
    base64::engine::general_purpose::URL_SAFE_NO_PAD
        .encode(Sha256::digest(raw.to_string().as_bytes()))
}
fn versions(root: &Path, name: &str, a: &Value) -> Result<Value, Failure> {
    let path = photo::absolute_photo(a["photo"].as_str().unwrap())?;
    let mut raw = photo::load_sidecar(root, &path)?;
    let mut write_outcome = None;
    if name == "save_photo_version" {
        if a["revision"] != revision(&raw) {
            return Err(Failure::refused("Stale edit. Read photo_versions again."));
        }
        change(&mut raw, a)?;
        if !agent_files::enabled(root) {
            return Err(Failure::refused("Agent access is off"));
        }
        let outcome = agent_files::save_agent_sidecar(
            root,
            &SidecarStore {
                dir: root.join("Sidecars"),
            },
            &path,
            &raw,
        )
        .map_err(Failure::refused)?;
        if outcome["state"] == "unknown" {
            return Err(Failure::failed(
                outcome["sidecar"]["error"]
                    .as_str()
                    .unwrap_or("Sidecar persistence could not be verified"),
            )
            .with_details(json!({"write": outcome})));
        }
        raw = match photo::load_sidecar(root, &path) {
            Ok(value) => value,
            Err(error) => {
                return Err(Failure::failed(error.message).with_details(json!({
                    "write": {
                        "state": "unknown",
                        "sidecar": {"state": "unknown", "readBack": false},
                        "journal": outcome["journal"].clone(),
                    }
                })));
            }
        };
        write_outcome = Some(outcome);
    }
    let list = |k: &str| -> Vec<Value> {
        raw[k]
            .as_array()
            .into_iter()
            .flatten()
            .filter(|v| v["recipe"].is_object() && v["id"].is_string())
            .map(|v| {
                let mut item = json!({"id":v["id"],"name":v["name"]});
                if k == "snapshots" {
                    item["variantId"] = v["variantId"].clone();
                    item["createdAt"] = v["createdAt"].clone();
                }
                item
            })
            .collect()
    };
    let mut variants = list("variants");
    if variants.is_empty() {
        variants.push(json!({"id":"original","name":""}));
    }
    let mut body = json!({"revision":revision(&raw),"activeVariantId":active(&raw).0,"variants":variants,"snapshots":list("snapshots")});
    if let Some(mut outcome) = write_outcome {
        outcome["preview"] = json!({"state": "skipped"});
        body["write"] = outcome;
    }
    Ok(body)
}

fn supported(raw: &Value) -> Result<(), Failure> {
    save::writable(raw)?;
    if raw
        .get("processVersion")
        .is_some_and(|v| !matches!(v.as_f64(), Some(1.0 | 2.0)))
    {
        return Err(Failure::refused("Unsupported process version"));
    }
    Ok(())
}
fn change(raw: &mut Value, a: &Value) -> Result<(), Failure> {
    supported(raw)?;
    if raw.is_null() {
        *raw = save::encode(raw, &recipe::editable(raw, &mut 1), "unprocessed");
    }
    if !raw.is_object()
        || ["variants", "snapshots"]
            .iter()
            .any(|k| raw.get(k).is_some_and(|v| !v.is_array()))
    {
        return Err(Failure::refused("Malformed photo document"));
    }
    let recipe = save::without_document_keys(raw);
    if raw["variants"].as_array().is_none_or(Vec::is_empty) {
        raw["variants"] = json!([{"id":"original","name":"","recipe":recipe}]);
    }
    let active = active(raw).0.to_owned();
    if !raw["variants"]
        .as_array()
        .unwrap()
        .iter()
        .any(|v| v["id"] == active && v["recipe"].is_object())
    {
        return Err(Failure::refused("Missing active grade"));
    }
    save::update_variant(raw);
    let action = a["action"].as_str().unwrap();
    if matches!(action, "copy" | "snapshot") {
        if a["name"].is_null() || !a["id"].is_null() {
            return Err(Failure::refused("Supply name only"));
        }
        let id = format!(
            "agent-{action}-{}",
            chrono::Utc::now().timestamp_nanos_opt().unwrap_or_default()
        );
        let mut item = json!({"id":id,"name":a["name"],"recipe":recipe});
        if action == "copy" {
            raw["activeVariantId"] = json!(id);
            raw["variants"].as_array_mut().unwrap().push(item);
        } else {
            item["createdAt"] = json!(chrono::Utc::now().to_rfc3339());
            item["variantId"] = json!(active);
            if raw["snapshots"].is_null() {
                raw["snapshots"] = json!([]);
            }
            raw["snapshots"].as_array_mut().unwrap().push(item);
        }
    } else {
        if a["id"].is_null() || !a["name"].is_null() {
            return Err(Failure::refused("Supply id only"));
        }
        let key = if action == "select" {
            "variants"
        } else {
            "snapshots"
        };
        let item = raw[key]
            .as_array()
            .into_iter()
            .flatten()
            .find(|v| v["id"] == a["id"] && v["recipe"].is_object())
            .ok_or_else(|| Failure::refused("Unknown grade or snapshot"))?;
        let target = if action == "select" {
            &item["id"]
        } else {
            &item["variantId"]
        };
        if !target.is_string()
            || !raw["variants"]
                .as_array()
                .unwrap()
                .iter()
                .any(|v| v["id"] == *target && v["recipe"].is_object())
        {
            return Err(Failure::refused("Missing snapshot grade"));
        }
        supported(&item["recipe"])?;
        let mut next = save::without_document_keys(&item["recipe"]);
        for k in ["variants", "snapshots", "source", "_spkRevision"] {
            if let Some(v) = raw.get(k) {
                next[k] = v.clone();
            }
        }
        next["activeVariantId"] = target.clone();
        save::update_variant(&mut next);
        *raw = next;
    }
    Ok(())
}
