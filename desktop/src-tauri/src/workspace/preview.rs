use super::*;
use std::fs;

fn snapshot(w: &Workspace, store: &SidecarStore, image: &Path) -> Value {
    w.preview(store, image, true).unwrap().unwrap()
}

fn readback(p: &Path) -> (Vec<u8>, std::time::SystemTime, Value) {
    (fs::read(p).unwrap(), p.metadata().unwrap().modified().unwrap(), crate::files::identity(p))
}

#[test]
fn neighbour_priority_errors_and_unknown_fields_are_shared_with_the_editor() {
    let root = tempfile::tempdir().unwrap();
    let w = Workspace::new(root.path().to_owned());
    let store = SidecarStore { dir: root.path().join("store") };
    let image = root.path().join("frame.jpg");
    let long = image.with_file_name("frame.jpg.spektra.json");
    let short = image.with_extension("spektra.json");
    let key = store.path_for(&image);
    fs::write(&image, b"image").unwrap();
    fs::write(&short, br#"{"unknown":"short"}"#).unwrap();
    let _lease = w.enter().unwrap();
    assert_eq!(snapshot(&w, &store, &image)["raw"]["unknown"], "short");
    for invalid in ["{", "null", "[]", "4"] {
        fs::write(&long, invalid).unwrap();
        assert!(w.preview(&store, &image, true).is_err());
        assert!(w.preview(&store, &image, false).is_err());
        assert_eq!(fs::read_to_string(&long).unwrap(), invalid);
    }
    fs::remove_file(&long).unwrap();
    fs::create_dir(&long).unwrap();
    assert!(w.preview(&store, &image, false).is_err());
    fs::remove_dir(&long).unwrap();
    fs::write(&long, br#"{"unknown":"long","source":{"path":"prior"},"_spkRevision":{"stamp":"old"}}"#).unwrap();
    let before = [readback(&long), readback(&short), readback(&image)];
    let a = snapshot(&w, &store, &image);
    assert_eq!(a, snapshot(&w, &store, &image));
    assert_eq!(a["raw"], w.preview(&store, &image, false).unwrap().unwrap());
    assert_eq!(a["raw"]["unknown"], "long");
    assert_eq!(a["raw"]["source"], crate::files::identity(&image));
    assert!(a["raw"].get("_spkRevision").is_none());
    assert_eq!(a["token"].as_object().unwrap().len(), 1);
    assert!(w.save(&store, &image, &json!({"_spkRevision": a["token"]})).is_err());
    assert_eq!([readback(&long), readback(&short), readback(&image)], before);
    assert!(!store.dir.exists());
    assert!(w.versions.lock().unwrap().generation.is_empty());
    let edit = w.snapshot(&store, &image).unwrap();
    assert_eq!(edit["raw"]["unknown"], "long");
    assert_ne!(edit["token"]["stamp"], a["token"]["stamp"]);
    assert_eq!(snapshot(&w, &store, &image)["token"]["stamp"], edit["token"]["stamp"]);
    assert!(!long.exists() && key.is_file() && short.is_file());
    fs::write(&key, "null").unwrap();
    assert!(w.preview(&store, &image, true).is_err());
    assert_eq!(fs::read_to_string(&key).unwrap(), "null");
}

#[test]
fn only_a_true_move_precedes_neighbours_and_never_precedes_a_direct_hit() {
    let root = tempfile::tempdir().unwrap();
    let w = Workspace::new(root.path().to_owned());
    let store = SidecarStore { dir: root.path().join("store") };
    let old = root.path().join("old.png");
    let image = root.path().join("renamed.png");
    let copy = root.path().join("copy.png");
    let _lease = w.enter().unwrap();
    fs::write(&old, b"image").unwrap();
    let path = store.save(&old, &json!({"note":"moved"})).unwrap();
    fs::write(store.dir.join("unrelated.spektra.json"), "{").unwrap();
    fs::hard_link(&old, &image).unwrap();
    assert!(snapshot(&w, &store, &image)["raw"].is_null());
    fs::copy(&old, &copy).unwrap();
    fs::remove_file(&old).unwrap();
    assert!(snapshot(&w, &store, &copy)["raw"].is_null());
    let neighbour = image.with_extension("spektra.json");
    fs::write(&neighbour, br#"{"note":"neighbour"}"#).unwrap();
    let before = [readback(&path), readback(&neighbour), readback(&image)];
    let moved = snapshot(&w, &store, &image);
    assert_eq!(moved["raw"]["note"], "moved");
    assert_eq!(moved["raw"]["source"], crate::files::identity(&image));
    assert_eq!(moved, snapshot(&w, &store, &image));
    assert!(!store.path_for(&image).exists());
    let own = store.save(&image, &json!({"note":"direct"})).unwrap();
    assert_eq!(snapshot(&w, &store, &image)["raw"]["note"], "direct");
    assert_eq!(before, [readback(&path), readback(&neighbour), readback(&image)]);
    fs::remove_file(&own).unwrap();
    assert_eq!(w.snapshot(&store, &image).unwrap()["raw"], moved["raw"]);
    assert!(!path.exists() && own.is_file() && neighbour.is_file());
}

#[test]
fn a_preview_tracks_the_source_even_before_the_first_edit_and_expires_on_aba() {
    let root = tempfile::tempdir().unwrap();
    let w = Workspace::new(root.path().to_owned());
    let store = SidecarStore { dir: root.path().join("store") };
    let image = root.path().join("image.png");
    let _lease = w.enter().unwrap();
    fs::write(&image, b"image A").unwrap();
    let first = snapshot(&w, &store, &image);
    assert!(first["raw"].is_null());
    assert!(first["token"]["stamp"].is_string());
    assert_eq!(first["token"]["stamp"], w.snapshot(&store, &image).unwrap()["token"]["stamp"]);
    let mtime = image.metadata().unwrap().modified().unwrap();
    let other = root.path().join("other.png");
    fs::write(&other, b"image B").unwrap();
    File::options().write(true).open(&other).unwrap().set_modified(mtime).unwrap();
    fs::rename(other, &image).unwrap();
    let second = snapshot(&w, &store, &image);
    assert_ne!(first, second);
    assert!(w.save(&store, &image, &json!({"_spkRevision":second["token"]})).is_err());
    assert!(!store.path_for(&image).exists());
    let a = w.save(&store, &image, &json!({"edit":"A"})).unwrap();
    let seen = snapshot(&w, &store, &image);
    let b = w.save(&store, &image, &json!({"edit":"B","_spkRevision":a.token})).unwrap();
    w.save(&store, &image, &json!({"edit":"A","_spkRevision":b.token})).unwrap();
    let now = snapshot(&w, &store, &image);
    assert_eq!(seen["raw"], now["raw"]);
    assert_ne!(seen["token"], now["token"]);
}

#[test]
fn portrait_rejects_a_replaced_neighbour_without_moving_it_and_only_migrates_on_confirm() {
    let root = tempfile::tempdir().unwrap();
    let store = SidecarStore { dir: root.path().join("store") };
    let w = Workspace::new(root.path().to_owned());
    let image = root.path().join("image.jpg");
    let neighbour = image.with_extension("spektra.json");
    let _lease = w.enter().unwrap();
    fs::write(&image, b"image").unwrap();
    let bytes = br#"{"keep":42}"#;
    fs::write(&neighbour, bytes).unwrap();
    let old = snapshot(&w, &store, &image);
    let replacement = root.path().join("replacement");
    fs::write(&replacement, bytes).unwrap();
    fs::rename(replacement, &neighbour).unwrap();
    let before = readback(&neighbour);
    let latest = snapshot(&w, &store, &image);
    assert_eq!(latest["raw"], old["raw"]);
    assert_ne!(latest["token"], old["token"]);
    let next = json!({"keep":42,"adjust":1});
    assert!(w.portrait_swap(&store, &image, old["token"]["stamp"].as_str().unwrap(), Some(next.clone())).is_err());
    assert_eq!(readback(&neighbour), before);
    assert!(!store.path_for(&image).exists());
    let applied = w.portrait_swap(&store, &image, latest["token"]["stamp"].as_str().unwrap(), Some(next)).unwrap();
    assert!(!neighbour.exists());
    assert_eq!(snapshot(&w, &store, &image)["raw"]["adjust"], 1);
    w.portrait_swap(&store, &image, &applied, Some(latest["raw"].clone())).unwrap();
    assert_eq!(snapshot(&w, &store, &image)["raw"], latest["raw"]);
}

#[test]
fn a_late_replacement_between_validation_and_migration_keeps_both_locations_intact() {
    for change in ["same", "changed", "canonical"] {
        let root = tempfile::tempdir().unwrap();
        let store = SidecarStore { dir: root.path().join("store") };
        let w = Workspace::new(root.path().to_owned());
        let image = root.path().join("frame.png");
        let legacy = image.with_extension("spektra.json");
        let key = store.path_for(&image);
        let _lease = w.enter().unwrap();
        fs::write(&image, b"image").unwrap();
        fs::write(&legacy, br#"{"keep":42}"#).unwrap();
        let seen = snapshot(&w, &store, &image);
        let (disk, record) = store.lookup(&image).unwrap();
        let expected = seen["token"]["stamp"].as_str().unwrap();
        let versions = w.versions.lock().unwrap();
        let token = versions.token_at(source_revision::read(&image).as_deref(), &key, &record, &disk).unwrap();
        assert_eq!(token["stamp"], expected);
        if change == "canonical" {
            store.save(&image, &json!({"keep": 42})).unwrap();
        } else {
            let temp = root.path().join("replacement");
            fs::write(&temp, if change == "same" { br#"{"keep":42}"# } else { br#"{"keep":43}"# }).unwrap();
            fs::rename(temp, &legacy).unwrap();
        }
        let before = readback(&legacy);
        let own = key.exists().then(|| readback(&key));
        let result = versions.apply_legacy(&store, &image, &record, &json!({"adjust":1}), expected);
        assert!(result.is_err(), "{change} must expire the preview");
        assert_eq!(readback(&legacy), before);
        assert_eq!(key.exists().then(|| readback(&key)), own);
        assert_eq!(fs::read_dir(&store.dir).unwrap().count(), usize::from(own.is_some()));
        assert!(versions.generation.is_empty());
    }
}

#[test]
fn undo_does_not_move_a_new_neighbour_or_remove_the_current_recipe() {
    let root = tempfile::tempdir().unwrap();
    let store = SidecarStore { dir: root.path().join("store") };
    let image = root.path().join("frame.png");
    let neighbour = image.with_extension("spektra.json");
    let w = Workspace::new(root.path().to_owned());
    let _lease = w.enter().unwrap();
    fs::write(&image, b"image").unwrap();
    let initial = snapshot(&w, &store, &image);
    let fill = json!({"adjustments":{"local":[{"id":"clearroll-portrait-fill"}]}});
    let applied = w.portrait_swap(&store, &image, initial["token"]["stamp"].as_str().unwrap(), Some(fill)).unwrap();
    let key = store.path_for(&image);
    fs::write(&neighbour, br#"{"external":true}"#).unwrap();
    let before = [readback(&neighbour), readback(&key)];
    assert!(w.portrait_swap(&store, &image, &applied, None).is_err());
    assert_eq!(before, [readback(&neighbour), readback(&key)]);
    fs::remove_file(&neighbour).unwrap();
    w.portrait_swap(&store, &image, &applied, None).unwrap();
    assert!(!key.exists());
}

#[test]
fn a_canonical_record_created_during_publish_cannot_be_overwritten() {
    let root = tempfile::tempdir().unwrap();
    let store = SidecarStore { dir: root.path().join("store") };
    let image = root.path().join("frame.png");
    let legacy = image.with_extension("spektra.json");
    fs::write(&image, b"image").unwrap();
    fs::write(&legacy, br#"{"keep":42}"#).unwrap();
    let before = readback(&legacy);
    let result = store.save_legacy(&image, &legacy, &json!({"adjust":1}), || {
        store.save(&image, &json!({"keep":43})).map(|_| ())
    });
    assert!(result.is_err());
    assert_eq!(readback(&legacy), before);
    assert_eq!(store.lookup(&image).unwrap().0.unwrap()["keep"], 43);
    assert_eq!(fs::read_dir(&store.dir).unwrap().count(), 1);
}

#[test]
fn in_place_record_rewrite_with_restored_time_expires_the_preview() {
    let root = tempfile::tempdir().unwrap();
    let store = SidecarStore { dir: root.path().join("store") };
    let w = Workspace::new(root.path().to_owned());
    let image = root.path().join("frame.png");
    let _lease = w.enter().unwrap();
    fs::write(&image, b"image").unwrap();
    let key = store.save(&image, &json!({"x":1})).unwrap();
    let before = readback(&key);
    let seen = snapshot(&w, &store, &image);
    std::thread::sleep(std::time::Duration::from_millis(25));
    fs::write(&key, b"{}").unwrap();
    fs::write(&key, &before.0).unwrap();
    File::options().write(true).open(&key).unwrap().set_modified(before.1).unwrap();
    assert_eq!(readback(&key), before);
    assert_ne!(snapshot(&w, &store, &image), seen);
}
