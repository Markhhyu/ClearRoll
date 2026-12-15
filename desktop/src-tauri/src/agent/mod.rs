//! Headless Rust CLI and MCP over stdio.

mod creative;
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
}

impl Failure {
    fn refused(message: impl Into<String>) -> Self {
        Self {
            refused: true,
            message: message.into(),
            code: None,
        }
    }

    fn failed(message: impl Into<String>) -> Self {
        Self {
            refused: false,
            message: message.into(),
            code: None,
        }
    }

    fn exit_code(&self) -> i32 {
        if self.refused { 2 } else { 1 }
    }

    fn tool_text(&self) -> String {
        let prefix = if self.refused { "Refused" } else { "Failed" };
        format!("{prefix}: {}", self.message)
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
}

struct ToolOutput {
    body: Value,
    preview: Option<render::Preview>,
}

impl From<Value> for ToolOutput {
    fn from(body: Value) -> Self {
        Self {
            body,
            preview: None,
        }
    }
}

impl<'a> Workspace<'a> {
    fn new(root: &'a Path) -> Self {
        Self {
            root,
            photo: None,
            next_local_id: 1,
        }
    }

    fn call(&mut self, name: &str, args: &Value) -> Result<ToolOutput, Failure> {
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
                    let host = self.photo.as_ref().unwrap();
                    let task = save::PhotoTask {
                        root: self.root,
                        path: &path,
                        info: &info,
                        host,
                        preferences: &preferences,
                    };
                    let result = match name {
                        "edit_image" | "reset_edit" => save::apply(&task, &raw, &edit, name, args),
                        "process_image" => develop::process(&task, raw, edit, args),
                        "export_image" => {
                            export::run(&task, &raw, &edit, args).map(|mut result| {
                                if result.body["outcome"]["kind"] == "written"
                                    && let Err(err) = creative::track(
                                        task.root,
                                        task.path,
                                        &raw,
                                        &edit,
                                        &result.body["outcome"],
                                    )
                                {
                                    result.body["projectWarning"] = json!(err);
                                }
                                result
                            })
                        }
                        _ => develop::latitude(&task, raw, edit, name, args),
                    };
                    if host.stopped() {
                        self.photo = None;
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
                            });
                        }
                        let edge = args["long_edge"].as_f64().unwrap_or(512.0) as u64;
                        if name == "analyze_image" {
                            let (result, pixels) =
                                render::pixels(host, prepare(&raw, &edit)?, edge)?;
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
                        render::compare(
                            host,
                            baseline,
                            candidate_request,
                            args,
                            &path,
                            candidate.leaves,
                            edge,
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

pub(crate) fn creative_call(root: &Path, p: &Value) -> Result<Value, String> {
    let name = p["name"].as_str().ok_or("Missing tool")?;
    creative::call(&mut Workspace::new(root), name, &p["args"]).map_err(|e| e.message)
}

pub(crate) fn track_export(root: &Path, p: &Value) -> Result<Value, String> {
    let path = photo::absolute_photo(p["path"].as_str().ok_or("Missing source")?)
        .map_err(|e| e.message)?;
    let raw = &p["raw"];
    creative::track(
        root,
        &path,
        raw,
        &recipe::editable(raw, &mut 1),
        &p["outcome"],
    )?;
    Ok(json!({}))
}

pub fn run(args: Vec<String>) -> i32 {
    let command = args.first().map(String::as_str).unwrap_or("help");
    if matches!(command, "help" | "--help" | "-h") {
        println!(
            "ClearRoll agent: status | schema | stocks | recipes | info|get|analyze|reset|process|latitude FILE | place FILE --highlight EV --shadow EV | preview FILE -o OUT.jpg | compare|edit FILE --patch JSON|@FILE|- | export FILE [--recipe NAME] [--to FOLDER] | mcp"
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
                Workspace::new(&root).call(tool["name"].as_str().unwrap(), &arguments)?;
            if let (Some(destination), Some(preview)) = (preview_out, output.preview.as_ref()) {
                preview.copy_to(&destination)?;
                output.body["preview"] = json!(destination);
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
            println!(
                "{}",
                json!({"ok": false, "refused": error.refused, "error": error.message})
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
