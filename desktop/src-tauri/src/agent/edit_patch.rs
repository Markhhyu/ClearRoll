use super::{
    CONTRACT, Failure, frame, metadata, recipe,
    wire::{capability, enabled, n},
};
use serde_json::{Value, json};
use std::path::Path;

fn joined(values: &[Value]) -> String {
    values
        .iter()
        .map(super::protocol::display_value)
        .collect::<Vec<_>>()
        .join(", ")
}

fn in_range(value: &Value, lo: f64, hi: f64) -> bool {
    value.as_f64().is_some_and(|v| (lo..=hi).contains(&v))
}

fn number(value: &Value, path: &str, lo: f64, hi: f64) -> Result<(), Failure> {
    if in_range(value, lo, hi) {
        Ok(())
    } else {
        Err(Failure::refused(format!(
            "{path} must be number in {lo}..{hi}."
        )))
    }
}

fn masks(value: &Value, path: &str, optical: bool) -> Result<(), Failure> {
    let layers = value
        .as_array()
        .filter(|layers| layers.len() <= 16)
        .ok_or_else(|| {
            Failure::refused(format!(
                "{path} must be an array of at most 16 mask objects."
            ))
        })?;
    const COORD: [&str; 6] = ["x0", "y0", "x1", "y1", "cx", "cy"];
    const GRADE: [&str; 7] = [
        "exposure",
        "contrast",
        "saturation",
        "temperature",
        "tint",
        "highlights",
        "shadows",
    ];
    let kinds = CONTRACT["maskKinds"].as_array().unwrap();
    for (index, layer) in layers.iter().enumerate() {
        let path = format!("{path}[{index}]");
        let object = layer
            .as_object()
            .ok_or_else(|| Failure::refused(format!("{path} must be an object.")))?;
        for key in object.keys() {
            if !COORD.contains(&key.as_str())
                && !(if optical {
                    matches!(key.as_str(), "ev" | "angle" | "name" | "enabled")
                } else {
                    GRADE.contains(&key.as_str())
                        || matches!(key.as_str(), "brushErase" | "clarity")
                })
                && !matches!(
                    key.as_str(),
                    "id" | "kind" | "radius" | "radiusY" | "feather" | "invert" | "strokes"
                )
            {
                return Err(Failure::refused(format!(
                    "{path}.{key} is not a valid local mask field."
                )));
            }
        }
        if !layer["id"].as_str().is_some_and(|s| !s.is_empty()) {
            return Err(Failure::refused(format!(
                "{path}.id must be a non-empty string."
            )));
        }
        if !kinds.contains(&layer["kind"]) {
            return Err(Failure::refused(format!(
                "{path}.kind must be {}.",
                joined(kinds)
            )));
        }
        for key in COORD {
            number(&layer[key], &format!("{path}.{key}"), -1.0, 2.0)?;
        }
        number(&layer["radius"], &format!("{path}.radius"), 0.02, 2.0)?;
        if let Some(value) = layer.get("radiusY") {
            number(value, &format!("{path}.radiusY"), 0.02, 2.0)?;
        }
        number(&layer["feather"], &format!("{path}.feather"), 0.0, 2.0)?;
        if !layer["invert"].is_boolean() {
            return Err(Failure::refused(format!("{path}.invert must be boolean.")));
        }
        if optical {
            number(&layer["ev"], &format!("{path}.ev"), -4.0, 4.0)?;
            if let Some(angle) = layer.get("angle") {
                number(angle, &format!("{path}.angle"), -180.0, 180.0)?;
            }
            if layer.get("enabled").is_some_and(|v| !v.is_boolean())
                || layer
                    .get("name")
                    .is_some_and(|v| !v.as_str().is_some_and(|s| s.encode_utf16().count() <= 64))
            {
                return Err(Failure::refused(format!(
                    "{path} has an invalid name or enabled flag."
                )));
            }
        }
        for key in GRADE.into_iter().filter(|_| !optical) {
            let limit = if key == "exposure" { 4.0 } else { 100.0 };
            number(&layer[key], &format!("{path}.{key}"), -limit, limit)?;
        }
        if let Some(value) = layer.get("clarity") {
            number(value, &format!("{path}.clarity"), -100.0, 100.0)?;
        }
        if layer.get("brushErase").is_some_and(|v| !v.is_boolean()) {
            return Err(Failure::refused(format!(
                "{path}.brushErase must be boolean."
            )));
        }
        if let Some(strokes) = layer.get("strokes") {
            let strokes = strokes
                .as_array()
                .filter(|s| s.len() <= 128)
                .ok_or_else(|| {
                    Failure::refused(format!(
                        "{path}.strokes must be an array of at most 128 strokes."
                    ))
                })?;
            for (index, stroke) in strokes.iter().enumerate() {
                let p = format!("{path}.strokes[{index}]");
                if !stroke.is_object() {
                    return Err(Failure::refused(format!("{p} must be an object.")));
                }
                if !stroke["points"]
                    .as_array()
                    .is_some_and(|points| (1..=4096).contains(&points.len()))
                {
                    return Err(Failure::refused(format!(
                        "{p}.points must have 1..4096 points."
                    )));
                }
                number(&stroke["radius"], &format!("{p}.radius"), 0.002, 0.5)?;
                number(&stroke["feather"], &format!("{p}.feather"), 0.01, 1.0)?;
            }
        }
    }
    Ok(())
}

fn points(value: &Value, path: &str) -> Result<(), Failure> {
    let valid = value.as_array().is_some_and(|points| {
        (2..=256).contains(&points.len())
            && points.iter().all(|p| {
                p.as_array()
                    .is_some_and(|p| p.len() == 2 && p.iter().all(|v| in_range(v, 0.0, 1.0)))
            })
            && n(&points[0][0]) == 0.0
            && n(&points[points.len() - 1][0]) == 1.0
            && points
                .windows(2)
                .all(|pair| n(&pair[0][0]) < n(&pair[1][0]))
    });
    if valid {
        Ok(())
    } else {
        Err(Failure::refused(format!(
            "{path} needs 2–256 ascending [x,y] points within 0..1, starting 0 ending 1."
        )))
    }
}

fn validate_leaf(
    field: &Value,
    value: &Value,
    path: &str,
    catalog: &[Value],
) -> Result<(), Failure> {
    if let Some(reason) = field["readOnly"].as_str() {
        return Err(Failure::refused(format!("{path} is read-only: {reason}")));
    }
    let kind = field["type"].as_str().unwrap_or_default();
    match kind {
        "hsl_bands" => {
            let count = field["bands"].as_array().unwrap().len();
            let values = value
                .as_array()
                .filter(|v| v.len() == count)
                .ok_or_else(|| {
                    Failure::refused(format!("{path} must contain exactly {count} numbers."))
                })?;
            let (lo, hi) = (n(&field["min"]), n(&field["max"]));
            for (index, band) in values.iter().enumerate() {
                number(band, &format!("{path}[{index}]"), lo, hi)?;
            }
            return Ok(());
        }
        "points" => return points(value, path),
        "local_masks" => return masks(value, path, false),
        "dodge_burn_layers" => return masks(value, path, true),
        "number" | "integer" => {
            let lo = n(&field["min"]);
            let hi = n(&field["max"]);
            if !in_range(value, lo, hi) || kind == "integer" && n(value).fract() != 0.0 {
                return Err(Failure::refused(format!(
                    "{path} must be {kind} in {lo}..{hi}."
                )));
            }
            if let Some(allowed) = field["intEnum"].as_array()
                && !allowed.iter().any(|v| n(v) == n(value))
            {
                return Err(Failure::refused(format!(
                    "{path} must be one of {}.",
                    joined(allowed)
                )));
            }
            return Ok(());
        }
        _ => {}
    }
    let stage = match path {
        "params.filmStock" => Some("filming"),
        "params.printStock" => Some("printing"),
        _ => None,
    };
    let stock_ids = stage.map(|stage| {
        catalog
            .iter()
            .filter(|stock| stock["stage"] == stage)
            .map(|s| s["id"].clone())
            .collect()
    });
    let allowed = stock_ids.as_ref().or_else(|| field["enum"].as_array());
    let type_matches = match kind {
        "boolean" => value.is_boolean(),
        "string" => value.is_string(),
        _ => false,
    };
    if !type_matches || allowed.is_some_and(|set| !set.contains(value)) {
        let want = allowed.map_or_else(|| kind.to_owned(), |set| joined(set));
        return Err(Failure::refused(format!("{path} must be {want}.")));
    }
    Ok(())
}

fn validate_object(
    value: &serde_json::Map<String, Value>,
    parent: &str,
    catalog: &[Value],
    leaves: &mut Vec<String>,
) -> Result<(), Failure> {
    for (key, child) in value {
        let path = if parent.is_empty() {
            key.to_owned()
        } else {
            format!("{parent}.{key}")
        };
        if let Some(field) = recipe::field(&path) {
            validate_leaf(field, child, &path, catalog)?;
            leaves.push(path);
        } else {
            let prefix = format!("{path}.");
            let branch = CONTRACT["fields"].as_array().unwrap().iter().any(|field| {
                field["path"]
                    .as_str()
                    .is_some_and(|name| name.starts_with(&prefix))
            });
            let object = child.as_object().filter(|_| branch).ok_or_else(|| {
                Failure::refused(format!("{path} is not an editable field or object."))
            })?;
            validate_object(object, &path, catalog, leaves)?;
        }
    }
    Ok(())
}

pub(super) fn merge(target: &mut Value, patch: &Value) {
    if let Some(patch) = patch.as_object() {
        if !target.is_object() {
            *target = json!({});
        }
        for (key, value) in patch {
            merge(&mut target[key], value);
        }
    } else {
        *target = patch.clone();
    }
}

pub(super) struct Candidate {
    pub(super) edit: Value,
    pub(super) raw: Value,
    pub(super) leaves: Vec<String>,
}

pub(super) fn apply(
    root: &Path,
    raw: &Value,
    edit: &Value,
    patch: &Value,
    info: &Value,
    hello: &Value,
) -> Result<Candidate, Failure> {
    let catalog = metadata::stock_catalog(root)?;
    let object = patch
        .as_object()
        .ok_or_else(|| Failure::refused("The patch must be an object."))?;
    let mut leaves = Vec::new();
    validate_object(object, "", &catalog, &mut leaves)?;
    let has = |prefix: &str| {
        leaves.iter().any(|key| {
            key == prefix || key.strip_prefix(prefix).is_some_and(|s| s.starts_with('.'))
        })
    };
    let mut next = edit.clone();
    merge(&mut next, patch);
    if has("adjustments.curves") {
        super::curve::sync_parametric(&mut next["adjustments"]["curves"]);
    }
    let p = &mut next["params"];
    let film_pin = if p["filmStock"] == edit["params"]["filmStock"] {
        &raw["packs"]["film"]
    } else {
        &Value::Null
    };
    let print_pin = if p["printStock"] == edit["params"]["printStock"] {
        &raw["packs"]["print"]
    } else {
        &Value::Null
    };
    let film = super::render::stock(&catalog, &p["filmStock"], film_pin);
    let paper = super::render::stock(&catalog, &p["printStock"], print_pin);
    if film["type"] == "positive"
        && (has("params.printStock") || has("params.scanFilm") && !enabled(&p["scanFilm"]))
    {
        return Err(Failure::refused(
            "Slide films are scanned and take no paper.",
        ));
    }
    if has("params.printStock") && !super::render::can_print(film, paper) {
        return Err(Failure::refused(
            "Film and paper emulsion types must match.",
        ));
    }
    for (value, feature, label) in [
        (&p["filmEdge"]["active"], "overscan", "Film Edge"),
        (&p["dateBack"]["active"], "date_imprint", "Date Back"),
        (
            &p["digitalIntermediate"],
            "digital_intermediate",
            "Digital Intermediate",
        ),
    ] {
        if enabled(value) && !capability(hello, feature) {
            return Err(Failure::refused(format!(
                "{label} is unavailable in this engine."
            )));
        }
    }
    if has("decode") && info["kind"] != "raw" {
        return Err(Failure::refused(
            "Decode edits need a RAW photograph; pair-hole decode edits use the app.",
        ));
    }
    if has("params.filmStock") && film_pin.is_null() {
        p["scanFilm"] = json!(film["type"] == "positive");
        if !has("params.printStock") && !film["targetPrint"].is_null() {
            p["printStock"] = film["targetPrint"].clone();
        }
    }
    if (has("params.filmFrame") || has("params.filmSide"))
        && let Some(frame) = CONTRACT["filmFrames"]
            .as_array()
            .unwrap()
            .iter()
            .find(|f| f["id"] == p["filmFrame"])
    {
        let key = if p["filmSide"] == "short" {
            "short"
        } else {
            "long"
        };
        p["sideLengthMM"] = frame[key].clone();
    }
    if has("params.sideLengthMM") {
        p["filmFrame"] = json!("Custom");
    }
    if has("params.decodeCurve") {
        p["decodeCurveText"] = json!(super::curve::encode(&p["decodeCurve"]));
    }
    p["scanFilm"] = json!(enabled(&p["scanFilm"]) || film["type"] == "positive");
    super::render::normalize_paper(p, &catalog, film, print_pin);
    let mut candidate_raw = raw
        .as_object()
        .cloned()
        .map_or_else(|| json!({}), Value::Object);
    let film_pack = if !film_pin.is_null() {
        film_pin
    } else if has("params.filmStock") {
        &film["pack"]
    } else {
        &Value::Null
    };
    let changed_print = p["printStock"] != edit["params"]["printStock"];
    let print_pack = if !changed_print && !print_pin.is_null() {
        print_pin
    } else if changed_print || has("params.printStock") {
        &super::render::stock(&catalog, &p["printStock"], &Value::Null)["pack"]
    } else {
        &Value::Null
    };
    candidate_raw["packs"] = if film_pack.is_null() && print_pack.is_null() {
        Value::Null
    } else {
        let mut pins = json!({});
        if !film_pack.is_null() {
            pins["film"] = film_pack.clone();
        }
        if !print_pack.is_null() {
            pins["print"] = print_pack.clone();
        }
        pins
    };

    if (has("decode.temperature") || has("decode.tint")) && !has("decode.whiteBalance") {
        next["decode"]["whiteBalance"] = json!("Custom");
    } else if has("decode.whiteBalance") && !has("decode.temperature") {
        let preset = next["decode"]["whiteBalance"].as_str().unwrap_or_default();
        if let Some(kelvin) = CONTRACT["whiteBalanceKelvin"].get(preset) {
            next["decode"]["temperature"] = kelvin.clone();
        }
    }
    if has("geometry.crop") {
        let crop = &next["geometry"]["crop"];
        if n(&crop["width"]) <= 0.01 || n(&crop["height"]) <= 0.01 {
            return Err(Failure::refused("Crop must exceed1% on both sides."));
        }
        next["geometry"]["intendedSize"] =
            json!({"width": crop["width"], "height": crop["height"]});
    }
    if has("geometry") {
        frame::fit_crop(&mut next["geometry"], info);
    }
    if frame::edge_on(&next["params"], hello) {
        frame::frame_gate(&mut next, info);
    }
    if !has("noFilm") && has("params.filmStock") {
        next["noFilm"] = json!(false);
    }
    if enabled(&next["noFilm"]) {
        if info["kind"] == "pair" || enabled(&next["params"]["filmEdge"]["pair"]) {
            return Err(Failure::refused(
                "Disabling film simulation is unavailable for half-frame pairs.",
            ));
        }
        if !hello["view_options"]
            .as_array()
            .is_some_and(|v| v.iter().any(|v| v == "no_film"))
        {
            return Err(Failure::refused(
                "This engine cannot run without film simulation.",
            ));
        }
    }
    Ok(Candidate {
        edit: next,
        raw: candidate_raw,
        leaves,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn local_clarity_survives_reopening_and_uses_the_host_mask_key() {
        let path = "adjustments.local";
        let field = recipe::field(path).unwrap();
        let mut layers = json!([{"kind":"linear","id":"a","x0":0,"x1":1,"y0":0,"y1":1,
            "cx":0.5,"cy":0.5,"radius":0.4,"feather":0.1,"invert":false,"exposure":0,
            "contrast":0,"saturation":0,"temperature":0,"tint":0,"highlights":0,"shadows":0}]);
        for amount in [-100, 0, 100, 101] {
            layers[0]["clarity"] = json!(amount);
            assert_eq!(
                validate_leaf(field, &layers, path, &[]).is_ok(),
                amount <= 100
            );
            let raw = json!({"adjustments":{"local":layers}});
            let edit = recipe::editable(&raw, &mut 0);
            let mut host = edit["adjustments"].clone();
            super::super::wire::host_adjustments(&mut host);
            assert_eq!(
                host["localAdjustments"][0]["clarity"],
                f64::from(amount.min(100))
            );
            assert!(host.get("local").is_none());
            assert!(edit["adjustments"].get("local").is_some());
        }
    }

    #[test]
    fn optical_layers_validate_and_reach_the_host_only_when_active() {
        let path = "adjustments.dodgeBurn";
        let field = recipe::field(path).unwrap();
        let mut layers = json!([{"kind":"linear","id":"a","x0":0,"x1":1,"y0":0,"y1":1,
            "cx":0.5,"cy":0.5,"radius":0.4,"feather":0.1,"invert":false,"ev":1.5}]);
        validate_leaf(field, &layers, path, &[]).unwrap();
        let raw = json!({"adjustments":{"dodgeBurn":layers}});
        let edit = recipe::editable(&raw, &mut 0);
        let mut host = edit["adjustments"].clone();
        super::super::wire::host_adjustments(&mut host);
        assert_eq!(host["opticalDodgeBurn"], layers);
        assert!(host.get("dodgeBurn").is_none());
        for (key, bad) in [
            ("ev", json!(5)),
            ("contrast", json!(1)),
            ("name", json!(true)),
        ] {
            let mut invalid = layers.clone();
            invalid[0][key] = bad;
            assert!(validate_leaf(field, &invalid, path, &[]).is_err());
        }
        layers[0]["enabled"] = json!(false);
        let mut host = json!({"dodgeBurn":layers});
        super::super::wire::host_adjustments(&mut host);
        assert!(host.get("opticalDodgeBurn").is_none());
    }

    #[test]
    fn hsl_channels_are_fixed_size_and_replace_only_the_patched_channel() {
        let mut edit = CONTRACT["photoDefaults"].clone();
        edit["adjustments"]["hsl"]["lum"][5] = json!(35);
        let sat = json!([-100, -70, -40, 0, 2.5, 30, 75, 100]);
        let patch = json!({"adjustments":{"hsl":{"sat":sat}}});
        let mut leaves = Vec::new();
        validate_object(patch.as_object().unwrap(), "", &[], &mut leaves).unwrap();
        assert_eq!(leaves, ["adjustments.hsl.sat"]);
        merge(&mut edit, &patch);
        assert_eq!(edit["adjustments"]["hsl"]["sat"], sat);
        assert_eq!(edit["adjustments"]["hsl"]["lum"][5], 35);
    }

    #[test]
    fn hsl_rejects_wrong_lengths_and_reports_the_bad_band() {
        let path = "adjustments.hsl.hue";
        let field = recipe::field(path).unwrap();
        for value in [json!({}), json!([0]), json!([0, 0, 0, 0, 0, 0, 0, 0, 0])] {
            let err = validate_leaf(field, &value, path, &[]).unwrap_err();
            assert!(err.refused && err.message.contains("exactly 8"));
        }
        for bad in [
            json!(-101),
            json!(100.01),
            json!(null),
            json!(true),
            json!("1"),
        ] {
            let value = json!([0, 0, 0, bad, 0, 0, 0, 0]);
            let err = validate_leaf(field, &value, path, &[]).unwrap_err();
            assert!(err.refused && err.message.contains("adjustments.hsl.hue[3]"));
        }
    }
}
