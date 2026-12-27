use crate::pack_install_job::InstallControl;
use semver::Version;
use serde_json::{Value, json};
use std::collections::HashSet;
use std::fs;
use std::io::{Cursor, Write};
use std::path::Path;
use super::pack_install::{
    archived_entry_kind,
    hash_local_archive,
    install_archive,
    install_archive_as,
    install_archive_file,
    install_repository_archive,
    sha256_hex,
};
use super::pack_registry::{
    acquire_lock,
    active_ai_models,
    active_json_payloads,
    active_segmentation_model_path,
    border_payloads,
    installed_manifest_if_usable,
    list,
    preset_payloads,
    read_index,
    remove_from_index,
    set_active,
    set_ignored,
    uninstall,
    uninstall_impact,
    uninstall_version,
    write_index,
};
use super::pack_validate::version_matches;
use zip::write::SimpleFileOptions;

const VALID_PRESET: &[u8] =
    br#"{"schemaVersion":1,"kind":"edit","name":"Valid look","params":{}}"#;

pub(super) fn valid_profile(stock: &str) -> Vec<u8> {
    let mut value: Value = serde_json::from_slice(include_bytes!(
        "../../../../engine/resources/profiles/kodak_gold_200.json"
    )).unwrap();
    value["info"]["stock"] = json!(stock);
    serde_json::to_vec(&value).unwrap()
}

#[test]
fn legacy_models_require_the_complete_known_manifest() {
    // From the signed v3.3.0 ISNet archive, with different JSON whitespace.
    let mut model: Value = serde_json::from_str(include_str!("isnet-v1.fixture.json")).unwrap();
    super::pack_validate::validate_manifest(&model).unwrap();
    assert!(super::pack_validate::legacy_model(&semver::Version::new(5, 0, 0),
        "app.spektralab.model.isnet-general-use", "model", "1.0.0", ">=3 <4").is_none());
    model["files"][0]["sha256"] = json!("a".repeat(64));
    assert!(super::pack_validate::app_compatible(&model).is_err());
    model["kind"] = json!("profile");
    assert!(super::pack_validate::app_compatible(&model).is_err());
    model["app"] = json!(">=3 <5");
    super::pack_validate::app_compatible(&model).unwrap();
}

#[test]
fn accepts_only_regular_zip_entry_kinds() {
    assert!(archived_entry_kind(None, false));
    assert!(archived_entry_kind(Some(0o100644), false));
    assert!(archived_entry_kind(Some(0o040755), true));
    for special_type in [0o010000, 0o020000, 0o060000, 0o120000, 0o140000] {
        assert!(!archived_entry_kind(Some(special_type), false));
        assert!(!archived_entry_kind(Some(special_type), true));
    }
}

fn pack_zip(payload: &[u8], declared_hash: Option<String>) -> Vec<u8> {
    let manifest = json!({
        "schemaVersion": 1,
        "id": "org.example.test-pack",
        "name": "Test pack",
        "version": "1.0.0",
        "kind": "preset",
        "app": ">=3 <5",
        "license": "CC0-1.0",
        "author": { "name": "Tests" },
        "description": "A fixture.",
        "provenance": { "source": "none", "status": "unsourced", "method": "fixture" },
        "files": [{ "path": "files/preset.json", "sha256": declared_hash.unwrap_or_else(|| sha256_hex(payload)), "size": payload.len() }],
    });
    let mut writer = zip::ZipWriter::new(Cursor::new(Vec::new()));
    let options = SimpleFileOptions::default();
    writer.start_file("manifest.json", options).unwrap();
    writer.write_all(serde_json::to_string(&manifest).unwrap().as_bytes()).unwrap();
    writer.start_file("files/preset.json", options).unwrap();
    writer.write_all(payload).unwrap();
    writer.finish().unwrap().into_inner()
}

pub(super) fn profile_zip(id: &str, rel: &str, payload: &[u8]) -> Vec<u8> {
    let manifest = json!({
        "schemaVersion": 1, "id": id, "name": "Profile pack", "version": "1.0.0",
        "kind": "profile", "app": ">=3 <5", "license": "CC0-1.0",
        "author": { "name": "Tests" }, "description": "A profile fixture.",
        "provenance": { "source": "fixture", "status": "estimated", "method": "fixture" },
        "files": [{ "path": rel, "sha256": sha256_hex(payload), "size": payload.len() }],
    });
    let mut writer = zip::ZipWriter::new(Cursor::new(Vec::new()));
    let options = SimpleFileOptions::default();
    writer.start_file("manifest.json", options).unwrap();
    writer.write_all(serde_json::to_string(&manifest).unwrap().as_bytes()).unwrap();
    writer.start_file(rel, options).unwrap();
    writer.write_all(payload).unwrap();
    writer.finish().unwrap().into_inner()
}

fn border_zip(id: &str, payload: &[u8]) -> Vec<u8> {
    let manifest = json!({
        "schemaVersion": 1, "id": id, "name": "Border pack", "version": "1.0.0",
        "kind": "border", "app": ">=3 <5", "license": "CC0-1.0",
        "author": { "name": "Tests" }, "description": "A border fixture.",
        "provenance": { "source": "none", "status": "unsourced", "method": "fixture" },
        "files": [{ "path": "files/border.json", "sha256": sha256_hex(payload), "size": payload.len() }],
    });
    let mut writer = zip::ZipWriter::new(Cursor::new(Vec::new()));
    let options = SimpleFileOptions::default();
    writer.start_file("manifest.json", options).unwrap();
    writer.write_all(serde_json::to_string(&manifest).unwrap().as_bytes()).unwrap();
    writer.start_file("files/border.json", options).unwrap();
    writer.write_all(payload).unwrap();
    writer.finish().unwrap().into_inner()
}

fn preset_zip(id: &str, payload: &[u8]) -> Vec<u8> {
    let manifest = json!({
        "schemaVersion": 1, "id": id, "name": "Preset pack", "version": "1.0.0",
        "kind": "preset", "app": ">=3 <5", "license": "CC0-1.0",
        "author": { "name": "Tests" }, "description": "A preset fixture.",
        "provenance": { "source": "none", "status": "unsourced", "method": "fixture" },
        "files": [{ "path": "files/preset.json", "sha256": sha256_hex(payload), "size": payload.len() }],
    });
    let mut writer = zip::ZipWriter::new(Cursor::new(Vec::new()));
    let options = SimpleFileOptions::default();
    writer.start_file("manifest.json", options).unwrap();
    writer.write_all(serde_json::to_string(&manifest).unwrap().as_bytes()).unwrap();
    writer.start_file("files/preset.json", options).unwrap();
    writer.write_all(payload).unwrap();
    writer.finish().unwrap().into_inner()
}

struct PackFixture(tempfile::TempDir);

impl std::ops::Deref for PackFixture {
    type Target = Path;
    fn deref(&self) -> &Path {
        self.0.path()
    }
}

fn temp_root(name: &str) -> PackFixture {
    PackFixture(tempfile::Builder::new().prefix(&format!("spk-packs-{name}-")).tempdir().unwrap())
}

#[test]
fn fixtures_are_independent_and_removed_on_drop() {
    let first = temp_root("cleanup");
    let path = first.to_path_buf();
    fs::write(path.join("marker"), b"present").unwrap();
    let second = temp_root("cleanup");
    assert_ne!(path, second.to_path_buf());
    assert!(path.join("marker").exists());
    drop(first);
    assert!(!path.exists());
    assert!(second.is_dir());
}

#[test]
fn repository_install_requires_the_signed_manifest_identity_before_commit() {
    let root = temp_root("repository-identity");
    let payload = br#"{"schemaVersion":1,"kind":"edit","name":"Example","params":{}}"#;
    let id = "org.example.repository-fixture";
    let bytes = preset_zip(id, payload);
    let origin = "https://packs.example.invalid/index.json";
    for expected in [(id, "2.0.0", "preset"), ("org.example.wrong", "1.0.0", "preset"), (id, "1.0.0", "border")] {
        let error = install_repository_archive(&root, &bytes, origin, &HashSet::new(), expected, &InstallControl::default()).unwrap_err();
        assert!(error.contains("manifest identity"));
        assert!(!root.join("index.json").exists());
    }
    let installed = install_repository_archive(&root, &bytes, origin, &HashSet::new(), (id, "1.0.0", "preset"), &InstallControl::default()).unwrap();
    assert_eq!(installed["record"]["source"], json!({"kind":"repository","url":origin}));
}

#[test]
fn rejects_an_invalid_preset_before_installing() {
    let root = temp_root("invalid-preset");
    let zip = pack_zip(br#"{"schemaVersion":1,"kind":"edit","name":"Not a recipe","params":[]}"#, None);
    let err = install_archive(&root, &zip, "x", &HashSet::new()).unwrap_err();
    assert!(err.contains("params"), "{err}");
    assert!(!root.join("index.json").exists());
}

#[test]
fn rejects_invalid_border_colors_before_installing() {
    let root = temp_root("invalid-border");
    let payload = br#"{"id":"paper","name":{"en":"Paper","zh":"Paper"},"group":"classic","base":[240,230,256],"accent":[230,220,210],"ink":[70,60,50],"pattern":"solid","frequency":0,"duty":0}"#;
    let err = install_archive(&root, &border_zip("org.example.papers", payload), "x", &HashSet::new()).unwrap_err();
    assert!(err.contains("base"), "{err}");
    assert!(!root.join("index.json").exists());
}

#[test]
fn rejects_a_profile_without_render_data_before_installing() {
    let root = temp_root("invalid-profile");
    let payload = br#"{"metadata":{},"info":{"stock":"custom_stock"},"data":{}}"#;
    let zip = profile_zip("org.example.test", "files/custom_stock.json", payload);
    let err = install_archive(&root, &zip, "x", &HashSet::new()).unwrap_err();
    assert!(err.contains("wavelengths"), "{err}");
    assert!(!root.join("index.json").exists());
}

#[test]
fn rejects_an_oversized_profile_before_reading_it() {
    let root = temp_root("oversized-profile");
    let payload = vec![b' '; (4 * 1024 * 1024) + 1];
    let zip = profile_zip("org.example.test", "files/custom_stock.json", &payload);
    let err = install_archive(&root, &zip, "x", &HashSet::new()).unwrap_err();
    assert!(err.contains("4 MiB"), "{err}");
    assert!(!root.join("index.json").exists());
}

fn test_pack(id: &str, version: &str, app: &str, kind: &str, requires: Value, file: &str, payload: &[u8]) -> Vec<u8> {
    let manifest = json!({
        "schemaVersion": 1, "id": id, "name": "Compatibility fixture", "version": version,
        "kind": kind, "app": app, "license": "CC0-1.0", "requires": requires,
        "author": { "name": "Tests" }, "description": "A fixture.",
        "provenance": { "source": "none", "status": "unsourced", "method": "fixture" },
        "files": [{ "path": file, "sha256": sha256_hex(payload), "size": payload.len() }],
    });
    let mut writer = zip::ZipWriter::new(Cursor::new(Vec::new()));
    writer.start_file("manifest.json", SimpleFileOptions::default()).unwrap();
    writer.write_all(&serde_json::to_vec(&manifest).unwrap()).unwrap();
    writer.start_file(file, SimpleFileOptions::default()).unwrap();
    writer.write_all(payload).unwrap();
    writer.finish().unwrap().into_inner()
}

#[test]
fn rejects_out_of_range_app_before_activating() {
    let root = temp_root("incompatible-app");
    for range in [">=2.4 <3", ">=99 <100"] {
        let zip = test_pack("org.example.incompatible", "1.0.0", range, "preset", json!([]), "files/preset.json", VALID_PRESET);
        let err = install_archive(&root, &zip, "x", &HashSet::new()).unwrap_err();
        assert!(err.contains(range) && err.contains(env!("CARGO_PKG_VERSION")), "{err}");
        assert!(!root.join("index.json").exists());
    }
}

#[test]
fn rejects_missing_dependency_and_rechecks_after_uninstall() {
    let root = temp_root("dependencies");
    let keys = test_pack("org.example.keys", "1.0.0", ">=1 <99", "preset", json!([]), "files/preset.json", VALID_PRESET);
    let dependent = test_pack("org.example.dependent", "1.0.0", ">=1 <99", "preset",
        json!([{"id":"org.example.keys","version":">=1 <2"}]), "files/preset.json", VALID_PRESET);
    let err = install_archive(&root, &dependent, "x", &HashSet::new()).unwrap_err();
    assert!(err.contains("org.example.keys"), "{err}");
    install_archive(&root, &keys, "x", &HashSet::new()).unwrap();
    install_archive(&root, &dependent, "x", &HashSet::new()).unwrap();
    assert_eq!(preset_payloads(&root).unwrap().len(), 2);
    uninstall(&root, "org.example.keys").unwrap();
    assert!(preset_payloads(&root).unwrap().is_empty());
    assert_eq!(list(&root).unwrap()["packs"][0]["blocked"], true);
    assert!(root.join("org.example.dependent/1.0.0").exists());
}

#[test]
fn lists_export_presets_with_the_same_envelope_as_edit_presets() {
    let root = temp_root("export-preset");
    let payload = br#"{"schemaVersion":1,"kind":"export","name":"Delivery",
      "recipe":{"format":"jpeg","bitDepth":8,"colorSpace":"sRGB","quality":92,"longEdge":0,
        "subfolder":"Delivery","existing":"skip",
        "naming":{"order":["originalName"],"tokens":["originalName"],"separator":"_"}}}"#;
    let zip = test_pack("org.example.delivery", "1.0.0", ">=1 <99", "preset", json!([]), "files/preset.json", payload);
    install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
    assert_eq!(preset_payloads(&root).unwrap()[0]["payload"]["kind"], "export");
}

#[test]
fn invalid_dimensions_report_readable_matrix_and_preview_sizes() {
    use super::pack_validate::validate_payload;

    for (field, shape) in [
        ("log_sensitivity", "81 × 3"),
        ("channel_density", "81 × 3"),
        ("density_curves", "log_exposure × 3"),
        ("density_curves_layers", "log_exposure × 3 × 3"),
    ] {
        let mut profile: Value = serde_json::from_slice(&valid_profile("test_stock")).unwrap();
        profile["data"][field] = json!([]);
        let bytes = serde_json::to_vec(&profile).unwrap();
        let error = validate_payload("profile", "files/test_stock.json", &bytes).unwrap_err();
        assert!(error.contains(field) && error.contains(shape), "{error}");
    }
    let error = validate_payload("border", "files/preview.png", &[]).unwrap_err();
    assert!(error.contains("1024 × 1024"), "{error}");
}

#[test]
fn rejects_malformed_optional_profile_data() {
    let root = temp_root("invalid-model");
    let mut profile: Value = serde_json::from_slice(&valid_profile("test_stock")).unwrap();
    profile["data"]["density_curves_model"]["sigmas"] = json!([[1]]);
    let zip = profile_zip("org.example.bad-model", "files/test_stock.json", &serde_json::to_vec(&profile).unwrap());
    let err = install_archive(&root, &zip, "x", &HashSet::new()).unwrap_err();
    assert!(err.contains("density_curves_model"), "{err}");
}

#[test]
fn lists_validated_watermark_templates() {
    let root = temp_root("watermark");
    let payload = br#"{"text":"Credit","position":"bottom-right","opacity":0.5,"size":0.03}"#;
    let zip = test_pack("org.example.credit", "1.0.0", ">=1 <99", "watermark-template", json!([]), "files/watermark.json", payload);
    install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
    let rows = active_json_payloads(&root, "watermark-template", "files/watermark.json").unwrap();
    assert_eq!(rows[0]["payload"]["text"], "Credit");
}

#[test]
fn roll_back_disable_and_ignore_without_deleting_pinned_versions() {
    let root = temp_root("version-controls");
    let id = "org.example.versioned";
    for version in ["1.0.0", "2.0.0"] {
        let zip = test_pack(id, version, ">=1 <99", "preset", json!([]), "files/preset.json", VALID_PRESET);
        install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
    }
    set_ignored(&root, id, "2.0.0", true).unwrap();
    set_active(&root, id, Some("1.0.0")).unwrap();
    let row = &list(&root).unwrap()["packs"][0];
    assert_eq!(row["active"], "1.0.0");
    assert_eq!(row["ignoredVersions"], json!(["2.0.0"]));
    assert_eq!(row["installed"][0]["version"], "2.0.0");
    let index = read_index(&root).unwrap();
    let packs = index["packs"].as_object().unwrap();
    assert!(installed_manifest_if_usable(&root, packs, id, "2.0.0").is_ok());

    set_active(&root, id, None).unwrap();
    let zip = test_pack(id, "3.0.0", ">=1 <99", "preset", json!([]), "files/preset.json", VALID_PRESET);
    install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
    let row = &list(&root).unwrap()["packs"][0];
    assert_eq!(row["active"], Value::Null);
    assert_eq!(row["disabled"], true);
    assert_eq!(row["installed"].as_array().unwrap().len(), 3);
    assert!(root.join(id).join("2.0.0").is_dir());
    assert!(preset_payloads(&root).unwrap().is_empty());

    set_active(&root, id, Some("2.0.0")).unwrap();
    assert_eq!(list(&root).unwrap()["packs"][0]["active"], "2.0.0");
    set_ignored(&root, id, "2.0.0", false).unwrap();
    assert_eq!(list(&root).unwrap()["packs"][0]["ignoredVersions"], json!([]));
}

#[test]
fn reinstall_same_pack_is_idempotent_but_different_bytes_conflict() {
    let root = temp_root("same-version");
    let zip = pack_zip(VALID_PRESET, None);
    install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
    install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
    let other = pack_zip(br#"{"schemaVersion":1,"kind":"edit","name":"Other","params":{}}"#, None);
    let err = install_archive(&root, &other, "x", &HashSet::new()).unwrap_err();
    assert!(err.contains("different bytes"), "{err}");
}

#[test]
fn range_grammar_is_strict_and_compares_the_app_numeric_core() {
    let app = Version::parse("2.4.0-beta.3").unwrap();
    for matched in ["2.4", ">=2.4 <3", ">=1 <2 || >=2.4 <3", "<=2.4"] {
        assert_eq!(version_matches(&app, matched), Ok(true), "{matched}");
    }
    for unmatched in ["=2.4.1", ">2.4", "<2.4", ">=3"] {
        assert_eq!(version_matches(&app, unmatched), Ok(false), "{unmatched}");
    }
    for invalid in [">=2.3 || ^3", ">= 2", "2.x", "2.4.0-rc.1", "2.4 || ", "2.4.0.1", "2..4"] {
        assert!(version_matches(&app, invalid).is_err(), "{invalid}");
    }
}

fn lut_zip(cube: &[u8], descriptor: &[u8]) -> Vec<u8> {
    versioned_lut("1.0.0", cube, descriptor)
}

pub(crate) fn versioned_lut(version: &str, cube: &[u8], descriptor: &[u8]) -> Vec<u8> {
    let files: [(&str, &[u8]); 2] = [("files/sample.cube", cube), ("files/lut.json", descriptor)];
    let manifest = json!({
        "schemaVersion": 1, "id": "org.example.lut", "name": "LUT fixture", "version": version,
        "kind": "lut", "app": ">=3 <5", "license": "CC0-1.0",
        "author": {"name": "Tests"}, "description": "Format-only LUT fixture.",
        "provenance": {"source": "fixture", "status": "estimated", "method": "fixture"},
        "files": files.iter().map(|(path, bytes)| json!({
            "path": path, "sha256": sha256_hex(bytes), "size": bytes.len(),
        })).collect::<Vec<_>>(),
    });
    let mut writer = zip::ZipWriter::new(Cursor::new(Vec::new()));
    let options = SimpleFileOptions::default().compression_method(zip::CompressionMethod::Stored);
    writer.start_file("manifest.json", options).unwrap();
    writer.write_all(&serde_json::to_vec(&manifest).unwrap()).unwrap();
    for (path, data) in files {
        writer.start_file(path, options).unwrap();
        writer.write_all(data).unwrap();
    }
    writer.finish().unwrap().into_inner()
}

const LUT_DESCRIPTOR: &[u8] = br#"{"schemaVersion":1,"kind":"lut","title":"Example","input":"srgb","output":"srgb","domainMin":[0,0,0],"domainMax":[1,1,1]}"#;

#[test]
fn rejects_lut_values_that_cannot_reach_the_float32_renderer() {
    let root = temp_root("lut-overflow");
    let cube = format!("LUT_3D_SIZE 17\n1e100 0 0\n{}", "0 0 0\n".repeat(17usize.pow(3) - 1));
    let err = install_archive(&root, &lut_zip(cube.as_bytes(), LUT_DESCRIPTOR), "x", &HashSet::new()).unwrap_err();
    assert!(err.contains("finite"), "{err}");
    assert!(!root.join("org.example.lut").exists());
}

fn lut_table(side: usize, first: &str) -> String {
    format!("LUT_3D_SIZE {side}\n{first}\n{}", "0 0 0\n".repeat(side.pow(3) - 1))
}

#[test]
fn rejects_lut_domain_mismatch_before_committing() {
    let root = temp_root("lut-domain");
    for prefix in ["DOMAIN_MIN 0 0 -1\n", "DOMAIN_MAX 1 1 1\nDOMAIN_MAX 1 1 1\n"] {
        let cube = format!("{prefix}{}", lut_table(17, "0 0 0"));
        assert!(install_archive(&root, &lut_zip(cube.as_bytes(), LUT_DESCRIPTOR), "x", &HashSet::new()).is_err());
    }
    let cube = lut_table(17, "0 0 0");
    for change in [json!({"input": "unknown"}), json!({"output": "unknown"}),
                   json!({"domainMin": [0.999999999, 0, 0]})] {
        let mut descriptor: Value = serde_json::from_slice(LUT_DESCRIPTOR).unwrap();
        descriptor.as_object_mut().unwrap().extend(change.as_object().unwrap().clone());
        let zip = lut_zip(cube.as_bytes(), &serde_json::to_vec(&descriptor).unwrap());
        assert!(install_archive(&root, &zip, "x", &HashSet::new()).is_err());
    }
    assert!(!root.join("org.example.lut").exists());
}

#[test]
fn lut_pin_resolves_only_retained_verified_versions() {
    let root = temp_root("lut-pins");
    let id = "org.example.lut";
    let resolve = |v| super::resolve_lut(&root, id, v);
    assert!(resolve("1.0.0").unwrap_err().contains("not installed"));
    for (version, size) in [("1.0.0", 17), ("2.0.0", 33), ("3.0.0", 65)] {
        let cube = lut_table(size, "-0.25 0 1.5");
        let zip = versioned_lut(version, cube.as_bytes(), LUT_DESCRIPTOR);
        install_repository_archive(&root, &zip, "https://example.invalid", &HashSet::new(),
            (id, version, "lut"), &InstallControl::default()).unwrap();
    }
    assert_eq!(read_index(&root).unwrap()["packs"][id]["active"], "3.0.0");
    for (version, size) in [("1.0.0", 17usize), ("2.0.0", 33), ("3.0.0", 65)] {
        let bytes = resolve(version).unwrap();
        let (header, rgb) = crate::framing::decode_one(&bytes).unwrap();
        assert_eq!(header["size"], size);
        assert_eq!(header["version"], version);
        assert_eq!(rgb.len(), 12 * size.pow(3));
    }
    set_active(&root, id, None).unwrap();
    assert!(resolve("1.0.0").unwrap_err().contains("disabled"));
    let pin = json!({"id":id, "version":"2.0.0", "strength":37});
    let request = json!({"process_version":2, "look_lut":pin});
    let bind = |method: &str, params: &mut Value, data: &[u8]| super::render_lut(&root, method, params, data);
    assert!(bind("render_view", &mut request.clone(), &[]).unwrap_err().contains("disabled"));
    let mut off = request.clone();
    off["look_lut"]["strength"] = json!(0);
    assert!(bind("render_view", &mut off, &[]).unwrap().is_empty());
    assert!(off.get("look_lut").is_none());
    set_active(&root, id, Some("3.0.0")).unwrap();
    let expected = resolve("2.0.0").unwrap();
    let (mut descriptor, rgb) = crate::framing::decode_one(&expected).unwrap();
    descriptor["strength"] = json!(37.0);
    for method in ["render_view", "render_proof", "export_frame"] {
        let mut params = request.clone();
        assert_eq!(bind(method, &mut params, &[]).unwrap(), rgb);
        assert_eq!(params["look_lut"], descriptor);
        assert!(bind(method, &mut request.clone(), &[1]).is_err());
        for invalid in [
            json!({"process_version":1, "look_lut":pin}),
            json!({"process_version":2, "format":"di", "look_lut":pin}),
            json!({"process_version":2, "look_lut":{"id":id,"version":"9.0.0","strength":50}}),
            json!({"process_version":2, "look_lut":{"id":id,"version":"2.0.0","strength":101}}),
            json!({"process_version":2, "look_lut":{"id":id,"version":"2.0.0","strength":50,"size":65}}),
        ] {
            assert!(bind(method, &mut invalid.clone(), &[]).is_err());
        }
    }
    assert!(bind("export_cineon", &mut request.clone(), &[]).is_err());
    uninstall_version(&root, id, "1.0.0").unwrap();
    assert!(resolve("1.0.0").unwrap_err().contains("not installed"));
    let local = lut_zip(lut_table(17, "0 0 0").as_bytes(), LUT_DESCRIPTOR);
    install_archive(&root, &local, "x", &HashSet::new()).unwrap();
    assert!(resolve("1.0.0").unwrap_err().contains("signed repository"));
}

#[test]
fn rejects_lut_with_incomplete_3d_table() {
    let root = temp_root("lut-incomplete");
    let zip = lut_zip(b"LUT_3D_SIZE 17\n0 0 0\n", LUT_DESCRIPTOR);
    let err = install_archive(&root, &zip, "x", &HashSet::new()).unwrap_err();
    assert!(err.contains("4913"), "{err}");
}

#[test]
fn installs_3d_lut_with_matching_size_and_descriptor() {
    let root = temp_root("lut-complete");
    let payload = format!("LUT_3D_SIZE 17\n{}", "0 0 0\n".repeat(17usize.pow(3)));
    let zip = lut_zip(payload.as_bytes(), LUT_DESCRIPTOR);
    let info = install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
    assert_eq!(info["kind"], "lut");
}

#[test]
fn cancelling_at_local_read_has_no_install_side_effects() {
    use crate::pack_install_job::{CancelStatus, ProgressStage, INSTALL_CANCELLED};
    use std::sync::Arc;
    let root = temp_root("read-cancellation");
    let path = root.join("sample.zip");
    fs::write(&path, pack_zip(VALID_PRESET, None)).unwrap();
    let job = Arc::new(InstallControl::default());
    let control = Arc::downgrade(&job);
    job.set_reporter(move |progress| {
        if progress.stage == ProgressStage::Reading && progress.completed == Some(0) {
            assert_eq!(control.upgrade().unwrap().cancel(), CancelStatus::Accepted);
        }
    });
    assert_eq!(hash_local_archive(&path.to_string_lossy(), &job).unwrap_err(), INSTALL_CANCELLED);
    assert!(!root.join(".staging").exists());
    assert!(!root.join("index.json").exists());
}

#[test]
fn cancelling_after_staged_write_leaves_previous_install_unchanged() {
    use crate::pack_install_job::{CancelStatus, ProgressStage, INSTALL_CANCELLED};
    use std::sync::Arc;
    let root = temp_root("stage-cancellation");
    let id = "org.example.cancel";
    let pack = |version| test_pack(id, version, ">=1 <99", "preset", json!([]), "files/preset.json", VALID_PRESET);
    install_archive(&root, &pack("1.0.0"), "x", &HashSet::new()).unwrap();
    let before = fs::read(root.join("index.json")).unwrap();
    let job = Arc::new(InstallControl::default());
    let control = Arc::downgrade(&job);
    job.set_reporter(move |progress| {
        if progress.stage == ProgressStage::Staging && progress.completed == Some(1) {
            assert_eq!(control.upgrade().unwrap().cancel(), CancelStatus::Accepted);
        }
    });
    let failure = install_archive_as(&root, &pack("2.0.0"), json!({}), &HashSet::new(), None, &job).unwrap_err();
    assert_eq!(failure, INSTALL_CANCELLED);
    assert_eq!(fs::read(root.join("index.json")).unwrap(), before);
    assert!(root.join(id).join("1.0.0/files/preset.json").exists());
    assert!(!root.join(id).join("2.0.0").exists());
    assert_eq!(fs::read_dir(root.join(".staging")).unwrap().count(), 0);
    // OS-owned lock is released on drop, so a subsequent lock succeeds immediately.
    assert!(acquire_lock(&root).is_ok());
}

#[test]
fn cancellation_at_commit_is_too_late_and_does_not_falsely_cancel_success() {
    use crate::pack_install_job::{CancelStatus, ProgressStage};
    use std::sync::Arc;
    let root = temp_root("late-cancellation");
    let zip = pack_zip(VALID_PRESET, None);
    let job = Arc::new(InstallControl::default());
    let control = Arc::downgrade(&job);
    job.set_reporter(move |progress| {
        if progress.stage == ProgressStage::Committing {
            assert!(!progress.cancellable);
            assert_eq!(control.upgrade().unwrap().cancel(), CancelStatus::TooLate);
        }
    });
    let installed = install_archive_as(&root, &zip, json!({}), &HashSet::new(), None, &job).unwrap();
    assert_eq!(list(&root).unwrap()["packs"][0]["active"], installed["version"]);
}

#[test]
fn failed_index_write_rolls_back_new_payload_without_touching_active_version() {
    use crate::pack_install_job::ProgressStage;
    let root = temp_root("commit-failure");
    let id = "org.example.install-recovery";
    let pack = |version| test_pack(id, version, ">=1 <99", "preset", json!([]), "files/preset.json", VALID_PRESET);
    install_archive(&root, &pack("1.0.0"), "x", &HashSet::new()).unwrap();
    let before = fs::read(root.join("index.json")).unwrap();
    let job = InstallControl::default();
    let fake_failure = root.join(".index.json.tmp");
    job.set_reporter(move |progress| {
        if progress.stage == ProgressStage::Committing {
            fs::create_dir(&fake_failure).unwrap();
        }
    });
    assert!(install_archive_as(&root, &pack("2.0.0"), json!({}), &HashSet::new(), None, &job).is_err());
    assert_eq!(fs::read(root.join("index.json")).unwrap(), before);
    assert!(root.join(id).join("1.0.0").exists());
    assert!(!root.join(id).join("2.0.0").exists());
    assert_eq!(fs::read_dir(root.join(".staging")).unwrap().count(), 0);
}

#[test]
fn installs_a_valid_pack_and_lists_it() {
    let root = temp_root("ok");
    let zip = pack_zip(VALID_PRESET, None);
    let record = install_archive(&root, &zip, "C:/tmp/pack.zip", &HashSet::new()).unwrap();
    assert_eq!(record["id"], "org.example.test-pack");
    assert!(root.join("org.example.test-pack/1.0.0/files/preset.json").exists());
    let listed = list(&root).unwrap();
    assert_eq!(listed["packs"].as_array().unwrap().len(), 1);
    assert_eq!(listed["packs"][0]["name"], "Test pack");
}

#[test]
fn refuses_a_bad_hash() {
    let root = temp_root("hash");
    let zip = pack_zip(VALID_PRESET, Some("0".repeat(64)));
    assert!(install_archive(&root, &zip, "x", &HashSet::new()).is_err());
    assert!(!root.join("org.example.test-pack/1.0.0").exists());
}

#[test]
fn lists_a_style_from_a_border_pack() {
    let root = temp_root("borders");
    let payload = r#"{"id":"pack-paper","name":{"en":"Pack paper","zh":"包相纸"},"group":"classic","base":[240,230,220],"accent":[230,220,210],"ink":[70,60,50],"pattern":"solid","frequency":0,"duty":0}"#.as_bytes();
    let zip = border_zip("org.example.papers", payload);
    install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
    let borders = border_payloads(&root).unwrap();
    assert_eq!(borders.len(), 1);
    assert_eq!(borders[0]["style"]["id"], "pack-paper");
    assert_eq!(borders[0]["pack"]["id"], "org.example.papers");
}

#[test]
fn lists_edit_presets_from_a_preset_pack() {
    let root = temp_root("presets");
    let payload = br#"{"schemaVersion":1,"kind":"edit","name":"Warm negative","params":{"filmStock":"portra"},"adjustments":{}}"#;
    let zip = preset_zip("org.example.looks", payload);
    install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
    let presets = preset_payloads(&root).unwrap();
    assert_eq!(presets.len(), 1);
    assert_eq!(presets[0]["payload"]["name"], "Warm negative");
    assert_eq!(presets[0]["pack"]["id"], "org.example.looks");
}

#[test]
fn lists_the_stock_a_profile_pack_provides() {
    let root = temp_root("stocks");
    let zip = profile_zip("org.example.portra", "files/portra_pack.json", &valid_profile("portra_pack"));
    install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
    let listed = list(&root).unwrap();
    let stocks = listed["packs"][0]["stocks"].as_array().unwrap();
    assert_eq!(stocks.len(), 1);
    assert_eq!(stocks[0]["id"], "portra_pack");
    assert_eq!(stocks[0]["pack"]["id"], "org.example.portra");
}

#[test]
fn clipboard_checks_stock_and_stage_in_the_exact_installed_version() {
    let root = temp_root("clipboard-pins");
    let id = "org.example.portra";
    let zip = profile_zip(id, "files/portra_pack.json", &valid_profile("portra_pack"));
    install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
    let refs = [super::PackRefInput { id: id.into(), version: "1.0.0".into() }];
    let resolve = |stock: &str, stage: &str| {
        let want = super::RequiredStock { stock: stock.into(), stage: stage.into() };
        super::matching_profile_roots(&root, &refs, Some(&want)).unwrap()
    };
    let unrestricted = super::profile_roots(&root, &refs).unwrap();
    assert_eq!(unrestricted.len(), 1);
    assert_eq!(resolve("portra_pack", "filming"), unrestricted);
    assert!(resolve("portra_pack", "printing").is_empty());
    assert!(resolve("missing", "filming").is_empty());
}

#[test]
fn refuses_a_profile_that_shadows_a_builtin() {
    let root = temp_root("builtin");
    let mut builtins = HashSet::new();
    builtins.insert("portra".to_string());
    let zip = profile_zip("org.example.portra", "files/portra.json", b"{}");
    let error = install_archive(&root, &zip, "x", &builtins).unwrap_err();
    assert!(error.contains("built in"), "{error}");
    assert!(!root.join("org.example.portra/1.0.0").exists());
}

#[test]
fn refuses_a_second_pack_claiming_the_same_profile() {
    let root = temp_root("dupe");
    let first = profile_zip("org.example.one", "files/shared.json", &valid_profile("shared"));
    install_archive(&root, &first, "x", &HashSet::new()).unwrap();
    let second = profile_zip("org.example.two", "files/shared.json", b"{}");
    let error = install_archive(&root, &second, "x", &HashSet::new()).unwrap_err();
    assert!(error.contains("already provided"), "{error}");
}

#[test]
fn install_initializes_root_and_reports_lock_failures_distinctly() {
    let parent = temp_root("first-install-root");
    let root = parent.join("Packs");
    let zip = pack_zip(VALID_PRESET, None);
    install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
    let _lock = acquire_lock(&root).unwrap();
    let busy = install_archive(&root, &zip, "x", &HashSet::new()).unwrap_err();
    assert!(busy.contains("another pack operation"), "{busy}");

    let not_a_directory = parent.join("file");
    fs::write(&not_a_directory, b"not a directory").unwrap();
    let error = install_archive(&not_a_directory.join("Packs"), &zip, "x", &HashSet::new()).unwrap_err();
    assert!(error.contains("Packs") && !error.contains("another pack operation"), "{error}");
}

#[test]
fn uninstalling_active_version_preserves_exact_pins_and_never_selects_a_replacement() {
    let root = temp_root("remove-version");
    let id = "org.example.remove-version";
    let dependent = "org.example.dependent";
    let pack = |version| test_pack(id, version, ">=1 <99", "preset", json!([]), "files/preset.json", VALID_PRESET);
    let needs_pack = test_pack(dependent, "1.0.0", ">=1 <99", "preset", json!([{ "id": id }]), "files/preset.json", VALID_PRESET);
    for version in ["1.0.0", "2.0.0", "3.0.0"] {
        install_archive(&root, &pack(version), "x", &HashSet::new()).unwrap();
    }
    install_archive(&root, &needs_pack, "x", &HashSet::new()).unwrap();
    assert_eq!(uninstall_impact(&root, id, Some("3.0.0")).unwrap(), vec![dependent.to_string()]);
    assert!(uninstall_impact(&root, id, Some("2.0.0")).unwrap().is_empty());

    fs::create_dir(root.join(".index.json.tmp")).unwrap();
    assert!(uninstall_version(&root, id, "3.0.0").is_err());
    assert!(root.join(id).join("3.0.0").is_dir());
    assert_eq!(read_index(&root).unwrap()["packs"][id]["active"], "3.0.0");
    fs::remove_dir(root.join(".index.json.tmp")).unwrap();
    uninstall_version(&root, id, "3.0.0").unwrap();
    let index = read_index(&root).unwrap();
    let packs = index["packs"].as_object().unwrap();
    assert!(packs[id]["active"].is_null());
    assert!(!root.join(id).join("3.0.0").exists());
    assert!(installed_manifest_if_usable(&root, packs, id, "1.0.0").is_ok());
    assert!(installed_manifest_if_usable(&root, packs, id, "2.0.0").is_ok());
    assert!(installed_manifest_if_usable(&root, packs, id, "3.0.0").is_err());
    assert!(installed_manifest_if_usable(&root, packs, dependent, "1.0.0").is_err());

    install_archive(&root, &pack("4.0.0"), "x", &HashSet::new()).unwrap();
    assert!(read_index(&root).unwrap()["packs"][id]["active"].is_null());
    set_active(&root, id, Some("2.0.0")).unwrap();
    let index = read_index(&root).unwrap();
    assert!(installed_manifest_if_usable(&root, index["packs"].as_object().unwrap(), dependent, "1.0.0").is_ok());
}

#[test]
fn reinstall_recovers_an_unindexed_directory_left_by_uninstall_cleanup() {
    let root = temp_root("reinstall-orphan");
    let id = "org.example.orphan";
    let pack = |version| test_pack(id, version, ">=1 <99", "preset", json!([]), "files/preset.json", VALID_PRESET);
    for version in ["1.0.0", "2.0.0"] {
        install_archive(&root, &pack(version), "x", &HashSet::new()).unwrap();
    }
    // Model a committed uninstall whose directory cleanup did not run.
    let mut index = read_index(&root).unwrap();
    assert!(!remove_from_index(&mut index, id, Some("2.0.0")).unwrap());
    write_index(&root, &index).unwrap();
    let old_file = root.join(id).join("2.0.0/files/preset.json");
    fs::write(&old_file, b"leftover bytes").unwrap();

    install_archive(&root, &pack("2.0.0"), "x", &HashSet::new()).unwrap();
    assert_eq!(fs::read(old_file).unwrap(), VALID_PRESET);
    assert!(root.join(id).join("1.0.0/files/preset.json").is_file());
    assert!(read_index(&root).unwrap()["packs"][id]["active"].is_null());
    assert_eq!(fs::read_dir(root.join(".staging")).unwrap().count(), 0);
}

#[test]
fn uninstall_keeps_the_index_when_the_directory_cannot_be_detached() {
    let root = temp_root("remove-blocked");
    let id = "org.example.test-pack";
    install_archive(&root, &pack_zip(VALID_PRESET, None), "x", &HashSet::new()).unwrap();
    let before = read_index(&root).unwrap();
    fs::rename(root.join(id), root.join("held")).unwrap();
    fs::write(root.join(id), b"unexpected file").unwrap();
    assert!(uninstall(&root, id).is_err());
    assert_eq!(read_index(&root).unwrap(), before);
    fs::remove_file(root.join(id)).unwrap();
    fs::rename(root.join("held"), root.join(id)).unwrap();
    uninstall(&root, id).unwrap();
    assert!(!root.join(id).exists());
}

#[test]
#[cfg(windows)]
fn uninstall_rolls_back_a_sharing_violation_and_retries_after_unlock() {
    use std::os::windows::fs::OpenOptionsExt;
    let root = temp_root("remove-locked");
    let id = "org.example.test-pack";
    install_archive(&root, &pack_zip(VALID_PRESET, None), "x", &HashSet::new()).unwrap();
    let before = read_index(&root).unwrap();
    // Open the directory without FILE_SHARE_DELETE, as a real Windows lock.
    const FILE_FLAG_BACKUP_SEMANTICS: u32 = 0x0200_0000;
    let held = fs::OpenOptions::new().read(true).share_mode(3)
        .custom_flags(FILE_FLAG_BACKUP_SEMANTICS).open(root.join(id)).unwrap();
    assert!(uninstall(&root, id).unwrap_err().contains("retry"));
    assert_eq!(read_index(&root).unwrap(), before);
    assert!(root.join(id).join("1.0.0/manifest.json").is_file());
    drop(held);
    uninstall(&root, id).unwrap();
    assert!(!root.join(id).exists());
}

#[test]
fn uninstall_removes_the_pack_and_the_index_entry() {
    let root = temp_root("remove");
    let zip = pack_zip(VALID_PRESET, None);
    install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
    uninstall(&root, "org.example.test-pack").unwrap();
    assert!(!root.join("org.example.test-pack").exists());
    assert!(list(&root).unwrap()["packs"].as_array().unwrap().is_empty());
}

fn model_zip(id: &str, onnx_name: &str, onnx_bytes: &[u8], descriptor: &[u8]) -> Vec<u8> {
    let onnx_path = format!("files/{onnx_name}");
    let mut files: Vec<(&str, &[u8])> = vec![(&onnx_path, onnx_bytes), ("files/model.json", descriptor)];
    files.extend_from_slice(&[]);
    model_zip_with_files(id, &files)
}

fn model_zip_with_files(id: &str, files: &[(&str, &[u8])]) -> Vec<u8> {
    let manifest = json!({
        "schemaVersion": 1, "id": id, "name": "ISNet FP16", "version": "1.0.0",
        "kind": "model", "app": ">=3 <5", "license": "Apache-2.0",
        "author": {"name": "Tests"}, "description": "Subject segmentation model pack.",
        "provenance": {"source": "fixture", "status": "measured", "method": "fp16"},
        "files": files.iter().map(|(path, bytes)| json!({
            "path": path, "sha256": sha256_hex(bytes), "size": bytes.len(),
        })).collect::<Vec<_>>(),
    });
    let mut writer = zip::ZipWriter::new(Cursor::new(Vec::new()));
    let options = SimpleFileOptions::default().compression_method(zip::CompressionMethod::Stored);
    writer.start_file("manifest.json", options).unwrap();
    writer.write_all(&serde_json::to_vec(&manifest).unwrap()).unwrap();
    for (path, data) in files {
        writer.start_file(path, options).unwrap();
        writer.write_all(data).unwrap();
    }
    writer.finish().unwrap().into_inner()
}

#[test]
fn subject_packs_switch_exclusively_and_upgrade_without_reenabling_a_disabled_model() {
    let root = temp_root("subject-preference");
    let current = "app.clearroll.model.birefnet-lite";
    let legacy = "app.spektralab.model.isnet-general-use";
    let install = |id, name| {
        let desc = serde_json::json!({"task":"subject-segmentation","file":name,"precision":"fp16"});
        let zip = model_zip(id, name, &[0x42; 2048], desc.to_string().as_bytes());
        install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
    };
    let check = |selected: Option<&str>| {
        let result = list(&root).unwrap();
        let models = result["packs"].as_array().unwrap();
        assert_eq!(models.len(), 2);
        for model in models {
            let enabled = model["id"].as_str() == selected;
            assert_eq!(model["active"].is_string(), enabled);
            assert_eq!(model["disabled"], !enabled);
        }
        let active = active_segmentation_model_path(&root);
        assert_eq!(active.is_some(), selected.is_some());
        if let Some(id) = selected { assert!(active.unwrap().starts_with(root.join(id))); }
    };
    install(legacy, "isnet.onnx");
    install(current, "birefnet.onnx");
    check(Some(current));
    assert!(set_active(&root, legacy, Some("9.0.0")).is_err());
    check(Some(current));
    let blocked = root.join(".index.json.tmp");
    fs::create_dir(&blocked).unwrap();
    assert!(set_active(&root, legacy, Some("1.0.0")).is_err());
    fs::remove_dir(&blocked).unwrap();
    check(Some(current));
    set_active(&root, legacy, Some("1.0.0")).unwrap();
    check(Some(legacy));
    set_active(&root, current, Some("1.0.0")).unwrap();
    check(Some(current));
    set_active(&root, current, None).unwrap();
    check(None);

    // Older registries could mark both active. Read consistently even while
    // the startup migration is waiting for the registry lock.
    let mut old = read_index(&root).unwrap();
    for id in [current, legacy] {
        old["packs"][id]["active"] = json!("1.0.0");
        old["packs"][id]["disabled"] = json!(false);
    }
    write_index(&root, &old).unwrap();
    {
        let _lock = acquire_lock(&root).unwrap();
        super::retry_deferred_cleanup(&root);
        let saved: Value = serde_json::from_slice(&fs::read(root.join("index.json")).unwrap()).unwrap();
        assert_eq!(saved, old);
        check(Some(current));
    }
    super::retry_deferred_cleanup(&root);
    let saved: Value = serde_json::from_slice(&fs::read(root.join("index.json")).unwrap()).unwrap();
    assert_eq!(saved["packs"][legacy]["disabled"], true);
    assert!(saved["packs"][legacy]["active"].is_null());
    assert_eq!(saved["packs"][current]["active"], "1.0.0");
    set_active(&root, legacy, Some("1.0.0")).unwrap();
    super::retry_deferred_cleanup(&root);
    check(Some(legacy));
    uninstall(&root, legacy).unwrap();
    assert!(active_segmentation_model_path(&root).is_none());
}

#[test]
fn model_pack_installs_resolves_active_path_and_rejects_lfs_or_bad_task() {
    let root = temp_root("model-pack");
    let desc = br#"{"task":"subject-segmentation","file":"isnet-general-use-fp16.onnx","precision":"fp16"}"#;
    let payload = vec![0x42u8; 2048];
    let zip = model_zip("app.spektralab.model.isnet", "isnet-general-use-fp16.onnx", &payload, desc);
    let info = install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
    assert_eq!(info["kind"], "model");
    let active = active_segmentation_model_path(&root).expect("model pack path");
    assert!(active.ends_with("isnet-general-use-fp16.onnx") && active.is_file());

    set_active(&root, "app.spektralab.model.isnet", None).unwrap();
    assert!(active_segmentation_model_path(&root).is_none());
    set_active(&root, "app.spektralab.model.isnet", Some("1.0.0")).unwrap();
    assert!(active_segmentation_model_path(&root).is_some());

    let mut lfs = b"version https://git-lfs.github.com/spec/v1\n".to_vec();
    lfs.resize(2048, b'0');
    let bad_lfs = model_zip("app.spektralab.model.lfs", "isnet-general-use-fp16.onnx", &lfs, desc);
    assert!(install_archive(&root, &bad_lfs, "x", &HashSet::new()).unwrap_err().contains("LFS"));

    let bad_task = br#"{"task":"upscale","file":"isnet-general-use-fp16.onnx"}"#;
    let bad_zip = model_zip("app.spektralab.model.task", "isnet-general-use-fp16.onnx", &payload, bad_task);
    assert!(install_archive(&root, &bad_zip, "x", &HashSet::new()).unwrap_err().contains("subject-segmentation"));
}

#[test]
fn model_pack_allows_whitelisted_runtime_dlls_and_rejects_unlisted_or_stub_dlls() {
    let root = temp_root("model-pack-dlls");
    let desc = br#"{"task":"subject-segmentation","file":"isnet-general-use-fp16.onnx","precision":"fp16"}"#;
    let onnx_payload = vec![0x42u8; 2048];
    let mut pe_stub = b"MZ\x90\x00".to_vec();
    pe_stub.resize(2048, 0u8);

    let with_runtime = model_zip_with_files(
        "app.spektralab.model.with-rt",
        &[
            ("files/model.json", desc),
            ("files/isnet-general-use-fp16.onnx", &onnx_payload),
            ("files/onnxruntime.dll", &pe_stub),
            ("files/DirectML.dll", &pe_stub),
        ],
    );
    let info = install_archive(&root, &with_runtime, "x", &HashSet::new()).unwrap();
    assert_eq!(info["kind"], "model");
    let active = active_segmentation_model_path(&root).expect("model pack path");
    assert!(active.parent().unwrap().join("onnxruntime.dll").is_file());
    assert!(active.parent().unwrap().join("DirectML.dll").is_file());

    let unlisted = model_zip_with_files(
        "app.spektralab.model.bad-dll",
        &[
            ("files/model.json", desc),
            ("files/isnet-general-use-fp16.onnx", &onnx_payload),
            ("files/evil.dll", &pe_stub),
        ],
    );
    assert!(install_archive(&root, &unlisted, "x", &HashSet::new()).unwrap_err().contains("payload"));

    let stub_dll = model_zip_with_files(
        "app.spektralab.model.stub-dll",
        &[
            ("files/model.json", desc),
            ("files/isnet-general-use-fp16.onnx", &onnx_payload),
            ("files/onnxruntime.dll", &onnx_payload),
        ],
    );
    assert!(install_archive(&root, &stub_dll, "x", &HashSet::new()).unwrap_err().contains("valid native executable/library"));
}

#[test]
fn model_packs_support_multiple_tasks_and_smart_backends() {
    let root = temp_root("model-pack-multi");
    let seg_desc = br#"{"task":"subject-segmentation","file":"isnet-general-use-fp16.onnx","precision":"fp16"}"#;
    let fast_desc = br#"{"task":"inpaint-fast","file":"big-lama-fp16.onnx","precision":"fp16","inputSize":512}"#;
    let smart_desc = br#"{"task":"inpaint-smart","backend":"sd-worker","file":"powerpaint-q4.gguf","precision":"q4"}"#;
    let payload = vec![0x42u8; 2048];

    install_archive(&root, &model_zip("app.clearroll.model.isnet", "isnet-general-use-fp16.onnx", &payload, seg_desc), "x", &HashSet::new()).unwrap();
    install_archive(&root, &model_zip("app.clearroll.model.lama", "big-lama-fp16.onnx", &payload, fast_desc), "x", &HashSet::new()).unwrap();
    install_archive(&root, &model_zip("app.clearroll.model.smart", "powerpaint-q4.gguf", &payload, smart_desc), "x", &HashSet::new()).unwrap();

    let models = active_ai_models(&root);
    assert_eq!(models.len(), 3);
    let listed = list(&root).unwrap();
    let packs_arr = listed["packs"].as_array().unwrap();
    let lama_entry = packs_arr.iter().find(|p| p["id"] == "app.clearroll.model.lama").unwrap();
    assert_eq!(lama_entry["modelTask"], "inpaint-fast");
    assert_eq!(lama_entry["modelBackend"], "onnx");
    assert_eq!(models[0].task, "subject-segmentation");
    assert_eq!(models[0].backend, "onnx");
    assert_eq!(models[1].task, "inpaint-fast");
    assert_eq!(models[1].backend, "onnx");
    assert_eq!(models[2].task, "inpaint-smart");
    assert_eq!(models[2].backend, "sd-worker");

    set_active(&root, "app.clearroll.model.lama", None).unwrap();
    let after_disable = active_ai_models(&root);
    assert_eq!(after_disable.len(), 2);
    assert!(after_disable.iter().all(|m| m.task != "inpaint-fast"));
    assert!(active_segmentation_model_path(&root).is_some());

    // Reject mismatched file extension / backend combos.
    let bad_ext = br#"{"task":"inpaint-fast","backend":"onnx","file":"model.gguf"}"#;
    let bad_ext_zip = model_zip("app.clearroll.model.badext", "model.gguf", &payload, bad_ext);
    assert!(install_archive(&root, &bad_ext_zip, "x", &HashSet::new()).unwrap_err().contains(".onnx"));

    let bad_seg_backend = br#"{"task":"subject-segmentation","backend":"sd-worker","file":"model.gguf"}"#;
    let bad_seg_zip = model_zip("app.clearroll.model.badseg", "model.gguf", &payload, bad_seg_backend);
    assert!(install_archive(&root, &bad_seg_zip, "x", &HashSet::new()).unwrap_err().contains("onnx"));
}

#[test]
fn smart_inpaint_pack_accepts_the_named_linux_vulkan_libraries() {
    let root = temp_root("smart-pack-linux");
    let mut elf = b"\x7fELF".to_vec();
    elf.resize(2048, 0);
    let weight = vec![0x42u8; 2048];
    let desc = br#"{"task":"inpaint-smart","backend":"sd-worker","file":"model.gguf","precision":"q8"}"#;
    let zip = model_zip_with_files(
        "app.clearroll.model.smart-linux",
        &[
            ("files/model.json", desc),
            ("files/model.gguf", &weight),
            ("files/libstable-diffusion.so", &elf),
            ("files/libggml.so", &elf),
            ("files/libggml-base.so", &elf),
            ("files/libggml-vulkan.so", &elf),
            ("files/libggml-cpu-x64.so", &elf),
        ],
    );
    install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
    let active = active_ai_models(&root);
    assert_eq!(active.len(), 1);
    assert!(active[0].cli_path.is_none());
}

#[test]
fn smart_inpaint_pack_accepts_allowlisted_cli_and_ggml_dll_and_rejects_unlisted_exe() {
    let root = temp_root("smart-pack");
    let mut pe_stub = b"MZ\x90\x00".to_vec();
    pe_stub.resize(2048, 0u8);
    let weight = vec![0x42u8; 2048];
    let desc = br#"{"task":"inpaint-smart","backend":"sd-worker","file":"powerpaint-q4.gguf","precision":"q4","cli":"sd-cli.exe"}"#;

    let ok_zip = model_zip_with_files(
        "app.clearroll.model.smart-cli",
        &[
            ("files/model.json", desc.as_slice()),
            ("files/powerpaint-q4.gguf", weight.as_slice()),
            ("files/sd-cli.exe", pe_stub.as_slice()),
            ("files/stable-diffusion.dll", pe_stub.as_slice()),
            ("files/ggml.dll", pe_stub.as_slice()),
            ("files/ggml-base.dll", pe_stub.as_slice()),
            ("files/ggml-vulkan.dll", pe_stub.as_slice()),
            ("files/ggml-cpu-x64.dll", pe_stub.as_slice()),
            ("files/libwebp.dll", pe_stub.as_slice()),
            ("files/libwebpdemux.dll", pe_stub.as_slice()),
            ("files/libwebpmux.dll", pe_stub.as_slice()),
            ("files/libsharpyuv.dll", pe_stub.as_slice()),
            ("files/webm.dll", pe_stub.as_slice()),
        ],
    );
    let zip_path = root.join("smart-cli.zip");
    fs::write(&zip_path, &ok_zip).unwrap();
    let (sz, sha) = hash_local_archive(&zip_path.to_string_lossy(), &InstallControl::default()).unwrap();
    install_archive_file(&root, &zip_path, sz, &sha, "x", &HashSet::new(), &InstallControl::default()).unwrap();
    let active = active_ai_models(&root);
    assert_eq!(active.len(), 1);
    assert!(active[0].cli_path.as_ref().is_some_and(|p| p.ends_with("sd-cli.exe")));

    // Reject unlisted .exe names.
    let bad_zip = model_zip_with_files(
        "app.clearroll.model.badcli",
        &[
            ("files/model.json", desc.as_slice()),
            ("files/powerpaint-q4.gguf", weight.as_slice()),
            ("files/evil.exe", pe_stub.as_slice()),
        ],
    );
    assert!(install_archive(&root, &bad_zip, "x", &HashSet::new()).is_err());
}

#[test]
fn segmentation_pack_supports_birefnet_preprocess_metadata_and_rejects_invalid_norm() {
    let root = temp_root("birefnet-meta");
    let payload = vec![0x42u8; 2048];
    let ok_desc = br#"{"task":"subject-segmentation","file":"birefnet-lite-fp16.onnx","precision":"fp16","inputSize":1024,"mean":[0.485,0.456,0.406],"std":[0.229,0.224,0.225],"activation":"sigmoid"}"#;
    let ok_zip = model_zip("app.clearroll.model.birefnet-lite", "birefnet-lite-fp16.onnx", &payload, ok_desc);
    install_archive(&root, &ok_zip, "x", &HashSet::new()).unwrap();
    let active = active_ai_models(&root);
    assert_eq!(active.len(), 1);
    assert_eq!(active[0].input_size, Some(1024));
    assert_eq!(active[0].mean, Some([0.485, 0.456, 0.406]));
    assert_eq!(active[0].std, Some([0.229, 0.224, 0.225]));
    assert_eq!(active[0].activation.as_deref(), Some("sigmoid"));

    let bad_std = br#"{"task":"subject-segmentation","file":"birefnet.onnx","std":[0.229,0.0,0.225]}"#;
    let bad_std_zip = model_zip("app.clearroll.model.badstd", "birefnet.onnx", &payload, bad_std);
    assert!(install_archive(&root, &bad_std_zip, "x", &HashSet::new()).unwrap_err().contains("std"));

    let bad_act = br#"{"task":"subject-segmentation","file":"birefnet.onnx","activation":"softmax"}"#;
    let bad_act_zip = model_zip("app.clearroll.model.badact", "birefnet.onnx", &payload, bad_act);
    assert!(install_archive(&root, &bad_act_zip, "x", &HashSet::new()).unwrap_err().contains("activation"));
}

#[test]
fn orphan_lock_staging_and_index_tmp_recover_automatically_and_missing_cli_is_rejected() {
    let root = temp_root("crash-recovery");
    fs::create_dir_all(root.join(".staging/crashed-install")).unwrap();
    fs::write(root.join(".staging/crashed-install/partial.bin"), b"garbage").unwrap();
    // Simulate unowned crash-leftover `.lock` and `.index.json.tmp` files.
    fs::write(root.join(".lock"), b"").unwrap();
    fs::write(root.join(".index.json.tmp"), b"truncated").unwrap();

    let zip = pack_zip(VALID_PRESET, None);
    install_archive(&root, &zip, "x", &HashSet::new()).unwrap();
    assert!(!root.join(".staging/crashed-install").exists(), "stale .staging subdir should be swept under OS lock");

    // Model pack referencing a missing optional `cli` must fail validation at staging.
    let payload = vec![0x42u8; 2048];
    let missing_cli = br#"{"task":"inpaint-smart","backend":"sd-worker","file":"model.gguf","cli":"sd-cli.exe"}"#;
    let bad_zip = model_zip("app.clearroll.model.missingcli", "model.gguf", &payload, missing_cli);
    assert!(install_archive(&root, &bad_zip, "x", &HashSet::new()).unwrap_err().contains("missing cli"));
}

#[test]
fn portrait_only_accepts_the_pinned_pair_and_never_routes_to_the_host() {
    use super::portrait::{ID, read};
    let root = temp_root("portrait");
    let desc = br#"{"task":"portrait","file":"yunet.onnx","landmarker":"face_landmarker.task","backend":"web"}"#;
    let fake = &[0x42; 2048];
    for id in [ID, "org.example.other"] {
        for files in [
            vec![("files/model.json", desc.as_slice()), ("files/yunet.onnx", fake.as_slice())],
            vec![("files/model.json", desc.as_slice()), ("files/yunet.onnx", fake), ("files/face_landmarker.task", fake)],
        ] {
            assert!(install_archive(&root, &model_zip_with_files(id, &files), "x", &HashSet::new()).is_err());
        }
    }
    assert!(read(&root, "active").is_err());
    assert!(active_ai_models(&root).is_empty());
}

#[test]
#[ignore = "requires the release portrait ZIP in CLEARROLL_TEST_PORTRAIT_ZIP"]
fn portrait_release_archive_roundtrip() {
    use super::portrait::{ID, read};
    let root = temp_root("portrait-zip");
    let zip = fs::read(std::env::var_os("CLEARROLL_TEST_PORTRAIT_ZIP").unwrap()).unwrap();
    install_archive(&root, &zip, "portrait.zip", &HashSet::new()).unwrap();
    assert!(read(&root, "active").is_ok());
    assert_eq!(read(&root, "detector").unwrap().len(), 232589);
    assert_eq!(read(&root, "landmarker").unwrap().len(), 3758596);
    assert!(read(&root, "../model.json").is_err());
    assert!(active_ai_models(&root).is_empty());
    set_active(&root, ID, None).unwrap();
    assert!(read(&root, "active").is_err());
    assert!(read(&root, "landmarker").is_err());
    set_active(&root, ID, Some("1.0.0")).unwrap();
    fs::write(root.join(ID).join("1.0.0/files/yunet.onnx"), vec![0u8; 232589]).unwrap();
    assert!(read(&root, "detector").is_err());
}
