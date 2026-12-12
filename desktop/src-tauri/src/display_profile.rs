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
    let monitor = window.current_monitor().ok().flatten().as_ref().map(monitor_key);
    #[cfg(windows)]
    let profile = {
        let handle = window.hwnd().ok().map(|hwnd| hwnd.0 as usize);
        match handle {
            Some(handle) => {
                tauri::async_runtime::spawn_blocking(move || windows::profile_for_window(handle))
                    .await
                    .unwrap_or(Profile::Missing)
            }
            None => Profile::Missing,
        }
    };
    #[cfg(not(windows))]
    let profile = Profile::Compositor;
    DisplayProfile { monitor, profile }
}

#[cfg(windows)]
mod windows {
    use super::Profile;
    use sha2::{Digest, Sha256};
    use std::ffi::{OsString, c_void};
    use std::fs::File;
    use std::io::Read;
    use std::os::windows::ffi::OsStringExt;
    use std::path::Path;
    use std::ptr::{null, null_mut};

    const MONITOR_DEFAULT_TO_NEAREST: u32 = 2;
    const MAX_ICC_BYTES: usize = 16 * 1024 * 1024;

    #[repr(C)]
    struct MonitorInfo {
        size: u32,
        monitor_rect: [i32; 4],
        work_rect: [i32; 4],
        flags: u32,
        device: [u16; 32],
    }

    #[link(name = "user32")]
    unsafe extern "system" {
        fn MonitorFromWindow(window: *mut c_void, flags: u32) -> *mut c_void;
        fn GetMonitorInfoW(monitor: *mut c_void, info: *mut MonitorInfo) -> i32;
    }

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

    pub(super) fn profile_for_window(window: usize) -> Profile {
        let mut info = MonitorInfo {
            size: size_of::<MonitorInfo>() as u32,
            monitor_rect: [0; 4],
            work_rect: [0; 4],
            flags: 0,
            device: [0; 32],
        };
        // MONITORINFOEXW expects the extended struct size and writes the
        // nul-terminated GDI device name of the selected display.
        let monitor =
            unsafe { MonitorFromWindow(window as *mut c_void, MONITOR_DEFAULT_TO_NEAREST) };
        if monitor.is_null() || unsafe { GetMonitorInfoW(monitor, &mut info) } == 0 {
            return Profile::Missing;
        }
        let handle = unsafe { CreateDCW(info.device.as_ptr(), null(), null(), null()) };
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
