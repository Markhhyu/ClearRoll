//! Read-only evidence about the display selected for the window. The WebView
//! and platform compositor own the conversion from the tagged canvas.

use serde::Serialize;

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DisplayProfile {
    monitor: Option<String>,
    profile: Profile,
}

#[derive(Serialize)]
#[serde(tag = "status", rename_all = "snake_case")]
enum Profile {
    #[cfg(not(windows))]
    Compositor,
    #[cfg(windows)]
    Missing,
    #[cfg(windows)]
    Invalid,
    #[cfg(windows)]
    Icc { sha256: String },
}

fn monitor_key(m: &tauri::Monitor) -> String {
    format!(
        "{}:{}:{}x{}@{}",
        m.position().x,
        m.position().y,
        m.size().width,
        m.size().height,
        m.scale_factor()
    )
}

/// The isolated live verifier may move its own test window only to the
/// centre of an attached monitor. No arbitrary coordinates or profile edits.
#[tauri::command]
pub async fn test_display_monitor(
    window: tauri::WebviewWindow,
    target: Option<String>,
) -> Result<Vec<String>, String> {
    if crate::test_data_root().is_none() || window.label() != "main" {
        return Err("display moves require the isolated main test window".into());
    }
    let monitors = window.available_monitors().map_err(|e| e.to_string())?;
    if let Some(key) = target {
        let monitor = monitors.iter().find(|m| monitor_key(m) == key)
            .ok_or("target monitor is no longer available")?;
        let area = monitor.work_area();
        if window.is_maximized().map_err(|e| e.to_string())? {
            window.unmaximize().map_err(|e| e.to_string())?;
        }
        let size = window.outer_size().map_err(|e| e.to_string())?;
        let centre = |origin: i32, extent: u32, window: u32| {
            origin + (extent as i32 - window as i32) / 2
        };
        let position = tauri::PhysicalPosition::new(
            centre(area.position.x, area.size.width, size.width),
            centre(area.position.y, area.size.height, size.height),
        );
        window.set_position(position).map_err(|e| e.to_string())?;
    }
    Ok(monitors.iter().map(monitor_key).collect())
}

#[tauri::command]
pub async fn display_profile(window: tauri::WebviewWindow) -> DisplayProfile {
    #[cfg(windows)]
    {
        tauri::async_runtime::spawn_blocking(move || windows::for_window(window))
            .await
            .unwrap_or_else(|_| windows::missing())
    }
    #[cfg(not(windows))]
    {
        DisplayProfile {
            monitor: window
                .current_monitor()
                .ok()
                .flatten()
                .as_ref()
                .map(monitor_key),
            profile: Profile::Compositor,
        }
    }
}

#[cfg(windows)]
mod windows {
    use super::{DisplayProfile, Profile};
    use sha2::{Digest, Sha256};
    use std::ffi::{OsString, c_void};
    use std::fs::File;
    use std::io::Read;
    use std::os::windows::ffi::OsStringExt;
    use std::path::Path;
    use std::ptr::{null, null_mut};

    const MAX_ICC_BYTES: usize = 16 * 1024 * 1024;

    #[link(name = "gdi32")]
    unsafe extern "system" {
        fn CreateDCW(
            driver: *const u16,
            device: *const u16,
            output: *const u16,
            mode: *const c_void,
        ) -> *mut c_void;
        fn GetICMProfileW(dc: *mut c_void, path_length: *mut u32, path: *mut u16) -> i32;
        fn DeleteDC(dc: *mut c_void) -> i32;
    }

    struct DisplayDc(*mut c_void);

    impl Drop for DisplayDc {
        fn drop(&mut self) {
            // The DC was created by this thread with CreateDCW.
            unsafe { DeleteDC(self.0) };
        }
    }

    // Tauri's Windows monitor name is MONITORINFOEXW.szDevice. Only the
    // geometry key may leave this module, never the native display name.
    #[derive(PartialEq)]
    struct Target {
        key: String,
        device: Option<String>,
    }

    pub(super) fn for_window(window: tauri::WebviewWindow) -> DisplayProfile {
        sample(
            || {
                let monitor = window.current_monitor().ok().flatten()?;
                Some(Target {
                    key: super::monitor_key(&monitor),
                    device: monitor.name().cloned(),
                })
            },
            profile_for_device,
        )
    }

    fn sample(
        mut current: impl FnMut() -> Option<Target>,
        mut read: impl FnMut(&str) -> Profile,
    ) -> DisplayProfile {
        let mut target = current();
        // The window can move while WCS reads the ICC. Retry once on the
        // new screen, then defer to the next debounced move notification.
        for _ in 0..2 {
            let Some(selected) = target else {
                return missing();
            };
            let Some(device) = selected.device.as_deref().filter(|name| !name.is_empty()) else {
                return DisplayProfile {
                    monitor: Some(selected.key),
                    profile: Profile::Missing,
                };
            };
            let profile = read(device);
            target = current();
            if target.as_ref() == Some(&selected) {
                return DisplayProfile {
                    monitor: Some(selected.key),
                    profile,
                };
            }
        }
        missing()
    }

    pub(super) fn missing() -> DisplayProfile {
        DisplayProfile {
            monitor: None,
            profile: Profile::Missing,
        }
    }

    fn profile_for_device(device: &str) -> Profile {
        let name: Vec<u16> = device.encode_utf16().chain([0]).collect();
        // The nul-terminated buffer lives through CreateDCW; the returned DC
        // is used and released on this same worker.
        let handle = unsafe { CreateDCW(name.as_ptr(), null(), null(), null()) };
        if handle.is_null() {
            return Profile::Missing;
        }
        let dc = DisplayDc(handle);
        let mut units = 0;
        unsafe { GetICMProfileW(dc.0, &mut units, null_mut()) };
        if units == 0 {
            return Profile::Missing;
        }
        if units > 32768 {
            return Profile::Invalid;
        }
        let mut path = vec![0u16; units as usize];
        if unsafe { GetICMProfileW(dc.0, &mut units, path.as_mut_ptr()) } == 0 {
            return Profile::Missing;
        }
        let end = path.iter().position(|&c| c == 0).unwrap_or(path.len());
        if end == 0 {
            return Profile::Missing;
        }
        let filename = OsString::from_wide(&path[..end]);
        read_profile(Path::new(&filename))
    }

    fn read_profile(path: &Path) -> Profile {
        let Ok(file) = File::open(path) else {
            return Profile::Invalid;
        };
        let mut data = Vec::new();
        if file
            .take(MAX_ICC_BYTES as u64 + 1)
            .read_to_end(&mut data)
            .is_err()
        {
            return Profile::Invalid;
        }
        fingerprint(&data)
    }

    fn fingerprint(data: &[u8]) -> Profile {
        if !(132..=MAX_ICC_BYTES).contains(&data.len())
            || &data[36..40] != b"acsp"
            || &data[16..20] != b"RGB "
            || u32::from_be_bytes(data[..4].try_into().unwrap()) as usize != data.len()
        {
            return Profile::Invalid;
        }
        let count = u32::from_be_bytes(data[128..132].try_into().unwrap()) as usize;
        if count == 0 || count > (data.len() - 132) / 12 {
            return Profile::Invalid;
        }
        let tag_table_end = 132 + 12 * count;
        for entry in data[132..tag_table_end].chunks_exact(12) {
            let start = u32::from_be_bytes(entry[4..8].try_into().unwrap()) as usize;
            let size = u32::from_be_bytes(entry[8..12].try_into().unwrap()) as usize;
            if start < tag_table_end || start > data.len() || size < 8 || size > data.len() - start
            {
                return Profile::Invalid;
            }
        }
        Profile::Icc {
            sha256: Sha256::digest(data)
                .iter()
                .map(|byte| format!("{byte:02x}"))
                .collect(),
        }
    }

    #[cfg(test)]
    mod tests {
        use super::*;

        fn target(key: &str, device: &str) -> Target {
            Target {
                key: key.into(),
                device: Some(device.into()),
            }
        }

        fn lookup(device: &str) -> Profile {
            Profile::Icc {
                sha256: format!("hash-{device}"),
            }
        }

        #[test]
        fn retries_on_a_move_and_never_pairs_two_displays() {
            let mut monitors = [
                target("left", "A"),
                target("right", "B"),
                target("right", "B"),
            ]
            .into_iter();
            let mut reads = Vec::new();
            let result = sample(
                || monitors.next(),
                |name| {
                    reads.push(name.to_owned());
                    lookup(name)
                },
            );
            assert_eq!(reads, ["A", "B"]);
            assert_eq!(result.monitor.as_deref(), Some("right"));
            assert_eq!(
                serde_json::to_value(result).unwrap(),
                serde_json::json!({
                    "monitor": "right",
                    "profile": { "status": "icc", "sha256": "hash-B" },
                })
            );
        }

        #[test]
        fn rechecks_device_even_when_geometry_is_reused() {
            let mut monitors = [
                target("same", "A"),
                target("same", "B"),
                target("same", "B"),
            ]
            .into_iter();
            let result = sample(|| monitors.next(), lookup);
            assert!(matches!(result.profile, Profile::Icc { sha256 } if sha256 == "hash-B"));
        }

        #[test]
        fn discards_a_disconnected_display_and_bounds_retries() {
            for devices in [vec!["A"], vec!["A", "B", "C", "C"]] {
                let mut monitors = devices.into_iter().map(|name| target(name, name));
                let result = sample(|| monitors.next(), lookup);
                assert!(result.monitor.is_none());
                assert!(matches!(result.profile, Profile::Missing));
            }
        }

        #[test]
        fn never_substitutes_a_default_device_for_an_unnamed_monitor() {
            for device in [None, Some(String::new())] {
                let result = sample(
                    || {
                        Some(Target {
                            key: "left".into(),
                            device: device.clone(),
                        })
                    },
                    |_| panic!("no display device to query"),
                );
                assert_eq!(result.monitor.as_deref(), Some("left"));
                assert!(matches!(result.profile, Profile::Missing));
            }
        }

        #[test]
        fn stable_monitor_keeps_its_identity_and_status_with_one_read() {
            let mut reads = 0;
            let result = sample(
                || Some(target("left", "A")),
                |_| {
                    reads += 1;
                    Profile::Invalid
                },
            );
            assert_eq!(reads, 1);
            assert_eq!(result.monitor.as_deref(), Some("left"));
            assert!(matches!(result.profile, Profile::Invalid));
        }

        #[test]
        fn rejects_missing_corrupt_and_truncated_icc_headers() {
            assert!(matches!(fingerprint(&[]), Profile::Invalid));
            let known = include_bytes!("../../../engine/resources/io/sRGB.icc");
            let mut bytes = known.to_vec();
            let Profile::Icc { sha256: first } = fingerprint(&bytes) else {
                panic!("ICC header was rejected")
            };
            bytes[80] ^= 1;
            let Profile::Icc { sha256: second } = fingerprint(&bytes) else {
                panic!("ICC header was rejected")
            };
            assert_ne!(first, second);
            assert!(matches!(
                fingerprint(&bytes[..bytes.len() - 1]),
                Profile::Invalid
            ));
            bytes[136..140].copy_from_slice(&u32::MAX.to_be_bytes());
            assert!(matches!(fingerprint(&bytes), Profile::Invalid));
            bytes[136..140].copy_from_slice(&known[136..140]);
            bytes[36] = 0;
            assert!(matches!(fingerprint(&bytes), Profile::Invalid));
        }
    }
}
