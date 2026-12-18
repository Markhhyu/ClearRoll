//! Compact responses only. Both arms retain the existing SQL and schema.
use super::*;
use std::io::{self, BufRead, Read, Write};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Patch {
    path: String,
    json: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Input {
    entries: Vec<Value>,
    collections: Vec<Value>,
    patches: Vec<Patch>,
    queries: Vec<Value>,
}

fn page(db: &Path, pool: &Arc<CatalogDbPool>, b: bool, q: CatalogQuery) -> Result<String, String> {
    if b {
        serde_json::to_string(&paths::query(db, pool, q)?)
    } else {
        serde_json::to_string(&catalog_db_query(db, pool, q)?)
    }
    .map_err(|e| e.to_string())
}

pub(crate) fn fixture(db: &Path, b: bool, input: &[u8]) -> Result<Value, String> {
    let f: Input = serde_json::from_slice(input).map_err(|e| e.to_string())?;
    if f.entries.len() > 4000
        || f.collections.len() > 64
        || f.patches.len() > 4000
        || f.queries.len() > 128
    {
        return Err("fixture count out of range".into());
    }
    let pool = Arc::new(CatalogDbPool::default());
    catalog_db_save(
        db,
        &pool,
        json!({"entries": f.entries, "collections": f.collections}),
    )?;
    pool.with_conn(db, |conn| {
        let tx = conn.transaction().map_err(|e| e.to_string())?;
        for p in f.patches {
            if tx
                .execute(
                    "UPDATE entries SET json=?1 WHERE path=?2",
                    [&p.json, &p.path],
                )
                .map_err(|e| e.to_string())?
                != 1
            {
                return Err("missing patch target".into());
            }
        }
        tx.commit().map_err(|e| e.to_string())
    })?;
    let mut replies = Vec::new();
    for query in f.queries {
        replies.push(match decode(&query).and_then(|q| page(db, &pool, b, q)) {
            Ok(s) => json!({"ok": serde_json::from_str::<Value>(&s).map_err(|e| e.to_string())?}),
            Err(error) => json!({"error":error}),
        });
    }
    Ok(Value::Array(replies))
}

fn emit(line: &str) -> Result<(), String> {
    let mut stdout = io::stdout().lock();
    writeln!(stdout, "{line}")
        .and_then(|()| stdout.flush())
        .map_err(|e| e.to_string())
}

fn image(db: &Path) -> Result<String, String> {
    if file_len(&wal_path(db)) != 0 {
        return Err("unexpected WAL".into());
    }
    let mut file = std::fs::File::open(db).map_err(|e| e.to_string())?;
    let mut hash = Sha256::new();
    let mut buf = vec![0; 65536];
    loop {
        let n = file.read(&mut buf).map_err(|e| e.to_string())?;
        if n == 0 {
            break;
        }
        hash.update(&buf[..n]);
    }
    Ok(hash.finalize().iter().map(|b| format!("{b:02x}")).collect())
}

pub(crate) fn run(db: &Path, order: &str, case: &str) -> Result<Value, String> {
    ensure_fresh_db_path(db)?;
    let spec = case_spec(case)?;
    let Fixture {
        catalog, pick_keys, ..
    } = build_fixture(case, &spec)?;
    catalog_db_save(db, &Arc::new(CatalogDbPool::default()), catalog)?;
    checkpoint_truncate(db)?;
    let initial = image(db)?;
    let deep = pick_keys.len() * 3 / 4 / PICK_PAGE * PICK_PAGE;
    let pages = pick_keys.len().div_ceil(PICK_PAGE);
    let first = json!({"flag":"pick","limit":PICK_PAGE});
    let later = json!({"flag":"pick","limit":PICK_PAGE,"after":pick_keys[deep-1]});
    let mut stdin = io::stdin().lock();
    for arm in order.chars() {
        let pool = Arc::new(CatalogDbPool::default());
        let schema = pool.with_conn(db, |conn| {
            if index_exists(conn, INDEX_NAME)? || !index_exists(conn, "entries_flag")? {
                return Err("wrong indexes".into());
            }
            conn.pragma_update(None, "query_only", true)
                .map_err(|e| e.to_string())?;
            schema_master_digest(conn)
        })?;
        let plan = [explain(db, &pool, &first)?, explain(db, &pool, &later)?];
        emit(
            &json!({"case":case,"arm":arm,"seed":SEED,"schema":schema,"image":initial,
            "rows":spec.rows,"picks":pick_keys.len(),"plan":plan,"sqlite":rusqlite::version()})
            .to_string(),
        )?;
        // Two warmup pages and a new walk. Requests come from the JS caller.
        for _ in 0..pages + 2 {
            let mut line = String::new();
            (&mut stdin)
                .take(4097)
                .read_line(&mut line)
                .map_err(|e| e.to_string())?;
            if line.len() > 4096 || !line.ends_with('\n') {
                return Err("missing or oversized request".into());
            }
            let q = serde_json::from_str(&line).map_err(|e| e.to_string())?;
            emit(&page(db, &pool, arm == 'B', q)?)?;
        }
        let mut ack = String::new();
        (&mut stdin)
            .take(6)
            .read_line(&mut ack)
            .map_err(|e| e.to_string())?;
        if ack != "done\n" {
            return Err("incomplete traversal".into());
        }
        if pool_cache_path(&pool).as_deref() != Some(db) {
            return Err("pool was evicted".into());
        }
        pool.with_conn(db, |conn| {
            if pragma_i64(conn, "query_only")? != 1 || conn.total_changes() != 0 {
                return Err("read-only check failed".into());
            }
            Ok(())
        })?;
        drop(pool);
        if image(db)? != initial {
            return Err("database changed".into());
        }
    }
    Ok(json!({"done":order,"image":initial}))
}
