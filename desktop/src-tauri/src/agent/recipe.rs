//! Decode the editable projection of a saved sidecar. The file store keeps
//! the original JSON, including keys newer versions of ClearRoll added.
use super::CONTRACT;
use serde_json::{Value, json};

const CHANNELS: [&str; 5] = ["rgb", "luma", "red", "green", "blue"];

pub(super) fn compatible_shape(raw: &Value, defaults: &Value) -> Value {
    match defaults {
        Value::Object(fields) => Value::Object(
            fields
                .iter()
                .map(|(key, default)| (key.clone(), compatible_shape(&raw[key], default)))
                .collect(),
        ),
        Value::Number(_) if raw.is_number() => raw.clone(),
        Value::String(_) if raw.is_string() => raw.clone(),
        Value::Bool(_) if raw.is_boolean() => raw.clone(),
        Value::Array(_) if raw.is_array() => raw.clone(),
        Value::Null if raw.is_string() || raw.is_number() => raw.clone(),
        _ => defaults.clone(),
    }
}

pub(super) fn field(path: &str) -> Option<&'static Value> {
    CONTRACT["fields"]
        .as_array()
        .unwrap()
        .iter()
        .find(|field| field["path"] == path)
}

fn enumerated(value: &Value, path: &str) -> bool {
    field(path)
        .and_then(|field| field["enum"].as_array())
        .is_some_and(|allowed| allowed.contains(value))
}

fn default_enum(value: &mut Value, path: &str, fallback: &Value) {
    if !enumerated(value, path) {
        *value = fallback.clone();
    }
}

pub(super) fn javascript_number(value: &Value) -> Option<f64> {
    match value {
        Value::Null => Some(0.0),
        Value::Bool(value) => Some(u8::from(*value).into()),
        Value::Number(value) => value.as_f64(),
        Value::String(text) => numeric_text(text),
        Value::Array(_) => numeric_text(&super::protocol::display_value(value)),
        Value::Object(_) => None,
    }
}

fn numeric_text(text: &str) -> Option<f64> {
    let text = text.trim();
    if text.is_empty() {
        return Some(0.0);
    }
    for (lower, upper, radix) in [("0x", "0X", 16), ("0b", "0B", 2), ("0o", "0O", 8)] {
        if let Some(digits) = text
            .strip_prefix(lower)
            .or_else(|| text.strip_prefix(upper))
        {
            return u64::from_str_radix(digits, radix)
                .ok()
                .map(|number| number as f64);
        }
    }
    text.parse::<f64>().ok().filter(|number| number.is_finite())
}

fn valid_scene_curve(text: &str) -> bool {
    let values: Vec<_> = text.split(',').collect();
    values.len() >= 10
        && values.len().is_multiple_of(5)
        && values
            .iter()
            .all(|value| numeric_text(value).is_some_and(|n| (0.0..=1.0).contains(&n)))
}

fn clamp_fields(value: &mut Value, ranges: &[(&str, f64, f64)]) {
    for (key, min, max) in ranges {
        let number = value[*key].as_f64().unwrap_or_default();
        value[*key] = json!(number.clamp(*min, *max));
    }
}

fn film_params(raw: &Value, defaults: &Value) -> Value {
    if raw.is_null() || raw == false {
        return defaults.clone();
    }
    let mut film = compatible_shape(raw, defaults);
    if raw.get("filmStock").is_none() {
        film["autoExposureMethod"] = defaults["autoExposureMethod"].clone();
    } else if !raw["autoExposureMethod"].is_string() {
        film["autoExposureMethod"] = Value::Null;
    }
    if film["filmSide"] != "long" {
        film["filmSide"] = json!("short");
    }
    for key in [
        "cameraFilter",
        "enlargerDichroics",
        "paperSurface",
        "glareModel",
        "halationBaseMaterial",
        "bwSilverTone",
        "cameraSsfProfile",
        "fujiFourthLayer",
        "grainModel",
        "scannerModel",
        "overscanCarrier",
    ] {
        default_enum(&mut film[key], &format!("params.{key}"), &defaults[key]);
    }
    default_enum(
        &mut film["diffusionFilter"]["family"],
        "params.diffusionFilter.family",
        &defaults["diffusionFilter"]["family"],
    );
    default_enum(
        &mut film["lensCharacter"]["locaSign"],
        "params.lensCharacter.locaSign",
        &defaults["lensCharacter"]["locaSign"],
    );
    clamp_fields(&mut film["diffusionFilter"], &[("strength", 0.0, 2.0)]);
    clamp_fields(
        &mut film["lensCharacter"],
        &[
            ("fieldCurvatureUm", 0.0, 120.0),
            ("astigmatismUm", -120.0, 120.0),
            ("fieldExponent", 1.0, 4.0),
            ("sharpRadius", 0.0, 0.8),
            ("comaUm", -150.0, 150.0),
            ("sphericalAmount", 0.0, 0.6),
            ("sphericalUm", 10.0, 400.0),
            ("lateralCaR", -3.0, 3.0),
            ("lateralCaB", -3.0, 3.0),
            ("locaUm", 0.0, 30.0),
            ("locaHighlightGate", 0.0, 1.0),
        ],
    );
    clamp_fields(
        &mut film,
        &[
            ("filmSeed", 0.0, 2147483647.0),
            ("exposureTimeS", 0.0, 3600.0),
            ("scanUnsharpSigma", 0.0, 5.0),
            ("scanUnsharpAmount", 0.0, 2.0),
            ("enlargerLensBlur", 0.0, 10.0),
            ("printGrainAmount", 0.0, 2.0),
            ("enlargerCallierQ", 1.0, 1.6),
            ("scannerAmount", 0.0, 1.0),
        ],
    );
    film["filmSeed"] = json!(film["filmSeed"].as_f64().unwrap().round() as u32);
    for channel in CHANNELS {
        let curve = &raw["decodeCurve"][channel];
        let is_valid = curve["points"].as_array().is_some_and(|points| {
            points.len() >= 2
                && points.iter().all(|point| {
                    point.as_array().is_some_and(|p| {
                        p.len() == 2 && p.iter().all(|n| javascript_number(n).is_some())
                    })
                })
        });
        film["decodeCurve"][channel] = if is_valid {
            curve.clone()
        } else {
            defaults["decodeCurve"][channel].clone()
        };
    }
    if !film["decodeCurveText"]
        .as_str()
        .is_some_and(valid_scene_curve)
    {
        film["decodeCurveText"] = json!("");
    }
    if !matches!(
        film["development"]["trixD76Minutes"].as_f64(),
        Some(0.0 | 6.0 | 8.0 | 10.0 | 12.0)
    ) {
        film["development"]["trixD76Minutes"] = json!(0);
    }
    if let Some(edge) = raw["filmEdge"]
        .as_object()
        .filter(|edge| !edge.contains_key("seeded"))
    {
        film["filmEdge"]["seeded"] = json!(edge.contains_key("frameSeed"));
    }
    film
}

fn point_number(value: &Value) -> f64 {
    value.as_f64().unwrap_or_default()
}

// Match decodeLookPin in shared/adjustments.ts. Only the installed pack
// supplies samples, even if a sidecar also contains inline RGB data.
fn look_pin(raw: &Value) -> Option<Value> {
    let id = raw["id"].as_str()?;
    let version = raw["version"].as_str()?;
    let strength = raw["strength"].as_f64()?;
    if id.trim().is_empty() || version.trim().is_empty() || !(0.0..=100.0).contains(&strength) {
        return None;
    }
    Some(json!({"id": id, "version": version, "strength": raw["strength"]}))
}

fn adjustments(raw: &Value, defaults: &Value, next_local_id: &mut u64) -> Value {
    let mut current = compatible_shape(raw, defaults);
    if let Some(pin) = look_pin(&raw["lookLut"]) {
        current["lookLut"] = pin;
    }
    for channel in CHANNELS {
        let points: Vec<_> = raw["curves"][channel]["points"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|point| match point {
                Value::Array(pair) if pair.len() == 2 => {
                    Some(json!([point_number(&pair[0]), point_number(&pair[1])]))
                }
                Value::Object(_) | Value::Array(_) => Some(json!([
                    point_number(&point["x"]),
                    point_number(&point["y"])
                ])),
                _ => None,
            })
            .collect();
        current["curves"][channel] = if points.len() >= 2 {
            json!({"points": points})
        } else {
            defaults["curves"][channel].clone()
        };
    }
    super::curve::sync_parametric(&mut current["curves"]);
    // Match the desktop's tolerant read of older sidecars. New patches are
    // validated strictly before merge, including the exact band count.
    for (key, bands) in current["hsl"].as_object_mut().unwrap() {
        let spec = field(&format!("adjustments.hsl.{key}")).unwrap();
        let (lo, hi) = (spec["min"].as_f64().unwrap(), spec["max"].as_f64().unwrap());
        let values = bands.as_array_mut().unwrap();
        values.resize(spec["bands"].as_array().unwrap().len(), json!(0));
        for value in values {
            match value.as_f64() {
                Some(n) if (lo..=hi).contains(&n) => {}
                Some(n) => *value = json!(n.clamp(lo, hi)),
                None => *value = json!(0),
            }
        }
    }
    current["local"] = super::local_recipe::decode(&raw["local"], next_local_id);
    current
}

pub(super) fn geometry(raw: &Value, defaults: &Value) -> Value {
    let mut current = compatible_shape(raw, defaults);
    let turns = raw["quarterTurns"].as_f64().unwrap_or_default();
    current["quarterTurns"] = json!(((turns + 0.5).floor().rem_euclid(4.0)) as u8);
    current["lockedRatio"] = raw["lockedRatio"]
        .as_f64()
        .map_or(Value::Null, |ratio| json!(ratio));
    current["intendedSize"] = match raw["intendedSize"].as_array().map(Vec::as_slice) {
        Some([width, height]) if width.is_number() && height.is_number() => {
            json!({"width": width, "height": height})
        }
        _ => Value::Null,
    };
    let is_free_full = current["aspect"] == "free"
        && current["lockedRatio"].is_null()
        && current["crop"]
            .as_object()
            .unwrap()
            .iter()
            .all(|(key, value)| value.as_f64() == defaults["crop"][key].as_f64());
    if is_free_full || !enumerated(&current["aspect"], "geometry.aspect") {
        current["aspect"] = json!("original");
    }
    current
}

pub(super) fn editable(raw: &Value, next_local_id: &mut u64) -> Value {
    let defaults = &CONTRACT["photoDefaults"];
    let mut decode = compatible_shape(&raw["decode"], &defaults["decode"]);
    // Optional calibration settings do not appear in photoDefaults. Keep
    // their sidecar spelling here, converting to host keys only in wire.
    for key in ["cameraProfile", "lensSelection", "lensEffects"] {
        if raw["decode"][key].is_object() {
            decode[key] = raw["decode"][key].clone();
        }
    }
    for key in ["lensOpcodes", "colorCalibration"] {
        if enumerated(&raw["decode"][key], &format!("decode.{key}")) {
            decode[key] = raw["decode"][key].clone();
        }
    }
    let input_space = &raw["decode"]["inputColorSpaceOverride"];
    if input_space != "auto" && enumerated(input_space, "decode.inputColorSpaceOverride") {
        decode["inputColorSpaceOverride"] = input_space.clone();
    }
    let legacy = json!({"crop": raw["crop"]});
    let geometry_input = raw
        .get("geometry")
        .filter(|g| !g.is_null() && *g != false)
        .unwrap_or(&legacy);
    json!({
        "params": film_params(&raw["params"], &defaults["params"]),
        "adjustments": adjustments(&raw["adjustments"], &defaults["adjustments"], next_local_id),
        "geometry": geometry(geometry_input, &defaults["geometry"]),
        "decode": decode,
        "noFilm": raw["noFilm"] == true,
        "border": raw["border"].as_str().unwrap_or_default(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lut_uses_only_a_complete_pin_and_never_inline_samples() {
        let pin = json!({"id":"example.look", "version":"1.0.0", "strength":37.5});
        let mut raw = json!({"adjustments":{"lookLut":pin}});
        raw["adjustments"]["lookLut"]["rgb"] = json!([1, 0, 0]);
        let edit = editable(&raw, &mut 0);
        assert_eq!(edit["adjustments"]["lookLut"], pin);
        let saved = super::super::save::encode(&raw, &edit, "stale");
        assert_eq!(saved["adjustments"]["lookLut"], pin);
        assert_eq!(
            saved["packs"]["lut"],
            json!({"id":"example.look","version":"1.0.0"})
        );
        for bad in [json!(-1), json!(101), json!("1"), Value::Null] {
            raw["adjustments"]["lookLut"]["strength"] = bad;
            assert!(
                editable(&raw, &mut 0)["adjustments"]
                    .get("lookLut")
                    .is_none()
            );
        }
        assert!(look_pin(&json!({"id":" ", "version":"1.0.0", "strength":100})).is_none());
        assert!(look_pin(&json!({"id":"example.look", "strength":100})).is_none());
        let legacy = json!({"packs":saved["packs"]});
        assert!(
            editable(&legacy, &mut 0)["adjustments"]
                .get("lookLut")
                .is_none()
        );
    }

    #[test]
    fn saved_mixer_keeps_band_positions_and_fills_missing_values() {
        let raw = json!({"adjustments":{"hsl":{
            "sat":[150, null, "1", -120, 0.25], "lum":[1,2,3,4,5,6,7,8,9]
        }}});
        let edit = editable(&raw, &mut 0);
        let hsl = &edit["adjustments"]["hsl"];
        assert_eq!(hsl["hue"], json!([0, 0, 0, 0, 0, 0, 0, 0]));
        assert_eq!(hsl["sat"], json!([100.0, 0, 0, -100.0, 0.25, 0, 0, 0]));
        assert_eq!(hsl["lum"], json!([1, 2, 3, 4, 5, 6, 7, 8]));
    }
}
