//! Compile the actual catalogue implementation. Fail closed on upstream edits.
use sha2::{Digest, Sha256};
use std::{env, fs, path::PathBuf};

const SCHEMA_VERSION_LINE: &str = "const SCHEMA_VERSION: &str = \"3\";";
const SQL_FROM: &str = "FROM entries e WHERE ";
const FORCED_SQL_FROM: &str = "FROM entries e INDEXED BY sqlite_autoindex_entries_1 WHERE ";

fn read(file: &str, expected: &str) -> String {
    let path = format!("../../../../desktop/src-tauri/src/{file}");
    println!("cargo:rerun-if-changed={path}");
    let source = fs::read_to_string(path).unwrap().replace("\r\n", "\n");
    assert_eq!(
        Sha256::digest(source.as_bytes())
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect::<String>(),
        expected,
        "review {file} changes before updating the probe"
    );
    source
}

fn replace_once(source: &str, from: &str, to: &str, what: &str) -> String {
    let count = source.matches(from).count();
    assert_eq!(count, 1, "expected exactly one {what}, found {count}");
    source.replace(from, to)
}

fn slice_between<'a>(source: &'a str, from: &str, to: &str, what: &str) -> &'a str {
    let start = source
        .find(from)
        .unwrap_or_else(|| panic!("missing {what} start"));
    let end = source[start..]
        .find(to)
        .map(|offset| start + offset)
        .unwrap_or_else(|| panic!("missing {what} end"));
    &source[start..end]
}

fn forced_sql(source: &str) -> String {
    replace_once(
        source,
        SQL_FROM,
        FORCED_SQL_FROM,
        "production SQL FROM clause",
    )
}

fn query_forced_clone(body: &str) -> String {
    let source = slice_between(
        body,
        "fn query_entries(",
        "#[tauri::command]\npub async fn catalog_db_load(",
        "production query_entries function",
    );
    let renamed = replace_once(
        source,
        "fn query_entries(",
        "fn query_entries_forced(",
        "query_entries signature",
    );
    let clone = forced_sql(&renamed);
    assert!(
        clone.ends_with("Ok(page)\n}\n\n"),
        "unexpected query_entries end"
    );
    format!("#[allow(dead_code)]\n{clone}")
}

fn plan_variant(builder: &str, name: &str, forced: bool) -> String {
    let renamed = replace_once(
        builder,
        "fn query_entries(",
        &format!("fn {name}("),
        "query_entries signature",
    );
    let indexed = if forced {
        forced_sql(&renamed)
    } else {
        renamed
    };
    let retyped = replace_once(
        &indexed,
        "Result<CatalogPage, String>",
        "Result<Vec<String>, String>",
        "query_entries return type",
    );
    let mut out = format!(
        "#[allow(dead_code)]\n{}",
        replace_once(
            &retyped,
            "Ok(CatalogPage::default())",
            "Ok(Vec::new())",
            "query_entries empty page",
        )
    );
    out.push_str(
        r#"
        let mut stmt = conn.prepare(&format!("EXPLAIN QUERY PLAN {sql}")).map_err(|e| e.to_string())?;
        stmt.query_map(params_from_iter(args.iter()), |row| row.get(3))
            .map_err(|e|e.to_string())?.collect::<rusqlite::Result<Vec<String>>>().map_err(|e|e.to_string())
    }"#,
    );
    out.push('\n');
    out
}

fn parts_variant(builder: &str, name: &str, forced: bool) -> String {
    let renamed = replace_once(
        builder,
        "fn query_entries(",
        &format!("fn {name}("),
        "query_entries signature",
    );
    let indexed = if forced {
        forced_sql(&renamed)
    } else {
        renamed
    };
    let retyped = replace_once(
        &indexed,
        "Result<CatalogPage, String>",
        "Result<Option<(String, Vec<SqlValue>, u32)>, String>",
        "query_entries return type",
    );
    let mut out = format!(
        "#[allow(dead_code)]\n#[allow(clippy::type_complexity)]\n{}",
        replace_once(
            &retyped,
            "Ok(CatalogPage::default())",
            "Ok(None)",
            "query_entries empty page",
        )
    );
    out.push_str(
        r#"
        drop(push_arg);
        Ok(Some((sql, args, limit)))
    }"#,
    );
    out.push('\n');
    out
}

fn scanstatus_enabled() -> bool {
    let Ok(flags) = env::var("LIBSQLITE3_FLAGS") else {
        return false;
    };
    let mut enabled = false;
    for token in flags.split_whitespace() {
        let (define, name) = if let Some(rest) = token.strip_prefix("-D") {
            (true, rest.split('=').next().unwrap_or(""))
        } else if let Some(rest) = token.strip_prefix("-U") {
            (false, rest)
        } else if token.starts_with("SQLITE_") {
            (true, token)
        } else {
            continue;
        };
        if name == "SQLITE_ENABLE_STMT_SCANSTATUS" {
            enabled = define;
        }
    }
    enabled
}

fn main() {
    let src = read(
        "catalog_db.rs",
        "430f52cca23ed22f90f2ca6fee02da4e73415a9437f7b1911c406d967a46cb06",
    );
    let projects = read(
        "catalog_db/projects.rs",
        "cecf2d8c2879b63076a719ffb3bf305e04f6f1673f8c10c6629282da8dbea5f8",
    );
    assert!(
        src.contains(SCHEMA_VERSION_LINE),
        "review SCHEMA_VERSION before updating the probe"
    );
    let revision = &projects
        [projects.find("type Result").unwrap()..projects.find("#[tauri::command]").unwrap()];
    let revision = revision.replace("type Entries = HashMap<String, Value>;", "");
    // Keep pool, commands (including the read transaction), schema and bindings intact.
    // Only substitute directory resolution, State, macros and blocking dispatch.
    let imports = &src[src.find("use std::").unwrap()..src.find("fn db_path(").unwrap()];
    let body = &src[src.find("fn open_at(").unwrap()..src.find("#[cfg(test)]\nmod tests").unwrap()];
    let mut code = format!("{imports}\n{body}")
        .replace("use tauri::{AppHandle, State};", "")
        .replace(
            "pub(crate) mod projects;",
            &format!("mod projects {{use super::*; {revision}}}"),
        )
        .replace("#[tauri::command]\npub async fn", "pub fn")
        .replace("app: AppHandle", "app: &Path")
        .replace("Arc::clone(&pool)", "Arc::clone(pool)")
        .replace(
            "fn entry_columns(",
            "#[allow(clippy::type_complexity)] fn entry_columns(",
        )
        .replace(
            "pub fn catalog_db_delete_entries(",
            "#[allow(dead_code)] pub fn catalog_db_delete_entries(",
        )
        .replace("State<'_, Arc<CatalogDbPool>>", "&Arc<CatalogDbPool>")
        .replace("tauri::async_runtime::spawn_blocking(move || {", "{")
        .replace("let path = db_path(&app)?;", "let path = app.to_owned();")
        .replace("}).await.map_err(|e| e.to_string())?", "}");
    assert!(!code.contains("tauri::") && !code.contains("db_path("));
    // Clone the production builder for untimed EXPLAIN and diagnostics. Hot queries stay
    // untouched; B differs from A only by the index option in the FROM clause.
    let builder = slice_between(
        body,
        "fn query_entries(",
        "let mut stmt = conn.prepare(&sql)",
        "production query_entries builder",
    );
    assert_eq!(
        body.matches(SQL_FROM).count(),
        1,
        "review production query SQL before updating the probe"
    );
    code.push_str(&plan_variant(builder, "query_plan", false));
    code.push_str(&plan_variant(builder, "query_plan_forced", true));
    code.push_str(&query_forced_clone(body));
    code.push_str(&parts_variant(builder, "query_parts", false));
    code.push_str(&parts_variant(builder, "query_parts_forced", true));
    assert!(!code.contains("tauri::") && !code.contains("db_path("));
    println!("cargo:rerun-if-env-changed=LIBSQLITE3_FLAGS");
    println!("cargo:rustc-check-cfg=cfg(stmt_scanstatus)");
    if scanstatus_enabled() {
        println!("cargo:rustc-cfg=stmt_scanstatus");
    }
    fs::write(
        PathBuf::from(env::var_os("OUT_DIR").unwrap()).join("catalog.rs"),
        code,
    )
    .unwrap();
}
