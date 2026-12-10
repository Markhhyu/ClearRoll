//! Shared-memory double-buffered pixel ring between `spektralab-host` (writer)
//! and the Tauri Rust core (reader).
//!
//! Only the payload (>= 64 KB) uses shared memory; small control JSON headers
//! continue over stdin/stdout with `"_shm": { "slot": 0|1, "len": N }`.
//! If all slots are busy or the payload exceeds `SLOT_BYTES`, the host falls
//! back to inline stdout bytes automatically.

use std::sync::atomic::{AtomicU32, AtomicU64, Ordering};
use std::sync::Arc;

pub const HEADER_BYTES: usize = 64;
pub const SLOT_COUNT: usize = 3;
#[cfg(windows)]
pub const SLOT_BYTES: usize = 144 * 1024 * 1024;
#[cfg(not(windows))]
pub const SLOT_BYTES: usize = 40 * 1024 * 1024;
pub const TOTAL_BYTES: usize = HEADER_BYTES + SLOT_COUNT * SLOT_BYTES;

const MAGIC: u32 = 0x5350_4B53;
const VERSION: u32 = 1;
pub(crate) const STATE_FREE: u32 = 0;
pub(crate) const STATE_READY: u32 = 1;
pub(crate) const STATE_LEASED: u32 = 3;

static SEQ: AtomicU64 = AtomicU64::new(1);

fn safe_tag(label: &str) -> String {
    let tag: String = label
        .chars()
        .map(|c| if c.is_ascii_alphanumeric() || c == '-' { c } else { '_' })
        .collect();
    if tag.is_empty() { "host".to_string() } else { tag }
}

#[cfg(windows)]
mod platform {
    use std::ffi::c_void;
    use std::ptr::null;

    use super::TOTAL_BYTES;

    type Handle = *mut c_void;
    const PAGE_READWRITE: u32 = 0x04;
    const FILE_MAP_ALL_ACCESS: u32 = 0x000F_001F;

    unsafe extern "system" {
        fn CreateFileMappingW(
            h_file: Handle,
            lp_attributes: *const c_void,
            fl_protect: u32,
            max_size_high: u32,
            max_size_low: u32,
            lp_name: *const u16,
        ) -> Handle;
        fn MapViewOfFile(
            h_file_mapping: Handle,
            desired_access: u32,
            offset_high: u32,
            offset_low: u32,
            bytes_to_map: usize,
        ) -> *mut u8;
        fn UnmapViewOfFile(lp_base_address: *const c_void) -> i32;
        fn CloseHandle(h_object: Handle) -> i32;
    }

    pub struct Mapping {
        handle: Handle,
        ptr: *mut u8,
        name: String,
    }

    impl Mapping {
        pub fn create(tag: &str) -> Result<Self, String> {
            let name = format!("Local\\ClearRoll-shm-{tag}");
            let wide: Vec<u16> = name.encode_utf16().chain(std::iter::once(0)).collect();
            let invalid = -1isize as Handle;
            let high = ((TOTAL_BYTES as u64) >> 32) as u32;
            let low = TOTAL_BYTES as u32;
            let handle = unsafe {
                CreateFileMappingW(invalid, null(), PAGE_READWRITE, high, low, wide.as_ptr())
            };
            if handle.is_null() {
                return Err(format!("CreateFileMappingW failed: {}", std::io::Error::last_os_error()));
            }
            let ptr = unsafe { MapViewOfFile(handle, FILE_MAP_ALL_ACCESS, 0, 0, TOTAL_BYTES) };
            if ptr.is_null() {
                let err = std::io::Error::last_os_error();
                unsafe {
                    CloseHandle(handle);
                }
                return Err(format!("MapViewOfFile failed: {err}"));
            }
            Ok(Self { handle, ptr, name })
        }

        pub fn base_ptr(&self) -> *mut u8 {
            self.ptr
        }

        pub fn env_var(&self) -> (&'static str, String) {
            ("CLEARROLL_SHM_NAME", self.name.clone())
        }

        pub fn unlink_path(&self) {}
    }

    impl Drop for Mapping {
        fn drop(&mut self) {
            unsafe {
                if !self.ptr.is_null() {
                    UnmapViewOfFile(self.ptr.cast());
                }
                if !self.handle.is_null() {
                    CloseHandle(self.handle);
                }
            }
        }
    }
}

#[cfg(unix)]
mod platform {
    use std::ffi::c_void;
    use std::fs::OpenOptions;
    use std::os::unix::fs::OpenOptionsExt;
    use std::os::unix::io::AsRawFd;
    use std::path::{Path, PathBuf};
    use std::ptr::null_mut;
    use std::sync::Mutex;

    use super::TOTAL_BYTES;

    const PROT_READ: i32 = 1;
    const PROT_WRITE: i32 = 2;
    const MAP_SHARED: i32 = 1;

    unsafe extern "C" {
        fn mmap(
            addr: *mut c_void,
            len: usize,
            prot: i32,
            flags: i32,
            fd: i32,
            offset: i64,
        ) -> *mut c_void;
        fn munmap(addr: *mut c_void, len: usize) -> i32;
    }

    pub struct Mapping {
        ptr: *mut u8,
        path_str: String,
        unlink_pending: Mutex<Option<PathBuf>>,
    }

    impl Mapping {
        pub fn create(tag: &str) -> Result<Self, String> {
            let dir = if Path::new("/dev/shm").is_dir() {
                PathBuf::from("/dev/shm")
            } else {
                std::env::temp_dir()
            };
            let path = dir.join(format!("clearroll-shm-{tag}.bin"));
            let file = OpenOptions::new()
                .create_new(true)
                .read(true)
                .write(true)
                .mode(0o600)
                .open(&path)
                .map_err(|e| format!("open shm file {}: {e}", path.display()))?;
            if let Err(e) = file.set_len(TOTAL_BYTES as u64) {
                let _ = std::fs::remove_file(&path);
                return Err(format!("size shm file {}: {e}", path.display()));
            }
            let mapped = unsafe {
                mmap(null_mut(), TOTAL_BYTES, PROT_READ | PROT_WRITE, MAP_SHARED, file.as_raw_fd(), 0)
            };
            let failed = -1isize as *mut c_void;
            if mapped.is_null() || mapped == failed {
                let err = std::io::Error::last_os_error();
                let _ = std::fs::remove_file(&path);
                return Err(format!("mmap failed: {err}"));
            }
            let path_str = path.to_string_lossy().into_owned();
            Ok(Self {
                ptr: mapped.cast(),
                path_str,
                unlink_pending: Mutex::new(Some(path)),
            })
        }

        pub fn base_ptr(&self) -> *mut u8 {
            self.ptr
        }

        pub fn env_var(&self) -> (&'static str, String) {
            ("CLEARROLL_SHM_PATH", self.path_str.clone())
        }

        pub fn unlink_path(&self) {
            if let Some(path) = self.unlink_pending.lock().unwrap_or_else(|e| e.into_inner()).take() {
                let _ = std::fs::remove_file(path);
            }
        }
    }

    impl Drop for Mapping {
        fn drop(&mut self) {
            self.unlink_path();
            if !self.ptr.is_null() {
                unsafe {
                    munmap(self.ptr.cast(), TOTAL_BYTES);
                }
            }
        }
    }
}

pub struct ShmRing {
    mapping: platform::Mapping,
}

// Safety: `ShmRing` points to a fixed-size mapping alive until Drop. Slot
// ownership passes between host writer and Rust reader via acquire/release on
// `slot_state[slot]`.
unsafe impl Send for ShmRing {}
unsafe impl Sync for ShmRing {}

impl ShmRing {
    pub fn create(label: &str, generation: u64) -> Result<Self, String> {
        let seq = SEQ.fetch_add(1, Ordering::Relaxed);
        let tag = format!("{}-{}-{}-{}", std::process::id(), safe_tag(label), generation, seq);
        let mapping = platform::Mapping::create(&tag)?;
        let ring = Self { mapping };
        ring.init_header();
        Ok(ring)
    }

    fn init_header(&self) {
        let header = unsafe { std::slice::from_raw_parts_mut(self.mapping.base_ptr(), HEADER_BYTES) };
        header.fill(0);
        header[0..4].copy_from_slice(&MAGIC.to_le_bytes());
        header[4..8].copy_from_slice(&VERSION.to_le_bytes());
        header[8..12].copy_from_slice(&(SLOT_COUNT as u32).to_le_bytes());
        header[12..16].copy_from_slice(&(SLOT_BYTES as u32).to_le_bytes());
        // Slots 0 and 1 start FREE (0) with Release visibility for the child process.
        for slot in 0..SLOT_COUNT {
            self.slot_state(slot).store(STATE_FREE, Ordering::Release);
        }
    }

    pub(crate) fn slot_state(&self, slot: usize) -> &AtomicU32 {
        debug_assert!(slot < SLOT_COUNT);
        let ptr = unsafe { self.mapping.base_ptr().add(16 + slot * 4).cast::<AtomicU32>() };
        unsafe { &*ptr }
    }

    fn slot_ptr(&self, slot: usize) -> *const u8 {
        debug_assert!(slot < SLOT_COUNT);
        unsafe { self.mapping.base_ptr().add(HEADER_BYTES + slot * SLOT_BYTES) }
    }

    pub fn env_var(&self) -> (&'static str, String) {
        self.mapping.env_var()
    }

    /// Removes the backing `/dev/shm` path on Unix once the child has opened it.
    pub fn unlink_path(&self) {
        self.mapping.unlink_path();
    }

    /// Acquire a zero-copy lease on `slot` for `len` bytes without copying.
    /// Atomically transitions `STATE_READY -> STATE_LEASED` so no slot can be
    /// double-leased. Dropping the lease releases the slot back to `STATE_FREE`.
    pub fn take_lease(self: &Arc<Self>, slot: usize, len: usize) -> Result<ShmLease, String> {
        if slot >= SLOT_COUNT {
            return Err(format!("invalid shm slot {slot}"));
        }
        if len > SLOT_BYTES {
            return Err(format!("shm payload {len} exceeds slot size {SLOT_BYTES}"));
        }
        if let Err(state) = self.slot_state(slot).compare_exchange(
            STATE_READY,
            STATE_LEASED,
            Ordering::AcqRel,
            Ordering::Acquire,
        ) {
            return Err(format!("shm slot {slot} is not ready (state={state})"));
        }
        Ok(ShmLease { ring: Arc::clone(self), slot, len })
    }

    /// Read `len` bytes from `slot`, then mark the slot FREE.
    #[cfg(test)]
    pub fn read_slot(&self, slot: usize, len: usize) -> Result<Vec<u8>, String> {
        if slot >= SLOT_COUNT {
            return Err(format!("invalid shm slot {slot}"));
        }
        if len > SLOT_BYTES {
            return Err(format!("shm payload {len} exceeds slot size {SLOT_BYTES}"));
        }
        if let Err(state) = self.slot_state(slot).compare_exchange(
            STATE_READY,
            STATE_LEASED,
            Ordering::AcqRel,
            Ordering::Acquire,
        ) {
            return Err(format!("shm slot {slot} is not ready (state={state})"));
        }
        let mut out = Vec::with_capacity(len);
        if len > 0 {
            let src = unsafe { std::slice::from_raw_parts(self.slot_ptr(slot), len) };
            out.extend_from_slice(src);
        }
        self.slot_state(slot).store(STATE_FREE, Ordering::Release);
        Ok(out)
    }
}

/// Borrowed view over a `STATE_READY` shared-memory ring slot. Dropping the
/// lease transitions the slot back to `STATE_FREE` immediately.
pub struct ShmLease {
    ring: Arc<ShmRing>,
    slot: usize,
    len: usize,
}

impl ShmLease {
    pub fn slot(&self) -> usize {
        self.slot
    }

    pub fn len(&self) -> usize {
        self.len
    }

    pub fn is_empty(&self) -> bool {
        self.len == 0
    }

    pub fn as_slice(&self) -> &[u8] {
        if self.len == 0 {
            &[]
        } else {
            unsafe { std::slice::from_raw_parts(self.ring.slot_ptr(self.slot), self.len) }
        }
    }

    pub fn into_vec(self) -> Vec<u8> {
        self.as_slice().to_vec()
    }
}

impl Drop for ShmLease {
    fn drop(&mut self) {
        self.ring.slot_state(self.slot).store(STATE_FREE, Ordering::Release);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[cfg(test)]
    impl ShmRing {
        pub(crate) fn write_slot_for_test(&self, slot: usize, data: &[u8]) {
            assert!(slot < SLOT_COUNT);
            assert!(data.len() <= SLOT_BYTES);
            assert_eq!(self.slot_state(slot).load(Ordering::Acquire), STATE_FREE);
            unsafe {
                let dst = self.mapping.base_ptr().add(HEADER_BYTES + slot * SLOT_BYTES);
                std::ptr::copy_nonoverlapping(data.as_ptr(), dst, data.len());
            }
            self.slot_state(slot).store(STATE_READY, Ordering::Release);
        }
    }

    #[test]
    fn round_trips_both_slots_and_resets_state() {
        let ring = ShmRing::create("unit", 7).expect("create shm ring");
        let a = vec![0xA5u8; 128 * 1024];
        let b = vec![0x5Au8; 96 * 1024];

        ring.write_slot_for_test(0, &a);
        ring.write_slot_for_test(1, &b);

        assert_eq!(ring.read_slot(0, a.len()).unwrap(), a);
        assert_eq!(ring.slot_state(0).load(Ordering::Acquire), STATE_FREE);
        assert_eq!(ring.read_slot(1, b.len()).unwrap(), b);
        assert_eq!(ring.slot_state(1).load(Ordering::Acquire), STATE_FREE);

        // Slot 0 is reusable once freed.
        ring.write_slot_for_test(0, &b);
        assert_eq!(ring.read_slot(0, b.len()).unwrap(), b);
        ring.unlink_path();
    }

    #[test]
    fn rejects_invalid_or_unready_slot_reads() {
        let ring = ShmRing::create("err", 1).expect("create shm ring");
        assert!(ring.read_slot(SLOT_COUNT, 16).is_err());
        assert!(ring.read_slot(0, SLOT_BYTES + 1).is_err());
        assert!(ring.read_slot(0, 16).is_err());
    }

    #[test]
    fn lease_holds_slot_until_drop_or_consumption() {
        let ring = Arc::new(ShmRing::create("lease", 3).expect("create shm ring"));
        let data = vec![0x3Cu8; 80 * 1024];
        ring.write_slot_for_test(0, &data);

        let lease = ring.take_lease(0, data.len()).expect("take lease");
        assert_eq!(ring.slot_state(0).load(Ordering::Acquire), STATE_LEASED);
        // A second concurrent lease claim on the same slot must be rejected.
        assert!(ring.take_lease(0, data.len()).is_err());
        assert_eq!(lease.as_slice(), data.as_slice());

        // Consuming converts once and releases slot back to FREE.
        let owned = lease.into_vec();
        assert_eq!(owned, data);
        assert_eq!(ring.slot_state(0).load(Ordering::Acquire), STATE_FREE);

        // Dropping without reading also releases slot immediately.
        ring.write_slot_for_test(0, &data);
        {
            let _dropped = ring.take_lease(0, data.len()).expect("take lease again");
            assert_eq!(ring.slot_state(0).load(Ordering::Acquire), STATE_LEASED);
        }
        assert_eq!(ring.slot_state(0).load(Ordering::Acquire), STATE_FREE);
        ring.unlink_path();
    }
}
