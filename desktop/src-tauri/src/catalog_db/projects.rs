//! Project operations share the desktop catalogue, without replacing unrelated rows.
use super::{
    CatalogDbPool, SCHEMA_VERSION, array, create_schema, db_path, open_at, put_meta,
    schema_version, upsert_rows,
};
use rusqlite::{Connection, OptionalExtension, TransactionBehavior};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{collections::HashMap, path::Path, sync::Arc};
use tauri::{AppHandle, State};

mod write;
type Result<T> = std::result::Result<T, String>;
type Entries = HashMap<String, Value>;

pub(super) fn revision(conn: &Connection) -> Result<u64> {
    conn.query_row(
        "SELECT CAST(value AS INTEGER) FROM meta WHERE key='agentRevision'",
        [],
        |row| row.get::<_, i64>(0),
    )
    .optional()
    .map(|r| r.unwrap_or_default() as u64)
    .map_err(|e| e.to_string())
}
pub(super) fn check_revision(conn: &Connection, expected: u64) -> Result<()> {
    if revision(conn)? != expected {
        return Err("Agent changed the library. Reload before saving.".into());
    }
    Ok(())
}
#[tauri::command]
pub async fn catalog_agent_revision(
    app: AppHandle,
    pool: State<'_, Arc<CatalogDbPool>>,
) -> std::result::Result<u64, String> {
    let pool = Arc::clone(&pool);
    tauri::async_runtime::spawn_blocking(move || {
        pool.with_conn(&db_path(&app)?, |conn| {
            if schema_version(conn)?.is_none() {
                return Ok(0);
            }
            revision(conn)
        })
    })
    .await
    .map_err(|e| e.to_string())?
}
fn now() -> i64 {
    chrono::Utc::now().timestamp_millis()
}
fn id(prefix: &str) -> Value {
    static NEXT: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
    json!(format!(
        "{prefix}-{}-{}-{}",
        now(),
        std::process::id(),
        NEXT.fetch_add(1, std::sync::atomic::Ordering::Relaxed)
    ))
}
fn string(v: &Value) -> Result<&str> {
    v.as_str()
        .filter(|s| !s.trim().is_empty())
        .ok_or_else(|| "Expected non-empty text".into())
}
fn rows(v: &mut Value) -> Result<&mut Vec<Value>> {
    v.as_array_mut()
        .ok_or_else(|| "Invalid project data".into())
}
fn connect(root: &Path) -> Result<Connection> {
    let dir = root.join("Catalog");
    let conn = open_at(&dir.join("catalog.sqlite"))?;
    match schema_version(&conn)? {
        None if dir.join("catalog.json").exists() => {
            return Err("Open the desktop once to migrate the legacy catalogue.".into());
        }
        None => create_schema(&conn)?,
        Some(v) if v != SCHEMA_VERSION => {
            return Err("Open a matching ClearRoll desktop to migrate the catalogue.".into());
        }
        _ => {}
    }
    Ok(conn)
}
fn bump(tx: &Connection) -> Result<()> {
    put_meta(tx, "agentRevision", json!(revision(tx)? + 1))?;
    put_meta(tx, "updatedAt", json!(now()))
}
fn query(tx: &Connection, sql: &str, arg: &Value) -> Result<Vec<Value>> {
    let mut stmt = tx.prepare(sql).map_err(|e| e.to_string())?;
    let mut out = vec![];
    for row in stmt
        .query_map([arg.to_string()], |r| r.get::<_, String>(0))
        .map_err(|e| e.to_string())?
    {
        out.push(
            serde_json::from_str(&row.map_err(|e| e.to_string())?).map_err(|e| e.to_string())?,
        );
    }
    Ok(out)
}
fn collections(tx: &Connection, a: &Value) -> Result<Vec<Value>> {
    query(
        tx,
        "SELECT json FROM collections WHERE json_type(json,'$.project')='object' AND (?1='null' OR id=json_extract(?1,'$')) ORDER BY rowid",
        &a["projectId"],
    )
}
fn entries(tx: &Connection, c: &Value, a: &Value) -> Result<Entries> {
    let mut keys = Vec::from(array(c, "paths"));
    if a.get("shotId").is_some() {
        keys.extend_from_slice(array(a, "paths"));
    }
    // SQLite lower() is ASCII only. Match the desktop's Unicode membership keys.
    tx.create_scalar_function(
        "project_key",
        1,
        rusqlite::functions::FunctionFlags::SQLITE_DETERMINISTIC
            | rusqlite::functions::FunctionFlags::SQLITE_UTF8,
        |ctx| Ok(path_key(&ctx.get::<String>(0)?)),
    )
    .map_err(|e| e.to_string())?;
    let mut entries = HashMap::new();
    for entry in query(
        tx,
        "SELECT json FROM entries WHERE project_key(path) IN (SELECT project_key(value) FROM json_each(?1))",
        &json!(keys),
    )? {
        let key = string(&entry["path"])?.to_lowercase();
        if entries.insert(key, entry).is_some() {
            return Err("Ambiguous case-insensitive path".into());
        }
    }
    Ok(entries)
}

fn token(c: &Value, entries: &Entries) -> String {
    let mut hash = Sha256::new();
    hash.update(c.to_string());
    for path in array(c, "paths") {
        if let Some(e) = entries.get(path.as_str().unwrap_or_default()) {
            hash.update(json!([e["path"], e["rating"], e["flag"]]).to_string());
        }
    }
    use base64::Engine;
    base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(hash.finalize())
}
fn summary(c: &Value, entries: &Entries) -> Value {
    let shots: Vec<_> = array(&c["project"], "shots")
        .iter()
        .map(|s| json!({"id":s["id"],"title":s["title"],"count":array(s,"paths").len()}))
        .collect();
    json!({"projectId":c["id"],"name":c["name"],"revision":token(c,entries),"brief":c["project"]["brief"],"shots":shots,
        "sources":array(c,"paths").len(),"outputs":array(&c["project"],"outputs").len(),
        "drafts":c["project"].get("drafts").cloned().unwrap_or_else(||json!({}))})
}
fn page(items: Vec<Value>, a: &Value) -> Value {
    let start = a["offset"].as_u64().unwrap_or(0) as usize;
    let limit = a["limit"].as_u64().unwrap_or(50) as usize;
    let total = items.len();
    let items: Vec<_> = items.into_iter().skip(start).take(limit).collect();
    json!({"items":items,"total":total,"nextOffset":(start+limit<total).then_some(start+limit)})
}
fn media(c: &Value, entries: &Entries, a: &Value) -> Result<Vec<Value>> {
    let project = &c["project"];
    let mut sources = vec![];
    let mut shots = HashMap::new();
    let mut found = false;
    for shot in array(project, "shots") {
        if !a["shotId"].is_null() && shot["id"] != a["shotId"] {
            continue;
        }
        found = true;
        for key in array(shot, "paths") {
            let e = entries
                .get(string(key)?)
                .ok_or("Project source missing from library")?;
            shots.insert(string(key)?, &shot["id"]);
            sources.push(json!({"path":e["path"],"shotId":shot["id"],"rating":e["rating"],"flag":e["flag"],"edited":e["edited"],"filmStock":e["filmStock"]}));
        }
    }
    if !found {
        return Err("Unknown shot".into());
    }
    if a["kind"] == "sources" {
        return Ok(sources);
    }
    let mut outputs = vec![];
    for item in array(project, "outputs") {
        let key = string(&item["source"])?;
        if let Some(shot) = shots.get(key) {
            let mut output = item.clone();
            if !output["publishedOn"].is_array() {
                output["publishedOn"] = json!([]);
            }
            output["shotId"] = (*shot).clone();
            output["source"] = entries[key]["path"].clone();
            outputs.push(output);
        }
    }
    Ok(outputs)
}

pub(crate) fn call(root: &Path, name: &str, a: &Value) -> Result<Value> {
    let mut conn = connect(root)?;
    let writing = matches!(
        name,
        "save_project"
            | "save_post_draft"
            | "set_publication_status"
            | "link_project"
            | "review_project"
    );
    let tx = conn
        .transaction_with_behavior(if writing {
            TransactionBehavior::Immediate
        } else {
            TransactionBehavior::Deferred
        })
        .map_err(|e| e.to_string())?;
    if name == "list_projects" {
        let items = collections(&tx, a)?.iter().map(|c| json!({
            "projectId": c["id"], "name": c["name"],
            "sources": array(c,"paths").len(), "outputs": array(&c["project"],"outputs").len()
        })).collect();
        return Ok(page(items, a));
    }
    let new = name == "save_project" && a["projectId"].is_null();
    let mut c = if new {
        if !a["revision"].is_null() {
            return Err("A revision requires projectId".into());
        }
        json!({"id":id("project"),"paths":[],"createdAt":now(),"project":{"brief":"","shots":[],"outputs":[],"drafts":{}}})
    } else {
        collections(&tx, a)?.pop().ok_or("Unknown project")?
    };
    let mut entries = entries(&tx, &c, a)?;
    if !new && (writing || name == "preview_project") && a["revision"] != token(&c, &entries) {
        return Err("Stale project. Read get_project again.".into());
    }
    match name {
        "get_project" => return Ok(summary(&c, &entries)),
        "project_media" => {
            let mut result = page(media(&c, &entries, a)?, a);
            result["revision"] = json!(token(&c, &entries));
            return Ok(result);
        }
        "preview_project" => {
            let files = media(&c, &entries, a)?;
            let mut items = vec![];
            for path in array(a, "paths") {
                let file = files
                    .iter()
                    .find(|e| e["path"] == *path)
                    .ok_or("Not in this project or media type")?;
                items.push(file);
            }
            return Ok(json!({"items":items}));
        }
        "save_project" => write::plan(&mut c, a)?,
        "link_project" => write::link(&tx, &mut c, &mut entries, a)?,
        "review_project" => write::review(&tx, &c, &mut entries, a)?,
        "set_publication_status" => write::publication(&mut c, a)?,
        "save_post_draft" => write::draft(&mut c, a)?,
        _ => return Err("Unknown project operation".into()),
    }
    if name != "review_project" {
        upsert_rows(&tx, "collections", "id", std::slice::from_ref(&c))?;
    }
    bump(&tx)?;
    tx.commit().map_err(|e| e.to_string())?;
    Ok(summary(&c, &entries))
}

fn path_key(s: &str) -> String {
    let key = s.to_lowercase();
    if cfg!(windows) {
        key.replace('/', "\\")
    } else {
        key
    }
}

pub(crate) fn record(root: &Path, mut output: Value) -> Result<Value> {
    if !root.join("Catalog/catalog.sqlite").is_file() {
        return Ok(json!({
            "state": "not_applicable",
            "reason": "no_catalog",
            "readBack": {"state": "not_applicable"},
        }));
    }
    if let Some(object) = output.as_object_mut() {
        object.remove("file");
    }
    let mut conn = connect(root)?;
    let tx = conn
        .transaction_with_behavior(TransactionBehavior::Immediate)
        .map_err(|e| e.to_string())?;
    let output_path = string(&output["path"])?.to_owned();
    let path = path_key(&output_path);
    let source = path_key(string(&output["source"])?);
    let grade = output["grade"].clone();
    let mut changed = vec![];
    let projects = collections(&tx, &Value::Null)?;
    let same = |v: &Value| v["path"].as_str().is_some_and(|s| path_key(s) == path);
    let last = projects
        .iter()
        .flat_map(|c| array(&c["project"], "outputs"))
        .filter(|o| same(o))
        .filter_map(|o| o["exportedAt"].as_i64())
        .max()
        .unwrap_or(0);
    let exported_at = now().max(last.saturating_add(1));
    let mut recorded = vec![];
    let mut expected: Vec<(String, String, i64)> = vec![];
    for mut c in projects {
        let member = array(&c, "paths")
            .iter()
            .find(|v| v.as_str().is_some_and(|p| path_key(p) == source))
            .cloned();
        let outputs = rows(&mut c["project"]["outputs"])?;
        if member.is_none() && !outputs.iter().any(same) {
            continue;
        }
        output["exportedAt"] = json!(exported_at);
        outputs.retain(|o| !same(o));
        if let Some(member) = member {
            let member_key = member.as_str().map(path_key).unwrap_or_default();
            output["source"] = member;
            outputs.insert(0, output.clone());
            recorded.push(json!({
                "projectId": c["id"],
                "exportedAt": exported_at,
            }));
            expected.push((
                c["id"].as_str().unwrap_or_default().to_owned(),
                member_key,
                exported_at,
            ));
        }
        if let Some(drafts) = c["project"]
            .get_mut("drafts")
            .and_then(Value::as_object_mut)
        {
            for draft in drafts.values_mut() {
                if let Some(media) = draft.get_mut("media").and_then(Value::as_array_mut) {
                    media.retain(|f| !same(f));
                }
            }
        }
        changed.push(c);
    }
    if changed.is_empty() {
        tx.commit().map_err(|e| e.to_string())?;
        return Ok(json!({
            "state": "not_applicable",
            "reason": "no_linked_project",
            "readBack": {"state": "not_applicable"},
        }));
    }
    if !changed.is_empty() {
        upsert_rows(&tx, "collections", "id", &changed)?;
        bump(&tx)?;
    }
    tx.commit().map_err(|e| e.to_string())?;
    if recorded.is_empty() {
        return Ok(json!({
            "state": "not_applicable",
            "reason": "no_linked_project",
            "readBack": {"state": "not_applicable"},
        }));
    }
    let after = match collections(&conn, &Value::Null) {
        Ok(value) => value,
        Err(error) => {
            return Ok(json!({
                "state": "unknown",
                "projects": recorded,
                "error": error,
                "readBack": {"state": "unknown", "error": error},
            }));
        }
    };
    let mut found = vec![];
    let mut verified = true;
    for (project_id, source_key, exported_at) in &expected {
        let Some(c) = after
            .iter()
            .find(|c| c["id"].as_str() == Some(project_id.as_str()))
        else {
            verified = false;
            continue;
        };
        let mut matched = false;
        for item in array(&c["project"], "outputs") {
            if path_key(item["path"].as_str().unwrap_or_default()) == path
                && item["exportedAt"].as_i64() == Some(*exported_at)
                && path_key(item["source"].as_str().unwrap_or_default()) == *source_key
                && item["grade"] == grade
            {
                matched = true;
                found.push(json!({
                    "projectId": project_id,
                    "path": item["path"],
                    "exportedAt": item["exportedAt"],
                    "source": item["source"],
                    "grade": item["grade"],
                }));
            }
        }
        if !matched {
            verified = false;
        }
    }
    let mut body = json!({
        "state": if verified { "recorded" } else { "unknown" },
        "projects": recorded,
        "readBack": {
            "state": if verified { "verified" } else { "unknown" },
            "outputs": found,
        },
    });
    if !verified {
        body["error"] = json!("Project registration readback did not match the written output");
    }
    Ok(body)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn replacement_clears_stale_media_and_preserves_copy_across_projects() {
        let root = tempfile::tempdir().unwrap();
        let mut conn = connect(root.path()).unwrap();
        let draft = json!({"title":"Keep me","media":[{"path":"A.jpg","exportedAt":123}]});
        let collection = |id, source| {
            json!({"id":id,"name":id,"paths":[source],
            "project":{"shots":[{"id":"s","title":"S","paths":[source]}],
            "outputs":[{"path":"A.jpg","exportedAt":123,"source":source}],
            "drafts":{"rednote":draft}}})
        };
        super::super::save_into(
            &mut conn,
            &json!({"collections":[collection("a","a.raw"),collection("b","b.raw")]}),
        )
        .unwrap();
        record(root.path(), json!({"path":"A.jpg","source":"b.raw"})).unwrap();
        let items = collections(&conn, &Value::Null).unwrap();
        assert_eq!(items[0]["project"]["outputs"], json!([]));
        assert_eq!(items[1]["project"]["outputs"][0]["source"], "b.raw");
        for item in items {
            assert_eq!(
                item["project"]["drafts"]["rednote"],
                json!({"title":"Keep me","media":[]})
            );
        }
    }

    #[test]
    fn record_keeps_existing_project_shape_and_does_not_report_removal_only_as_recorded() {
        let root = tempfile::tempdir().unwrap();
        let mut conn = connect(root.path()).unwrap();
        let collection = |id: &str, source: &str| {
            json!({
                "id": id, "name": id, "paths": [source],
                "project": {
                    "shots": [{"id": "s", "title": "S", "paths": [source]}],
                    "outputs": [{"path": "A.jpg", "exportedAt": 123, "source": source}],
                    "drafts": {"rednote": {"title": "Keep", "media": [{"path": "A.jpg", "exportedAt": 123}]}},
                }
            })
        };
        super::super::save_into(
            &mut conn,
            &json!({"collections": [collection("a", "a.raw")]}),
        )
        .unwrap();
        let recorded = record(
            root.path(),
            json!({
                "path": "A.jpg", "source": "a.raw", "width": 10, "height": 20,
                "grade": {"id": "original", "name": "", "film": "film", "paper": "paper"},
            }),
        )
        .unwrap();
        assert_eq!(recorded["state"], "recorded");
        let items = collections(&conn, &Value::Null).unwrap();
        let output = &items[0]["project"]["outputs"][0];
        assert!(output.get("file").is_none());
        assert_eq!(items[0]["project"]["drafts"]["rednote"]["media"], json!([]));

        let removed = record(
            root.path(),
            json!({
                "path": "A.jpg", "source": "unlinked.raw", "width": 10, "height": 20,
                "grade": {"id": "original", "name": "", "film": "film", "paper": "paper"},
            }),
        )
        .unwrap();
        assert_eq!(removed["state"], "not_applicable");
        let items = collections(&conn, &Value::Null).unwrap();
        assert_eq!(items[0]["project"]["outputs"], json!([]));
    }
}
