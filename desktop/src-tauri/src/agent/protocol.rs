use super::{CONTRACT, Workspace, tool_descriptors};
use serde_json::{Value, json};
use std::io::{self, BufRead, Read, Write};
use std::path::Path;

const MAX_LINE: usize = 2 * 1024 * 1024;

fn error(id: &Value, code: i32, message: &str) -> Value {
    json!({"jsonrpc": "2.0", "id": id, "error": {"code": code, "message": message}})
}

pub(super) fn display_value(value: &Value) -> String {
    match value {
        Value::String(text) => text.clone(),
        Value::Object(_) => "[object Object]".into(),
        Value::Array(items) => items
            .iter()
            .map(|v| {
                if v.is_null() {
                    String::new()
                } else {
                    display_value(v)
                }
            })
            .collect::<Vec<_>>()
            .join(","),
        _ => value.to_string(),
    }
}

fn route(workspace: &mut Workspace<'_>, request: Value) -> Option<Value> {
    if !request.is_object() {
        return Some(error(&Value::Null, -32600, "Invalid Request"));
    }
    let id = request.get("id")?;
    let Some(method) = request["method"]
        .as_str()
        .filter(|_| request["jsonrpc"] == "2.0")
    else {
        return Some(error(id, -32600, "Invalid Request"));
    };
    let params = &request["params"];
    let result = match method {
        "initialize" => json!({
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}, "prompts": {}},
            "serverInfo": {"name": "clearroll", "title": "ClearRoll", "version": env!("CARGO_PKG_VERSION")},
            "instructions": CONTRACT["instructions"],
        }),
        "ping" => json!({}),
        "tools/list" => {
            let tools: Vec<_> = tool_descriptors()
                .map(|tool| {
                    let mut tool = tool.as_object().unwrap().clone();
                    tool.remove("command");
                    tool
                })
                .collect();
            json!({"tools": tools})
        }
        "tools/call" => {
            let Some(name) = params["name"].as_str() else {
                return Some(error(id, -32602, "tools/call needs a name"));
            };
            let default = json!({});
            let args = params
                .get("arguments")
                .filter(|v| !v.is_null())
                .unwrap_or(&default);
            let (text, is_error) = match workspace.call(name, args) {
                Ok(value) => (value.to_string(), false),
                Err(error) => (error.tool_text(), true),
            };
            json!({"content": [{"type": "text", "text": text}], "isError": is_error})
        }
        "prompts/list" => json!({"prompts": [CONTRACT["prompt"]]}),
        "prompts/get" => {
            if params["name"] != "edit_photo" {
                return Some(error(id, -32602, "No such prompt"));
            }
            let prompt = &params["arguments"];
            let path = if prompt["path"].is_null() {
                "<path>".into()
            } else {
                display_value(&prompt["path"])
            };
            let instruction = if prompt["instruction"].is_null() {
                String::new()
            } else {
                display_value(&prompt["instruction"])
            };
            json!({
                "description": CONTRACT["prompt"]["description"],
                "messages": [{"role": "user", "content": {"type": "text", "text": format!(
                    "Edit {path} to match: {instruction}. Read describe_image, get_schema and process_image. Prefer film, paper, exposure and Scene Placement; inspect each preview before refining."
                )}}],
            })
        }
        _ => return Some(error(id, -32601, "Method not found")),
    };
    Some(json!({"jsonrpc": "2.0", "id": id, "result": result}))
}

pub(super) fn serve(
    root: &Path,
    mut input: impl BufRead,
    mut output: impl Write,
) -> io::Result<()> {
    let mut line = Vec::new();
    let mut workspace = Workspace::new(root);
    loop {
        line.clear();
        if (&mut input)
            .take((MAX_LINE + 2) as u64)
            .read_until(b'\n', &mut line)?
            == 0
        {
            return Ok(());
        }
        let content = line.strip_suffix(b"\n").unwrap_or(&line);
        let content = content.strip_suffix(b"\r").unwrap_or(content);
        let response = if content.len() > MAX_LINE {
            // Drain an oversized line in place, leaving the next request usable.
            if !line.ends_with(b"\n") {
                input.skip_until(b'\n')?;
            }
            Some(error(&Value::Null, -32600, "Request exceeds2MiB"))
        } else if content.trim_ascii().is_empty() {
            None
        } else {
            match serde_json::from_slice(content) {
                Ok(request) => route(&mut workspace, request),
                Err(_) => Some(error(&Value::Null, -32700, "Parse error")),
            }
        };
        if let Some(response) = response {
            writeln!(output, "{response}")?;
            output.flush()?;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn recovers_after_oversized_and_malformed_requests() {
        let mut input = vec![b'x'; MAX_LINE + 500];
        input.extend_from_slice(b"\n{\n{\"jsonrpc\":\"2.0\",\"method\":\"ping\"}\r\n{\"jsonrpc\":\"2.0\",\"id\":7,\"method\":\"ping\"}\n");
        let mut output = Vec::new();
        serve(Path::new("."), input.as_slice(), &mut output).unwrap();
        let text = String::from_utf8(output).unwrap();
        let replies: Vec<Value> = text
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect();
        assert_eq!(replies.len(), 3);
        assert_eq!(replies[0]["error"]["code"], -32600);
        assert_eq!(replies[1]["error"]["code"], -32700);
        assert_eq!(replies[2], json!({"jsonrpc": "2.0", "id": 7, "result": {}}));
    }
}
