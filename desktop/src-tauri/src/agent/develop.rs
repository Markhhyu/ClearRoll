use super::{Failure, ToolOutput, photo, render, save};
use save::PhotoTask;
use serde_json::{Value, json};

fn developed(
    task: &PhotoTask<'_>,
    request: &Value,
    operation: impl FnOnce(&str) -> Result<Value, Failure>,
) -> Result<Value, Failure> {
    render::with_session(task.host, request, |session| {
        task.host
            .request("render_view", render::view(request.clone(), session, 64))?;
        operation(session)
    })
}

pub(super) fn process(
    task: &PhotoTask<'_>,
    mut raw: Value,
    mut edit: Value,
    args: &Value,
) -> Result<ToolOutput, Failure> {
    let prepared = task.prepare(&raw, &edit)?;
    let request = prepared.request;
    let solved = developed(task, &request, |session| {
        task.host.request(
            "solve",
            json!({
                "session": session, "profile_roots": request["profile_roots"], "target": "both",
            }),
        )
    })?;
    if raw.is_null() {
        raw = json!({});
    }
    if let Some(ev) = solved["solved_params"]["exposure_compensation_ev"].as_f64() {
        raw["solvedEV"] = json!(ev);
    }
    edit["params"] = prepared.params;
    edit["params"]["yFilterShift"] = json!(0);
    edit["params"]["mFilterShift"] = json!(0);
    let body = json!({"info": task.info, "state": "processed"});
    commit(task, &raw, edit, "processed", body, args)
}

pub(super) fn latitude_request(settings: &Value) -> Value {
    json!({
        "highlight_pull_back": settings["highlightPullBack"],
        "shadow_pull_back": settings["shadowPullBack"],
        "rolloff": settings["rolloff"], "max_lift": settings["maxLift"], "norm": settings["norm"],
        "shadow_percentile": settings["shadowPercentile"], "highlight_percentile": settings["highlightPercentile"],
    })
}

pub(super) fn pair_region(pair: &Value, right: bool) -> Value {
    let spacing = if pair["onStrip"] == true {
        1.0
    } else {
        pair["spacingMM"].as_f64().unwrap_or(1.0).clamp(0.5, 2.0)
    };
    // Reference region uses the same 2400-pixel pair layout as the desktop.
    let along = 1800.0;
    let advance = (along * (18.0 + spacing) / 18.0).round();
    let total = advance + along;
    let start = if right { advance / total } else { 0.0 };
    let end = start + along / total;
    if pair["turned"] == true {
        json!([0, start, 1, end])
    } else {
        json!([start, 0, end, 1])
    }
}

fn apply_fit(mut settings: Value, fit: &Value) -> Option<Value> {
    let delta = &fit["params_delta"];
    if fit["valid"] != true
        || !delta["scene_latitude_active"].is_boolean()
        || !matches!(
            delta["scene_latitude_norm"].as_str(),
            Some("power" | "y" | "max")
        )
    {
        return None;
    }
    for (field, value) in [
        ("highlightPullBack", &fit["highlight"]["pull_back"]),
        ("shadowPullBack", &fit["shadow"]["pull_back"]),
        ("highlightKnee", &delta["scene_latitude_highlight_knee"]),
        ("highlightRoom", &delta["scene_latitude_highlight_room"]),
        ("shadowKnee", &delta["scene_latitude_shadow_knee"]),
        ("shadowRoom", &delta["scene_latitude_shadow_room"]),
        ("rolloff", &delta["scene_latitude_rolloff"]),
        ("maxLift", &delta["scene_latitude_max_lift"]),
    ] {
        value.as_f64()?;
        settings[field] = value.clone();
    }
    settings["active"] = delta["scene_latitude_active"].clone();
    settings["norm"] = delta["scene_latitude_norm"].clone();
    Some(settings)
}

pub(super) fn latitude(
    task: &PhotoTask<'_>,
    mut raw: Value,
    mut edit: Value,
    name: &str,
    args: &Value,
) -> Result<ToolOutput, Failure> {
    let prepared = task.prepare(&raw, &edit)?;
    let mut settings = prepared.params["sceneLatitude"].clone();
    if name == "place_scene" {
        settings["highlightPullBack"] = args["highlight"].clone();
        settings["shadowPullBack"] = args["shadow"].clone();
    }
    let mut measure = latitude_request(&settings);
    let request = prepared.request;
    if !request["pair"].is_null() {
        measure["region"] = pair_region(
            &request["pair"],
            prepared.params["placementIsRight"] == true,
        );
    }
    let reply =
        developed(task, &request, |session| {
            task.host.request("scene_latitude", json!({
            "session": session, "profile_roots": request["profile_roots"], "request": measure,
        }))
        })?;
    if name == "measure_latitude" {
        return Ok(reply.into());
    }
    let placed = apply_fit(settings, &reply["fit"]).ok_or_else(|| {
        Failure::refused(format!(
            "Scene Placement fit refused: {}",
            reply["fit"]["issues"]
        ))
    })?;
    edit["params"] = prepared.params;
    edit["params"]["sceneLatitude"] = placed;
    if let Some(saved) = raw.as_object_mut() {
        saved.shift_remove("placementNeedsFit");
    }
    commit(task, &raw, edit, photo::state(&raw), reply, args)
}

fn commit(
    task: &PhotoTask<'_>,
    raw: &Value,
    mut edit: Value,
    state: &str,
    mut body: Value,
    args: &Value,
) -> Result<ToolOutput, Failure> {
    let prepared = task.prepare(raw, &edit)?;
    save::writable(raw)?;
    render::pixels(task.host, prepared.request.clone(), 64)?;
    edit["params"] = prepared.params;
    let outcome = save::persist(task.root, task.path, raw, &edit, state, None)?;
    body["write"] = outcome;
    task.finish(body, prepared.request, args)
}
