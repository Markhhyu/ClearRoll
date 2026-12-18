//! One invocation, one fresh synthetic database. No path or SQL arguments.
mod catalog_db;
use catalog_db::probe::response_trial::{self, Trial};
use std::{
    env, fs,
    io::{self, Read},
    path::Path,
};

fn real_dir(path: &Path) -> Result<(), String> {
    let meta = fs::symlink_metadata(path).map_err(|e| e.to_string())?;
    if !meta.is_dir() || meta.is_symlink() {
        return Err("unsafe directory".into());
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        if meta.file_attributes() & 0x400 != 0 {
            return Err("reparse point".into());
        }
    }
    Ok(())
}

fn execute() -> Result<(), String> {
    let args: Vec<_> = env::args().skip(1).collect();
    let [case, arm] = args.as_slice() else {
        return Err("expected case and arm".into());
    };
    let (trial, name) = match case.split_once('-') {
        Some(("path", name)) => (Some(Trial::Paths), name),
        Some(("scan", name)) => (Some(Trial::Scan), name),
        Some(("visit", name)) if name != "fixture" => (Some(Trial::Visits), name),
        _ => (None, case.as_str()),
    };
    let pair = trial.is_some() && name != "fixture";
    let valid_arm = if pair {
        matches!(arm.as_str(), "AB" | "BA")
    } else {
        matches!(arm.as_str(), "A" | "B")
    };
    if !matches!(
        name,
        "fixture" | "smoke" | "small" | "primary" | "sparse" | "cluster"
    ) || !valid_arm
    {
        return Err("invalid case or arm".into());
    }
    if cfg!(debug_assertions) && !matches!(name, "fixture" | "smoke") {
        return Err("timing requires release".into());
    }
    let exe = env::current_exe().map_err(|e| e.to_string())?;
    let parent = exe.parent().ok_or("missing parent")?;
    for p in parent.ancestors() {
        real_dir(p)?;
    }
    let dir = parent.join("catalog-synthetic");
    fs::create_dir(&dir).map_err(|_| "exclusive synthetic directory unavailable")?;
    real_dir(&dir)?;
    let db = dir.join("new.sqlite");
    // Exclusive reservation. An interrupted run leaves a conflict for inspection.
    fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&db)
        .map_err(|e| e.to_string())?;
    let result = if name == "fixture" {
        let mut input = Vec::new();
        io::stdin()
            .take(8_388_609)
            .read_to_end(&mut input)
            .map_err(|e| e.to_string())?;
        if input.len() > 8_388_608 {
            return Err("fixture too large".into());
        }
        if let Some(kind) = trial {
            response_trial::fixture(&db, arm == "B", &input, kind)?
        } else {
            catalog_db::fixture(&db, arm == "B", &input)?
        }
    } else if let Some(kind) = trial {
        response_trial::run(&db, arm, name, kind)?
    } else {
        catalog_db::probe::run(&db, arm == "B", case)?
    };
    real_dir(&dir)?;
    let meta = fs::symlink_metadata(&db).map_err(|e| e.to_string())?;
    if !meta.is_file() || meta.is_symlink() {
        return Err("unexpected database type".into());
    }
    fs::remove_file(db).map_err(|e| e.to_string())?;
    fs::remove_dir(dir).map_err(|e| e.to_string())?;
    println!("{result}");
    Ok(())
}

fn main() -> Result<(), String> {
    execute()
}
