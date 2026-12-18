//! Fixture replies are produced by the hot query. Only successful replies
//! have a second, instrumented execution. Require exact encoded equality.
use super::*;

pub(super) fn check(db: &Path, b: bool, queries: Vec<Value>) -> Result<Value, String> {
    checkpoint_truncate(db)?;
    let initial = image(db)?;
    let pool = Arc::new(CatalogDbPool::default());
    let indexes = pool.with_conn(db, |conn| {
        let mut stmt = conn
            .prepare("SELECT name FROM pragma_index_list('entries') ORDER BY name")
            .map_err(|e| e.to_string())?;
        stmt.query_map([], |row| row.get::<_, String>(0))
            .map_err(|e| e.to_string())?
            .collect::<rusqlite::Result<Vec<_>>>()
            .map_err(|e| e.to_string())
    })?;
    let mut replies = Vec::new();
    for args in queries {
        // An invalid query can evict the production connection.
        pool.with_conn(db, |conn| {
            conn.pragma_update(None, "query_only", true)
                .map_err(|e| e.to_string())
        })?;
        match decode(&args).and_then(|q| scan::query(db, &pool, q, b)) {
            Err(error) => replies.push(json!({"page":{"error":error},"plan":null,"counters":null})),
            Ok(page) => {
                let q = decode(&args)?;
                let plan = scan::plan(db, &pool, &q, b)?;
                let (diagnostic, s) = scan::diagnose(db, &pool, &q, b)?;
                let encoded = serde_json::to_vec(&page).map_err(|e| e.to_string())?;
                if encoded != serde_json::to_vec(&diagnostic).map_err(|e| e.to_string())? {
                    return Err("diagnostic changed page".into());
                }
                let value: Value = serde_json::from_slice(&encoded).map_err(|e| e.to_string())?;
                replies.push(json!({"page":{"ok":value},"plan":plan,"counters":{
                    "fullscanStep":s["fullscanStep"],"sort":s["sort"],
                    "autoindex":s["autoindex"],"vmStep":s["vmStep"]}}));
            }
        }
    }
    let changes = pool.with_conn(db, |conn| Ok(conn.total_changes()))?;
    drop(pool);
    // A failed final query evicts the connection and loses its change count.
    if changes != 0 || image(db)? != initial {
        return Err("scan fixture changed the database".into());
    }
    Ok(
        json!({"arm":if b {"B"}else{"A"},"sqlite":rusqlite::version(),
        "indexes":indexes,"totalChanges":changes,"replies":replies}),
    )
}
