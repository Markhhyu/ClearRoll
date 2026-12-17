use super::*;

#[test]
fn command_rollback_and_eviction() -> Result<(), String> {
    // Populate only the in-memory cache. No filesystem path is submitted.
    let pool = Arc::new(CatalogDbPool::default());
    let path = Path::new(":memory:");
    *pool.inner.lock().unwrap() = Some(CachedConn {
        path: path.into(),
        conn: Connection::open_in_memory().unwrap(),
    });
    catalog_db_save(path, &pool, json!({"entries":[{"path":"a","flag":"pick"}]}))?;
    let q = json!({"flag":"pick","limit":500});
    let before = query_wire(path, &pool, &q)?;
    assert_eq!(before["entries"][0]["path"], "a");
    catalog_db_delete_entries(path, &pool, vec!["a".into()], 1, Some(0))?;
    assert_eq!(query_wire(path, &pool, &q)?["entries"], json!([]));
    catalog_db_upsert_entries(
        path,
        &pool,
        vec![json!({"path":"a","flag":"pick"})],
        2,
        Some(0),
    )?;
    assert_eq!(query_wire(path, &pool, &q)?, before);
    assert_eq!(pool.opens(), 0);
    assert!(catalog_db_delete_entries(path, &pool, vec!["a".into()], 3, Some(1)).is_err());
    assert!(pool.inner.lock().unwrap().is_none());
    Ok(())
}
