//! K916. Fixed-size, opaque RGBA8 preview frames. Interpolation is in sRGB
//! code values. A mixed frame is an approximation, never a final render.
use std::ptr;

const BYTES: usize = 1920 * 1280 * 4;
type Histogram = [u32; 256];

fn valid(p: *const u8) -> bool {
    !p.is_null() && (p as usize).checked_add(BYTES).is_some()
}

/// Blend each byte with denominator 256 and round half up. Invalid weights,
/// null addresses or partially overlapping output leave the destination alone.
///
/// # Safety
/// Inputs must each provide BYTES readable bytes and dst BYTES writable bytes.
/// Exact in-place mixing is allowed. No concurrent writers or readers of dst.
#[no_mangle]
pub unsafe extern "C" fn mix(a: *const u8, b: *const u8, dst: *mut u8, w: u32) {
    if w > 256 || !valid(a) || !valid(b) || !valid(dst) {
        return;
    }
    for p in [a, b] {
        let gap = (p as usize).abs_diff(dst as usize);
        if gap != 0 && gap < BYTES {
            return;
        }
    }
    // SAFETY: fixed lengths as required above. No alignment assumptions.
    unsafe {
        if w == 0 || w == 256 {
            ptr::copy(if w == 0 { a } else { b }, dst, BYTES);
            return;
        }
        #[cfg(target_arch = "x86_64")]
        if std::is_x86_feature_detected!("avx2") {
            return simd::blend(a, b, dst, w);
        }
        for i in 0..BYTES {
            let x = *a.add(i) as u32;
            let y = *b.add(i) as u32;
            *dst.add(i) = ((x * (256 - w) + y * w + 128) >> 8) as u8;
        }
    }
}

/// Return the sum of absolute RGB code differences and count each pixel once
/// by its largest channel error. Nonopaque input returns MAX and zero counts.
///
/// # Safety
/// Inputs must each provide BYTES readable bytes. hist must be a separate
/// writable 256-element u32 buffer. No concurrent mutation of the buffers.
#[no_mangle]
pub unsafe extern "C" fn compare(a: *const u8, b: *const u8, hist: *mut u32) -> u64 {
    if hist.is_null() {
        return u64::MAX;
    }
    let mut bins = [0u32; 256];
    // SAFETY: caller provides the three full buffers. The final store also
    // supports an unaligned output address and replaces all 256 bins.
    unsafe {
        let mut sum = u64::MAX;
        if valid(a) && valid(b) {
            #[cfg(target_arch = "x86_64")]
            if std::is_x86_feature_detected!("avx2") {
                sum = simd::errors(a, b, &mut bins);
            } else {
                sum = scalar_errors(a, b, &mut bins);
            }
            #[cfg(not(target_arch = "x86_64"))]
            {
                sum = scalar_errors(a, b, &mut bins);
            }
        }
        if sum == u64::MAX {
            bins.fill(0);
        }
        ptr::write_unaligned(hist.cast::<Histogram>(), bins);
        sum
    }
}

unsafe fn scalar_errors(a: *const u8, b: *const u8, bins: &mut Histogram) -> u64 {
    let mut sum = 0;
    for i in (0..BYTES).step_by(4) {
        let x = a.add(i);
        let y = b.add(i);
        if (*x.add(3) & *y.add(3)) != 255 {
            return u64::MAX;
        }
        let r = (*x).abs_diff(*y);
        let g = (*x.add(1)).abs_diff(*y.add(1));
        let b = (*x.add(2)).abs_diff(*y.add(2));
        bins[r.max(g).max(b) as usize] += 1;
        sum += r as u64 + g as u64 + b as u64;
    }
    sum
}

#[cfg(target_arch = "x86_64")]
mod simd {
    use super::{Histogram, BYTES};
    use std::arch::x86_64::*;

    const _: () = assert!(BYTES % 32 == 0);

    #[target_feature(enable = "avx2")]
    pub unsafe fn blend(a: *const u8, b: *const u8, dst: *mut u8, w: u32) {
        let zero = _mm256_setzero_si256();
        let wa = _mm256_set1_epi16((256 - w) as i16);
        let wb = _mm256_set1_epi16(w as i16);
        let half = _mm256_set1_epi16(128);
        for i in (0..BYTES).step_by(32) {
            let x = _mm256_loadu_si256(a.add(i).cast());
            let y = _mm256_loadu_si256(b.add(i).cast());
            // The unsigned intermediate never exceeds 255 * 256 + 128.
            // Unpack and pack both operate within the same 128-bit lanes.
            let lo = _mm256_add_epi16(
                _mm256_mullo_epi16(_mm256_unpacklo_epi8(x, zero), wa),
                _mm256_mullo_epi16(_mm256_unpacklo_epi8(y, zero), wb),
            );
            let hi = _mm256_add_epi16(
                _mm256_mullo_epi16(_mm256_unpackhi_epi8(x, zero), wa),
                _mm256_mullo_epi16(_mm256_unpackhi_epi8(y, zero), wb),
            );
            let out = _mm256_packus_epi16(
                _mm256_srli_epi16::<8>(_mm256_add_epi16(lo, half)),
                _mm256_srli_epi16::<8>(_mm256_add_epi16(hi, half)),
            );
            _mm256_storeu_si256(dst.add(i).cast(), out);
        }
    }

    #[target_feature(enable = "avx2")]
    pub unsafe fn errors(a: *const u8, b: *const u8, bins: &mut Histogram) -> u64 {
        let mut sums = _mm256_setzero_si256();
        let mut opaque = _mm256_set1_epi32(-1);
        // Independent counters avoid a single dependency chain on bin 0.
        let mut local = [[0u32; 256]; 8];
        for i in (0..BYTES).step_by(32) {
            let x = _mm256_loadu_si256(a.add(i).cast());
            let y = _mm256_loadu_si256(b.add(i).cast());
            opaque = _mm256_and_si256(opaque, _mm256_and_si256(x, y));
            sums = _mm256_add_epi64(sums, _mm256_sad_epu8(x, y));
            let d = _mm256_or_si256(_mm256_subs_epu8(x, y), _mm256_subs_epu8(y, x));
            let rg = _mm256_max_epu8(d, _mm256_srli_epi32::<8>(d));
            let peak = _mm256_max_epu8(rg, _mm256_srli_epi32::<16>(d));
            let lanes: [u32; 8] = std::mem::transmute(peak);
            for j in 0..8 {
                local[j][lanes[j] as u8 as usize] += 1;
            }
        }
        // Both alpha channels must equal 255 everywhere. Their contribution
        // to SAD is then guaranteed to be zero.
        let mask = _mm256_set1_epi32(-16777216);
        if _mm256_testc_si256(opaque, mask) == 0 {
            return u64::MAX;
        }
        for part in &local {
            for (dst, n) in bins.iter_mut().zip(part) {
                *dst += *n;
            }
        }
        let lanes: [u64; 4] = std::mem::transmute(sums);
        lanes.into_iter().sum()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn unaligned_nonuniform_and_endpoints() {
        let mut x = vec![0u8; BYTES + 1];
        let mut y = vec![0u8; BYTES + 3];
        let mut out = vec![39u8; BYTES + 7];
        let (a, b) = (&mut x[1..], &mut y[3..]);
        for i in 0..BYTES {
            a[i] = if i % 4 == 3 { 255 } else { (i * 73) as u8 };
            b[i] = if i % 4 == 3 { 255 } else { (i * 17 + 91) as u8 };
        }
        for w in [0, 1, 73, 128, 255, 256] {
            unsafe { mix(a.as_ptr(), b.as_ptr(), out.as_mut_ptr().add(5), w) };
            for i in 0..BYTES {
                let v = (a[i] as u32 * (256 - w) + b[i] as u32 * w + 128) / 256;
                assert_eq!(out[i + 5], v as u8);
            }
            assert_eq!(&out[..5], &[39; 5]);
            assert_eq!(&out[BYTES + 5..], &[39; 2]);
        }
        unsafe { mix(a.as_ptr(), b.as_ptr(), out.as_mut_ptr().add(5), 257) };
        assert_eq!(&out[5..5 + BYTES], &b[..]);
    }

    #[test]
    fn histogram_reset_and_alpha() {
        let a = vec![255u8; BYTES + 1];
        let mut b = vec![255u8; BYTES + 3];
        let x = unsafe { a.as_ptr().add(1) };
        let y = unsafe { b.as_mut_ptr().add(3) };
        let mut bins = [42u32; 256];
        unsafe {
            for i in 0..BYTES / 4 {
                *y.add(4 * i + i % 3) = i as u8;
                *y.add(4 * i + (i + 1) % 3) = 255 - i as u8;
            }
            let mut expected = [0u32; 256];
            let sum = scalar_errors(x, y, &mut expected);
            assert_eq!(sum, (BYTES / 4) as u64 * 255);
            assert_eq!(compare(x, y, bins.as_mut_ptr()), sum);
            assert_eq!(bins, expected);
            assert_eq!(compare(x, x, bins.as_mut_ptr()), 0);
            assert_eq!(bins[0], (BYTES / 4) as u32);
            assert_eq!(bins[1..].iter().sum::<u32>(), 0);
            *y.add(BYTES - 1) = 254;
            assert_eq!(compare(y, y, bins.as_mut_ptr()), u64::MAX);
            assert_eq!(bins, [0; 256]);
        }
    }
}
