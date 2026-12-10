//! Validate L1 manifests and payloads before they enter the installed registry.

use semver::Version;
use serde_json::Value;
use std::collections::HashSet;

const MAX_FILES: usize = 64;
pub(super) const MAX_FILE: u64 = 32 * 1024 * 1024;
pub(super) const MAX_MANIFEST: u64 = 256 * 1024;
const MAX_MODEL_BIN: u64 = 128 * 1024 * 1024;
pub(super) const MAX_MODEL: u64 = 2 * 1024 * 1024 * 1024;
const MAX_PROFILE: u64 = 4 * 1024 * 1024; // minilab.cpp's read_bytes limit
const MAX_PREVIEW: u64 = 1024 * 1024;
const MAX_PATH: usize = 180;

const MODEL_RUNTIME_DLLS: [&str; 17] = [
    "files/onnxruntime.dll",
    "files/directml.dll",
    "files/msvcp140.dll",
    "files/msvcp140_1.dll",
    "files/vcruntime140.dll",
    "files/vcruntime140_1.dll",
    "files/stable-diffusion.dll",
    "files/ggml.dll",
    "files/ggml-base.dll",
    "files/ggml-vulkan.dll",
    "files/ggml-cpu.dll",
    "files/ggml-cuda.dll",
    "files/libggml.so",
    "files/libwebp.dll",
    "files/libwebpdemux.dll",
    "files/libwebpmux.dll",
    "files/libsharpyuv.dll",
];

const SMART_WORKER_CLI_NAMES: [&str; 4] = ["sd-cli.exe", "sd.exe", "sd-cli", "sd"];

fn is_model_runtime_dll(path: &str) -> bool {
    let lower = path.to_ascii_lowercase();
    if MODEL_RUNTIME_DLLS.iter().any(|allowed| *allowed == lower) || lower == "files/webm.dll" {
        return true;
    }
    lower.strip_prefix("files/").is_some_and(|name| {
        !name.contains('/')
            && name.starts_with("ggml-cpu-")
            && (name.ends_with(".dll") || name.ends_with(".so"))
    })
}

fn is_model_cli_binary(path: &str) -> bool {
    let lower = path.to_ascii_lowercase();
    lower.strip_prefix("files/").is_some_and(|name| SMART_WORKER_CLI_NAMES.contains(&name))
}

fn is_model_weight_path(path: &str) -> bool {
    let lower = path.to_ascii_lowercase();
    lower.ends_with(".onnx") || lower.ends_with(".gguf") || lower.ends_with(".safetensors")
}

const KINDS: [&str; 6] = ["profile", "lut", "preset", "border", "watermark-template", "model"];
const LICENSES: [&str; 7] = ["CC-BY-SA-4.0", "CC-BY-4.0", "CC0-1.0", "MIT", "Apache-2.0", "GPL-3.0-or-later", "GPL-3.0-only"];
const PROVENANCE: [&str; 4] = ["measured", "estimated", "community", "unsourced"];

pub(crate) fn valid_id(id: &str) -> bool {
    let len = id.len();
    if !(3..=128).contains(&len) || !id.is_ascii() { return false; }
    id.split('.').all(|label| {
        !label.is_empty()
            && !label.starts_with('-')
            && !label.ends_with('-')
            && !label.contains("--")
            && label.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
    })
}

pub(super) fn valid_version(version: &str) -> bool {
    version.len() <= 128 && Version::parse(version).is_ok()
}

pub(crate) fn version_matches(version: &Version, range: &str) -> Result<bool, String> {
    let invalid = || format!("invalid version range '{range}'");
    if range.is_empty() || range.len() > 120 { return Err(invalid()); }
    let current = [version.major, version.minor, version.patch];
    let mut any = false;
    for clause in range.split(" || ") {
        let mut all = true;
        for token in clause.split(' ') {
            let (operator, operand) = [">=", "<=", ">", "<", "="].into_iter()
                .find_map(|op| token.strip_prefix(op).map(|value| (op, value))).unwrap_or(("=", token));
            let mut target = [0u64; 3];
            let mut width = 0;
            for part in operand.split('.') {
                if width == 3 || part.is_empty() || !part.bytes().all(|b| b.is_ascii_digit())
                    || part.len() > 1 && part.starts_with('0')
                {
                    return Err(invalid());
                }
                target[width] = part.parse().map_err(|_| invalid())?;
                width += 1;
            }
            use std::cmp::Ordering::{Equal, Greater, Less};
            all &= match (operator, current[..width].cmp(&target[..width])) {
                ("=", Equal) | (">", Greater) | ("<", Less)
                | (">=", Equal | Greater) | ("<=", Equal | Less) => true,
                _ => false,
            };
        }
        // Parse every alternative even if a previous clause matched.
        any |= all;
    }
    Ok(any)
}

pub(super) fn app_compatible(manifest: &Value) -> Result<(), String> {
    let app = Version::parse(env!("CARGO_PKG_VERSION")).expect("application version is SemVer");
    let range = required_text(manifest, "app", "manifest")?;
    // The range evaluator compares the numeric core, allowing app betas.
    if !version_matches(&app, range)? {
        return Err(format!("pack requires app {range}; running app is {app}"));
    }
    Ok(())
}

pub(super) fn requirements(manifest: &Value) -> Result<Vec<(&str, Option<&str>)>, String> {
    let Some(raw) = manifest.get("requires") else { return Ok(Vec::new()); };
    let list = raw.as_array().filter(|a| a.len() <= 16).ok_or("manifest.requires must have at most 16 entries")?;
    let mut seen = HashSet::new();
    let mut out = Vec::with_capacity(list.len());
    for requirement in list {
        let id = required_text(requirement, "id", "manifest.requires")?;
        if !valid_id(id) || text(manifest, "id") == Some(id) || !seen.insert(id) {
            return Err(format!("manifest.requires: invalid, self or duplicate dependency '{id}'"));
        }
        let range = requirement.get("version").map(|r| {
            let range = r.as_str().ok_or("manifest.requires.version must be a range string")?;
            version_matches(&Version::new(0, 0, 0), range)?;
            Ok::<_, String>(range)
        }).transpose()?;
        out.push((id, range));
    }
    Ok(out)
}

pub(super) fn text<'a>(v: &'a Value, key: &str) -> Option<&'a str> { v.get(key).and_then(Value::as_str) }

fn required_text<'a>(v: &'a Value, key: &str, what: &str) -> Result<&'a str, String> {
    text(v, key).filter(|s| !s.trim().is_empty()).ok_or_else(|| format!("{what}: missing {key}"))
}

fn safe_segment(segment: &str) -> bool {
    if segment.is_empty() || segment.ends_with('.')
        || !segment.bytes().all(|c| c.is_ascii_alphanumeric() || matches!(c, b'.' | b'_' | b'-'))
    {
        return false;
    }
    let stem = segment.split('.').next().unwrap_or("").to_ascii_uppercase();
    !matches!(stem.as_str(), "CON" | "PRN" | "AUX" | "NUL")
        && !["COM", "LPT"].iter().any(|prefix| {
            stem.strip_prefix(prefix).is_some_and(|n| n.len() == 1 && matches!(n.as_bytes()[0], b'1'..=b'9'))
        })
}

pub(super) fn safe_rel_path(path: &str) -> bool {
    path.len() <= MAX_PATH && path.strip_prefix("files/").is_some_and(|rest| {
        rest.split('/').count() <= 4 && rest.split('/').all(safe_segment)
    })
}

pub(super) fn payload_limit(kind: &str, path: &str) -> (u64, &'static str) {
    match (kind, path) {
        ("profile", _) if stock_id_of(path).is_some() => (MAX_PROFILE, "4 MiB"),
        ("border", "files/preview.png") => (MAX_PREVIEW, "1 MiB"),
        ("model", p) if is_model_weight_path(p) => (MAX_MODEL, "2 GiB"),
        ("model", p) if is_model_runtime_dll(p) || is_model_cli_binary(p) => (MAX_MODEL_BIN, "128 MiB"),
        _ => (MAX_FILE, "32 MiB"),
    }
}

pub(super) fn validate_manifest(manifest: &Value) -> Result<(), String> {
    if manifest.get("schemaVersion").and_then(Value::as_u64) != Some(1) {
        return Err("pack needs a newer ClearRoll (schemaVersion > 1)".into());
    }
    let id = required_text(manifest, "id", "manifest")?;
    if !valid_id(id) { return Err(format!("manifest: invalid id '{id}'")); }
    let name = required_text(manifest, "name", "manifest")?;
    if name.chars().count() > 80 { return Err("manifest: name is longer than 80 characters".into()); }
    let version = required_text(manifest, "version", "manifest")?;
    if !valid_version(version) { return Err(format!("manifest: invalid version '{version}'")); }
    let kind = required_text(manifest, "kind", "manifest")?;
    if !KINDS.contains(&kind) { return Err(format!("manifest: unknown kind '{kind}'")); }
    app_compatible(manifest)?;
    requirements(manifest)?;
    let license = required_text(manifest, "license", "manifest")?;
    let licence_ok = LICENSES.contains(&license) || license.starts_with("LicenseRef-");
    if !licence_ok { return Err(format!("manifest: licence '{license}' is not accepted")); }
    if license.starts_with("LicenseRef-") { required_text(manifest, "licenseFile", "manifest")?; }
    let author = manifest.get("author").ok_or("manifest: missing author")?;
    required_text(author, "name", "manifest.author")?;
    required_text(manifest, "description", "manifest")?;
    let provenance = manifest.get("provenance").ok_or("manifest: missing provenance")?;
    let source = required_text(provenance, "source", "manifest.provenance")?;
    let status = required_text(provenance, "status", "manifest.provenance")?;
    if !PROVENANCE.contains(&status) { return Err(format!("manifest.provenance: unknown status '{status}'")); }
    required_text(provenance, "method", "manifest.provenance")?;
    if status == "unsourced" {
        if source != "none" { return Err("manifest.provenance: unsourced requires source 'none'".into()); }
        if kind == "profile" || kind == "lut" {
            return Err(format!("manifest: a {kind} pack cannot be unsourced"));
        }
    }
    let files = manifest.get("files").and_then(Value::as_array).ok_or("manifest: missing files")?;
    if files.is_empty() || files.len() > MAX_FILES {
        return Err(format!("manifest: files must be 1..={MAX_FILES}"));
    }
    let mut seen = std::collections::HashSet::new();
    for file in files {
        let path = required_text(file, "path", "manifest.files")?;
        if !safe_rel_path(path) { return Err(format!("manifest.files: unsafe path '{path}'")); }
        if !seen.insert(path.to_ascii_lowercase()) { return Err(format!("manifest.files: duplicate '{path}'")); }
        let sha = required_text(file, "sha256", "manifest.files")?;
        if sha.len() != 64 || !sha.chars().all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase()) {
            return Err(format!("manifest.files: bad sha256 for '{path}'"));
        }
        let size = file.get("size").and_then(Value::as_u64).ok_or_else(|| format!("manifest.files: missing size for '{path}'"))?;
        let (limit, label) = payload_limit(kind, path);
        if size > limit { return Err(format!("manifest.files: '{path}' is larger than {label}")); }
    }
    if let Some(license_file) = manifest.get("licenseFile") {
        let path = license_file.as_str().ok_or("manifest: invalid licenseFile")?;
        if !files.iter().any(|file| text(file, "path") == Some(path)) {
            return Err("manifest: licenseFile must name a listed payload".into());
        }
        let name = path.rsplit('/').next().unwrap_or_default().to_ascii_lowercase();
        if name.contains('.') && !name.ends_with(".txt") && !name.ends_with(".md") {
            return Err("manifest: licenseFile must be a plain text file".into());
        }
    }
    Ok(())
}

/// OS-owned exclusive lock on `Packs/.lock`: process exit or crash releases it
/// automatically (matching `agent_files::acquire`), preventing permanent pack
/// lockouts if the app is killed mid-install.

pub(super) fn stock_id_of(path: &str) -> Option<String> {
    let rest = path.strip_prefix("files/")?;
    let stem = rest.strip_suffix(".json")?;
    if stem.is_empty() || stem.len() > 96 ||
        !stem.bytes().all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'-')) { return None; }
    Some(stem.to_string())
}

fn numeric_array(value: &Value, expected: usize) -> bool {
    value.as_array().is_some_and(|a| a.len() == expected && a.iter().all(|v| v.is_number() || v.is_null()))
}

fn matrix(value: &Value, rows: usize, cols: usize) -> bool {
    value.as_array().is_some_and(|a| a.len() == rows && a.iter().all(|row| numeric_array(row, cols)))
}

fn validate_profile(value: &Value, stem: &str) -> Result<(), String> {
    if !value["metadata"].is_object() { return Err("metadata must be an object".into()); }
    let info = &value["info"];
    if text(info, "stock") != Some(stem) { return Err("info.stock must match the filename".into()); }
    if let Some(v) = info.get("type") {
        if !matches!(v.as_str(), Some("negative" | "positive")) { return Err("invalid info.type".into()); }
    }
    let data = &value["data"];
    // The engine uses JSON null as missing spectral data (NaN); the axes,
    // unlike spectral samples, must consist of finite ordered coordinates.
    if !data["wavelengths"].as_array().is_some_and(|a| a.len() == 81 && a.iter().enumerate().all(|(i, v)| {
        v.as_f64() == Some((380 + 5 * i) as f64)
    })) {
        return Err("data.wavelengths must be 380 through 780 nm at 5 nm intervals".into());
    }
    for field in ["log_sensitivity", "channel_density"] {
        if !matrix(&data[field], 81, 3) { return Err(format!("data.{field} must be 81 脳 3")); }
    }
    if !numeric_array(&data["base_density"], 81) { return Err("data.base_density must have 81 values".into()); }
    if data.get("midscale_neutral_density").is_some_and(|v| !numeric_array(v, 81)) {
        return Err("data.midscale_neutral_density must have 81 values".into());
    }
    let axis = data["log_exposure"].as_array().filter(|a| a.len() >= 2 && a.iter().all(Value::is_number)
        && a.windows(2).all(|p| p[0].as_f64() < p[1].as_f64()))
        .ok_or("data.log_exposure must be an increasing numeric array")?;
    if !matrix(&data["density_curves"], axis.len(), 3) { return Err("data.density_curves must match log_exposure 脳 3".into()); }
    if data.get("density_curves_layers").is_some_and(|v| {
        !v.as_array().is_some_and(|layers| layers.len() == axis.len() && layers.iter().all(|layer| matrix(layer, 3, 3)))
    }) {
        return Err("data.density_curves_layers must match log_exposure 脳 3 脳 3".into());
    }
    if let Some(grain) = info.get("grain_structure") {
        if !grain.is_object() { return Err("info.grain_structure must be an object".into()); }
        if let Some(clump) = grain.get("clump_sigma_um") {
            if !clump.as_array().is_some_and(|a| a.len() == 3 && a.iter().all(|v| v.as_f64().is_some_and(|n| n > 0.0)))
                || grain.get("amplitude_scale").is_some_and(|v| !v.as_f64().is_some_and(|n| n > 0.0))
            {
                return Err("info.grain_structure values must be positive".into());
            }
        } else {
            required_text(grain, "status", "info.grain_structure")?;
        }
    }
    if let Some(reciprocity) = info.get("reciprocity") {
        let points = reciprocity["points"].as_array().filter(|a| a.len() >= 2)
            .ok_or("info.reciprocity needs at least two points")?;
        let mut previous = 0.0;
        for point in points {
            let pair = point.as_array().filter(|v| v.len() == 2).ok_or("invalid reciprocity point")?;
            let time = pair[0].as_f64().filter(|n| *n > previous).ok_or("reciprocity times must increase")?;
            if !pair[1].as_f64().is_some_and(|n| n >= 0.0) { return Err("invalid reciprocity stops".into()); }
            previous = time;
        }
    }
    if let Some(bandpass) = data.get("hanatos2025_adaptation_window_params") {
        if ![0, 4, 8].iter().any(|n| numeric_array(bandpass, *n)) {
            return Err("invalid data.hanatos2025_adaptation_window_params".into());
        }
    }
    if let Some(model) = data.get("density_curves_model") {
        let centers = model["centers"].as_array().filter(|v| !v.is_empty())
            .ok_or("data.density_curves_model requires centers")?;
        let cols = centers[0].as_array().filter(|v| !v.is_empty())
            .ok_or("data.density_curves_model centers must be a matrix")?.len();
        for key in ["centers", "amplitudes", "sigmas"] {
            if !matrix(&model[key], centers.len(), cols) {
                return Err(format!("data.density_curves_model.{key} does not match centers"));
            }
        }
    }
    if let Some(edr) = data.get("edr_tone_map") {
        let domain = edr["domain_log2_y"].as_array().filter(|v| v.len() == 2 && v.iter().all(Value::is_number));
        let target = edr["target_log2_y"].as_array().filter(|v| v.len() >= 2 && v.iter().all(Value::is_number));
        let toe = edr["toe_y"].as_f64().filter(|v| *v > 0.0);
        let shoulder = edr.get("shoulder_y").map_or(Some(1.0), Value::as_f64);
        if edr["version"].as_u64() != Some(1) || target.is_none()
            || !domain.is_some_and(|v| v[0].as_f64() < v[1].as_f64())
            || !toe.zip(shoulder).is_some_and(|(toe, shoulder)| toe < shoulder)
        {
            return Err("invalid data.edr_tone_map".into());
        }
    }
    Ok(())
}

pub(super) fn validate_watermark(value: &Value) -> Result<(), String> {
    if !value["text"].as_str().is_some_and(|s| !s.trim().is_empty() && s.len() <= 200 && !s.chars().any(char::is_control)) {
        return Err("watermark text must be 1..200 bytes of printable UTF-8".into());
    }
    if value.get("font").is_some() && !matches!(text(value, "font"), Some("sans" | "hand" | "cjk")) {
        return Err("watermark font must name a bundled font: sans, hand or cjk".into());
    }
    if !matches!(text(value, "position"), Some("bottom-right" | "bottom-left" | "top-right" | "top-left" | "center")) {
        return Err("invalid watermark position".into());
    }
    if !in_range(&value["opacity"], 0.05, 1.0) || !in_range(&value["size"], 0.01, 0.20) {
        return Err("watermark opacity or size is outside the allowed range".into());
    }
    Ok(())
}

fn in_range(value: &Value, low: f64, high: f64) -> bool {
    value.as_f64().is_some_and(|n| (low..=high).contains(&n))
}

pub(super) fn validate_preset(value: &Value) -> Result<(), String> {
    if value["schemaVersion"].as_u64() != Some(1) { return Err("preset schemaVersion must be 1".into()); }
    required_text(value, "name", "preset")?;
    match text(value, "kind") {
        Some("edit") => {
            if !value["params"].is_object() { return Err("edit preset params must be an object".into()); }
            if value.get("adjustments").is_some_and(|v| !v.is_object()) {
                return Err("edit preset adjustments must be an object".into());
            }
            for field in ["filmStock", "printStock"] {
                if value["params"].get(field).is_some_and(|v| !v.as_str().is_some_and(|s| !s.trim().is_empty())) {
                    return Err(format!("edit preset params.{field} must be a stock id"));
                }
            }
            if ["geometry", "crop", "masks"].iter().any(|k| value.get(k).is_some()) {
                return Err("edit presets cannot contain frame geometry or masks".into());
            }
        }
        Some("export") => {
            let recipe = &value["recipe"];
            if !recipe.is_object() || ["id", "name", "folder"].iter().any(|k| recipe.get(k).is_some()) {
                return Err("export preset recipe must omit id, name and folder".into());
            }
            if !matches!(text(recipe, "format"), Some("jpeg" | "png" | "tiff" | "di"))
                || !matches!(recipe["bitDepth"].as_u64(), Some(8 | 16))
                || !matches!(text(recipe, "colorSpace"), Some("sRGB" | "display-p3" | "prophoto" | "adobe-rgb" | "rec2020"))
                || !in_range(&recipe["quality"], 1.0, 100.0) || recipe["longEdge"].as_u64().is_none()
                || !matches!(text(recipe, "existing"), Some("addSuffix" | "overwrite" | "skip"))
                || !recipe["subfolder"].as_str().is_some_and(|s| s.is_empty() || (
                    !s.contains(['/', '\\', ':']) && s != "." && s != ".."))
                || !recipe["naming"]["separator"].is_string()
            {
                return Err("invalid export preset recipe".into());
            }
            for field in ["order", "tokens"] {
                if !recipe["naming"][field].as_array().is_some_and(|v| v.iter().all(|t|
                    matches!(t.as_str(), Some("originalName" | "filmStock" | "printStock" | "date"))))
                {
                    return Err(format!("invalid export preset naming.{field}"));
                }
            }
            if recipe.get("tiffCompression").is_some_and(|v| !matches!(v.as_str(), Some("none" | "lzw" | "deflate")))
                || ["embedsPreview", "instantFrame"].iter().any(|k| recipe.get(k).is_some_and(|v| !v.is_boolean()))
            {
                return Err("invalid export preset TIFF or instant-frame options".into());
            }
            if let Some(watermark) = recipe.get("watermark") { validate_watermark(watermark)?; }
        }
        _ => return Err("preset kind must be edit or export".into()),
    }
    Ok(())
}

pub(super) fn validate_border(value: &Value) -> Result<(), String> {
    required_text(value, "id", "border")?;
    required_text(&value["name"], "en", "border.name")?;
    required_text(&value["name"], "zh", "border.name")?;
    if value.get("auto").is_some() || value.get("pack").is_some() {
        return Err("border must not contain built-in or runtime markers".into());
    }
    if !matches!(text(value, "group"), Some("classic" | "color" | "pattern" | "metal")) {
        return Err("unknown border group".into());
    }
    if !matches!(text(value, "pattern"), Some("solid" | "gradient" | "stripes" | "rainbow" | "dots" | "checker" | "pinstripe")) {
        return Err("unknown border pattern".into());
    }
    for color in ["base", "accent", "ink"] {
        if !value[color].as_array().is_some_and(|arr| arr.len() == 3 &&
            arr.iter().all(|v| v.as_u64().is_some_and(|n| n <= 255)))
        {
            return Err(format!("border {color} must be three integers from 0 to 255"));
        }
    }
    if !value["frequency"].as_u64().is_some_and(|n| n <= 255) || !in_range(&value["duty"], 0.0, 1.0) {
        return Err("border frequency or duty is outside the host range".into());
    }
    Ok(())
}

fn lut_triple(mut values: std::str::SplitAsciiWhitespace<'_>) -> Option<[f64; 3]> {
    let mut out = [0.0_f64; 3];
    for value in &mut out { *value = values.next()?.parse().ok()?; }
    (values.next().is_none() && out.iter().all(|v| v.is_finite())).then_some(out)
}

fn validate_cube(bytes: &[u8]) -> Result<(), String> {
    let source = std::str::from_utf8(bytes).map_err(|e| format!("invalid cube text: {e}"))?;
    let mut size: Option<usize> = None;
    let mut samples = 0;
    for raw in source.lines() {
        let line = raw.split('#').next().unwrap_or("").trim();
        let mut words = line.split_ascii_whitespace();
        let Some(first) = words.next() else { continue; };
        match first {
            "TITLE" if samples == 0 && words.next().is_some() => {}
            "DOMAIN_MIN" | "DOMAIN_MAX" if samples == 0 && lut_triple(words.clone()).is_some() => {}
            "LUT_3D_SIZE" if samples == 0 && size.is_none() => {
                size = words.next().and_then(|n| n.parse().ok()).filter(|n| matches!(n, 17 | 33 | 65));
                if size.is_none() || words.next().is_some() { return Err("LUT_3D_SIZE must be 17, 33 or 65".into()); }
            }
            _ => {
                let side = size.ok_or("cube needs LUT_3D_SIZE before any samples")?;
                if lut_triple(line.split_ascii_whitespace()).is_none() {
                    return Err("cube sample must be three finite numbers".into());
                }
                samples += 1;
                if samples > side.pow(3) { return Err(format!("cube must contain exactly {} samples", side.pow(3))); }
            }
        }
    }
    let expected = size.ok_or("cube is missing LUT_3D_SIZE")?.pow(3);
    if samples != expected { return Err(format!("cube contains {samples} samples; expected {expected}")); }
    Ok(())
}

fn validate_lut_descriptor(value: &Value) -> Result<(), String> {
    if text(value, "kind") != Some("lut") || value["schemaVersion"].as_u64() != Some(1) {
        return Err("LUT descriptor must have kind 'lut' and schemaVersion 1".into());
    }
    required_text(value, "title", "LUT descriptor")?;
    for key in ["input", "output"] {
        if !matches!(text(value, key), Some("srgb" | "display-p3" | "prophoto" | "linear" | "cineon" | "log3")) {
            return Err(format!("unknown LUT descriptor {key} encoding"));
        }
    }
    let triple = |key: &str| value[key].as_array().filter(|a| a.len() == 3 && a.iter().all(Value::is_number));
    if !triple("domainMin").zip(triple("domainMax")).is_some_and(|(lo, hi)| {
        lo.iter().zip(hi).all(|(lo, hi)| lo.as_f64() < hi.as_f64())
    }) {
        return Err("LUT descriptor domains must be increasing numeric triples".into());
    }
    Ok(())
}

pub(super) fn validate_model_descriptor(value: &Value) -> Result<(), String> {
    let task = required_text(value, "task", "model descriptor")?;
    if !matches!(task, "subject-segmentation" | "inpaint-fast" | "inpaint-smart") {
        return Err("model descriptor 'task' must be 'subject-segmentation', 'inpaint-fast', or 'inpaint-smart'".into());
    }
    let default_backend = if task == "inpaint-smart" { "sd-worker" } else { "onnx" };
    let backend = match value.get("backend") {
        Some(raw) => raw.as_str().filter(|b| matches!(*b, "onnx" | "sd-worker"))
            .ok_or("model descriptor 'backend' must be 'onnx' or 'sd-worker'")?,
        None => default_backend,
    };
    if task == "subject-segmentation" && backend != "onnx" {
        return Err("model descriptor 'subject-segmentation' requires 'onnx' backend".into());
    }
    let file = required_text(value, "file", "model descriptor")?;
    let lower = file.to_ascii_lowercase();
    let ext_ok = match backend {
        "onnx" => lower.ends_with(".onnx"),
        "sd-worker" => lower.ends_with(".gguf") || lower.ends_with(".safetensors"),
        _ => false,
    };
    if !safe_segment(file) || !ext_ok {
        return Err(match backend {
            "onnx" => "model descriptor 'file' must be a single-segment .onnx filename".into(),
            _ => "model descriptor 'file' must be a single-segment .gguf or .safetensors filename".into(),
        });
    }
    if let Some(precision) = value.get("precision") {
        if !matches!(precision.as_str(), Some("fp16" | "fp32" | "q4" | "q5" | "q8" | "fp8")) {
            return Err("model descriptor 'precision' must be 'fp16', 'fp32', 'q4', 'q5', 'q8', or 'fp8'".into());
        }
    }
    if let Some(size) = value.get("inputSize") {
        if !size.as_u64().is_some_and(|n| (64..=4096).contains(&n)) {
            return Err("model descriptor 'inputSize' must be an integer between 64 and 4096".into());
        }
    }
    let check_triple = |key: &str, positive: bool| -> Result<(), String> {
        let Some(raw) = value.get(key) else { return Ok(()); };
        let arr = raw.as_array().filter(|a| a.len() == 3)
            .ok_or_else(|| format!("model descriptor '{key}' must be a 3-number array"))?;
        for item in arr {
            let v = item.as_f64()
                .ok_or_else(|| format!("model descriptor '{key}' entries must be finite numbers"))?;
            if !v.is_finite() || (positive && !(v > 1e-6)) {
                return Err(format!("model descriptor '{key}' contains an invalid value"));
            }
        }
        Ok(())
    };
    check_triple("mean", false)?;
    check_triple("std", true)?;
    if let Some(act) = value.get("activation") {
        if !matches!(act.as_str(), Some("minmax" | "sigmoid")) {
            return Err("model descriptor 'activation' must be 'minmax' or 'sigmoid'".into());
        }
    }
    if let Some(cli) = value.get("cli") {
        if task != "inpaint-smart" || backend != "sd-worker" {
            return Err("model descriptor 'cli' is only valid for inpaint-smart sd-worker packs".into());
        }
        let name = cli.as_str().map(str::to_ascii_lowercase).ok_or("model descriptor 'cli' must be a filename")?;
        if !SMART_WORKER_CLI_NAMES.contains(&name.as_str()) {
            return Err("model descriptor 'cli' must be sd-cli(.exe) or sd(.exe)".into());
        }
    }
    Ok(())
}

pub(super) fn validate_binary_or_weight_head(kind: &str, path: &str, head: &[u8], len: u64) -> Result<bool, String> {
    if kind == "model" && (is_model_runtime_dll(path) || is_model_cli_binary(path)) {
        let lower = path.to_ascii_lowercase();
        let needs_pe = lower.ends_with(".dll") || lower.ends_with(".exe");
        if len < 1024 || (needs_pe && !head.starts_with(b"MZ")) || (!needs_pe && !head.starts_with(b"\x7fELF")) {
            return Err(format!("model binary '{path}' must be a valid native executable/library, not an LFS pointer or stub"));
        }
        return Ok(true);
    }
    if kind == "model" && path != "files/model.json" {
        if len < 1024 || head.starts_with(b"version https://git-lfs.github.com/spec/v1") {
            return Err("model payload must be a valid model weight file, not an LFS pointer or stub".into());
        }
        return Ok(true);
    }
    Ok(false)
}

pub(super) fn validate_payload(kind: &str, path: &str, bytes: &[u8]) -> Result<(), String> {
    if kind == "lut" && path != "files/lut.json" { return validate_cube(bytes); }
    if validate_binary_or_weight_head(kind, path, bytes, bytes.len() as u64)? {
        return Ok(());
    }
    if kind == "border" && path == "files/preview.png" {
        if !bytes.starts_with(b"\x89PNG\r\n\x1a\n\0\0\0\x0dIHDR")
            || !bytes.get(16..24).is_some_and(|dims| dims.chunks_exact(4).all(|dim| {
                (1..=1024).contains(&u32::from_be_bytes(dim.try_into().unwrap()))
            }))
        {
            return Err("preview.png must have PNG dimensions at most 1024 脳 1024".into());
        }
        return Ok(());
    }
    let value: Value = serde_json::from_slice(bytes).map_err(|err| format!("invalid JSON: {err}"))?;
    match kind {
        "profile" => validate_profile(&value, &stock_id_of(path).ok_or("invalid profile filename")?),
        "preset" => validate_preset(&value),
        "border" => validate_border(&value),
        "watermark-template" => validate_watermark(&value),
        "lut" => validate_lut_descriptor(&value),
        "model" => validate_model_descriptor(&value),
        _ => unreachable!(),
    }
}

pub(super) fn validate_payload_names(kind: &str, files: &[Value], license: Option<&str>) -> Result<(), String> {
    let payload: Vec<_> = files.iter().filter_map(|f| text(f, "path")).filter(|p| Some(*p) != license).collect();
    let valid = match kind {
        "profile" => payload.len() == 1 && stock_id_of(payload[0]).is_some(),
        "preset" => payload == ["files/preset.json"],
        "border" => payload.contains(&"files/border.json") && payload.iter().all(|p| matches!(*p, "files/border.json" | "files/preview.png")),
        "watermark-template" => payload == ["files/watermark.json"],
        "lut" => payload.len() == 2 && payload.contains(&"files/lut.json")
            && payload.iter().any(|p| p.to_ascii_lowercase().ends_with(".cube")),
        "model" => {
            let weight_count = payload.iter().filter(|p| is_model_weight_path(p)).count();
            payload.contains(&"files/model.json")
                && weight_count == 1
                && payload.iter().all(|p| *p == "files/model.json"
                    || is_model_weight_path(p)
                    || is_model_runtime_dll(p)
                    || is_model_cli_binary(p))
        }
        _ => false,
    };
    if !valid { return Err(format!("invalid {kind} payload file set")); }
    Ok(())
}
