//! Pixel statistics for the host's display-referred RGBA reply.
use super::Failure;
use serde_json::{Value, json};

pub(super) struct Pixels {
    width: u64,
    height: u64,
    stride: usize,
    sixteen_bit: bool,
    bytes: Vec<u8>,
    invalid: Option<&'static str>,
}

impl Pixels {
    pub(super) fn diff(&self, candidate: &Self) -> Value {
        let valid_dims = self.width > 0 && self.height > 0
            && candidate.width > 0 && candidate.height > 0;
        let same = valid_dims && self.width == candidate.width && self.height == candidate.height;
        let reason = if let Some(reason) = self.invalid {
            Some(reason)
        } else if let Some(reason) = candidate.invalid {
            Some(reason)
        } else if !same {
            Some("dimensions_differ")
        } else if self.sixteen_bit != candidate.sixteen_bit {
            Some("format_mismatch")
        } else {
            None
        };
        if let Some(reason) = reason {
            return json!({
                "width": candidate.width,
                "height": candidate.height,
                "baselineWidth": self.width,
                "baselineHeight": self.height,
                "candidateWidth": candidate.width,
                "candidateHeight": candidate.height,
                "sameDimensions": same,
                "comparable": false,
                "reason": reason,
                "sampleCount": 0,
                "meanAbsDiffRgb": null,
                "maxAbsDiffRgb": null,
                "meanLumaDelta": null,
                "changedPixelFraction": null,
            });
        }
        let area = if same {
            (self.width * self.height) as usize
        } else {
            0
        };
        let (mut count, mut changed) = (0, 0);
        let (mut sum, mut max, mut luma_delta) = ([0.0; 3], [0.0_f64; 3], 0.0);
        for index in (0..area).step_by((area / 8192).max(1)) {
            let (Some(a), Some(b)) = (self.read(index), candidate.read(index)) else {
                break;
            };
            let diffs = std::array::from_fn::<_, 3, _>(|i| (b[i] - a[i]).abs());
            for (i, diff) in diffs.into_iter().enumerate() {
                sum[i] += diff;
                max[i] = max[i].max(diff);
            }
            luma_delta += luma(b) - luma(a);
            count += 1;
            changed += usize::from(diffs.into_iter().any(|diff| diff > 1.0 / 255.0));
        }
        if count == 0 {
            return json!({
                "width": candidate.width,
                "height": candidate.height,
                "baselineWidth": self.width,
                "baselineHeight": self.height,
                "candidateWidth": candidate.width,
                "candidateHeight": candidate.height,
                "sameDimensions": same,
                "comparable": false,
                "reason": "zero_samples",
                "sampleCount": 0,
                "meanAbsDiffRgb": null,
                "maxAbsDiffRgb": null,
                "meanLumaDelta": null,
                "changedPixelFraction": null,
            });
        }
        let inv = 1.0 / count.max(1) as f64;
        json!({
            "width": candidate.width, "height": candidate.height,
            "baselineWidth": self.width, "baselineHeight": self.height,
            "candidateWidth": candidate.width, "candidateHeight": candidate.height,
            "sameDimensions": same, "comparable": true, "reason": "ok", "sampleCount": count,
            "meanAbsDiffRgb": sum.map(|n| n * inv), "maxAbsDiffRgb": max,
            "meanLumaDelta": luma_delta * inv, "changedPixelFraction": changed as f64 * inv,
        })
    }

    pub(super) fn invalid_reason(&self) -> Option<&'static str> {
        self.invalid
    }

    pub(super) fn dimensions(&self) -> (u64, u64) {
        (self.width, self.height)
    }

    pub(super) fn rgba16_payload(&self) -> Option<Vec<u8>> {
        if self.invalid.is_some() {
            return None;
        }
        let width = self.width as usize;
        let height = self.height as usize;
        let pixel_bytes = if self.sixteen_bit { 8 } else { 4 };
        let mut out = Vec::with_capacity(width.checked_mul(height)?.checked_mul(8)?);
        for y in 0..height {
            let row = y.checked_mul(self.stride)?;
            for x in 0..width {
                let start = row.checked_add(x.checked_mul(pixel_bytes)?)?;
                let (r, g, b) = if self.sixteen_bit {
                    let bytes = self.bytes.get(start..start + 6)?;
                    (
                        u16::from_le_bytes([bytes[0], bytes[1]]),
                        u16::from_le_bytes([bytes[2], bytes[3]]),
                        u16::from_le_bytes([bytes[4], bytes[5]]),
                    )
                } else {
                    let bytes = self.bytes.get(start..start + 3)?;
                    (
                        u16::from(bytes[0]) * 257,
                        u16::from(bytes[1]) * 257,
                        u16::from(bytes[2]) * 257,
                    )
                };
                out.extend_from_slice(&r.to_le_bytes());
                out.extend_from_slice(&g.to_le_bytes());
                out.extend_from_slice(&b.to_le_bytes());
                out.extend_from_slice(&u16::MAX.to_le_bytes());
            }
        }
        Some(out)
    }

    pub(super) fn new(image: &Value, bytes: Vec<u8>) -> Result<Self, Failure> {
        let mut invalid = None;
        let format = image.get("format");
        let sixteen_bit = match format.and_then(Value::as_str) {
            Some("rgba16") => true,
            Some("rgba8") | None => false,
            Some(_) => {
                invalid = Some("invalid_format");
                false
            }
        };
        let width = image["width"].as_u64().unwrap_or(0);
        let height = image["height"].as_u64().unwrap_or(0);
        if width == 0 || height == 0 {
            invalid = Some("zero_samples");
        } else if width > 4096
            || height > 4096
            || image.get("width").is_some_and(|value| !value.is_u64())
            || image.get("height").is_some_and(|value| !value.is_u64())
        {
            invalid = Some("invalid_dimensions");
        }
        let pixel_bytes = if sixteen_bit { 8 } else { 4 };
        let required_stride = width.saturating_mul(pixel_bytes);
        let row_bytes = image.get("row_bytes");
        let stride = match row_bytes {
            None | Some(Value::Null) => required_stride,
            Some(value) => match value.as_u64() {
                Some(value) if value >= required_stride => value,
                _ => {
                    invalid = Some("invalid_stride");
                    required_stride
                }
            },
        };
        if invalid.is_none() {
            let stride = usize::try_from(stride)
                .map_err(|_| Failure::failed("Invalid preview stride"))?;
            let needed = stride
                .checked_mul(height as usize)
                .ok_or_else(|| Failure::failed("Invalid preview stride"))?;
            if bytes.len() < needed {
                invalid = Some("truncated_buffer");
            }
        }
        let stride =
            usize::try_from(stride).map_err(|_| Failure::failed("Invalid preview stride"))?;
        Ok(Self {
            width,
            height,
            stride,
            sixteen_bit,
            bytes,
            invalid,
        })
    }

    fn read(&self, index: usize) -> Option<[f64; 3]> {
        let width = self.width as usize;
        let pixel_bytes = if self.sixteen_bit { 8 } else { 4 };
        let start = (index / width)
            .checked_mul(self.stride)?
            .checked_add(index % width * pixel_bytes)?;
        if self.sixteen_bit {
            let [r0, r1, g0, g1, b0, b1] = *self.bytes.get(start..start.checked_add(6)?)? else {
                return None;
            };
            Some(
                [[r0, r1], [g0, g1], [b0, b1]]
                    .map(|v| f64::from(u16::from_le_bytes(v)) * (1.0 / 65535.0)),
            )
        } else {
            let [r, g, b] = *self.bytes.get(start..start.checked_add(3)?)? else {
                return None;
            };
            Some([r, g, b].map(|v| f64::from(v) * (1.0 / 255.0)))
        }
    }

    pub(super) fn analytics(&self) -> Value {
        if self.invalid.is_some() {
            return json!({
                "width": self.width, "height": self.height,
                "format": if self.sixteen_bit { "rgba16" } else { "rgba8" },
                "sampleCount": 0, "nonZeroPixels": 0,
                "meanRgb": [0.0, 0.0, 0.0],
                "stdDevRgb": [0.0, 0.0, 0.0],
                "meanLuma": 0.0, "minLuma": 0.0, "maxLuma": 0.0, "stdDevLuma": 0.0,
                "clippedLowFraction": 0.0, "clippedHighFraction": 0.0,
                "clippedLowRgb": [0.0, 0.0, 0.0], "clippedHighRgb": [0.0, 0.0, 0.0],
                "meanChannelSpread": 0.0, "maxChannelSpread": 0.0,
                "lumaPercentiles": {
                    "p01": 0.0, "p05": 0.0, "p25": 0.0, "p50": 0.0,
                    "p75": 0.0, "p95": 0.0, "p99": 0.0,
                },
                "checksum": 2166136261_u32,
            });
        }
        let mut sum = [0.0; 3];
        let mut squares = [0.0; 3];
        let mut low = [0; 3];
        let mut high = [0; 3];
        let mut lumas = Vec::new();
        let (mut luma_sum, mut luma_squares, mut spread_sum, mut max_spread) =
            (0.0, 0.0, 0.0, 0.0_f64);
        let (mut low_luma, mut high_luma, mut nonzero) = (0, 0, 0);
        let mut checksum = 2166136261_u32;
        let area = (self.width * self.height) as usize;
        for index in (0..area).step_by((area / 8192).max(1)) {
            let Some(rgb) = self.read(index) else {
                break;
            };
            let luminance = luma(rgb);
            lumas.push(luminance);
            luma_sum += luminance;
            luma_squares += luminance * luminance;
            low_luma += usize::from(luminance <= 0.002);
            high_luma += usize::from(luminance >= 0.998);
            nonzero += usize::from(rgb.iter().any(|value| *value > 0.0));
            let spread = rgb[0].max(rgb[1]).max(rgb[2]) - rgb[0].min(rgb[1]).min(rgb[2]);
            spread_sum += spread;
            max_spread = max_spread.max(spread);
            for (channel, value) in rgb.into_iter().enumerate() {
                sum[channel] += value;
                squares[channel] += value * value;
                low[channel] += usize::from(value <= 0.002);
                high[channel] += usize::from(value >= 0.998);
                checksum = (checksum ^ (value * 255.0).round() as u32).wrapping_mul(16777619);
            }
        }
        let count = lumas.len();
        let inv = 1.0 / count.max(1) as f64;
        let mean = sum.map(|s| s * inv);
        let mean_luma = luma_sum * inv;
        lumas.sort_by(f64::total_cmp);
        let mut percentiles = serde_json::Map::new();
        for (label, p) in [
            ("p01", 0.01),
            ("p05", 0.05),
            ("p25", 0.25),
            ("p50", 0.50),
            ("p75", 0.75),
            ("p95", 0.95),
            ("p99", 0.99),
        ] {
            percentiles.insert(label.into(), json!(percentile(&lumas, p)));
        }
        json!({
            "width": self.width, "height": self.height,
            "format": if self.sixteen_bit { "rgba16" } else { "rgba8" },
            "sampleCount": count, "nonZeroPixels": nonzero,
            "meanRgb": mean,
            "stdDevRgb": std::array::from_fn::<_, 3, _>(|c| std_dev(squares[c] * inv, mean[c])),
            "meanLuma": mean_luma, "minLuma": lumas.first().copied().unwrap_or(0.0),
            "maxLuma": lumas.last().copied().unwrap_or(0.0), "stdDevLuma": std_dev(luma_squares * inv, mean_luma),
            "clippedLowFraction": low_luma as f64 * inv, "clippedHighFraction": high_luma as f64 * inv,
            "clippedLowRgb": low.map(|value| value as f64 * inv),
            "clippedHighRgb": high.map(|value| value as f64 * inv),
            "meanChannelSpread": spread_sum * inv, "maxChannelSpread": max_spread,
            "lumaPercentiles": percentiles, "checksum": checksum,
        })
    }
}

fn luma(rgb: [f64; 3]) -> f64 {
    0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
}

fn std_dev(mean_squared: f64, mean: f64) -> f64 {
    (mean_squared - mean * mean).max(0.0).sqrt()
}

fn percentile(sorted: &[f64], p: f64) -> f64 {
    match sorted {
        [] => 0.0,
        [one] => *one,
        _ => {
            let index = p * (sorted.len() - 1) as f64;
            let lo = index.floor() as usize;
            let fraction = index - lo as f64;
            sorted[lo] * (1.0 - fraction) + sorted[(lo + 1).min(sorted.len() - 1)] * fraction
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn pixels(width: u64, height: u64, data: Vec<u8>) -> Pixels {
        Pixels::new(
            &json!({
                "width": width,
                "height": height,
                "format": "rgba8",
                "row_bytes": width.saturating_mul(4),
            }),
            data,
        )
        .unwrap()
    }

    #[test]
    fn diff_reports_comparable_valid_metrics_and_never_fakes_zeroes() {
        let a = pixels(
            2,
            2,
            vec![255, 0, 0, 255, 255, 0, 0, 255, 0, 255, 0, 255, 0, 255, 0, 255],
        );
        let b = pixels(
            2,
            2,
            vec![255, 0, 0, 255, 255, 0, 0, 255, 255, 255, 255, 255, 255, 255, 255, 255],
        );
        let diff = a.diff(&b);
        assert_eq!(diff["comparable"], true);
        assert_eq!(diff["reason"], "ok");
        assert_eq!(diff["sameDimensions"], true);
        assert_eq!(diff["sampleCount"], 4);
        assert!((diff["changedPixelFraction"].as_f64().unwrap() - 0.5).abs() < 1e-9);
        assert!((diff["meanAbsDiffRgb"][0].as_f64().unwrap() - 0.5).abs() < 1e-9);
        assert!((diff["maxAbsDiffRgb"][2].as_f64().unwrap() - 1.0).abs() < 1e-9);

        let wider = pixels(4, 2, vec![0; 32]);
        let mismatch = a.diff(&wider);
        assert_eq!(mismatch["comparable"], false);
        assert_eq!(mismatch["reason"], "dimensions_differ");
        assert_eq!(mismatch["sampleCount"], 0);
        assert!(mismatch["meanAbsDiffRgb"].is_null());
        assert!(mismatch["maxAbsDiffRgb"].is_null());
        assert!(mismatch["meanLumaDelta"].is_null());
        assert!(mismatch["changedPixelFraction"].is_null());
    }

    #[test]
    fn zero_truncated_invalid_dimensions_and_stride_are_incomparable() {
        let empty = pixels(2, 2, Vec::new());
        assert_eq!(empty.invalid_reason(), Some("truncated_buffer"));
        let full = pixels(2, 2, vec![0; 16]);
        let diff = empty.diff(&full);
        assert_eq_incomparable(&diff, "truncated_buffer");

        let zero = pixels(0, 0, Vec::new());
        assert_eq!(zero.invalid_reason(), Some("zero_samples"));
        assert_eq!(zero.diff(&zero)["sampleCount"], 0);
        assert_eq!(zero.diff(&zero)["comparable"], false);

        for width in [u64::MAX, 5000] {
            let bad = pixels(width, 2, vec![0; 16]);
            assert_eq!(bad.invalid_reason(), Some("invalid_dimensions"));
        }
        let bad_stride = Pixels::new(
            &json!({"width": 2, "height": 2, "format": "rgba8", "row_bytes": 4}),
            vec![0; 16],
        )
        .unwrap();
        assert_eq!(bad_stride.invalid_reason(), Some("invalid_stride"));
        assert_eq!(bad_stride.diff(&full)["comparable"], false);
        assert!(bad_stride.diff(&full)["meanAbsDiffRgb"].is_null());
    }

    fn assert_eq_incomparable(diff: &Value, reason: &str) {
        assert_eq!(diff["comparable"], false);
        assert_eq!(diff["reason"], reason);
        assert_eq!(diff["sampleCount"], 0);
        assert!(diff["meanAbsDiffRgb"].is_null());
        assert!(diff["meanLumaDelta"].is_null());
        assert!(diff["changedPixelFraction"].is_null());
    }
}
