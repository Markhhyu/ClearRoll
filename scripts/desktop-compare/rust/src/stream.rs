//! Single-reader command protocol. The controller owns the lease, including
//! release, and publishes a new step only after any requested readback.
use crate::{Result, canvas::Canvas};
use std::{ffi::OsStr, path::Path};

const SLOT_COUNT: u8 = 3;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct Step {
    seq: u8,
    slot: u8,
    check: bool,
}

#[derive(Debug, PartialEq, Eq)]
enum Command {
    Idle,
    Exit,
    Frame(Step),
}

fn parse(text: &str, last: Option<Step>) -> Result<Command> {
    let mut fields = text.split_ascii_whitespace();
    let mut next = || -> Result<u8> {
        let field = fields.next().ok_or("missing stream field")?;
        if !field.bytes().all(|c| c.is_ascii_digit()) {
            return Err("invalid stream field".into());
        }
        Ok(field.parse()?)
    };
    let (seq, slot, check) = (next()?, next()?, next()?);
    if fields.next().is_some() {
        return Err("unexpected stream field".into());
    }
    if (seq, slot, check) == (255, 0, 0) {
        return Ok(Command::Exit);
    }
    if !(1..=240).contains(&seq) || slot >= SLOT_COUNT || check > 1 {
        return Err("stream field outside protocol range".into());
    }
    let step = Step {
        seq,
        slot,
        check: check == 1,
    };
    if Some(step) == last {
        return Ok(Command::Idle);
    }
    if seq != last.map_or(1, |prior| prior.seq + 1) {
        return Err("nonconsecutive stream sequence".into());
    }
    Ok(Command::Frame(step))
}

pub struct Stream {
    #[cfg(windows)]
    ring: windows::Ring,
    last: Option<Step>,
}

impl Stream {
    #[cfg(windows)]
    pub fn open(name: &OsStr) -> Result<Self> {
        Ok(Self {
            ring: windows::Ring::open(name)?,
            last: None,
        })
    }

    #[cfg(not(windows))]
    pub fn open(_: &OsStr) -> Result<Self> {
        Err("CR_STREAM_MAP requires Windows".into())
    }

    pub fn advance(&mut self, canvas: &mut Canvas, run: &Path, text: &str) -> Result<bool> {
        match parse(text, self.last)? {
            Command::Exit => Ok(false),
            Command::Idle => Ok(true),
            Command::Frame(step) => {
                #[cfg(windows)]
                self.ring.upload(step.slot, canvas)?;
                canvas.present_stream(run, step.seq, step.check)?;
                self.last = Some(step);
                Ok(true)
            }
        }
    }

    pub fn frames(&self) -> u8 {
        self.last.map_or(0, |step| step.seq)
    }
}

#[cfg(windows)]
mod windows {
    use super::{Canvas, Result, SLOT_COUNT};
    use crate::canvas::BYTES;
    use std::{
        ffi::OsStr,
        io,
        os::windows::ffi::OsStrExt,
        slice,
        sync::atomic::{Ordering, fence},
    };
    use windows_sys::Win32::{
        Foundation::CloseHandle,
        System::Memory::{
            FILE_MAP_READ, MEMORY_MAPPED_VIEW_ADDRESS, MapViewOfFile, OpenFileMappingW,
            UnmapViewOfFile,
        },
    };

    // Matches engine/host/shm_ring.cpp and desktop/src-tauri/src/shm_ring.rs.
    const HEADER: usize = 64;
    const CAPACITY: usize = 144 * 1024 * 1024;
    const TOTAL: usize = HEADER + SLOT_COUNT as usize * CAPACITY;
    const _: () = assert!(BYTES <= CAPACITY);

    fn offsets(slot: u8) -> Result<(usize, usize)> {
        if slot >= SLOT_COUNT {
            return Err("invalid shared-memory slot".into());
        }
        let index = usize::from(slot);
        Ok((16 + 4 * index, HEADER + CAPACITY * index))
    }

    pub struct Ring(MEMORY_MAPPED_VIEW_ADDRESS);

    impl Ring {
        pub fn open(name: &OsStr) -> Result<Self> {
            let Some(id) = name.to_str().and_then(|s| s.strip_prefix("Local\\")) else {
                return Err("expected a Local shared-memory mapping".into());
            };
            if id.is_empty() || id.contains(['\\', '\0']) {
                return Err("invalid Local mapping name".into());
            }
            let wide: Vec<u16> = name.encode_wide().chain([0]).collect();
            // SAFETY: NUL-terminated local name, noninheritable read-only handle.
            let handle = unsafe { OpenFileMappingW(FILE_MAP_READ, 0, wide.as_ptr()) };
            if handle == 0 {
                return Err(io::Error::last_os_error().into());
            }
            // SAFETY: mapping exactly TOTAL bytes fails on a shorter section.
            // The mapped view remains live independently of the handle.
            let view = unsafe { MapViewOfFile(handle, FILE_MAP_READ, 0, 0, TOTAL) };
            let error = view.Value.is_null().then(io::Error::last_os_error);
            unsafe { CloseHandle(handle) };
            if let Some(error) = error {
                return Err(error.into());
            }
            let ring = Self(view);
            let layout = [0x5350_4b53, 1, u32::from(SLOT_COUNT), CAPACITY as u32];
            for (i, expected) in layout.into_iter().enumerate() {
                if ring.word(4 * i) != expected {
                    return Err("shared-memory header layout mismatch".into());
                }
            }
            Ok(ring)
        }

        fn word(&self, offset: usize) -> u32 {
            assert!(offset < HEADER && offset.is_multiple_of(4));
            // SAFETY: Windows section bases are page aligned. Only read this
            // aligned word, never borrow a header containing other live slots.
            let ptr = unsafe { self.0.Value.cast::<u8>().add(offset).cast::<u32>() };
            u32::from_le(unsafe { ptr.read_volatile() })
        }

        pub fn upload(&self, slot: u8, canvas: &mut Canvas) -> Result<()> {
            let (state, start) = offsets(slot)?;
            if self.word(state) != 3 {
                return Err("shared-memory slot is not leased".into());
            }
            fence(Ordering::Acquire);
            // SAFETY: the controller holds this exact slot immutable from
            // publishing the command until completion. write_texture copies
            // synchronously into wgpu staging. The borrow ends before ACK.
            let data =
                unsafe { slice::from_raw_parts(self.0.Value.cast::<u8>().add(start), BYTES) };
            canvas.upload_stream(data);
            Ok(())
        }
    }

    impl Drop for Ring {
        fn drop(&mut self) {
            // SAFETY: Ring owns one successfully mapped view and is not Clone.
            unsafe { UnmapViewOfFile(self.0) };
        }
    }

    #[test]
    fn bounded_ring_offsets() {
        assert_eq!(offsets(0).unwrap(), (16, 64));
        assert_eq!(offsets(1).unwrap(), (20, 64 + CAPACITY));
        assert_eq!(offsets(2).unwrap(), (24, 64 + 2 * CAPACITY));
        assert!(offsets(2).unwrap().1 + BYTES <= TOTAL);
        assert!(offsets(3).is_err());
        assert!(offsets(255).is_err());
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn step_is_consumed_once_and_cannot_be_rewritten() {
        let step = Step {
            seq: 1,
            slot: 2,
            check: true,
        };
        assert_eq!(parse("1 2 1\r\n", None).unwrap(), Command::Frame(step));
        assert_eq!(parse("1 2 1", Some(step)).unwrap(), Command::Idle);
        for invalid in ["1 1 1", "1 2 0", "3 0 0", "255 0 1"] {
            assert!(parse(invalid, Some(step)).is_err());
        }
        assert_eq!(parse("255 0 0", Some(step)).unwrap(), Command::Exit);
    }

    #[test]
    fn accepts_exactly_the_supported_sequence_range() {
        let mut last = None;
        for seq in 1..=240 {
            let text = format!("{seq} {} {}", seq % 3, seq % 2);
            let Command::Frame(step) = parse(&text, last).unwrap() else {
                panic!()
            };
            last = Some(step);
        }
        assert!(parse("241 0 0", last).is_err());
        for invalid in [
            "", "0 0 0", "2 0 0", "1 3 0", "1 0 2", "1 0", "1 0 0 0", "+1 0 0", "１ 0 0",
        ] {
            assert!(parse(invalid, None).is_err());
        }
    }
}
