//! A project revision protects the catalog, not the bytes at an output path.
//! Every result is a fresh observation. Never enrich older records from disk.
use super::{Value, array};
use sha2::{Digest, Sha256};
use std::{
    fs,
    io::Read,
    path::{Component, Path},
};

pub(super) const MATCHED: &str = "matched";
pub(super) const UNKNOWN: &str = "unknown";

pub(super) fn valid_digest(s: &str) -> bool {
    s.len() == 64
        && s.bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

fn evidence(v: &Value) -> Option<&str> {
    v["contentSha256"].as_str().filter(|s| valid_digest(s))
}

// Match desktop/src/shared/outputIdentity.ts for aliases. This key is only for
// grouping/superseding versions, never permission to open a different path.
pub(super) fn key(s: &str) -> String {
    let drive = |s: &str| {
        s.as_bytes().first().is_some_and(u8::is_ascii_alphabetic)
            && s.as_bytes().get(1) == Some(&b':')
    };
    let windows = drive(s) || matches!(s.as_bytes(), [b'/' | b'\\', b'/' | b'\\', ..]);
    let name = if windows {
        let normalized = s.to_lowercase().replace('\\', "/");
        if let Some(tail) = normalized.strip_prefix("//?/unc/") {
            format!("//{tail}")
        } else {
            normalized
                .strip_prefix("//?/")
                .unwrap_or(&normalized)
                .to_owned()
        }
    } else {
        s.to_owned()
    };
    let root = if drive(&name) && name.as_bytes().get(2) == Some(&b'/') {
        &name[..3]
    } else if name.starts_with("//") {
        "//"
    } else if name.starts_with('/') {
        "/"
    } else {
        ""
    };
    let mut parts = Vec::new();
    let floor = if root == "//" { 2 } else { 0 };
    for part in name[root.len()..].split('/') {
        match part {
            "" | "." => {}
            ".." if parts.len() > floor && parts.last() != Some(&"..") => {
                parts.pop();
            }
            ".." => {
                if root.is_empty() {
                    parts.push(part)
                }
            }
            _ => parts.push(if windows {
                part.trim_end_matches(['.', ' '])
            } else {
                part
            }),
        }
    }
    format!("{root}{}", parts.join("/"))
}

#[test]
fn aliases_have_one_output_key_but_unix_case_is_significant() {
    let expected = "c:/pictures/out.jpg";
    for alias in [
        r"C:\Pictures\.\Out.jpg",
        r"\\?\C:\Pictures\tmp\..\Out.jpg",
        r"c:/pictures//OUT.jpg. ",
    ] {
        assert_eq!(key(alias), expected)
    }
    assert_eq!(key(r"\\?\UNC\Host\Share\..\X.JPG"), "//host/share/x.jpg");
    assert_eq!(key("/photo/./sub/../A.jpg"), "/photo/A.jpg");
    assert_ne!(key("/photo/A.jpg"), key("/photo/a.jpg"));
}

pub(super) fn output<'a>(project: &'a Value, file: &Value) -> Option<&'a Value> {
    file["path"].as_str()?;
    file["exportedAt"].as_u64()?;
    let mut rows = array(project, "outputs")
        .iter()
        .filter(|o| o["path"] == file["path"] && o["exportedAt"] == file["exportedAt"]);
    let first = rows.next()?;
    let hash = evidence(first)?;
    // Multiple rows may describe one collage, never two different files.
    rows.all(|o| evidence(o) == Some(hash)).then_some(first)
}

pub(super) fn status(output: &Value) -> &'static str {
    let (Some(path), Some(expected)) = (output["path"].as_str(), evidence(output)) else {
        return UNKNOWN;
    };
    match digest(Path::new(path)) {
        Some(hash) if hash == expected => MATCHED,
        Some(_) => "changed",
        None => UNKNOWN,
    }
}

fn regular_path(path: &Path) -> bool {
    if !path.is_absolute()
        || path
            .components()
            .any(|c| matches!(c, Component::ParentDir | Component::CurDir))
    {
        return false;
    }
    let Some(extension) = path.extension().and_then(|s| s.to_str()) else {
        return false;
    };
    if !matches!(
        extension.to_ascii_lowercase().as_str(),
        "jpg" | "jpeg" | "tif" | "tiff" | "png" | "exr" | "webp" | "avif" | "jxl"
    ) {
        return false;
    }
    #[cfg(windows)]
    {
        use std::path::Prefix;
        // No device namespaces, UNC shares, alternate data streams or mapped remote drives.
        let Some(Component::Prefix(prefix)) = path.components().next() else {
            return false;
        };
        let (Prefix::Disk(drive) | Prefix::VerbatimDisk(drive)) = prefix.kind() else {
            return false;
        };
        if path
            .components()
            .any(|c| matches!(c,Component::Normal(s) if s.to_string_lossy().contains(':')))
        {
            return false;
        }
        #[link(name = "kernel32")]
        unsafe extern "system" {
            fn GetDriveTypeW(root: *const u16) -> u32;
        }
        let root = [drive as u16, 58, 92, 0];
        // SAFETY: root is a NUL-terminated drive root for the entire call.
        if !matches!(unsafe { GetDriveTypeW(root.as_ptr()) }, 2 | 3 | 6) {
            return false;
        }
    }
    true
}

// On Linux hold each parent open while resolving the next component.
// Never follow a link or wait for a writer on an unexpected FIFO.
#[cfg(target_os = "linux")]
fn open_local(path: &Path) -> Option<fs::File> {
    use std::os::{
        fd::{AsRawFd, FromRawFd},
        unix::ffi::OsStrExt,
    };
    let mut dir = fs::File::open("/").ok()?;
    let mut parts = path.components().skip(1).peekable();
    while let Some(Component::Normal(s)) = parts.next() {
        let name = std::ffi::CString::new(s.as_bytes()).ok()?;
        let final_file = parts.peek().is_none();
        let flags = libc::O_NOFOLLOW
            | libc::O_CLOEXEC
            | if final_file {
                libc::O_NONBLOCK | libc::O_RDONLY
            } else {
                libc::O_PATH | libc::O_DIRECTORY
            };
        // SAFETY: dir and name are live; no creation flags require a mode.
        let fd = unsafe { libc::openat(dir.as_raw_fd(), name.as_ptr(), flags) };
        if fd < 0 {
            return None;
        }
        // SAFETY: a successful openat returns a unique owned descriptor.
        dir = unsafe { fs::File::from_raw_fd(fd) };
        if final_file {
            return Some(dir);
        }
    }
    None
}

#[cfg(windows)]
fn single_link(file: &fs::File) -> bool {
    use std::os::windows::io::AsRawHandle;
    // FILE_STANDARD_INFO, FileStandardInfo = 1
    #[repr(C)]
    #[derive(Default)]
    struct StandardInfo {
        allocation: i64,
        end: i64,
        links: u32,
        deleted: u8,
        directory: u8,
    }
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn GetFileInformationByHandleEx(
            handle: *mut std::ffi::c_void,
            class: i32,
            information: *mut std::ffi::c_void,
            size: u32,
        ) -> i32;
    }
    let mut info = StandardInfo::default();
    // SAFETY: the file owns the live handle and the writable buffer has
    // the size and layout of FILE_STANDARD_INFO for the entire call.
    let ok = unsafe {
        GetFileInformationByHandleEx(
            file.as_raw_handle(),
            1,
            (&raw mut info).cast(),
            std::mem::size_of_val(&info) as u32,
        )
    };
    ok != 0 && info.links == 1
}

fn digest(path: &Path) -> Option<String> {
    if !regular_path(path) {
        return None;
    }
    #[cfg(windows)]
    let mut parents = Vec::new();
    #[cfg(windows)]
    let mut file = {
        use std::os::windows::fs::{MetadataExt, OpenOptionsExt};
        // Pin each parent without following a reparse point or permitting a rename.
        let ancestors: Vec<_> = path.ancestors().skip(1).collect();
        for dir in ancestors.into_iter().rev() {
            let handle = fs::OpenOptions::new()
                .access_mode(0x80)
                .share_mode(3)
                .custom_flags(0x0220_0000)
                .open(dir)
                .ok()?;
            let meta = handle.metadata().ok()?;
            if !meta.is_dir() || meta.file_attributes() & 0x400 != 0 {
                return None;
            }
            parents.push(handle);
        }
        fs::OpenOptions::new()
            .read(true)
            .share_mode(1)
            .custom_flags(0x0020_0000)
            .open(path)
            .ok()?
    };
    #[cfg(target_os = "linux")]
    let mut file = open_local(path)?;
    #[cfg(not(any(windows, target_os = "linux")))]
    let mut file = fs::File::open(path).ok()?;
    let before = file.metadata().ok()?;
    if !before.is_file() || before.len() == 0 {
        return None;
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        if before.file_attributes() & 0x400 != 0 || !single_link(&file) {
            return None;
        }
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if before.nlink() != 1 || fs::canonicalize(path).ok()? != path {
            return None;
        }
    }
    let mut hash = Sha256::new();
    let mut bytes = [0u8; 64 * 1024];
    let mut length = 0;
    loop {
        let count = file.read(&mut bytes).ok()?;
        if count == 0 {
            break;
        }
        length += count as u64;
        if length > before.len() {
            return None;
        }
        hash.update(&bytes[..count]);
    }
    let after = fs::symlink_metadata(path).ok()?;
    if !after.is_file()
        || length != before.len()
        || after.len() != length
        || before.modified().ok()? != after.modified().ok()?
    {
        return None;
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if before.dev() != after.dev()
            || before.ino() != after.ino()
            || before.ctime() != after.ctime()
            || before.ctime_nsec() != after.ctime_nsec()
            || after.nlink() != 1
        {
            return None;
        }
    }
    Some(hash.finalize().iter().map(|b| format!("{b:02x}")).collect())
}
