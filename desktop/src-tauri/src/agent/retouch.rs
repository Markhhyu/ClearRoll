//! Match shared/retouch.ts for both private exports and open rendering sessions.
use super::recipe;
use serde_json::{Value, json};

pub(super) fn wire(raw: &Value) -> Vec<Value> {
    let mut out = Vec::new();
    for op in array(raw).iter().take(64) {
        let mode = op["mode"]
            .as_str()
            .filter(|mode| matches!(*mode, "smart" | "clone" | "heal"))
            .unwrap_or("fast");
        let sampled = matches!(mode, "clone" | "heal");
        if sampled && !valid_source(&op["source"]) {
            continue;
        }
        let mut strokes = Vec::new();
        for saved in array(&op["strokes"]).iter().take(128) {
            let points: Vec<_> = array(&saved["points"])
                .iter()
                .take(4096)
                .filter_map(|point| {
                    let entries = point.as_array()?.get(..2)?;
                    Some([
                        recipe::javascript_number(&entries[0])?.clamp(0.0, 1.0),
                        recipe::javascript_number(&entries[1])?.clamp(0.0, 1.0),
                    ])
                })
                .collect();
            if !points.is_empty() {
                let mut stroke = json!({
                    "points": points,
                    "radius": saved["radius"].as_f64().unwrap_or(0.03).clamp(0.002, 0.35),
                });
                if saved["erase"] == true {
                    stroke["erase"] = json!(true);
                }
                strokes.push(stroke);
            }
        }
        if !strokes.iter().any(|stroke| stroke["erase"] != true) {
            continue;
        }
        let id = op["id"]
            .as_str()
            .map(str::trim)
            .filter(|id| !id.is_empty())
            .map_or_else(|| format!("retouch-{}", out.len() + 1), str::to_owned);
        let mut wired = json!({
            "id": id, "enabled": op["enabled"] != false, "strokes": strokes,
            "mode": mode,
            "seed": (op["seed"].as_f64().unwrap_or(0.0) + 0.5).floor().max(0.0),
            "feather": op["feather"].as_f64().unwrap_or(0.25).clamp(0.0, 1.0),
        });
        if sampled {
            wired["source"] = op["source"].clone();
        }
        if op["protectSubject"] == true {
            wired["protectSubject"] = json!(true);
        }
        out.push(wired);
    }
    out
}

fn valid_source(source: &Value) -> bool {
    let coords = array(source);
    coords.len() == 2
        && coords
            .iter()
            .all(|v| v.as_f64().is_some_and(|n| (0.0..=1.0).contains(&n)))
}

pub(super) fn model_tasks(ops: &Value) -> Vec<&'static str> {
    let mut tasks = Vec::new();
    for op in array(ops).iter().filter(|op| op["enabled"] != false) {
        match op["mode"].as_str() {
            Some("fast") => tasks.push("inpaint-fast"),
            Some("smart") => tasks.push("inpaint-smart"),
            _ => {}
        }
        if op["protectSubject"] == true {
            tasks.push("subject-segmentation");
        }
    }
    tasks
}

fn array(value: &Value) -> &[Value] {
    value.as_array().map_or(&[], Vec::as_slice)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn matches_desktop_retouch_fixture() {
        let fixture: Value =
            serde_json::from_str(include_str!("../../../agent/fixtures/retouch-wire.json"))
                .unwrap();
        assert_eq!(Value::Array(wire(&fixture["saved"])), fixture["wire"]);
    }

    #[test]
    fn only_active_model_backed_operations_require_packs() {
        let mut ops = json!([{"mode":"fast","enabled":false},{"mode":"heal"},{"mode":"clone"}]);
        assert!(model_tasks(&ops).is_empty());
        ops[1]["protectSubject"] = json!(true);
        ops[2]["mode"] = json!("smart");
        assert_eq!(model_tasks(&ops), ["subject-segmentation", "inpaint-smart"]);
    }

    #[test]
    fn sampled_retouch_preserves_only_valid_donors_and_never_falls_back_to_fast() {
        let stroke = json!({"points": [[0.6, 0.5]], "radius": 0.05});
        let mut ops = vec![];
        for mode in ["clone", "heal", "smart", "fast"] {
            ops.push(json!({"mode":mode,"source":[0,1],"strokes":[stroke]}));
        }
        for source in [
            json!(null),
            json!([0]),
            json!([0, 1, 2]),
            json!(["0", 1]),
            json!([-0.1, 1]),
            json!([0, 1.1]),
        ] {
            ops.push(json!({"mode":"clone","source":source,"strokes":[stroke]}));
        }
        ops.push(json!({"mode":"heal","strokes":[stroke]}));
        let wired = wire(&json!(ops));
        assert_eq!(wired.len(), 4);
        for (op, mode) in wired.iter().zip(["clone", "heal", "smart", "fast"]) {
            assert_eq!(op["mode"], mode);
            if matches!(mode, "clone" | "heal") {
                assert_eq!(op["source"], json!([0, 1]));
            } else {
                assert!(op.get("source").is_none());
            }
        }
    }
}
