use super::{CONTRACT, recipe::javascript_number};
use serde_json::{Value, json};

fn number(value: &Value, fallback: f64) -> f64 {
    value.as_f64().unwrap_or(fallback)
}

fn brush(raw: &Value) -> Vec<Value> {
    raw.as_array()
        .into_iter()
        .flatten()
        .take(128)
        .filter_map(|stroke| {
            let points: Vec<_> = stroke["points"]
                .as_array()
                .into_iter()
                .flatten()
                .take(4096)
                .filter_map(|point| {
                    let p = point.as_array()?;
                    let x = javascript_number(p.first()?)?.clamp(0.0, 1.0);
                    let y = javascript_number(p.get(1)?)?.clamp(0.0, 1.0);
                    Some(json!([x, y]))
                })
                .collect();
            if points.is_empty() {
                return None;
            }
            let mut out = json!({
                "points": points,
                "radius": number(&stroke["radius"], 0.04).clamp(0.0005, 0.5),
                "feather": number(&stroke["feather"], 0.5).clamp(0.01, 1.0),
            });
            if stroke["erase"] == true {
                out["erase"] = json!(true);
            }
            Some(out)
        })
        .collect()
}

pub(super) fn decode(raw: &Value, next: &mut u64) -> Value {
    let mut layers = Vec::new();
    for sidecar in raw.as_array().into_iter().flatten() {
        let Some(kind) = sidecar["kind"].as_str().filter(|kind| {
            CONTRACT["maskKinds"]
                .as_array()
                .unwrap()
                .iter()
                .any(|v| v == *kind)
        }) else {
            continue;
        };
        let id = sidecar["id"]
            .as_str()
            .filter(|s| !s.is_empty())
            .map(str::to_owned)
            .unwrap_or_else(|| {
                let id = format!("local-{next}");
                *next = next.saturating_add(1);
                id
            });
        *next = next.saturating_add(1); // createLocalAdjustment also advances the identifier.
        let mut layer = json!({"id": id, "kind": kind, "invert": sidecar["invert"] == true});
        for (key, default) in [
            ("x0", 0.5),
            ("x1", 0.5),
            ("y0", 0.0),
            ("y1", 1.0),
            ("cx", 0.5),
            ("cy", 0.5),
        ] {
            layer[key] = json!(number(&sidecar[key], default).clamp(-1.0, 2.0));
        }
        let (min, max) = if kind == "brush" {
            (0.0005, 0.3)
        } else {
            (0.02, 2.0)
        };
        layer["radius"] = json!(number(&sidecar["radius"], 0.5).clamp(min, max));
        layer["feather"] = json!(number(&sidecar["feather"], 0.35).clamp(0.0, 2.0));
        layer["exposure"] = json!(number(&sidecar["exposure"], 0.0).clamp(-4.0, 4.0));
        for key in [
            "contrast",
            "saturation",
            "temperature",
            "tint",
            "highlights",
            "shadows",
        ] {
            layer[key] = json!(number(&sidecar[key], 0.0).clamp(-100.0, 100.0));
        }
        for (key, min, max) in [
            ("radiusY", 0.02, 2.0),
            ("angle", -180.0, 180.0),
            ("opacity", 0.0, 1.0),
            ("grayscale", 0.0, 100.0),
            ("lumaLow", -0.5, 1.5),
            ("lumaHigh", -0.5, 1.5),
            ("lumaFeather", 0.0, 0.5),
            ("colorHue", 0.0, 360.0),
            ("colorTolerance", 0.0, 180.0),
            ("colorSaturation", 0.0, 1.0),
        ] {
            if let Some(value) = sidecar[key].as_f64() {
                layer[key] = json!(value.clamp(min, max));
            }
        }
        if kind == "brush"
            || kind == "subject" && sidecar["strokes"].as_array().is_some_and(|s| !s.is_empty())
        {
            layer["strokes"] = json!(brush(&sidecar["strokes"]));
        }
        if matches!(kind, "brush" | "subject") && sidecar["brushErase"] == true {
            layer["brushErase"] = json!(true);
        }
        if kind == "subject" {
            for (key, min, max) in [("brushRadius", 0.0005, 0.3), ("brushFeather", 0.05, 1.0)] {
                if let Some(value) = sidecar[key].as_f64() {
                    layer[key] = json!(value.clamp(min, max));
                }
            }
        }
        layers.push(layer);
        if layers.len() == 16 {
            break;
        }
    }
    for layer in &layers {
        if let Some(suffix) = layer["id"]
            .as_str()
            .and_then(|id| id.strip_prefix("local-"))
            && suffix.bytes().all(|b| b.is_ascii_digit())
            && let Ok(id) = suffix.parse::<u64>()
        {
            *next = (*next).max(id.saturating_add(1));
        }
    }
    json!(layers)
}
