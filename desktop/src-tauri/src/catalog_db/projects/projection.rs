//! Only public projections change when the file changes. The stored draft,
//! publication record and project revision remain intact.
use super::{Result, Value, array, content, json};
use std::collections::HashMap;

fn reference(file: &Value) -> Value {
    json!({"path":file["path"],"exportedAt":file["exportedAt"]})
}

pub(super) fn drafts(project: &Value) -> Value {
    let mut drafts = project.get("drafts").cloned().unwrap_or_else(|| json!({}));
    let Some(channels) = drafts.as_object_mut() else {
        return json!({});
    };
    let mut checked = HashMap::new();
    for draft in channels.values_mut() {
        let mut active = Vec::new();
        let mut history = Vec::new();
        for file in array(draft, "media") {
            let state = match content::output(project, file) {
                Some(o) => *checked
                    .entry((o["path"].as_str(), o["contentSha256"].as_str()))
                    .or_insert_with(|| content::status(o)),
                None => content::UNKNOWN,
            };
            let mut entry = reference(file);
            if state == content::MATCHED {
                active.push(entry);
            } else {
                entry["contentStatus"] = json!(state);
                history.push(entry);
            }
        }
        if let Some(map) = draft.as_object_mut() {
            map.remove("historicalMedia");
            map.insert("media".into(), Value::Array(active));
            if !history.is_empty() {
                map.insert("historicalMedia".into(), Value::Array(history));
            }
        }
    }
    drafts
}

pub(super) fn history(summary: &mut Value, project: &Value) {
    let history = array(project, "outputHistory");
    if history.is_empty() {
        return;
    }
    let preview: Vec<_> = history
        .iter()
        .take(50)
        .map(|o| {
            let mut item = o.clone();
            if let Some(fields) = item.as_object_mut() {
                fields.remove("contentSha256");
                fields.remove("contentStatus");
            }
            item
        })
        .collect();
    summary["outputHistory"] =
        json!({"total":history.len(),"truncated":history.len()>preview.len(),"items":preview});
}

pub(super) fn outputs(project: &Value, items: &mut [Value], preview: bool) -> Result<()> {
    let mut checked = HashMap::new();
    for item in items {
        let state = match content::output(project, item) {
            Some(o) => *checked
                .entry((o["path"].as_str(), o["contentSha256"].as_str()))
                .or_insert_with(|| content::status(o)),
            None => content::UNKNOWN,
        };
        if preview && state != content::MATCHED {
            return Err(format!(
                "Project output content is {state}. Read project_media again."
            ));
        }
        let fields = item.as_object_mut().ok_or("Invalid project output")?;
        fields.remove("contentSha256");
        fields.remove("historicalPublishedOn");
        item["contentStatus"] = json!(state);
        if state != content::MATCHED {
            if !array(item, "publishedOn").is_empty() {
                item["historicalPublishedOn"] = item["publishedOn"].clone();
            }
            item["publishedOn"] = json!([]);
        }
    }
    Ok(())
}
