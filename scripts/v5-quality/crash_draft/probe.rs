//! Test-only module for a single new photo and one draft stream per directory.
//! Never part of the shipped desktop. The ordinary sidecar writer remains authoritative.
use crate::{source_revision, test_data_root, AppState};
use rusqlite::{params, Connection, TransactionBehavior};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    fs,
    path::Path,
    time::{Duration, Instant},
};
use tauri::{AppHandle, Manager};

type ResultOf<T> = Result<T, String>;
fn err(e: impl std::fmt::Display) -> String {
    e.to_string()
}

// A timeout fails the trial. Absence of a signal is never treated as success.
pub fn barrier(root: &Path, event: &str) -> ResultOf<()> {
    fs::File::create_new(root.join(event)).map_err(err)?;
    let start = Instant::now();
    while !root.join(format!("release-{event}")).exists() {
        if start.elapsed() > Duration::from_secs(15) {
            return Err("probe timeout".into());
        }
        std::thread::sleep(Duration::from_millis(5));
    }
    Ok(())
}

fn identity(photo: &Path, record: &Path) -> ResultOf<Value> {
    let source = source_revision::read(photo).ok_or("missing source")?;
    let file = source_revision::read(record).ok_or("missing record")?;
    Ok(json!([photo, source, record, file]))
}

// The product stamp belongs to one process. Compare stable file identities
// around the read, then use the *current* stamp for a conditional write.
fn current(state: &AppState, image: &Path) -> ResultOf<(Value, Value)> {
    let record = state.sidecars.path_for(image);
    let before = identity(image, &record)?;
    let snap = state.workspace.snapshot(&state.sidecars, image)?;
    if before != identity(image, &record)? || snap["raw"].is_null() {
        return Err("unstable inputs".into());
    }
    Ok((
        json!([before, snap["token"]["base"]]),
        snap["token"].clone(),
    ))
}

fn run(app: AppHandle, image: String, action: String, arg: Value) -> ResultOf<Value> {
    let root = test_data_root().ok_or("isolated test root required")?;
    let path = Path::new(&image);
    if root.file_name() != Some("app".as_ref())
        || path.parent() != root.parent()
        || !matches!(
            path.file_name().and_then(|v| v.to_str()),
            Some("target.arw" | "reference.png")
        )
        || !root.join("study").is_file()
    {
        return Err("not a study copy".into());
    }
    // W10 only. Delay the service, never sleep inside the SQLite transaction.
    if action == "record" && root.join("slow").is_file() {
        std::thread::sleep(Duration::from_millis(35));
    }
    let state = app.state::<AppState>();
    let _lease = state.workspace.enter()?;
    let db = root.join("draft.sqlite");
    if action == "start" {
        fs::File::create_new(&db).map_err(err)?;
    } else if !db.is_file() {
        return Err("missing journal".into());
    }
    let mut con = Connection::open(db).map_err(err)?;
    con.busy_timeout(Duration::from_secs(2)).map_err(err)?;
    con.execute_batch("PRAGMA synchronous=FULL;").map_err(err)?;
    if action == "start" {
        let mode: String = con
            .query_row("PRAGMA journal_mode=WAL", [], |r| r.get(0))
            .map_err(err)?;
        if mode != "wal" {
            return Err("WAL unavailable".into());
        }
        let (base, _) = current(&state, path)?;
        con.execute_batch(
            "CREATE TABLE slot (id INTEGER PRIMARY KEY CHECK(id=1),
            base TEXT NOT NULL, seq INTEGER NOT NULL, body TEXT, closed INTEGER NOT NULL);",
        )
        .map_err(err)?;
        con.execute("INSERT INTO slot VALUES(1,?1,0,NULL,0)", [base.to_string()])
            .map_err(err)?;
        return Ok(json!("ready"));
    }
    let mode = if action == "inspect" {
        TransactionBehavior::Deferred
    } else {
        TransactionBehavior::Immediate
    };
    let tx = con.transaction_with_behavior(mode).map_err(err)?;
    let (base, seq, body, closed): (String, i64, Option<String>, bool) = tx
        .query_row(
            "SELECT base,seq,body,closed FROM slot WHERE id=1",
            [],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
        )
        .map_err(err)?;
    if closed {
        return Ok(json!({"state":"empty"}));
    }
    let (live, token) = current(&state, path)?;
    if action == "record" {
        let next = arg["seq"].as_i64().ok_or("missing sequence")?;
        let draft = &arg["body"];
        if next <= seq || live.to_string() != base || draft["_spkRevision"] != token {
            return Err("stale capture".into());
        }
        tx.execute(
            "UPDATE slot SET seq=?1,body=?2 WHERE id=1",
            params![next, draft.to_string()],
        )
        .map_err(err)?;
        let last = draft
            .pointer("/adjustments/exposure")
            .and_then(Value::as_f64)
            == Some(1.0);
        if last && root.join("before").exists() {
            barrier(&root, "uncommitted")?;
        }
        tx.commit().map_err(err)?;
        if last && root.join("after").exists() {
            barrier(&root, "committed")?;
        }
        return Ok(json!(next));
    }
    let Some(encoded) = body else {
        return Ok(json!({"state":"empty"}));
    };
    // A new photo at the same path must not see the previous photo's edits.
    let original: Value = serde_json::from_str(&base).map_err(err)?;
    if live[0][0] != original[0][0] || live[0][1] != original[0][1] {
        return Ok(json!({"state":"review"}));
    }
    let mut doc: Value = serde_json::from_str(&encoded).map_err(err)?;
    doc.as_object_mut()
        .ok_or("bad draft")?
        .remove("_spkRevision");
    if live.to_string() != base {
        return Ok(json!({"state":"review","body":doc,"seq":seq}));
    }
    // Bind the selection to this snapshot without returning its old writer token.
    let bytes = serde_json::to_vec(&(&base, &encoded)).map_err(err)?;
    let choice = json!([seq, Sha256::digest(bytes).to_vec()]);
    if action == "inspect" {
        return Ok(json!({"state":"available","body":doc,"seq":seq,"choice":choice}));
    }
    if action != "restore" || arg != choice {
        return Err("invalid or stale choice".into());
    }
    doc["_spkRevision"] = token;
    let saved = state.workspace.save(&state.sidecars, path, &doc)?;
    if root.join("interrupt-restore").exists() {
        barrier(&root, "restoring")?;
    }
    let check = state.workspace.snapshot(&state.sidecars, path)?;
    if check["token"] != saved.token {
        return Err("receipt changed".into());
    }
    // Workspace::save also re-reads the entire applied document under its mutex.
    if tx
        .execute(
            "UPDATE slot SET body=NULL,closed=1 WHERE id=1 AND seq=?1",
            [seq],
        )
        .map_err(err)?
        != 1
    {
        return Err("draft superseded".into());
    }
    tx.commit().map_err(err)?;
    Ok(json!({"state":"restored","seq":seq}))
}

#[tauri::command]
pub async fn crash_draft(
    app: AppHandle,
    image: String,
    action: String,
    arg: Value,
) -> ResultOf<Value> {
    tauri::async_runtime::spawn_blocking(move || run(app, image, action, arg))
        .await
        .map_err(err)?
}
