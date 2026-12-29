//! Headless Rust CLI and MCP over stdio.

mod creative;
pub(crate) mod binding;
mod curve;
mod develop;
mod edit_patch;
mod export;
mod export_effects;
mod frame;
mod local_recipe;
mod metadata;
mod photo;
mod pixels;
mod protocol;
mod recipe;
mod render;
mod retouch;
mod save;
mod wire;

use crate::agent_files;
use serde_json::{Value, json};
use std::{io, path::Path, sync::LazyLock};

static CONTRACT: LazyLock<Value> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../../agent/native-contract.json"))
        .expect("generated agent contract")
});

const TOOLS: [&str; 14] = [
    "get_schema",
    "list_stocks",
    "list_recipes",
    "describe_image",
    "get_edit",
    "preview_image",
    "analyze_image",
    "compare_preview",
    "edit_image",
    "reset_edit",
    "process_image",
    "measure_latitude",
    "place_scene",
    "export_image",
];

#[derive(Debug)]
struct Failure {
    refused: bool,
    message: String,
    code: Option<String>,
    details: Option<Box<Value>>,
}

impl Failure {
    fn refused(message: impl Into<String>) -> Self {
        Self {
            refused: true,
            message: message.into(),
            code: None,
            details: None,
        }
    }

    fn failed(message: impl Into<String>) -> Self {
        Self {
            refused: false,
            message: message.into(),
            code: None,
            details: None,
        }
    }

    fn exit_code(&self) -> i32 {
        if self.refused { 2 } else { 1 }
    }

    fn tool_text(&self) -> String {
        let prefix = if self.refused { "Refused" } else { "Failed" };
        format!("{prefix}: {}", self.message)
    }

    fn with_details(mut self, details: Value) -> Self {
        self.details = Some(Box::new(details));
        self
    }
}

fn tool_descriptors() -> impl Iterator<Item = &'static Value> {
    CONTRACT["tools"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|tool| {
            tool["name"]
                .as_str()
                .is_some_and(|name| TOOLS.contains(&name))
        })
        .chain(creative::TOOLS.iter())
}

fn validate_args(tool: &Value, args: &Value) -> Result<(), Failure> {
    let args = args
        .as_object()
        .ok_or_else(|| Failure::refused("Arguments must be an object."))?;
    let schema = &tool["inputSchema"];
    for required in schema["required"].as_array().unwrap() {
        let key = required.as_str().unwrap();
        if !args.contains_key(key) {
            return Err(Failure::refused(format!(
                "{} needs {key}.",
                tool["name"].as_str().unwrap()
            )));
        }
    }
    for (key, value) in args {
        let property = &schema["properties"][key];
        let kind = property["type"]
            .as_str()
            .ok_or_else(|| Failure::refused(format!("Unknown argument: {key}")))?;
        let number = value.as_f64();
        let valid = match kind {
            "object" => value.is_object(),
            "boolean" => value.is_boolean(),
            "string" => value.is_string(),
            "integer" => number.is_some_and(|n| n.fract() == 0.0),
            "number" => number.is_some(),
            _ => false,
        };
        if !valid {
            return Err(Failure::refused(format!("Invalid {key}: expected {kind}.")));
        }
        if let Some(n) = number
            && (property["minimum"].as_f64().is_some_and(|min| n < min)
                || property["maximum"].as_f64().is_some_and(|max| n > max))
        {
            return Err(Failure::refused(format!("Invalid range for {key}.")));
        }
        if value
            .as_str()
            .is_some_and(|value| value.is_empty() || value.contains('\0'))
        {
            return Err(Failure::refused(format!("Invalid {key}.")));
        }
    }
    Ok(())
}

struct Workspace<'a> {
    root: &'a Path,
    photo: Option<photo::PhotoHost>,
    next_local_id: u64,
    pending_previews: std::collections::HashMap<String, PendingPreview>,
    consumed_tokens: std::collections::HashSet<String>,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum PendingStatus {
    Active,
    Consumed,
    Blocked,
}

struct PendingPreview {
    token: String,
    status: PendingStatus,
}

impl PendingPreview {
    fn deliver<T>(
        &mut self,
        output: ToolOutput,
        deliver: impl FnOnce(ToolOutput) -> Result<T, Failure>,
    ) -> Result<T, Failure> {
        let token = output.body["token"]
            .as_str()
            .ok_or_else(|| Failure::failed("Missing compare token"))?
            .to_owned();
        let response = deliver(output)?;
        self.token = token;
        self.status = PendingStatus::Active;
        Ok(response)
    }
}

struct ToolOutput {
    body: Value,
    preview: Option<render::Preview>,
    extra_previews: Vec<(String, render::Preview)>,
}

impl From<Value> for ToolOutput {
    fn from(body: Value) -> Self {
        Self {
            body,
            preview: None,
            extra_previews: Vec::new(),
        }
    }
}

fn preview_key(path: &Path) -> String {
    let value = crate::files::standardized(path).to_string_lossy().into_owned();
    if cfg!(windows) { value.to_lowercase() } else { value }
}

fn explicit_token(args: &Value) -> Result<Option<String>, Failure> {
    let preview_token = args["previewToken"].as_str().filter(|v| !v.is_empty());
    let token = args["token"].as_str().filter(|v| !v.is_empty());
    if let (Some(left), Some(right)) = (preview_token, token)
        && left != right
    {
        return Err(Failure::refused(
            "previewToken and token must refer to the same compare preview.",
        ));
    }
    Ok(preview_token.or(token).map(str::to_owned))
}

fn candidate_norm(
    patch: &Value,
    edit: &Value,
    raw: &Value,
    leaves: &[String],
) -> Value {
    json!({
        "patch": patch,
        "edit": edit,
        "packs": raw.get("packs").cloned().unwrap_or(Value::Null),
        "retouch": raw.get("retouch").cloned().unwrap_or(Value::Null),
        "leaves": leaves,
        "processVersion": raw.get("processVersion").cloned().unwrap_or(json!(1)),
    })
}

fn write_not_written() -> Value {
    json!({
        "write": {
            "state": "not_written",
            "sidecar": {"state": "not_written"},
            "journal": {"state": "not_written"},
            "preview": {"state": "not_written"},
        }
    })
}

fn export_not_written() -> Value {
    json!({
        "write": {"state": "not_written"},
        "export": {"state": "not_written"},
        "registration": {"state": "not_applicable"},
    })
}

fn write_state(result: &Result<ToolOutput, Failure>) -> Option<String> {
    let value: &Value = match result {
        Ok(output) => &output.body,
        Err(error) => error.details.as_deref()?,
    };
    value["write"]["state"].as_str().map(str::to_owned)
}

impl<'a> Workspace<'a> {
    fn new(root: &'a Path) -> Self {
        Self {
            root,
            photo: None,
            next_local_id: 1,
            pending_previews: std::collections::HashMap::new(),
            consumed_tokens: std::collections::HashSet::new(),
        }
    }

    fn call<T>(
        &mut self,
        name: &str,
        args: &Value,
        deliver: impl FnOnce(ToolOutput) -> Result<T, Failure>,
    ) -> Result<T, Failure> {
        // Invalidate the previous implicit binding even if validation or lease acquisition fails.
        let compare_key = if name == "compare_preview" {
            args["path"]
                .as_str()
                .map(photo::absolute)
                .transpose()?
                .as_deref()
                .map(preview_key)
        } else {
            None
        };
        if let Some(key) = &compare_key {
            self.pending_previews.insert(
                key.clone(),
                PendingPreview {
                    token: String::new(),
                    status: PendingStatus::Blocked,
                },
            );
        }
        let result = self.call_inner(name, args);
        let write_tool = matches!(
            name,
            "edit_image"
                | "reset_edit"
                | "process_image"
                | "place_scene"
                | "save_photo_version"
                | "export_image"
        );
        match result {
            Err(mut error) if write_tool && error.details.is_none() => {
                error.details = Some(Box::new(if name == "export_image" {
                    export_not_written()
                } else {
                    write_not_written()
                }));
                Err(error)
            }
            Err(error) => Err(error),
            Ok(output) => match compare_key {
                Some(key) => self.pending_previews
                    .get_mut(&key)
                    .ok_or_else(|| Failure::failed("Missing pending comparison"))?
                    .deliver(output, deliver),
                None => deliver(output),
            },
        }
    }

    fn call_inner(&mut self, name: &str, args: &Value) -> Result<ToolOutput, Failure> {
        let tool = tool_descriptors()
            .find(|tool| tool["name"] == name)
            .ok_or_else(|| Failure::refused(format!("Unknown tool: {name}")))?;
        if !creative::known(name) {
            validate_args(tool, args)?;
        }
        if !agent_files::enabled(self.root) {
            return Err(Failure::refused(
                "Command line and agent access is off. Enable Settings > Agents.",
            ));
        }
        if name.starts_with("live_") {
            return live_call(self.root, name, args)
                .map(ToolOutput::from)
                .map_err(Failure::refused);
        }
        let _lease = agent_files::acquire(self.root).map_err(Failure::refused)?;
        if creative::known(name) {
            return creative::call(self, name, args).map(ToolOutput::from);
        }
        let preferences =
            agent_files::rendering_preferences(self.root).map_err(Failure::refused)?;
        if tool["inputSchema"]["properties"].get("path").is_some() {
            let path = photo::absolute_photo(args["path"].as_str().unwrap())?;
            let raw = photo::load_sidecar(self.root, &path)?;
            let edit = recipe::editable(&raw, &mut self.next_local_id);
            let compare_base = if name == "compare_preview" {
                Some(
                    binding::compute_base(self.root, &path, &raw, &edit, &preferences)
                        .map_err(Failure::refused)?,
                )
            } else {
                None
            };
            if self.photo.is_none() {
                self.photo = Some(photo::PhotoHost::start(self.root)?);
            }
            let host = self.photo.as_ref().unwrap();
            let probed = host.probe(&path);
            if host.stopped() {
                self.photo = None;
            }
            let info = probed?;
            return match name {
                "get_edit" => Ok(edit.into()),
                "describe_image" => Ok(photo::describe(&raw, &edit, &path, info).into()),
                "edit_image" | "reset_edit" | "process_image" | "measure_latitude"
                | "place_scene" | "export_image" => {
                    let key = preview_key(&path);
                    let host = self.photo.as_ref().unwrap();
                    let guard = if name == "edit_image" {
                        if let Some(token) = explicit_token(args)? {
                            if self.consumed_tokens.contains(&token) {
                                return Err(Failure::refused(
                                    "Compare preview token was already used. Run compare_preview again.",
                                )
                                .with_details(write_not_written()));
                            }
                            Some(token)
                        } else if let Some(pending) = self.pending_previews.get(&key) {
                            match pending.status {
                                PendingStatus::Active => Some(pending.token.clone()),
                                PendingStatus::Consumed => {
                                    return Err(Failure::refused(
                                        "Compare preview was already applied. Run compare_preview again before editing.",
                                    )
                                    .with_details(write_not_written()));
                                }
                                PendingStatus::Blocked => {
                                    return Err(Failure::refused(
                                        "Compare preview did not complete. Run compare_preview again before editing.",
                                    )
                                    .with_details(write_not_written()));
                                }
                            }
                        } else {
                            None
                        }
                    } else {
                        None
                    };
                    let task = save::PhotoTask {
                        root: self.root,
                        path: &path,
                        info: &info,
                        host,
                        preferences: &preferences,
                    };
                    let result = match name {
                        "edit_image" | "reset_edit" => {
                            save::apply(&task, &raw, &edit, name, args, guard.as_deref())
                        }
                        "process_image" => develop::process(&task, raw, edit, args),
                        "export_image" => {
                            export::run(&task, &raw, &edit, args).map(|mut result| {
                                if result.body["export"]["state"] == "written" {
                                    let registration = match creative::track(
                                        task.root,
                                        task.path,
                                        &raw,
                                        &edit,
                                        &result.body["outcome"],
                                    ) {
                                        Ok(value) => value,
                                        Err(err) => json!({
                                            "state": "failed",
                                            "error": err,
                                            "readBack": {"state": "failed", "error": err},
                                        }),
                                    };
                                    result.body["readBack"]["registration"] =
                                        registration.get("readBack").cloned().unwrap_or_else(
                                            || json!({"state": registration["state"].clone()}),
                                        );
                                    if let Some(fields) = result.body["outcome"].as_object_mut() {
                                        fields.remove("contentSha256");
                                    }
                                    // Unlinked exports retain their file metadata check only.
                                    if registration["state"] != "not_applicable" {
                                        let content = registration["readBack"]["contentStatus"]
                                            .as_str()
                                            .unwrap_or("unknown");
                                        let mut check = result.body["export"]["readBack"].clone();
                                        check["contentStatus"] = json!(content);
                                        if content != "matched" {
                                            check["state"] = json!("unknown");
                                        }
                                        result.body["export"]["readBack"] = check.clone();
                                        result.body["readBack"]["export"] = check;
                                    }
                                    if matches!(
                                        registration["state"].as_str(),
                                        Some("failed" | "unknown")
                                    ) {
                                        result.body["projectWarning"] = json!(
                                            registration["error"]
                                                .as_str()
                                                .unwrap_or("Project registration failed")
                                        );
                                    }
                                    result.body["registration"] = registration;
                                } else {
                                    result.body["registration"] =
                                        json!({"state": "not_applicable"});
                                    result.body["readBack"]["registration"] =
                                        json!({"state": "not_applicable"});
                                }
                                result
                            })
                        }
                        _ => develop::latitude(&task, raw, edit, name, args),
                    };
                    if host.stopped() {
                        self.photo = None;
                    }
                    if let Some(token) = guard
                        && matches!(
                            write_state(&result).as_deref(),
                            Some("saved" | "unknown")
                        )
                    {
                        self.consumed_tokens.insert(token.clone());
                        if let Some(pending) = self.pending_previews.get_mut(&key)
                            && pending.token == token
                        {
                            pending.status = PendingStatus::Consumed;
                        }
                    }
                    result
                }
                "preview_image" | "analyze_image" | "compare_preview" => {
                    let host = self.photo.as_ref().unwrap();
                    let hello = host.hello();
                    let prepare = |raw: &Value, edit: &Value| {
                        render::request(self.root, &path, raw, edit, &info, &hello, &preferences)
                    };
                    let result = (|| {
                        if name == "preview_image" {
                            let preview =
                                render::preview(host, prepare(&raw, &edit)?, args, &path)?;
                            return Ok(ToolOutput {
                                body: json!({"preview": preview.path}),
                                preview: Some(preview),
                                extra_previews: Vec::new(),
                            });
                        }
                        let edge = args["long_edge"].as_f64().unwrap_or(512.0) as u64;
                        if name == "analyze_image" {
                            let (result, pixels) =
                                render::pixels(host, prepare(&raw, &edit)?, edge)?;
                            if let Some(reason) = pixels.invalid_reason() {
                                return Err(Failure::failed(format!(
                                    "Invalid preview buffer: {reason}"
                                )));
                            }
                            return Ok(json!({
                                "path": path, "tier": result["tier"], "timings_ms": result["timings_ms"],
                                "analytics": pixels.analytics(),
                            }).into());
                        }
                        let candidate = edit_patch::apply(
                            self.root,
                            &raw,
                            &edit,
                            &args["patch"],
                            &info,
                            &hello,
                        )?;
                        let baseline = prepare(&raw, &edit)?;
                        let candidate_request = prepare(&candidate.raw, &candidate.edit)?;
                        let candidate_norm = candidate_norm(
                            &args["patch"],
                            &candidate.edit,
                            &candidate.raw,
                            &candidate.leaves,
                        );
                        let base_snapshot = compare_base
                            .as_ref()
                            .ok_or_else(|| Failure::failed("Missing compare binding snapshot"))?;
                        let binding = binding::compute_with_base(
                            self.root,
                            &path,
                            base_snapshot,
                            &candidate_norm,
                        )
                        .map_err(Failure::failed)?;
                        let token = binding::token_for(&binding);
                        let verify_token = token.clone();
                        let verify_candidate = candidate_norm.clone();
                        let verify_path = path.clone();
                        let root = self.root;
                        render::compare(
                            host,
                            baseline,
                            candidate_request,
                            args,
                            &path,
                            candidate.leaves,
                            edge,
                            &token,
                            &binding,
                            move || {
                                binding::verify_token(
                                    root,
                                    &verify_path,
                                    &verify_token,
                                    &verify_candidate,
                                )
                                .map(|_| ())
                                .map_err(Failure::refused)
                            },
                        )
                    })();
                    if host.stopped() {
                        self.photo = None;
                    }
                    result
                }
                _ => Err(Failure::refused(format!("Unknown tool: {name}"))),
            };
        }
        metadata::call(self.root, name).map(ToolOutput::from)
    }
}

// Live requests are validated again by the desktop before dispatch.
pub(crate) fn validate_live(name: &str, args: &Value) -> Result<(), String> {
    let tool = creative::TOOLS
        .iter()
        .find(|t| name.starts_with("live_") && t["name"] == name)
        .ok_or("Unknown desktop command")?;
    creative::validate(&tool["inputSchema"], args, "arguments").map_err(|e| e.message)?;
    for field in ["personal", "references"] {
        for path in args[field].as_array().into_iter().flatten() {
            let raw = path.as_str().ok_or("Invalid reference")?;
            if !Path::new(raw).is_absolute() {
                return Err("Absolute reference path required".into());
            }
            photo::absolute_photo(raw).map_err(|e| e.message)?;
        }
    }
    Ok(())
}

pub(crate) fn live_call(root: &Path, name: &str, args: &Value) -> Result<Value, String> {
    validate_live(name, args)?;
    crate::live::send(root, name, args)
}

pub(crate) fn creative_call(root: &Path, p: &Value) -> Result<Value, Value> {
    let name = p["name"]
        .as_str()
        .ok_or_else(|| json!({"message": "Missing tool", "refused": true}))?;
    creative::call(&mut Workspace::new(root), name, &p["args"]).map_err(|error| {
        let mut value = json!({"message": error.message, "refused": error.refused});
        if let Some(Value::Object(details)) = error.details.as_deref() {
            for (key, item) in details {
                value[key.as_str()] = item.clone();
            }
        }
        value
    })
}

pub(crate) fn track_export(root: &Path, p: &Value) -> Result<Value, String> {
    let Some(raw_path) = p["path"].as_str() else {
        return Ok(json!({
            "state": "failed",
            "error": "Missing source",
            "readBack": {"state": "failed", "error": "Missing source"},
        }));
    };
    let path = match photo::absolute_photo(raw_path) {
        Ok(path) => path,
        Err(error) => {
            return Ok(json!({
                "state": "failed",
                "error": error.message,
                "readBack": {"state": "failed", "error": error.message},
            }));
        }
    };
    let raw = &p["raw"];
    match creative::track(
        root,
        &path,
        raw,
        &recipe::editable(raw, &mut 1),
        &p["outcome"],
    ) {
        Ok(value) => Ok(value),
        Err(error) => Ok(json!({
            "state": "failed",
            "error": error,
            "readBack": {"state": "failed", "error": error},
        })),
    }
}

pub fn run(args: Vec<String>) -> i32 {
    let command = args.first().map(String::as_str).unwrap_or("help");
    if matches!(command, "help" | "--help" | "-h") {
        println!(
            "ClearRoll agent: status | schema | stocks | recipes | info|get|analyze|reset|process|latitude FILE | place FILE --highlight EV --shadow EV | preview FILE -o OUT.jpg | compare FILE --patch JSON|@FILE|- [-o OUT.jpg] [--baseline-output BASE.jpg] | edit FILE --patch JSON|@FILE|- [--token TOKEN] | export FILE [--recipe NAME] [--to FOLDER] | mcp"
        );
        println!(
            "Projects: {} [--json JSON|@FILE|-]",
            creative::TOOLS
                .iter()
                .filter_map(|t| t["command"].as_str())
                .collect::<Vec<_>>()
                .join(" | ")
        );
        return 0;
    }

    let result = (|| {
        let _ = crate::legacy_migration::migrate_default_app_dirs();
        let root = agent_files::data_dir().map_err(Failure::refused)?;
        if matches!(command, "mcp" | "--mcp") {
            protocol::serve(&root, io::stdin().lock(), io::stdout().lock())
                .map_err(|err| Failure::failed(err.to_string()))?;
            return Ok(None);
        }
        let mut body = if command == "status" {
            let mut body = agent_files::status(&root).map_err(Failure::refused)?;
            body["appData"] = json!(root);
            body
        } else {
            let tool = tool_descriptors()
                .find(|tool| tool["command"] == command)
                .ok_or_else(|| Failure::refused("Unknown command. Use help."))?;
            let mut rest = &args[1..];
            let mut arguments = json!({});
            if creative::known(tool["name"].as_str().unwrap()) && !rest.is_empty() {
                if rest.len() != 2 || rest[0] != "--json" {
                    return Err(Failure::refused("Use --json JSON|@FILE|-"));
                }
                arguments = cli_patch(&rest[1])?;
                rest = &[];
            }
            let mut preview_out = None;
            if tool["inputSchema"]["properties"].get("path").is_some() {
                let path = rest
                    .first()
                    .filter(|path| !path.starts_with('-'))
                    .ok_or_else(|| Failure::refused("A photograph path is required"))?;
                arguments["path"] = json!(path);
                rest = &rest[1..];
            }
            while let Some(flag) = rest.first() {
                let value = rest
                    .get(1)
                    .ok_or_else(|| Failure::refused(format!("{flag} requires a value")))?;
                match (command, flag.as_str()) {
                    ("preview" | "compare", "-o" | "--output") => {
                        arguments["output"] = json!(value)
                    }
                    ("compare" | "edit", "--patch") => arguments["patch"] = cli_patch(value)?,
                    ("compare", "--baseline-output") => {
                        arguments["baseline_output"] = json!(value)
                    }
                    ("edit", "--token" | "--preview-token") => {
                        arguments["previewToken"] = json!(value)
                    }
                    ("compare" | "edit" | "reset" | "process" | "place", "--preview") => {
                        preview_out = Some(photo::absolute(value)?);
                        arguments["preview"] = json!(true);
                    }
                    ("export", "--recipe") => arguments["recipe"] = json!(value),
                    ("export", "--to") => arguments["folder"] = json!(value),
                    ("place", "--highlight" | "--shadow") => {
                        let key = &flag[2..];
                        arguments[key] =
                            json!(recipe::javascript_number(&json!(value)).ok_or_else(|| {
                                Failure::refused(format!("Invalid {key}: expected number."))
                            })?);
                    }
                    ("preview" | "analyze" | "compare", "--long-edge") => {
                        let number = recipe::javascript_number(&json!(value)).ok_or_else(|| {
                            Failure::refused("Invalid long_edge: expected integer.")
                        })?;
                        arguments["long_edge"] = if number.fract() == 0.0 && number >= 0.0 {
                            json!(number as u64)
                        } else {
                            json!(number)
                        };
                    }
                    _ => return Err(Failure::refused(format!("Unknown option: {flag}"))),
                }
                rest = &rest[2..];
            }
            if command == "preview" && arguments["output"].is_null() {
                return Err(Failure::refused("preview needs -o OUT.jpg"));
            }
            if matches!(command, "compare" | "edit" | "reset" | "process" | "place")
                && arguments.get("preview").is_none()
            {
                arguments["preview"] = json!(false);
            }
            let mut output =
                Workspace::new(&root).call(tool["name"].as_str().unwrap(), &arguments, Ok)?;
            if let (Some(destination), Some(preview)) = (preview_out, output.preview.as_ref()) {
                match preview.copy_to(&destination) {
                    Ok(()) => {
                        output.body["preview"] = json!(destination);
                        if command == "compare" && arguments["output"].is_null() {
                            output.body["previews"]["candidate"]["path"] = json!(destination);
                        }
                    }
                    Err(error) if output.body.get("write").is_some() => {
                        output.body["write"]["preview"] = json!({
                            "state": "failed",
                            "path": destination,
                            "error": error.message,
                        });
                    }
                    Err(error) => return Err(error),
                }
            }
            output.body
        };
        body["ok"] = json!(true);
        Ok(Some(body))
    })();

    match result {
        Ok(Some(body)) => {
            println!("{body}");
            0
        }
        Ok(None) => 0,
        Err(error) => {
            let mut value = json!({"ok": false, "refused": error.refused, "error": error.message});
            if let Some(Value::Object(details)) = error.details.as_deref() {
                for (key, item) in details {
                    value[key.clone()] = item.clone();
                }
            }
            println!(
                "{}",
                value
            );
            error.exit_code()
        }
    }
}

fn cli_patch(input: &str) -> Result<Value, Failure> {
    use std::io::Read;
    const LIMIT: u64 = 1024 * 1024;
    let mut bytes = Vec::new();
    if input == "-" {
        io::stdin()
            .lock()
            .take(LIMIT + 1)
            .read_to_end(&mut bytes)
            .map_err(|err| Failure::failed(err.to_string()))?;
    } else if let Some(path) = input.strip_prefix('@') {
        std::fs::File::open(photo::absolute(path)?)
            .and_then(|file| file.take(LIMIT + 1).read_to_end(&mut bytes))
            .map_err(|err| Failure::failed(err.to_string()))?;
    } else {
        bytes.extend_from_slice(input.as_bytes());
    }
    if bytes.len() as u64 > LIMIT {
        return Err(Failure::refused("Patch exceeds1MiB"));
    }
    serde_json::from_slice(&bytes).map_err(|_| Failure::refused("Patch is not valid JSON"))
}
