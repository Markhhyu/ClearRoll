//! catalog_db.rs - the library catalogue in SQLite.
//!
//! One row per entry/collection/folder, with the serializer's JSON kept beside
//! the columns a query needs (path, folder, name). `catalog_db_load` rebuilds
//! the same document the JSON store held; `catalog_db_save` upserts it in one
//! transaction and deletes rows the document no longer names.

use std::collections::HashSet;
use std::fs;
use std::path::PathBuf;

use rusqlite::{
    functions::FunctionFlags, params, params_from_iter, types::Value as SqlValue, Connection,
    OptionalExtension,
};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use tauri::AppHandle;

const SCHEMA_VERSION: &str = "2";

fn db_path(app: &AppHandle) -> Result<PathBuf, String> {
    let dir = crate::resolve_app_data_dir(app)?.join("Catalog");
    fs::create_dir_all(&dir).map_err(|e| format!("{}: {e}", dir.display()))?;
    Ok(dir.join("catalog.sqlite"))
}

fn open(app: &AppHandle) -> Result<Connection, String> {
    let path = db_path(app)?;
    let conn = Connection::open(&path).map_err(|e| format!("{}: {e}", path.display()))?;
    conn.pragma_update(None, "journal_mode", "WAL").map_err(|e| e.to_string())?;
    conn.pragma_update(None, "foreign_keys", "ON").map_err(|e| e.to_string())?;
    Ok(conn)
}

fn create_schema(conn: &Connection) -> Result<(), String> {
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
         CREATE TABLE IF NOT EXISTS entries (
           path TEXT PRIMARY KEY,
           folder TEXT NOT NULL,
           name TEXT NOT NULL,
           rating INTEGER NOT NULL DEFAULT 0,
           flag TEXT NOT NULL DEFAULT 'none',
           label TEXT NOT NULL DEFAULT 'none',
           captured_at TEXT NOT NULL DEFAULT '',
           edited INTEGER NOT NULL DEFAULT 0,
           json TEXT NOT NULL
         );
         CREATE TABLE IF NOT EXISTS folders (path TEXT PRIMARY KEY, json TEXT NOT NULL);
         CREATE TABLE IF NOT EXISTS collections (id TEXT PRIMARY KEY, json TEXT NOT NULL);
         CREATE TABLE IF NOT EXISTS smart_collections (id TEXT PRIMARY KEY, json TEXT NOT NULL);",
    )
    .map_err(|e| e.to_string())?;

    let mut existing_cols = HashSet::new();
    {
        let mut stmt = conn.prepare("PRAGMA table_info(entries)").map_err(|e| e.to_string())?;
        let rows = stmt.query_map([], |row| row.get::<_, String>(1)).map_err(|e| e.to_string())?;
        for col in rows {
            existing_cols.insert(col.map_err(|e| e.to_string())?);
        }
    }
    let mut migrated = false;
    for (col, ddl) in [
        ("rating", "INTEGER NOT NULL DEFAULT 0"),
        ("flag", "TEXT NOT NULL DEFAULT 'none'"),
        ("label", "TEXT NOT NULL DEFAULT 'none'"),
        ("captured_at", "TEXT NOT NULL DEFAULT ''"),
        ("edited", "INTEGER NOT NULL DEFAULT 0"),
    ] {
        if !existing_cols.contains(col) {
            conn.execute(&format!("ALTER TABLE entries ADD COLUMN {col} {ddl}"), [])
                .map_err(|e| e.to_string())?;
            migrated = true;
        }
    }
    if migrated {
        conn.execute_batch(
            "UPDATE entries SET
               rating = CASE
                 WHEN typeof(json_extract(json, '$.rating')) IN ('integer', 'real')
                      AND CAST(ROUND(json_extract(json, '$.rating')) AS INTEGER) BETWEEN 0 AND 5
                 THEN CAST(ROUND(json_extract(json, '$.rating')) AS INTEGER)
                 ELSE 0
               END,
               flag = CASE
                 WHEN json_extract(json, '$.flag') IN ('pick', 'reject', 'none')
                 THEN json_extract(json, '$.flag')
                 ELSE 'none'
               END,
               label = CASE
                 WHEN json_extract(json, '$.label') IN ('red', 'yellow', 'green', 'blue', 'purple', 'none')
                 THEN json_extract(json, '$.label')
                 ELSE 'none'
               END,
               captured_at = CASE
                 WHEN typeof(json_extract(json, '$.capturedAt')) = 'text'
                 THEN json_extract(json, '$.capturedAt')
                 ELSE ''
               END,
               edited = CASE
                 WHEN json_extract(json, '$.edited') = 1 THEN 1
                 ELSE 0
               END
             WHERE json_valid(json);",
        )
        .map_err(|e| e.to_string())?;
    }

    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS entries_folder ON entries(folder);
         CREATE INDEX IF NOT EXISTS entries_rating ON entries(rating);
         CREATE INDEX IF NOT EXISTS entries_flag ON entries(flag);
         CREATE INDEX IF NOT EXISTS entries_label ON entries(label);
         CREATE INDEX IF NOT EXISTS entries_edited ON entries(edited);
         CREATE INDEX IF NOT EXISTS entries_captured_at ON entries(captured_at);",
    )
    .map_err(|e| e.to_string())?;
    conn.execute(
        "INSERT INTO meta(key, value) VALUES ('schema_version', ?1)
         ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        params![SCHEMA_VERSION],
    )
    .map_err(|e| e.to_string())?;
    Ok(())
}

fn schema_version(conn: &Connection) -> Result<Option<String>, String> {
    let exists: Option<String> = conn
        .query_row("SELECT name FROM sqlite_master WHERE type='table' AND name='meta'", [], |row| row.get(0))
        .optional()
        .map_err(|e| e.to_string())?;
    if exists.is_none() { return Ok(None); }
    conn.query_row("SELECT value FROM meta WHERE key='schema_version'", [], |row| row.get(0))
        .optional()
        .map_err(|e| e.to_string())
}

fn schema_ready(conn: &Connection) -> Result<bool, String> {
    Ok(schema_version(conn)?.is_some())
}

fn ensure_read_schema(conn: &Connection) -> Result<bool, String> {
    match schema_version(conn)? {
        None => Ok(false),
        Some(v) if v == SCHEMA_VERSION => Ok(true),
        Some(_) => {
            create_schema(conn)?;
            Ok(true)
        }
    }
}

fn array<'a>(doc: &'a Value, key: &str) -> &'a [Value] {
    doc.get(key).and_then(Value::as_array).map(Vec::as_slice).unwrap_or(&[])
}

fn string(doc: &Value, key: &str) -> String {
    doc.get(key).and_then(Value::as_str).unwrap_or_default().to_string()
}

fn column_json(conn: &Connection, table: &str) -> Result<Vec<Value>, String> {
    let mut stmt = conn.prepare(&format!("SELECT json FROM {table}")).map_err(|e| e.to_string())?;
    let rows = stmt
        .query_map([], |row| row.get::<_, String>(0))
        .map_err(|e| e.to_string())?;
    let mut out = Vec::new();
    for row in rows {
        let text = row.map_err(|e| e.to_string())?;
        if let Ok(value) = serde_json::from_str::<Value>(&text) { out.push(value); }
    }
    Ok(out)
}

fn delete_missing(conn: &Connection, table: &str, key: &str, keep: &HashSet<String>) -> Result<(), String> {
    let mut stmt = conn.prepare(&format!("SELECT {key} FROM {table}")).map_err(|e| e.to_string())?;
    let rows = stmt.query_map([], |row| row.get::<_, String>(0)).map_err(|e| e.to_string())?;
    let mut drop = Vec::new();
    for row in rows { let value = row.map_err(|e| e.to_string())?; if !keep.contains(&value) { drop.push(value); } }
    for value in drop { conn.execute(&format!("DELETE FROM {table} WHERE {key} = ?1"), params![value]).map_err(|e| e.to_string())?; }
    Ok(())
}

fn load_from(conn: &Connection) -> Result<Option<Value>, String> {
    if !ensure_read_schema(conn)? { return Ok(None); }
    Ok(Some(catalog_document(conn, column_json(conn, "entries")?)?))
}

fn catalog_document(conn: &Connection, entries: Vec<Value>) -> Result<Value, String> {
    let meta = |key: &str| -> Result<Option<String>, String> {
        conn.query_row("SELECT value FROM meta WHERE key=?1", params![key], |row| row.get(0)).optional().map_err(|e| e.to_string())
    };
    let version: f64 = meta("version")?.and_then(|v| serde_json::from_str::<Value>(&v).ok()).and_then(|v| v.as_f64()).unwrap_or(1.0);
    let last_view = meta("lastView")?.and_then(|v| serde_json::from_str::<Value>(&v).ok()).unwrap_or_else(|| json!("library"));
    let last_selection = meta("lastSelection")?.and_then(|v| serde_json::from_str::<Value>(&v).ok()).unwrap_or(Value::Null);
    let updated = meta("updatedAt")?.and_then(|v| serde_json::from_str::<Value>(&v).ok()).unwrap_or_else(|| json!(0));
    Ok(json!({
        "version": version,
        "folders": column_json(conn, "folders")?,
        "entries": entries,
        "collections": column_json(conn, "collections")?,
        "smartCollections": column_json(conn, "smart_collections")?,
        "lastView": last_view,
        "lastSelection": last_selection,
        "updatedAt": updated,
    }))
}

fn load_page(conn: &Connection, limit: usize, after_row: i64) -> Result<Option<Value>, String> {
    if !ensure_read_schema(conn)? { return Ok(None); }
    // Use insertion order, matching the old snapshot and its sort tie-breaks.
    let mut query = conn.prepare("SELECT rowid, json FROM entries WHERE rowid > ?1 AND json_valid(json) ORDER BY rowid LIMIT ?2")
        .map_err(|e| e.to_string())?;
    let rows = query.query_map(params![after_row, limit as i64 + 1], |r| Ok((r.get::<_, i64>(0)?, r.get::<_, String>(1)?)))
        .map_err(|e| e.to_string())?;
    let mut entries = Vec::with_capacity(limit);
    let mut last = after_row;
    let mut next_row = None;
    for row in rows {
        let (id, data) = row.map_err(|e| e.to_string())?;
        if entries.len() == limit {
            next_row = Some(last);
            break;
        }
        entries.push(serde_json::from_str(&data).map_err(|e| e.to_string())?);
        last = id;
    }
    let mut page = if after_row == 0 { catalog_document(conn, entries)? } else { json!({ "entries": entries }) };
    page["nextRow"] = json!(next_row);
    Ok(Some(page))
}

fn normalize_flag(value: Option<&str>) -> Option<&'static str> {
    match value {
        Some("none") => Some("none"),
        Some("pick") => Some("pick"),
        Some("reject") => Some("reject"),
        _ => None,
    }
}

fn normalize_label(value: Option<&str>) -> Option<&'static str> {
    match value {
        Some("none") => Some("none"),
        Some("red") => Some("red"),
        Some("yellow") => Some("yellow"),
        Some("green") => Some("green"),
        Some("blue") => Some("blue"),
        Some("purple") => Some("purple"),
        _ => None,
    }
}

fn entry_columns(
    row: &Value,
) -> Result<(String, String, String, i64, &'static str, &'static str, String, i64, String), String> {
    let id = string(row, "path");
    let folder = string(row, "folder");
    let name = string(row, "name");
    let rating = row
        .get("rating")
        .and_then(Value::as_f64)
        .filter(|v| v.is_finite())
        .map(|v| v.round() as i64)
        .filter(|v| (0..=5).contains(v))
        .unwrap_or(0);
    let flag = normalize_flag(row.get("flag").and_then(Value::as_str)).unwrap_or("none");
    let label = normalize_label(row.get("label").and_then(Value::as_str)).unwrap_or("none");
    let captured_at = string(row, "capturedAt");
    let edited = if row.get("edited").and_then(Value::as_bool) == Some(true) { 1 } else { 0 };
    let text = serde_json::to_string(row).map_err(|e| e.to_string())?;
    Ok((id, folder, name, rating, flag, label, captured_at, edited, text))
}

fn upsert_rows(conn: &Connection, table: &str, key: &str, rows: &[Value]) -> Result<HashSet<String>, String> {
    let mut keep = HashSet::new();
    if table == "entries" {
        let mut stmt = conn
            .prepare(
                "INSERT INTO entries(path, folder, name, rating, flag, label, captured_at, edited, json)
                 VALUES (?1,?2,?3,?4,?5,?6,?7,?8,?9)
                 ON CONFLICT(path) DO UPDATE SET
                   folder=excluded.folder, name=excluded.name, rating=excluded.rating,
                   flag=excluded.flag, label=excluded.label, captured_at=excluded.captured_at,
                   edited=excluded.edited, json=excluded.json",
            )
            .map_err(|e| e.to_string())?;
        for row in rows {
            let (id, folder, name, rating, flag, label, captured_at, edited, text) = entry_columns(row)?;
            if id.is_empty() { continue; }
            keep.insert(id.clone());
            stmt.execute(params![id, folder, name, rating, flag, label, captured_at, edited, text])
                .map_err(|e| e.to_string())?;
        }
    } else {
        let mut stmt = conn
            .prepare(&format!(
                "INSERT INTO {table}({key}, json) VALUES (?1,?2) ON CONFLICT({key}) DO UPDATE SET json=excluded.json"
            ))
            .map_err(|e| e.to_string())?;
        for row in rows {
            let id = string(row, key);
            if id.is_empty() { continue; }
            keep.insert(id.clone());
            let text = serde_json::to_string(row).map_err(|e| e.to_string())?;
            stmt.execute(params![id, text]).map_err(|e| e.to_string())?;
        }
    }
    Ok(keep)
}

fn put_meta(conn: &Connection, key: &str, value: Value) -> Result<(), String> {
    conn.execute(
        "INSERT INTO meta(key, value) VALUES (?1,?2) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        params![key, value.to_string()],
    )
    .map_err(|e| e.to_string())?;
    Ok(())
}

fn save_into(conn: &mut Connection, catalog: &Value) -> Result<(), String> {
    create_schema(conn)?;
    let tx = conn.transaction().map_err(|e| e.to_string())?;
    let keep = upsert_rows(&tx, "entries", "path", array(catalog, "entries"))?;
    delete_missing(&tx, "entries", "path", &keep)?;
    let keep = upsert_rows(&tx, "folders", "path", array(catalog, "folders"))?;
    delete_missing(&tx, "folders", "path", &keep)?;
    let keep = upsert_rows(&tx, "collections", "id", array(catalog, "collections"))?;
    delete_missing(&tx, "collections", "id", &keep)?;
    let keep = upsert_rows(&tx, "smart_collections", "id", array(catalog, "smartCollections"))?;
    delete_missing(&tx, "smart_collections", "id", &keep)?;
    put_meta(&tx, "version", catalog.get("version").cloned().unwrap_or_else(|| json!(1)))?;
    put_meta(&tx, "lastView", catalog.get("lastView").cloned().unwrap_or_else(|| json!("library")))?;
    put_meta(&tx, "lastSelection", catalog.get("lastSelection").cloned().unwrap_or(Value::Null))?;
    put_meta(&tx, "updatedAt", catalog.get("updatedAt").cloned().unwrap_or_else(|| json!(0)))?;
    tx.commit().map_err(|e| e.to_string())
}

fn upsert_entries_into(conn: &mut Connection, entries: &[Value], updated_at: i64) -> Result<(), String> {
    if !schema_ready(conn)? {
        return Err("catalog database is not initialized".into());
    }
    create_schema(conn)?;
    let tx = conn.transaction().map_err(|e| e.to_string())?;
    upsert_rows(&tx, "entries", "path", entries)?;
    put_meta(&tx, "updatedAt", json!(updated_at))?;
    tx.commit().map_err(|e| e.to_string())
}

fn delete_entries_from(conn: &mut Connection, paths: &[String], updated_at: i64) -> Result<(), String> {
    if !schema_ready(conn)? {
        return Err("catalog database is not initialized".into());
    }
    create_schema(conn)?;
    let tx = conn.transaction().map_err(|e| e.to_string())?;
    {
        let mut stmt = tx.prepare("DELETE FROM entries WHERE path = ?1").map_err(|e| e.to_string())?;
        for path in paths {
            if path.is_empty() { continue; }
            stmt.execute(params![path]).map_err(|e| e.to_string())?;
        }
    }
    put_meta(&tx, "updatedAt", json!(updated_at))?;
    tx.commit().map_err(|e| e.to_string())
}

/// Selection by persisted metadata. A cursor is the last path of the
/// previous page; reuse it only with the same filters.
#[derive(Default, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CatalogQuery {
    folder: Option<String>,
    rating_min: Option<u32>,
    flag: Option<String>,
    label: Option<String>,
    edited_only: Option<bool>,
    collection_id: Option<String>,
    after: Option<String>,
    limit: Option<u32>,
}

#[derive(Default, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CatalogPage {
    entries: Vec<Value>,
    next_cursor: Option<String>,
}

fn query_entries(conn: &Connection, q: &CatalogQuery) -> Result<CatalogPage, String> {
    let limit = q.limit.unwrap_or(200);
    if !(1..=1000).contains(&limit) { return Err("catalog query limit must be 1–1000".into()); }
    if q.rating_min.is_some_and(|rating| rating > 5) { return Err("catalog rating must be 0–5".into()); }
    let flag_filter = match q.flag.as_deref() {
        Some(raw) => Some(normalize_flag(Some(raw)).ok_or_else(|| "invalid catalog flag filter".to_string())?),
        None => None,
    };
    let label_filter = match q.label.as_deref() {
        Some(raw) => Some(normalize_label(Some(raw)).ok_or_else(|| "invalid catalog label filter".to_string())?),
        None => None,
    };
    if !ensure_read_schema(conn)? { return Ok(CatalogPage::default()); }

    // SQLite's lower() only folds ASCII. Match the catalogue model for
    // Windows paths without altering case-sensitive storage.
    let flags = FunctionFlags::SQLITE_UTF8 | FunctionFlags::SQLITE_DETERMINISTIC;
    conn.create_scalar_function("catalog_key", 1, flags, |ctx| {
        Ok(ctx.get::<String>(0)?.to_lowercase())
    }).map_err(|e| e.to_string())?;
    conn.create_scalar_function("catalog_folder_contains", 2, flags, |ctx| {
        let folder = ctx.get::<String>(0)?.to_lowercase();
        let entry = ctx.get::<String>(1)?.to_lowercase();
        let descendant = |separator: char| entry.strip_prefix(&folder).is_some_and(|rest| rest.starts_with(separator));
        Ok(entry == folder || ((folder.ends_with('/') || folder.ends_with('\\')) && entry.starts_with(&folder))
            || (!folder.ends_with('/') && !folder.ends_with('\\') && descendant('\\'))
            || (!folder.ends_with('/') && descendant('/')))
    }).map_err(|e| e.to_string())?;

    // Page on the indexed original path, not OFFSET. Folder, rating, flag,
    // label, edited and collection filters evaluate on indexed SQL columns.
    let mut sql = String::from("SELECT e.path, e.json FROM entries e WHERE e.path > ?1 AND json_valid(e.json)");
    let mut args: Vec<SqlValue> = vec![SqlValue::Text(q.after.clone().unwrap_or_default())];
    let mut push_arg = |v: SqlValue| -> usize {
        args.push(v);
        args.len()
    };

    if let Some(folder) = &q.folder {
        let idx = push_arg(SqlValue::Text(folder.clone()));
        sql.push_str(&format!(" AND catalog_folder_contains(?{idx}, e.folder)"));
    }
    if let Some(rating) = q.rating_min.filter(|r| *r > 0) {
        let idx = push_arg(SqlValue::Integer(i64::from(rating)));
        sql.push_str(&format!(" AND e.rating >= ?{idx}"));
    }
    if let Some(flag) = flag_filter {
        let idx = push_arg(SqlValue::Text(flag.to_string()));
        sql.push_str(&format!(" AND e.flag = ?{idx}"));
    }
    if let Some(label) = label_filter {
        let idx = push_arg(SqlValue::Text(label.to_string()));
        sql.push_str(&format!(" AND e.label = ?{idx}"));
    }
    if q.edited_only == Some(true) {
        sql.push_str(" AND e.edited = 1");
    }
    if let Some(collection_id) = &q.collection_id {
        let idx = push_arg(SqlValue::Text(collection_id.clone()));
        sql.push_str(&format!(
            " AND catalog_key(e.path) IN (
                SELECT catalog_key(member.value) FROM collections c,
                  json_each(CASE WHEN json_valid(c.json) THEN c.json ELSE '{{}}' END, '$.paths') AS member
                WHERE c.id = ?{idx} AND member.type = 'text')"
        ));
    }
    let limit_idx = push_arg(SqlValue::Integer(i64::from(limit + 1)));
    sql.push_str(&format!(" ORDER BY e.path LIMIT ?{limit_idx}"));
    let mut stmt = conn.prepare(&sql).map_err(|e| e.to_string())?;
    let rows = stmt
        .query_map(params_from_iter(args.iter()), |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)))
        .map_err(|e| e.to_string())?;
    let mut page = CatalogPage::default();
    let mut last_path = None;
    for row in rows {
        let (path, text) = row.map_err(|e| e.to_string())?;
        if page.entries.len() == limit as usize { page.next_cursor = last_path; break; }
        page.entries.push(serde_json::from_str(&text).map_err(|e| e.to_string())?);
        last_path = Some(path);
    }
    Ok(page)
}

#[tauri::command]
pub async fn catalog_db_load(app: AppHandle, limit: Option<usize>, after_row: Option<i64>) -> Result<Option<Value>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let conn = open(&app)?;
        match limit {
            None => load_from(&conn),
            Some(limit) if (1..=1000).contains(&limit) && after_row.unwrap_or(0) >= 0 => {
                load_page(&conn, limit, after_row.unwrap_or(0))
            }
            Some(_) => Err("catalog snapshot limit must be 1–1000 with a nonnegative cursor".into()),
        }
    }).await.map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn catalog_db_save(app: AppHandle, catalog: Value) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || {
        let mut conn = open(&app)?;
        save_into(&mut conn, &catalog)
    }).await.map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn catalog_db_upsert_entries(app: AppHandle, entries: Vec<Value>, updated_at: i64) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || {
        let mut conn = open(&app)?;
        upsert_entries_into(&mut conn, &entries, updated_at)
    }).await.map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn catalog_db_delete_entries(app: AppHandle, paths: Vec<String>, updated_at: i64) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || {
        let mut conn = open(&app)?;
        delete_entries_from(&mut conn, &paths, updated_at)
    }).await.map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn catalog_db_query(app: AppHandle, query: CatalogQuery) -> Result<CatalogPage, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let conn = open(&app)?;
        query_entries(&conn, &query)
    }).await.map_err(|e| e.to_string())?
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample(count: usize) -> Value {
        let entries: Vec<Value> = (0..count).map(|i| json!({
            "path": format!("/photos/{i}.ARW"),
            "name": format!("{i}.ARW"),
            "folder": "/photos",
            "size": 10 + i,
            "mtimeMs": i,
            "importedAt": i,
            "rating": 0,
            "flag": "none",
            "keywords": [],
            "edited": false,
            "thumb": false,
        })).collect();
        json!({
            "version": 1, "folders": [{ "path": "/photos", "addedAt": 1 }],
            "entries": entries, "collections": [], "smartCollections": [],
            "lastView": "library", "lastSelection": null, "updatedAt": 1,
        })
    }

    #[test]
    fn an_empty_database_is_not_ready() {
        let conn = Connection::open_in_memory().unwrap();
        assert!(load_from(&conn).unwrap().is_none());
        assert!(load_page(&conn, 2, 0).unwrap().is_none());
    }

    #[test]
    fn snapshot_pages_keep_catalogue_order_and_do_not_repeat_metadata() {
        let mut conn = Connection::open_in_memory().unwrap();
        let catalog = sample(4);
        save_into(&mut conn, &catalog).unwrap();
        let first = load_page(&conn, 2, 0).unwrap().unwrap();
        assert_eq!(first["entries"], json!(catalog["entries"].as_array().unwrap()[..2]));
        assert_eq!(first["folders"], catalog["folders"]);
        let after = first["nextRow"].as_i64().unwrap();
        let last = load_page(&conn, 2, after).unwrap().unwrap();
        assert_eq!(last["entries"], json!(catalog["entries"].as_array().unwrap()[2..]));
        assert_eq!(last["nextRow"], Value::Null);
        assert!(last.get("folders").is_none());
    }

    #[test]
    fn round_trips_ten_thousand_entries() {
        let mut conn = Connection::open_in_memory().unwrap();
        let catalog = sample(10_000);
        save_into(&mut conn, &catalog).unwrap();
        let back = load_from(&conn).unwrap().unwrap();
        let entries = back["entries"].as_array().unwrap();
        assert_eq!(entries.len(), 10_000);
        assert_eq!(entries[0]["path"], "/photos/0.ARW");
        assert_eq!(entries[9_999]["path"], "/photos/9999.ARW");
        assert_eq!(back["folders"].as_array().unwrap().len(), 1);
        assert_eq!(back["lastView"], "library");
    }

    #[test]
    fn queries_folder_rating_and_collection_with_a_stable_cursor() {
        let mut conn = Connection::open_in_memory().unwrap();
        let mut catalog = sample(6);
        for (i, (path, folder, rating)) in [
            ("/Älbum/a.ARW", "/Älbum", 3),
            ("/Älbum/b.ARW", "/Älbum", 5),
            ("/Älbum/day/c.ARW", "/Älbum/day", 4),
            ("/Älbum/d.ARW", "/Älbum", 2),
            ("/ÄlbumExtra/e.ARW", "/ÄlbumExtra", 5),
            ("/Älbum/f.ARW", "/Älbum", 5),
        ].iter().enumerate() {
            catalog["entries"][i]["path"] = json!(path);
            catalog["entries"][i]["folder"] = json!(folder);
            catalog["entries"][i]["rating"] = json!(rating);
        }
        catalog["collections"] = json!([{"id": "keep", "paths": [
            "/älbum/a.arw", "/älbum/b.arw", "/älbum/day/c.arw",
            "/älbum/d.arw", "/älbumextra/e.arw", "/älbum/day/c.arw"
        ]}]);
        save_into(&mut conn, &catalog).unwrap();

        let page = query_entries(&conn, &CatalogQuery {
            folder: Some("/älbum".into()), rating_min: Some(3), collection_id: Some("keep".into()),
            limit: Some(2), ..Default::default()
        }).unwrap();
        assert_eq!(page.entries.len(), 2);
        assert_eq!(page.entries[0]["path"], "/Älbum/a.ARW");
        assert_eq!(page.entries[1]["path"], "/Älbum/b.ARW");
        let page = query_entries(&conn, &CatalogQuery {
            folder: Some("/Älbum".into()), rating_min: Some(3), collection_id: Some("keep".into()),
            limit: Some(2), after: page.next_cursor, ..Default::default()
        }).unwrap();
        assert_eq!(page.entries.len(), 1);
        assert_eq!(page.entries[0]["path"], "/Älbum/day/c.ARW");
        assert_eq!(page.next_cursor, None);
    }

    #[test]
    fn bounds_a_page_and_returns_nothing_for_an_unknown_collection() {
        let mut conn = Connection::open_in_memory().unwrap();
        assert!(query_entries(&conn, &CatalogQuery::default()).unwrap().entries.is_empty());
        save_into(&mut conn, &sample(10_000)).unwrap();
        let page = query_entries(&conn, &CatalogQuery { limit: Some(3), ..Default::default() }).unwrap();
        assert_eq!(page.entries.len(), 3);
        assert_eq!(page.next_cursor, Some("/photos/10.ARW".into()));
        for q in [
            CatalogQuery { limit: Some(0), ..Default::default() },
            CatalogQuery { limit: Some(1001), ..Default::default() },
            CatalogQuery { rating_min: Some(6), ..Default::default() },
        ] {
            assert!(query_entries(&conn, &q).is_err());
        }
        let page = query_entries(&conn, &CatalogQuery {
            collection_id: Some("none".into()), ..Default::default()
        }).unwrap();
        assert!(page.entries.is_empty());
        assert_eq!(page.next_cursor, None);
    }

    #[test]
    fn a_later_save_drops_rows_the_document_no_longer_names() {
        let mut conn = Connection::open_in_memory().unwrap();
        save_into(&mut conn, &sample(3)).unwrap();
        let mut smaller = sample(1);
        smaller["entries"] = json!([sample(1)["entries"][0].clone()]);
        save_into(&mut conn, &smaller).unwrap();
        let back = load_from(&conn).unwrap().unwrap();
        assert_eq!(back["entries"].as_array().unwrap().len(), 1);
    }

    #[test]
    fn migrates_v1_table_and_backfills_relational_columns() {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(
            "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
             INSERT INTO meta(key, value) VALUES ('schema_version', '1');
             CREATE TABLE entries (path TEXT PRIMARY KEY, folder TEXT NOT NULL, name TEXT NOT NULL, json TEXT NOT NULL);
             CREATE TABLE folders (path TEXT PRIMARY KEY, json TEXT NOT NULL);
             CREATE TABLE collections (id TEXT PRIMARY KEY, json TEXT NOT NULL);
             CREATE TABLE smart_collections (id TEXT PRIMARY KEY, json TEXT NOT NULL);",
        )
        .unwrap();
        let legacy_entry = json!({
            "path": "/photos/1.ARW",
            "name": "1.ARW",
            "folder": "/photos",
            "rating": 4,
            "flag": "pick",
            "label": "red",
            "capturedAt": "2026:12:04 10:00:00",
            "edited": true,
        });
        conn.execute(
            "INSERT INTO entries(path, folder, name, json) VALUES (?1, ?2, ?3, ?4)",
            params!["/photos/1.ARW", "/photos", "1.ARW", legacy_entry.to_string()],
        )
        .unwrap();

        let loaded = load_from(&conn).unwrap().unwrap();
        assert_eq!(loaded["entries"].as_array().unwrap().len(), 1);
        let page = query_entries(
            &conn,
            &CatalogQuery {
                rating_min: Some(4),
                flag: Some("pick".into()),
                label: Some("red".into()),
                edited_only: Some(true),
                ..Default::default()
            },
        )
        .unwrap();
        assert_eq!(page.entries.len(), 1);
        assert_eq!(page.entries[0]["path"], "/photos/1.ARW");
        let version: String = conn
            .query_row("SELECT value FROM meta WHERE key='schema_version'", [], |r| r.get(0))
            .unwrap();
        assert_eq!(version, "2");
    }

    #[test]
    fn upserts_and_deletes_entries_incrementally_and_filters_by_indexed_columns() {
        let mut conn = Connection::open_in_memory().unwrap();
        assert!(upsert_entries_into(&mut conn, &[], 10).is_err());

        save_into(&mut conn, &sample(1000)).unwrap();
        let updated = json!({
            "path": "/photos/42.ARW",
            "name": "42.ARW",
            "folder": "/photos",
            "size": 52,
            "mtimeMs": 42,
            "importedAt": 42,
            "rating": 5,
            "flag": "pick",
            "label": "blue",
            "keywords": ["street"],
            "edited": true,
            "thumb": true,
            "capturedAt": "2026:12:04 12:00:00",
            "title": "",
            "caption": ""
        });
        upsert_entries_into(&mut conn, &[updated], 9999).unwrap();

        let page = query_entries(
            &conn,
            &CatalogQuery {
                rating_min: Some(5),
                flag: Some("pick".into()),
                label: Some("blue".into()),
                edited_only: Some(true),
                ..Default::default()
            },
        )
        .unwrap();
        assert_eq!(page.entries.len(), 1);
        assert_eq!(page.entries[0]["path"], "/photos/42.ARW");
        assert!(query_entries(&conn, &CatalogQuery { flag: Some("bogus".into()), ..Default::default() }).is_err());
        assert!(query_entries(&conn, &CatalogQuery { label: Some("bogus".into()), ..Default::default() }).is_err());

        delete_entries_from(&mut conn, &["/photos/42.ARW".into()], 10000).unwrap();
        let back = load_from(&conn).unwrap().unwrap();
        assert_eq!(back["entries"].as_array().unwrap().len(), 999);
        assert_eq!(back["updatedAt"], 10000);
    }
}
