use super::{CONTRACT, Failure, ToolOutput, binding, edit_patch, photo, render};
use crate::{
    agent_files::{self, RenderPreferences},
    files::SidecarStore,
};
use serde_json::{Value, json};
use std::path::Path;

pub(super) fn without_document_keys(raw: &Value) -> Value {
    let mut value = raw.as_object().unwrap().clone();
    for key in [
        "source",
        "_spkRevision",
        "variants",
        "activeVariantId",
        "snapshots",
    ] {
        value.shift_remove(key);
    }
    Value::Object(value)
}

pub(super) fn update_variant(saved: &mut Value) {
    let Some(variants) = saved["variants"].as_array() else {
        return;
    };
    let ids: Vec<_> = variants
        .iter()
        .filter(|variant| {
            variant["recipe"].is_object() && variant["id"].as_str().is_some_and(|id| !id.is_empty())
        })
        .filter_map(|variant| variant["id"].as_str())
        .collect();
    let Some(first) = ids.first() else {
        return;
    };
    let active = saved["activeVariantId"]
        .as_str()
        .filter(|id| ids.contains(id))
        .unwrap_or(first)
        .to_owned();
    let snapshot = without_document_keys(saved);
    saved["activeVariantId"] = json!(active);
    if let Some(variant) = saved["variants"]
        .as_array_mut()
        .unwrap()
        .iter_mut()
        .find(|variant| variant["id"] == active && variant["recipe"].is_object())
    {
        variant["recipe"] = snapshot;
        if !variant["name"].is_string() {
            variant["name"] = json!("");
        }
    }
}

pub(super) fn encode(raw: &Value, edit: &Value, state: &str) -> Value {
    let mut saved = raw
        .as_object()
        .cloned()
        .map_or_else(|| json!({}), Value::Object);
    saved.as_object_mut().unwrap().shift_remove("crop");
    saved["schemaVersion"] = json!(3);
    saved["decoder"] = json!(raw["decoder"].as_str().unwrap_or("coreimage"));
    for key in ["params", "adjustments", "decode"] {
        edit_patch::merge(&mut saved[key], &edit[key]);
    }
    // Recursive merge alone would preserve stale samples or revive a reset look.
    if let Some(pin) = edit["adjustments"].get("lookLut") {
        saved["adjustments"]["lookLut"] = pin.clone();
        if !saved["packs"].is_object() {
            saved["packs"] = json!({});
        }
        saved["packs"]["lut"] = json!({"id": pin["id"], "version": pin["version"]});
    } else if raw["adjustments"].get("lookLut").is_some() {
        saved["adjustments"]
            .as_object_mut()
            .unwrap()
            .shift_remove("lookLut");
        if let Some(packs) = saved["packs"].as_object_mut() {
            packs.shift_remove("lut");
        }
    }
    if edit["decode"]["inputColorSpaceOverride"].is_null()
        || edit["decode"]["inputColorSpaceOverride"] == "auto"
    {
        saved["decode"]
            .as_object_mut()
            .unwrap()
            .shift_remove("inputColorSpaceOverride");
    }
    if saved["adjustments"]["dodgeBurn"]
        .as_array()
        .is_some_and(Vec::is_empty)
    {
        saved["adjustments"]
            .as_object_mut()
            .unwrap()
            .shift_remove("dodgeBurn");
    }
    let geometry = &edit["geometry"];
    let mut encoded = geometry.as_object().unwrap().clone();
    let intended = encoded.shift_remove("intendedSize").unwrap_or(Value::Null);
    if intended.is_object() {
        encoded.insert(
            "intendedSize".into(),
            json!([intended["width"], intended["height"]]),
        );
    }
    if geometry["lockedRatio"].is_null() {
        encoded.shift_remove("lockedRatio");
    }
    saved["geometry"] = Value::Object(encoded);
    saved["state"] = json!({ state: {} });
    for (key, on) in [
        ("noFilm", edit["noFilm"] == true),
        (
            "border",
            edit["border"].as_str().is_some_and(|v| !v.is_empty()),
        ),
    ] {
        if on {
            saved[key] = edit[key].clone();
        } else {
            saved.as_object_mut().unwrap().shift_remove(key);
        }
    }
    if !saved["packs"].as_object().is_some_and(|v| !v.is_empty()) {
        saved.as_object_mut().unwrap().shift_remove("packs");
    }
    for key in ["heldCrop", "solvedEV", "placementNeedsFit"] {
        if saved[key].is_null() || saved[key] == false {
            saved.as_object_mut().unwrap().shift_remove(key);
        }
    }
    update_variant(&mut saved);
    saved
}

pub(super) fn persist(
    root: &Path,
    path: &Path,
    raw: &Value,
    edit: &Value,
    state: &str,
    guard: Option<(&str, &Value)>,
) -> Result<Value, Failure> {
    if !agent_files::enabled(root) {
        return Err(Failure::refused(
            "Command line and agent access is off. Enable Settings > Agents.",
        ));
    }
    if let Some((token, candidate)) = guard {
        binding::verify_token(root, path, token, candidate).map_err(Failure::refused)?;
    }
    let store = SidecarStore {
        dir: root.join("Sidecars"),
    };
    let outcome = agent_files::save_agent_sidecar(root, &store, path, &encode(raw, edit, state))
        .map_err(Failure::refused)?;
    if outcome["state"] == "unknown" {
        return Err(Failure::failed(
            outcome["sidecar"]["error"]
                .as_str()
                .unwrap_or("Sidecar persistence could not be verified"),
        )
        .with_details(json!({"write": outcome})));
    }
    Ok(outcome)
}

pub(super) fn writable(raw: &Value) -> Result<(), Failure> {
    if raw["schemaVersion"]
        .as_f64()
        .is_some_and(|version| version.fract() == 0.0 && version > 3.0)
    {
        return Err(Failure::refused(
            "Unsupported sidecar or photograph process version. Update ClearRoll to save this photograph.",
        ));
    }
    Ok(())
}

pub(super) struct PhotoTask<'a> {
    pub(super) root: &'a Path,
    pub(super) path: &'a Path,
    pub(super) info: &'a Value,
    pub(super) host: &'a photo::PhotoHost,
    pub(super) preferences: &'a RenderPreferences,
}

impl PhotoTask<'_> {
    pub(super) fn prepare(&self, raw: &Value, edit: &Value) -> Result<render::Prepared, Failure> {
        render::prepare(
            self.root,
            self.path,
            raw,
            edit,
            self.info,
            &self.host.hello(),
            self.preferences,
        )
    }

    pub(super) fn finish(
        &self,
        mut body: Value,
        request: Value,
        args: &Value,
    ) -> Result<ToolOutput, Failure> {
        if args["preview"] == false {
            body["write"]["preview"] = json!({"state": "skipped"});
            return Ok(body.into());
        }
        let preview = match render::preview(self.host, request, &json!({}), self.path) {
            Ok(preview) => preview,
            Err(error) => {
                body["write"]["preview"] = json!({
                    "state": "failed",
                    "error": error.message,
                });
                return Ok(body.into());
            }
        };
        body["write"]["preview"] = json!({
            "state": "written",
            "path": preview.path,
        });
        Ok(ToolOutput {
            body,
            preview: Some(preview),
            extra_previews: Vec::new(),
        })
    }
}

pub(super) fn apply(
    task: &PhotoTask<'_>,
    raw: &Value,
    edit: &Value,
    name: &str,
    args: &Value,
    guard_token: Option<&str>,
) -> Result<ToolOutput, Failure> {
    let (raw, mut edit, mut body, state, leaves) = if name == "edit_image" {
        let candidate = edit_patch::apply(
            task.root,
            raw,
            edit,
            &args["patch"],
            task.info,
            &task.host.hello(),
        )?;
        if let Some(token) = guard_token {
            let candidate_norm = super::candidate_norm(
                &args["patch"],
                &candidate.edit,
                &candidate.raw,
                &candidate.leaves,
            );
            binding::verify_token(task.root, task.path, token, &candidate_norm)
                .map_err(Failure::refused)?;
        }
        let leaves = candidate.leaves.clone();
        let body = json!({"written": candidate.leaves, "edit": candidate.edit});
        (candidate.raw, candidate.edit, body, "stale", Some(leaves))
    } else {
        let mut raw = raw
            .as_object()
            .cloned()
            .map_or_else(|| json!({}), Value::Object);
        let mut defaults = CONTRACT["photoDefaults"].clone();
        defaults["decode"] = edit["decode"].clone();
        for key in ["packs", "placementNeedsFit"] {
            raw.as_object_mut().unwrap().shift_remove(key);
        }
        let body = json!({"edit": defaults});
        (raw, defaults, body, "unprocessed", None)
    };
    let candidate_norm = leaves
        .as_ref()
        .map(|leaves| super::candidate_norm(&args["patch"], &edit, &raw, leaves));
    let prepared = task.prepare(&raw, &edit)?;
    edit["params"] = prepared.params;
    body["edit"] = edit.clone();
    let request = prepared.request;
    writable(&raw)?;
    render::pixels(task.host, request.clone(), 64)?;
    let guard = match (guard_token, candidate_norm.as_ref()) {
        (Some(token), Some(candidate)) => Some((token, candidate)),
        _ => None,
    };
    let outcome = persist(task.root, task.path, &raw, &edit, state, guard)?;
    body["write"] = outcome;
    task.finish(body, request, args)
}
