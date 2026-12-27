//! No IPC, Tauri, model files or user input. Only the newly created synthetic fixture directory.
#![allow(dead_code)]
mod agent_files;
mod files;
mod workspace;

use files::SidecarStore;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    env, fs,
    io::Write,
    path::{Path, PathBuf},
    sync::Arc,
};
use workspace::Workspace;

fn recipe(id: u64) -> Value {
    if id == 11 {
        return json!({"edit":11,"processVersion":2,"adjustments":{"local":[{"id":"clearroll-portrait-fill"}]}});
    }
    json!({"edit":id,"processVersion": if id==1 {1} else {2}})
}

// Serialize the marker and edits without assuming IPC or a JavaScript client.
fn wire(value: Value) -> Value {
    let encoded = serde_json::to_vec(&value).unwrap();
    let copy: Value = serde_json::from_slice(&encoded).unwrap();
    assert_eq!(copy, value);
    assert_eq!(serde_json::to_vec(&copy).unwrap(), encoded);
    copy
}

fn check_image(p: &Path) {
    assert!(!p.is_symlink());
    assert_eq!(
        fs::read(p).unwrap(),
        p.file_name().unwrap().to_str().unwrap().as_bytes()
    );
}
fn bytes(p: &Path) -> Option<Vec<u8>> {
    assert!(!p.is_symlink());
    match fs::read(p) {
        Ok(b) => Some(b),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => None,
        Err(e) => panic!("disk {e}"),
    }
}

fn new_file(path: &Path, buf: &[u8]) {
    fs::File::create_new(path).unwrap().write_all(buf).unwrap();
}

fn tree(path: &Path) {
    assert!(
        path.is_dir()
            && !path.is_symlink()
            && path
                .canonicalize()
                .unwrap()
                .starts_with(env::current_dir().unwrap().canonicalize().unwrap())
    );
}

struct Case {
    home: PathBuf,
    photo: PathBuf,
    y: PathBuf,
    side: SidecarStore,
    w: Arc<Workspace>,
    outcomes: String,
    issued: usize,
}

impl Case {
    fn start(name: &str, create: bool) -> Self {
        let home = env::current_dir().unwrap().join(name);
        let photo = home.join("sample.dng");
        let y = home.join("other.dng");
        let side = SidecarStore {
            dir: home.join("records"),
        };
        if create {
            fs::create_dir(&home).unwrap();
            fs::create_dir(&side.dir).unwrap();
            new_file(&photo, b"sample.dng");
            new_file(&y, b"other.dng");
        }
        tree(&home);
        tree(&side.dir);
        for p in [&photo, &y] {
            check_image(p);
            assert!(!p.with_extension("spektra.json").exists());
            assert!(!p.with_extension("json").exists());
        }
        if !create {
            tree(&home.join("Agents"));
            assert!(!home.join("Agents/workspace.lock").is_symlink());
        }
        let w = Workspace::new(home.clone());
        Self {
            home,
            photo,
            y,
            side,
            w,
            outcomes: String::new(),
            issued: 0,
        }
    }
    fn disk(&self, img: &Path) -> Option<Vec<u8>> {
        let p = self.side.path_for(img);
        assert_eq!(p.parent().unwrap(), self.side.dir);
        bytes(&p)
    }
    fn id(&self, img: &Path) -> u64 {
        let Some(raw) = self.disk(img) else { return 0 };
        let v: Value = serde_json::from_slice(&raw).unwrap();
        let id = v["edit"].as_u64().unwrap();
        let mut expected = recipe(id);
        expected["source"] = files::identity(img);
        assert!(v.get("_spkRevision").is_none());
        assert_eq!(v, expected);
        assert_eq!(raw, serde_json::to_vec_pretty(&expected).unwrap());
        id
    }
    fn external(&self, img: &Path, id: u64) {
        // Independent of the workspace's in-memory writer map.
        self.side.save(img, &recipe(id)).unwrap();
        assert_eq!(self.id(img), id);
    }
    fn read(&mut self, other: bool, expected: u64) -> Value {
        let img = if other { &self.y } else { &self.photo };
        let before = self.disk(img);
        assert_eq!(self.id(img), expected);
        let v = {
            let _lease = self.w.enter().unwrap();
            self.w.load(&self.side, img).unwrap().unwrap()
        };
        assert_eq!(before, self.disk(img));
        let mut value = v.clone();
        let marker = value
            .as_object_mut()
            .unwrap()
            .remove("_spkRevision")
            .unwrap();
        assert_eq!(serde_json::to_vec_pretty(&value).unwrap(), before.unwrap());
        assert_eq!(marker["key"], json!(self.side.path_for(img)));
        assert_eq!(marker["base"].as_str().unwrap().len(), 64);
        self.issued += 1;
        if cfg!(feature = "reader") {
            assert_eq!(marker["reader"], self.issued);
        } else {
            assert!(marker.get("reader").is_none());
        }
        if cfg!(feature = "research") {
            assert_eq!(marker["instance"].as_str().unwrap().len(), 32);
        } else {
            assert!(marker.get("instance").is_none());
        }
        wire(v)
    }
    fn try_write(&mut self, v: &Value, id: u64) -> Option<Value> {
        let mut edit = v.clone();
        edit["edit"] = json!(id);
        edit["processVersion"] = recipe(id)["processVersion"].clone();
        let edit = wire(edit);
        let frozen = edit.clone();
        let before = self.disk(&self.photo);
        let other = self.disk(&self.y);
        let r = {
            let _lease = self.w.enter().unwrap();
            self.w.save(&self.side, &self.photo, &edit)
        };
        assert_eq!(edit, frozen);
        check_image(&self.photo);
        check_image(&self.y);
        assert_eq!(self.disk(&self.y), other);
        match r {
            Ok(saved) => {
                #[cfg(feature = "research")]
                let (p, t) = (saved.path, saved.token);
                #[cfg(not(feature = "research"))]
                let (p, t): (PathBuf, Option<Value>) = (saved, None);
                assert_eq!(p, self.side.path_for(&self.photo));
                assert_eq!(self.id(&self.photo), id);
                self.outcomes.push('W');
                if let Some(token) = t {
                    assert!(before.is_none());
                    assert!(cfg!(feature = "research"));
                    assert_eq!(token["key"], json!(p));
                    self.issued += 1;
                    assert_eq!(token["reader"], self.issued);
                    assert_eq!(token["instance"].as_str().unwrap().len(), 32);
                    let mut continuation = recipe(id);
                    continuation["_spkRevision"] = token;
                    return Some(wire(continuation));
                }
                assert!(before.is_some() || !cfg!(feature = "research"));
            }
            Err(e) => {
                assert_eq!(self.disk(&self.photo), before);
                self.outcomes
                    .push(if e == "EXTERNAL_EDIT_CONFLICT" { 'S' } else if e == "EXTERNAL_EDIT_CONFLICT: This photo was edited by another process. Your unsaved edits are preserved; reload the photo to use the saved external edits." {
                        'C'
                    } else if e == "Invalid sidecar revision" {
                        'I'
                    } else {
                        panic!("unexpected {e}")
                    });
            }
        }
        None
    }
    fn write(&mut self, v: &Value, id: u64) {
        self.try_write(v, id);
        assert!(self.outcomes.ends_with('W'));
    }
    fn verify(&self, expected: &str, end: u64) {
        assert_eq!(self.outcomes, expected);
        assert_eq!(self.id(&self.photo), end);
        check_image(&self.photo);
        check_image(&self.y);
        // Dropped guards must no longer hold the OS lock.
        drop(agent_files::acquire(&self.home).unwrap());
        let files = fs::read_dir(&self.side.dir).unwrap().count();
        assert_eq!(
            files,
            usize::from(self.disk(&self.y).is_some()) + usize::from(end != 0)
        );
        let name = self.home.file_name().unwrap().to_str().unwrap();
        println!(
            "{}",
            json!({"case":name,"saves":self.outcomes,"end":end,"lease_released":true})
        );
    }
}

const M: bool = !cfg!(feature = "reader");
const R: bool = cfg!(feature = "research");
fn seeded(name: &str) -> Case {
    let c = Case::start(name, true);
    assert!(c.disk(&c.photo).is_none());
    c.external(&c.photo, 1);
    c
}

fn return_to_a(name: &str, switch: bool, stale: bool) {
    let mut c = seeded(name);
    let a_bytes = c.disk(&c.photo);
    let a = c.read(false, 1);
    c.write(&a, 2);
    if switch {
        c.external(&c.y, 4);
        c.read(true, 4);
    }
    let b = c.read(false, 2);
    c.write(&b, 1);
    assert_eq!(c.disk(&c.photo), a_bytes);
    if switch {
        c.read(true, 4);
    }
    let fresh = c.read(false, 1);
    assert_eq!(a["_spkRevision"]["base"], fresh["_spkRevision"]["base"]);
    if stale {
        c.try_write(&a, 5);
    }
    c.try_write(&fresh, 3);
    if switch {
        assert_eq!(c.id(&c.y), 4);
    }
    c.verify(
        match (M, stale) {
            (true, true) => "WWCC",
            (true, false) => "WWC",
            (false, true) => "WWCW",
            (false, false) => "WWW",
        },
        if M { 1 } else { 3 },
    );
}

fn competing(name: &str, new_id: u64) {
    let mut c = seeded(name);
    let writer = c.read(false, 1);
    let other = c.read(false, 1);
    c.write(&writer, new_id);
    c.try_write(&other, 5);
    c.verify(if M { "WW" } else { "WC" }, if M { 5 } else { new_id });
}

fn current(name: &str, last: u64, repeat_old: bool) {
    let mut c = seeded(name);
    let writer = c.read(false, 1);
    let mut b = writer.clone();
    b["edit"] = json!(2);
    b["processVersion"] = json!(2);
    c.write(&writer, 2);
    c.read(false, 2);
    c.write(&writer, last);
    if repeat_old {
        c.write(&b, 2);
        c.verify("WWW", 2);
    } else {
        let fresh = c.read(false, last);
        c.write(&fresh, 3);
        c.verify("WWW", 3);
    }
}

fn external_changes() {
    let mut c = seeded("external");
    let a = c.read(false, 1);
    c.external(&c.photo, 4);
    let e = c.read(false, 4);
    c.try_write(&a, 5);
    assert_eq!(c.id(&c.photo), 4);
    c.write(&e, 5);
    c.write(&e, 3);
    c.verify("CWW", 3);

    let mut c = seeded("external-return");
    let a = c.read(false, 1);
    let before = c.disk(&c.photo);
    c.external(&c.photo, 2);
    c.external(&c.photo, 1);
    assert_eq!(before, c.disk(&c.photo));
    c.write(&a, 5);
    c.verify("W", 5);

    let mut c = seeded("deleted");
    let a = c.read(false, 1);
    c.side.remove(&c.photo).unwrap();
    assert_eq!(c.id(&c.photo), 0);
    c.try_write(&a, 5);
    c.verify("C", 0);
}

fn creations() {
    let mut c = Case::start("second-bare", true);
    let bare = recipe(1);
    c.write(&bare, 1);
    c.try_write(&bare, 2);
    c.verify(if R { "WC" } else { "WW" }, if R { 1 } else { 2 });

    let mut c = Case::start("creation-chain", true);
    let draft = c.try_write(&bare, 1).unwrap_or(bare);
    c.write(&draft, 2);
    c.write(&draft, 3);
    c.verify("WWW", 3);

    for (name, bare) in [("other-new", false), ("other-new-bare", true)] {
        let mut c = Case::start(name, true);
        c.external(&c.y, 1);
        let a = c.read(true, 1);
        let origin = c.disk(&c.y);
        let result = c.try_write(&a, 2);
        assert_eq!(c.outcomes, "W");
        if R {
            let issued = result.unwrap();
            let receipt = &issued["_spkRevision"];
            assert_eq!(receipt["key"], json!(c.side.path_for(&c.photo)));
            assert_eq!(receipt["reader"], 2);
            assert_eq!(receipt["instance"], a["_spkRevision"]["instance"]);
            let on_disk: Value = serde_json::from_slice(&c.disk(&c.photo).unwrap()).unwrap();
            let base: String = Sha256::digest(serde_json::to_vec(&on_disk).unwrap())
                .iter()
                .map(|b| format!("{b:02x}"))
                .collect();
            assert_eq!(receipt["base"], base);
        } else {
            assert!(result.is_none());
        }
        let mut second = a.clone();
        if bare {
            second
                .as_object_mut()
                .unwrap()
                .remove("_spkRevision")
                .unwrap();
        }
        c.try_write(&second, 5);
        assert_eq!(origin, c.disk(&c.y));
        if M || (!R && bare) {
            c.verify("WW", 5);
        } else if bare {
            c.verify("WC", 2);
        } else {
            c.verify("WS", 2);
        }
    }

    let mut c = seeded("other-existing");
    c.external(&c.y, 1);
    let a = c.read(true, 1);
    c.try_write(&a, 5);
    c.verify(if M { "C" } else { "S" }, 1);

    let mut c = seeded("malformed-marker");
    let mut a = c.read(false, 1);
    a["_spkRevision"]["base"] = json!("x");
    c.try_write(&a, 5);
    c.verify("I", 1);
    if !M {
        let mut c = seeded("invalid-number");
        let mut a = c.read(false, 1);
        a["_spkRevision"]["reader"] = json!(0);
        c.try_write(&a, 5);
        c.verify("I", 1);
    }
}

fn portrait() {
    let plain = Case::start("portrait-plain", true);
    {
        let _lease = plain.w.enter().unwrap();
        let rev = plain
            .w
            .portrait_swap(&plain.side, &plain.photo, "missing", Some(recipe(1)))
            .unwrap();
        let before = plain.disk(&plain.photo);
        assert_eq!(
            plain
                .w
                .portrait_swap(&plain.side, &plain.photo, &rev, None)
                .unwrap_err(),
            "Not a new portrait sidecar"
        );
        assert_eq!(before, plain.disk(&plain.photo));
    }
    plain.verify("", 1);
    let c = Case::start("portrait", true);
    let swap = |base: &str, v: Option<Value>| {
        let _lease = c.w.enter().unwrap();
        c.w.portrait_swap(&c.side, &c.photo, base, v)
    };
    let rev = swap("missing", Some(recipe(11))).unwrap();
    assert_eq!(c.id(&c.photo), 11);
    assert_eq!(swap(&rev, None).unwrap(), "missing");
    assert_eq!(c.id(&c.photo), 0);
    let next = swap("missing", Some(recipe(11))).unwrap();
    assert_eq!(next, rev);
    c.external(&c.photo, 4);
    let bytes = c.disk(&c.photo);
    assert_eq!(swap(&next, None).unwrap_err(), "EXTERNAL_EDIT_CONFLICT");
    assert_eq!(bytes, c.disk(&c.photo));
    c.verify("", 4);
}

fn prepare(name: &str) {
    let mut c = seeded(name);
    let token = c.read(false, 1);
    new_file(
        &c.home.join("old.json"),
        &serde_json::to_vec(&token).unwrap(),
    );
    assert_eq!(c.id(&c.photo), 1);
    drop(agent_files::acquire(&c.home).unwrap());
}

fn resume(name: &str, stage: u8) {
    let mut c = Case::start(name, false);
    let old: Value = serde_json::from_slice(&bytes(&c.home.join("old.json")).unwrap()).unwrap();
    assert_eq!(old["source"], files::identity(&c.photo));
    assert_eq!(c.id(&c.photo), 1);
    if stage == 0 {
        c.try_write(&old, 5);
        c.verify(if M { "W" } else { "I" }, if M { 5 } else { 1 });
        return;
    }
    let fresh = c.read(false, 1);
    assert_eq!(old["_spkRevision"]["base"], fresh["_spkRevision"]["base"]);
    if !M {
        assert_eq!(fresh["_spkRevision"]["reader"], 1);
        assert_eq!(old["_spkRevision"]["reader"], 1);
    }
    if R {
        assert_ne!(
            fresh["_spkRevision"]["instance"],
            old["_spkRevision"]["instance"]
        );
    }
    if stage == 2 {
        c.write(&fresh, 2);
    }
    c.try_write(&old, 5);
    assert_eq!(c.id(&c.photo), if R { stage as u64 } else { 5 });
    c.write(&fresh, 3);
    c.verify(
        match (R, stage) {
            (true, 1) => "IW",
            (false, 1) => "WW",
            (true, 2) => "WIW",
            (false, 2) => "WWW",
            _ => unreachable!(),
        },
        3,
    );
}

fn main() {
    // The parent supplies a new scratch directory. Never take a photo, token or a workspace path as an argument.
    let args: Vec<_> = env::args().collect();
    assert_eq!(args.len(), 2);
    let arm = if M {
        "M"
    } else if R {
        "R"
    } else {
        "D"
    };
    let root = env::current_dir().unwrap();
    assert!(root.ends_with(format!("core-check-{arm}")));
    let stages = ["process-no-id", "process-before", "process-after"];
    match args[1].as_str() {
        "first" => {
            assert_eq!(fs::read_dir(&root).unwrap().count(), 0);
            return_to_a("return", false, false);
            return_to_a("switch", true, false);
            return_to_a("return-and-retired", false, true);
            competing("competing", 2);
            competing("same-value", 1);
            current("background-read", 1, false);
            current("same-writer-return", 1, true);
            current("same-writer-delay", 3, true);
            external_changes();
            creations();
            portrait();
            for (i, name) in ["object-no-id", "object-before", "object-after"]
                .iter()
                .enumerate()
            {
                prepare(name);
                resume(name, i as u8);
            }
            for name in stages {
                prepare(name);
            }
        }
        "second" => {
            for (i, name) in stages.iter().enumerate() {
                resume(name, i as u8);
            }
        }
        _ => panic!("unexpected study mode"),
    }
    println!(
        "{}",
        json!({"complete":arm,"phase":args[1],"pid":std::process::id()})
    );
}
