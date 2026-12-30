//! One OS lease for all overlapping GUI operations. CLI tools take the same
//! lease for their whole transaction; a GUI batch retains it between frames.
use crate::{agent_files, files::SidecarStore, source_revision};
use serde_json::{json,Value};
use sha2::{Digest,Sha256};
use std::{collections::HashMap, hash::{BuildHasher, RandomState}, fs::File, path::{Path, PathBuf}, sync::{Arc, Mutex}};

#[derive(Default)]
struct Active { file: Option<File>, users: usize, batch: Option<u64>, serial: u64 }
#[derive(Default)]
struct Versions {
    // A read never advances a writer. Only completed mutations invalidate a snapshot.
    generation: HashMap<PathBuf, u64>,
    portrait_created: HashMap<PathBuf, String>,
    session: RandomState,
}

#[derive(Debug, serde::Serialize)]
pub struct Saved {
    pub path: PathBuf,
    pub token: Value,
}

const CONFLICT: &str = "EXTERNAL_EDIT_CONFLICT: This photo was edited by another process. Your unsaved edits are preserved; reload the photo to use the saved external edits.";

impl Versions {
    fn changed(&mut self, key: &Path) {
        *self.generation.entry(key.to_owned()).or_default() += 1;
        self.portrait_created.remove(key);
    }

    // Portrait apply and undo use the same stamp as editor saves. Comparing
    // the content digest alone accepts stale previews after A -> B -> A.
    fn portrait_revision(&self, source: &str, key: &Path, disk: &Option<Value>) -> Result<String, String> {
        let token = self.token(Some(source), key, disk)?;
        token["stamp"].as_str().map(str::to_owned).ok_or_else(|| CONFLICT.into())
    }

    fn token(&self, source: Option<&str>, key: &Path, disk: &Option<Value>) -> Result<Value, String> {
        self.token_at(source, key, key, disk)
    }

    fn apply_legacy(&self, store: &SidecarStore, image: &Path, record: &Path, value: &Value, expected: &str) -> Result<(), String> {
        store.save_legacy(image, record, value, || {
            let (current, found) = store.lookup(image)?;
            let source = source_revision::read(image).ok_or("EXTERNAL_EDIT_CONFLICT")?;
            let actual = self.token_at(Some(&source), &store.path_for(image), &found, &current)?;
            if found != record || actual["stamp"] != expected {
                return Err("EXTERNAL_EDIT_CONFLICT".into());
            }
            Ok(())
        })
    }

    fn token_at(&self, source: Option<&str>, key: &Path, record: &Path, disk: &Option<Value>) -> Result<Value, String> {
        let base = revision(disk);
        // Atomic replacements by other processes also count, even if the
        // contents cycle back to A. Include times for in-place external edits.
        let document = if disk.is_some() {
            // Preserve the full file identity, including its resolved path,
            // and use the same change-time evidence as the original photo.
            Some((crate::files::identity(record).to_string(), source_revision::read(record).ok_or(CONFLICT)?))
        } else {
            None
        };
        // The source can be replaced independently of its edit, including
        // before the first save. This covers ordinary photos and pair files.
        let stamp = self.session.hash_one((
            key, &base, self.generation.get(key), document, source,
        ));
        Ok(json!({"key": key, "base": base, "stamp": format!("{stamp:016x}")}))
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
    // Keep preview reads under the same lease and mutex as editor snapshots.
    // A thumbnail needs no token. For comparisons we return only the stamp,
    // never a save receipt or a legacy document's embedded revision.
    pub fn preview(&self, store: &SidecarStore, image: &Path, snapshot: bool) -> Result<Option<Value>, String> {
        let versions = self.versions.lock().map_err(|e| e.to_string())?;
        let (mut raw, record) = store.lookup(image)?;
        if let Some(object) = raw.as_mut().and_then(Value::as_object_mut) {
            object.remove("_spkRevision");
        }
        if !snapshot {
            return Ok(raw);
        }
        let source = source_revision::read(image).ok_or(CONFLICT)?;
        let token = versions.token_at(Some(&source), &store.path_for(image), &record, &raw)?;
        Ok(Some(json!({"raw": raw, "token": {"stamp": token["stamp"]}})))
    }

    // A batch preview owns an exact disk revision. Do not follow the editor's
    // autosave chain across a new user edit. Null only restores a newly created
    // portrait document, and only while that exact saved revision is current.
    pub fn portrait_swap(&self, store: &SidecarStore, image: &Path, expected: &str, next: Option<Value>) -> Result<String, String> {
        let mut versions = self.versions.lock().map_err(|e| e.to_string())?;
        let (disk, record) = store.lookup(image)?;
        let key = store.path_for(image);
        let source = source_revision::read(image).ok_or("EXTERNAL_EDIT_CONFLICT")?;
        let token = versions.token_at(Some(&source), &key, &record, &disk)?;
        if token["stamp"] != expected {
            return Err("EXTERNAL_EDIT_CONFLICT".into());
        }
        let written = if let Some(mut value) = next {
            value.as_object_mut().ok_or("Invalid edit")?.remove("_spkRevision");
            value["source"] = crate::files::identity(image);
            // An explicit apply may migrate the matching legacy recipe, but
            // only after validating the exact record that was actually seen.
            if record != key {
                versions.apply_legacy(store, image, &record, &value, expected)?;
            } else {
                store.save(image, &value)?;
            }
            Some(value)
        } else {
            let created = disk.as_ref().and_then(|v| v.pointer("/adjustments/local")).and_then(Value::as_array)
                .is_some_and(|layers| layers.iter().any(|layer| layer["id"] == "clearroll-portrait-fill"));
            if !created || versions.portrait_created.get(&key).map(String::as_str) != Some(expected) {
                return Err("Not a new portrait sidecar".into());
            }
            if store.has_legacy(image)? {
                return Err("EXTERNAL_EDIT_CONFLICT".into());
            }
            store.remove(image)?;
            None
        };
        versions.changed(&key);
        // The swap committed. Bind its undo to the source we checked, even
        // if an external application replaces that file during readback.
        let (readback, path) = store.lookup(image)?;
        if path != key || readback != written {
            return Err("EXTERNAL_EDIT_CONFLICT".into());
        }
        let applied = versions.portrait_revision(&source, &key, &readback)?;
        if disk.is_none() {
            versions.portrait_created.insert(key, applied.clone());
        }
        Ok(applied)
    }

    // Keep a never-edited photo distinct from an empty recipe. Its first
    // write still needs the exact source and generation captured at read time.
    pub fn snapshot(&self, store: &SidecarStore, image: &Path) -> Result<Value, String> {
        let versions = self.versions.lock().map_err(|e| e.to_string())?;
        let raw = store.load(image)?;
        let token = versions.token(source_revision::read(image).as_deref(), &store.path_for(image), &raw)?;
        Ok(json!({ "raw": raw, "token": token }))
    }

    pub fn load(&self, store: &SidecarStore, image: &Path) -> Result<Option<Value>, String> {
        let versions = self.versions.lock().map_err(|e| e.to_string())?;
        let mut disk = store.load(image)?;
        if disk.is_some() {
            let token = versions.token(source_revision::read(image).as_deref(), &store.path_for(image), &disk)?;
            if let Some(value) = &mut disk {
                value["_spkRevision"] = token;
            }
        }
        Ok(disk)
    }

    // The two files still have separate writes. Recheck the first receipt
    // under the lease for the second one, then retire it before releasing.
    pub fn save_pair(&self, store: &SidecarStore, pairs: &crate::pairs::PairStore,
                     image: &Path, pair: &Value, receipt: &Value) -> Result<Value, String> {
        let mut versions = self.versions.lock().map_err(|e| e.to_string())?;
        if !crate::pairs::is_pair(image) || !image.is_file() {
            return Err(CONFLICT.into());
        }
        let key = store.path_for(image);
        let (disk, record) = store.lookup(image)?;
        let source = source_revision::read(image).ok_or(CONFLICT)?;
        if record != key || disk.is_none() || &versions.token(Some(&source), &key, &disk)? != receipt {
            return Err(CONFLICT.into());
        }
        pairs.save(image, pair)?;
        versions.changed(&key);
        let updated = source_revision::read(image).ok_or(CONFLICT)?;
        versions.token(Some(&updated), &key, &disk)
    }

    pub fn save(&self, store: &SidecarStore, image: &Path, value: &Value) -> Result<Saved, String> {
        let mut versions = self.versions.lock().map_err(|e| e.to_string())?;
        let key = store.path_for(image);
        let mut clean = value.clone();
        let token = clean.as_object_mut().ok_or("Invalid edit")?.remove("_spkRevision");
        let (disk, record) = store.lookup(image)?;
        if record != key {
            return Err(CONFLICT.into());
        }
        let source = source_revision::read(image).ok_or(CONFLICT)?;
        match (token, &disk) {
            (None, None) => {}
            (Some(token), _) if token == versions.token(Some(&source), &key, &disk)? => {}
            _ => return Err(CONFLICT.into()),
        }
        let path = store.save(image, &clean)?;
        versions.changed(&key);
        // Issue the receipt under the same mutex and OS lease. Never adopt
        // another writer's contents as the baseline of this draft.
        clean["source"] = crate::files::identity(image);
        let (applied, path_read) = store.lookup(image)?;
        if path_read != key || applied.as_ref() != Some(&clean) {
            return Err(CONFLICT.into());
        }
        Ok(Saved { token: versions.token(Some(&source), &key, &applied)?, path })
    }
}
fn revision(value:&Option<Value>)->String{
    value.as_ref().map(|v|{let mut clean=v.clone();if let Some(o)=clean.as_object_mut(){o.remove("_spkRevision");}
        Sha256::digest(serde_json::to_vec(&clean).unwrap()).iter().map(|b|format!("{b:02x}")).collect()}).unwrap_or_else(||"missing".into())
}

#[cfg(test)] mod receipts;
#[cfg(test)] mod preview;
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
        let initial = w.snapshot(&store, &photo).unwrap();
        let empty = initial["token"]["stamp"].as_str().unwrap();
        assert!(w.portrait_swap(&store, &photo, "missing", Some(fill.clone())).is_err());
        let revision = w.portrait_swap(&store, &photo, empty, Some(fill.clone())).unwrap();
        assert!(w.portrait_swap(&store, &photo, empty, Some(fill.clone())).is_err());
        let restored = w.portrait_swap(&store, &photo, &revision, None).unwrap();
        assert_ne!(restored, empty);
        assert!(w.portrait_swap(&store, &photo, empty, Some(fill.clone())).is_err());
        assert_eq!(w.save(&store, &photo, &json!({"_spkRevision":initial["token"]})).unwrap_err(), CONFLICT);
        assert!(!store.path_for(&photo).exists());
        assert_eq!(w.snapshot(&store, &photo).unwrap()["token"]["stamp"], restored);
        let applied = w.portrait_swap(&store, &photo, &restored, Some(fill)).unwrap();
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
        assert!(w.load(&store,&image).unwrap().is_none());let original=json!({"edit":1});let first=w.save(&store,&image,&original).unwrap();
        assert!(w.save(&store,&image,&json!({"edit":11})).is_err());
        w.save(&store,&image,&json!({"edit":11,"_spkRevision":first.token})).unwrap();
        let mut snapshot=w.load(&store,&image).unwrap().unwrap();
        store.save(&image,&json!({"edit":2})).unwrap();
        let mut fresh=w.load(&store,&image).unwrap().unwrap(); // background read cannot rebase the old edit
        snapshot["edit"]=json!(3);
        assert!(w.save(&store,&image,&snapshot).unwrap_err().starts_with("EXTERNAL_EDIT_CONFLICT"));
        assert_eq!(store.load(&image).unwrap().unwrap()["edit"],2);
        fresh["edit"]=json!(4);let next=w.save(&store,&image,&fresh).unwrap();
        fresh["_spkRevision"]=next.token;
        fresh["edit"]=json!(5);w.save(&store,&image,&fresh).unwrap();
        let final_value=store.load(&image).unwrap().unwrap();assert_eq!(final_value["edit"],5);assert!(final_value.get("_spkRevision").is_none());
        let _=std::fs::remove_dir_all(root);
    }
}
