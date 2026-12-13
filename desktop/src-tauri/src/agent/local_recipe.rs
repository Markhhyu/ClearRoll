use super::{CONTRACT, recipe::javascript_number};
use serde::Deserialize;
use serde_json::{Value, json};
use std::sync::LazyLock;

// Ordered fields keep the same validation order as the desktop contract.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub(super) struct MaskLimits {
    pub grade: Vec<(String, [f64; 2])>,
    pub optional: Vec<(String, [f64; 2])>,
    local_layers: usize,
    optical_layers: usize,
    pub optical_ev: [f64; 2],
}

impl MaskLimits {
    pub fn layers(&self, optical: bool) -> usize {
        if optical {
            self.optical_layers
        } else {
            self.local_layers
        }
    }
}

pub(super) static LIMITS: LazyLock<MaskLimits> = LazyLock::new(|| {
    serde_json::from_value(CONTRACT["maskLimits"].clone()).expect("generated mask limits")
});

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

fn kind(value: &Value) -> Option<&str> {
    value.as_str().filter(|kind| {
        CONTRACT["maskKinds"]
            .as_array()
            .unwrap()
            .iter()
            .any(|v| v == *kind)
    })
}

fn set_shape_coordinates(out: &mut Value, raw: &Value) {
    for (key, default) in [
        ("x0", 0.5),
        ("x1", 0.5),
        ("y0", 0.0),
        ("y1", 1.0),
        ("cx", 0.5),
        ("cy", 0.5),
    ] {
        // Preserve exact integer endpoints on already valid recipes.
        out[key] = match raw[key].as_f64() {
            Some(n) if (-1.0..=2.0).contains(&n) => raw[key].clone(),
            Some(n) => json!(n.clamp(-1.0, 2.0)),
            None => json!(default),
        };
    }
}

fn set_optional_range(out: &mut Value, raw: &Value, key: &str, min: f64, max: f64) {
    if let Some(value) = raw[key].as_f64() {
        out[key] = json!(value.clamp(min, max));
    }
}

fn components(raw: &[Value]) -> Vec<Value> {
    raw.iter()
        .filter_map(|saved| {
            let kind = kind(&saved["kind"])?;
            let op = saved["op"]
                .as_str()
                .filter(|op| matches!(*op, "union" | "intersect" | "subtract"))?;
            let mut shape = json!({
                "kind": kind,
                "op": op,
                "radius": number(&saved["radius"], 0.3).clamp(0.02, 2.0),
                "feather": number(&saved["feather"], 0.15).clamp(0.0, 2.0),
            });
            set_shape_coordinates(&mut shape, saved);
            set_optional_range(&mut shape, saved, "radiusY", 0.02, 2.0);
            set_optional_range(&mut shape, saved, "angle", -180.0, 180.0);
            if saved["invert"] == true {
                shape["invert"] = json!(true);
            }
            if matches!(kind, "brush" | "subject") {
                let strokes = brush(&saved["strokes"]);
                if !strokes.is_empty() {
                    shape["strokes"] = json!(strokes);
                }
            }
            Some(shape)
        })
        .take(4)
        .collect()
}

pub(super) fn decode(raw: &Value, next: &mut u64) -> Value {
    decode_layers(raw, next, false)
}

// Normalize only the render copy. The stored optical list may include
// fields or mask kinds from a newer writer that an unrelated edit must keep.
pub(super) fn optical_for_host(raw: &Value) -> Value {
    decode_layers(raw, &mut 1, true)
}

fn decode_layers(raw: &Value, next: &mut u64, optical: bool) -> Value {
    let prefix = if optical { "dodge-" } else { "local-" };
    let mut layers = Vec::new();
    for sidecar in raw.as_array().into_iter().flatten() {
        let Some(kind) = kind(&sidecar["kind"]) else {
            continue;
        };
        let id = sidecar["id"]
            .as_str()
            .filter(|s| !s.is_empty())
            .map(str::to_owned)
            .unwrap_or_else(|| {
                let id = format!("{prefix}{next}");
                *next = next.saturating_add(1);
                id
            });
        *next = next.saturating_add(1); // The desktop layer constructors also advance the identifier.
        let mut layer = json!({"id": id, "kind": kind, "invert": sidecar["invert"] == true});
        if let Some(name) = sidecar["name"]
            .as_str()
            .map(str::trim)
            .filter(|name| !name.is_empty())
        {
            let name: String = name
                .chars()
                .scan(0, |len, ch| {
                    *len += ch.len_utf16();
                    (*len <= 64).then_some(ch)
                })
                .collect();
            layer["name"] = json!(name);
        }
        if sidecar["enabled"].is_boolean() {
            layer["enabled"] = sidecar["enabled"].clone();
        }
        if let Some(shapes) = sidecar["components"]
            .as_array()
            .filter(|shapes| !shapes.is_empty())
        {
            layer["components"] = json!(components(shapes));
        }
        set_shape_coordinates(&mut layer, sidecar);
        let (min, max) = if kind == "brush" {
            (0.0005, 0.3)
        } else {
            (0.02, 2.0)
        };
        layer["radius"] = json!(number(&sidecar["radius"], 0.5).clamp(min, max));
        layer["feather"] = json!(number(&sidecar["feather"], 0.35).clamp(0.0, 2.0));
        for (key, min, max) in [("radiusY", 0.02, 2.0), ("angle", -180.0, 180.0)] {
            set_optional_range(&mut layer, sidecar, key, min, max);
        }
        if kind == "brush"
            || kind == "subject" && sidecar["strokes"].as_array().is_some_and(|s| !s.is_empty())
        {
            layer["strokes"] = json!(brush(&sidecar["strokes"]));
        }
        if optical {
            let [min, max] = LIMITS.optical_ev;
            layer["ev"] = json!(number(&sidecar["ev"], 0.0).clamp(min, max));
        } else {
            set_local_grade(&mut layer, sidecar, kind);
        }
        layers.push(layer);
        if layers.len() == LIMITS.layers(optical) {
            break;
        }
    }
    for layer in &layers {
        if let Some(suffix) = layer["id"].as_str().and_then(|id| id.strip_prefix(prefix))
            && suffix.bytes().all(|b| b.is_ascii_digit())
            && let Ok(id) = suffix.parse::<u64>()
        {
            *next = (*next).max(id.saturating_add(1));
        }
    }
    json!(layers)
}

fn set_local_grade(layer: &mut Value, sidecar: &Value, kind: &str) {
    for (key, [min, max]) in &LIMITS.grade {
        layer[key] = json!(number(&sidecar[key], 0.0).clamp(*min, *max));
    }
    for (key, [min, max]) in &LIMITS.optional {
        if kind != "subject" && matches!(key.as_str(), "brushRadius" | "brushFeather") {
            continue;
        }
        set_optional_range(layer, sidecar, key, *min, *max);
    }
    if matches!(kind, "brush" | "subject") && sidecar["brushErase"] == true {
        layer["brushErase"] = json!(true);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn preserves_saved_mask_names_visibility_and_components() {
        let raw = json!([{
            "id": "local-7", "kind": "radial", "name": "  草地  ", "enabled": false,
            "components": [
                {"kind": "radial", "op": "subtract", "cx": 0.8, "radius": 4, "invert": true},
                {"kind": "linear", "op": "unsupported"},
                {"kind": "brush", "op": "union", "strokes": [{"points": [[0.2, 0.6]]}]}
            ],
        }]);
        let mut next = 1;
        let saved = decode(&raw, &mut next);
        let layer = &saved[0];
        assert_eq!(layer["name"], "草地");
        assert_eq!(layer["enabled"], false);
        let components = layer["components"].as_array().unwrap();
        assert_eq!(components.len(), 2);
        assert_eq!(components[0]["op"], "subtract");
        assert_eq!(components[0]["radius"].as_f64(), Some(2.0));
        assert_eq!(components[0]["invert"], true);
        assert_eq!(components[1]["strokes"][0]["points"], json!([[0.2, 0.6]]));
        assert_eq!(decode(&saved, &mut next), saved);
    }
}
