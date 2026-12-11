use super::{CONTRACT, Failure, recipe};
use serde_json::{Value, json};

pub(super) fn retouch(raw: &Value) -> Vec<Value> {
    let mut out = Vec::new();
    for op in array(raw).iter().take(64) {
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
            "mode": if op["mode"] == "smart" { "smart" } else { "fast" },
            "seed": (op["seed"].as_f64().unwrap_or(0.0) + 0.5).floor().max(0.0),
            "feather": op["feather"].as_f64().unwrap_or(0.25).clamp(0.0, 1.0),
        });
        if op["protectSubject"] == true {
            wired["protectSubject"] = json!(true);
        }
        out.push(wired);
    }
    out
}

fn array(value: &Value) -> &[Value] {
    value.as_array().map_or(&[], Vec::as_slice)
}

pub(super) fn instant(
    recipe: &Value,
    raw: &Value,
    stock: &Value,
    stock_name: &str,
    metadata: &Value,
) -> Result<Option<Value>, Failure> {
    let family = stock
        .as_str()
        .and_then(|stock| CONTRACT["instantFrameFamilies"][stock].as_str());
    let Some(family) = family.filter(|_| {
        recipe["instantFrame"] == true && recipe["format"] != "di" && raw["noFilm"] != true
    }) else {
        return Ok(None);
    };
    let pack = &raw["packs"]["border"];
    if let (Some(id), Some(version)) = (pack["id"].as_str(), pack["version"].as_str()) {
        return Err(Failure::failed(format!(
            "Missing border pack {id} {version}. Install it, re-link the frame, or turn off the instant card to export without it."
        )));
    }
    let mut request = json!({"family": family});
    if array(&CONTRACT["instantPapers"]).contains(&raw["border"]) {
        request["paper"] = raw["border"].clone();
    }
    let saved = &raw["instant"];
    if let Some(dev) = saved["development"].as_f64().filter(|value| *value < 1.0) {
        request["development"] = json!(dev.max(0.0));
    }
    if let Some(gloss) = saved["gloss"].as_f64().filter(|value| *value > 0.0) {
        request["gloss"] = json!(gloss.min(1.0));
    }
    if saved["captionEnabled"] == true {
        let text = caption(saved, stock_name, metadata);
        if !text.is_empty() {
            request["caption"] = json!(text);
        }
    }
    Ok(Some(request))
}

fn caption(saved: &Value, stock: &str, meta: &Value) -> String {
    let fields = &saved["captionFields"];
    let separator = match fields["dateStyle"].as_str() {
        Some("dash") => "-",
        Some("dot") => ".",
        _ => " ",
    };
    let date = meta["datetime_original"]
        .as_str()
        .and_then(|value| {
            let date = value.trim().get(..10)?;
            let bytes = date.as_bytes();
            (bytes.iter().enumerate().all(|(i, ch)| {
                if i == 4 || i == 7 {
                    matches!(ch, b'-' | b':')
                } else {
                    ch.is_ascii_digit()
                }
            }))
            .then(|| date.replace(['-', ':'], separator))
        })
        .unwrap_or_default();
    let stock = stock.trim();
    let film = stock
        .strip_suffix(')')
        .and_then(|head| head.rsplit_once('('))
        .map_or(stock, |(base, _)| base.trim());
    let decimal = |value: f64| format!("{value:.1}").trim_end_matches(".0").to_owned();
    let shutter = meta["shutter_s"]
        .as_f64()
        .filter(|v| *v > 0.0)
        .map_or_else(String::new, |v| {
            if v >= 1.0 {
                format!("{}s", decimal(v))
            } else {
                format!("1/{:.0}", (1.0 / v + 0.5).floor())
            }
        });
    let aperture = meta["aperture"]
        .as_f64()
        .filter(|v| *v != 0.0)
        .map_or_else(String::new, |v| format!("f/{}", decimal(v)));
    let iso = meta["iso"]
        .as_f64()
        .filter(|v| *v != 0.0)
        .map_or_else(String::new, |v| format!("ISO {:.0}", (v + 0.5).floor()));
    let values = [
        ("date", date.as_str()),
        ("film", film),
        ("shutter", &shutter),
        ("aperture", &aperture),
        ("iso", &iso),
    ];
    let custom = saved["captionText"].as_str().unwrap_or_default().trim();
    let text = if custom.is_empty() {
        let rest = values[1..]
            .iter()
            .filter_map(|(key, value)| {
                (fields[*key] != false && !value.is_empty()).then_some(*value)
            })
            .collect::<Vec<_>>()
            .join(" ");
        if fields["date"] != false && !date.is_empty() {
            format!("{date}\n{rest}")
        } else {
            rest
        }
    } else {
        let mut result = String::new();
        let mut text = custom;
        while let Some((prefix, tail)) = text.split_once('{') {
            result.push_str(prefix);
            if let Some((key, suffix)) = tail.split_once('}')
                && let Some((_, value)) = values.iter().find(|(name, _)| *name == key)
            {
                result.push_str(value);
                text = suffix;
            } else {
                result.push('{');
                text = tail;
            }
        }
        result.push_str(text);
        result
    };
    let normalized = text.replace("\r\n", "\n").replace('\r', "\n");
    let mut result = String::new();
    for line in normalized
        .lines()
        .filter_map(|line| {
            let cleaned: String = line.chars().filter(|ch| !ch.is_control()).collect();
            let line: String = cleaned
                .split(' ')
                .filter(|word| !word.is_empty())
                .collect::<Vec<_>>()
                .join(" ")
                .trim()
                .chars()
                .take(80)
                .collect();
            (!line.is_empty()).then_some(line)
        })
        .take(4)
    {
        let remaining = 200 - result.len() - usize::from(!result.is_empty());
        if remaining == 0 {
            break;
        }
        let end = line.floor_char_boundary(remaining.min(line.len()));
        if end == 0 {
            break;
        }
        if !result.is_empty() {
            result.push('\n');
        }
        result.push_str(&line[..end]);
        if result.len() >= 199 {
            break;
        }
    }
    result
}
