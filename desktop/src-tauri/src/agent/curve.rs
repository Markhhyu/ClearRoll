use super::recipe::javascript_number;
use serde_json::Value;

fn samples(points: &Value) -> Vec<String> {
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
        return (0..256).map(|i| sample_text(i as f64 / 255.0)).collect();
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
                return sample_text(points[0].1);
            }
            if x >= points[end].0 {
                return sample_text(points[end].1);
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
            sample_text(y.clamp(0.0, 1.0))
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
        .collect();
    if tables.iter().enumerate().all(|(index, sample)| {
        (sample.parse::<f64>().unwrap_or_default() - (index % 256) as f64 / 255.0).abs() <= 1e-9
    }) {
        String::new()
    } else {
        tables.join(",")
    }
}
