use super::{
    CONTRACT,
    wire::{capability, enabled, format_mm, n},
};
use serde_json::{Value, json};

pub(super) fn fit_crop(geometry: &mut Value, photo: &Value) {
    let dimensions = [n(&photo["width"]).max(1.0), n(&photo["height"]).max(1.0)];
    let crop = &geometry["crop"];
    let size = [n(&crop["width"]), n(&crop["height"])];
    let center = [
        (n(&crop["x"]) + size[0] / 2.0).clamp(0.0, 1.0),
        (n(&crop["y"]) + size[1] / 2.0).clamp(0.0, 1.0),
    ];
    let angle = n(&geometry["angle"]);
    let (sin, cos) = (angle * std::f64::consts::PI / 180.0).sin_cos();
    let fits = |scale: f64| {
        [-1.0, 1.0].into_iter().all(|x| {
            [-1.0, 1.0].into_iter().all(|y| {
                let px = x * size[0] * scale / 2.0 * dimensions[0];
                let py = y * size[1] * scale / 2.0 * dimensions[1];
                let u = center[0] + (px * cos - py * sin) / dimensions[0];
                let v = center[1] + (px * sin + py * cos) / dimensions[1];
                (-1e-6..=1.0 + 1e-6).contains(&u) && (-1e-6..=1.0 + 1e-6).contains(&v)
            })
        })
    };
    let scale = if fits(1.0) {
        1.0
    } else {
        let (mut lo, mut hi) = (0.0, 1.0);
        for _ in 0..40 {
            let mid = (lo + hi) / 2.0;
            if fits(mid) {
                lo = mid;
            } else {
                hi = mid;
            }
        }
        lo
    };
    let mut fitted = [size[0] * scale, size[1] * scale];
    let mut origin = [center[0] - fitted[0] / 2.0, center[1] - fitted[1] / 2.0];
    if angle == 0.0 {
        for i in 0..2 {
            if origin[i] < 0.0 && origin[i] > -1e-5 {
                fitted[i] += origin[i];
                origin[i] = 0.0;
            }
            let edge = origin[i] + fitted[i];
            if edge > 1.0 && edge < 1.0 + 1e-5 {
                fitted[i] = 1.0 - origin[i];
            }
        }
    }
    geometry["crop"] =
        json!({"x": origin[0], "y": origin[1], "width": fitted[0], "height": fitted[1]});
}

pub(super) fn frame_gate(edit: &mut Value, photo: &Value) {
    let width = n(&photo["width"]);
    let height = n(&photo["height"]);
    if width <= 0.0 || height <= 0.0 {
        return;
    }
    let edge = &edit["params"]["filmEdge"];
    let film = format(&edge["format"]);
    let (along, across) = if enabled(&edge["pair"]) {
        (37.0, 24.0)
    } else {
        (n(&film["long"]), n(&film["short"]))
    };
    let crop = &edit["geometry"]["crop"];
    let w = n(&crop["width"]);
    let h = n(&crop["height"]);
    let ratio = if w * width >= h * height {
        along / across
    } else {
        across / along
    };
    let new_width = ((w * width * h * height).max(1.0) * ratio).sqrt();
    let new_height = new_width / ratio;
    let nw = new_width / width;
    let nh = new_height / height;
    let fitted = json!({
        "x": n(&crop["x"]) + w / 2.0 - nw / 2.0, "y": n(&crop["y"]) + h / 2.0 - nh / 2.0,
        "width": nw, "height": nh,
    });
    edit["geometry"]["lockedRatio"] = json!(ratio);
    edit["geometry"]["crop"] = fitted;
    fit_crop(&mut edit["geometry"], photo);
    edit["geometry"]["intendedSize"] = json!({
        "width": edit["geometry"]["crop"]["width"], "height": edit["geometry"]["crop"]["height"],
    });
}

pub(super) fn format(id: &Value) -> &'static Value {
    CONTRACT["edgeFormats"]
        .as_array()
        .unwrap()
        .iter()
        .find(|format| &format["id"] == id)
        .unwrap_or(&Value::Null)
}

pub(super) fn edge_on(p: &Value, hello: &Value) -> bool {
    capability(hello, "overscan")
        && enabled(&p["filmEdge"]["active"])
        && !format(&p["filmEdge"]["format"]).is_null()
}

fn date_camera(p: &Value, edge: bool) -> &'static Value {
    format(if edge {
        &p["filmEdge"]["format"]
    } else {
        &p["dateBack"]["camera"]
    })
}

fn date_prints(face: &Value, camera: &Value, edge: bool) -> bool {
    !camera.is_null()
        && camera.get("panoramic").is_none()
        && (edge || face != "data" && camera["gauge"] != "120")
}

fn date_on(p: &Value, hello: &Value) -> bool {
    let edge = edge_on(p, hello);
    let date = &p["dateBack"];
    capability(hello, "date_imprint")
        && enabled(&date["active"])
        && date_prints(&date["face"], date_camera(p, edge), edge)
        && (date["face"] == "data" || date["placement"] == "frame" || edge)
}

pub(super) fn geometry_for(edit: &Value, p: &Value, hello: &Value) -> (Value, Value) {
    let geometry = &edit["geometry"];
    let default = &CONTRACT["photoDefaults"]["geometry"];
    if !enabled(&edit["noFilm"]) && (edge_on(p, hello) || date_on(p, hello) && !identity(geometry))
    {
        (default.clone(), geometry.clone())
    } else {
        (geometry.clone(), default.clone())
    }
}

fn identity(geometry: &Value) -> bool {
    let identity = &CONTRACT["photoDefaults"]["geometry"];
    ["x", "y", "width", "height"]
        .iter()
        .all(|key| n(&geometry["crop"][key]) == n(&identity["crop"][key]))
        && n(&geometry["angle"]) == 0.0
        && n(&geometry["quarterTurns"]) == 0.0
        && !enabled(&geometry["flipH"])
        && !enabled(&geometry["flipV"])
}

fn cut_size(geometry: &Value, width: f64, height: f64) -> (f64, f64) {
    let x = (n(&geometry["crop"]["width"]) * width).round().max(1.0);
    let y = (n(&geometry["crop"]["height"]) * height).round().max(1.0);
    if geometry["quarterTurns"]
        .as_u64()
        .unwrap_or_default()
        .is_multiple_of(2)
    {
        (x, y)
    } else {
        (y, x)
    }
}

fn frame_key(g: &Value) -> String {
    format!(
        "{:.6},{:.6},{:.6},{:.6},{:.4},{},{},{}",
        n(&g["crop"]["x"]),
        n(&g["crop"]["y"]),
        n(&g["crop"]["width"]),
        n(&g["crop"]["height"]),
        n(&g["angle"]),
        g["quarterTurns"].as_u64().unwrap_or(0),
        u8::from(enabled(&g["flipH"])),
        u8::from(enabled(&g["flipV"]))
    )
}

fn capture_date(metadata: &Value, order: &Value) -> Option<String> {
    let date = metadata["datetime_original"].as_str()?;
    let (head, tail) = date.split_at_checked(10)?;
    if !tail.is_empty() && !tail.starts_with('T') && !tail.starts_with(char::is_whitespace) {
        return None;
    }
    let bytes = head.as_bytes();
    if !(matches!(bytes[4], b':' | b'-') && matches!(bytes[7], b':' | b'-')) {
        return None;
    }
    let digits = |start, end| {
        let s: &str = head.get(start..end)?;
        s.bytes()
            .all(|b| b.is_ascii_digit())
            .then(|| s.parse::<u32>().ok())
            .flatten()
    };
    let year = digits(0, 4)?;
    let month = digits(5, 7)?;
    let day = digits(8, 10)?;
    let leap = year.is_multiple_of(4) && (!year.is_multiple_of(100) || year.is_multiple_of(400));
    let limit = [
        31,
        if leap { 29 } else { 28 },
        31,
        30,
        31,
        30,
        31,
        31,
        30,
        31,
        30,
        31,
    ];
    if year <= 1800 || !(1..=12).contains(&month) || !(1..=limit[month as usize - 1]).contains(&day)
    {
        return None;
    }
    let short = year % 100;
    Some(if order == "us" {
        format!("{month} {day} '{short:02}")
    } else {
        format!("'{short:02} {month} {day}")
    })
}

fn shooting_text(meta: &Value) -> String {
    let decimal = |n: f64| format!("{n:.1}").trim_end_matches(".0").to_owned();
    let mut fields = Vec::new();
    if let Some(time) = meta["shutter_s"].as_f64().filter(|t| *t > 0.0) {
        fields.push(if time >= 1.0 {
            format!("{}s", decimal(time))
        } else {
            format!("1/{:.0}", (1.0 / time).round())
        });
    }
    if let Some(aperture) = meta["aperture"].as_f64().filter(|n| *n > 0.0) {
        fields.push(format!("F{}", decimal(aperture)));
    }
    if let Some(mode) = meta["exposure_program"]
        .as_u64()
        .and_then(|n| ["", "M", "P", "A", "S"].get(n as usize))
        .filter(|s| !s.is_empty())
    {
        fields.push((*mode).to_owned());
    }
    let bias = (n(&meta["exposure_bias_ev"]) * 10.0 + 0.5).floor() / 10.0;
    if bias != 0.0 {
        fields.push(format!("{bias:+.1}"));
    }
    if let Some(focal) = meta["focal_35mm"].as_f64().filter(|n| *n > 0.0) {
        fields.push(format!("{:.0}mm", focal.round()));
    }
    while fields.join(" ").len() > 22 {
        fields.pop();
    }
    fields.join(" ")
}

fn edge_label(stock: &Value, camera: &Value) -> String {
    let id = stock["id"].as_str().unwrap_or_default();
    let label = &CONTRACT["edgeLabels"][id][usize::from(camera["gauge"] == "120")];
    if let Some(label) = label.as_str() {
        return label.to_owned();
    }
    stock["name"]
        .as_str()
        .unwrap_or_default()
        .split('(')
        .next()
        .unwrap_or_default()
        .trim()
        .to_uppercase()
}

pub(super) fn photo_params(
    mut p: Value,
    g: &Value,
    info: &Value,
    film: &Value,
    recalculates: bool,
) -> Value {
    let (width, height) = (n(&info["width"]), n(&info["height"]));
    let (cut_w, cut_h) = cut_size(g, width, height);
    let aspect = |w: f64, h: f64| w.max(h) / w.min(h).max(1.0);
    let effect_aspect = if recalculates {
        aspect(cut_w, cut_h)
    } else {
        aspect(width, height)
    };
    let crop_scale = if recalculates {
        1.0 / n(&g["crop"]["width"])
            .max(n(&g["crop"]["height"]))
            .max(0.001)
    } else {
        1.0
    };
    let format_mm = format_mm(&p, effect_aspect, crop_scale);
    p["filmFormatMM"] = json!(format_mm);
    let metadata = &info["metadata"];
    let edge = format(&p["filmEdge"]["format"]);
    let camera = if enabled(&p["filmEdge"]["active"]) && !edge.is_null() {
        &edge["id"]
    } else {
        ["135", "135_half", "120_645"]
            .iter()
            .map(|id| format(&json!(id)))
            .find(|candidate| {
                (n(&candidate["long"]) - format_mm).abs() <= 1.0
                    && (n(&candidate["short"]) - format_mm / aspect(width, height)).abs() <= 1.0
            })
            .map_or(&Value::Null, |format| &format["id"])
    };
    let key = frame_key(g);
    p["filmEdge"]["edgeText"] = json!(edge_label(film, edge));
    p["filmEdge"]["fNumber"] = json!(n(&metadata["aperture"]));
    p["filmEdge"]["framing"] = json!(key);
    p["dateBack"]["camera"] = camera.clone();
    let data = shooting_text(metadata);
    p["dateBack"]["text"] = if p["dateBack"]["face"] == "data" {
        json!(data)
    } else {
        json!(capture_date(metadata, &p["dateBack"]["order"]).unwrap_or_default())
    };
    p["dateBack"]["dataText"] = json!(data);
    p["dateBack"]["framing"] = json!(if identity(g) { "" } else { &key });
    p["dateBack"]["frameScale"] = json!(cut_w.max(cut_h) / width.max(height).max(1.0));
    p
}

pub(super) fn edge_delta(out: &mut Value, p: &Value, hello: &Value) {
    let edge = edge_on(p, hello);
    let edge_settings = &p["filmEdge"];
    let pair = enabled(&edge_settings["pair"]);
    let date = &p["dateBack"];
    let active = date_on(p, hello);
    let camera = date_camera(p, edge);
    let cropped = !edge && active && date["framing"].as_str().is_some_and(|key| !key.is_empty());
    let format_mm = n(&p["filmFormatMM"]) * if cropped { n(&date["frameScale"]) } else { 1.0 };
    out["film_format_mm"] = json!(format_mm.clamp(4.0, 200.0));
    if capability(hello, "overscan") {
        out["overscan_active"] = json!(edge);
        out["overscan_pair"] = json!(pair);
        if edge {
            for (wire, key) in [
                ("format", "format"),
                ("mode", "view"),
                ("gate", "gate"),
                ("holes", "holes"),
                ("edge_text", "edgeText"),
            ] {
                out[format!("overscan_{wire}")] = edge_settings[key].clone();
            }
            for (wire, key, limit) in [
                ("camera_seed", "cameraSeed", 2147483647.0),
                ("frame_seed", "frameSeed", 2147483647.0),
                ("frame_number", "frameNumber", 99.0),
            ] {
                out[format!("overscan_{wire}")] =
                    json!((n(&edge_settings[key]) + 0.5).floor().clamp(0.0, limit) as u32);
            }
            for (wire, key, limit) in [
                ("fog", "fog", 4.0),
                ("falloff", "falloff", 1.5),
                ("leaks", "leaks", 4.0),
                ("f_number", "fNumber", 64.0),
            ] {
                out[format!("overscan_{wire}")] = json!(n(&edge_settings[key]).clamp(0.0, limit));
            }
        }
    }
    if capability(hello, "date_imprint") {
        out["date_imprint_active"] = json!(active);
    }
    if !active {
        return;
    }
    if !(capability(hello, "overscan") && enabled(&edge_settings["active"])) {
        out["overscan_format"] = json!(date["camera"].as_str().unwrap_or("135"));
    }
    let scale = if cropped && !camera.is_null() {
        (format_mm / n(&camera["long"])).clamp(0.05, 1.0)
    } else {
        1.0
    };
    out["date_imprint_style"] = date["face"].clone();
    out["date_imprint_text"] = if date["customText"].is_null() {
        date["text"].clone()
    } else {
        date["customText"].clone()
    };
    out["date_imprint_text_b"] = if pair {
        date["textB"].clone()
    } else {
        json!("")
    };
    out["date_imprint_placement"] = date["placement"].clone();
    out["date_imprint_corner"] = date["corner"].clone();
    out["date_imprint_inset_x"] = json!((n(&date["insetXMM"]) * scale).clamp(0.0, 30.0));
    out["date_imprint_inset_y"] = json!((n(&date["insetYMM"]) * scale).clamp(0.0, 30.0));
    let size = n(&date["size"]);
    let size = if date["face"] == "data" && camera["id"] == "135_half" {
        size.min(1.0)
    } else {
        size
    };
    out["date_imprint_size"] = json!((size * scale).clamp(0.4, 3.0));
    out["date_imprint_ev"] = json!(n(&date["brightnessEV"]).clamp(-2.0, 8.0));
    out["date_imprint_data_text"] = if enabled(&date["withData"])
        && date["face"] != "data"
        && date_prints(&json!("data"), camera, edge)
    {
        date["dataText"].clone()
    } else {
        json!("")
    };
}

pub(super) fn pair_params(p: Value, pair: &Value, info: &Value, film: &Value) -> Value {
    let defaults = &CONTRACT["photoDefaults"];
    let shape = &defaults["geometry"];
    let mut first = info["pair_info"]["left"]["metadata"].clone();
    if first.is_null() {
        first = json!({});
    }
    let shots = json!({"width": 3, "height": 2, "metadata": first});
    let mut p = photo_params(p, shape, &shots, film, false);
    let saved = &defaults["params"];
    if ["filmFrame", "filmSide", "sideLengthMM"]
        .iter()
        .all(|key| p[*key] == saved[*key])
    {
        p["filmFrame"] = json!("Custom");
        p["filmSide"] = json!("long");
        p["sideLengthMM"] = json!(24);
    }
    let spacing = if enabled(&pair["onStrip"]) {
        1.0
    } else {
        pair["spacingMM"].as_f64().unwrap_or(1.0).clamp(0.5, 2.0)
    };
    p["filmFormatMM"] =
        json!(((36.0 + spacing) * format_mm(&p, 24.0 / 18.0, 1.0) / 24.0).clamp(4.0, 200.0));
    p["autoExposure"] = json!(false);
    p["exposureBaselineEV"] = json!(0);
    p["pairSplit"] = json!(0.5);
    p["filmEdge"]["format"] = json!("135_half");
    p["filmEdge"]["pair"] = json!(true);
    p["dateBack"]["camera"] = json!("135_half");
    p["dateBack"]["frameScale"] = json!(1);
    p["dateBack"]["framing"] = json!("");
    let second = &info["pair_info"]["right"]["metadata"];
    let text_b = if p["dateBack"]["face"] == "data" {
        shooting_text(second)
    } else {
        capture_date(second, &p["dateBack"]["order"]).unwrap_or_default()
    };
    p["dateBack"]["textB"] = json!(text_b);
    p
}
