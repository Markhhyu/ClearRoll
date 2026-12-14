//! catalog_db.rs - the library catalogue in SQLite.
//!
//! One row per entry/collection/folder, with the serializer's JSON kept beside
//! the columns a query needs (path, folder, name). `catalog_db_load` rebuilds
//! the same document the JSON store held; `catalog_db_save` upserts it in one
//! transaction and deletes rows the document no longer names.

use std::collections::HashSet;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use rusqlite::{
    functions::FunctionFlags, params, params_from_iter, types::Value as SqlValue, Connection,
    OptionalExtension,
};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use tauri::{AppHandle, State};

const SCHEMA_VERSION: &str = "3";
pub(crate) mod projects;

struct CachedConn {
    path: PathBuf,
    conn: Connection,
}

/// Persistent SQLite connection cache shared across catalog commands so queries
/// and incremental saves avoid reopening the database and re-running WAL/FK
/// pragmas on every Tauri invoke.
#[derive(Default)]
pub struct CatalogDbPool {
    inner: Mutex<Option<CachedConn>>,
    #[cfg(test)]
    open_count: std::sync::atomic::AtomicUsize,
}

impl CatalogDbPool {
    pub fn with_conn<T>(
        &self,
        path: &Path,
        f: impl FnOnce(&mut Connection) -> Result<T, String>,
    ) -> Result<T, String> {
        let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        let needs_open = match guard.as_ref() {
            Some(cached) => cached.path != path,
            None => true,
        };
        if needs_open {
            let conn = open_at(path)?;
            #[cfg(test)]
            self.open_count.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
            *guard = Some(CachedConn {
                path: path.to_path_buf(),
                conn,
            });
        }
        let result = {
            let cached = guard.as_mut().expect("connection just initialized");
            f(&mut cached.conn)
        };
        if result.is_err() {
            // Drop cached connection on failure so a deleted/corrupted file or
            // broken handle cleanly reconnects on the next command.
            *guard = None;
        }
        result
    }

    #[cfg(test)]
    fn opens(&self) -> usize {
        self.open_count.load(std::sync::atomic::Ordering::Relaxed)
    }
}

fn db_path(app: &AppHandle) -> Result<PathBuf, String> {
    let dir = crate::resolve_app_data_dir(app)?.join("Catalog");
    fs::create_dir_all(&dir).map_err(|e| format!("{}: {e}", dir.display()))?;
    Ok(dir.join("catalog.sqlite"))
}

fn open_at(path: &Path) -> Result<Connection, String> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| format!("{}: {e}", parent.display()))?;
    }
    let conn = Connection::open(path).map_err(|e| format!("{}: {e}", path.display()))?;
    conn.busy_timeout(Duration::from_millis(5_000))
        .map_err(|e| e.to_string())?;
    conn.pragma_update(None, "journal_mode", "WAL").map_err(|e| e.to_string())?;
    conn.pragma_update(None, "foreign_keys", "ON").map_err(|e| e.to_string())?;
    Ok(conn)
}

fn create_schema(conn: &Connection) -> Result<(), String> {
    if schema_version(conn)?.as_deref() == Some(SCHEMA_VERSION) && has_film_index(conn)? {
        return Ok(());
    }
    let tx = conn.unchecked_transaction().map_err(|e| e.to_string())?;
    migrate_schema(&tx)?;
    tx.commit().map_err(|e| e.to_string())
}

fn has_film_index(conn: &Connection) -> Result<bool, String> {
    conn.query_row(
        "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='index' AND name='entries_film_stock_path')",
        [], |row| row.get(0),
    ).map_err(|e| e.to_string())
}

fn migrate_schema(conn: &Connection) -> Result<(), String> {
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
        let mut stmt = conn.prepare("PRAGMA table_xinfo(entries)").map_err(|e| e.to_string())?;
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

    // Derive searchable values from the existing entry JSON without replacing
    // legacy rows or touching the original files. Indexes track every upsert.
    for (column, key, data_type) in [
        ("camera", "shooting.camera", "TEXT"),
        ("lens", "shooting.lens", "TEXT"),
        ("focal_mm", "shooting.focalMm", "REAL"),
        ("aperture", "shooting.aperture", "REAL"),
        ("shutter_seconds", "shooting.shutterSeconds", "REAL"),
        ("iso", "shooting.iso", "REAL"),
        ("file_format", "shooting.fileFormat", "TEXT"),
        ("film_stock", "filmStock", "TEXT"),
    ] {
        if existing_cols.contains(column) { continue; }
        let value = format!("json_extract(json, '$.{key}')");
        let valid = if data_type == "TEXT" { format!("typeof({value}) = 'text'") }
            else { format!("typeof({value}) IN ('real', 'integer') AND {value} > 0") };
        conn.execute_batch(&format!(
            "ALTER TABLE entries ADD COLUMN {column} {data_type} GENERATED ALWAYS AS
             (CASE WHEN json_valid(json) THEN CASE WHEN {valid} THEN {value} END END) VIRTUAL;",
        )).map_err(|e| e.to_string())?;
    }
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS entries_folder ON entries(folder);
         CREATE INDEX IF NOT EXISTS entries_rating ON entries(rating);
         CREATE INDEX IF NOT EXISTS entries_flag ON entries(flag);
         CREATE INDEX IF NOT EXISTS entries_label ON entries(label);
         CREATE INDEX IF NOT EXISTS entries_edited ON entries(edited);
         CREATE INDEX IF NOT EXISTS entries_captured_at ON entries(captured_at);
         CREATE INDEX IF NOT EXISTS entries_camera ON entries(camera);
         CREATE INDEX IF NOT EXISTS entries_lens_iso_path ON entries(lens, iso, path);
         CREATE INDEX IF NOT EXISTS entries_iso_path ON entries(iso, path);
         CREATE INDEX IF NOT EXISTS entries_focal_mm ON entries(focal_mm);
         CREATE INDEX IF NOT EXISTS entries_aperture ON entries(aperture);
         CREATE INDEX IF NOT EXISTS entries_shutter_seconds ON entries(shutter_seconds);
         CREATE INDEX IF NOT EXISTS entries_file_format ON entries(file_format);
         CREATE INDEX IF NOT EXISTS entries_film_stock_path ON entries(film_stock, path) WHERE film_stock IS NOT NULL;",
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
        Some(v) if v == SCHEMA_VERSION && has_film_index(conn)? => Ok(true),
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
        "agentRevision": projects::revision(conn)?,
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
    projects::check_revision(&tx, catalog["agentRevision"].as_u64().unwrap_or_default())?;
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

fn upsert_entries_into(conn: &mut Connection, entries: &[Value], updated_at: i64, revision: u64) -> Result<(), String> {
    if !schema_ready(conn)? {
        return Err("catalog database is not initialized".into());
    }
    create_schema(conn)?;
    let tx = conn.transaction().map_err(|e| e.to_string())?;
    projects::check_revision(&tx, revision)?;
    upsert_rows(&tx, "entries", "path", entries)?;
    put_meta(&tx, "updatedAt", json!(updated_at))?;
    tx.commit().map_err(|e| e.to_string())
}

fn delete_entries_from(conn: &mut Connection, paths: &[String], updated_at: i64, revision: u64) -> Result<(), String> {
    if !schema_ready(conn)? {
        return Err("catalog database is not initialized".into());
    }
    create_schema(conn)?;
    let tx = conn.transaction().map_err(|e| e.to_string())?;
    projects::check_revision(&tx, revision)?;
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
    lens: Option<String>,
    iso: Option<f64>,
    film_stock: Option<String>,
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
    if q.iso.is_some_and(|iso| !iso.is_finite() || iso <= 0.0) {
        return Err("catalog ISO must be positive and finite".into());
    }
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
        let key = |path: String| path.replace('\\', "/").trim_end_matches('/').to_lowercase();
        let folder = key(ctx.get(0)?);
        let entry = key(ctx.get(1)?);
        Ok(entry == folder || entry.strip_prefix(&folder).is_some_and(|rest| rest.starts_with('/')))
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
    if let Some(lens) = q.lens.as_ref().filter(|lens| !lens.is_empty()) {
        let idx = push_arg(SqlValue::Text(lens.clone()));
        sql.push_str(&format!(" AND e.lens = ?{idx}"));
    }
    if let Some(iso) = q.iso {
        let idx = push_arg(SqlValue::Real(iso));
        sql.push_str(&format!(" AND e.iso = ?{idx}"));
    }
    if let Some(film_stock) = q.film_stock.as_ref().filter(|stock| !stock.is_empty()) {
        let idx = push_arg(SqlValue::Text(film_stock.clone()));
        sql.push_str(&format!(" AND e.film_stock = ?{idx}"));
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
pub async fn catalog_db_load(
    app: AppHandle,
    pool: State<'_, Arc<CatalogDbPool>>,
    limit: Option<usize>,
    after_row: Option<i64>,
) -> Result<Option<Value>, String> {
    let pool = Arc::clone(&pool);
    tauri::async_runtime::spawn_blocking(move || {
        let path = db_path(&app)?;
        pool.with_conn(&path, |conn| {
            if !ensure_read_schema(conn)? { return Ok(None); }
            // Read the revision and rows from the same WAL snapshot.
            let tx = conn.transaction().map_err(|e| e.to_string())?;
            let mut page = match limit {
                None => load_from(&tx),
                Some(limit) if (1..=1000).contains(&limit) && after_row.unwrap_or(0) >= 0 => {
                    load_page(&tx, limit, after_row.unwrap_or(0))
                }
                Some(_) => Err("catalog snapshot limit must be 1–1000 with a nonnegative cursor".into()),
            }?;
            if let Some(row) = &mut page { row["agentRevision"] = json!(projects::revision(&tx)?); }
            Ok(page)
        })
    }).await.map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn catalog_db_save(
    app: AppHandle,
    pool: State<'_, Arc<CatalogDbPool>>,
    catalog: Value,
) -> Result<(), String> {
    let pool = Arc::clone(&pool);
    tauri::async_runtime::spawn_blocking(move || {
        let path = db_path(&app)?;
        pool.with_conn(&path, |conn| save_into(conn, &catalog))
    }).await.map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn catalog_db_upsert_entries(
    app: AppHandle,
    pool: State<'_, Arc<CatalogDbPool>>,
    entries: Vec<Value>,
    updated_at: i64,
    agent_revision: Option<u64>,
) -> Result<(), String> {
    let pool = Arc::clone(&pool);
    tauri::async_runtime::spawn_blocking(move || {
        let path = db_path(&app)?;
        pool.with_conn(&path, |conn| upsert_entries_into(conn, &entries, updated_at, agent_revision.unwrap_or_default()))
    }).await.map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn catalog_db_delete_entries(
    app: AppHandle,
    pool: State<'_, Arc<CatalogDbPool>>,
    paths: Vec<String>,
    updated_at: i64,
    agent_revision: Option<u64>,
) -> Result<(), String> {
    let pool = Arc::clone(&pool);
    tauri::async_runtime::spawn_blocking(move || {
        let path = db_path(&app)?;
        pool.with_conn(&path, |conn| delete_entries_from(conn, &paths, updated_at, agent_revision.unwrap_or_default()))
    }).await.map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn catalog_db_query(
    app: AppHandle,
    pool: State<'_, Arc<CatalogDbPool>>,
    query: CatalogQuery,
) -> Result<CatalogPage, String> {
    let pool = Arc::clone(&pool);
    tauri::async_runtime::spawn_blocking(move || {
        let path = db_path(&app)?;
        pool.with_conn(&path, |conn| query_entries(conn, &query))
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
    fn stale_gui_saves_cannot_replace_project_or_review_writes() {
        let mut conn = Connection::open_in_memory().unwrap();
        let catalog = sample(2);
        save_into(&mut conn, &catalog).unwrap();
        put_meta(&conn, "agentRevision", json!(1)).unwrap();
        assert!(save_into(&mut conn, &catalog).is_err());
        assert!(delete_entries_from(&mut conn, &["/photos/0.ARW".into()], 2, 0).is_err());
        let mut entry = catalog["entries"][0].clone();
        entry["rating"] = json!(5);
        assert!(upsert_entries_into(&mut conn, &[entry], 2, 0).is_err());
        let current = load_from(&conn).unwrap().unwrap();
        assert_eq!(current["agentRevision"], 1);
        assert_eq!(current["entries"], catalog["entries"]);
        save_into(&mut conn, &current).unwrap();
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
    fn folder_filters_match_mixed_windows_separators_at_subtree_boundaries() {
        let mut conn = Connection::open_in_memory().unwrap();
        let mut catalog = sample(4);
        for (row, folder) in catalog["entries"].as_array_mut().unwrap().iter_mut().zip([
            r"D:\Trips\Island", "d:/trips/Island/Day 1", r"D:\Trips\Island\Day 2", r"D:\Trips\Island Annex",
        ]) {
            row["folder"] = json!(folder);
        }
        save_into(&mut conn, &catalog).unwrap();
        let result = query_entries(&conn, &CatalogQuery { folder: Some(r"d:\TRIPS\ISLAND\".into()), ..Default::default() }).unwrap();
        assert_eq!(result.entries.len(), 3);
        assert!(!result.entries.iter().any(|row| row["folder"] == r"D:\Trips\Island Annex"));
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
        assert_eq!(version, "3");
    }

    #[test]
    fn migrates_v2_without_rewriting_catalog_entries() {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(
            "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
             INSERT INTO meta VALUES ('schema_version', '2');
             CREATE TABLE entries (
                path TEXT PRIMARY KEY, folder TEXT NOT NULL, name TEXT NOT NULL,
                rating INTEGER NOT NULL DEFAULT 0, flag TEXT NOT NULL DEFAULT 'none',
                label TEXT NOT NULL DEFAULT 'none', captured_at TEXT NOT NULL DEFAULT '',
                edited INTEGER NOT NULL DEFAULT 0, json TEXT NOT NULL
             );",
        ).unwrap();
        let original = r#" { "path":"/photos/a.ARW","rating":4,"future":{"keep":true} } "#;
        conn.execute(
            "INSERT INTO entries(path,folder,name,rating,json) VALUES ('/photos/a.ARW','/photos','a.ARW',4,?1)",
            [original],
        ).unwrap();
        assert!(ensure_read_schema(&conn).unwrap());
        assert_eq!(schema_version(&conn).unwrap().as_deref(), Some("3"));
        assert_eq!(conn.query_row("SELECT rowid, rating, json FROM entries", [], |row| {
            Ok((row.get::<_, i64>(0)?, row.get::<_, i64>(1)?, row.get::<_, String>(2)?))
        }).unwrap(), (1, 4, original.to_string()));
    }

    #[test]
    fn adds_the_film_index_to_an_existing_v3_catalog_and_tracks_upserts() {
        let mut conn = Connection::open_in_memory().unwrap();
        let mut catalog = sample(2);
        catalog["entries"][0]["filmStock"] = json!("kodak_gold_200");
        save_into(&mut conn, &catalog).unwrap();
        conn.execute_batch("DROP INDEX entries_film_stock_path; ALTER TABLE entries DROP COLUMN film_stock;").unwrap();
        let query = CatalogQuery { film_stock: Some("kodak_gold_200".into()), ..Default::default() };
        assert_eq!(query_entries(&conn, &query).unwrap().entries, vec![catalog["entries"][0].clone()]);
        catalog["entries"][0]["filmStock"] = Value::Null;
        upsert_entries_into(&mut conn, &catalog["entries"].as_array().unwrap()[..1], 2, 0).unwrap();
        assert!(query_entries(&conn, &query).unwrap().entries.is_empty());
    }

    #[test]
    fn filters_six_thousand_entries_by_indexed_lens_and_iso() {
        let mut conn = Connection::open_in_memory().unwrap();
        let mut catalog = sample(6000);
        for (index, row) in catalog["entries"].as_array_mut().unwrap().iter_mut().enumerate() {
            row["shooting"] = json!({
                "lens": if index % 4 == 0 { "FE 35mm F1.4 GM" } else { "FE 85mm F1.8" },
                "iso": if index % 5 == 0 { 800 } else { 100 },
                "camera": "Sony ILCE-7M4", "focalMm": 35, "aperture": 1.4,
                "shutterSeconds": 0.004, "fileFormat": "ARW",
            });
        }
        save_into(&mut conn, &catalog).unwrap();
        let q = serde_json::from_value(json!({ "lens": "FE 35mm F1.4 GM", "iso": 800, "limit": 500 })).unwrap();
        let plan: String = conn.query_row(
            "EXPLAIN QUERY PLAN SELECT path FROM entries WHERE lens = 'FE 35mm F1.4 GM' AND iso = 800 ORDER BY path",
            [], |row| row.get(3),
        ).unwrap();
        assert!(plan.contains("entries_lens_iso_path"), "{plan}");
        let mut elapsed = Vec::new();
        for _ in 0..15 {
            let started = std::time::Instant::now();
            let page = query_entries(&conn, &q).unwrap();
            elapsed.push(started.elapsed());
            assert_eq!(page.entries.len(), 300);
            assert!(page.next_cursor.is_none());
            assert!(page.entries.iter().all(|row| {
                row["shooting"]["lens"] == "FE 35mm F1.4 GM" && row["shooting"]["iso"] == 800
            }));
        }
        elapsed.sort_unstable();
        eprintln!("6000 catalog entries, 300 results: median {:?}, maximum {:?}", elapsed[7], elapsed[14]);
    }

    #[test]
    fn upserts_and_deletes_entries_incrementally_and_filters_by_indexed_columns() {
        let mut conn = Connection::open_in_memory().unwrap();
        assert!(upsert_entries_into(&mut conn, &[], 10, 0).is_err());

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
        upsert_entries_into(&mut conn, &[updated], 9999, 0).unwrap();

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

        delete_entries_from(&mut conn, &["/photos/42.ARW".into()], 10000, 0).unwrap();
        let back = load_from(&conn).unwrap().unwrap();
        assert_eq!(back["entries"].as_array().unwrap().len(), 999);
        assert_eq!(back["updatedAt"], 10000);
    }

    #[test]
    fn pool_reuses_one_connection_across_50_operations_and_reopens_on_path_switch() {
        let stamp = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("clearroll-catpool-{stamp}"));
        let db1 = dir.join("a").join("catalog.sqlite");
        let db2 = dir.join("b").join("catalog.sqlite");
        let pool = Arc::new(CatalogDbPool::default());

        pool.with_conn(&db1, |conn| save_into(conn, &sample(20))).unwrap();
        assert_eq!(pool.opens(), 1);

        // 50 concurrent/interleaved reads & upserts reuse the exact same SQLite connection.
        let mut handles = Vec::new();
        for t in 0..5 {
            let p = Arc::clone(&pool);
            let path = db1.clone();
            handles.push(std::thread::spawn(move || {
                for i in 0..10 {
                    let page = p
                        .with_conn(&path, |conn| query_entries(conn, &CatalogQuery::default()))
                        .unwrap();
                    assert_eq!(page.entries.len(), 20);
                    if i == 0 {
                        let entry = json!({
                            "path": format!("/photos/{t}.ARW"),
                            "name": format!("{t}.ARW"),
                            "folder": "/photos",
                            "size": 10 + t,
                            "mtimeMs": t,
                            "importedAt": t,
                            "rating": 4,
                            "flag": "pick",
                            "label": "none",
                            "keywords": [],
                            "edited": true,
                            "thumb": false,
                        });
                        p.with_conn(&path, |conn| upsert_entries_into(conn, &[entry], 2000 + t as i64, 0))
                            .unwrap();
                    }
                }
            }));
        }
        for h in handles {
            h.join().unwrap();
        }
        assert_eq!(pool.opens(), 1);

        // Switching to a second database path opens a fresh connection cleanly.
        pool.with_conn(&db2, |conn| save_into(conn, &sample(3))).unwrap();
        assert_eq!(pool.opens(), 2);
        let back2 = pool.with_conn(&db2, |conn| load_from(conn)).unwrap().unwrap();
        assert_eq!(back2["entries"].as_array().unwrap().len(), 3);
        assert_eq!(pool.opens(), 2);

        drop(pool);
        let _ = fs::remove_dir_all(&dir);
    }
}
