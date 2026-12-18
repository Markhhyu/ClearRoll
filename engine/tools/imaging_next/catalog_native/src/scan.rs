//! Guarded research probe for CR-65F-SCAN-80D7.
//!
//! Only the strict pick-only query shape (`flag == "pick"` with every other
//! filter `Option` unset; `after` and `limit` remain arbitrary) may select the
//! generated forced primary-key scan. Everything else, and every A request,
//! calls the untouched production `catalog_db_query`. The forced query is a
//! clone of the locked production builder with only the index option changed;
//! it never falls back to A when `sqlite_autoindex_entries_1` is missing.
//!
//! Hot queries (this module's `query` and the generated query functions) carry
//! no instrumentation. `diagnose` is a separate path built from the generated
//! production SQL/argument parts and reports statement counters plus separate
//! prepare, step/fetch and serde decode nanosecond timings. In builds where
//! `build.rs` detected `LIBSQLITE3_FLAGS=-DSQLITE_ENABLE_STMT_SCANSTATUS`, it
//! also reports the first loop's exact NVISIT; otherwise `nVisit` is null.

#![allow(dead_code)]

use super::*;
use rusqlite::StatementStatus;
use std::time::Instant;

#[cfg(stmt_scanstatus)]
use rusqlite::config::DbConfig;

fn is_pick_only(q: &CatalogQuery) -> bool {
    q.flag.as_deref() == Some("pick")
        && q.folder.is_none()
        && q.rating_min.is_none()
        && q.label.is_none()
        && q.edited_only.is_none()
        && q.collection_id.is_none()
        && q.lens.is_none()
        && q.iso.is_none()
        && q.film_stock.is_none()
}

fn uses_forced_scan(q: &CatalogQuery, b: bool) -> bool {
    b && is_pick_only(q)
}

pub(crate) fn query(
    db: &Path,
    pool: &Arc<CatalogDbPool>,
    q: CatalogQuery,
    b: bool,
) -> Result<CatalogPage, String> {
    if uses_forced_scan(&q, b) {
        let pool = Arc::clone(pool);
        let path = db.to_owned();
        pool.with_conn(&path, |conn| query_entries_forced(conn, &q))
    } else {
        catalog_db_query(db, pool, q)
    }
}

pub(crate) fn plan(
    db: &Path,
    pool: &Arc<CatalogDbPool>,
    q: &CatalogQuery,
    b: bool,
) -> Result<Vec<String>, String> {
    pool.with_conn(db, |conn| {
        if uses_forced_scan(q, b) {
            query_plan_forced(conn, q)
        } else {
            query_plan(conn, q)
        }
    })
}

pub(crate) fn diagnose(
    db: &Path,
    pool: &Arc<CatalogDbPool>,
    q: &CatalogQuery,
    b: bool,
) -> Result<(CatalogPage, Value), String> {
    pool.with_conn(db, |conn| diagnose_conn(conn, q, uses_forced_scan(q, b)))
}

#[derive(Default)]
struct RawDiagnostics {
    page: CatalogPage,
    fullscan_step: i64,
    sort: i64,
    autoindex: i64,
    vm_step: i64,
    n_visit: Option<i64>,
    prepare_ns: u64,
    step_ns: u64,
    decode_ns: u64,
}

fn diagnostic_json(raw: &RawDiagnostics) -> Value {
    json!({
        "fullscanStep": raw.fullscan_step,
        "sort": raw.sort,
        "autoindex": raw.autoindex,
        "vmStep": raw.vm_step,
        "nVisit": raw.n_visit.map_or(Value::Null, |value| json!(value)),
        "prepareNs": raw.prepare_ns,
        "stepNs": raw.step_ns,
        "decodeNs": raw.decode_ns,
    })
}

fn diagnose_conn(
    conn: &Connection,
    q: &CatalogQuery,
    forced: bool,
) -> Result<(CatalogPage, Value), String> {
    let parts = if forced {
        query_parts_forced(conn, q)?
    } else {
        query_parts(conn, q)?
    };
    let Some((sql, args, limit)) = parts else {
        let raw = RawDiagnostics::default();
        let value = diagnostic_json(&raw);
        return Ok((raw.page, value));
    };

    #[cfg(stmt_scanstatus)]
    let previous_scanstatus = conn
        .db_config(DbConfig::SQLITE_DBCONFIG_STMT_SCANSTATUS)
        .map_err(|error| error.to_string())?;
    #[cfg(stmt_scanstatus)]
    if !previous_scanstatus {
        let enabled = conn
            .set_db_config(DbConfig::SQLITE_DBCONFIG_STMT_SCANSTATUS, true)
            .map_err(|error| error.to_string())?;
        if !enabled {
            return Err("failed to enable SQLITE_DBCONFIG_STMT_SCANSTATUS".into());
        }
    }

    let outcome = (|| -> Result<RawDiagnostics, String> {
        let mut page = CatalogPage::default();
        let mut last_path: Option<String> = None;

        let prepare_started = Instant::now();
        let mut stmt = conn.prepare(&sql).map_err(|error| error.to_string())?;
        let prepare_ns = prepare_started.elapsed().as_nanos() as u64;

        let mut step_ns = 0u64;
        let mut decode_ns = 0u64;
        let query_started = Instant::now();
        let mut rows = stmt
            .query(params_from_iter(args.iter()))
            .map_err(|error| error.to_string())?;
        step_ns = step_ns.saturating_add(query_started.elapsed().as_nanos() as u64);

        loop {
            let step_started = Instant::now();
            let next = rows.next().map_err(|error| error.to_string())?;
            step_ns = step_ns.saturating_add(step_started.elapsed().as_nanos() as u64);
            let Some(row) = next else {
                break;
            };
            let fetch_started = Instant::now();
            let path = row.get::<_, String>(0).map_err(|error| error.to_string())?;
            let text = row.get::<_, String>(1).map_err(|error| error.to_string())?;
            step_ns = step_ns.saturating_add(fetch_started.elapsed().as_nanos() as u64);
            if page.entries.len() == limit as usize {
                page.next_cursor = last_path;
                break;
            }
            let decode_started = Instant::now();
            let entry: Value = serde_json::from_str(&text).map_err(|error| error.to_string())?;
            decode_ns = decode_ns.saturating_add(decode_started.elapsed().as_nanos() as u64);
            page.entries.push(entry);
            last_path = Some(path);
        }
        drop(rows);

        let fullscan_step = i64::from(stmt.get_status(StatementStatus::FullscanStep));
        let sort = i64::from(stmt.get_status(StatementStatus::Sort));
        let autoindex = i64::from(stmt.get_status(StatementStatus::AutoIndex));
        let vm_step = i64::from(stmt.get_status(StatementStatus::VmStep));
        #[cfg(stmt_scanstatus)]
        let n_visit = Some(scan_nvisit(conn, &stmt, &sql)?);
        #[cfg(not(stmt_scanstatus))]
        let n_visit: Option<i64> = None;

        Ok(RawDiagnostics {
            page,
            fullscan_step,
            sort,
            autoindex,
            vm_step,
            n_visit,
            prepare_ns,
            step_ns,
            decode_ns,
        })
    })();

    #[cfg(stmt_scanstatus)]
    let restore_result = if previous_scanstatus {
        Ok(())
    } else {
        match conn.set_db_config(DbConfig::SQLITE_DBCONFIG_STMT_SCANSTATUS, false) {
            Ok(restored) if !restored => Ok(()),
            Ok(_) => Err("failed to restore SQLITE_DBCONFIG_STMT_SCANSTATUS".to_string()),
            Err(error) => Err(error.to_string()),
        }
    };
    #[cfg(stmt_scanstatus)]
    if let (true, Err(error)) = (outcome.is_ok(), restore_result) {
        return Err(error);
    }

    let raw = outcome?;
    let value = diagnostic_json(&raw);
    Ok((raw.page, value))
}

#[cfg(stmt_scanstatus)]
fn scan_nvisit(
    conn: &Connection,
    stmt: &rusqlite::Statement<'_>,
    sql: &str,
) -> Result<i64, String> {
    use rusqlite::ffi;
    use std::ffi::CStr;
    use std::os::raw::c_void;
    use std::ptr;

    debug_assert!(stmt.readonly(), "scanstatus requires a read-only statement");

    // Safety: `conn` is borrowed for this call, so its sqlite3 handle is live
    // and cannot be closed or accessed concurrently. `stmt` is borrowed, so
    // its prepared statement is still alive. We use sqlite3_next_stmt to find
    // the sole statement on this connection, verify there is no second
    // statement, and verify its SQL text matches `sql`; therefore the raw
    // pointer passed to sqlite3_stmt_scanstatus_v2 is provably this live
    // statement. SQLite keeps the SQL text alive for the statement lifetime.
    let db = unsafe { conn.handle() };
    if db.is_null() {
        return Err("scanstatus: null database handle".into());
    }
    let first = unsafe { ffi::sqlite3_next_stmt(db, ptr::null_mut()) };
    if first.is_null() {
        return Err("scanstatus: no prepared statement on connection".into());
    }
    if !unsafe { ffi::sqlite3_next_stmt(db, first) }.is_null() {
        return Err("scanstatus: multiple prepared statements on connection".into());
    }
    let actual_sql = unsafe { ffi::sqlite3_sql(first) };
    if actual_sql.is_null() {
        return Err("scanstatus: missing SQL text".into());
    }
    let actual = unsafe { CStr::from_ptr(actual_sql) }.to_bytes();
    if actual != sql.as_bytes() {
        return Err("scanstatus: prepared SQL mismatch".into());
    }

    let mut out: i64 = 0;
    let rc = unsafe {
        ffi::sqlite3_stmt_scanstatus_v2(
            first,
            0,
            ffi::SQLITE_SCANSTAT_NVISIT,
            0,
            (&mut out as *mut i64).cast::<c_void>(),
        )
    };
    if rc != 0 {
        return Err(format!("scanstatus NVISIT failed with code {rc}"));
    }
    if out < 0 {
        return Err("scanstatus NVISIT unavailable for first loop".into());
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::catalog_db::CachedConn;
    use rusqlite::{Connection, params};
    use std::collections::BTreeSet;

    fn memory_pool() -> (Arc<CatalogDbPool>, &'static Path) {
        let pool = Arc::new(CatalogDbPool::default());
        let path = Path::new(":memory:");
        *pool.inner.lock().unwrap() = Some(CachedConn {
            path: path.to_path_buf(),
            conn: Connection::open_in_memory().unwrap(),
        });
        (pool, path)
    }

    fn query_from(value: Value) -> CatalogQuery {
        serde_json::from_value(value).unwrap()
    }

    fn page_value(page: &CatalogPage) -> Value {
        serde_json::to_value(page).unwrap()
    }

    fn page_wire(page: &CatalogPage) -> Result<Vec<u8>, String> {
        serde_json::to_vec(page).map_err(|error| error.to_string())
    }

    #[derive(Debug, PartialEq, Eq)]
    struct SchemaRow {
        kind: String,
        name: String,
        table: String,
        sql: Option<String>,
    }

    fn schema_snapshot(path: &Path, pool: &Arc<CatalogDbPool>) -> Result<Vec<SchemaRow>, String> {
        pool.with_conn(path, |conn| {
            let mut stmt = conn
                .prepare("SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name")
                .map_err(|error| error.to_string())?;
            let rows = stmt
                .query_map([], |row| {
                    Ok(SchemaRow {
                        kind: row.get(0)?,
                        name: row.get(1)?,
                        table: row.get(2)?,
                        sql: row.get(3)?,
                    })
                })
                .map_err(|error| error.to_string())?;
            rows.collect::<rusqlite::Result<Vec<_>>>()
                .map_err(|error| error.to_string())
        })
    }

    fn expect_err<T>(result: Result<T, String>) -> String {
        match result {
            Ok(_) => panic!("expected an error"),
            Err(error) => error,
        }
    }

    fn pick_query() -> CatalogQuery {
        query_from(json!({"flag": "pick"}))
    }

    fn seeded_pool() -> Result<(Arc<CatalogDbPool>, &'static Path), String> {
        let (pool, path) = memory_pool();
        let entries: Vec<Value> = (0..120)
            .map(|index| {
                json!({
                    "path": format!("/lib/{index:04}.ARW"),
                    "folder": "/lib",
                    "name": format!("{index:04}.ARW"),
                    "flag": if index % 2 == 0 { "pick" } else { "reject" },
                    "rating": index % 6,
                    "label": "none",
                    "edited": false,
                    "shooting": {"lens": "L", "iso": 100.0},
                    "filmStock": "F",
                })
            })
            .collect();
        catalog_db_save(path, &pool, json!({"entries": entries}))?;
        Ok((pool, path))
    }

    fn counterexample_pool() -> Result<(Arc<CatalogDbPool>, &'static Path), String> {
        let (pool, path) = memory_pool();
        catalog_db_save(path, &pool, json!({"entries": []}))?;
        pool.with_conn(path, |conn| {
            let mut stmt = conn
                .prepare(
                    "INSERT INTO entries(path, folder, name, flag, json)
                     VALUES (?1, ?2, ?3, 'pick', ?4)",
                )
                .map_err(|error| error.to_string())?;
            let rows: [(&str, SqlValue, &str); 4] = [
                ("a", SqlValue::Text("/x".into()), r#"{"path":"a"}"#),
                ("b", SqlValue::Text("/x".into()), r#"{"path":"b"}"#),
                ("c", SqlValue::Text("/y".into()), r#"{"path":"c"}"#),
                ("z", SqlValue::Blob(b"/y".to_vec()), r#"{"path":"z"}"#),
            ];
            for (key, folder, doc) in rows {
                stmt.execute(params![key, folder, key, doc])
                    .map_err(|error| error.to_string())?;
            }
            Ok(())
        })?;
        Ok((pool, path))
    }

    fn missing_index_pool() -> Result<(Arc<CatalogDbPool>, &'static Path), String> {
        let (pool, path) = memory_pool();
        pool.with_conn(path, |conn| {
            conn.execute_batch(
                "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                 CREATE TABLE entries (
                   path TEXT NOT NULL, folder TEXT NOT NULL, name TEXT NOT NULL,
                   rating INTEGER NOT NULL DEFAULT 0, flag TEXT NOT NULL DEFAULT 'none',
                   label TEXT NOT NULL DEFAULT 'none', captured_at TEXT NOT NULL DEFAULT '',
                   edited INTEGER NOT NULL DEFAULT 0, json TEXT NOT NULL);
                 CREATE INDEX entries_flag ON entries(flag);
                 CREATE INDEX entries_film_stock_path ON entries(flag);
                 INSERT INTO meta(key, value) VALUES ('schema_version', '3');
                 INSERT INTO entries(path, folder, name, flag, json)
                   VALUES ('a', '/x', 'a', 'pick', '{\"path\":\"a\"}');",
            )
            .map_err(|error| error.to_string())?;
            Ok(())
        })?;
        Ok((pool, path))
    }

    fn assert_diagnostic_integer(diag: &Value, key: &str) {
        let value = &diag[key];
        assert!(
            value.is_number() && value.as_i64().is_some(),
            "{key} must be an integer: {value}"
        );
        assert!(
            value.as_i64().unwrap() >= 0,
            "{key} must be nonnegative: {value}"
        );
    }

    #[test]
    fn strict_pick_only_target_guard() {
        assert!(uses_forced_scan(&pick_query(), true));
        assert!(!uses_forced_scan(&pick_query(), false));
        assert!(uses_forced_scan(
            &query_from(json!({"flag": "pick", "after": "/lib/0002.ARW", "limit": 1})),
            true
        ));
        for value in [
            json!({}),
            json!({"flag": "reject"}),
            json!({"flag": "PICK"}),
            json!({"flag": "pick", "folder": "/lib"}),
            json!({"flag": "pick", "ratingMin": 0}),
            json!({"flag": "pick", "label": "none"}),
            json!({"flag": "pick", "editedOnly": false}),
            json!({"flag": "pick", "collectionId": "c1"}),
            json!({"flag": "pick", "lens": ""}),
            json!({"flag": "pick", "iso": 100.0}),
            json!({"flag": "pick", "filmStock": ""}),
        ] {
            let q = query_from(value.clone());
            assert!(!is_pick_only(&q), "non-target query was eligible: {value}");
            assert!(!uses_forced_scan(&q, true));
        }
    }

    #[test]
    fn target_plan_is_forced_primary_key_range_scan() -> Result<(), String> {
        let (pool, path) = seeded_pool()?;
        let q = query_from(json!({"flag": "pick", "limit": 2}));
        let a_plan = plan(path, &pool, &q, false)?;
        let b_plan = plan(path, &pool, &q, true)?;
        assert!(
            a_plan.iter().any(|line| line.contains("entries_flag")),
            "A plan must use entries_flag: {a_plan:?}"
        );
        assert!(
            a_plan
                .iter()
                .any(|line| line.contains("USE TEMP B-TREE FOR ORDER BY")),
            "A plan must sort: {a_plan:?}"
        );
        assert_eq!(b_plan.len(), 1, "B plan must be one loop: {b_plan:?}");
        assert!(
            b_plan[0].contains("SEARCH e USING INDEX sqlite_autoindex_entries_1 (path>?)"),
            "B plan must force the primary-key range scan: {b_plan:?}"
        );
        assert!(
            !b_plan.iter().any(|line| line.contains("TEMP B-TREE")),
            "B plan must not sort: {b_plan:?}"
        );
        assert_eq!(plan(path, &pool, &q, false)?, a_plan);

        let after = query_from(json!({"flag": "pick", "after": "/lib/0002.ARW", "limit": 1}));
        let after_plan = plan(path, &pool, &after, true)?;
        assert!(after_plan[0].contains("sqlite_autoindex_entries_1"));

        for value in [
            json!({"flag": "pick", "folder": "/lib"}),
            json!({"flag": "pick", "ratingMin": 3}),
            json!({"flag": "pick", "ratingMin": 0}),
            json!({"flag": "pick", "label": "none"}),
            json!({"flag": "pick", "editedOnly": false}),
            json!({"flag": "pick", "collectionId": "c1"}),
            json!({"flag": "pick", "lens": ""}),
            json!({"flag": "pick", "iso": 100.0}),
            json!({"flag": "pick", "filmStock": ""}),
            json!({"flag": "reject"}),
            json!({}),
        ] {
            let non = query_from(value);
            assert_eq!(
                plan(path, &pool, &non, true)?,
                plan(path, &pool, &non, false)?,
                "non-target query must keep the default plan"
            );
        }
        let upper = query_from(json!({"flag": "PICK"}));
        assert_eq!(
            expect_err(plan(path, &pool, &upper, true)),
            expect_err(plan(path, &pool, &upper, false))
        );
        Ok(())
    }

    #[test]
    fn query_a_b_and_guarded_non_targets_match() -> Result<(), String> {
        let (pool, path) = seeded_pool()?;
        let schema_before = schema_snapshot(path, &pool)?;
        assert!(
            schema_before
                .iter()
                .any(|row| row.kind == "index" && row.name == "entries_flag"),
            "missing entries_flag index: {schema_before:?}"
        );
        assert!(
            schema_before
                .iter()
                .any(|row| { row.kind == "index" && row.name == "sqlite_autoindex_entries_1" }),
            "missing primary key autoindex: {schema_before:?}"
        );
        for value in [
            json!({"flag": "pick"}),
            json!({"flag": "pick", "limit": 5}),
            json!({"flag": "pick", "after": "/lib/0008.ARW", "limit": 4}),
            json!({"flag": "pick", "limit": 500}),
        ] {
            let a_plan_before = plan(path, &pool, &query_from(value.clone()), false)?;
            assert!(
                a_plan_before
                    .iter()
                    .any(|line| line.contains("entries_flag")),
                "A plan must keep entries_flag for {value}: {a_plan_before:?}"
            );
            let a_before = query(path, &pool, query_from(value.clone()), false)?;
            let b = query(path, &pool, query_from(value.clone()), true)?;
            let a_after = query(path, &pool, query_from(value.clone()), false)?;
            let expected = page_wire(&a_before)?;
            assert_eq!(
                page_wire(&b)?,
                expected,
                "A/B full response mismatch for {value}"
            );
            assert_eq!(
                page_wire(&a_after)?,
                expected,
                "A/B/A full response mismatch for {value}"
            );
            assert_eq!(
                plan(path, &pool, &query_from(value.clone()), false)?,
                a_plan_before,
                "A plan changed after A-B-A for {value}"
            );
            let b_plan = plan(path, &pool, &query_from(value.clone()), true)?;
            assert!(
                b_plan
                    .iter()
                    .any(|line| line.contains("sqlite_autoindex_entries_1")),
                "B plan must use the forced primary-key index for {value}: {b_plan:?}"
            );
            assert_eq!(
                schema_snapshot(path, &pool)?,
                schema_before,
                "schema or indexes changed after A-B-A for {value}"
            );
        }
        let non = query_from(json!({"flag": "pick", "ratingMin": 3, "limit": 5}));
        let a = query(path, &pool, non, false)?;
        let non = query_from(json!({"flag": "pick", "ratingMin": 3, "limit": 5}));
        let b = query(path, &pool, non, true)?;
        assert_eq!(page_value(&a), page_value(&b));
        let non = query_from(json!({"flag": "pick", "ratingMin": 3}));
        let a_default = query(
            path,
            &pool,
            query_from(json!({"flag": "pick", "ratingMin": 3})),
            false,
        )?;
        let (diag_a, diag_b) = (
            diagnose(path, &pool, &non, false)?,
            diagnose(path, &pool, &non, true)?,
        );
        assert_eq!(page_value(&diag_a.0), page_value(&a_default));
        assert_eq!(page_value(&diag_b.0), page_value(&a_default));
        assert_eq!(diag_a.1["sort"], diag_b.1["sort"]);
        Ok(())
    }

    #[test]
    fn unprotected_forced_scan_hides_late_blob_folder_error_but_guard_falls_back()
    -> Result<(), String> {
        let folder_query = || query_from(json!({"flag": "pick", "folder": "/x", "limit": 1}));

        let (pool, path) = counterexample_pool()?;
        let a_error = expect_err(catalog_db_query(path, &pool, folder_query()));
        assert!(!a_error.is_empty());

        let (pool, path) = counterexample_pool()?;
        let q = folder_query();
        let forced = pool.with_conn(path, |conn| super::super::query_entries_forced(conn, &q));
        let forced_page = forced?;
        assert_eq!(
            page_value(&forced_page),
            json!({"entries": [{"path": "a"}], "nextCursor": "a"})
        );

        let (pool, path) = counterexample_pool()?;
        let guarded = query(path, &pool, folder_query(), true);
        assert_eq!(expect_err(guarded), a_error);

        let (pool, path) = counterexample_pool()?;
        let diagnosed = diagnose(path, &pool, &folder_query(), true);
        assert_eq!(expect_err(diagnosed), a_error);

        let (pool, path) = counterexample_pool()?;
        let a_target = catalog_db_query(path, &pool, pick_query_with_limit())?;
        let (pool, path) = counterexample_pool()?;
        let b_target = query(path, &pool, pick_query_with_limit(), true)?;
        assert_eq!(page_value(&a_target), page_value(&b_target));
        assert_eq!(
            page_value(&b_target),
            json!({"entries": [{"path": "a"}], "nextCursor": "a"})
        );
        Ok(())
    }

    fn pick_query_with_limit() -> CatalogQuery {
        query_from(json!({"flag": "pick", "limit": 1}))
    }

    #[test]
    fn missing_primary_index_is_an_explicit_b_error_not_a_fallback() -> Result<(), String> {
        let expected = "no such index: sqlite_autoindex_entries_1".to_string();

        let (pool, path) = missing_index_pool()?;
        let a_page = catalog_db_query(path, &pool, pick_query_with_limit())?;
        assert_eq!(a_page.entries.len(), 1);
        assert!(!plan(path, &pool, &pick_query_with_limit(), false)?.is_empty());

        let (pool, path) = missing_index_pool()?;
        let b_error = expect_err(query(path, &pool, pick_query_with_limit(), true));
        assert_eq!(b_error, expected);

        let (pool, path) = missing_index_pool()?;
        let plan_error = plan(path, &pool, &pick_query_with_limit(), true).unwrap_err();
        assert_eq!(plan_error, expected);

        let (pool, path) = missing_index_pool()?;
        let diagnose_error = expect_err(diagnose(path, &pool, &pick_query_with_limit(), true));
        assert_eq!(diagnose_error, expected);
        Ok(())
    }

    #[test]
    fn diagnose_exposes_exact_fields_and_stage_counters() -> Result<(), String> {
        let (pool, path) = seeded_pool()?;
        let q = query_from(json!({"flag": "pick", "limit": 5}));
        let a_page = query(
            path,
            &pool,
            query_from(json!({"flag": "pick", "limit": 5})),
            false,
        )?;
        let b_page = query(
            path,
            &pool,
            query_from(json!({"flag": "pick", "limit": 5})),
            true,
        )?;
        assert_eq!(page_value(&a_page), page_value(&b_page));

        let (a_diag_page, a_diag) = diagnose(path, &pool, &q, false)?;
        let (b_diag_page, b_diag) = diagnose(path, &pool, &q, true)?;
        assert_eq!(page_value(&a_diag_page), page_value(&a_page));
        assert_eq!(page_value(&b_diag_page), page_value(&b_page));

        let expected_keys: BTreeSet<String> = [
            "fullscanStep",
            "sort",
            "autoindex",
            "vmStep",
            "nVisit",
            "prepareNs",
            "stepNs",
            "decodeNs",
        ]
        .into_iter()
        .map(str::to_string)
        .collect();
        for diag in [&a_diag, &b_diag] {
            let object = diag.as_object().ok_or("diagnostic is not an object")?;
            let keys: BTreeSet<String> = object.keys().cloned().collect();
            assert_eq!(keys, expected_keys);
            for key in [
                "fullscanStep",
                "sort",
                "autoindex",
                "vmStep",
                "prepareNs",
                "stepNs",
                "decodeNs",
            ] {
                assert_diagnostic_integer(diag, key);
            }
        }
        assert!(
            a_diag["sort"].as_i64().unwrap() >= 1,
            "A must report a sort: {a_diag}"
        );
        assert_eq!(
            b_diag["sort"].as_i64().unwrap(),
            0,
            "B must not sort: {b_diag}"
        );
        assert!(a_diag["vmStep"].as_i64().unwrap() > 0);
        assert!(b_diag["vmStep"].as_i64().unwrap() > 0);
        assert!(
            a_diag["vmStep"].as_i64().unwrap() > b_diag["vmStep"].as_i64().unwrap(),
            "A should do more VM work than early-stopping B: A={a_diag} B={b_diag}"
        );

        #[cfg(stmt_scanstatus)]
        {
            let a_n = a_diag["nVisit"]
                .as_i64()
                .ok_or("diagnostic build must report integer nVisit")?;
            let b_n = b_diag["nVisit"]
                .as_i64()
                .ok_or("diagnostic build must report integer nVisit")?;
            assert!(a_n > 0 && b_n > 0, "nVisit A={a_n} B={b_n}");
            assert!(a_n > b_n, "nVisit A={a_n} should exceed B={b_n}");
        }
        #[cfg(not(stmt_scanstatus))]
        {
            assert!(a_diag["nVisit"].is_null());
            assert!(b_diag["nVisit"].is_null());
        }
        Ok(())
    }

    #[test]
    fn diagnose_validates_and_propagates_query_errors() -> Result<(), String> {
        for value in [
            json!({"flag": "pick", "limit": 0}),
            json!({"flag": "pick", "limit": 1001}),
            json!({"flag": "pick", "ratingMin": 6}),
            json!({"flag": "reject", "label": "orange"}),
            json!({"flag": "pick", "iso": 0.0}),
        ] {
            let (pool, path) = seeded_pool()?;
            let expected = expect_err(query(path, &pool, query_from(value.clone()), false));
            let (pool, path) = seeded_pool()?;
            let actual = expect_err(diagnose(path, &pool, &query_from(value.clone()), true));
            assert_eq!(actual, expected, "diagnose error mismatch for {value}");
            let (pool, path) = seeded_pool()?;
            let plan_error = plan(path, &pool, &query_from(value), true).unwrap_err();
            assert_eq!(plan_error, expected);
        }
        Ok(())
    }

    #[test]
    fn diagnose_skips_invalid_json_and_matches_serde_errors_and_lookahead() -> Result<(), String> {
        let (pool, path) = seeded_pool()?;
        pool.with_conn(path, |conn| {
            conn.execute(
                "INSERT INTO entries(path, folder, name, flag, json)
                 VALUES ('/lib/0001-bad.ARW', '/lib', 'bad', 'pick', '{')",
                [],
            )
            .map_err(|error| error.to_string())?;
            Ok(())
        })?;
        let q = query_from(json!({"flag": "pick", "limit": 5}));
        let (a_page, a_diag) = diagnose(path, &pool, &q, false)?;
        let (b_page, b_diag) = diagnose(path, &pool, &q, true)?;
        assert_eq!(page_value(&a_page), page_value(&b_page));
        assert!(
            a_diag["sort"].as_i64().unwrap() > b_diag["sort"].as_i64().unwrap(),
            "A must sort and B must not: A={a_diag} B={b_diag}"
        );
        assert_eq!(a_page.entries.len(), 5);

        // SQLite json_valid accepts 1e999, but serde_json rejects it when parsed.
        let overflow_page = || query_from(json!({"flag": "pick", "limit": 5}));
        let (pool, path) = seeded_pool()?;
        pool.with_conn(path, |conn| {
            conn.execute(
                "UPDATE entries SET json = '{\"path\":\"/lib/0000.ARW\",\"n\":1e999}'
                 WHERE path = '/lib/0000.ARW'",
                [],
            )
            .map_err(|error| error.to_string())?;
            Ok(())
        })?;
        let a_error = expect_err(query(path, &pool, overflow_page(), false));
        let (pool, path) = seeded_pool()?;
        pool.with_conn(path, |conn| {
            conn.execute(
                "UPDATE entries SET json = '{\"path\":\"/lib/0000.ARW\",\"n\":1e999}'
                 WHERE path = '/lib/0000.ARW'",
                [],
            )
            .map_err(|error| error.to_string())?;
            Ok(())
        })?;
        let diag_error = expect_err(diagnose(
            path,
            &pool,
            &query_from(json!({"flag": "pick", "limit": 5})),
            true,
        ));
        assert_eq!(diag_error, a_error);

        // The limit+1 lookahead row is fetched but never serde-decoded.
        let (pool, path) = seeded_pool()?;
        pool.with_conn(path, |conn| {
            conn.execute(
                "UPDATE entries SET json = '{\"path\":\"/lib/0010.ARW\",\"n\":1e999}'
                 WHERE path = '/lib/0010.ARW'",
                [],
            )
            .map_err(|error| error.to_string())?;
            Ok(())
        })?;
        let q = query_from(json!({"flag": "pick", "limit": 5}));
        let (a_page, _) = diagnose(path, &pool, &q, false)?;
        let (b_page, _) = diagnose(path, &pool, &q, true)?;
        assert_eq!(page_value(&a_page), page_value(&b_page));
        assert_eq!(a_page.entries.len(), 5);
        assert_eq!(a_page.next_cursor.as_deref(), Some("/lib/0008.ARW"));
        Ok(())
    }

    #[test]
    fn missing_schema_returns_empty_page_with_zero_counters() -> Result<(), String> {
        let (pool, path) = memory_pool();
        let q = query_from(json!({"flag": "pick", "limit": 1}));
        for b in [false, true] {
            let page = query(
                path,
                &pool,
                query_from(json!({"flag": "pick", "limit": 1})),
                b,
            )?;
            assert_eq!(
                page_value(&page),
                json!({"entries": [], "nextCursor": null})
            );
            let (diag_page, diag) = diagnose(path, &pool, &q, b)?;
            assert_eq!(
                page_value(&diag_page),
                json!({"entries": [], "nextCursor": null})
            );
            for key in [
                "fullscanStep",
                "sort",
                "autoindex",
                "vmStep",
                "prepareNs",
                "stepNs",
                "decodeNs",
            ] {
                assert_eq!(diag[key], json!(0), "{key} must be zero without schema");
            }
            assert!(diag["nVisit"].is_null());
            assert!(plan(path, &pool, &q, b)?.is_empty());
        }
        Ok(())
    }
}
