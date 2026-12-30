use super::{
    Failure, ToolOutput, develop, export_effects, metadata, photo, render, save::PhotoTask, wire,
};
use crate::{agent_files, files};
use chrono::{DateTime, Local, NaiveDate, NaiveDateTime};
use serde_json::{Value, json};
use std::{
    fs,
    path::{Path, PathBuf},
    time::Duration,
};

pub(super) fn run(
    task: &PhotoTask<'_>,
    raw: &Value,
    edit: &Value,
    args: &Value,
) -> Result<ToolOutput, Failure> {
    let recipes = metadata::decode_recipes(&agent_files::saved_recipes(task.root));
    let selected = if let Some(name) = args["recipe"].as_str() {
        recipes.iter().find(|recipe| recipe["name"] == name)
    } else {
        recipes.first()
    };
    let recipe = selected.ok_or_else(|| Failure::refused("No export recipe with that name"))?;
    let di = recipe["format"] == "di";
    let exr = recipe["format"] == "exr";
    if di && edit["noFilm"] == true {
        return Err(Failure::failed(
            "Enable film simulation before exporting a Digital Intermediate.",
        ));
    }

    let prepared = task.prepare(raw, edit)?;
    let hello = task.host.hello();
    let params = prepared.params;
    let mut development = prepared.request;
    if di {
        // Cineon exports the film negative, including during the preflight.
        development
            .as_object_mut()
            .unwrap()
            .shift_remove("look_lut");
    }
    let mut request = development.clone();
    let pair = request["pair"].clone();
    let pair_paths: Vec<PathBuf> = ["left", "right"]
        .into_iter()
        .filter_map(|side| pair[side]["path"].as_str().map(PathBuf::from))
        .collect();
    let primary = if pair.is_null() {
        &task.info["metadata"]
    } else {
        &task.info["pair_info"]["left"]["metadata"]
    };
    let catalog = metadata::stock_catalog(task.root)?;
    let stock_name = |key: &str| -> &str {
        let id = params[key].as_str().unwrap_or_default();
        render::stock(&catalog, &params[key], &Value::Null)["name"]
            .as_str()
            .unwrap_or(id)
    };
    let date_taken = if !pair.is_null() {
        primary["datetime_original"]
            .as_str()
            .or(task.info["pair_info"]["right"]["metadata"]["datetime_original"].as_str())
    } else {
        // For the old agent the active photograph has no separate dateTaken;
        // captureExportFrames only uses metadata dates for unselected files.
        None
    };
    let (dir, stem) = target(task.path, recipe, args, &params, &stock_name, date_taken)?;
    let instant = if exr {
        None
    } else {
        export_effects::instant(
            recipe,
            raw,
            &params["filmStock"],
            stock_name("filmStock"),
            primary,
        )?
    };
    let watermark = &recipe["watermark"];
    if !di
        && !exr
        && watermark["text"]
            .as_str()
            .is_some_and(|text| !text.is_empty())
    {
        if watermark["font"]
            .as_str()
            .is_some_and(|font| font != "sans")
        {
            return Err(Failure::failed(
                "This engine cannot use the selected watermark font. Update the engine or use Sans.",
            ));
        }
        request["watermark"] = watermark.clone();
    }
    if let Some(instant) = instant {
        request["instant_frame"] = instant;
    }
    let (format, ext) = match recipe["format"].as_str() {
        Some("jpeg") => ("jpeg", "jpg"),
        Some("webp") => ("webp", "webp"),
        Some("avif") => ("avif", "avif"),
        Some("jxl") => ("jxl", "jxl"),
        Some("exr") => ("exr", "exr"),
        Some("png") => (
            if recipe["bitDepth"] == 16 {
                "png16"
            } else {
                "png"
            },
            "png",
        ),
        _ => (
            if recipe["bitDepth"] == 8 {
                "tiff8"
            } else {
                "tiff16"
            },
            "tif",
        ),
    };
    if !pair_paths.is_empty() && !includes(&hello["methods"], "open_pair") {
        return Err(Failure::failed(
            "This engine cannot export half-frame pairs. Update the engine.",
        ));
    }
    if recipe["format"] == "tiff" || di {
        let compression = recipe["tiffCompression"].as_str().unwrap_or("none");
        let embeds = recipe["format"] == "tiff" && recipe["embedsPreview"] == true;
        if (compression != "none" && !includes(&hello["tiff_options"], compression))
            || (embeds && !includes(&hello["tiff_options"], "preview-page"))
        {
            return Err(Failure::failed(
                "This engine does not support the selected TIFF compression or preview page. Update the engine.",
            ));
        }
        request["tiff_compression"] = json!(compression);
        if !di {
            request["embed_preview"] = json!(embeds);
        }
    }
    if di
        && (!includes(&hello["methods"], "export_cineon")
            || !wire::capability(&hello, "digital_intermediate"))
    {
        return Err(Failure::failed(
            "This engine cannot export Cineon Digital Intermediate files.",
        ));
    }
    if !di && !includes(&hello["methods"], "export_frame") {
        return Err(Failure::failed(
            "This engine does not support complete frame export (export_frame). Update the engine before exporting.",
        ));
    }
    if format == "png16" && !includes(&hello["output_formats"], "png16") {
        return Err(Failure::failed(
            "This engine does not support 16-bit PNG. Update the engine or select 8 bit.",
        ));
    }
    let label = match format {
        "webp" => Some("WebP"),
        "avif" => Some("AVIF"),
        "jxl" => Some("JPEG XL"),
        "exr" => Some("OpenEXR"),
        _ => None,
    };
    if let Some(label) = label {
        if !includes(&hello["output_formats"], format) {
            return Err(Failure::failed(format!(
                "This engine does not support {label}. Update the engine or choose another export format.",
            )));
        }
    }
    if raw["placementNeedsFit"] == true && request["no_film"] != true {
        let right = params["placementIsRight"] == true;
        let settings = if pair.is_null() && right {
            &params["sceneLatitudeOther"]
        } else {
            &params["sceneLatitude"]
        };
        let mut placement = develop::latitude_request(settings);
        if !pair.is_null() {
            placement["region"] = develop::pair_region(&pair, right);
            if right {
                request["scene_placement_side"] = json!("right");
            }
        }
        request["scene_placement"] = placement;
    }
    request["format"] = json!(format);
    request["color_space"] = recipe["colorSpace"].clone();
    request["long_edge"] = if di {
        json!(0)
    } else {
        recipe["longEdge"].clone()
    };
    if format == "jpeg" {
        request["quality"] = recipe["quality"].clone();
    }
    let method = if di { "export_cineon" } else { "export_frame" };
    render::with_session(task.host, &development, |session| {
        task.host.request(
            "render_view",
            render::view(development.clone(), session, 64),
        )?;
        request["session"] = json!(session);
        let sources = std::iter::once(task.path.to_path_buf())
            .chain(pair_paths)
            .collect::<Vec<_>>();
        write_export(request, method, &dir, &stem, ext, &sources, recipe, |params| {
            task.host.request_with_timeout(method, params, Duration::from_secs(1800))
        })
    })
}

#[allow(clippy::too_many_arguments)]
fn write_export(
    mut request: Value,
    method: &str,
    dir: &Path,
    stem: &str,
    ext: &str,
    sources: &[PathBuf],
    recipe: &Value,
    mut send: impl FnMut(Value) -> Result<(Value, crate::frame_transport::FramePayload), Failure>,
) -> Result<ToolOutput, Failure> {
    fs::create_dir_all(dir).map_err(|err| Failure::failed(err.to_string()))?;
    let first = dir.join(format!("{stem}.{ext}"));
    let policy = recipe["existing"].as_str().unwrap_or("addSuffix");
    let mut conflicts = 0;
    let mut number = 1;
    while number < 10000 {
        let path = if number == 1 {
            first.clone()
        } else {
            dir.join(format!("{stem}-{number}.{ext}"))
        };
        // Decide on replacement before the source guard. A file that appears
        // later must never turn a no-replace request into an overwrite.
        let exists = path.exists();
        match files::target_conflicts_source(&path, sources) {
            Ok(true) => {
                return Err(Failure::refused("The source photograph cannot be overwritten.")
                    .with_details(export_not_written_error(
                        "The source photograph cannot be overwritten.",
                    )));
            }
            Err(error) => {
                let message = format!("Cannot verify export target safety: {error}");
                return Err(Failure::refused(message.clone())
                    .with_details(export_not_written_error(&message)));
            }
            Ok(false) => {}
        }
        if exists && policy == "skip" {
            break;
        }
        if exists && policy != "overwrite" {
            number += 1;
            continue;
        }
        let overwrite = exists && policy == "overwrite";
        request["path"] = json!(path);
        request["overwrite"] = json!(overwrite);
        match send(request.clone()) {
            Ok((reply, payload)) => {
                let read_back = read_export_receipt(&reply, payload.len(), &path)?;
                return Ok(json!({
                    "files": [reply["path"]],
                    "write": {"state": "saved"},
                    "outcome": {
                        "kind": "written", "path": reply["path"], "width": reply["width"],
                        "contentSha256": reply["content_sha256"],
                        "height": reply["height"], "carriesEdits": method != "export_cineon",
                    },
                    "export": {
                        "state": "written",
                        "path": reply["path"],
                        "width": reply["width"],
                        "height": reply["height"],
                        "readBack": read_back.clone(),
                    },
                    "readBack": {
                        "export": read_back,
                        "registration": {"state": "pending"},
                    },
                })
                .into());
            }
            Err(err) if policy == "skip" && destination_exists(&err) => break,
            Err(err) if policy == "addSuffix" && conflicts < 8 && destination_exists(&err) => {
                conflicts += 1;
                number += 1;
            }
            Err(err) => {
                return Err(classify_export_failure(err, &path));
            }
        }
    }
    Ok(json!({
        "files": [],
        "write": {"state": "not_written"},
        "outcome": {"kind": "skipped", "path": first},
        "export": {"state": "skipped", "path": first},
        "readBack": {
            "export": {"state": "skipped", "path": first},
            "registration": {"state": "not_applicable"},
        },
    })
    .into())
}

// The native host contract includes the file size after the atomic write.
// Missing or inconsistent metadata leaves delivery unknown. Never retry or
// register the file, or inspect a different path from a receipt.
fn read_export_receipt(reply: &Value, payload_len: usize, path: &Path) -> Result<Value, Failure> {
    let unknown = |message: &str| {
        Failure::failed(message).with_details(export_unknown(message, Some(path)))
    };
    if payload_len != 0 {
        return Err(unknown("export_frame unexpectedly returned image data."));
    }
    if !reply["path"].is_string()
        || ["width", "height"]
            .iter()
            .any(|key| reply[key].as_u64().unwrap_or(0) == 0)
    {
        return Err(unknown("The engine returned invalid export dimensions."));
    }
    // A safe integral byte count matches the Node/desktop receipt contract,
    // including a JSON number spelled as an integral floating-point value.
    let bytes = reply["bytes"]
        .as_f64()
        .filter(|&n| n > 0.0 && n <= 9_007_199_254_740_991.0 && n.fract() == 0.0)
        .ok_or_else(|| unknown("The engine returned an invalid export file size."))? as u64;
    let written_path = reply["path"].as_str().unwrap_or_default();
    let requested = files::standardized(path);
    let returned = files::standardized(Path::new(written_path));
    let same_target = requested == returned
        || (cfg!(windows)
            && requested
                .to_string_lossy()
                .eq_ignore_ascii_case(&returned.to_string_lossy()));
    if !same_target {
        return Err(unknown(
            "Exported file path does not match the requested target",
        ));
    }
    match fs::metadata(path) {
        Ok(meta) if meta.is_file() && meta.len() == bytes => Ok(json!({
            "state": "verified",
            "exists": true,
            "size": meta.len(),
        })),
        Ok(meta) if meta.is_file() && meta.len() > 0 => Err(unknown(
            "Exported file size does not match the engine receipt.",
        )),
        _ => Err(unknown("Exported file is missing or empty")),
    }
}

fn export_unknown(error: &str, path: Option<&Path>) -> Value {
    let mut export = json!({"state": "unknown", "error": error});
    let mut read_back = json!({"state": "unknown"});
    if let Some(path) = path {
        let path = path.to_string_lossy().into_owned();
        export["path"] = json!(path);
        read_back["path"] = json!(path);
    }
    json!({
        "write": {"state": "unknown"},
        "export": export,
        "registration": {"state": "not_applicable"},
        "readBack": {
            "export": read_back,
            "registration": {"state": "not_applicable"},
        },
    })
}

fn export_not_written_error(error: &str) -> Value {
    json!({
        "write": {"state": "not_written"},
        "export": {"state": "not_written", "error": error},
        "registration": {"state": "not_applicable"},
    })
}

fn classify_export_failure(err: Failure, path: &Path) -> Failure {
    let unknown = err
        .code
        .as_deref()
        .map_or(true, |code| {
            matches!(
                code,
                "host_exited" | "timeout" | "not_running" | "internal"
            )
        })
        || (err.code.as_deref() == Some("io_error") && err.message.contains("cannot stat written"));
    if unknown {
        return Failure::failed(err.message)
            .with_details(export_unknown("Export result is unknown.", Some(path)));
    }
    let message = err.message.clone();
    let mut failure = if err.refused || err.code.as_deref() == Some("bad_request") {
        Failure::refused(message.clone())
    } else {
        Failure::failed(message.clone())
    };
    failure.details = Some(Box::new(export_not_written_error(&message)));
    failure
}

fn destination_exists(error: &Failure) -> bool {
    error.code.as_deref() == Some("destination_exists")
        || (error.code.as_deref() == Some("io_error")
            && error.message.starts_with("destination exists: "))
}

fn includes(array: &Value, value: &str) -> bool {
    array
        .as_array()
        .is_some_and(|list| list.iter().any(|item| item == value))
}

fn stock_token(name: &str) -> String {
    let name = ["Kodak", "Fujifilm", "Fuji"]
        .iter()
        .find_map(|maker| {
            name.strip_prefix(maker)
                .filter(|rest| rest.starts_with(char::is_whitespace))
        })
        .map_or(name, |rest| {
            let rest = rest.trim_start();
            rest.strip_prefix("Professional")
                .filter(|v| v.starts_with(char::is_whitespace))
                .map_or(rest, str::trim_start)
        });
    name.split_whitespace().collect::<Vec<_>>().join("_")
}

fn date_stamp(date: Option<&str>) -> String {
    let local = date
        .and_then(|date| {
            DateTime::parse_from_rfc3339(date)
                .ok()
                .map(|date| date.with_timezone(&Local).date_naive())
                .or_else(|| {
                    NaiveDateTime::parse_from_str(date, "%Y-%m-%dT%H:%M:%S%.f")
                        .ok()
                        .map(|date| date.date())
                })
                .or_else(|| {
                    NaiveDate::parse_from_str(date, "%Y-%m-%d")
                        .ok()
                        .and_then(|date| date.and_hms_opt(0, 0, 0))
                        .map(|date| date.and_utc().with_timezone(&Local).date_naive())
                })
        })
        .unwrap_or_else(|| Local::now().date_naive());
    local.format("%Y-%m-%d").to_string()
}

fn target<'a>(
    source: &Path,
    r: &Value,
    args: &Value,
    params: &Value,
    stock_name: &impl Fn(&str) -> &'a str,
    date_taken: Option<&str>,
) -> Result<(PathBuf, String), Failure> {
    let filename = source.file_name().unwrap_or_default().to_string_lossy();
    let original = filename
        .rsplit_once('.')
        .filter(|(_, ext)| !ext.is_empty())
        .map_or(filename.as_ref(), |(base, _)| base);
    let naming = &r["naming"];
    let tokens = naming["tokens"].as_array().unwrap();
    let parts = naming["order"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|value| tokens.contains(value))
        .filter_map(|value| match value.as_str()? {
            "originalName" => Some(original.to_owned()),
            "filmStock" => Some(stock_token(stock_name("filmStock"))),
            "printStock" if params["scanFilm"] == true => Some("Scan".into()),
            "printStock" => Some(stock_token(stock_name("printStock"))),
            "date" => Some(date_stamp(date_taken)),
            _ => None,
        })
        .filter(|part| !part.is_empty())
        .collect::<Vec<_>>();
    let name = parts.join(naming["separator"].as_str().unwrap_or("_"));
    let stem = if name.is_empty() { original } else { &name }.replace(['/', '\\', ':'], "-");
    let dir = if let Some(folder) = args["folder"].as_str() {
        photo::absolute(folder)?
    } else {
        let dir = if r["folder"]["kind"] == "fixed" {
            let value = r["folder"]["path"]
                .as_str()
                .ok_or_else(|| Failure::failed("Invalid export folder"))?;
            photo::absolute(value)?
        } else {
            source.parent().unwrap_or(Path::new(".")).to_path_buf()
        };
        let subfolder = r["subfolder"].as_str().unwrap_or_default().trim();
        dir.join(subfolder.trim_start_matches(['/', '\\']))
    };
    Ok((dir, stem))
}

#[cfg(test)]
mod tests {
    use super::*;
    use sha2::{Digest, Sha256};

    fn fixture_digest(bytes: &[u8]) -> String {
        Sha256::digest(bytes).iter().map(|b| format!("{b:02x}")).collect()
    }

    #[test]
    fn receipt_requires_positive_integral_file_size_and_reports_requested_path() {
        let temp = tempfile::tempdir().unwrap();
        let target = temp.path().join("export.jpg");
        fs::write(&target, b"photo").unwrap();
        let base = json!({"path": target, "width": 3, "height": 2});
        // An existing, nonempty target may belong to a prior export.
        for invalid in [
            None,
            Some(Value::Null),
            Some(json!(0)),
            Some(json!(-1)),
            Some(json!(1.5)),
            Some(json!("5")),
            Some(json!(9_007_199_254_740_992_u64)),
        ] {
            let mut reply = base.clone();
            if let Some(value) = invalid {
                reply["bytes"] = value;
            }
            let error = read_export_receipt(&reply, 0, &target).unwrap_err();
            let details = error.details.as_deref().unwrap();
            assert_eq!(details["write"]["state"], "unknown");
            assert_eq!(details["export"]["path"], json!(target));
            assert_eq!(details["registration"]["state"], "not_applicable");
        }
        let mut valid = base;
        valid["bytes"] = json!(5);
        assert_eq!(
            read_export_receipt(&valid, 0, &target).unwrap()["size"],
            5
        );
        valid["bytes"] = json!(5.0);
        assert_eq!(
            read_export_receipt(&valid, 0, &target).unwrap()["state"],
            "verified"
        );
        assert!(read_export_receipt(&valid, 4, &target).is_err());
        valid["path"] = json!(temp.path().join("wrong.jpg"));
        let error = read_export_receipt(&valid, 0, &target).unwrap_err();
        assert_eq!(
            error.details.as_deref().unwrap()["export"]["path"],
            json!(target)
        );
        valid["path"] = json!(target);
        fs::write(&target, b"").unwrap();
        assert!(read_export_receipt(&valid, 0, &target).is_err());
    }

    #[test]
    fn uncertain_size_does_not_confirm_register_or_retry_either_export_method() {
        for method in ["export_frame", "export_cineon"] {
            for bytes in [None, Some(4), Some(6)] {
                let tmp = tempfile::tempdir().unwrap();
                let dir = tmp.path();
                let target = dir.join("frame.tif");
                let mut attempts = 0;
                let result = write_export(
                    json!({}), method, dir, "frame", "tif", &[],
                    &json!({"existing": "addSuffix"}), |params| {
                        attempts += 1;
                        assert_eq!(params["path"], json!(target));
                        let contents = b"photo";
                        fs::write(&target, contents).unwrap();
                        let mut reply = json!({
                            "path": target, "width": 3, "height": 2,
                            "content_sha256": fixture_digest(contents),
                        });
                        if let Some(n) = bytes {
                            reply["bytes"] = json!(n);
                        }
                        Ok((reply, Vec::new().into()))
                    },
                );
                let Err(failure) = result else {
                    panic!("{method} accepted {bytes:?} bytes for a five-byte file");
                };
                let details = failure.details.unwrap();
                assert_eq!(details["write"]["state"], "unknown");
                assert_eq!(details["export"]["path"], json!(target));
                assert_eq!(details["readBack"]["export"]["state"], "unknown");
                assert_eq!(details["registration"]["state"], "not_applicable");
                assert_eq!(attempts, 1);
                assert_eq!(fs::read(&target).unwrap(), b"photo");
            }
        }
    }

    #[test]
    fn existing_overwrite_is_allowed_but_a_lost_reply_is_never_retried() {
        let tmp = tempfile::tempdir().unwrap();
        let dir = tmp.path();
        let source = dir.join("frame.arw");
        fs::write(&source, b"source").unwrap();
        let first = dir.join("frame.tif");
        fs::write(&first, b"previous export").unwrap();
        for (policy, expected) in [("overwrite", first), ("addSuffix", dir.join("frame-2.tif"))] {
            let mut attempts = 0;
            let error = write_export(
                json!({}), "export_cineon", dir, "frame", "tif", std::slice::from_ref(&source),
                &json!({"existing": policy}), |params| {
                    attempts += 1;
                    assert_eq!(params["overwrite"], policy == "overwrite");
                    Err(Failure {
                        code: Some("timeout".into()),
                        ..Failure::failed("lost reply")
                    })
                },
            ).err().expect("lost receipt");
            assert_eq!(attempts, 1);
            let details = error.details.unwrap();
            assert_eq!(details["write"]["state"], "unknown");
            assert_eq!(details["export"]["path"], json!(expected));
        }
    }

    #[test]
    fn late_arrival_is_never_upgraded_to_overwrite() {
        for code in ["destination_exists", "io_error"] {
            for policy in ["overwrite", "skip", "addSuffix"] {
                let tmp = tempfile::tempdir().unwrap();
                let dir = tmp.path();
                let source = dir.join("frame.arw");
                fs::write(&source, b"source").unwrap();
                let first = dir.join("frame.tif");
                let second = dir.join("frame-2.tif");
                let mut attempts = Vec::new();
                let result = write_export(
                    json!({}), "export_frame", dir, "frame", "tif", &[source],
                    &json!({"existing": policy}), |params| {
                        let path = PathBuf::from(params["path"].as_str().unwrap());
                        attempts.push(path.clone());
                        assert_eq!(params["overwrite"], false, "{policy} / {code}");
                        if attempts.len() == 1 {
                            fs::write(&first, b"other export").unwrap();
                            return Err(Failure {
                                code: Some(code.into()),
                                ..Failure::failed("destination exists: frame.tif")
                            });
                        }
                        assert_eq!(path, second);
                        let contents = b"our export";
                        fs::write(&path, contents).unwrap();
                        Ok((json!({
                            "path": path, "width": 2, "height": 3, "bytes": contents.len(),
                            "content_sha256": fixture_digest(contents),
                        }), Vec::new().into()))
                    },
                );
                assert_eq!(fs::read(&first).unwrap(), b"other export");
                if policy == "addSuffix" {
                    assert_eq!(attempts, [first, second.clone()]);
                    let body = result.unwrap().body;
                    assert_eq!(body["files"], json!([second]));
                    assert_eq!(body["outcome"]["contentSha256"], fixture_digest(b"our export"));
                    assert_eq!(body["readBack"]["export"]["size"], b"our export".len());
                } else {
                    assert_eq!(attempts, [first]);
                    assert!(!second.exists());
                    if policy == "skip" {
                        let body = result.unwrap().body;
                        assert_eq!(body["write"]["state"], "not_written");
                        assert_eq!(body["export"]["state"], "skipped");
                    } else {
                        let error = result.err().expect("late destination must stop the export");
                        let details = error.details.unwrap();
                        assert_eq!(details["write"]["state"], "not_written");
                        assert_eq!(details["export"]["state"], "not_written");
                        assert_eq!(details["registration"]["state"], "not_applicable");
                    }
                }
            }
        }
    }

    #[test]
    fn suffix_retry_still_protects_the_other_half_of_a_pair() {
        let tmp = tempfile::tempdir().unwrap();
        let dir = tmp.path();
        let sources = [dir.join("frame.spektrapair"), dir.join("left.arw"), dir.join("frame-2.tif")];
        for source in &sources {
            fs::write(source, b"original").unwrap();
        }
        let mut attempts = 0;
        let error = write_export(
            json!({}), "export_frame", dir, "frame", "tif", &sources,
            &json!({"existing": "addSuffix"}), |params| {
                attempts += 1;
                assert_eq!(params["path"], json!(dir.join("frame.tif")));
                Err(Failure {
                    code: Some("destination_exists".into()),
                    ..Failure::failed("destination already taken")
                })
            },
        ).err().expect("the next name belongs to a source");
        assert_eq!(attempts, 1);
        assert!(error.refused);
        assert_eq!(error.details.unwrap()["write"]["state"], "not_written");
        assert_eq!(fs::read(&sources[2]).unwrap(), b"original");
    }

    #[test]
    fn pre_write_bad_request_is_refused_not_written_while_transport_is_unknown() {
        let path = Path::new("C:/out/frame.jpg");
        let bad = Failure {
            code: Some("bad_request".into()),
            ..Failure::refused("rejected LUT")
        };
        let failure = classify_export_failure(bad, path);
        assert!(failure.refused);
        assert_eq!(failure.exit_code(), 2);
        assert_eq!(failure.details.as_deref().unwrap()["export"]["state"], "not_written");
        assert_eq!(failure.details.as_deref().unwrap()["registration"]["state"], "not_applicable");

        let crashed = Failure {
            code: Some("host_exited".into()),
            ..Failure::failed("host exited")
        };
        let failure = classify_export_failure(crashed, path);
        assert!(!failure.refused);
        assert_eq!(failure.exit_code(), 1);
        assert_eq!(failure.details.as_deref().unwrap()["export"]["state"], "unknown");
        assert_eq!(
            failure.details.as_deref().unwrap()["export"]["path"],
            "C:/out/frame.jpg"
        );
    }
}
