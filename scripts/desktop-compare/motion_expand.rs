//! Repeat one 960x640 RGBA pixel into each 2x2 block of a different, free slot.
//! This keeps the three D724 binaries and their 1920x1280 transfer cost fixed.
/// # Safety
/// Both pointers are aligned and live for this call. src and dst are disjoint,
/// respectively 960x640 initialized u32 pixels and 1920x1280 writable pixels.
#[no_mangle]
pub unsafe extern "C" fn expand(src: *const u32, dst: *mut u32) {
    for y in 0..640 {
        let row = dst.add(y * 2 * 1920);
        for x in 0..960 {
            let p = *src.add(y * 960 + x);
            *row.add(2 * x) = p;
            *row.add(2 * x + 1) = p;
        }
        std::ptr::copy_nonoverlapping(row, row.add(1920), 1920);
    }
}
