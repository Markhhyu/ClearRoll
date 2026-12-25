//! One OS lease for all overlapping GUI operations. CLI tools take the same
//! lease for their whole transaction; a GUI batch retains it between frames.
use crate::{agent_files, files::SidecarStore};
use serde_json::{json,Value};
use sha2::{Digest,Sha256};
use std::{collections::HashMap, fs::File, path::{Path, PathBuf}, sync::{Arc, Mutex}};

#[derive(Default)]
struct Active { file: Option<File>, users: usize, batch: Option<u64>, serial: u64 }
// Content may repeat across undo and A -> B -> A. A fresh read must
// be distinguishable from a stale snapshot with the same content.
struct Writer {
    owner: Option<u64>,
    base: String,
    expected: String,
    issued_at_save: u64,
}

#[derive(Default)]
struct Versions {
    issued: u64,
    writers: HashMap<PathBuf, Writer>,
    portraits: HashMap<PathBuf, String>,
}

impl Versions {
    fn record(&mut self, key: PathBuf, owner: Option<u64>, base: String, expected: String) {
        self.writers.insert(key, Writer { owner, base, expected, issued_at_save: self.issued });
    }

    fn accepts(&self, key: &Path, reader: u64, base: &str, disk: &str) -> bool {
        if let Some(last) = self.writers.get(key) {
            if last.owner == Some(reader) {
                return last.base == base && last.expected == disk;
            }
            // A successful intervening save retires competing snapshots.
            // Loading a thumbnail, on its own, never retires the writer.
            if reader <= last.issued_at_save {
                return reader == 0 && last.owner.is_none() && disk == "missing" && base == disk;
            }
        }
        base == disk
    }
}

pub struct Workspace { root: PathBuf, active: Mutex<Active>, versions: Mutex<Versions> }
pub struct Guard(Arc<Workspace>);
impl Drop for Guard {
    fn drop(&mut self) { if let Ok(mut a)=self.0.active.lock(){ a.users-=1; if a.users==0&&a.batch.is_none(){a.file=None;} } }
}
impl Workspace {
    pub fn new(root: PathBuf) -> Arc<Self> { Arc::new(Self{root,active:Mutex::new(Active::default()),versions:Mutex::new(Versions::default())}) }
    pub fn enter(self: &Arc<Self>) -> Result<Guard,String> {
        let mut a=self.active.lock().map_err(|e|e.to_string())?;
        if a.file.is_none(){a.file=Some(agent_files::acquire(&self.root)?);}
        a.users+=1; Ok(Guard(Arc::clone(self)))
    }
    pub fn begin(&self) -> Result<u64,String> {
        let mut a=self.active.lock().map_err(|e|e.to_string())?;
        if a.batch.is_some(){return Err("A workspace batch is already running".into())}
        if a.file.is_none(){a.file=Some(agent_files::acquire(&self.root)?);}
        a.serial+=1; let token=a.serial;a.batch=Some(token);Ok(token)
    }
    pub fn end(&self,token:u64) -> Result<(),String> {
        let mut a=self.active.lock().map_err(|e|e.to_string())?;
        if a.batch!=Some(token){return Err("Workspace batch token does not match".into())}
        a.batch=None;if a.users==0{a.file=None;}Ok(())
    }
    // A batch preview owns an exact disk revision. Do not follow the editor's
    // autosave chain across a new user edit. Null only restores a newly created
    // portrait document, and only while that exact saved revision is current.
    pub fn portrait_swap(&self, store: &SidecarStore, image: &Path, expected: &str, next: Option<Value>) -> Result<String, String> {
        let mut versions = self.versions.lock().map_err(|e| e.to_string())?;
        let disk = store.load(image)?;
        let key = store.path_for(image);
        if revision(&disk) != expected || !image.is_file() {
            return Err("EXTERNAL_EDIT_CONFLICT".into());
        }
        if let Some(mut value) = next {
            value.as_object_mut().ok_or("Invalid edit")?.remove("_spkRevision");
            store.save(image, &value)?;
        } else {
            let created = disk.as_ref().and_then(|v| v.pointer("/adjustments/local")).and_then(Value::as_array)
                .is_some_and(|layers| layers.iter().any(|layer| layer["id"] == "clearroll-portrait-fill"));
            if !created || versions.portraits.get(&key).map(String::as_str) != Some(expected) {
                return Err("Not a new portrait sidecar".into());
            }
            store.remove(image)?;
        }
        let applied = revision(&store.load(image)?);
        versions.record(key.clone(), None, String::new(), applied.clone());
        if disk.is_none() {
            versions.portraits.insert(key, applied.clone());
        } else {
            versions.portraits.remove(&key);
        }
        Ok(applied)
    }
    pub fn load(&self,store:&SidecarStore,image:&Path)->Result<Option<Value>,String>{
        let mut versions = self.versions.lock().map_err(|e| e.to_string())?;
        let mut value = store.load(image)?;
        let base = revision(&value);
        if let Some(v) = value.as_mut() {
            // Opaque UI-only marker. Keep base intact for exact portrait swaps.
            // Use only integers which round-trip through WebView JSON.
            if versions.issued >= (1_u64 << 53) - 1 {
                return Err("Sidecar read id exhausted".into());
            }
            versions.issued += 1;
            v["_spkRevision"] = json!({"key":store.path_for(image),"base":base,"reader":versions.issued});
        }
        Ok(value)
    }
    pub fn save(&self,store:&SidecarStore,image:&Path,value:&Value)->Result<PathBuf,String>{
        let mut versions = self.versions.lock().map_err(|e| e.to_string())?;
        let key = store.path_for(image);
        let disk = revision(&store.load(image)?);
        // A never-saved document has no token. It cannot replace an existing
        // file or borrow the reader of a different photo.
        let (reader, base) = if let Some(token) = value.get("_spkRevision") {
            let reader = token["reader"].as_u64().ok_or("Invalid sidecar revision")?;
            let base = token["base"].as_str().ok_or("Invalid sidecar revision")?;
            if reader == 0 || reader > versions.issued || !token["key"].is_string()
                || base.len() != 64 || !base.bytes().all(|b| b.is_ascii_hexdigit()) {
                return Err("Invalid sidecar revision".into());
            }
            if token["key"] == json!(key) {
                (reader, base)
            } else if disk == "missing" {
                // Importing an external pair can seed a new local recipe.
                (0, "missing")
            } else {
                return Err("EXTERNAL_EDIT_CONFLICT".into());
            }
        } else { (0, "missing") };
        if !versions.accepts(&key, reader, base, &disk) {
            return Err("EXTERNAL_EDIT_CONFLICT: This photo was edited by another process. Your unsaved edits are preserved; reload the photo to use the saved external edits.".into())
        }
        let mut clean=value.clone();if let Some(o)=clean.as_object_mut(){o.remove("_spkRevision");}
        let path = store.save(image, &clean)?;
        versions.record(key, Some(reader), base.to_owned(), revision(&store.load(image)?));
        Ok(path)
    }
}
fn revision(value:&Option<Value>)->String{
    value.as_ref().map(|v|{let mut clean=v.clone();if let Some(o)=clean.as_object_mut(){o.remove("_spkRevision");}
        Sha256::digest(serde_json::to_vec(&clean).unwrap()).iter().map(|b|format!("{b:02x}")).collect()}).unwrap_or_else(||"missing".into())
}

#[cfg(test)] mod tests {
    use super::*;use serde_json::json;
    #[test] fn overlapping_gui_and_batch_exclude_agents_and_release_on_drop(){
        let root=std::env::temp_dir().join(format!("spk-workspace-{}",std::process::id()));
        let w=Workspace::new(root.clone());let g=w.enter().unwrap();let h=w.enter().unwrap();
        assert!(agent_files::acquire(&root).is_err());drop(g);assert!(agent_files::acquire(&root).is_err());
        let token=w.begin().unwrap();drop(h);assert!(agent_files::acquire(&root).is_err());
        assert!(w.end(token+1).is_err());w.end(token).unwrap();let cli=agent_files::acquire(&root).unwrap();
        assert!(w.enter().is_err());assert!(w.begin().is_err());drop(cli);drop(w.enter().unwrap());
        let _=std::fs::remove_dir_all(root);
    }
    #[test]
    fn portrait_undo_only_restores_the_revision_it_wrote() {
        let root = std::env::temp_dir().join(format!("spk-portrait-{}", std::process::id()));
        let store = SidecarStore { dir: root.join("Sidecars") };
        std::fs::create_dir_all(&store.dir).unwrap();
        let w = Workspace::new(root.clone());
        let photo = root.join("face.jpg");
        std::fs::write(&photo, b"fixture").unwrap();
        let fill = json!({"adjustments":{"local":[{"id":"clearroll-portrait-fill"}]}});
        let revision = w.portrait_swap(&store, &photo, "missing", Some(fill.clone())).unwrap();
        assert!(w.portrait_swap(&store, &photo, "missing", Some(fill.clone())).is_err());
        assert_eq!(w.portrait_swap(&store, &photo, &revision, None).unwrap(), "missing");
        let applied = w.portrait_swap(&store, &photo, "missing", Some(fill)).unwrap();
        store.save(&photo, &json!({"other":true})).unwrap();
        assert!(w.portrait_swap(&store, &photo, &applied, None).is_err());
        assert_eq!(store.load(&photo).unwrap().unwrap()["other"], true);
        let _ = std::fs::remove_dir_all(root);
    }
    #[test]
    fn unreadable_edits_survive_load_and_save_attempts() {
        let root = std::env::temp_dir().join(format!("spk-unreadable-{}", std::process::id()));
        let store = SidecarStore { dir: root.join("Sidecars") };
        std::fs::create_dir_all(&store.dir).unwrap();
        let w = Workspace::new(root.clone());
        let image = root.join("photo.tif");
        std::fs::write(&image, b"fixture").unwrap();
        let own = store.path_for(&image);
        let neighbour = root.join("photo.tif.spektra.json");
        let fallback = br#"{"params":{"edit":1}}"#;
        std::fs::write(&neighbour, fallback).unwrap();
        for broken in ["{", "[]", "null", "42", ""] {
            std::fs::write(&own, broken).unwrap();
            assert!(w.load(&store, &image).is_err());
            let edit = json!({"params":{"edit":2}});
            assert!(w.save(&store, &image, &edit).is_err());
            assert!(agent_files::save_agent_sidecar(&root, &store, &image, &edit).is_err());
            assert_eq!(std::fs::read(&own).unwrap(), broken.as_bytes());
            assert_eq!(std::fs::read(&neighbour).unwrap(), fallback);
            assert!(!root.join("Agents/changed.json").exists());
        }
        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn absent_and_unreadable_sidecars_are_distinct() {
        let root = std::env::temp_dir().join(format!("spk-neighbour-error-{}", std::process::id()));
        let store = SidecarStore { dir: root.join("Sidecars") };
        std::fs::create_dir_all(&store.dir).unwrap();
        let w = Workspace::new(root.clone());
        let image = root.join("photo.tif");
        std::fs::write(&image, b"fixture").unwrap();
        // Unrelated broken files must not block the moved-photo lookup.
        std::fs::write(store.dir.join("other.spektra.json"), b"{").unwrap();
        assert!(w.load(&store, &image).unwrap().is_none());
        let neighbour = image.with_extension("spektra.json");
        std::fs::write(&neighbour, b"[").unwrap();
        assert!(w.load(&store, &image).is_err());
        assert!(w.save(&store, &image, &json!({"edit":1})).is_err());
        assert!(!store.path_for(&image).exists());
        assert_eq!(std::fs::read(&neighbour).unwrap(), b"[");
        std::fs::remove_file(&neighbour).unwrap();
        // Use a directory to reproduce a read error even under an elevated runner.
        std::fs::create_dir(store.path_for(&image)).unwrap();
        assert!(w.load(&store, &image).is_err());
        assert!(store.path_for(&image).is_dir());
        let _ = std::fs::remove_dir_all(root);
    }

    #[test] fn external_sidecar_edits_are_not_overwritten(){
        let root=std::env::temp_dir().join(format!("spk-conflict-{}",std::process::id()));std::fs::create_dir_all(&root).unwrap();
        let image=root.join("source.png");std::fs::write(&image,b"fixture").unwrap();
        let store=SidecarStore{dir:root.join("Sidecars")};let w=Workspace::new(root.clone());
        assert!(w.load(&store,&image).unwrap().is_none());let original=json!({"edit":1});w.save(&store,&image,&original).unwrap();
        w.save(&store,&image,&json!({"edit":11})).unwrap(); // same local snapshot chain
        let mut snapshot=w.load(&store,&image).unwrap().unwrap();
        store.save(&image,&json!({"edit":2})).unwrap();
        let mut fresh=w.load(&store,&image).unwrap().unwrap(); // background read cannot rebase the old edit
        snapshot["edit"]=json!(3);
        assert!(w.save(&store,&image,&snapshot).unwrap_err().starts_with("EXTERNAL_EDIT_CONFLICT"));
        assert_eq!(store.load(&image).unwrap().unwrap()["edit"],2);
        fresh["edit"]=json!(4);w.save(&store,&image,&fresh).unwrap();
        fresh["edit"]=json!(5);w.save(&store,&image,&fresh).unwrap();
        let final_value=store.load(&image).unwrap().unwrap();assert_eq!(final_value["edit"],5);assert!(final_value.get("_spkRevision").is_none());
        let _=std::fs::remove_dir_all(root);
    }

    #[test]
    fn returning_to_same_recipe_can_start_a_new_autosave_chain() {
        let root = std::env::temp_dir().join(format!("spk-revisit-{}", std::process::id()));
        let store = SidecarStore { dir: root.join("Sidecars") };
        std::fs::create_dir_all(&store.dir).unwrap();
        let photo = root.join("sample.png");
        std::fs::write(&photo, b"fixture").unwrap();
        let w = Workspace::new(root.clone());
        exercise_workspace_aba(&w, &store, &photo);
        assert_eq!(w.versions.lock().unwrap().writers.len(), 1);
        let other = root.join("other.png");
        std::fs::write(&other, b"fixture").unwrap();
        let snapshot = w.load(&store, &photo).unwrap().unwrap();
        w.save(&store, &other, &snapshot).unwrap();
        assert!(w.save(&store, &other, &snapshot).is_err());
        assert!(w.save(&store, &other, &json!({"_spkRevision":{}})).is_err());
        w.save(&store, &other, &json!({"edit": 10})).unwrap();
        store.remove(&other).unwrap();
        assert!(w.save(&store, &other, &json!({"edit": 11})).is_err());
        assert!(store.load(&other).unwrap().is_none());
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn reopened_workspace_keeps_the_last_save_and_requires_a_fresh_read() {
        let root = std::env::temp_dir().join(format!("spk-reopen-{}", std::process::id()));
        let store = SidecarStore { dir: root.join("Sidecars") };
        std::fs::create_dir_all(&store.dir).unwrap();
        let photo = root.join("sample.png");
        std::fs::write(&photo, b"fixture").unwrap();
        let w = Workspace::new(root.clone());
        store.save(&photo, &json!({"edit": 1, "processVersion": 1})).unwrap();
        let a = w.load(&store, &photo).unwrap().unwrap();
        let mut b_draft = a.clone();
        b_draft["edit"] = json!(2);
        b_draft["processVersion"] = json!(2);
        w.save(&store, &photo, &b_draft).unwrap();
        let b = w.load(&store, &photo).unwrap().unwrap();
        let mut back = b.clone();
        back["edit"] = json!(1);
        back["processVersion"] = json!(1);
        w.save(&store, &photo, &back).unwrap();
        let mut stale = a.clone();
        stale["edit"] = json!(3);
        assert!(w.save(&store, &photo, &stale).unwrap_err().contains("EXTERNAL_EDIT_CONFLICT"));
        assert_eq!(store.load(&photo).unwrap().unwrap()["edit"], 1);

        let reopened_workspace = Workspace::new(root.clone());
        let reopened = reopened_workspace.load(&store, &photo).unwrap().unwrap();
        assert_eq!(reopened["edit"], 1);
        let mut next = reopened.clone();
        next["edit"] = json!(4);
        reopened_workspace.save(&store, &photo, &next).unwrap();
        assert_eq!(store.load(&photo).unwrap().unwrap()["edit"], 4);

        store.save(&photo, &json!({"edit": 5, "processVersion": 1})).unwrap();
        let mut blocked = reopened.clone();
        blocked["edit"] = json!(6);
        assert!(reopened_workspace.save(&store, &photo, &blocked)
            .unwrap_err().starts_with("EXTERNAL_EDIT_CONFLICT"));
        assert_eq!(store.load(&photo).unwrap().unwrap()["edit"], 5);
        let fresh = reopened_workspace.load(&store, &photo).unwrap().unwrap();
        let mut accepted = fresh.clone();
        accepted["edit"] = json!(7);
        reopened_workspace.save(&store, &photo, &accepted).unwrap();
        assert_eq!(store.load(&photo).unwrap().unwrap()["edit"], 7);
        std::fs::remove_dir_all(root).unwrap();
    }

    fn exercise_workspace_aba(w: &Workspace, store: &SidecarStore, image: &Path) {
        let put = |owner: &Value, n: u64| {
            let mut draft = owner.clone();
            draft["edit"] = json!(n);
            w.save(store, image, &draft)
        };
        let get = || w.load(store, image).unwrap().unwrap();
        let verify = |n: u64| {
            let disk = store.load(image).unwrap().unwrap();
            assert_eq!(disk["edit"], json!(n));
            assert!(disk.get("_spkRevision").is_none());
        };
        let reject = |owner: &Value, old: u64| {
            assert!(put(owner, 999).unwrap_err().contains("EXTERNAL_EDIT_CONFLICT"));
            verify(old);
        };
        store.save(image, &json!({"edit": 1})).unwrap();
        let a = get();
        put(&a, 2).unwrap();
        let b = get();
        put(&b, 1).unwrap();
        let fresh = get();
        reject(&a, 1);
        put(&fresh, 3).unwrap();
        let _background = get();
        put(&fresh, 4).unwrap();
        verify(4);
        reject(&b, 4);

        let owner = get();
        let rival = get();
        put(&owner, 5).unwrap();
        reject(&rival, 5);
        let replacement = get();
        put(&replacement, 6).unwrap();
        put(&replacement, 5).unwrap();
        reject(&owner, 5);

        let current = get();
        put(&current, 7).unwrap();
        store.save(image, &json!({"edit": 5})).unwrap();
        let restored = get();
        reject(&current, 5);
        reject(&replacement, 5);
        put(&restored, 8).unwrap();
        put(&restored, 9).unwrap();
        verify(9);
    }
}
