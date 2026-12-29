use super::*;
use std::{
    fs,
    process::Command,
    thread,
    time::{Duration, Instant},
};

fn fixture(root: &Path) -> (Arc<Workspace>, SidecarStore, PathBuf) {
    let store = SidecarStore { dir: root.join("Sidecars") };
    let image = root.join("source.png");
    (Workspace::new(root.to_owned()), store, image)
}

#[test]
fn first_edit_belongs_to_the_open_source_and_reader_session() {
    let home = tempfile::tempdir().unwrap();
    let (w, store, image) = fixture(home.path());
    let _lease = w.enter().unwrap();
    fs::write(&image, b"before").unwrap();
    let initial = w.snapshot(&store, &image).unwrap();
    assert_eq!(initial, w.snapshot(&store, &image).unwrap());
    assert!(initial["raw"].is_null());
    assert!(w.load(&store, &image).unwrap().is_none());
    let draft = json!({"edit":"old", "_spkRevision":initial["token"]});
    let stamp = initial["token"]["stamp"].as_str().unwrap();
    let other = home.path().join("other.png");
    fs::write(&other, b"before").unwrap();
    assert_eq!(w.save(&store, &other, &draft).unwrap_err(), CONFLICT);
    assert!(w.portrait_swap(&store, &other, stamp, Some(json!({}))).is_err());
    let reopened = Workspace::new(home.path().to_owned());
    assert_eq!(reopened.save(&store, &image, &draft).unwrap_err(), CONFLICT);
    fs::rename(&other, &image).unwrap();
    assert_eq!(w.save(&store, &image, &draft).unwrap_err(), CONFLICT);
    assert!(w.portrait_swap(&store, &image, stamp, Some(json!({}))).is_err());
    assert!(!store.path_for(&image).exists());
    assert!(!store.path_for(&other).exists());
    let fresh = w.snapshot(&store, &image).unwrap();
    let new = json!({"edit":"fresh", "_spkRevision":fresh["token"]});
    w.save(&store, &image, &new).unwrap();
    assert_eq!(w.save(&store, &image, &new).unwrap_err(), CONFLICT);
    let disk = store.load(&image).unwrap().unwrap();
    assert_eq!(disk["edit"], "fresh");
    assert!(disk.get("_spkRevision").is_none());
}

#[test]
fn replacement_source_invalidates_saved_editor_and_portrait_receipts() {
    let home = tempfile::tempdir().unwrap();
    let (w, store, image) = fixture(home.path());
    fs::write(&image, b"source A").unwrap();
    let _lease = w.enter().unwrap();
    let saved = w.save(&store, &image, &json!({"edit":"A"})).unwrap();
    let draft = w.load(&store, &image).unwrap().unwrap();
    let before = fs::read(&saved.path).unwrap();
    let replacement = home.path().join("replacement.png");
    fs::write(&replacement, b"source B").unwrap();
    let mtime = image.metadata().unwrap().modified().unwrap();
    File::options().write(true).open(&replacement).unwrap().set_modified(mtime).unwrap();
    fs::rename(replacement, &image).unwrap();
    let stamp = saved.token["stamp"].as_str().unwrap();
    assert_eq!(w.portrait_swap(&store, &image, stamp, Some(json!({"edit":"late"}))).unwrap_err(),
        "EXTERNAL_EDIT_CONFLICT");
    assert_eq!(w.save(&store, &image, &draft).unwrap_err(), CONFLICT);
    assert_eq!(fs::read(&saved.path).unwrap(), before);
    let mut fresh = w.load(&store, &image).unwrap().unwrap();
    fresh["edit"] = json!("new");
    w.save(&store, &image, &fresh).unwrap();
    assert_eq!(fs::read(image).unwrap(), b"source B");
}

#[test]
fn receipts_expire_on_commit_not_on_read() {
    let home = tempfile::tempdir().unwrap();
    let (w, store, image) = fixture(home.path());
    fs::write(&image, b"image").unwrap();
    let _lease = w.enter().unwrap();
    let first = w.save(&store, &image, &json!({"edit":"A"})).unwrap();
    let old = w.load(&store, &image).unwrap().unwrap();
    let edit = |value: &str, token: &Value| json!({"edit":value, "_spkRevision":token});
    let reject = |value: Value| {
        let before = fs::read(&first.path).unwrap();
        assert_eq!(w.save(&store, &image, &value).unwrap_err(), CONFLICT);
        assert_eq!(fs::read(&first.path).unwrap(), before);
    };
    reject(json!({"edit":"B"}));
    reject(edit("B", &Value::Null));
    reject(edit("B", &json!({"key":first.path,"base":first.token["base"]})));
    let other = home.path().join("other.png");
    fs::write(&other, b"other").unwrap();
    assert_eq!(w.save(&store, &other, &old).unwrap_err(), CONFLICT);
    assert!(!store.path_for(&other).exists());
    let other_receipt = w.save(&store, &other, &json!({"edit":"A"})).unwrap();
    reject(edit("B", &other_receipt.token));

    let same = w.save(&store, &image, &edit("A", &first.token)).unwrap();
    reject(old.clone());
    let b = w.save(&store, &image, &edit("B", &same.token)).unwrap();
    reject(edit("late", &same.token));
    w.save(&store, &image, &edit("A", &b.token)).unwrap();
    reject(old);
    let fresh = w.load(&store, &image).unwrap().unwrap();
    w.save(&store, &image, &edit("C", &fresh["_spkRevision"])).unwrap();
    let saved = store.load(&image).unwrap().unwrap();
    assert_eq!(saved["edit"], "C");
    assert!(saved.get("_spkRevision").is_none());
    drop(_lease);
    let (reopened, _, _) = fixture(home.path());
    let _lease = reopened.enter().unwrap();
    let mut new = reopened.load(&store, &image).unwrap().unwrap();
    let replay = w.load(&store, &image).unwrap().unwrap();
    assert_eq!(reopened.save(&store, &image, &replay).unwrap_err(), CONFLICT);
    new["edit"] = json!("D");
    reopened.save(&store, &image, &new).unwrap();
}

// Re-enter this exact test in a separate process. The parent retains a stale
// snapshot across the child's A -> B -> A cycle and the real workspace lease.
#[test]
fn competing_process_replaces_identical_contents() {
    const CHILD: &str = "CLEARROLL_RECEIPT_TEST_CHILD";
    let limit = Instant::now() + Duration::from_secs(15);
    let pause = || thread::sleep(Duration::from_millis(10));
    if let Some(path) = std::env::var_os(CHILD) {
        let root = Path::new(&path);
        let (w, store, image) = fixture(root);
        let _lease = w.enter().unwrap();
        let mut edit = w.load(&store, &image).unwrap().unwrap();
        edit["edit"] = json!("B");
        let b = w.save(&store, &image, &edit).unwrap();
        edit["edit"] = json!("A");
        edit["_spkRevision"] = b.token;
        w.save(&store, &image, &edit).unwrap();
        fs::write(root.join("held"), b"").unwrap();
        while !root.join("observed").exists() {
            assert!(Instant::now() < limit);
            pause();
        }
        return;
    }
    let home = tempfile::tempdir().unwrap();
    let root = home.path();
    let (w, store, image) = fixture(root);
    fs::write(&image, b"fixture").unwrap();
    let first = {
        let _lease = w.enter().unwrap();
        w.save(&store, &image, &json!({"edit":"A"})).unwrap()
    };
    let original = fs::read(&first.path).unwrap();
    let mut child = Command::new(std::env::current_exe().unwrap())
        .args(["--exact", "workspace::receipts::competing_process_replaces_identical_contents"])
        .env(CHILD, root)
        .spawn().unwrap();
    let mut blocked = false;
    let status = loop {
        if root.join("held").exists() && !root.join("observed").exists() {
            blocked = w.enter().is_err();
            fs::write(root.join("observed"), b"").unwrap();
        }
        if let Some(status) = child.try_wait().unwrap() {
            break status;
        }
        if Instant::now() >= limit {
            let _ = child.kill();
            let _ = child.wait();
            panic!("workspace child timeout");
        }
        pause();
    };
    assert!(blocked && status.success());
    let _lease = w.enter().unwrap();
    let stale = first.token["stamp"].as_str().unwrap();
    assert_eq!(w.portrait_swap(&store, &image, stale, Some(json!({"edit":"late"}))).unwrap_err(),
        "EXTERNAL_EDIT_CONFLICT");
    let late = json!({"edit":"C","_spkRevision":first.token});
    assert_eq!(w.save(&store, &image, &late).unwrap_err(), CONFLICT);
    assert_eq!(fs::read(first.path).unwrap(), original);
    let mut current = w.load(&store, &image).unwrap().unwrap();
    current["edit"] = json!("C");
    w.save(&store, &image, &current).unwrap();
}

// A second editor can open after the first sidecar write, while the first
// editor is still waiting for the receipt needed to save its pair document.
#[test]
fn pair_commit_checks_the_sidecar_and_retires_the_joint_snapshot() {
    let home = tempfile::tempdir().unwrap();
    let (first, store, photo) = fixture(home.path());
    let second = Workspace::new(home.path().to_owned());
    let pairs = crate::pairs::PairStore { dir: store.dir.join("Pairs") };
    let path = pairs.dir.join("test.spektrapair");
    let pair = |x: f64| json!({"folder":home.path(),"left":{"path":photo,"placement":{"x":x}}});
    let initial = {
        let _lease = first.enter().unwrap();
        pairs.save(&path, &pair(0.)).unwrap();
        first.save(&store, &path, &json!({"edit":"A"})).unwrap()
    };
    let fresh = {
        let _lease = second.enter().unwrap();
        let mut old = second.load(&store, &path).unwrap().unwrap();
        old["edit"] = json!("B");
        second.save(&store, &path, &old).unwrap()
    };
    let outdated = {
        let _lease = first.enter().unwrap();
        first.load(&store, &path).unwrap().unwrap()
    };
    let current = {
        let _lease = second.enter().unwrap();
        second.save_pair(&store, &pairs, &path, &pair(-0.25), &fresh.token).unwrap()
    };
    {
        let _lease = first.enter().unwrap();
        let before = fs::read(&path).unwrap();
        assert_eq!(first.save_pair(&store, &pairs, &path, &pair(0.125), &initial.token).unwrap_err(), CONFLICT);
        assert_eq!(first.save(&store, &path, &outdated).unwrap_err(), CONFLICT);
        assert_eq!(fs::read(&path).unwrap(), before);
        assert_eq!(crate::pairs::PairStore::load(&path).unwrap(), Some(pair(-0.25)));
        assert_eq!(store.load(&path).unwrap().unwrap()["edit"], "B");
    }
    let _lease = second.enter().unwrap();
    assert_eq!(second.save_pair(&store, &pairs, &path, &pair(0.125), &fresh.token).unwrap_err(), CONFLICT);
    second.save(&store, &path, &json!({"edit":"C","_spkRevision":current})).unwrap();
}

#[test]
fn portrait_apply_and_undo_reject_same_contents_after_another_commit() {
    let home = tempfile::tempdir().unwrap();
    let (w, store, image) = fixture(home.path());
    fs::write(&image, b"image").unwrap();
    let _lease = w.enter().unwrap();
    let a = json!({"edit":"A"});
    let b = json!({"edit":"B"});
    let empty = w.snapshot(&store, &image).unwrap();
    let stamp = empty["token"]["stamp"].as_str().unwrap();
    let preview = w.portrait_swap(&store, &image, stamp, Some(a.clone())).unwrap();
    let changed = w.portrait_swap(&store, &image, &preview, Some(b.clone())).unwrap();
    let fresh = w.portrait_swap(&store, &image, &changed, Some(a.clone())).unwrap();
    let before = fs::read(store.path_for(&image)).unwrap();
    for stale in [&preview, &changed] {
        assert!(w.portrait_swap(&store, &image, stale, Some(json!({"edit":"late"}))).is_err());
        assert_eq!(fs::read(store.path_for(&image)).unwrap(), before);
    }
    let applied = w.portrait_swap(&store, &image, &fresh, Some(b.clone())).unwrap();
    // A different application instance writes identical data. Undo must not
    // restore A over the new B, even though the process-local generation is unchanged.
    drop(_lease);
    let (other, _, _) = fixture(home.path());
    {
        let _lease = other.enter().unwrap();
        let same = other.load(&store, &image).unwrap().unwrap();
        other.save(&store, &image, &same).unwrap();
    }
    let _lease = w.enter().unwrap();
    assert!(w.portrait_swap(&store, &image, &applied, Some(a)).is_err());
    let (reopened, _, _) = fixture(home.path());
    assert_eq!(reopened.load(&store, &image).unwrap().unwrap()["edit"], b["edit"]);
}
