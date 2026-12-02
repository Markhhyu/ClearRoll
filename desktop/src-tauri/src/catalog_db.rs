//! catalog_db.rs - the library catalogue in SQLite.
//!
//! One row per entry/collection/folder, with the serializer's JSON kept beside
//! the columns a query needs (path, folder, name). `catalog_db_load` rebuilds
//! the same document the JSON store held; `catalog_db_save` upserts it in one
//! transaction and deletes rows the document no longer names.

use std::collections::HashSet;
use std::fs;
use std::path::PathBuf;

use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};
use tauri::{AppHandle, Manager};

const SCHEMA_VERSION: &str = "1";

fn db_path(app: &AppHandle) -> Result<PathBuf, String> {
    let dir = app.path().app_data_dir().map_err(|e| e.to_string())?.join("Catalog");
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
           path TEXT PRIMARY KEY, folder TEXT NOT NULL, name TEXT NOT NULL, json TEXT NOT NULL);
         CREATE INDEX IF NOT EXISTS entries_folder ON entries(folder);
         CREATE TABLE IF NOT EXISTS folders (path TEXT PRIMARY KEY, json TEXT NOT NULL);
         CREATE TABLE IF NOT EXISTS collections (id TEXT PRIMARY KEY, json TEXT NOT NULL);
         CREATE TABLE IF NOT EXISTS smart_collections (id TEXT PRIMARY KEY, json TEXT NOT NULL);",
    )
    .map_err(|e| e.to_string())?;
    conn.execute(
        "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?1)",
        params![SCHEMA_VERSION],
    )
    .map_err(|e| e.to_string())?;
    Ok(())
}

fn schema_ready(conn: &Connection) -> Result<bool, String> {
    let exists: Option<String> = conn
        .query_row("SELECT name FROM sqlite_master WHERE type='table' AND name='meta'", [], |row| row.get(0))
        .optional()
        .map_err(|e| e.to_string())?;
    if exists.is_none() { return Ok(false); }
    let version: Option<String> = conn
        .query_row("SELECT value FROM meta WHERE key='schema_version'", [], |row| row.get(0))
        .optional()
        .map_err(|e| e.to_string())?;
    Ok(version.is_some())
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
    if !schema_ready(conn)? { return Ok(None); }
    create_schema(conn)?;
    let meta = |key: &str| -> Result<Option<String>, String> {
        conn.query_row("SELECT value FROM meta WHERE key=?1", params![key], |row| row.get(0)).optional().map_err(|e| e.to_string())
    };
    let version: f64 = meta("version")?.and_then(|v| serde_json::from_str::<Value>(&v).ok()).and_then(|v| v.as_f64()).unwrap_or(1.0);
    let last_view = meta("lastView")?.and_then(|v| serde_json::from_str::<Value>(&v).ok()).unwrap_or_else(|| json!("library"));
    let last_selection = meta("lastSelection")?.and_then(|v| serde_json::from_str::<Value>(&v).ok()).unwrap_or(Value::Null);
    let updated = meta("updatedAt")?.and_then(|v| serde_json::from_str::<Value>(&v).ok()).unwrap_or_else(|| json!(0));
    Ok(Some(json!({
        "version": version,
        "folders": column_json(conn, "folders")?,
        "entries": column_json(conn, "entries")?,
        "collections": column_json(conn, "collections")?,
        "smartCollections": column_json(conn, "smart_collections")?,
        "lastView": last_view,
        "lastSelection": last_selection,
        "updatedAt": updated,
    })))
}

fn upsert_rows(conn: &Connection, table: &str, key: &str, rows: &[Value]) -> Result<HashSet<String>, String> {
    let mut keep = HashSet::new();
    for row in rows {
        let id = string(row, key);
        if id.is_empty() { continue; }
        keep.insert(id.clone());
        let (folder, name) = if table == "entries" { (string(row, "folder"), string(row, "name")) } else { (String::new(), String::new()) };
        let text = serde_json::to_string(row).map_err(|e| e.to_string())?;
        if table == "entries" {
            conn.execute(
                "INSERT INTO entries(path, folder, name, json) VALUES (?1,?2,?3,?4)
                 ON CONFLICT(path) DO UPDATE SET folder=excluded.folder, name=excluded.name, json=excluded.json",
                params![id, folder, name, text],
            ).map_err(|e| e.to_string())?;
        } else {
            conn.execute(
                &format!("INSERT INTO {table}({key}, json) VALUES (?1,?2) ON CONFLICT({key}) DO UPDATE SET json=excluded.json"),
                params![id, text],
            ).map_err(|e| e.to_string())?;
        }
    }
    Ok(keep)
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
    let put = |key: &str, value: Value| -> Result<(), String> {
        tx.execute("INSERT INTO meta(key, value) VALUES (?1,?2) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            params![key, value.to_string()]).map_err(|e| e.to_string())?;
        Ok(())
    };
    put("version", catalog.get("version").cloned().unwrap_or_else(|| json!(1)))?;
    put("lastView", catalog.get("lastView").cloned().unwrap_or_else(|| json!("library")))?;
    put("lastSelection", catalog.get("lastSelection").cloned().unwrap_or(Value::Null))?;
    put("updatedAt", catalog.get("updatedAt").cloned().unwrap_or_else(|| json!(0)))?;
    tx.commit().map_err(|e| e.to_string())
}

#[tauri::command]
pub fn catalog_db_load(app: AppHandle) -> Result<Option<Value>, String> {
    let conn = open(&app)?;
    load_from(&conn)
}

#[tauri::command]
pub fn catalog_db_save(app: AppHandle, catalog: Value) -> Result<(), String> {
    let mut conn = open(&app)?;
    save_into(&mut conn, &catalog)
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
    fn a_later_save_drops_rows_the_document_no_longer_names() {
        let mut conn = Connection::open_in_memory().unwrap();
        save_into(&mut conn, &sample(3)).unwrap();
        let mut smaller = sample(1);
        smaller["entries"] = json!([sample(1)["entries"][0].clone()]);
        save_into(&mut conn, &smaller).unwrap();
        let back = load_from(&conn).unwrap().unwrap();
        assert_eq!(back["entries"].as_array().unwrap().len(), 1);
    }
}