//! Pixel statistics for the host's display-referred RGBA reply.
use super::Failure;
use serde_json::{Value, json};

pub(super) struct Pixels {
    width: u64,
    height: u64,
    stride: usize,
    sixteen_bit: bool,
    bytes: Vec<u8>,
}

impl Pixels {
    pub(super) fn diff(&self, candidate: &Self) -> Value {
        let same = self.width == candidate.width
            && self.height == candidate.height
            && self.width > 0
            && self.height > 0;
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
        let inv = 1.0 / count.max(1) as f64;
        json!({
            "width": candidate.width, "height": candidate.height, "sameDimensions": same, "sampleCount": count,
            "meanAbsDiffRgb": sum.map(|n| n * inv), "maxAbsDiffRgb": max,
            "meanLumaDelta": luma_delta * inv, "changedPixelFraction": changed as f64 * inv,
        })
    }

    pub(super) fn new(image: &Value, bytes: Vec<u8>) -> Result<Self, Failure> {
        let width = image["width"].as_u64().unwrap_or(0);
        let height = image["height"].as_u64().unwrap_or(0);
        let sixteen_bit = image["format"] == "rgba16";
        let pixel_bytes = if sixteen_bit { 8 } else { 4 };
        // The agent requests a small preview. Bound dimensions independently
        // of the transport's full-frame limit before walking a pixel buffer.
        if width > 4096 || height > 4096 {
            return Err(Failure::failed("Invalid preview dimensions"));
        }
        let stride = image["row_bytes"]
            .as_u64()
            .unwrap_or(0)
            .max(width * pixel_bytes);
        let stride =
            usize::try_from(stride).map_err(|_| Failure::failed("Invalid preview stride"))?;
        Ok(Self {
            width,
            height,
            stride,
            sixteen_bit,
            bytes,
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
