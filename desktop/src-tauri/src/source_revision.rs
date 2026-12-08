//! Pixel cache identity shared with engine/host/platform.cpp.
//! This revision describes file contents, while files::identity follows renames
//! for edit records. Keep the formats independent.

use std::path::Path;

#[cfg(unix)]
pub(crate) fn read(path: &Path) -> Option<String> {
    use std::os::unix::fs::MetadataExt;

    let meta = path.metadata().ok()?;
    if !meta.is_file() || meta.ino() == 0 {
        return None;
    }
    Some(format!(
        "{}:{}:{}:{}:{}:{}:{}",
        meta.dev(), meta.ino(), meta.len(), meta.mtime(), meta.mtime_nsec(), meta.ctime(), meta.ctime_nsec()
    ))
}

#[cfg(windows)]
pub(crate) fn read(path: &Path) -> Option<String> {
    use std::ffi::c_void;
    use std::fs::OpenOptions;
    use std::os::windows::{fs::OpenOptionsExt, io::AsRawHandle};

    #[repr(C)]
    struct BasicInfo {
        created: i64,
        accessed: i64,
        modified: i64,
        changed: i64,
        attributes: u32,
    }
    #[repr(C)]
    struct HandleInfo {
        attributes: u32,
        created: [u32; 2],
        accessed: [u32; 2],
        modified: [u32; 2],
        volume: u32,
        size_high: u32,
        size_low: u32,
        links: u32,
        index_high: u32,
        index_low: u32,
    }
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn GetFileInformationByHandle(handle: *mut c_void, info: *mut HandleInfo) -> i32;
        fn GetFileInformationByHandleEx(handle: *mut c_void, class: i32, info: *mut c_void, size: u32) -> i32;
    }

    // FILE_READ_ATTRIBUTES with read/write/delete sharing, as in the host.
    let file = OpenOptions::new().access_mode(0x80).share_mode(7).open(path).ok()?;
    let mut basic = std::mem::MaybeUninit::<BasicInfo>::uninit();
    let mut handle = std::mem::MaybeUninit::<HandleInfo>::uninit();
    // SAFETY: Both buffers have the ABI layout of the declared Win32 output
    // structures and the file handle stays live until both calls return.
    let (handle, basic) = unsafe {
        if GetFileInformationByHandle(file.as_raw_handle(), handle.as_mut_ptr()) == 0
            || GetFileInformationByHandleEx(file.as_raw_handle(), 0, basic.as_mut_ptr().cast(),
                std::mem::size_of::<BasicInfo>() as u32) == 0
        {
            return None;
        }
        (handle.assume_init(), basic.assume_init())
    };
    let index = (u64::from(handle.index_high) << 32) | u64::from(handle.index_low);
    if handle.attributes & 0x10 != 0 || index == 0 || basic.changed == 0 {
        return None;
    }
    let size = (u64::from(handle.size_high) << 32) | u64::from(handle.size_low);
    Some(format!("{}:{index}:{size}:{}:{}:{}", handle.volume, basic.created, basic.modified, basic.changed))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{fs::{self, File, FileTimes}, time::{Duration, UNIX_EPOCH}};

    #[test]
    fn detects_same_length_rewrite_with_restored_mtime() {
        let root = std::env::temp_dir().join(format!("clearroll-source-revision-{}", std::process::id()));
        fs::create_dir_all(&root).unwrap();
        let image = root.join("example.tif");
        let mtime = UNIX_EPOCH + Duration::from_secs(1_700_000_000);
        let restore_mtime = || File::options().write(true).open(&image).unwrap()
            .set_times(FileTimes::new().set_modified(mtime)).unwrap();
        fs::write(&image, b"first image").unwrap();
        restore_mtime();
        let before = read(&image).unwrap();
        std::thread::sleep(Duration::from_millis(20));
        fs::write(&image, b"other image").unwrap();
        restore_mtime();
        assert_eq!(image.metadata().unwrap().modified().unwrap(), mtime);
        assert_eq!(image.metadata().unwrap().len(), 11);
        assert_ne!(read(&image).unwrap(), before);
        assert!(read(&root).is_none());
        fs::remove_file(image).unwrap();
        fs::remove_dir(root).unwrap();
    }
}
