//! Prepare the same parameter delta the desktop sends to the Vulkan host.
use super::{CONTRACT, recipe::field};
use serde_json::{Map, Value, json};

const FIELDS: &[(&str, &str)] = &[
    ("film_stock", "/filmStock"),
    ("print_stock", "/printStock"),
    ("exposure_compensation_ev", "/exposureCompensationEV"),
    ("exposure_baseline_ev", "/exposureBaselineEV"),
    ("exposure_time_s", "/exposureTimeS"),
    ("auto_exposure", "/autoExposure"),
    ("grain_active", "/grainActive"),
    ("halation_active", "/halationActive"),
    ("scan_film", "/scanFilm"),
    ("scan_illuminant", "/scanIlluminant"),
    ("viewing_illuminant", "/viewingIlluminant"),
    ("camera_filter", "/cameraFilter"),
    ("diffusion_filter_active", "/diffusionFilter/active"),
    ("diffusion_filter_family", "/diffusionFilter/family"),
    ("diffusion_filter_strength", "/diffusionFilter/strength"),
    ("lens_aberrations_active", "/lensCharacter/active"),
    ("lens_field_curvature_um", "/lensCharacter/fieldCurvatureUm"),
    ("lens_astigmatism_um", "/lensCharacter/astigmatismUm"),
    ("lens_field_exponent", "/lensCharacter/fieldExponent"),
    ("lens_sharp_radius", "/lensCharacter/sharpRadius"),
    ("lens_coma_um", "/lensCharacter/comaUm"),
    ("lens_spherical_amount", "/lensCharacter/sphericalAmount"),
    ("lens_spherical_um", "/lensCharacter/sphericalUm"),
    ("lens_lateral_ca_r", "/lensCharacter/lateralCaR"),
    ("lens_lateral_ca_b", "/lensCharacter/lateralCaB"),
    ("lens_loca_um", "/lensCharacter/locaUm"),
    ("lens_loca_sign", "/lensCharacter/locaSign"),
    (
        "lens_loca_highlight_gate",
        "/lensCharacter/locaHighlightGate",
    ),
    ("scene_curve", "/decodeCurveText"),
    ("grain_seed", "/filmSeed"),
    ("overscan_carrier", "/overscanCarrier"),
    ("scanner_white_correction", "/scannerWhiteCorrection"),
    ("halation_renormalize", "/halationRenormalize"),
    ("scanner_unsharp_sigma", "/scanUnsharpSigma"),
    ("scanner_unsharp_amount", "/scanUnsharpAmount"),
    ("scanner_black_correction", "/scannerBlackCorrection"),
    ("enlarger_lens_blur", "/enlargerLensBlur"),
    ("enlarger_dichroics", "/enlargerDichroics"),
    ("paper_surface", "/paperSurface"),
    ("glare_model", "/glareModel"),
    ("halation_base_material", "/halationBaseMaterial"),
    ("enlarger_callier_q", "/enlargerCallierQ"),
    ("bw_silver_tone", "/bwSilverTone"),
    ("camera_ssf_profile", "/cameraSsfProfile"),
    ("fuji_fourth_layer", "/fujiFourthLayer"),
    ("grain_model", "/grainModel"),
    ("scanner_model", "/scannerModel"),
    ("scanner_amount", "/scannerAmount"),
    ("dir_couplers_active", "/effects/couplersActive"),
    ("antihalation_removed", "/effects/antihalationRemoved"),
];

pub(super) fn n(value: &Value) -> f64 {
    value.as_f64().unwrap_or_default()
}

pub(super) fn enabled(value: &Value) -> bool {
    value == true
}

pub(super) fn capability(hello: &Value, feature: &str) -> bool {
    !hello["capabilities"]["backend"]["unsupported_features"]
        .as_array()
        .is_some_and(|features| features.iter().any(|f| f == feature))
}

pub(super) fn format_mm(params: &Value, aspect: f64, scale: f64) -> f64 {
    let side = if params["filmSide"] == "long" {
        1.0
    } else {
        aspect.max(1.0)
    };
    (n(&params["sideLengthMM"]) * side * scale.max(1.0)).clamp(4.0, 200.0)
}

fn bound(p: &Value, key: &str) -> f64 {
    let field = field(&format!("params.{key}")).unwrap();
    n(&p[key]).clamp(n(&field["min"]), n(&field["max"]))
}

// Keep the persisted key out of host requests. Inactive layers must leave
// the print cache and the legacy payload unchanged.
pub(super) fn host_adjustments(out: &mut Value) {
    // Map sidecar keys once for preview, analysis, comparison and export.
    // render_view silently ignores the persisted "local" key.
    let adjustments = out.as_object_mut().unwrap();
    let local = adjustments
        .shift_remove("local")
        .unwrap_or_else(|| json!([]));
    adjustments.insert("localAdjustments".into(), local);

    if let Some(layers) = out
        .as_object_mut()
        .and_then(|a| a.shift_remove("dodgeBurn"))
        .map(|raw| super::local_recipe::optical_for_host(&raw))
        && layers.as_array().is_some_and(|items| {
            items
                .iter()
                .any(|layer| layer["enabled"] != false && n(&layer["ev"]) != 0.0)
        })
    {
        out["opticalDodgeBurn"] = layers;
    }
}

pub(super) fn decode(decode: &Value, raw: bool) -> Value {
    let mut out = json!({});
    let profile = &decode["cameraProfile"];
    if profile["source"] == "embedded" {
        out["camera_profile"] = json!({"source": "embedded"});
    } else if profile["source"] == "file"
        && let Some(path) = profile["path"]
            .as_str()
            .map(str::trim)
            .filter(|s| !s.is_empty())
    {
        out["camera_profile"] = json!({"source":"file","path":path});
    }
    if !raw {
        if let Some(space) = decode["inputColorSpaceOverride"].as_str() {
            out["input_color_space_override"] = json!(space);
        }
        return if out == json!({}) { Value::Null } else { out };
    }
    out["white_balance"] = json!({"mode": "as_shot"});
    if decode["colorCalibration"] == "dng-dual" {
        out["color_calibration"] = json!("dng-dual");
    }
    if decode["lensOpcodes"] == "apply" {
        out["lens_opcodes"] = json!("apply");
    }
    let selection = &decode["lensSelection"];
    if let Some(lens) = selection["lens"]
        .as_str()
        .map(str::trim)
        .filter(|v| !v.is_empty())
    {
        let mut selected = json!({"lens":lens});
        if let Some(camera) = selection["camera"]
            .as_str()
            .map(str::trim)
            .filter(|v| !v.is_empty())
        {
            selected["camera"] = json!(camera);
        }
        for (key, wire) in [("focalMm", "focal_mm"), ("aperture", "aperture")] {
            if selection[key].is_number() {
                selected[wire] = selection[key].clone();
            }
        }
        out["lens_selection"] = selected;
    }
    if matches!(
        decode["whiteBalance"].as_str(),
        Some("Daylight" | "Cloudy" | "Shade" | "Tungsten" | "Fluorescent" | "Custom")
    ) {
        out["white_balance"] = json!({"mode": "custom", "temperature_k": n(&decode["temperature"]).clamp(2000.0, 50000.0),
            "tint": n(&decode["tint"]).clamp(-150.0, 150.0)});
    }
    if enabled(&decode["lensCorrection"]) {
        out["lens_correction"] = json!(true);
        for key in ["distortion", "tca", "vignetting"] {
            if decode["lensEffects"][key] == false {
                out["lens_effects"][key] = json!(false);
            }
        }
    }
    out
}

fn add_fields(out: &mut Value, source: &Value, fields: &[(&str, &str)]) {
    for (wire, pointer) in fields {
        out[*wire] = source.pointer(pointer).cloned().unwrap_or(Value::Null);
    }
}

pub(super) fn encode(p: &Value, hello: &Value, film: &Value, paper: &Value, blue: bool) -> Value {
    let mut out = Value::Object(Map::new());
    add_fields(&mut out, p, FIELDS);
    if !p["autoExposureMethod"].is_null() {
        out["auto_exposure_method"] = p["autoExposureMethod"].clone();
    }
    let effects = &p["effects"];
    let print_effects = enabled(&p["printEffects"]);
    let di_supported = capability(hello, "digital_intermediate");
    let di = di_supported && enabled(&p["digitalIntermediate"]);
    let scanning = enabled(&p["scanFilm"]);
    let paper_bw = enabled(&paper["monochrome"]);
    let film_bw = enabled(&film["monochrome"]);
    let cal = &CONTRACT["edrCalibration"][p["printStock"].as_str().unwrap_or_default()];
    let match_edr = !paper["pack"].is_null() || cal.is_null() || cal == &p["filmStock"];
    let edge = super::frame::edge_on(p, hello);
    let d76 = p["filmStock"] == "kodak_tri_x_400"
        && (if edge {
            super::frame::format(&p["filmEdge"]["format"])["gauge"].clone()
        } else {
            p["filmFrame"].clone()
        }) == "135";
    let minutes = if d76 {
        p["development"]["trixD76Minutes"].as_u64().unwrap_or(0)
    } else {
        0
    };
    let development = enabled(&p["development"]["active"]);
    out["grain_sublayers_active"] =
        json!(enabled(&p["grainActive"]) && enabled(&effects["grainLayered"]) && !film_bw);
    out["print_exposure"] = json!(
        2.0_f64
            .powf(-n(&p["printBrightnessStops"]))
            .clamp(0.05, 20.0)
    );
    out["y_filter_shift"] = json!(n(&p["yFilterShift"]).clamp(-1.0, 1.0));
    out["m_filter_shift"] = json!(n(&p["mFilterShift"]).clamp(-1.0, 1.0));
    out["filter_shift_scale"] = json!(40);
    out["glare_active"] = json!(enabled(&p["glareActive"]) && print_effects);
    out["extended_dynamic_range"] = json!(
        enabled(&p["extendedDynamicRange"])
            && !scanning
            && !enabled(&p["digitalIntermediate"])
            && !paper_bw
            && match_edr
    );
    out["preflash_exposure"] = json!(if print_effects {
        n(&p["preflashExposure"]).clamp(0.0, 1.0)
    } else {
        0.0
    });
    out["print_grain_amount"] = json!(if print_effects {
        n(&p["printGrainAmount"]).clamp(0.0, 2.0)
    } else {
        0.0
    });
    for (key, wire) in [
        ("lensBlurUm", "lens_blur_um"),
        ("densityCurveGamma", "density_curve_gamma"),
        ("scannerLensBlur", "scanner_lens_blur"),
    ] {
        out[wire] = json!(bound(p, key));
    }
    for (key, wire) in [
        ("halation", "halation_amount"),
        ("scatter", "halation_scatter_amount"),
        ("grain", "grain_amount"),
        ("couplers", "dir_couplers_amount"),
        ("glare", "glare_amount"),
        ("highlightBoost", "halation_boost_ev"),
        ("highlightHeadroom", "halation_headroom_ev"),
    ] {
        let range = &CONTRACT["effectRanges"][key];
        let factor = if key == "grain" {
            CONTRACT["stockGrain"][p["filmStock"].as_str().unwrap_or_default()]
                .as_f64()
                .unwrap_or(1.0)
        } else {
            1.0
        };
        out[wire] = json!((n(&effects[key]) * factor).clamp(n(&range[0]), n(&range[1])));
    }
    out["trix_d76_minutes"] = json!(minutes);
    out["development_active"] = json!(development && minutes == 0);
    if development {
        out["development_push_stops"] = json!(n(&p["development"]["pushStops"]).clamp(-3.0, 3.0));
        out["development_temperature_c"] =
            json!(n(&p["development"]["temperatureC"]).clamp(18.0, 24.0));
    }
    if film_bw && paper_bw {
        out["c_filter_neutral"] = json!(0);
        out["m_filter_neutral"] = json!(0);
        out["y_filter_neutral"] = json!(68);
    }
    if di_supported {
        out["digital_intermediate"] = json!(di);
        out["digital_intermediate_blue_compensation"] = json!(di && blue);
    }
    if capability(hello, "contrast_mask") {
        let mask = &p["contrastMask"];
        add_fields(
            &mut out,
            mask,
            &[
                ("contrast_mask_highlights", "/highlights"),
                ("contrast_mask_shadows", "/shadows"),
                ("contrast_mask_core", "/core"),
                ("contrast_mask_scheme", "/scheme"),
            ],
        );
        out["contrast_mask_active"] = json!(enabled(&mask["active"]) && print_effects);
        out["contrast_mask_scale"] = json!(n(&mask["scale"]).clamp(0.002, 0.12));
    }
    if capability(hello, "scene_latitude_mapping") {
        let pair = enabled(&p["filmEdge"]["pair"]);
        let right = enabled(&p["placementIsRight"]);
        let (primary, secondary) = if right {
            (&p["sceneLatitudeOther"], &p["sceneLatitude"])
        } else {
            (&p["sceneLatitude"], &p["sceneLatitudeOther"])
        };
        add_fields(
            &mut out,
            primary,
            &[
                ("scene_latitude_norm", "/norm"),
                ("scene_latitude_highlight_knee", "/highlightKnee"),
                ("scene_latitude_highlight_room", "/highlightRoom"),
                ("scene_latitude_shadow_knee", "/shadowKnee"),
                ("scene_latitude_shadow_room", "/shadowRoom"),
                ("scene_latitude_rolloff", "/rolloff"),
                ("scene_latitude_max_lift", "/maxLift"),
            ],
        );
        out["scene_latitude_active"] = json!(enabled(&primary["active"]) && (!di || scanning));
        out["scene_latitude_split"] = json!(if pair {
            n(&p["pairSplit"]).clamp(0.0, 1.0)
        } else {
            0.0
        });
        if pair {
            add_fields(
                &mut out,
                secondary,
                &[
                    ("scene_latitude_b_highlight_knee", "/highlightKnee"),
                    ("scene_latitude_b_highlight_room", "/highlightRoom"),
                    ("scene_latitude_b_shadow_knee", "/shadowKnee"),
                    ("scene_latitude_b_shadow_room", "/shadowRoom"),
                ],
            );
            out["scene_latitude_b_active"] =
                json!(enabled(&secondary["active"]) && (!di || scanning));
        }
    }
    super::frame::edge_delta(&mut out, p, hello);
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn optical_wire_uses_desktop_geometry_defaults_limits_and_visibility() {
        let mut layers = vec![json!({"kind":"future","ev":1})];
        layers.push(json!({"kind":"brush","id":"paint","ev":6,"opacity":0.25,
            "strokes":[{"points":[[-1,2]]}],"components":[{"op":"subtract","kind":"radial"}]}));
        layers.extend((0..18).map(|i| json!({"kind":"radial","id":format!("r-{i}"),"ev":-2})));
        let mut grade = json!({"dodgeBurn":layers});
        host_adjustments(&mut grade);
        let optical = grade["opticalDodgeBurn"].as_array().unwrap();
        assert_eq!(optical.len(), 16);
        let first = &optical[0];
        assert_eq!(first["id"], "paint");
        assert_eq!(first["ev"], 4.0);
        assert_eq!(first["radius"], 0.3);
        assert_eq!(first["strokes"][0]["points"], json!([[0.0, 1.0]]));
        assert_eq!(first["components"][0]["radius"], 0.3);
        assert!(first.get("opacity").is_none() && first.get("exposure").is_none());
        let mut inactive = json!({"dodgeBurn":[{"kind":"future","ev":1},{"kind":"radial","ev":-2,"enabled":false}]});
        host_adjustments(&mut inactive);
        assert!(inactive.get("opticalDodgeBurn").is_none());
    }

    #[test]
    fn optional_decode_settings_survive_native_recipe_and_use_host_keys() {
        let raw = json!({"decode": {
            "lensCorrection": true, "lensEffects": {"tca":false},
            "lensSelection": {"lens":"Example", "focalMm":35},
            "cameraProfile":{"source":"file","path":"example.dcp"},
            "colorCalibration":"dng-dual"
        }});
        let edit = super::super::recipe::editable(&raw, &mut 0);
        let mut settings = edit["decode"].clone();
        let wire = decode(&settings, true);
        assert_eq!(wire["lens_effects"], json!({"tca": false}));
        assert_eq!(
            wire["lens_selection"],
            json!({"lens":"Example","focal_mm":35})
        );
        assert_eq!(wire["camera_profile"], raw["decode"]["cameraProfile"]);
        assert_eq!(wire["color_calibration"], "dng-dual");
        assert_eq!(
            decode(&settings, false),
            json!({"camera_profile":raw["decode"]["cameraProfile"]})
        );
        settings["lensCorrection"] = json!(false);
        settings["lensOpcodes"] = json!("apply");
        let wire = decode(&settings, true);
        assert_eq!(wire["lens_opcodes"], "apply");
        assert!(wire.get("lens_effects").is_none());
        assert_eq!(
            decode(&json!({}), true),
            json!({"white_balance":{"mode":"as_shot"}})
        );
    }
}
