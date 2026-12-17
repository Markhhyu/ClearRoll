use super::*;

#[test]
fn case_specs_are_frozen() {
    let smoke = case_spec("smoke").unwrap();
    assert_eq!(
        (smoke.rows, smoke.pick_percent, smoke.write_batch),
        (1500, 60, 60)
    );
    let small = case_spec("small").unwrap();
    assert_eq!(
        (small.rows, small.pick_percent, small.write_batch),
        (6000, 20, 300)
    );
    let primary = case_spec("primary").unwrap();
    assert_eq!(
        (primary.rows, primary.pick_percent, primary.write_batch),
        (100_000, 20, 1000)
    );
    let sparse = case_spec("sparse").unwrap();
    assert_eq!(
        (sparse.rows, sparse.pick_percent, sparse.write_batch),
        (100_000, 2, 1000)
    );
    let cluster = case_spec("cluster").unwrap();
    assert_eq!(
        (cluster.rows, cluster.pick_percent, cluster.write_batch),
        (100_000, 60, 1000)
    );
    assert!(cluster.clustered);
    assert!(!primary.clustered);
    assert!(case_spec("unknown").is_err());
}

#[test]
fn fixture_is_deterministic_with_exact_counts_and_shuffled_insertion() {
    let spec = case_spec("smoke").unwrap();
    let first = build_fixture("smoke", &spec).unwrap();
    let second = build_fixture("smoke", &spec).unwrap();
    assert_eq!(first.catalog, second.catalog);
    assert_eq!(first.initial_rows, 1500);
    assert_eq!(first.initial_picks, 900);
    assert_eq!(first.pick_keys.len(), 900);

    let entries = first.catalog["entries"].as_array().unwrap();
    assert_eq!(entries.len(), 1500);
    let insertion_paths: Vec<String> = entries
        .iter()
        .map(|entry| entry["path"].as_str().unwrap().to_string())
        .collect();
    let mut sorted = insertion_paths.clone();
    sorted.sort_by(|a, b| a.as_bytes().cmp(b.as_bytes()));
    assert_ne!(insertion_paths, sorted);
    assert_eq!(first.oracle.order, insertion_paths);

    let mut picks = 0;
    let mut rejects = 0;
    let mut nones = 0;
    let mut unicode_paths = 0;
    for entry in entries {
        match entry["flag"].as_str().unwrap() {
            "pick" => picks += 1,
            "reject" => rejects += 1,
            "none" => nones += 1,
            other => panic!("unexpected flag {other}"),
        }
        if entry["path"].as_str().unwrap().contains("合成") {
            unicode_paths += 1;
        }
        assert!(entry["futureField"]["precise"].is_number());
        assert!(entry["shooting"]["camera"].is_string());
    }
    assert_eq!(picks, 900);
    assert!(rejects > 0);
    assert!(nones > 0);
    assert!(unicode_paths > 0);
}

#[test]
fn fixture_dispersion_and_clustering_differ_in_path_order() {
    let smoke = build_fixture("smoke", &case_spec("smoke").unwrap()).unwrap();
    let smoke_flags: Vec<&str> = smoke
        .oracle
        .entries
        .values()
        .map(|row| row.flag.as_str())
        .collect();
    let first_chunk = smoke_flags[..500].iter().filter(|f| **f == "pick").count();
    let last_chunk = smoke_flags[1000..].iter().filter(|f| **f == "pick").count();
    assert!(first_chunk > 0 && last_chunk > 0);

    let cluster_spec = CaseSpec {
        rows: 1_000,
        pick_percent: 60,
        clustered: true,
        write_batch: 100,
    };
    let cluster = build_fixture("cluster", &cluster_spec).unwrap();
    let cluster_flags: Vec<&str> = cluster
        .oracle
        .entries
        .values()
        .map(|row| row.flag.as_str())
        .collect();
    assert_eq!(cluster_flags.len(), 1_000);
    assert_eq!(
        cluster_flags[..200]
            .iter()
            .filter(|f| **f == "pick")
            .count(),
        0
    );
    assert_eq!(
        cluster_flags[800..]
            .iter()
            .filter(|f| **f == "pick")
            .count(),
        0
    );
    assert_eq!(
        cluster_flags[200..800]
            .iter()
            .filter(|f| **f == "pick")
            .count(),
        600
    );
}

#[test]
fn oracle_query_pagination_matches_independent_order_and_cursors() {
    let smoke = build_fixture("smoke", &case_spec("smoke").unwrap()).unwrap();
    let oracle = &smoke.oracle;
    let query = json!({"flag": "pick", "limit": 500});
    let (page1, cursor1) = oracle.query_page(&query).unwrap();
    assert_eq!(page1.len(), 500);
    assert_eq!(cursor1.as_deref(), Some(smoke.pick_keys[499].as_str()));
    assert_eq!(page1[0], oracle.entries[&smoke.pick_keys[0]].value);

    // Walk the whole filtered set using the oracle itself and verify boundaries.
    let mut collected = Vec::new();
    let mut after: Option<String> = None;
    let mut pages = 0;
    loop {
        let mut q = query.clone();
        if let Some(cursor) = &after {
            q["after"] = json!(cursor);
        }
        let (entries, next) = oracle.query_page(&q).unwrap();
        pages += 1;
        collected.extend(entries);
        match next {
            Some(cursor) => {
                if let Some(previous) = &after {
                    assert!(cursor > *previous);
                }
                after = Some(cursor);
            }
            None => break,
        }
        if pages > 10 {
            panic!("pagination did not terminate");
        }
    }
    assert_eq!(pages, 2);
    assert_eq!(collected.len(), 900);
    for (index, path) in smoke.pick_keys.iter().enumerate() {
        assert_eq!(collected[index], oracle.entries[path].value);
    }

    let deep_index = ((smoke.pick_keys.len() * 3 / 4) / PICK_PAGE) * PICK_PAGE;
    assert_eq!(deep_index, 500);
    let deep_query =
        json!({"flag": "pick", "limit": 500, "after": smoke.pick_keys[deep_index - 1]});
    let (deep_page, deep_cursor) = oracle.query_page(&deep_query).unwrap();
    assert_eq!(deep_page.len(), 400);
    assert_eq!(deep_cursor, None);
    assert_eq!(deep_page[0], oracle.entries[&smoke.pick_keys[500]].value);

    for bad in [
        json!({"limit": 0}),
        json!({"limit": 1001}),
        json!({"ratingMin": 6}),
        json!({"flag": "bogus"}),
        json!({"label": "orange"}),
        json!({"iso": 0}),
    ] {
        assert!(
            oracle.query_page(&bad).is_err(),
            "accepted invalid query {bad}"
        );
    }
}

#[test]
fn oracle_snapshot_uses_rowid_order_and_handles_short_last_page() {
    let smoke = build_fixture("smoke", &case_spec("smoke").unwrap()).unwrap();
    let oracle = &smoke.oracle;
    let (first, next1) = oracle.snapshot_page_oracle(1000, 0).unwrap();
    assert_eq!(first.len(), 1000);
    assert_eq!(next1, Some(1000));
    for (index, entry) in first.iter().enumerate() {
        assert_eq!(entry, &oracle.entries[&oracle.order[index]].value);
    }
    let (second, next2) = oracle.snapshot_page_oracle(1000, next1.unwrap()).unwrap();
    assert_eq!(second.len(), 500);
    assert_eq!(next2, None);
    for (offset, entry) in second.iter().enumerate() {
        assert_eq!(entry, &oracle.entries[&oracle.order[1000 + offset]].value);
    }
    let path_sorted: Vec<&String> = oracle.entries.keys().collect();
    let first_500_paths: Vec<&str> = oracle.order[..500].iter().map(String::as_str).collect();
    let sorted_500_paths: Vec<&str> = path_sorted[..500].iter().map(|s| s.as_str()).collect();
    assert_ne!(first_500_paths, sorted_500_paths);
}

#[test]
fn oracle_filters_cover_folder_boundaries_collection_and_control() {
    let smoke = build_fixture("smoke", &case_spec("smoke").unwrap()).unwrap();
    let oracle = &smoke.oracle;

    let control = json!({"folder": "D:\\", "ratingMin": 3, "limit": 500});
    let filters = oracle.parse_filters(&control).unwrap();
    let expected_paths = oracle.matching_paths_for(&filters);
    let (page, cursor) = oracle.query_page(&control).unwrap();
    assert_eq!(page.len(), 500);
    assert!(cursor.is_some());
    assert_eq!(page[0], oracle.entries[expected_paths[0]].value);
    assert!(expected_paths.len() > 500);

    let subfolder = json!({"folder": "D:/synthetic/SMOKE/Roll-0001/", "limit": 1000});
    let sub_filters = oracle.parse_filters(&subfolder).unwrap();
    let sub_paths = oracle.matching_paths_for(&sub_filters);
    assert!(!sub_paths.is_empty());
    assert!(
        sub_paths
            .iter()
            .all(|path| oracle.entries[*path].folder_key == "d:/synthetic/smoke/roll-0001")
    );
    assert!(sub_paths.iter().all(|path| !path.contains("合成")));

    let collection = json!({"collectionId": "synthetic-keep", "limit": 1000});
    let (collection_page, _) = oracle.query_page(&collection).unwrap();
    assert!(!collection_page.is_empty());
    assert!(collection_page.len() <= 13);
    let unknown_collection = json!({"collectionId": "missing", "limit": 500});
    let (empty_page, empty_cursor) = oracle.query_page(&unknown_collection).unwrap();
    assert!(empty_page.is_empty());
    assert_eq!(empty_cursor, None);

    let labels = ["red", "yellow", "green", "blue", "purple"];
    for label in labels {
        let query = json!({"label": label, "limit": 1000});
        let filters = oracle.parse_filters(&query).unwrap();
        let expected = oracle.matching_paths_for(&filters).len();
        let (page, cursor) = oracle.query_page(&query).unwrap();
        assert_eq!(page.len(), expected.min(1000));
        assert_eq!(cursor.is_some(), expected > 1000);
    }
    let lens_query = json!({"lens": "FE 35mm F1.4 GM", "iso": 800, "limit": 1000});
    let lens_page = oracle.query_page(&lens_query).unwrap().0;
    assert!(!lens_page.is_empty());
    assert!(lens_page.iter().all(|entry| {
        entry["shooting"]["lens"] == "FE 35mm F1.4 GM" && entry["shooting"]["iso"] == 800
    }));
}

#[test]
fn full_document_and_load_page_validators_reject_tampering() {
    let smoke = build_fixture("smoke", &case_spec("smoke").unwrap()).unwrap();
    let oracle = &smoke.oracle;
    let mut meta = oracle.document_meta();
    meta["entries"] = Value::Array(
        oracle
            .order
            .iter()
            .map(|path| oracle.entries[path].value.clone())
            .collect(),
    );
    validate_full_doc(&meta, oracle).unwrap();

    let mut bad_rating = meta.clone();
    bad_rating["entries"][0]["rating"] = json!(99);
    assert!(validate_full_doc(&bad_rating, oracle).is_err());
    let mut bad_meta = meta.clone();
    bad_meta["updatedAt"] = json!(oracle.updated_at + 1);
    assert!(validate_full_doc(&bad_meta, oracle).is_err());
    let mut extra_key = meta.clone();
    extra_key["unexpected"] = json!(true);
    assert!(validate_full_doc(&extra_key, oracle).is_err());

    let (chunk, next_row) = oracle.snapshot_page_oracle(1000, 0).unwrap();
    let page = json!({
        "version": 1.0_f64,
        "folders": oracle.folders.clone(),
        "entries": chunk,
        "collections": oracle.collections.clone(),
        "smartCollections": oracle.smart_collections.clone(),
        "lastView": oracle.last_view.clone(),
        "lastSelection": oracle.last_selection.clone(),
        "updatedAt": oracle.updated_at,
        "agentRevision": oracle.agent_revision,
        "nextRow": next_row,
    });
    validate_load_page_value(&page, oracle, 1000, 0, "test").unwrap();

    let mut bad_next = page.clone();
    bad_next["nextRow"] = json!(999);
    assert!(validate_load_page_value(&bad_next, oracle, 1000, 0, "test").is_err());
    let mut bad_rev = page.clone();
    bad_rev["agentRevision"] = json!(7);
    assert!(validate_load_page_value(&bad_rev, oracle, 1000, 0, "test").is_err());
    let mut bad_entry = page.clone();
    bad_entry["entries"][0]["flag"] = json!("bogus");
    assert!(validate_load_page_value(&bad_entry, oracle, 1000, 0, "test").is_err());
    let mut bad_keys = page.clone();
    bad_keys["extra"] = json!(1);
    assert!(validate_load_page_value(&bad_keys, oracle, 1000, 0, "test").is_err());
}

#[test]
fn query_page_truth_checker_has_discriminating_counterexamples() {
    let smoke = build_fixture("smoke", &case_spec("smoke").unwrap()).unwrap();
    let first_query = json!({"flag": "pick", "limit": 500});
    let evidence = check_negative_control(&smoke.oracle, &first_query).unwrap();
    assert_eq!(evidence["injected"], json!(true));
    assert_eq!(evidence["wrong_order_rejected"], json!(true));
    assert_eq!(evidence["wrong_content_rejected"], json!(true));
    assert_eq!(evidence["wrong_cursor_rejected"], json!(true));
}

#[test]
fn canonical_json_is_order_independent_and_change_sensitive() {
    let a = json!({"a": 1, "b": [2, 3], "nested": {"x": true, "y": "✓"}});
    let b = json!({"nested": {"y": "✓", "x": true}, "b": [2, 3], "a": 1});
    assert_eq!(canonical_json(&a), canonical_json(&b));
    assert_eq!(canonical_sha(&a), canonical_sha(&b));
    let c = json!({"a": 1, "b": [2, 4], "nested": {"x": true, "y": "✓"}});
    assert_ne!(canonical_sha(&a), canonical_sha(&c));
    assert!(keys_match(
        &json!({"entries": [], "nextCursor": null}),
        &["entries", "nextCursor"]
    ));
    assert!(!keys_match(
        &json!({"entries": []}),
        &["entries", "nextCursor"]
    ));
    assert!(!keys_match(
        &json!({"entries": [], "nextCursor": null, "x": 1}),
        &["entries", "nextCursor"]
    ));
}
