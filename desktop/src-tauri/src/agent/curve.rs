use super::recipe::javascript_number;
use serde_json::{Value, json};

fn samples(points: &Value) -> Vec<f64> {
    let points: Vec<_> = points
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|point| {
            Some((
                javascript_number(point.get(0)?)?,
                javascript_number(point.get(1)?)?,
            ))
        })
        .collect();
    if points.len() < 2 {
        return (0..256).map(|i| f64::from(i) / 255.0).collect();
    }
    let differences: Vec<_> = points
        .windows(2)
        .map(|p| (p[1].1 - p[0].1) / (p[1].0 - p[0].0).max(1e-6))
        .collect();
    let mut slopes = vec![differences[0]];
    slopes.extend(differences.windows(2).map(|d| {
        if d[0] * d[1] <= 0.0 {
            0.0
        } else {
            (d[0] + d[1]) / 2.0
        }
    }));
    slopes.push(*differences.last().unwrap());
    for (i, &d) in differences.iter().enumerate() {
        if d == 0.0 {
            continue;
        }
        let (a, b) = (slopes[i] / d, slopes[i + 1] / d);
        let magnitude = a * a + b * b;
        if magnitude > 9.0 {
            let scale = 3.0 / magnitude.sqrt();
            slopes[i] = scale * a * d;
            slopes[i + 1] = scale * b * d;
        }
    }
    (0..256)
        .map(|i| {
            let x = f64::from(i) / 255.0;
            let end = points.len() - 1;
            if x <= points[0].0 {
                return points[0].1;
            }
            if x >= points[end].0 {
                return points[end].1;
            }
            let left = points
                .partition_point(|p| p.0 < x)
                .saturating_sub(1)
                .min(end - 1);
            let h = (points[left + 1].0 - points[left].0).max(1e-6);
            let t = (x - points[left].0) / h;
            let t2 = t * t;
            let t3 = t2 * t;
            let y = (2.0 * t3 - 3.0 * t2 + 1.0) * points[left].1
                + (t3 - 2.0 * t2 + t) * h * slopes[left]
                + (-2.0 * t3 + 3.0 * t2) * points[left + 1].1
                + (t3 - t2) * h * slopes[left + 1];
            y.clamp(0.0, 1.0)
        })
        .collect()
}

fn sample_text(number: f64) -> String {
    format!("{:.6}", number as f32)
        .trim_end_matches('0')
        .trim_end_matches('.')
        .to_owned()
}

pub(super) fn encode(curves: &Value) -> String {
    let tables: Vec<_> = ["rgb", "luma", "red", "green", "blue"]
        .into_iter()
        .flat_map(|channel| samples(&curves[channel]["points"]))
        .map(sample_text)
        .collect();
    if tables.iter().enumerate().all(|(index, sample)| {
        (sample.parse::<f64>().unwrap_or_default() - (index % 256) as f64 / 255.0).abs() <= 1e-9
    }) {
        String::new()
    } else {
        tables.join(",")
    }
}

// Mirror syncParametricCurves in shared/adjustments.ts. The host consumes
// points, while the four sliders are the editable source of a nonzero curve.
// Keep full precision here. Only the scene-curve text encoder rounds to f32.
pub(super) fn sync_parametric(curves: &mut Value) {
    let mut amounts = [0.0; 4];
    for (slot, key) in amounts
        .iter_mut()
        .zip(["shadows", "darks", "lights", "highlights"])
    {
        let slider = &mut curves["parametric"][key];
        *slot = slider.as_f64().unwrap_or(0.0).clamp(-100.0, 100.0);
        if slider.as_f64() != Some(*slot) {
            *slider = json!(*slot);
        }
    }
    if amounts == [0.0; 4] {
        return; // Manual points and legacy documents must remain intact.
    }
    let mut control = vec![[0.0, 0.0]];
    for x in [0.25_f64, 0.5, 0.75] {
        let low = (1.0 - x) * (1.0 - x);
        let high = x * x;
        let middle = (1.0 - low - high).max(0.0);
        let weights = [low, middle * (1.0 - x), middle * x, high];
        let weighted: f64 = weights.into_iter().zip(amounts).map(|(w, a)| w * a).sum();
        // At the fixed quarter splits the weights sum to exactly one.
        control.push([x, (x + weighted / 100.0 * 0.25).clamp(0.0, 1.0)]);
    }
    control.push([1.0, 1.0]);
    let mut previous = 0.0_f64;
    let mut points = Vec::with_capacity(256);
    for (index, y) in samples(&json!(control)).into_iter().enumerate() {
        let x = index as f64 / 255.0;
        previous = previous.max(y.clamp(x - 0.25, x + 0.25));
        points.push([x, previous]);
    }
    curves["luma"]["points"] = json!(points);
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::agent::recipe;

    #[test]
    fn slider_only_recipe_rebuilds_luma_and_keeps_manual_channels() {
        let manual = json!([[0, 0], [0.5, 0.7], [1, 1]]);
        let raw = json!({"adjustments":{"curves":{
            "red":{"points":manual},"luma":{"points":manual},"parametric":{"darks":150}
        }}});
        let mut edit = recipe::editable(&raw, &mut 0);
        let curves = &mut edit["adjustments"]["curves"];
        assert_eq!(curves["parametric"]["darks"], 100.0);
        let points = curves["luma"]["points"].as_array().unwrap();
        assert_eq!(points.len(), 256);
        assert_eq!(points[0], json!([0.0, 0.0]));
        assert_eq!(points[255], json!([1.0, 1.0]));
        assert!(points[128][1].as_f64().unwrap() > 0.56);
        assert!(
            points
                .windows(2)
                .all(|w| w[0][1].as_f64() <= w[1][1].as_f64())
        );
        assert_eq!(curves["red"]["points"].as_array().unwrap().len(), 3);
        let red = curves["red"].clone();
        curves["luma"] = red.clone();
        curves["parametric"]["darks"] = json!(0);
        sync_parametric(curves);
        assert_eq!(curves["luma"], red);
    }
}
