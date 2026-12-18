include!(concat!(env!("OUT_DIR"), "/catalog.rs"));

#[path = "paths.rs"]
mod paths;

#[path = "scan.rs"]
pub(crate) mod scan;

#[path = "probe.rs"]
pub(crate) mod probe;

const ADD_INDEX: &str = "CREATE INDEX entries_flag_path ON entries(flag,path)";

fn decode<T: serde::de::DeserializeOwned>(args: &Value) -> Result<T, String> {
    serde_json::from_value(args.clone()).map_err(|e| e.to_string())
}

fn response<T: Serialize>(value: T) -> Result<Value, String> {
    let bytes = serde_json::to_vec(&value).map_err(|e| e.to_string())?;
    serde_json::from_slice(&bytes).map_err(|e| e.to_string())
}

fn query_wire(db: &Path, pool: &Arc<CatalogDbPool>, args: &Value) -> Result<Value, String> {
    response(catalog_db_query(db, pool, decode(args)?)?)
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Load {
    limit: Option<usize>,
    after_row: Option<i64>,
}

fn load_wire(db: &Path, pool: &Arc<CatalogDbPool>, args: &Value) -> Result<Value, String> {
    let request: Load = decode(args)?;
    response(catalog_db_load(db, pool, request.limit, request.after_row)?)
}

fn explain(db: &Path, pool: &Arc<CatalogDbPool>, args: &Value) -> Result<Vec<String>, String> {
    pool.with_conn(db, |conn| query_plan(conn, &decode(args)?))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Fixture {
    entries: Vec<Value>,
    corrupt: Vec<String>,
    queries: Vec<Value>,
    loads: Vec<Value>,
}

pub(crate) fn fixture(db: &Path, b: bool, input: &[u8]) -> Result<Value, String> {
    let f: Fixture = serde_json::from_slice(input).map_err(|e| e.to_string())?;
    if f.entries.len() > 4000 || f.corrupt.len() > 4000 || f.queries.len() + f.loads.len() > 64 {
        return Err("fixture count out of range".into());
    }
    let pool = Arc::new(CatalogDbPool::default());
    catalog_db_save(db, &pool, json!({"entries":f.entries}))?;
    pool.with_conn(db, |conn| {
        if b {
            conn.execute_batch(ADD_INDEX).map_err(|e| e.to_string())?;
        }
        for path in f.corrupt {
            if conn
                .execute("UPDATE entries SET json='{' WHERE path=?1", [path])
                .map_err(|e| e.to_string())?
                != 1
            {
                return Err("missing corruption target".into());
            }
        }
        Ok(())
    })?;
    let wrap = |result: Result<Value, String>| match result {
        Ok(value) => json!({"ok":value}),
        Err(error) => json!({"error":error}),
    };
    let queries: Vec<_> = f
        .queries
        .iter()
        .map(|q| wrap(query_wire(db, &pool, q)))
        .collect();
    let loads: Vec<_> = f
        .loads
        .iter()
        .map(|q| wrap(load_wire(db, &pool, q)))
        .collect();
    Ok(json!({"queries":queries,"loads":loads}))
}

#[cfg(test)]
#[path = "tests.rs"]
mod tests;
