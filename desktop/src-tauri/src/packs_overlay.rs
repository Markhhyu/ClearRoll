//! packs_overlay.rs - the engine's view of installed L1 profile packs.
//!
//! The engine resolves a stock as `<resources>/profiles/<stock>.json`, one
//! directory. Packs live under `%AppData%/Packs` and must never be written into
//! the bundled `Resources/engine`. So a launch with profile packs builds a
//! per-user overlay: the bundled resources copied under `EngineOverlay/`, plus
//! the active packs' profile JSON in its `profiles/`. The host is pointed at
//! that overlay; a launch with no profile packs keeps the bundled path.
//!
//! Built-ins win a name collision (the installer is meant to refuse one, this
//! is the second line), and the overlay is rebuilt only when the stamp
//! (resource mtime + active pack versions) changes.

use std::fs;
use std::path::{Path, PathBuf};

use serde_json::Value;

fn read_json(path: &Path) -> Option<Value> {
    fs::read(path).ok().and_then(|b| serde_json::from_slice(&b).ok())
}

fn copy_dir(from: &Path, to: &Path) -> std::io::Result<()> {
    fs::create_dir_all(to)?;
    for entry in fs::read_dir(from)? {
        let entry = entry?;
        let target = to.join(entry.file_name());
        if entry.file_type()?.is_dir() { copy_dir(&entry.path(), &target)?; }
        else { fs::copy(entry.path(), target)?; }
    }
    Ok(())
}

/** The overlay for this launch, or None when no profile pack is active. */
pub fn prepare(app_data: &Path, resources: &Path) -> Option<PathBuf> {
    let packs_dir = app_data.join("Packs");
    let index = read_json(&packs_dir.join("index.json"))?;
    let packs = index.get("packs")?.as_object()?;
    let mut profiles: Vec<(String, PathBuf)> = Vec::new();
    let mut stamp_parts: Vec<String> = Vec::new();
    for (id, entry) in packs {
        let active = entry.get("active").and_then(Value::as_str).unwrap_or_default();
        if active.is_empty() { continue; }
        let dir = packs_dir.join(id).join(active);
        let manifest = match read_json(&dir.join("manifest.json")) { Some(m) => m, None => continue };
        if manifest.get("kind").and_then(Value::as_str) != Some("profile") { continue; }
        stamp_parts.push(format!("{id}@{active}"));
        for file in manifest.get("files").and_then(Value::as_array).into_iter().flatten() {
            let rel = match file.get("path").and_then(Value::as_str) { Some(p) => p, None => continue };
            if !rel.starts_with("files/") || !rel.ends_with(".json") { continue; }
            let name = match Path::new(rel).file_name().map(|n| n.to_string_lossy().to_string()) { Some(n) => n, None => continue };
            profiles.push((name, dir.join(rel)));
        }
    }
    if profiles.is_empty() { return None; }
    let mtime = fs::metadata(resources).and_then(|m| m.modified()).map(|t| format!("{t:?}")).unwrap_or_default();
    let stamp = format!("{}|{}|{}", resources.display(), mtime, stamp_parts.join(","));
    let overlay = app_data.join("EngineOverlay");
    let stamp_ok = fs::read_to_string(overlay.join(".stamp")).map(|s| s == stamp).unwrap_or(false);
    if stamp_ok && overlay.join("profiles").is_dir() { return Some(overlay); }
    if fs::remove_dir_all(&overlay).is_err() && overlay.exists() { return None; }
    copy_dir(resources, &overlay).ok()?;
    fs::create_dir_all(overlay.join("profiles")).ok()?;
    for (name, source) in profiles {
        let target = overlay.join("profiles").join(name);
        // The built-in profile of the same stock id wins; the installer is
        // supposed to refuse that pack, this is the engine-side guard.
        if !target.exists() { fs::copy(source, target).ok()?; }
    }
    fs::write(overlay.join(".stamp"), stamp).ok()?;
    Some(overlay)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn write(path: &Path, value: &Value) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, serde_json::to_vec(value).unwrap()).unwrap();
    }

    #[test]
    fn no_profile_pack_means_no_overlay() {
        let base = std::env::temp_dir().join(format!("spk-overlay-none-{}", std::process::id()));
        let _ = fs::remove_dir_all(&base);
        let resources = base.join("resources");
        fs::create_dir_all(&resources).unwrap();
        assert!(prepare(&base.join("app"), &resources).is_none());
        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn copies_profiles_into_a_per_user_overlay() {
        let base = std::env::temp_dir().join(format!("spk-overlay-{}", std::process::id()));
        let _ = fs::remove_dir_all(&base);
        let app_data = base.join("app");
        let resources = base.join("resources");
        fs::create_dir_all(resources.join("profiles")).unwrap();
        fs::write(resources.join("profiles/builtin.json"), "{}").unwrap();
        fs::write(resources.join("constants.bin"), [1u8, 2]).unwrap();
        write(&app_data.join("Packs/index.json"), &json!({
            "schemaVersion": 1,
            "packs": { "org.example.p": { "active": "1.0.0", "installed": [] } },
        }));
        write(&app_data.join("Packs/org.example.p/1.0.0/manifest.json"), &json!({
            "kind": "profile",
            "files": [{ "path": "files/portra.json" }],
        }));
        fs::create_dir_all(app_data.join("Packs/org.example.p/1.0.0/files")).unwrap();
        fs::write(app_data.join("Packs/org.example.p/1.0.0/files/portra.json"), "{}").unwrap();
        let overlay = prepare(&app_data, &resources).unwrap();
        assert!(overlay.join("profiles/portra.json").exists());
        assert!(overlay.join("profiles/builtin.json").exists());
        assert!(overlay.join("constants.bin").exists());
        let _ = fs::remove_dir_all(&base);
    }
}