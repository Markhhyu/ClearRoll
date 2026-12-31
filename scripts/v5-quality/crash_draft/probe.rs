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
    // W12. Park the old message *outside* both locks, across a newer decision.
    if action == "preview"
        && arg["tick"].as_i64().unwrap_or_default() >= 6
        && root.join("hold-preview").is_file()
        && !root.join("old-preview").exists()
    {
        barrier(&root, "old-preview")?;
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
            base TEXT NOT NULL, seq INTEGER NOT NULL, body TEXT, closed INTEGER NOT NULL);
            CREATE TABLE gesture (id INTEGER PRIMARY KEY CHECK(id=1),
            parent INTEGER NOT NULL,tick INTEGER NOT NULL,body TEXT);",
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
    // One gesture per isolated stream. A cancellation fences this whole parent.
    if matches!(action.as_str(), "preview" | "discard") {
        if arg["parent"].as_i64() != Some(seq) || live.to_string() != base {
            return Ok(json!("stale"));
        }
        let mut snap: Value =
            serde_json::from_str(body.as_deref().ok_or("missing parent")?).map_err(err)?;
        if snap["_spkRevision"] != token {
            return Ok(json!("stale"));
        }
        let (tick, temp) = if action == "discard" {
            (-1, None)
        } else {
            let ev = arg["ev"]
                .as_f64()
                .filter(|e| (-3.0..=3.0).contains(e))
                .ok_or("bad EV")?;
            let tick = arg["tick"].as_i64().filter(|t| *t > 0).ok_or("bad tick")?;
            snap["adjustments"]["exposure"] = json!(ev);
            (tick, Some(snap.to_string()))
        };
        if tx
            .execute(
                "INSERT INTO gesture VALUES(1,?1,?2,?3)
            ON CONFLICT(id) DO UPDATE SET tick=excluded.tick,body=excluded.body
            WHERE gesture.parent=excluded.parent AND
            (excluded.tick=-1 OR (gesture.tick>0 AND excluded.tick>gesture.tick))",
                params![seq, tick, temp],
            )
            .map_err(err)?
            != 1
        {
            return Ok(json!("stale"));
        }
        tx.commit().map_err(err)?;
        return Ok(json!(tick));
    }
    if action == "record" {
        tx.execute("DELETE FROM gesture", []).map_err(err)?;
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
    let mut tick = 0;
    let mut selected = encoded;
    if live.to_string() == base {
        use rusqlite::OptionalExtension;
        if let Some(pair) = tx
            .query_row(
                "SELECT tick,body FROM gesture WHERE id=1 AND parent=?1 AND tick>0",
                [seq],
                |r| Ok((r.get::<_, i64>(0)?, r.get::<_, String>(1)?)),
            )
            .optional()
            .map_err(err)?
        {
            (tick, selected) = pair;
        }
    }
    let mut doc: Value = serde_json::from_str(&selected).map_err(err)?;
    doc.as_object_mut()
        .ok_or("bad draft")?
        .remove("_spkRevision");
    if live.to_string() != base {
        return Ok(json!({"state":"review","body":doc,"seq":seq}));
    }
    // Bind the selection to this snapshot without returning its old writer token.
    let bytes = serde_json::to_vec(&(&base, tick, &selected)).map_err(err)?;
    let choice = json!([seq, Sha256::digest(bytes).to_vec()]);
    if action == "inspect" {
        if tick > 0 {
            return Ok(json!({"state":"preview","body":doc,"seq":seq,"tick":tick,"choice":choice}));
        }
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
    tx.execute("DELETE FROM gesture", []).map_err(err)?;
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
