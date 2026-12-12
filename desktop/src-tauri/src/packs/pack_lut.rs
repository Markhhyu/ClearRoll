//! Resolve a pinned repository LUT once, off the frame loop. Never send
//! filesystem paths to the caller or re-open a file after verifying its bytes.

use super::pack_install::sha256_hex;
use super::pack_registry::{acquire_lock, check_activation, is_disabled, read_index, read_manifest};
use super::pack_validate::{text, validate_manifest, validate_payload_names};
use serde_json::{Value, json};
use std::collections::HashSet;
use std::fs::File;
use std::io::Read;
use std::path::Path;

type Triple = [f32; 3];

fn triple(mut words: std::str::SplitAsciiWhitespace<'_>) -> Option<Triple> {
    let mut out = [0.0_f32; 3];
    for v in &mut out { *v = words.next()?.parse().ok()?; }
    (words.next().is_none() && out.iter().all(|v| v.is_finite())).then_some(out)
}

struct Cube {
    side: usize,
    min: Option<Triple>,
    max: Option<Triple>,
    rgb: Vec<u8>,
}

fn parse_cube(bytes: &[u8]) -> Result<Cube, String> {
    let source = std::str::from_utf8(bytes).map_err(|e| format!("invalid cube text: {e}"))?;
    let mut cube = Cube { side: 0, min: None, max: None, rgb: Vec::new() };
    for raw in source.lines() {
        let line = raw.split('#').next().unwrap_or("").trim();
        let mut words = line.split_ascii_whitespace();
        let Some(first) = words.next() else { continue; };
        match first {
            "TITLE" if cube.rgb.is_empty() && words.next().is_some() => {}
            "DOMAIN_MIN" | "DOMAIN_MAX" if cube.rgb.is_empty() => {
                let target = if first == "DOMAIN_MIN" { &mut cube.min } else { &mut cube.max };
                if target.is_some() { return Err(format!("duplicate {first}")); }
                *target = Some(triple(words).ok_or_else(|| format!("{first} must be three finite numbers"))?);
            }
            "LUT_3D_SIZE" if cube.side == 0 => {
                cube.side = words.next().and_then(|n| n.parse().ok()).filter(|n| matches!(n, 17 | 33 | 65))
                    .filter(|_| words.next().is_none()).ok_or("LUT_3D_SIZE must be 17, 33 or 65")?;
                cube.rgb.reserve_exact(cube.side.pow(3) * 12);
            }
            _ => {
                if cube.side == 0 { return Err("cube needs LUT_3D_SIZE before any samples".into()); }
                if cube.rgb.len() >= cube.side.pow(3) * 12 { return Err("too many cube samples".into()); }
                let values = triple(line.split_ascii_whitespace()).ok_or("cube sample must be three finite numbers")?;
                for value in values { cube.rgb.extend_from_slice(&value.to_le_bytes()); }
            }
        }
    }
    if cube.side == 0 { return Err("cube is missing LUT_3D_SIZE".into()); }
    let expected = cube.side.pow(3);
    if cube.rgb.len() != expected * 12 {
        return Err(format!("cube contains {} samples; expected {expected}", cube.rgb.len() / 12));
    }
    Ok(cube)
}

#[derive(serde::Deserialize)]
#[serde(rename_all = "camelCase")]
struct Descriptor {
    schema_version: u32,
    kind: String,
    title: String,
    input: String,
    output: String,
    domain_min: Triple,
    domain_max: Triple,
}

#[derive(Default)]
pub(super) struct LutFiles {
    descriptor: Option<Descriptor>,
    cube: Option<Cube>,
}

impl LutFiles {
    pub(super) fn add(&mut self, path: &str, bytes: &[u8]) -> Result<(), String> {
        if path == "files/lut.json" {
            let d: Descriptor = serde_json::from_slice(bytes).map_err(|err| format!("invalid LUT descriptor: {err}"))?;
            if d.schema_version != 1 || d.kind != "lut" || d.title.trim().is_empty() {
                return Err("invalid LUT descriptor identity or title".into());
            }
            for encoding in [&d.input, &d.output] {
                if !matches!(encoding.as_str(), "srgb" | "display-p3" | "prophoto" | "linear" | "cineon" | "log3") {
                    return Err(format!("unknown LUT encoding '{encoding}'"));
                }
            }
            for (lo, hi) in d.domain_min.into_iter().zip(d.domain_max) {
                if lo >= hi || !(hi - lo).is_finite() {
                    return Err("LUT descriptor domains must increase in float32".into());
                }
            }
            self.descriptor = Some(d);
        } else {
            self.cube = Some(parse_cube(bytes)?);
        }
        Ok(())
    }

    pub(super) fn finish(self) -> Result<(Value, Vec<u8>), String> {
        let d = self.descriptor.ok_or("missing LUT descriptor")?;
        let cube = self.cube.ok_or("missing LUT cube")?;
        if cube.min.is_some_and(|v| v != d.domain_min) || cube.max.is_some_and(|v| v != d.domain_max) {
            return Err("cube domain disagrees with files/lut.json".into());
        }
        let header = json!({
            "title": d.title, "input": d.input, "output": d.output, "size": cube.side,
            "domainMin": d.domain_min, "domainMax": d.domain_max,
        });
        Ok((header, cube.rgb))
    }
}

pub(crate) fn resolve_lut(root: &Path, id: &str, version: &str) -> Result<Vec<u8>, String> {
    let (header, rgb) = resolve_table(root, id, version)?;
    Ok(crate::framing::encode(&header, &rgb))
}

fn resolve_table(root: &Path, id: &str, version: &str) -> Result<(Value, Vec<u8>), String> {
    let _lock = acquire_lock(root)?;
    let index = read_index(root)?;
    let packs = index["packs"].as_object().ok_or("invalid pack index")?;
    let entry = packs.get(id).ok_or_else(|| format!("LUT {id} is not installed"))?;
    if is_disabled(entry) { return Err(format!("LUT {id} is disabled")); }
    let record = entry["installed"].as_array()
        .and_then(|records| records.iter().find(|r| text(r, "version") == Some(version)))
        .ok_or_else(|| format!("LUT {id}@{version} is not installed"))?;
    // Only the verified repository installer writes this source. Local ZIPs
    // remain installable and visible but cannot supply a render table.
    if text(record, "kind") != Some("lut") || text(&record["source"], "kind") != Some("repository") {
        return Err(format!("{id}@{version} is not a signed repository LUT"));
    }
    let digest = text(record, "manifestSha256").ok_or("missing LUT manifest hash")?;
    let manifest = read_manifest(root, id, version, Some(digest))?;
    validate_manifest(&manifest)?;
    if text(&manifest, "kind") != Some("lut") { return Err("unexpected LUT manifest kind".into()); }
    check_activation(root, packs, id, &manifest, &mut HashSet::new(), &mut HashSet::new())?;
    let files = manifest["files"].as_array().ok_or("missing LUT files")?;
    let license = text(&manifest, "licenseFile");
    validate_payload_names("lut", files, license)?;
    let dir = root.join(id).join(version);
    let mut lut = LutFiles::default();
    for file in files {
        let path = text(file, "path").ok_or("missing LUT path")?;
        if Some(path) == license { continue; }
        let size = file["size"].as_u64().ok_or("missing LUT file size")?;
        let mut bytes = Vec::new();
        File::open(dir.join(path)).and_then(|f| f.take(size + 1).read_to_end(&mut bytes))
            .map_err(|e| format!("{id}@{version} {path}: {e}"))?;
        if bytes.len() as u64 != size || sha256_hex(&bytes) != file["sha256"] {
            return Err(format!("{id}@{version} {path}: LUT payload mismatch"));
        }
        lut.add(path, &bytes)?;
    }
    let (mut header, rgb) = lut.finish()?;
    header["id"] = json!(id);
    header["version"] = json!(version);
    Ok((header, rgb))
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct LookPin {
    id: String,
    version: String,
    strength: f64,
}

/// Resolve native delivery at dispatch, including pool exports. Only the pin
/// comes from the webview. A raw upload cannot substitute its own samples.
pub(crate) fn render_lut(
    root: &Path, method: &str, params: &mut Value, payload: &[u8],
) -> Result<Vec<u8>, String> {
    if !matches!(method, "render_view" | "render_proof" | "export_frame") || !payload.is_empty() {
        return Err("look_lut requires a view, proof or frame request without upload data".into());
    }
    let pin: LookPin = serde_json::from_value(params["look_lut"].take())
        .map_err(|err| format!("invalid look_lut: {err}"))?;
    if pin.id.is_empty() || pin.version.is_empty() || !(0.0..=100.0).contains(&pin.strength) {
        return Err("look_lut requires an exact version and a strength from 0 to 100".into());
    }
    if pin.strength == 0.0 {
        params.as_object_mut().ok_or("invalid view params")?.remove("look_lut");
        return Ok(Vec::new());
    }
    if params["process_version"] != 2 || params["format"] == "di" {
        return Err("active look_lut requires PV2 and is unavailable for DI".into());
    }
    let (mut descriptor, rgb) = resolve_table(root, &pin.id, &pin.version)?;
    descriptor["strength"] = json!(pin.strength);
    params["look_lut"] = descriptor;
    Ok(rgb)
}
