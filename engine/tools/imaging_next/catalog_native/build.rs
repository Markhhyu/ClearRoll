//! Compile the actual catalogue implementation. Fail closed on upstream edits.
use sha2::{Digest, Sha256};
use std::{env, fs, path::PathBuf};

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

fn main() {
    let src = read(
        "catalog_db.rs",
        "430f52cca23ed22f90f2ca6fee02da4e73415a9437f7b1911c406d967a46cb06",
    );
    let projects = read(
        "catalog_db/projects.rs",
        "cecf2d8c2879b63076a719ffb3bf305e04f6f1673f8c10c6629282da8dbea5f8",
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
    // Duplicate only the production SQL builder for untimed EXPLAIN. No hook in hot code.
    let builder = &body[body.find("fn query_entries(").unwrap()
        ..body.find("let mut stmt = conn.prepare(&sql)").unwrap()];
    code.push_str(
        &builder
            .replace("fn query_entries(", "fn query_plan(")
            .replace("Result<CatalogPage, String>", "Result<Vec<String>, String>")
            .replace("Ok(CatalogPage::default())", "Ok(Vec::new())"),
    );
    code.push_str(r#"
        let mut stmt = conn.prepare(&format!("EXPLAIN QUERY PLAN {sql}")).map_err(|e| e.to_string())?;
        stmt.query_map(params_from_iter(args.iter()), |row| row.get(3))
            .map_err(|e|e.to_string())?.collect::<rusqlite::Result<Vec<String>>>().map_err(|e|e.to_string())
    }"#);
    fs::write(
        PathBuf::from(env::var_os("OUT_DIR").unwrap()).join("catalog.rs"),
        code,
    )
    .unwrap();
}
