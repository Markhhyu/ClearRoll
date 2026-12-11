//! Headless CLI/MCP. The installed launcher uses the existing runtime until
//! both implementations pass the full compatibility suite.

mod metadata;
mod protocol;

use crate::agent_files;
use serde_json::{Value, json};
use std::{io, path::Path, sync::LazyLock};

static CONTRACT: LazyLock<Value> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../../agent/native-contract.json"))
        .expect("generated agent contract")
});

const TOOLS: [&str; 3] = ["get_schema", "list_stocks", "list_recipes"];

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

fn call(root: &Path, name: &str, args: &Value) -> Result<Value, Failure> {
    if !TOOLS.contains(&name) {
        return Err(Failure::refused(format!("Unknown tool: {name}")));
    }
    let args = args
        .as_object()
        .ok_or_else(|| Failure::refused("Arguments must be an object."))?;
    if let Some(key) = args.keys().next() {
        return Err(Failure::refused(format!("Unknown argument: {key}")));
    }
    if !agent_files::enabled(root) {
        return Err(Failure::refused(
            "Command line and agent access is off. Enable Settings > Agents.",
        ));
    }
    let _lease = agent_files::acquire(root).map_err(Failure::refused)?;
    agent_files::rendering_preferences(root).map_err(Failure::refused)?;
    metadata::call(root, name)
}

pub fn run(args: Vec<String>) -> i32 {
    let command = args.first().map(String::as_str).unwrap_or("help");
    if matches!(command, "help" | "--help" | "-h") {
        println!("ClearRoll Rust agent: status | schema | stocks | recipes | mcp");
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
            if let Some(flag) = args.get(1) {
                return Err(Failure::refused(if args.len() == 2 {
                    format!("{flag} requires a value")
                } else {
                    format!("Unknown option: {flag}")
                }));
            }
            call(&root, tool["name"].as_str().unwrap(), &json!({}))?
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
