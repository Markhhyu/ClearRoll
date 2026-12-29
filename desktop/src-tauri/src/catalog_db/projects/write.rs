use super::*;
use std::collections::HashSet;

pub(super) fn plan(c: &mut Value, a: &Value) -> Result<()> {
    let mut shots = vec![];
    let mut ids = HashSet::new();
    let old = array(&c["project"], "shots");
    for item in array(a, "shots") {
        let mut shot = if let Some(key) = item["id"].as_str() {
            if !ids.insert(key) {
                return Err("Duplicate shot".into());
            }
            old.iter()
                .find(|s| s["id"] == key)
                .ok_or("Unknown shot ID")?
                .clone()
        } else {
            json!({"id":id("shot"),"paths":[]})
        };
        shot["title"] = json!(string(&item["title"])?.trim());
        shots.push(shot);
    }
    if old.iter().any(|s| {
        !array(s, "paths").is_empty() && !ids.contains(s["id"].as_str().unwrap_or_default())
    }) {
        return Err("Move assigned photos before removing a shot".into());
    }
    c["name"] = json!(string(&a["name"])?.trim());
    c["project"]["shots"] = json!(shots);
    if let Some(brief) = a["brief"].as_str() {
        c["project"]["brief"] = json!(brief.trim());
    }
    Ok(())
}

pub(super) fn link(tx: &Connection, c: &mut Value, entries: &mut Entries, a: &Value) -> Result<()> {
    if !array(&c["project"], "shots")
        .iter()
        .any(|s| s["id"] == a["shotId"])
    {
        return Err("Unknown shot".into());
    }
    let mut added = vec![];
    let mut seen = HashSet::new();
    let stored_keys: HashMap<_, _> = entries.keys().map(|k| (path_key(k), k.clone())).collect();
    for p in array(a, "paths") {
        let raw = string(p)?;
        let normalized = if cfg!(windows) {
            raw.replace('/', "\\")
        } else {
            raw.to_owned()
        };
        let path = Path::new(&normalized);
        if !path.is_absolute()
            || !path.is_file()
            || !(crate::files::is_image(path) || crate::pairs::is_pair(path))
        {
            return Err("Expected an existing absolute photograph path".into());
        }
        let key = normalized.to_lowercase();
        let key = stored_keys.get(&key).cloned().unwrap_or(key);
        if !seen.insert(key.clone()) {
            return Err("Duplicate path".into());
        }
        if let Some(entry) = entries.get(&key) {
            if !cfg!(windows) && entry["path"] != *p {
                return Err("Case-conflicting path".into());
            }
        } else {
            let meta = path.metadata().map_err(|e| e.to_string())?;
            let mtime = meta
                .modified()
                .ok()
                .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
                .map(|d| d.as_millis() as u64)
                .unwrap_or_default();
            let folder = path.parent().ok_or("Missing folder")?;
            let entry = json!({"path":path,"folder":folder,"name":path.file_name().and_then(|n|n.to_str()),"size":meta.len(),"mtimeMs":mtime,"importedAt":now(),
                "rating":0,"flag":"none","keywords":[],"edited":false,"thumb":false,"label":"none","title":"","caption":""});
            entries.insert(key.clone(), entry.clone());
            added.push(entry);
            tx.execute(
                "INSERT OR IGNORE INTO folders(path,json) VALUES(?1,?2)",
                rusqlite::params![
                    folder.to_string_lossy(),
                    json!({"path":folder,"addedAt":now()}).to_string()
                ],
            )
            .map_err(|e| e.to_string())?;
        }
        let key = json!(key);
        let members = rows(&mut c["paths"])?;
        if !members.contains(&key) {
            members.push(key.clone());
        }
        for shot in rows(&mut c["project"]["shots"])? {
            let here = shot["id"] == a["shotId"];
            let paths = rows(&mut shot["paths"])?;
            if !here {
                paths.retain(|v| *v != key)
            } else if !paths.contains(&key) {
                paths.push(key.clone())
            }
        }
    }
    upsert_rows(tx, "entries", "path", &added)?;
    Ok(())
}

pub(super) fn review(tx: &Connection, c: &Value, entries: &mut Entries, a: &Value) -> Result<()> {
    let mut changed = vec![];
    let mut seen = HashSet::new();
    for item in array(a, "items") {
        let key = string(&item["path"])?.to_lowercase();
        if !seen.insert(key.clone()) || !array(c, "paths").contains(&json!(key)) {
            return Err("Duplicate or unrelated photograph".into());
        }
        let entry = entries.get_mut(&key).ok_or("Not in library")?;
        if item["flag"].is_null() && item["rating"].is_null() {
            return Err("Supply rating or flag".into());
        }
        for field in ["flag", "rating"] {
            if let Some(v) = item.get(field) {
                entry[field] = v.clone();
            }
        }
        changed.push(entry.clone());
    }
    upsert_rows(tx, "entries", "path", &changed)?;
    Ok(())
}

fn verified(project: &Value, files: &[Value]) -> Result<()> {
    let mut seen = HashSet::new();
    for file in files {
        if !seen.insert(content::key(string(&file["path"])?)) {
            return Err("Duplicate project export".into());
        }
        let state = content::output(project, file).map_or(content::UNKNOWN, content::status);
        if state != content::MATCHED {
            return Err(format!(
                "Project output content is {state}. Read project_media again."
            ));
        }
    }
    Ok(())
}

pub(super) fn draft(c: &mut Value, a: &Value) -> Result<()> {
    let channel = string(&a["channel"])?;
    let project = &mut c["project"];
    let mut draft = project["drafts"][channel].clone();
    if draft.is_null() {
        draft = json!({"title":"","body":"","tags":"","detail":"","activity":"","media":[],"mood":"light"});
    }
    let fields = a["draft"]
        .as_object()
        .filter(|o| !o.is_empty())
        .ok_or("Supply a draft field")?;
    for (key, v) in fields {
        if !draft.is_object() {
            return Err("Invalid stored draft".into());
        }
        draft[key] = v.clone();
    }
    verified(project, array(&draft, "media"))?;
    if !project["drafts"].is_null() && !project["drafts"].is_object() {
        return Err("Invalid stored drafts".into());
    }
    project["drafts"][channel] = draft;
    Ok(())
}

/// Record the exact exported version, independently of any editable draft.
/// Collages may have several source rows for the same output.
pub(super) fn publication(c: &mut Value, a: &Value) -> Result<()> {
    let media = array(a, "media");
    if media.is_empty() {
        return Err("Missing project exports".into());
    }
    verified(&c["project"], media)?;
    let outputs = rows(&mut c["project"]["outputs"])?;
    for output in outputs.iter_mut().filter(|o| {
        media
            .iter()
            .any(|file| file["path"] == o["path"] && file["exportedAt"] == o["exportedAt"])
    }) {
        let mut channels = array(output, "publishedOn").to_vec();
        if a["status"] == "published" {
            if !channels.contains(&a["channel"]) {
                channels.push(a["channel"].clone());
            }
        } else {
            channels.retain(|channel| channel != &a["channel"]);
        }
        if channels.is_empty() {
            output
                .as_object_mut()
                .ok_or("Invalid output")?
                .remove("publishedOn");
        } else {
            output["publishedOn"] = Value::Array(channels);
        }
    }
    Ok(())
}

/// Superseded versions keep their channel links, separate from current media.
pub(super) fn replace(project: &mut Value, output: &Value) -> Result<()> {
    let key = content::key(string(&output["path"])?);
    let same = |v: &Value| v["path"].as_str().is_some_and(|s| content::key(s) == key);
    let outputs = rows(&mut project["outputs"])?;
    let mut previous = Vec::new();
    outputs.retain(|o| {
        if !same(o) {
            return true;
        }
        previous.push(o.clone());
        false
    });
    outputs.insert(0, output.clone());
    if previous.is_empty() {
        return Ok(());
    }
    if let Some(drafts) = project.get_mut("drafts").and_then(Value::as_object_mut) {
        for (channel, draft) in drafts {
            if let Some(media) = draft.get_mut("media").and_then(Value::as_array_mut) {
                media.retain(|file| {
                    if !same(file) {
                        return true;
                    }
                    let mut archived = false;
                    for old in &mut previous {
                        if old["exportedAt"] == file["exportedAt"] {
                            let mut links = array(old, "draftChannels").to_vec();
                            let name = json!(channel);
                            if !links.contains(&name) {
                                links.push(name)
                            }
                            old["draftChannels"] = Value::Array(links);
                            archived = true;
                        }
                    }
                    !archived
                })
            }
        }
    }
    if project["outputHistory"].is_null() {
        project["outputHistory"] = json!([])
    }
    rows(&mut project["outputHistory"])?.splice(0..0, previous);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn publication_checks_every_version_before_marking_all_collage_rows() {
        let root = tempfile::tempdir().unwrap();
        let path = root.path().join("a.jpg");
        std::fs::write(&path, b"abc").unwrap();
        let hash = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";
        let mut c = json!({"project":{"outputs":[
            {"path":path,"source":"a","exportedAt":1,"contentSha256":hash},
            {"path":path,"source":"b","exportedAt":1,"contentSha256":hash}
        ]}});
        let mut args = json!({"media":[{"path":path,"exportedAt":1},{"path":"b.jpg","exportedAt":2}],
            "status":"published","channel":"douyin"});
        let before = c.clone();
        assert!(publication(&mut c, &args).is_err());
        assert_eq!(c, before);
        args["media"].as_array_mut().unwrap().pop();
        publication(&mut c, &args).unwrap();
        publication(&mut c, &args).unwrap();
        for output in array(&c["project"], "outputs") {
            assert_eq!(output["publishedOn"], json!(["douyin"]));
        }
    }
}
