//! A single compare-exchange on a controller-owned aligned Win32 shared mapping.
use std::sync::atomic::{AtomicU32, Ordering};

/// # Safety
/// The caller keeps an aligned mapped state word live for the whole call.
#[no_mangle]
pub unsafe extern "C" fn change(word: *mut AtomicU32, from: u32, to: u32) -> bool {
    // SAFETY: word is one of the three aligned state fields in the mapped header.
    unsafe { (*word).compare_exchange(from, to, Ordering::AcqRel, Ordering::Acquire).is_ok() }
}
