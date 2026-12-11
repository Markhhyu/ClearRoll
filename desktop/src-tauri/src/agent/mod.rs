//! Headless CLI/MCP. The installed launcher uses the existing runtime until
//! both implementations pass the full compatibility suite.

mod frame;
mod local_recipe;
mod metadata;
mod photo;
mod pixels;
mod protocol;
mod recipe;
mod render;
mod wire;

use crate::agent_files;
use serde_json::{Value, json};
use std::{io, path::Path, sync::LazyLock};

static CONTRACT: LazyLock<Value> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../../agent/native-contract.json"))
        .expect("generated agent contract")
});

const TOOLS: [&str; 7] = [
    "get_schema",
    "list_stocks",
    "list_recipes",
    "describe_image",
    "get_edit",
    "preview_image",
    "analyze_image",
];

#[derive(Debug)]
struct Failure {
    refused: bool,
    message: String,
}

impl Failure {
    fn refused(message: impl Into<String>) -> Self {
        Self {
            refused: true,
            message: message.into(),
        }
    }

    fn failed(message: impl Into<String>) -> Self {
        Self {
            refused: false,
            message: message.into(),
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
    CONTRACT["tools"].as_array().unwrap().iter().filter(|tool| {
        tool["name"]
            .as_str()
            .is_some_and(|name| TOOLS.contains(&name))
    })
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
        validate_args(tool, args)?;
        if !agent_files::enabled(self.root) {
            return Err(Failure::refused(
                "Command line and agent access is off. Enable Settings > Agents.",
            ));
        }
        let _lease = agent_files::acquire(self.root).map_err(Failure::refused)?;
        let preferences =
            agent_files::rendering_preferences(self.root).map_err(Failure::refused)?;
        if tool["inputSchema"]["properties"].get("path").is_some() {
            let path = photo::absolute_photo(args["path"].as_str().unwrap())?;
            let raw = photo::load_sidecar(self.root, &path);
            let edit = recipe::editable(&raw, &mut self.next_local_id);
            if self.photo.is_none() {
                self.photo = Some(photo::PhotoHost::start()?);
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
                "preview_image" | "analyze_image" => {
                    let host = self.photo.as_ref().unwrap();
                    let frame = render::request(
                        self.root,
                        &path,
                        &raw,
                        &edit,
                        &info,
                        &host.hello(),
                        &preferences,
                    )?;
                    let result = if name == "preview_image" {
                        render::preview(host, frame, args, &path).map(|preview| ToolOutput {
                            body: json!({"preview": preview.path}),
                            preview: Some(preview),
                        })
                    } else {
                        render::pixels(host, frame, args["long_edge"].as_u64().unwrap_or(512))
                            .map(|(result, pixels)| json!({
                                "path": path, "tier": result["tier"], "timings_ms": result["timings_ms"],
                                "analytics": pixels.analytics(),
                            }).into())
                    };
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

pub fn run(args: Vec<String>) -> i32 {
    let command = args.first().map(String::as_str).unwrap_or("help");
    if matches!(command, "help" | "--help" | "-h") {
        println!(
            "ClearRoll Rust agent: status | schema | stocks | recipes | info|get|analyze FILE | preview FILE -o OUT.jpg | mcp"
        );
        return 0;
    }

    let result = (|| {
        let _ = crate::legacy_migration::migrate_default_app_dirs();
        let root = agent_files::data_dir().map_err(Failure::refused)?;
        if command == "mcp" {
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
                    ("preview", "-o" | "--output") => arguments["output"] = json!(value),
                    ("preview" | "analyze", "--long-edge") => {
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
            Workspace::new(&root)
                .call(tool["name"].as_str().unwrap(), &arguments)?
                .body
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
