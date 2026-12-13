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

const COORD: [&str; 6] = ["x0", "y0", "x1", "y1", "cx", "cy"];

fn mask_keys(value: &Value, path: &str, allowed: impl Fn(&str) -> bool) -> Result<(), Failure> {
    let object = value
        .as_object()
        .ok_or_else(|| Failure::refused(format!("{path} must be an object.")))?;
    for key in object.keys() {
        if !allowed(key) {
            return Err(Failure::refused(format!(
                "{path}.{key} is not a valid mask field."
            )));
        }
    }
    Ok(())
}

fn flag(value: &Value, path: &str, key: &str) -> Result<(), Failure> {
    if value.get(key).is_some_and(|v| !v.is_boolean()) {
        return Err(Failure::refused(format!("{path}.{key} must be boolean.")));
    }
    Ok(())
}

fn strokes(value: &Value, path: &str) -> Result<(), Failure> {
    let strokes = value.as_array().filter(|s| s.len() <= 128).ok_or_else(|| {
        Failure::refused(format!("{path} must be an array of at most 128 strokes."))
    })?;
    for (index, stroke) in strokes.iter().enumerate() {
        let p = format!("{path}[{index}]");
        mask_keys(stroke, &p, |key| {
            matches!(key, "radius" | "feather" | "points" | "erase")
        })?;
        number(&stroke["radius"], &format!("{p}.radius"), 0.0005, 0.5)?;
        number(&stroke["feather"], &format!("{p}.feather"), 0.01, 1.0)?;
        flag(stroke, &p, "erase")?;
        let points = stroke["points"]
            .as_array()
            .filter(|a| (1..=4096).contains(&a.len()))
            .ok_or_else(|| Failure::refused(format!("{p}.points must have 1..4096 points.")))?;
        for (i, point) in points.iter().enumerate() {
            if !point
                .as_array()
                .is_some_and(|pair| pair.len() == 2 && pair.iter().all(|v| in_range(v, 0.0, 1.0)))
            {
                return Err(Failure::refused(format!(
                    "{p}.points[{i}] must be an [x,y] pair in 0..1."
                )));
            }
        }
    }
    Ok(())
}

fn shape_key(key: &str) -> bool {
    COORD.contains(&key)
        || matches!(
            key,
            "kind" | "radius" | "radiusY" | "angle" | "feather" | "invert" | "strokes"
        )
}

fn shape(layer: &Value, path: &str, component: bool) -> Result<(), Failure> {
    let kinds = CONTRACT["maskKinds"].as_array().unwrap();
    if !kinds.contains(&layer["kind"]) {
        return Err(Failure::refused(format!(
            "{path}.kind must be {}.",
            joined(kinds)
        )));
    }
    for key in COORD {
        number(&layer[key], &format!("{path}.{key}"), -1.0, 2.0)?;
    }
    let (min, max) = if !component && layer["kind"] == "brush" {
        (0.0005, 0.3)
    } else {
        (0.02, 2.0)
    };
    number(&layer["radius"], &format!("{path}.radius"), min, max)?;
    number(&layer["feather"], &format!("{path}.feather"), 0.0, 2.0)?;
    for (key, lo, hi) in [("radiusY", 0.02, 2.0), ("angle", -180.0, 180.0)] {
        if let Some(value) = layer.get(key) {
            number(value, &format!("{path}.{key}"), lo, hi)?;
        }
    }
    flag(layer, path, "invert")?;
    if let Some(value) = layer.get("strokes") {
        strokes(value, &format!("{path}.strokes"))?;
    }
    Ok(())
}

fn components(value: &Value, path: &str) -> Result<(), Failure> {
    let list = value
        .as_array()
        .filter(|a| a.len() <= 4)
        .ok_or_else(|| Failure::refused(format!("{path} must have at most four shapes.")))?;
    for (i, item) in list.iter().enumerate() {
        let p = format!("{path}[{i}]");
        mask_keys(item, &p, |key| shape_key(key) || key == "op")?;
        if !matches!(
            item["op"].as_str(),
            Some("union" | "intersect" | "subtract")
        ) {
            return Err(Failure::refused(format!(
                "{p}.op must be union, intersect or subtract."
            )));
        }
        shape(item, &p, true)?;
    }
    Ok(())
}

fn masks(value: &Value, path: &str, optical: bool) -> Result<(), Failure> {
    use super::local_recipe::LIMITS;
    let max = LIMITS.layers(optical);
    let layers = value
        .as_array()
        .filter(|layers| layers.len() <= max)
        .ok_or_else(|| {
            Failure::refused(format!(
                "{path} must be an array of at most {max} mask objects."
            ))
        })?;
    for (index, layer) in layers.iter().enumerate() {
        let path = format!("{path}[{index}]");
        mask_keys(layer, &path, |key| {
            shape_key(key)
                || matches!(key, "id" | "name" | "enabled" | "components")
                || if optical {
                    key == "ev"
                } else {
                    key == "brushErase"
                        || LIMITS
                            .grade
                            .iter()
                            .chain(&LIMITS.optional)
                            .any(|(k, _)| k == key)
                }
        })?;
        if !layer["id"].as_str().is_some_and(|s| !s.is_empty()) {
            return Err(Failure::refused(format!(
                "{path}.id must be a non-empty string."
            )));
        }
        if layer
            .get("name")
            .is_some_and(|v| !v.as_str().is_some_and(|s| s.encode_utf16().count() <= 64))
        {
            return Err(Failure::refused(format!(
                "{path}.name must be a string of at most 64 characters."
            )));
        }
        flag(layer, &path, "enabled")?;
        shape(layer, &path, false)?;
        if let Some(value) = layer.get("components") {
            components(value, &format!("{path}.components"))?;
        }
        if optical {
            let [lo, hi] = LIMITS.optical_ev;
            number(&layer["ev"], &format!("{path}.ev"), lo, hi)?;
            continue;
        }
        if !layer["invert"].is_boolean() {
            return Err(Failure::refused(format!("{path}.invert must be boolean.")));
        }
        flag(layer, &path, "brushErase")?;
        for (key, [lo, hi]) in &LIMITS.grade {
            number(&layer[key], &format!("{path}.{key}"), *lo, *hi)?;
        }
        for (key, [lo, hi]) in &LIMITS.optional {
            if let Some(v) = layer.get(key) {
                number(v, &format!("{path}.{key}"), *lo, *hi)?;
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
    if !candidate_raw["packs"].is_object() {
        candidate_raw["packs"] = json!({});
    }
    let pins = candidate_raw["packs"].as_object_mut().unwrap();
    for (key, pin) in [("film", film_pack), ("print", print_pack)] {
        if pin.is_null() {
            pins.shift_remove(key);
        } else {
            pins.insert(key.into(), pin.clone());
        }
    }
    if next["border"] != edit["border"] {
        pins.shift_remove("border");
    }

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
    fn edits_keep_unrelated_pack_pins() {
        let pin = json!({"id":"org.example.styles", "version":"1.2.0"});
        let other = json!({"preset":pin, "watermark":pin, "lut":pin, "future":pin});
        let mut raw = json!({"border":"custom", "packs":other});
        raw["packs"]["border"] = pin;
        let edit = recipe::editable(&raw, &mut 0);
        let root = std::env::temp_dir().join(format!("clearroll-pins-{}", std::process::id()));
        for border in [None, Some("custom"), Some("white"), Some("")] {
            let mut patch = json!({"adjustments":{"exposure":1}});
            if let Some(name) = border {
                patch["border"] = json!(name);
            }
            let candidate = apply(&root, &raw, &edit, &patch, &json!({}), &json!({}))
                .unwrap_or_else(|e| panic!("{}", e.message));
            let expected = if matches!(border, None | Some("custom")) {
                &raw["packs"]
            } else {
                &other
            };
            assert_eq!(&candidate.raw["packs"], expected);
        }
    }

    #[test]
    fn generated_mask_ranges_constrain_patches_and_saved_layers() {
        use super::super::local_recipe::decode;
        let limits = &CONTRACT["maskLimits"];
        let mut layers = decode(&json!([{"kind":"subject","id":"a"}]), &mut 1);
        for group in ["grade", "optional"] {
            let fields = limits[group].as_array().expect("generated mask ranges");
            assert!(!fields.is_empty());
            for field in fields {
                let key = field[0].as_str().unwrap();
                for (index, step) in [(0, -1.0), (1, 1.0)] {
                    let bound = field[1][index].as_f64().unwrap();
                    layers[0][key] = json!(bound);
                    assert!(masks(&layers, "local", false).is_ok(), "{key} at {bound}");
                    layers[0][key] = json!(bound + step);
                    assert!(
                        masks(&layers, "local", false).is_err(),
                        "{key} outside {bound}"
                    );
                    layers = decode(&layers, &mut 1);
                    assert_eq!(layers[0][key], bound, "{key}");
                }
            }
        }
    }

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
    fn both_layer_types_accept_composite_masks_and_reject_malformed_shapes() {
        let stroke = json!({"points":[[0.0,1.0]], "radius":0.0005, "feather":0.01, "erase":true});
        let component = json!({"op":"subtract","kind":"brush","x0":0,"x1":1,"y0":0,"y1":1,
            "cx":0.5,"cy":0.5,"radius":0.3,"feather":0.2,"strokes":[stroke]});
        for (key, optical) in [("local", false), ("dodgeBurn", true)] {
            let mut layer = json!({"kind":"radial","id":"a","x0":0,"x1":1,"y0":0,"y1":1,
                "cx":0.5,"cy":0.5,"radius":0.4,"feather":0.1,"angle":-180,"name":"Sky",
                "enabled":true,"components":[component]});
            if optical {
                layer["ev"] = json!(1.0);
            } else {
                merge(
                    &mut layer,
                    &json!({"invert":false,"exposure":0,"contrast":0,"saturation":0,
                    "temperature":0,"tint":0,"highlights":0,"shadows":0,"opacity":0.8,
                    "grayscale":5,"lumaLow":-0.5,"lumaHigh":1.5,"lumaFeather":0.1,
                    "colorHue":350,"colorTolerance":15,"colorSaturation":0.2}),
                );
            }
            masks(&json!([layer]), key, optical).unwrap();
            let raw = json!({"adjustments":{(key):[layer]}});
            let edit = recipe::editable(&raw, &mut 0);
            let saved = &edit["adjustments"][key];
            masks(saved, key, optical).unwrap();
            assert_eq!(saved[0]["components"][0]["strokes"][0]["radius"], 0.0005);
            for (pointer, bad) in [
                ("/components/0/op", json!("xor")),
                ("/components/0/strokes/0/points", json!([[1.1, 0]])),
                ("/components/0/strokes/0/erase", json!(1)),
                ("/components", json!(vec![component.clone(); 5])),
                ("/angle", json!(181)),
            ] {
                let mut malformed = layer.clone();
                *malformed.pointer_mut(pointer).unwrap() = bad;
                assert!(masks(&json!([malformed]), key, optical).is_err());
            }
            layer["opacity"] = json!(if optical { 0.3 } else { 1.1 });
            assert!(masks(&json!([layer]), key, optical).is_err());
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
