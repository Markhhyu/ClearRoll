//! Probe-only projection of a production catalogue page to raw path strings.
//!
//! Every page still comes from the untouched production `catalog_db_query`, so
//! the pool, schema, SQL, filters, ordering, look-ahead row, cursor and errors
//! are unchanged. This module only collects, in order, the string `path` of
//! each JSON-object entry without trimming, folding or de-duplicating. The
//! TypeScript side applies the `decodeCatalog` path semantics.

use super::*;

#[derive(Debug, Default, Serialize)]
#[serde(rename_all = "camelCase")]
pub(super) struct PathPage {
    pub(super) paths: Vec<String>,
    pub(super) next_cursor: Option<String>,
}

pub(super) fn query(
    db: &Path,
    pool: &Arc<CatalogDbPool>,
    q: CatalogQuery,
) -> Result<PathPage, String> {
    let page = catalog_db_query(db, pool, q)?;
    let paths = page
        .entries
        .iter()
        .filter_map(|entry| {
            entry
                .as_object()?
                .get("path")?
                .as_str()
                .map(str::to_owned)
        })
        .collect();
    Ok(PathPage {
        paths,
        next_cursor: page.next_cursor,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::catalog_db::CachedConn;
    use rusqlite::{params, Connection};

    fn memory_pool() -> (Arc<CatalogDbPool>, &'static Path) {
        let pool = Arc::new(CatalogDbPool::default());
        let path = Path::new(":memory:");
        *pool.inner.lock().unwrap() = Some(CachedConn {
            path: path.to_path_buf(),
            conn: Connection::open_in_memory().unwrap(),
        });
        (pool, path)
    }

    fn raw_pool(rows: &[(&str, &str)]) -> (Arc<CatalogDbPool>, &'static Path) {
        let (pool, path) = memory_pool();
        catalog_db_save(path, &pool, json!({"entries": []})).unwrap();
        pool.with_conn(path, |conn| {
            let mut stmt = conn
                .prepare("INSERT INTO entries(path, folder, name, json) VALUES (?1, '', '', ?2)")
                .map_err(|e| e.to_string())?;
            for (key, text) in rows {
                stmt.execute(params![key, text])
                    .map_err(|e| e.to_string())?;
            }
            Ok(())
        })
        .unwrap();
        (pool, path)
    }

    fn page_query(limit: u32, after: Option<&str>) -> CatalogQuery {
        let mut value = json!({"limit": limit});
        if let Some(after) = after {
            value["after"] = json!(after);
        }
        serde_json::from_value(value).unwrap()
    }

    #[test]
    fn projection_preserves_raw_paths_order_cursor_and_camel_case() {
        let (pool, path) = raw_pool(&[
            ("01", r#"{"path":"  C:\\Raw\\合成.ARW  "}"#),
            ("02", r#"{"path":"first","path":"last"}"#),
            ("03", r#"{"path":""}"#),
            ("04", r#"{"path":"   "}"#),
            ("05", r#"{"path":17}"#),
            ("06", r#"["C:\\not-object.ARW"]"#),
            ("07", r#"{"path":"C:\\Raw\\合成.ARW"}"#),
            ("08", r#"{"path":null}"#),
            ("09", r#"{"name":"missing-path"}"#),
            ("10", r#"{"path":"/(?=lookahead)(?!negative)/x.ARW"}"#),
        ]);
        let all = query(path, &pool, CatalogQuery::default()).unwrap();
        let expected = vec![
            "  C:\\Raw\\合成.ARW  ".to_string(),
            "last".to_string(),
            String::new(),
            "   ".to_string(),
            "C:\\Raw\\合成.ARW".to_string(),
            "/(?=lookahead)(?!negative)/x.ARW".to_string(),
        ];
        assert_eq!(all.paths, expected);
        assert_eq!(all.next_cursor, None);
        assert_eq!(
            serde_json::to_value(&all).unwrap(),
            json!({"paths": expected, "nextCursor": null})
        );

        let first = query(path, &pool, page_query(3, None)).unwrap();
        assert_eq!(
            serde_json::to_value(&first).unwrap(),
            json!({"paths": ["  C:\\Raw\\合成.ARW  ", "last", ""], "nextCursor": "03"})
        );
        let second = query(path, &pool, page_query(3, Some("03"))).unwrap();
        assert_eq!(second.paths, vec!["   "]);
        assert_eq!(second.next_cursor.as_deref(), Some("06"));
        let third = query(path, &pool, page_query(3, Some("06"))).unwrap();
        assert_eq!(third.paths, vec!["C:\\Raw\\合成.ARW"]);
        assert_eq!(third.next_cursor.as_deref(), Some("09"));
        let last = query(path, &pool, page_query(3, Some("09"))).unwrap();
        assert_eq!(last.paths, vec!["/(?=lookahead)(?!negative)/x.ARW"]);
        assert_eq!(last.next_cursor, None);
    }

    #[test]
    fn duplicate_json_keys_use_last_value_without_trim_or_fold() {
        let (pool, path) = raw_pool(&[
            ("01", r#"{"path":"first","path":"  second  "}"#),
            ("02", r#"{"path":"first","path":7}"#),
            ("03", r#"{"path":7,"path":"\u00c9\u00e9"}"#),
            ("04", r#"{"path":"dup","path":"dup"}"#),
        ]);
        let page = query(path, &pool, CatalogQuery::default()).unwrap();
        assert_eq!(page.paths, vec!["  second  ", "Éé", "dup"]);
        assert_eq!(page.next_cursor, None);
    }

    #[test]
    fn overflowing_1e999_propagates_production_error_and_evicts_pool() {
        let rows = [("01", r#"{"path":"/x.ARW","score":1e999}"#)];
        let (prod_pool, prod_path) = raw_pool(&rows);
        let expected = match catalog_db_query(prod_path, &prod_pool, CatalogQuery::default()) {
            Err(error) => error,
            Ok(_) => panic!("production must reject 1e999"),
        };
        let (pool, path) = raw_pool(&rows);
        let actual = query(path, &pool, CatalogQuery::default()).unwrap_err();
        assert_eq!(actual, expected);
        assert!(prod_pool.inner.lock().unwrap().is_none());
        assert!(pool.inner.lock().unwrap().is_none());
    }

    #[test]
    fn empty_visible_page_keeps_raw_strings_and_advances_sql_cursor() {
        let (pool, path) = raw_pool(&[
            ("01", r#"{"path":""}"#),
            ("02", r#"{"path":"   "}"#),
            ("03", r#"{"path":17}"#),
            ("04", r#"{"path":"/visible.ARW"}"#),
        ]);
        let page = query(path, &pool, page_query(2, None)).unwrap();
        assert_eq!(page.paths, vec!["", "   "]);
        assert_eq!(page.next_cursor.as_deref(), Some("02"));
        let next = query(path, &pool, page_query(2, Some("02"))).unwrap();
        assert_eq!(next.paths, vec!["/visible.ARW"]);
        assert_eq!(next.next_cursor, None);
    }

    #[test]
    fn invalid_json_is_skipped_and_missing_schema_returns_empty_page() {
        let (pool, path) = raw_pool(&[
            ("01", "{"),
            ("02", r#"{"path":"/ok.ARW"}"#),
            ("03", r#"{"path":"/after.ARW"}"#),
        ]);
        let page = query(path, &pool, page_query(1, None)).unwrap();
        assert_eq!(page.paths, vec!["/ok.ARW"]);
        assert_eq!(page.next_cursor.as_deref(), Some("02"));

        let (empty_pool, empty_path) = memory_pool();
        let empty = query(empty_path, &empty_pool, CatalogQuery::default()).unwrap();
        assert_eq!(
            serde_json::to_value(&empty).unwrap(),
            json!({"paths": [], "nextCursor": null})
        );
    }

    #[test]
    fn invalid_queries_match_production_errors_and_evict_pool() {
        let rows = [("01", r#"{"path":"/x.ARW"}"#)];
        let cases = [
            (json!({"limit": 0}), "catalog query limit must be 1–1000"),
            (json!({"limit": 1001}), "catalog query limit must be 1–1000"),
            (json!({"ratingMin": 6}), "catalog rating must be 0–5"),
            (json!({"iso": 0}), "catalog ISO must be positive and finite"),
            (json!({"flag": "bogus"}), "invalid catalog flag filter"),
            (json!({"label": "orange"}), "invalid catalog label filter"),
        ];
        for (raw, message) in cases {
            let (prod_pool, prod_path) = raw_pool(&rows);
            let expected = match catalog_db_query(
                prod_path,
                &prod_pool,
                serde_json::from_value(raw.clone()).unwrap(),
            ) {
                Err(error) => error,
                Ok(_) => panic!("production must reject the invalid query"),
            };
            assert_eq!(expected, message);
            let (pool, path) = raw_pool(&rows);
            let actual =
                query(path, &pool, serde_json::from_value(raw).unwrap()).unwrap_err();
            assert_eq!(actual, expected);
            assert!(prod_pool.inner.lock().unwrap().is_none());
            assert!(pool.inner.lock().unwrap().is_none());
        }
    }

    #[test]
    fn filters_are_forwarded_to_production_query() {
        let (pool, path) = memory_pool();
        catalog_db_save(
            path,
            &pool,
            json!({"entries": [
                {"path": "/photos/a.ARW", "flag": "pick"},
                {"path": "/photos/b.ARW", "flag": "reject"},
                {"path": "/photos/c.ARW", "flag": "pick"}
            ]}),
        )
        .unwrap();
        let page = query(
            path,
            &pool,
            serde_json::from_value(json!({"flag": "pick", "limit": 1})).unwrap(),
        )
        .unwrap();
        assert_eq!(page.paths, vec!["/photos/a.ARW"]);
        assert_eq!(page.next_cursor.as_deref(), Some("/photos/a.ARW"));
        let rest = query(
            path,
            &pool,
            serde_json::from_value(json!({
                "flag": "pick", "limit": 1, "after": "/photos/a.ARW"
            }))
            .unwrap(),
        )
        .unwrap();
        assert_eq!(rest.paths, vec!["/photos/c.ARW"]);
        assert_eq!(rest.next_cursor, None);
    }
}
