//! Local stdin adapter for three generated files in an isolated test directory.
#![allow(dead_code)]
mod agent_files;
mod files;
mod source_revision;
mod workspace;
use serde_json::{Value, json};
use std::{
    env, fs,
    io::{self, BufRead},
};

fn main() {
    let root = env::current_dir().unwrap();
    assert!(root.join("private-test").is_file());
    let store = files::SidecarStore {
        dir: root.join("Sidecars"),
    };
    assert!(store.dir.is_dir() && !store.dir.is_symlink());
    let ws = workspace::Workspace::new(root.clone());
    let mut frozen = None;
    println!("{}", json!({"ready":true}));
    for line in io::stdin().lock().lines() {
        let req: Value = serde_json::from_str(&line.unwrap()).unwrap();
        let id = req["id"].as_str().unwrap();
        assert!(["A", "B", "C"].contains(&id));
        let p = root.join(format!("{id}.png"));
        assert!(p.is_file() && !p.is_symlink());
        let answer = (|| -> Result<Value, String> {
            if req["op"] == "take" {
                frozen = Some(ws.begin()?);
                return Ok(json!(true));
            }
            if req["op"] == "release" {
                ws.end(frozen.take().unwrap())?;
                return Ok(json!(true));
            }
            let _lease = ws.enter()?;
            if req["op"] == "read" {
                return ws.snapshot(&store, &p);
            }
            assert_eq!(req["op"], "write");
            let saved = ws.save(&store, &p, &req["raw"])?;
            assert_eq!(saved.path, store.path_for(&p));
            let actual: Value = serde_json::from_slice(&fs::read(&saved.path).unwrap()).unwrap();
            let s = ws.snapshot(&store, &p)?;
            assert_eq!(actual, s["raw"]);
            assert_eq!(s["token"], saved.token);
            Ok(s)
        })();
        match answer {
            Ok(value) => println!("{}", json!({"ok":value})),
            Err(e) => println!(
                "{}",
                json!({"error":if e.starts_with("EXTERNAL_EDIT_CONFLICT"){"stale"}else if e.starts_with("An application batch"){"busy"}else{"unexpected"}})
            ),
        }
    }
}
