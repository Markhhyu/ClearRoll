// Compiled only in a temporary copy as a child of catalog_db.
use super::*;

fn assert_clean(conn: &Connection) {
    assert_eq!(
        conn.query_row("PRAGMA integrity_check", [], |r| r.get::<_, String>(0))
            .unwrap(),
        "ok"
    );
    let faults: i64 = conn
        .query_row("SELECT count(*) FROM pragma_foreign_key_check", [], |r| {
            r.get(0)
        })
        .unwrap();
    assert_eq!(faults, 0);
    assert_eq!(
        conn.query_row("PRAGMA journal_mode", [], |r| r.get::<_, String>(0))
            .unwrap(),
        "wal"
    );
}

#[test]
fn probe() {
    let action = std::env::var("TRIAL_STEP").unwrap();
    let root = std::env::current_dir().unwrap();
    assert_eq!(
        fs::read_to_string(root.join("synthetic.only")).unwrap(),
        "catalog-trial"
    );
    let path = root.join("catalog.sqlite");
    assert!(path.is_file() && !path.is_symlink());
    let mut conn = open_at(&path).unwrap();
    assert_clean(&conn);
    let mut doc = load_from(&conn).unwrap().unwrap();
    assert_eq!(schema_version(&conn).unwrap().as_deref(), Some("3"));
    assert!(has_film_index(&conn).unwrap());
    if action == "write" {
        let row = &mut doc["entries"][0];
        row["rating"] = json!(5);
        row["filmStock"] = json!("kodak_vision3_50d");
        upsert_entries_into(&mut conn, &[row.clone()], 2, 0).unwrap();
    } else if action == "rollback" {
        doc["entries"][0]["rating"] = json!(4);
        doc["entries"][0]["filmStock"] = json!("kodak_gold_200");
        doc["updatedAt"] = json!(3);
        save_into(&mut conn, &doc).unwrap();
    } else if action == "interrupt" {
        // Make the uncommitted writer spill real frames, then exit without
        // SQLite close, rollback, checkpoint, or Rust destructors.
        conn.execute_batch("PRAGMA wal_autocheckpoint=0; PRAGMA cache_size=8;")
            .unwrap();
        doc["entries"][0]["rating"] = json!(5);
        doc["entries"][0]["filmStock"] = json!("kodak_vision3_50d");
        upsert_entries_into(&mut conn, &[doc["entries"][0].clone()], 2, 0).unwrap();
        let committed = fs::metadata(root.join("catalog.sqlite-wal")).unwrap().len();
        assert!(committed > 32);
        conn.execute_batch("BEGIN IMMEDIATE;").unwrap();
        conn.execute(
            "UPDATE entries SET json=json_set(json, '$.rating', 1), rating=1",
            [],
        )
        .unwrap();
        conn.execute_batch("CREATE TABLE unfinished(payload BLOB); INSERT INTO unfinished VALUES(zeroblob(1048576));").unwrap();
        assert!(fs::metadata(root.join("catalog.sqlite-wal")).unwrap().len() > committed + 4096);
        std::process::exit(73);
    } else {
        assert_eq!(action, "read");
    }
    assert_clean(&conn);
    let loaded = load_from(&conn).unwrap().unwrap();
    assert_eq!(loaded["entries"].as_array().unwrap().len(), 2);
    let film = loaded["entries"][0]["filmStock"].as_str().unwrap();
    let q = CatalogQuery {
        film_stock: Some(film.to_owned()),
        rating_min: Some(4),
        ..Default::default()
    };
    assert_eq!(
        query_entries(&conn, &q).unwrap().entries,
        vec![loaded["entries"][0].clone()]
    );
    assert_eq!(
        conn.query_row(
            "SELECT count(*) FROM sqlite_master WHERE name='unfinished'",
            [],
            |r| r.get::<_, i64>(0)
        )
        .unwrap(),
        0
    );
    println!(
        "RECEIPT {}",
        json!({"sqlite":rusqlite::version(),"doc":loaded})
    );
}
