use super::{CONTRACT, Failure, frame, metadata, photo, recipe, wire::enabled};
use crate::{agent_files::RenderPreferences, files, packs, pairs};
use serde_json::{Value, json};
use std::{
    fs,
    path::{Path, PathBuf},
    sync::atomic::{AtomicU64, Ordering},
    time::{SystemTime, UNIX_EPOCH},
};

pub(super) struct Preview {
    pub(super) path: PathBuf,
    temporary: Option<PathBuf>,
}

impl Preview {
    pub(super) fn copy_to(&self, destination: &Path) -> Result<(), Failure> {
        let mut source =
            fs::File::open(&self.path).map_err(|err| Failure::failed(err.to_string()))?;
        let mut out = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(destination)
            .map_err(|err| Failure::failed(err.to_string()))?;
        if let Err(err) = std::io::copy(&mut source, &mut out) {
            drop(out);
            let _ = fs::remove_file(destination);
            return Err(Failure::failed(err.to_string()));
        }
        Ok(())
    }

    pub(super) fn target(output: &Value) -> Result<Self, Failure> {
        if let Some(path) = output.as_str() {
            return Ok(Self {
                path: photo::absolute(path)?,
                temporary: None,
            });
        }
        static SERIAL: AtomicU64 = AtomicU64::new(0);
        let stamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos();
        let serial = SERIAL.fetch_add(1, Ordering::Relaxed);
        let folder = std::env::temp_dir().join(format!(
            "clearroll-agent-{}-{stamp}-{serial}",
            std::process::id()
        ));
        fs::create_dir(&folder).map_err(|err| Failure::failed(err.to_string()))?;
        Ok(Self {
            path: folder.join("preview.jpg"),
            temporary: Some(folder),
        })
    }
}

impl Drop for Preview {
    fn drop(&mut self) {
        if let Some(folder) = &self.temporary {
            let _ = fs::remove_file(&self.path);
            let _ = fs::remove_dir(folder);
        }
    }
}

pub(super) fn stock<'a>(catalog: &'a [Value], id: &Value, pin: &Value) -> &'a Value {
    catalog
        .iter()
        .find(|s| {
            &s["id"] == id
                && (pin.is_null()
                    || s["pack"]["id"] == pin["id"] && s["pack"]["version"] == pin["version"])
        })
        .unwrap_or(&Value::Null)
}

pub(super) fn can_print(film: &Value, paper: &Value) -> bool {
    film.is_null()
        || paper.is_null()
        || enabled(&film["monochrome"]) == enabled(&paper["monochrome"])
}

pub(super) fn normalize_paper<'a>(
    params: &mut Value,
    catalog: &'a [Value],
    film: &Value,
    pin: &Value,
) -> &'a Value {
    let paper = stock(catalog, &params["printStock"], pin);
    if can_print(film, paper) {
        return paper;
    }
    let preferred = stock(catalog, &film["targetPrint"], &Value::Null);
    let default = stock(
        catalog,
        &CONTRACT["photoDefaults"]["params"]["printStock"],
        &Value::Null,
    );
    if let Some(new) = [preferred, default]
        .into_iter()
        .filter(|s| !s.is_null())
        .chain(catalog.iter().filter(|stock| stock["stage"] == "printing"))
        .find(|s| can_print(film, s))
    {
        params["printStock"] = new["id"].clone();
        return new;
    }
    paper
}

fn profile_roots(root: &Path, raw: &Value) -> Result<Vec<String>, Failure> {
    let film = &raw["packs"]["film"];
    let paper = &raw["packs"]["print"];
    let pins: Vec<packs::PackRefInput> = [film, paper]
        .iter()
        .filter_map(|pin| {
            let id = pin["id"].as_str().filter(|s| !s.is_empty())?;
            let version = pin["version"].as_str().filter(|s| !s.is_empty())?;
            Some(packs::PackRefInput {
                id: id.to_owned(),
                version: version.to_owned(),
            })
        })
        .collect();
    if pins.is_empty() {
        return Ok(Vec::new());
    }
    if let [film, paper] = pins.as_slice()
        && film.id == paper.id
        && film.version != paper.version
    {
        return Err(Failure::refused(
            "Film and paper pin different versions of the same profile pack. Re-link both in the desktop stock picker.",
        ));
    }
    let roots = packs::profile_roots(&root.join("Packs"), &pins).map_err(Failure::refused)?;
    if roots.len() != pins.len() {
        let refs: Vec<_> = pins
            .iter()
            .map(|r| format!("{} {}", r.id, r.version))
            .collect();
        return Err(Failure::failed(format!(
            "Pinned content pack unavailable: {}. Install a compatible version or re-link before exporting.",
            refs.join(", ")
        )));
    }
    Ok(roots)
}

fn process_version(sidecar: &Value, hello: &Value) -> Result<u64, Failure> {
    let refused =
        "Unsupported photograph process version. Update ClearRoll to develop this photograph.";
    let version = match sidecar.get("processVersion") {
        None => 1,
        Some(value) if value == 1 || value.as_f64() == Some(1.0) => 1,
        Some(value) if value == 2 || value.as_f64() == Some(2.0) => 2,
        _ => return Err(Failure::refused(refused)),
    };
    if !hello["process_versions"]
        .as_array()
        .map_or(version == 1, |versions| {
            versions.iter().any(|v| v == version)
        })
    {
        return Err(Failure::failed(refused));
    }
    Ok(version)
}

fn pair_snapshot(path: &Path, info: &Value, print_effects: &Value) -> Result<Value, Failure> {
    if !pairs::is_pair(path) {
        return Ok(Value::Null);
    }
    let mut pair = pairs::PairStore::load(path)
        .map_err(Failure::refused)?
        .ok_or_else(|| Failure::refused("Invalid half-frame pair document"))?;
    for side in ["left", "right"] {
        if pair[side].is_null() {
            return Err(Failure::refused(
                "Fill both half-frame holes before exporting.",
            ));
        }
        if !enabled(&info["pair_info"][side]["available"]) {
            return Err(Failure::refused(
                info["pair_info"][side]["error"]
                    .as_str()
                    .unwrap_or("A half-frame photograph cannot be read."),
            ));
        }
        let holder = json!({"decode": pair[side]["decode"], "geometry": pair[side]["geometry"]});
        let parsed = recipe::editable(&holder, &mut 1);
        pair[side]["decode"] = parsed["decode"].clone();
        pair[side]["geometry"] = parsed["geometry"].clone();
    }
    pair["printEffects"] = print_effects.clone();
    Ok(pair)
}

pub(super) struct Prepared {
    pub(super) request: Value,
    pub(super) params: Value,
}

// Keep the sidecar pin out of the adjustment payload. The host manager
// resolves the top-level pin against the workspace's verified pack registry.
fn attach_grade(request: &mut Value, mut grade: Value) {
    if let Some(pin) = grade.as_object_mut().unwrap().shift_remove("lookLut")
        && request["process_version"] == 2
        && enabled(&grade["enabled"])
        && pin["strength"]
            .as_f64()
            .is_some_and(|strength| strength > 0.0)
    {
        request["look_lut"] = pin;
    }
    request["adjustments"] = grade;
}

pub(super) fn prepare(
    root: &Path,
    path: &Path,
    raw: &Value,
    edit: &Value,
    info: &Value,
    hello: &Value,
    preferences: &RenderPreferences,
) -> Result<Prepared, Failure> {
    let version = process_version(raw, hello)?;
    let catalog = metadata::stock_catalog(root)?;
    let roots = profile_roots(root, raw)?;
    let mut p = edit["params"].clone();
    let film_pin = &raw["packs"]["film"];
    let paper_pin = &raw["packs"]["print"];
    let film = stock(&catalog, &p["filmStock"], film_pin);
    p["scanFilm"] = json!(enabled(&p["scanFilm"]) || film["type"] == "positive");
    let paper = if film_pin.is_null() && paper_pin.is_null() {
        normalize_paper(&mut p, &catalog, film, paper_pin)
    } else {
        stock(&catalog, &p["printStock"], paper_pin)
    };
    let pair = pair_snapshot(path, info, &p["printEffects"])?;
    let no_film = enabled(&edit["noFilm"]);
    if no_film && (!pair.is_null() || enabled(&p["filmEdge"]["pair"])) {
        return Err(Failure::refused(
            "Developing without film simulation is unavailable for half-frame pairs. Enable film simulation.",
        ));
    }
    if no_film
        && !hello["view_options"]
            .as_array()
            .is_some_and(|flags| flags.iter().any(|f| f == "no_film"))
    {
        return Err(Failure::refused(
            "This engine cannot develop without film simulation. Update the engine or select a film stock.",
        ));
    }
    p = if pair.is_null() {
        frame::photo_params(
            p,
            &edit["geometry"],
            info,
            film,
            preferences.recalculate_effects_after_crop,
        )
    } else {
        frame::pair_params(p, &pair, info, film)
    };
    let (geometry, source_geometry) = frame::geometry_for(edit, &p, hello);
    let mut request = json!({
        "source_path": path, "params": super::wire::encode(&p, hello, film, paper, preferences.di_blue_compensation),
        "process_version": version, "profile_roots": roots,
        "no_film": no_film, "geometry": geometry, "source_geometry": source_geometry,
    });
    attach_grade(&mut request, edit["adjustments"].clone());
    if !pair.is_null() {
        request["pair"] = pair;
    } else {
        // Private export_frame sessions consume the frozen stack directly.
        let ops = super::retouch::wire(&raw["retouch"]);
        if !ops.is_empty() {
            request["retouch"] = Value::Array(ops);
        }
        let decode = super::wire::decode(&edit["decode"], info["kind"] == "raw");
        if !decode.is_null() {
            request["decode"] = decode;
        }
    }
    super::wire::host_adjustments(&mut request["adjustments"]);
    Ok(Prepared { request, params: p })
}

pub(super) fn request(
    root: &Path,
    path: &Path,
    raw: &Value,
    edit: &Value,
    info: &Value,
    hello: &Value,
    preferences: &RenderPreferences,
) -> Result<Value, Failure> {
    Ok(prepare(root, path, raw, edit, info, hello, preferences)?.request)
}

pub(super) fn preview(
    host: &photo::PhotoHost,
    mut request: Value,
    args: &Value,
    source: &Path,
) -> Result<Preview, Failure> {
    let output = Preview::target(&args["output"])?;
    if files::standardized(&output.path)
        .to_string_lossy()
        .eq_ignore_ascii_case(&files::standardized(source).to_string_lossy())
    {
        return Err(Failure::refused(
            "The source photograph cannot be overwritten.",
        ));
    }
    request["path"] = json!(output.path);
    request["format"] = json!("jpeg");
    request["quality"] = json!(92);
    request["color_space"] = json!("srgb");
    request["long_edge"] = json!(args["long_edge"].as_u64().unwrap_or(1024));
    request["overwrite"] = json!(false);
    host.configure_retouch(&request)?;
    host.request("export_frame", request)?;
    Ok(output)
}

pub(super) fn open(host: &photo::PhotoHost, request: &Value) -> Result<String, Failure> {
    let is_pair = !request["pair"].is_null();
    let mut open = json!({
        "path": request["source_path"], "process_version": request["process_version"],
        "params": request["params"], "profile_roots": request["profile_roots"],
    });
    if is_pair {
        open["pair"] = request["pair"].clone();
    } else if let Some(decode) = request.get("decode") {
        open["decode"] = decode.clone();
    }
    let reply = host.request(if is_pair { "open_pair" } else { "open" }, open)?;
    reply["session"]
        .as_str()
        .map(str::to_owned)
        .ok_or_else(|| Failure::failed("Engine open response has no session"))
}

pub(super) fn with_session<T>(
    host: &photo::PhotoHost,
    request: &Value,
    call: impl FnOnce(&str) -> Result<T, Failure>,
) -> Result<T, Failure> {
    host.configure_retouch(request)?;
    let session = open(host, request)?;
    // Live sessions only apply pre-film brushes via retouch_sync. Keep the
    // sync inside the cleanup boundary so a failed stroke still closes them.
    let result = (|| {
        if let Some(ops) = request.get("retouch") {
            host.request("retouch_sync", json!({"session":session, "ops":ops}))?;
        }
        call(&session)
    })();
    // Dispose of the session even if the operation fails.
    let closed = host.request("close", json!({"session": session}));
    let result = result?;
    closed?;
    Ok(result)
}

pub(super) fn view(mut request: Value, session: &str, long_edge: u64) -> Value {
    request.as_object_mut().unwrap().shift_remove("retouch");
    request["session"] = json!(session);
    request["display"] = json!("srgb");
    request["tier"] = json!("preview");
    request["long_edge"] = json!(long_edge);
    request["generation"] = json!(1);
    request
}

pub(super) fn pixels(
    host: &photo::PhotoHost,
    request: Value,
    long_edge: u64,
) -> Result<(Value, super::pixels::Pixels), Failure> {
    let (reply, payload) = with_session(host, &request, |session| {
        host.request_payload("render_view", view(request.clone(), session, long_edge))
    })?;
    let pixels = super::pixels::Pixels::new(&reply["image"], payload.into_vec())?;
    Ok((reply, pixels))
}

pub(super) fn compare(
    host: &photo::PhotoHost,
    baseline: Value,
    candidate: Value,
    args: &Value,
    path: &Path,
    leaves: Vec<String>,
    edge: u64,
    token: &str,
    binding: &Value,
    verify: impl FnOnce() -> Result<(), Failure>,
) -> Result<super::ToolOutput, Failure> {
    let (baseline_result, before) = pixels(host, baseline.clone(), edge)?;
    let (candidate_result, after) = pixels(host, candidate.clone(), edge)?;
    let mut body = json!({
        "path": path, "candidateLeaves": leaves,
        "long_edge": edge,
        "token": token, "previewToken": token, "binding": binding,
        "baseline": {"timings_ms": baseline_result["timings_ms"], "analytics": before.analytics()},
        "candidate": {"timings_ms": candidate_result["timings_ms"], "analytics": after.analytics()},
        "diff": before.diff(&after),
    });
    verify()?;
    if args["preview"] == false && args["output"].is_null() && args["baseline_output"].is_null() {
        return Ok(body.into());
    }
    let use_write_image = host
        .hello()["methods"]
        .as_array()
        .is_some_and(|methods| methods.iter().any(|method| method == "write_image"));
    let mut baseline_args = args.clone();
    baseline_args["output"] = args["baseline_output"].clone();
    let mut candidate_args = args.clone();
    candidate_args["output"] = args["output"].clone();
    let baseline_preview = compare_preview(
        host,
        &before,
        &baseline_args,
        path,
        &baseline,
        edge,
        use_write_image,
    )?;
    let candidate_preview = compare_preview(
        host,
        &after,
        &candidate_args,
        path,
        &candidate,
        edge,
        use_write_image,
    )?;
    body["previews"] = json!({
        "baseline": {
            "side": "baseline", "long_edge": edge,
            "width": after_width(&before), "height": after_height(&before),
        },
        "candidate": {
            "side": "candidate", "long_edge": edge,
            "width": after_width(&after), "height": after_height(&after),
        },
    });
    // Keep temporary paths private to the transport. Preview::drop removes them.
    if candidate_preview.temporary.is_none() {
        body["preview"] = json!(candidate_preview.path);
        body["previews"]["candidate"]["path"] = json!(candidate_preview.path);
    }
    if baseline_preview.temporary.is_none() {
        body["baselinePreview"] = json!(baseline_preview.path);
        body["previews"]["baseline"]["path"] = json!(baseline_preview.path);
    }
    body["previewOrder"] = json!(["candidate", "baseline"]);
    Ok(super::ToolOutput {
        body,
        preview: Some(candidate_preview),
        extra_previews: vec![("baseline".into(), baseline_preview)],
    })
}

fn after_width(pixels: &super::pixels::Pixels) -> u64 {
    pixels.dimensions().0
}

fn after_height(pixels: &super::pixels::Pixels) -> u64 {
    pixels.dimensions().1
}

fn compare_preview(
    host: &photo::PhotoHost,
    pixels: &super::pixels::Pixels,
    args: &Value,
    source: &Path,
    request: &Value,
    edge: u64,
    use_write_image: bool,
) -> Result<Preview, Failure> {
    if !use_write_image || pixels.invalid_reason().is_some() {
        let mut output_args = args.clone();
        output_args["long_edge"] = json!(edge);
        return preview(host, request.clone(), &output_args, source);
    }
    let output = Preview::target(&args["output"])?;
    if files::standardized(&output.path)
        .to_string_lossy()
        .eq_ignore_ascii_case(&files::standardized(source).to_string_lossy())
    {
        return Err(Failure::refused(
            "The source photograph cannot be overwritten.",
        ));
    }
    let payload = pixels
        .rgba16_payload()
        .ok_or_else(|| Failure::failed("Invalid comparison pixels"))?;
    let (width, height) = pixels.dimensions();
    let reply = host.request_with_payload(
        "write_image",
        json!({
            "path": output.path,
            "format": "jpeg",
            "quality": 92,
            "color_space": "sRGB",
            "width": width,
            "height": height,
            "overwrite": false,
        }),
        payload,
        std::time::Duration::from_secs(300),
    )?;
    if reply["path"].as_str().is_none() {
        return Err(Failure::failed("The engine returned an invalid preview path"));
    }
    Ok(output)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lut_is_dispatched_only_for_enabled_positive_pv2_looks() {
        for (version, on, strength, active) in [
            (1, true, 100, false),
            (2, false, 100, false),
            (2, true, 0, false),
            (2, true, 37, true),
        ] {
            let pin = json!({"id":"example.look", "version":"1.0.0", "strength":strength});
            let mut request = json!({"process_version":version});
            attach_grade(
                &mut request,
                json!({"enabled":on,"lookLut":pin,"contrast":10}),
            );
            assert_eq!(request.get("look_lut"), active.then_some(&pin));
            assert_eq!(request["adjustments"], json!({"enabled":on,"contrast":10}));
        }
    }
}
