//! Standalone `rustc --test --edition=2021` entry for the frame-study candidate.
//! Baseline modules are included unmodified via `#[path]`.

#[path = "candidate.rs"]
pub mod candidate;
#[path = "../../desktop/src-tauri/src/frame_transport.rs"]
pub mod frame_transport;
#[path = "../../desktop/src-tauri/src/shm_ring.rs"]
pub mod shm_ring;

use candidate::*;
use frame_transport::FramePayload;
use shm_ring::{ShmRing, SLOT_BYTES, SLOT_COUNT, STATE_FREE, STATE_LEASED};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Barrier};
use std::time::{Duration, Instant};

struct FakeTime {
    base: Instant,
    millis: Arc<AtomicU64>,
}

impl FakeTime {
    fn new() -> Self {
        Self {
            base: Instant::now(),
            millis: Arc::new(AtomicU64::new(0)),
        }
    }

    fn clock(&self) -> Clock {
        let base = self.base;
        let millis = Arc::clone(&self.millis);
        Arc::new(move || base + Duration::from_millis(millis.load(Ordering::SeqCst)))
    }

    fn advance(&self, ms: u64) {
        self.millis.fetch_add(ms, Ordering::SeqCst);
    }
}

fn synthetic(len: usize, seed: u64) -> Vec<u8> {
    let mut out = Vec::with_capacity(len);
    let mut state = seed
        .wrapping_mul(0x9E37_79B9_7F4A_7C15)
        .wrapping_add(0x1442_69EC_8B59_BC65);
    let mut block = [0u8; 4096];
    while out.len() < len {
        for chunk in block.chunks_exact_mut(8) {
            state = state
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            chunk.copy_from_slice(&state.to_le_bytes());
        }
        let take = (len - out.len()).min(block.len());
        out.extend_from_slice(&block[..take]);
    }
    out
}

fn sha256_compress(h: &mut [u32; 8], block: &[u8; 64], k: &[u32; 64]) {
    let mut w = [0u32; 64];
    for i in 0..16 {
        w[i] = u32::from_be_bytes([
            block[i * 4],
            block[i * 4 + 1],
            block[i * 4 + 2],
            block[i * 4 + 3],
        ]);
    }
    for i in 16..64 {
        let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
        let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
        w[i] = w[i - 16]
            .wrapping_add(s0)
            .wrapping_add(w[i - 7])
            .wrapping_add(s1);
    }
    let mut a = h[0];
    let mut b = h[1];
    let mut c = h[2];
    let mut d = h[3];
    let mut e = h[4];
    let mut f = h[5];
    let mut g = h[6];
    let mut hh = h[7];
    for i in 0..64 {
        let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
        let ch = (e & f) ^ ((!e) & g);
        let temp1 = hh
            .wrapping_add(s1)
            .wrapping_add(ch)
            .wrapping_add(k[i])
            .wrapping_add(w[i]);
        let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
        let maj = (a & b) ^ (a & c) ^ (b & c);
        let temp2 = s0.wrapping_add(maj);
        hh = g;
        g = f;
        f = e;
        e = d.wrapping_add(temp1);
        d = c;
        c = b;
        b = a;
        a = temp1.wrapping_add(temp2);
    }
    h[0] = h[0].wrapping_add(a);
    h[1] = h[1].wrapping_add(b);
    h[2] = h[2].wrapping_add(c);
    h[3] = h[3].wrapping_add(d);
    h[4] = h[4].wrapping_add(e);
    h[5] = h[5].wrapping_add(f);
    h[6] = h[6].wrapping_add(g);
    h[7] = h[7].wrapping_add(hh);
}

fn sha256(data: &[u8]) -> [u8; 32] {
    const K: [u32; 64] = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4,
        0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe,
        0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f,
        0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7,
        0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc,
        0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
        0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116,
        0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7,
        0xc67178f2,
    ];
    let mut h: [u32; 8] = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab,
        0x5be0cd19,
    ];
    let mut chunks = data.chunks_exact(64);
    for chunk in &mut chunks {
        let mut block = [0u8; 64];
        block.copy_from_slice(chunk);
        sha256_compress(&mut h, &block, &K);
    }
    let rem = chunks.remainder();
    let mut tail = [0u8; 64];
    tail[..rem.len()].copy_from_slice(rem);
    tail[rem.len()] = 0x80;
    if rem.len() >= 56 {
        sha256_compress(&mut h, &tail, &K);
        tail = [0u8; 64];
    }
    let bit_len = (data.len() as u64).wrapping_mul(8);
    tail[56..64].copy_from_slice(&bit_len.to_be_bytes());
    sha256_compress(&mut h, &tail, &K);
    let mut out = [0u8; 32];
    for i in 0..8 {
        out[i * 4..i * 4 + 4].copy_from_slice(&h[i].to_be_bytes());
    }
    out
}

fn hex(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(bytes.len() * 2);
    for b in bytes {
        out.push_str(&format!("{:02x}", b));
    }
    out
}

fn assert_bytes_equal(truth: &[u8], got: &[u8], label: &str) {
    assert_eq!(truth.len(), got.len(), "{}: length mismatch", label);
    assert!(truth == got, "{}: byte mismatch", label);
}

fn assert_sha256_equal(truth: &[u8], got: &[u8], label: &str) {
    assert_eq!(
        hex(&sha256(truth)),
        hex(&sha256(got)),
        "{}: SHA-256 mismatch",
        label
    );
}

fn frame_meta(
    key: &str,
    ring_generation: u64,
    epoch: u64,
    width: u32,
    height: u32,
    format: PixelFormat,
    color_space: ColorSpace,
) -> FrameMeta {
    FrameMeta {
        frame_key: FrameKey::from(key),
        ring_generation,
        epoch,
        width,
        height,
        format,
        color_space,
    }
}

fn slot_state(ring: &ShmRing, slot: usize) -> u32 {
    ring.slot_state(slot).load(Ordering::Acquire)
}

fn assert_slot_free(ring: &ShmRing, slot: usize) {
    assert_eq!(
        slot_state(ring, slot),
        STATE_FREE,
        "slot {} should be STATE_FREE",
        slot
    );
}

fn assert_all_free(ring: &ShmRing) {
    for slot in 0..SLOT_COUNT {
        assert_slot_free(ring, slot);
    }
}

fn non_free_slots(ring: &ShmRing) -> usize {
    (0..SLOT_COUNT)
        .filter(|&slot| slot_state(ring, slot) != STATE_FREE)
        .count()
}

fn free_slot(ring: &ShmRing) -> Option<usize> {
    (0..SLOT_COUNT).find(|&slot| slot_state(ring, slot) == STATE_FREE)
}

fn assert_invariants(transport: &CandidateTransport, ring: &Arc<ShmRing>) {
    let status = transport.status();
    assert_eq!(status.retain_clones, 0);
    assert_eq!(status.retain_clone_bytes, 0);
    assert!(status.max_total_shm_leases <= SLOT_COUNT.saturating_sub(1));
    assert!(
        status.held_shm_leases <= status.max_total_shm_leases,
        "held {} > max {}: {:?}",
        status.held_shm_leases,
        status.max_total_shm_leases,
        status
    );
    assert!(
        status.pending_shm_leases + status.retained_shm_leases <= status.max_total_shm_leases,
        "pending + retained exceeds bound: {:?}",
        status
    );
    assert!(status.retained_entries <= status.max_retained_leases);
    assert!(
        status.pending_shm_leases + status.retained_shm_leases + status.inflight_guards
            <= status.held_shm_leases,
        "accounted leases exceed held: {:?}",
        status
    );
    assert_eq!(
        non_free_slots(ring),
        status.held_shm_leases,
        "non-free ring slots must match held leases: {:?}",
        status
    );
    assert_eq!(status.retain_clones, 0);
    assert_eq!(status.retain_clone_bytes, 0);
    assert_eq!(
        Arc::strong_count(ring),
        1 + status.held_shm_leases,
        "ring strong count must equal 1 + held leases: {:?}",
        status
    );
}

fn insert_shm(
    transport: &CandidateTransport,
    ring: &Arc<ShmRing>,
    slot: usize,
    data: &[u8],
    meta: FrameMeta,
    retain_for_cache: bool,
) -> Result<(u64, StrongIdentity), MetadataError> {
    assert_slot_free(ring, slot);
    ring.write_slot_for_test(slot, data);
    let lease = ring.take_lease(slot, data.len()).expect("take lease");
    let meta_for_identity = meta.clone();
    let byte_len = data.len();
    match transport.insert_identified(FramePayload::Shm(lease), meta, retain_for_cache) {
        Ok(id) => Ok((
            id,
            StrongIdentity::from_meta(id, meta_for_identity, Some(slot), byte_len),
        )),
        Err(err) => {
            assert_slot_free(ring, slot);
            Err(err)
        }
    }
}

fn insert_shm_legacy(
    transport: &CandidateTransport,
    ring: &Arc<ShmRing>,
    slot: usize,
    data: &[u8],
    retain_for_cache: bool,
) -> u64 {
    assert_slot_free(ring, slot);
    ring.write_slot_for_test(slot, data);
    let lease = ring.take_lease(slot, data.len()).expect("take lease");
    transport.insert_with_policy(FramePayload::Shm(lease), retain_for_cache)
}

#[test]
fn sha256_known_vectors() {
    assert_eq!(
        hex(&sha256(b"")),
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    );
    assert_eq!(
        hex(&sha256(b"abc")),
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    );
    let sample = synthetic(1000, 7);
    assert_eq!(sha256(&sample), sha256(&sample.clone()));
}

#[test]
fn zero_retain_clone_lease_lifetime_and_webview_independence() {
    let time = FakeTime::new();
    let ring = Arc::new(ShmRing::create("cand-zero", 7).expect("create ring"));
    let transport = CandidateTransport::with_clock(time.clock());
    let truth = synthetic(320 * 240 * 8, 11);
    let meta = frame_meta(
        "cache-key-a",
        7,
        3,
        320,
        240,
        PixelFormat::Rgba16,
        ColorSpace::DisplayP3,
    );
    let (id, identity) = insert_shm(&transport, &ring, 0, &truth, meta, true).expect("insert");

    let webview = transport.take(id).expect("take webview vec");
    assert_bytes_equal(&truth, &webview, "webview vec");
    assert_eq!(
        slot_state(&ring, 0),
        STATE_LEASED,
        "lease must survive take"
    );
    assert_ne!(webview.as_ptr() as usize, 0);

    let status = transport.status();
    assert_eq!(status.retain_clones, 0);
    assert_eq!(status.retain_clone_bytes, 0);
    assert_eq!(status.lease_backed_retains, 1);
    assert_eq!(status.retained_entries, 1);
    assert_eq!(status.retained_active_entries, 1);
    assert_eq!(status.retained_shm_leases, 1);
    assert_eq!(status.retained_bytes, truth.len());
    assert_eq!(status.pending_entries, 0);
    assert_eq!(status.held_shm_leases, 1);
    assert_eq!(status.max_total_shm_leases, 2);
    assert_eq!(status.max_retained_leases, 1);
    assert_eq!(transport.identity_of(id), Some(identity.clone()));
    assert_invariants(&transport, &ring);

    let frame = transport.take_retained(&identity).expect("one-shot guard");
    assert!(frame.is_lease_backed());
    assert_eq!(frame.identity(), &identity);
    assert_eq!(frame.slot(), Some(0));
    assert_eq!(frame.len(), truth.len());
    assert!(!frame.is_empty());
    assert_eq!(
        slot_state(&ring, 0),
        STATE_LEASED,
        "lease must stay LEASED while guard borrows cache slice"
    );
    assert_ne!(
        frame.as_slice().as_ptr(),
        webview.as_ptr(),
        "cache slice must be SHM-backed, not the WebView Vec"
    );
    assert_bytes_equal(&truth, frame.as_slice(), "lease slice");
    assert_bytes_equal(&truth, &webview, "webview after guard");
    assert_sha256_equal(&truth, &webview, "webview sha");
    assert_sha256_equal(&truth, frame.as_slice(), "lease slice sha");
    drop(frame);
    assert_slot_free(&ring, 0);
    assert!(transport.take_retained(&identity).is_none());
    let status = transport.status();
    assert_eq!(status.retained_entries, 0);
    assert_eq!(status.inflight_guards, 0);
    assert_eq!(status.held_shm_leases, 0);
    assert_eq!(status.consumed, 1);
    assert!(status.rejected_reads >= 1);
    assert_invariants(&transport, &ring);

    // Overwrite the freed slot with replacement pixels; the already returned
    // WebView Vec must remain byte-identical and independent.
    let replacement = synthetic(truth.len(), 999);
    ring.write_slot_for_test(0, &replacement);
    let lease = ring.take_lease(0, replacement.len()).expect("new lease");
    drop(lease);
    assert_slot_free(&ring, 0);
    assert_bytes_equal(&truth, &webview, "webview unchanged after slot overwrite");
    assert_sha256_equal(&truth, &webview, "webview sha after overwrite");
    assert_eq!(Arc::strong_count(&ring), 1);
    drop(transport);
    assert_all_free(&ring);
    assert_eq!(Arc::strong_count(&ring), 1);
}

#[test]
fn formats_colorspaces_asymmetric_and_cross_format_identities() {
    let cases = [
        (
            "c0",
            "key-0",
            512u32,
            256u32,
            PixelFormat::Rgba8,
            ColorSpace::Srgb,
            21u64,
        ),
        (
            "c1",
            "key-1",
            256,
            512,
            PixelFormat::Rgba8,
            ColorSpace::Srgb,
            22,
        ),
        (
            "c2",
            "key-2",
            256,
            256,
            PixelFormat::Rgba16,
            ColorSpace::Srgb,
            23,
        ),
        (
            "c3",
            "key-3",
            320,
            240,
            PixelFormat::Rgba16,
            ColorSpace::DisplayP3,
            24,
        ),
        (
            "c4",
            "key-4",
            320,
            240,
            PixelFormat::Rgba16,
            ColorSpace::Srgb,
            24,
        ),
        (
            "c5",
            "key-5",
            320,
            240,
            PixelFormat::Rgba8,
            ColorSpace::DisplayP3,
            25,
        ),
    ];
    for (index, (label, key, width, height, format, color_space, seed)) in cases.iter().enumerate()
    {
        let time = FakeTime::new();
        let ring = Arc::new(ShmRing::create(label, 11 + index as u64).expect("create ring"));
        let transport = CandidateTransport::with_clock(time.clock());
        let len = (*width as usize) * (*height as usize) * format.bytes_per_pixel();
        let truth = synthetic(len, *seed);
        let meta = frame_meta(
            key,
            11 + index as u64,
            100 + index as u64,
            *width,
            *height,
            *format,
            *color_space,
        );
        let (id, identity) =
            insert_shm(&transport, &ring, 0, &truth, meta, true).expect("insert case");
        let webview = transport.take(id).expect("take case");
        assert_bytes_equal(&truth, &webview, &format!("{} webview", label));
        assert_sha256_equal(&truth, &webview, &format!("{} webview sha", label));
        assert_eq!(slot_state(&ring, 0), STATE_LEASED, "{} slot", label);
        assert_invariants(&transport, &ring);

        let mut wrongs: Vec<(String, StrongIdentity)> = Vec::new();
        let mut wrong = identity.clone();
        wrong.frame_id += 1;
        wrongs.push(("frame_id".into(), wrong));
        let mut wrong = identity.clone();
        wrong.frame_key = FrameKey::from("wrong-key");
        wrongs.push(("frame_key".into(), wrong));
        let mut wrong = identity.clone();
        wrong.ring_generation += 1;
        wrongs.push(("ring_generation".into(), wrong));
        let mut wrong = identity.clone();
        wrong.epoch += 1;
        wrongs.push(("epoch".into(), wrong));
        let mut wrong = identity.clone();
        wrong.slot = Some((0 + 1) % SLOT_COUNT);
        wrongs.push(("slot".into(), wrong));
        let mut wrong = identity.clone();
        wrong.slot = None;
        wrongs.push(("slot_none".into(), wrong));
        let mut wrong = identity.clone();
        wrong.width += 1;
        wrongs.push(("width".into(), wrong));
        let mut wrong = identity.clone();
        wrong.height += 1;
        wrongs.push(("height".into(), wrong));
        let mut wrong = identity.clone();
        wrong.format = match wrong.format {
            PixelFormat::Rgba8 => PixelFormat::Rgba16,
            PixelFormat::Rgba16 => PixelFormat::Rgba8,
        };
        wrongs.push(("format".into(), wrong));
        let mut wrong = identity.clone();
        wrong.color_space = match wrong.color_space {
            ColorSpace::Srgb => ColorSpace::DisplayP3,
            ColorSpace::DisplayP3 => ColorSpace::Srgb,
        };
        wrongs.push(("color_space".into(), wrong));
        let mut wrong = identity.clone();
        wrong.byte_len = wrong.byte_len.saturating_sub(1);
        wrongs.push(("byte_len".into(), wrong));

        if *width == 512 && *height == 256 && *format == PixelFormat::Rgba8 {
            // Same byte length, transposed dimensions.
            let mut wrong = identity.clone();
            wrong.width = 256;
            wrong.height = 512;
            wrongs.push(("transposed_dimensions".into(), wrong));
        }
        if *width == 256 && *height == 256 && *format == PixelFormat::Rgba16 {
            // Same byte length, rgba8 512x256 vs rgba16 256x256.
            let mut wrong = identity.clone();
            wrong.width = 512;
            wrong.height = 256;
            wrong.format = PixelFormat::Rgba8;
            wrongs.push(("same_len_cross_format".into(), wrong));
        }

        for (field, wrong) in wrongs {
            assert!(
                transport.take_retained(&wrong).is_none(),
                "{} {} mismatch must be rejected",
                label,
                field
            );
            assert_eq!(
                slot_state(&ring, 0),
                STATE_LEASED,
                "{} after mismatch {}",
                label,
                field
            );
            let status = transport.status();
            assert_eq!(
                status.retained_entries, 1,
                "{} {} must not consume",
                label, field
            );
            assert_eq!(status.retained_active_entries, 1);
        }
        assert_invariants(&transport, &ring);

        let frame = transport
            .take_retained(&identity)
            .expect("exact identity guard");
        assert!(frame.is_lease_backed());
        assert_eq!(slot_state(&ring, 0), STATE_LEASED);
        assert_ne!(frame.as_slice().as_ptr(), webview.as_ptr());
        assert_bytes_equal(&truth, frame.as_slice(), &format!("{} lease slice", label));
        assert_sha256_equal(&truth, frame.as_slice(), &format!("{} lease sha", label));
        drop(frame);
        assert_slot_free(&ring, 0);
        assert!(transport.take_retained(&identity).is_none());
        assert_invariants(&transport, &ring);
        drop(transport);
        assert_all_free(&ring);
        assert_eq!(Arc::strong_count(&ring), 1);
    }
}

#[test]
fn same_spec_different_pixels_and_same_slot_reuse() {
    let time = FakeTime::new();
    let ring = Arc::new(ShmRing::create("cand-reuse", 31).expect("create ring"));
    let transport = CandidateTransport::with_clock(time.clock());
    let truth_a = synthetic(320 * 240 * 8, 101);
    let truth_b = synthetic(320 * 240 * 8, 202);
    let meta = frame_meta(
        "same-key",
        31,
        5,
        320,
        240,
        PixelFormat::Rgba16,
        ColorSpace::Srgb,
    );

    let (id_a, idn_a) =
        insert_shm(&transport, &ring, 0, &truth_a, meta.clone(), true).expect("insert A");
    let view_a = transport.take(id_a).expect("take A");
    assert_bytes_equal(&truth_a, &view_a, "A view");
    let guard_a = transport.take_retained(&idn_a).expect("A guard");
    assert_bytes_equal(&truth_a, guard_a.as_slice(), "A guard bytes");
    drop(guard_a);
    assert_slot_free(&ring, 0);

    let (id_b, idn_b) =
        insert_shm(&transport, &ring, 0, &truth_b, meta, true).expect("insert B on reused slot");
    let view_b = transport.take(id_b).expect("take B");
    assert_bytes_equal(&truth_b, &view_b, "B view");
    assert_eq!(slot_state(&ring, 0), STATE_LEASED);

    // Both old frame id and wrong identity fields must be rejected; B's key
    // matches A's key, so frame_id is the exact discriminator here.
    assert!(transport.take_retained(&idn_a).is_none());
    let mut wrong = idn_b.clone();
    wrong.frame_id = id_a;
    assert!(transport.take_retained(&wrong).is_none());
    assert_eq!(
        slot_state(&ring, 0),
        STATE_LEASED,
        "wrong read must not consume B"
    );
    assert_bytes_equal(&truth_a, &view_a, "old WebView A unchanged");

    let guard_b = transport.take_retained(&idn_b).expect("B exact guard");
    assert_bytes_equal(&truth_b, guard_b.as_slice(), "B guard bytes");
    assert_ne!(view_b.as_slice().as_ptr(), guard_b.as_slice().as_ptr());
    drop(guard_b);
    assert_slot_free(&ring, 0);
    assert!(transport.take_retained(&idn_b).is_none());
    assert_invariants(&transport, &ring);
    drop(transport);
    assert_all_free(&ring);
    assert_eq!(Arc::strong_count(&ring), 1);
}

#[test]
fn threshold_boundaries_owned_retain_false_and_missing_identity() {
    assert_eq!(PROTOCOL_THRESHOLD_BYTES, 256 * 1024);
    assert_eq!(MAX_IMAGE_BYTES, 64 * 1024 * 1024);
    assert_eq!(MAX_SLOTS, 24);
    assert_eq!(MAX_TOTAL_BYTES, 512 * 1024 * 1024);
    assert_eq!(MAX_RETAINED_LEASES, 1);
    assert_eq!(SLOT_COUNT, 3);

    // < threshold: 256x255 rgba8 = 261,120 bytes.
    {
        let time = FakeTime::new();
        let ring = Arc::new(ShmRing::create("cand-below", 41).expect("create ring"));
        let transport = CandidateTransport::with_clock(time.clock());
        let truth = synthetic(256 * 255 * 4, 1);
        let meta = frame_meta(
            "below",
            41,
            1,
            256,
            255,
            PixelFormat::Rgba8,
            ColorSpace::Srgb,
        );
        let (id, identity) =
            insert_shm(&transport, &ring, 0, &truth, meta, true).expect("insert below");
        assert_eq!(truth.len(), 261_120);
        let view = transport.take(id).expect("take below");
        assert_bytes_equal(&truth, &view, "below threshold webview");
        assert_sha256_equal(&truth, &view, "below threshold sha");
        assert_slot_free(&ring, 0);
        assert!(transport.take_retained(&identity).is_none());
        let status = transport.status();
        assert_eq!(status.retained_entries, 0);
        assert_eq!(status.lease_backed_retains, 0);
        assert_eq!(status.retain_skips, 1);
        assert_eq!(status.held_shm_leases, 0);
        assert_eq!(status.retain_clones, 0);
        assert_eq!(status.retain_clone_bytes, 0);
        drop(transport);
        assert_all_free(&ring);
        assert_eq!(Arc::strong_count(&ring), 1);
    }

    // == threshold: 256x256 rgba8 = 262,144 bytes.
    {
        let time = FakeTime::new();
        let ring = Arc::new(ShmRing::create("cand-eq", 42).expect("create ring"));
        let transport = CandidateTransport::with_clock(time.clock());
        let truth = synthetic(256 * 256 * 4, 2);
        let meta = frame_meta("eq", 42, 2, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb);
        let (id, identity) =
            insert_shm(&transport, &ring, 0, &truth, meta, true).expect("insert eq");
        assert_eq!(truth.len(), PROTOCOL_THRESHOLD_BYTES);
        let view = transport.take(id).expect("take eq");
        assert_bytes_equal(&truth, &view, "equal threshold webview");
        assert_eq!(slot_state(&ring, 0), STATE_LEASED);
        let guard = transport
            .take_retained(&identity)
            .expect("equal threshold guard");
        assert_bytes_equal(&truth, guard.as_slice(), "equal threshold slice");
        assert_sha256_equal(&truth, guard.as_slice(), "equal threshold sha");
        assert_eq!(slot_state(&ring, 0), STATE_LEASED);
        drop(guard);
        assert_slot_free(&ring, 0);
        assert!(transport.take_retained(&identity).is_none());
        assert_invariants(&transport, &ring);
        drop(transport);
        assert_eq!(Arc::strong_count(&ring), 1);
    }

    // retain_for_cache=false: lease released immediately, no retention.
    {
        let time = FakeTime::new();
        let ring = Arc::new(ShmRing::create("cand-live", 43).expect("create ring"));
        let transport = CandidateTransport::with_clock(time.clock());
        let truth = synthetic(256 * 256 * 4, 3);
        let meta = frame_meta(
            "live",
            43,
            3,
            256,
            256,
            PixelFormat::Rgba8,
            ColorSpace::Srgb,
        );
        let (id, identity) =
            insert_shm(&transport, &ring, 0, &truth, meta, false).expect("insert live");
        let view = transport.take(id).expect("take live");
        assert_bytes_equal(&truth, &view, "live webview");
        assert_slot_free(&ring, 0);
        assert!(transport.take_retained(&identity).is_none());
        let status = transport.status();
        assert_eq!(status.retain_skips, 1);
        assert_eq!(status.retained_entries, 0);
        assert_eq!(status.lease_backed_retains, 0);
        assert_eq!(status.retain_clones, 0);
        drop(transport);
        assert_all_free(&ring);
    }

    // Owned payload: moved, never cloned and never retained.
    {
        let time = FakeTime::new();
        let transport = CandidateTransport::with_clock(time.clock());
        let truth = synthetic(512 * 256 * 4, 4);
        let meta = frame_meta(
            "owned",
            0,
            4,
            512,
            256,
            PixelFormat::Rgba8,
            ColorSpace::Srgb,
        );
        let owned_payload = truth.clone();
        let ptr = owned_payload.as_ptr();
        let id = transport
            .insert_identified(FramePayload::Owned(owned_payload), meta.clone(), true)
            .expect("insert owned");
        let identity = StrongIdentity::from_meta(id, meta, None, truth.len());
        let view = transport.take(id).expect("take owned");
        assert_eq!(
            view.as_ptr(),
            ptr,
            "Owned take must move the same Vec, not clone"
        );
        assert_bytes_equal(&truth, &view, "owned bytes");
        assert_sha256_equal(&truth, &view, "owned sha");
        assert!(transport.take_retained(&identity).is_none());
        let status = transport.status();
        assert_eq!(status.owned_passthroughs, 1);
        assert_eq!(status.retained_entries, 0);
        assert_eq!(status.lease_backed_retains, 0);
        assert_eq!(status.retain_clones, 0);
        assert_eq!(status.retain_clone_bytes, 0);
        drop(transport);
    }

    // Missing identity (legacy API): WebView Vec works, retention is off.
    {
        let time = FakeTime::new();
        let ring = Arc::new(ShmRing::create("cand-legacy", 44).expect("create ring"));
        let transport = CandidateTransport::with_clock(time.clock());
        let truth = synthetic(256 * 256 * 4, 5);
        let id = insert_shm_legacy(&transport, &ring, 0, &truth, true);
        let view = transport.take(id).expect("legacy take");
        assert_bytes_equal(&truth, &view, "legacy webview");
        assert_slot_free(&ring, 0);
        assert!(transport.identity_of(id).is_none());
        let status = transport.status();
        assert_eq!(status.unidentified_inserts, 1);
        assert_eq!(status.retained_entries, 0);
        assert_eq!(status.lease_backed_retains, 0);
        assert_eq!(status.retain_clones, 0);
        let fake_identity = StrongIdentity {
            frame_id: id,
            frame_key: FrameKey::from("legacy"),
            ring_generation: 44,
            epoch: 0,
            slot: Some(0),
            width: 256,
            height: 256,
            format: PixelFormat::Rgba8,
            color_space: ColorSpace::Srgb,
            byte_len: truth.len(),
        };
        assert!(transport.take_retained(&fake_identity).is_none());
        let owned_id = transport.insert(FramePayload::Owned(vec![1u8, 2, 3, 4]));
        assert_eq!(transport.take(owned_id), Some(vec![1, 2, 3, 4]));
        drop(transport);
        assert_all_free(&ring);
        assert_eq!(Arc::strong_count(&ring), 1);
    }
}

#[test]
fn max_image_boundary_and_over_limit() {
    // == MAX_IMAGE (64 MiB) and > MAX_IMAGE (64 MiB + 16 KiB), SHM where the
    // platform slot can hold the payload; otherwise exercise Owned fallback.
    if SLOT_BYTES >= MAX_IMAGE_BYTES {
        let time = FakeTime::new();
        let ring = Arc::new(ShmRing::create("cand-max", 51).expect("create ring"));
        let transport = CandidateTransport::with_clock(time.clock());
        let truth = synthetic(MAX_IMAGE_BYTES, 61);
        let truth_digest = sha256(&truth);
        let meta = frame_meta(
            "max-rgba8",
            51,
            1,
            4096,
            4096,
            PixelFormat::Rgba8,
            ColorSpace::Srgb,
        );
        let (id, identity) =
            insert_shm(&transport, &ring, 0, &truth, meta, true).expect("insert max image");
        let view = transport.take(id).expect("take max image");
        assert_bytes_equal(&truth, &view, "max image webview");
        assert_eq!(sha256(&view), truth_digest, "max image webview sha");
        assert_eq!(slot_state(&ring, 0), STATE_LEASED);
        let guard = transport.take_retained(&identity).expect("max image guard");
        assert_eq!(slot_state(&ring, 0), STATE_LEASED);
        assert_bytes_equal(&truth, guard.as_slice(), "max image lease slice");
        assert_ne!(guard.as_slice().as_ptr(), view.as_ptr());
        drop(guard);
        assert_slot_free(&ring, 0);
        assert!(transport.take_retained(&identity).is_none());
        assert_invariants(&transport, &ring);

        // Same 64 MiB length with rgba16 4096x2048 dimensions.
        let meta16 = frame_meta(
            "max-rgba16",
            51,
            2,
            4096,
            2048,
            PixelFormat::Rgba16,
            ColorSpace::Srgb,
        );
        let (id16, identity16) =
            insert_shm(&transport, &ring, 0, &truth, meta16, true).expect("insert max rgba16");
        let view16 = transport.take(id16).expect("take max rgba16");
        assert_bytes_equal(&truth, &view16, "max rgba16 webview");
        assert_eq!(sha256(&view16), truth_digest, "max rgba16 webview sha");
        let guard16 = transport
            .take_retained(&identity16)
            .expect("max rgba16 guard");
        assert_bytes_equal(&truth, guard16.as_slice(), "max rgba16 slice");
        drop(guard16);
        assert_slot_free(&ring, 0);
        drop(transport);
        assert_all_free(&ring);
        assert_eq!(Arc::strong_count(&ring), 1);
        drop(truth);
    }

    let over_len = MAX_IMAGE_BYTES + 16 * 1024;
    if SLOT_BYTES >= over_len {
        let time = FakeTime::new();
        let ring = Arc::new(ShmRing::create("cand-over", 52).expect("create ring"));
        let transport = CandidateTransport::with_clock(time.clock());
        let truth = synthetic(over_len, 62);
        let meta = frame_meta(
            "over",
            52,
            3,
            4096,
            4097,
            PixelFormat::Rgba8,
            ColorSpace::Srgb,
        );
        let (id, identity) =
            insert_shm(&transport, &ring, 0, &truth, meta, true).expect("insert over max image");
        let view = transport.take(id).expect("take over max image");
        assert_bytes_equal(&truth, &view, "over max image webview");
        assert_slot_free(&ring, 0);
        assert!(transport.take_retained(&identity).is_none());
        let status = transport.status();
        assert_eq!(status.retained_entries, 0);
        assert_eq!(status.lease_backed_retains, 0);
        assert_eq!(status.retain_skips, 1);
        assert_eq!(status.retain_clones, 0);
        assert_eq!(status.retain_clone_bytes, 0);
        assert_eq!(status.held_shm_leases, 0);
        assert_invariants(&transport, &ring);
        drop(transport);
        assert_all_free(&ring);
        assert_eq!(Arc::strong_count(&ring), 1);
    } else {
        let time = FakeTime::new();
        let transport = CandidateTransport::with_clock(time.clock());
        let truth = synthetic(over_len, 62);
        let meta = frame_meta(
            "over-owned",
            0,
            3,
            4096,
            4097,
            PixelFormat::Rgba8,
            ColorSpace::Srgb,
        );
        let id = transport
            .insert_identified(FramePayload::Owned(truth.clone()), meta.clone(), true)
            .expect("insert over owned");
        let identity = StrongIdentity::from_meta(id, meta, None, truth.len());
        let view = transport.take(id).expect("take over owned");
        assert_bytes_equal(&truth, &view, "over owned webview");
        assert!(transport.take_retained(&identity).is_none());
        assert_eq!(transport.status().retained_entries, 0);
        drop(transport);
    }
}

#[test]
fn invalid_metadata_shm_bounds_and_queue_limits() {
    let time = FakeTime::new();
    let ring = Arc::new(ShmRing::create("cand-invalid", 61).expect("create ring"));
    let transport = CandidateTransport::with_clock(time.clock());
    let data = synthetic(64, 7);

    let invalid_cases = [
        (
            "width0",
            frame_meta("bad", 61, 1, 0, 4, PixelFormat::Rgba8, ColorSpace::Srgb),
            MetadataError::ZeroDimension,
        ),
        (
            "height0",
            frame_meta("bad", 61, 1, 4, 0, PixelFormat::Rgba8, ColorSpace::Srgb),
            MetadataError::ZeroDimension,
        ),
        (
            "widthbig",
            frame_meta("bad", 61, 1, 16385, 1, PixelFormat::Rgba8, ColorSpace::Srgb),
            MetadataError::DimensionTooLarge,
        ),
        (
            "heightbig",
            frame_meta("bad", 61, 1, 1, 16385, PixelFormat::Rgba8, ColorSpace::Srgb),
            MetadataError::DimensionTooLarge,
        ),
        (
            "u32max",
            frame_meta(
                "bad",
                61,
                1,
                u32::MAX,
                u32::MAX,
                PixelFormat::Rgba8,
                ColorSpace::Srgb,
            ),
            MetadataError::DimensionTooLarge,
        ),
        (
            "lenmismatch",
            frame_meta("bad", 61, 1, 4, 5, PixelFormat::Rgba8, ColorSpace::Srgb),
            MetadataError::ByteLengthMismatch,
        ),
        (
            "formatmismatch",
            frame_meta("bad", 61, 1, 4, 4, PixelFormat::Rgba16, ColorSpace::Srgb),
            MetadataError::ByteLengthMismatch,
        ),
    ];
    for (label, meta, expected) in invalid_cases {
        let result = insert_shm(&transport, &ring, 0, &data, meta, true);
        assert_eq!(result, Err(expected), "{}", label);
        assert_slot_free(&ring, 0);
    }
    assert!(transport.status().rejected_inserts >= 7);
    assert_eq!(transport.status().pending_entries, 0);

    // Wire parsers reject invalid formats/color spaces.
    assert_eq!(PixelFormat::parse("rgba8"), Some(PixelFormat::Rgba8));
    assert_eq!(PixelFormat::parse("rgba16"), Some(PixelFormat::Rgba16));
    assert!(PixelFormat::parse("rgba32").is_none());
    assert!(PixelFormat::parse("RGBA8").is_none());
    assert!(PixelFormat::parse("").is_none());
    assert_eq!(ColorSpace::parse("sRGB"), Some(ColorSpace::Srgb));
    assert_eq!(ColorSpace::parse("Display P3"), Some(ColorSpace::DisplayP3));
    assert!(ColorSpace::parse("DisplayP3").is_none());
    assert!(ColorSpace::parse("AdobeRGB").is_none());
    assert!(ColorSpace::parse("").is_none());

    // Identity-level slot/length bounds.
    let mut idn = StrongIdentity {
        frame_id: 1,
        frame_key: FrameKey::from("k"),
        ring_generation: 61,
        epoch: 1,
        slot: Some(SLOT_COUNT),
        width: 1,
        height: 1,
        format: PixelFormat::Rgba8,
        color_space: ColorSpace::Srgb,
        byte_len: 4,
    };
    assert_eq!(idn.validate_metadata(), Err(MetadataError::InvalidSlot));
    idn.slot = Some(0);
    idn.width = 16384;
    idn.height = 16384;
    idn.format = PixelFormat::Rgba16;
    idn.byte_len = 16384usize * 16384 * 8;
    assert_eq!(
        idn.validate_metadata(),
        Err(MetadataError::LengthExceedsSlot)
    );

    // SHM ring bounds / non-READY state are rejected by the real shm_ring.
    assert!(ring.take_lease(SLOT_COUNT, 16).is_err());
    assert!(ring.take_lease(0, SLOT_BYTES + 1).is_err());
    assert!(ring.take_lease(0, 16).is_err());
    ring.write_slot_for_test(0, &data);
    let lease = ring.take_lease(0, data.len()).expect("valid lease");
    assert!(ring.take_lease(0, data.len()).is_err());
    drop(lease);
    assert_slot_free(&ring, 0);

    // Pending queue MAX_SLOTS=24: inserting 27 evicts the three oldest.
    let meta_small = frame_meta("q", 0, 1, 1, 1, PixelFormat::Rgba8, ColorSpace::Srgb);
    let mut ids = Vec::new();
    for i in 0..27u8 {
        let id = transport
            .insert_identified(
                FramePayload::Owned(vec![i, i ^ 0x55, i ^ 0xAA, i ^ 0xFF]),
                meta_small.clone(),
                false,
            )
            .expect("queue insert");
        ids.push(id);
    }
    assert_eq!(transport.status().pending_entries, MAX_SLOTS);
    assert_eq!(transport.status().evicted_pending, 3);
    for id in ids.iter().take(3) {
        assert!(transport.take(*id).is_none());
    }
    for (offset, id) in ids.iter().skip(3).enumerate() {
        let i = (offset + 3) as u8;
        assert_eq!(
            transport.take(*id),
            Some(vec![i, i ^ 0x55, i ^ 0xAA, i ^ 0xFF])
        );
    }
    assert_invariants(&transport, &ring);

    // MAX_TOTAL_BYTES eviction with an isolated small budget.
    let mut limits = Limits::baseline();
    limits.max_total_bytes = 4096;
    let small_transport = CandidateTransport::with_limits_and_clock(limits, time.clock());
    let meta_2048 = frame_meta("total", 0, 1, 32, 16, PixelFormat::Rgba8, ColorSpace::Srgb);
    let mut total_ids = Vec::new();
    for i in 0..3u8 {
        let bytes = vec![i; 2048];
        let id = small_transport
            .insert_identified(FramePayload::Owned(bytes), meta_2048.clone(), false)
            .expect("2048 insert");
        total_ids.push(id);
    }
    assert!(small_transport.take(total_ids[0]).is_none());
    assert!(small_transport.take(total_ids[1]).is_some());
    assert!(small_transport.take(total_ids[2]).is_some());
    assert_eq!(small_transport.status().evicted_pending, 1);

    // Single payload over the queue budget is intercepted.
    let meta_4160 = frame_meta("big", 0, 1, 65, 16, PixelFormat::Rgba8, ColorSpace::Srgb);
    let result = small_transport.insert_identified(
        FramePayload::Owned(vec![0u8; 4160]),
        meta_4160.clone(),
        false,
    );
    assert_eq!(result, Err(MetadataError::PayloadTooLarge));
    let big_shm = synthetic(4160, 8);
    let result = insert_shm(&small_transport, &ring, 0, &big_shm, meta_4160, true);
    assert_eq!(result, Err(MetadataError::PayloadTooLarge));
    assert_slot_free(&ring, 0);

    drop(transport);
    drop(small_transport);
    assert_all_free(&ring);
    assert_eq!(Arc::strong_count(&ring), 1);
}

#[test]
fn busy_pressure_priority_ring_invariant_and_guards() {
    // Scenario A: taking a new retained frame evicts the old retained lease.
    {
        let time = FakeTime::new();
        let ring = Arc::new(ShmRing::create("cand-busy-a", 71).expect("create ring"));
        let transport = CandidateTransport::with_clock(time.clock());
        let data_a = synthetic(256 * 256 * 4, 1);
        let data_b = synthetic(256 * 256 * 4, 2);
        let (id_a, idn_a) = insert_shm(
            &transport,
            &ring,
            0,
            &data_a,
            frame_meta("a", 71, 1, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert A");
        let view_a = transport.take(id_a).expect("take A");
        assert_eq!(slot_state(&ring, 0), STATE_LEASED);
        assert_invariants(&transport, &ring);

        let (id_b, idn_b) = insert_shm(
            &transport,
            &ring,
            1,
            &data_b,
            frame_meta("b", 71, 2, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert B");
        assert_invariants(&transport, &ring);
        let view_b = transport.take(id_b).expect("take B");
        assert_bytes_equal(&data_b, &view_b, "B view");
        assert_slot_free(&ring, 0);
        assert_eq!(slot_state(&ring, 1), STATE_LEASED);
        assert_invariants(&transport, &ring);
        assert!(transport.take_retained(&idn_a).is_none());
        let status = transport.status();
        assert!(status.evicted_retained >= 1);
        assert_eq!(status.retained_entries, 1);
        assert_eq!(status.held_shm_leases, 1);
        assert_eq!(status.lease_backed_retains, 2);
        assert_bytes_equal(&data_a, &view_a, "A view intact");
        let guard_b = transport.take_retained(&idn_b).expect("B guard");
        assert_eq!(slot_state(&ring, 1), STATE_LEASED);
        assert_bytes_equal(&data_b, guard_b.as_slice(), "B guard");
        drop(guard_b);
        assert_slot_free(&ring, 1);
        assert_invariants(&transport, &ring);
        assert_eq!(Arc::strong_count(&ring), 1);
        drop(transport);
        assert_eq!(Arc::strong_count(&ring), 1);
    }

    // Scenario B: third pending SHM frame materializes the oldest pending.
    {
        let time = FakeTime::new();
        let ring = Arc::new(ShmRing::create("cand-busy-b", 72).expect("create ring"));
        let transport = CandidateTransport::with_clock(time.clock());
        let data_a = synthetic(256 * 256 * 4, 3);
        let data_b = synthetic(256 * 256 * 4, 4);
        let data_c = synthetic(256 * 256 * 4, 5);
        let (id_a, idn_a) = insert_shm(
            &transport,
            &ring,
            0,
            &data_a,
            frame_meta("a", 72, 1, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert A");
        let (id_b, idn_b) = insert_shm(
            &transport,
            &ring,
            1,
            &data_b,
            frame_meta("b", 72, 2, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert B");
        assert_eq!(slot_state(&ring, 0), STATE_LEASED);
        assert_eq!(slot_state(&ring, 1), STATE_LEASED);
        let (id_c, _) = insert_shm(
            &transport,
            &ring,
            2,
            &data_c,
            frame_meta("c", 72, 3, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert C");
        assert_slot_free(&ring, 0);
        assert_eq!(slot_state(&ring, 1), STATE_LEASED);
        assert_eq!(slot_state(&ring, 2), STATE_LEASED);
        let status = transport.status();
        assert_eq!(status.materialized_pending, 1);
        assert_eq!(status.evicted_retained, 0);
        assert_eq!(status.held_shm_leases, 2);
        assert_invariants(&transport, &ring);

        let view_a = transport.take(id_a).expect("materialized A still served");
        assert_bytes_equal(&data_a, &view_a, "materialized A bytes");
        assert!(transport.take_retained(&idn_a).is_none());
        let view_b = transport.take(id_b).expect("take B");
        assert_bytes_equal(&data_b, &view_b, "B view");
        assert_eq!(slot_state(&ring, 1), STATE_LEASED);
        let guard_b = transport.take_retained(&idn_b).expect("B guard");
        assert_bytes_equal(&data_b, guard_b.as_slice(), "B guard");
        drop(guard_b);
        assert_slot_free(&ring, 1);
        let view_c = transport.take(id_c).expect("take C");
        assert_bytes_equal(&data_c, &view_c, "C view");
        assert_eq!(slot_state(&ring, 2), STATE_LEASED);
        let _ = id_b;
        assert_eq!(slot_state(&ring, 2), STATE_LEASED);
        // Release C by invalidating its retained lease.
        assert!(transport.invalidate(id_c));
        assert_slot_free(&ring, 2);
        drop(transport);
        assert_all_free(&ring);
        assert_eq!(Arc::strong_count(&ring), 1);
    }

    // Scenario C: two checked-out guards; a third SHM frame is materialized as
    // incoming without waiting on or evicting the guards.
    {
        let time = FakeTime::new();
        let ring = Arc::new(ShmRing::create("cand-busy-c", 73).expect("create ring"));
        let transport = CandidateTransport::with_clock(time.clock());
        let data_a = synthetic(256 * 256 * 4, 6);
        let data_b = synthetic(256 * 256 * 4, 7);
        let data_c = synthetic(256 * 256 * 4, 8);
        let (id_a, idn_a) = insert_shm(
            &transport,
            &ring,
            0,
            &data_a,
            frame_meta("a", 73, 1, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert A");
        let _ = transport.take(id_a).expect("take A");
        let guard_a = transport.take_retained(&idn_a).expect("guard A");
        let (id_b, idn_b) = insert_shm(
            &transport,
            &ring,
            1,
            &data_b,
            frame_meta("b", 73, 2, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert B");
        let _ = transport.take(id_b).expect("take B");
        let guard_b = transport.take_retained(&idn_b).expect("guard B");
        assert_eq!(slot_state(&ring, 0), STATE_LEASED);
        assert_eq!(slot_state(&ring, 1), STATE_LEASED);
        assert_eq!(slot_state(&ring, 2), STATE_FREE);
        let status = transport.status();
        assert_eq!(status.inflight_guards, 2);
        assert_eq!(status.held_shm_leases, 2);
        assert_invariants(&transport, &ring);

        let (id_c, idn_c) = insert_shm(
            &transport,
            &ring,
            2,
            &data_c,
            frame_meta("c", 73, 3, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert C pressure");
        assert_slot_free(&ring, 2);
        assert_eq!(slot_state(&ring, 0), STATE_LEASED);
        assert_eq!(slot_state(&ring, 1), STATE_LEASED);
        let status = transport.status();
        assert_eq!(status.materialized_incoming, 1);
        assert_eq!(status.held_shm_leases, 2);
        assert_eq!(status.inflight_guards, 2);
        assert_invariants(&transport, &ring);
        let view_c = transport.take(id_c).expect("take materialized C");
        assert_bytes_equal(&data_c, &view_c, "incoming materialized C");
        assert!(transport.take_retained(&idn_c).is_none());
        assert_bytes_equal(&data_a, guard_a.as_slice(), "guard A bytes intact");
        assert_bytes_equal(&data_b, guard_b.as_slice(), "guard B bytes intact");
        drop(guard_a);
        assert_slot_free(&ring, 0);
        assert_invariants(&transport, &ring);
        drop(guard_b);
        assert_slot_free(&ring, 1);
        assert_invariants(&transport, &ring);
        assert_eq!(Arc::strong_count(&ring), 1);
        drop(transport);
        assert_eq!(Arc::strong_count(&ring), 1);
    }

    // Scenario D: retained + pending + incoming -> retained is evicted first.
    {
        let time = FakeTime::new();
        let ring = Arc::new(ShmRing::create("cand-busy-d", 74).expect("create ring"));
        let transport = CandidateTransport::with_clock(time.clock());
        let data_a = synthetic(256 * 256 * 4, 9);
        let data_b = synthetic(256 * 256 * 4, 10);
        let data_c = synthetic(256 * 256 * 4, 11);
        let (id_a, idn_a) = insert_shm(
            &transport,
            &ring,
            0,
            &data_a,
            frame_meta("a", 74, 1, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert A");
        let _ = transport.take(id_a).expect("take A");
        let (id_b, _) = insert_shm(
            &transport,
            &ring,
            1,
            &data_b,
            frame_meta("b", 74, 2, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert B");
        let (id_c, _) = insert_shm(
            &transport,
            &ring,
            2,
            &data_c,
            frame_meta("c", 74, 3, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert C");
        assert_slot_free(&ring, 0);
        assert_eq!(slot_state(&ring, 1), STATE_LEASED);
        assert_eq!(slot_state(&ring, 2), STATE_LEASED);
        let status = transport.status();
        assert!(status.evicted_retained >= 1);
        assert_eq!(status.materialized_pending, 0);
        assert_eq!(status.materialized_incoming, 0);
        assert!(transport.take_retained(&idn_a).is_none());
        assert_eq!(transport.take(id_b), Some(data_b));
        // id_b take retains B while C is pending: still within 2 leases.
        assert_invariants(&transport, &ring);
        assert_eq!(transport.take(id_c), Some(data_c));
        assert_invariants(&transport, &ring);
        drop(transport);
        assert_all_free(&ring);
        assert_eq!(Arc::strong_count(&ring), 1);
    }
}

#[test]
fn ttl_pending_retained_and_passive_reap() {
    let data = synthetic(256 * 256 * 4, 12);
    // Pending SLOT_TTL = 30 s.
    {
        let time = FakeTime::new();
        let ring = Arc::new(ShmRing::create("cand-ttl-p", 81).expect("create ring"));
        let transport = CandidateTransport::with_clock(time.clock());
        let (id1, _) = insert_shm(
            &transport,
            &ring,
            0,
            &data,
            frame_meta("p1", 81, 1, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            false,
        )
        .expect("insert p1");
        time.advance(29_999);
        assert_eq!(slot_state(&ring, 0), STATE_LEASED);
        let view = transport.take(id1).expect("pending valid at TTL-1ms");
        assert_bytes_equal(&data, &view, "pending TTL-1ms");
        assert_slot_free(&ring, 0);

        let (id2, _) = insert_shm(
            &transport,
            &ring,
            0,
            &data,
            frame_meta("p2", 81, 2, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            false,
        )
        .expect("insert p2");
        time.advance(30_000);
        assert_eq!(slot_state(&ring, 0), STATE_LEASED);
        assert!(transport.take(id2).is_none());
        assert_slot_free(&ring, 0);
        assert_eq!(transport.status().expired_pending, 1);

        // Passive purge by insert.
        let (id3, _) = insert_shm(
            &transport,
            &ring,
            0,
            &data,
            frame_meta("p3", 81, 3, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            false,
        )
        .expect("insert p3");
        time.advance(30_000);
        let (id4, _) = insert_shm(
            &transport,
            &ring,
            1,
            &data,
            frame_meta("p4", 81, 4, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            false,
        )
        .expect("insert p4 triggers purge");
        assert_slot_free(&ring, 0);
        assert_eq!(slot_state(&ring, 1), STATE_LEASED);
        assert!(transport.identity_of(id3).is_none());
        assert!(transport.take(id3).is_none());
        assert_eq!(transport.status().expired_pending, 2);
        assert_eq!(transport.take(id4), Some(data.clone()));
        drop(transport);
        assert_all_free(&ring);
        assert_eq!(Arc::strong_count(&ring), 1);
    }

    // Retained RETAINED_TTL = 15 s.
    {
        let time = FakeTime::new();
        let ring = Arc::new(ShmRing::create("cand-ttl-r", 82).expect("create ring"));
        let transport = CandidateTransport::with_clock(time.clock());
        let (id_a, idn_a) = insert_shm(
            &transport,
            &ring,
            0,
            &data,
            frame_meta("a", 82, 1, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert retained A");
        let _ = transport.take(id_a).expect("take A");
        assert_eq!(slot_state(&ring, 0), STATE_LEASED);
        time.advance(14_999);
        let guard = transport
            .take_retained(&idn_a)
            .expect("retained valid at TTL-1ms");
        assert_eq!(slot_state(&ring, 0), STATE_LEASED);
        assert_bytes_equal(&data, guard.as_slice(), "retained TTL-1ms");
        drop(guard);
        assert_slot_free(&ring, 0);

        let (id_b, idn_b) = insert_shm(
            &transport,
            &ring,
            0,
            &data,
            frame_meta("b", 82, 2, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert retained B");
        let _ = transport.take(id_b).expect("take B");
        assert_eq!(slot_state(&ring, 0), STATE_LEASED);
        time.advance(15_000);
        assert_eq!(slot_state(&ring, 0), STATE_LEASED);
        assert!(transport.take_retained(&idn_b).is_none());
        assert_slot_free(&ring, 0);
        assert_eq!(transport.status().expired_retained, 1);

        // Passive purge by insert with no cache consumer call.
        let (id_c, idn_c) = insert_shm(
            &transport,
            &ring,
            0,
            &data,
            frame_meta("c", 82, 3, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert retained C");
        let _ = transport.take(id_c).expect("take C");
        assert_eq!(slot_state(&ring, 0), STATE_LEASED);
        let (id_d, _) = insert_shm(
            &transport,
            &ring,
            1,
            &data,
            frame_meta("d", 82, 4, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert pending D");
        time.advance(15_000);
        let (id_e, _) = insert_shm(
            &transport,
            &ring,
            2,
            &data,
            frame_meta("e", 82, 5, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert E triggers passive purge");
        assert_slot_free(&ring, 0);
        assert_eq!(slot_state(&ring, 1), STATE_LEASED);
        assert_eq!(slot_state(&ring, 2), STATE_LEASED);
        assert!(transport.identity_of(id_c).is_none());
        assert!(transport.take_retained(&idn_c).is_none());
        assert_eq!(transport.status().expired_retained, 2);
        let _ = id_d;
        assert_eq!(transport.take(id_d), Some(data.clone()));
        assert_eq!(transport.take(id_e), Some(data.clone()));
        drop(transport);
        assert_all_free(&ring);
        assert_eq!(Arc::strong_count(&ring), 1);
    }

    // Passive cleanup by `take` and explicit `purge_expired`.
    {
        let time = FakeTime::new();
        let ring = Arc::new(ShmRing::create("cand-ttl-clean", 83).expect("create ring"));
        let transport = CandidateTransport::with_clock(time.clock());
        let (id_a, idn_a) = insert_shm(
            &transport,
            &ring,
            0,
            &data,
            frame_meta("a", 83, 1, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert A");
        let _ = transport.take(id_a).expect("take A");
        time.advance(15_000);
        assert!(transport.take(999_999).is_none());
        assert_slot_free(&ring, 0);
        assert!(transport.take_retained(&idn_a).is_none());
        assert_eq!(transport.status().expired_retained, 1);

        let (id_b, idn_b) = insert_shm(
            &transport,
            &ring,
            0,
            &data,
            frame_meta("b", 83, 2, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert B");
        let _ = transport.take(id_b).expect("take B");
        time.advance(15_000);
        assert_eq!(transport.purge_expired(), 1);
        assert_slot_free(&ring, 0);
        assert!(transport.take_retained(&idn_b).is_none());
        drop(transport);
        assert_all_free(&ring);
        assert_eq!(Arc::strong_count(&ring), 1);
    }
}

#[test]
fn invalidate_id_epoch_generation_and_ring_restart() {
    let data = synthetic(256 * 256 * 4, 13);
    let time = FakeTime::new();

    // invalidate(id) for pending and retained entries.
    {
        let ring = Arc::new(ShmRing::create("cand-inv-id", 91).expect("create ring"));
        let transport = CandidateTransport::with_clock(time.clock());
        let (id_a, _) = insert_shm(
            &transport,
            &ring,
            0,
            &data,
            frame_meta("a", 91, 1, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert A");
        assert!(transport.invalidate(id_a));
        assert!(!transport.invalidate(id_a));
        assert_slot_free(&ring, 0);
        assert!(transport.take(id_a).is_none());

        let (id_b, idn_b) = insert_shm(
            &transport,
            &ring,
            0,
            &data,
            frame_meta("b", 91, 2, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert B");
        let _ = transport.take(id_b).expect("take B");
        assert_eq!(slot_state(&ring, 0), STATE_LEASED);
        assert!(transport.invalidate(id_b));
        assert_slot_free(&ring, 0);
        assert!(transport.take_retained(&idn_b).is_none());
        assert_eq!(Arc::strong_count(&ring), 1);
        drop(transport);
        assert_all_free(&ring);
    }

    // invalidate_epoch removes matching pending and retained frames only.
    {
        let ring = Arc::new(ShmRing::create("cand-inv-epoch", 92).expect("create ring"));
        let transport = CandidateTransport::with_clock(time.clock());
        let (id_a, idn_a) = insert_shm(
            &transport,
            &ring,
            0,
            &data,
            frame_meta("a", 92, 7, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert A epoch7");
        let _ = transport.take(id_a).expect("take A");
        let (id_b, _) = insert_shm(
            &transport,
            &ring,
            1,
            &data,
            frame_meta("b", 92, 8, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert B epoch8");
        assert_eq!(transport.invalidate_epoch(7), 1);
        assert_slot_free(&ring, 0);
        assert_eq!(slot_state(&ring, 1), STATE_LEASED);
        assert!(transport.take_retained(&idn_a).is_none());
        assert!(transport.identity_of(id_b).is_some());
        assert_eq!(transport.take(id_b), Some(data.clone()));
        assert_eq!(slot_state(&ring, 1), STATE_LEASED);
        assert_eq!(transport.invalidate_epoch(8), 1);
        assert_slot_free(&ring, 1);
        drop(transport);
        assert_all_free(&ring);
        assert_eq!(Arc::strong_count(&ring), 1);
    }

    // invalidate_generation removes an exact generation without advancing min.
    {
        let ring = Arc::new(ShmRing::create("cand-inv-gen", 93).expect("create ring"));
        let transport = CandidateTransport::with_clock(time.clock());
        let (id_a, idn_a) = insert_shm(
            &transport,
            &ring,
            0,
            &data,
            frame_meta("a", 93, 1, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert gen93");
        let _ = transport.take(id_a).expect("take gen93");
        assert_eq!(transport.invalidate_generation(93), 1);
        assert_slot_free(&ring, 0);
        assert!(transport.take_retained(&idn_a).is_none());
        let (id_b, idn_b) = insert_shm(
            &transport,
            &ring,
            0,
            &data,
            frame_meta("b", 93, 2, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("gen93 still accepted before advance");
        let _ = transport.take(id_b).expect("take B");
        assert!(transport.take_retained(&idn_b).is_some());
        drop(transport);
        assert_all_free(&ring);
        assert_eq!(Arc::strong_count(&ring), 1);
    }

    // Host restart: advance to generation+1 drops pending/retained old leases,
    // rejects old inserts and old reads, and a new ring works immediately.
    {
        let old_ring = Arc::new(ShmRing::create("cand-old-ring", 94).expect("create old ring"));
        let transport = CandidateTransport::with_clock(time.clock());
        let (id_a, idn_a) = insert_shm(
            &transport,
            &old_ring,
            0,
            &data,
            frame_meta("a", 94, 1, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert retained A");
        let _ = transport.take(id_a).expect("take A");
        let (id_b, _) = insert_shm(
            &transport,
            &old_ring,
            1,
            &data,
            frame_meta("b", 94, 2, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert pending B");
        let removed = transport.advance_ring_generation(95);
        assert_eq!(removed, 2);
        assert!(!transport.invalidate(id_b));
        assert_all_free(&old_ring);
        assert_eq!(Arc::strong_count(&old_ring), 1);
        assert!(transport.take(id_a).is_none());
        assert!(transport.take(id_b).is_none());
        assert!(transport.take_retained(&idn_a).is_none());

        // Old generation insert is rejected and its lease released.
        let result = insert_shm(
            &transport,
            &old_ring,
            0,
            &data,
            frame_meta(
                "stale",
                94,
                3,
                256,
                256,
                PixelFormat::Rgba8,
                ColorSpace::Srgb,
            ),
            true,
        );
        assert_eq!(result, Err(MetadataError::StaleGeneration));
        assert_slot_free(&old_ring, 0);

        // New ShmRing generation works and retains normally.
        let new_ring = Arc::new(ShmRing::create("cand-new-ring", 95).expect("create new ring"));
        let new_data = synthetic(256 * 256 * 4, 14);
        let (id_new, idn_new) = insert_shm(
            &transport,
            &new_ring,
            0,
            &new_data,
            frame_meta("new", 95, 4, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
            true,
        )
        .expect("insert new generation");
        let view_new = transport.take(id_new).expect("take new generation");
        assert_bytes_equal(&new_data, &view_new, "new generation view");
        assert_eq!(slot_state(&new_ring, 0), STATE_LEASED);
        let guard_new = transport
            .take_retained(&idn_new)
            .expect("new generation guard");
        assert_bytes_equal(&new_data, guard_new.as_slice(), "new generation slice");
        drop(guard_new);
        assert_slot_free(&new_ring, 0);
        assert_eq!(Arc::strong_count(&new_ring), 1);
        drop(transport);
        assert_all_free(&old_ring);
        assert_all_free(&new_ring);
        assert_eq!(Arc::strong_count(&old_ring), 1);
        assert_eq!(Arc::strong_count(&new_ring), 1);
    }
}

#[test]
fn drop_transport_releases_pending_and_retained_leases() {
    let time = FakeTime::new();
    let ring = Arc::new(ShmRing::create("cand-drop", 101).expect("create ring"));
    let data = synthetic(256 * 256 * 4, 15);
    let transport = CandidateTransport::with_clock(time.clock());
    let (id_a, _) = insert_shm(
        &transport,
        &ring,
        0,
        &data,
        frame_meta("a", 101, 1, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
        true,
    )
    .expect("insert A");
    let _ = transport.take(id_a).expect("take A");
    let _ = insert_shm(
        &transport,
        &ring,
        1,
        &data,
        frame_meta("b", 101, 2, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
        true,
    )
    .expect("insert B");
    assert_eq!(slot_state(&ring, 0), STATE_LEASED);
    assert_eq!(slot_state(&ring, 1), STATE_LEASED);
    assert_eq!(Arc::strong_count(&ring), 3);
    drop(transport);
    assert_all_free(&ring);
    assert_eq!(Arc::strong_count(&ring), 1);
    // Every slot can be immediately rewritten and read back.
    for slot in 0..SLOT_COUNT {
        let next = synthetic(256 * 256 * 4, 200 + slot as u64);
        ring.write_slot_for_test(slot, &next);
        let lease = ring.take_lease(slot, next.len()).expect("re-lease slot");
        assert_bytes_equal(&next, lease.as_slice(), "reused slot readback");
        drop(lease);
        assert_slot_free(&ring, slot);
    }
    assert_eq!(Arc::strong_count(&ring), 1);

    // Guard outliving transport still releases on guard Drop.
    let transport2 = CandidateTransport::with_clock(time.clock());
    let (id_g, idn_g) = insert_shm(
        &transport2,
        &ring,
        0,
        &data,
        frame_meta("g", 101, 3, 256, 256, PixelFormat::Rgba8, ColorSpace::Srgb),
        true,
    )
    .expect("insert G");
    let _ = transport2.take(id_g).expect("take G");
    let guard = transport2.take_retained(&idn_g).expect("guard G");
    assert_eq!(slot_state(&ring, 0), STATE_LEASED);
    drop(transport2);
    assert_eq!(
        slot_state(&ring, 0),
        STATE_LEASED,
        "guard keeps slot until dropped"
    );
    assert_bytes_equal(&data, guard.as_slice(), "guard outlives transport");
    drop(guard);
    assert_slot_free(&ring, 0);
    assert_eq!(Arc::strong_count(&ring), 1);
}

#[test]
fn high_frequency_interleaved_sequence_and_cleanup() {
    let time = FakeTime::new();
    let ring = Arc::new(ShmRing::create("cand-stress", 111).expect("create ring"));
    let transport = CandidateTransport::with_clock(time.clock());
    let len = 256 * 256 * 4;
    let mut last_full: Option<(u64, StrongIdentity, Vec<u8>, Vec<u8>)> = None;

    for iteration in 0..120u64 {
        let truth = synthetic(len, 1000 + iteration);
        let meta = frame_meta(
            &format!("key-{}", iteration),
            111,
            iteration + 1,
            256,
            256,
            PixelFormat::Rgba8,
            ColorSpace::Srgb,
        );
        match iteration % 6 {
            0 => {
                let slot = free_slot(&ring).expect("at least one free slot");
                let (id, identity) =
                    insert_shm(&transport, &ring, slot, &truth, meta, false).expect("live insert");
                let view = transport.take(id).expect("live take");
                assert_bytes_equal(&truth, &view, "live stress");
                assert_slot_free(&ring, slot);
                assert!(transport.take_retained(&identity).is_none());
            }
            1 => {
                let slot = free_slot(&ring).expect("free slot for full");
                let (id, identity) =
                    insert_shm(&transport, &ring, slot, &truth, meta, true).expect("full insert");
                let view = transport.take(id).expect("full take");
                assert_bytes_equal(&truth, &view, "full stress");
                assert_eq!(slot_state(&ring, slot), STATE_LEASED);
                let guard = transport.take_retained(&identity).expect("full guard");
                assert_eq!(slot_state(&ring, slot), STATE_LEASED);
                assert_bytes_equal(&truth, guard.as_slice(), "full guard stress");
                assert_ne!(guard.as_slice().as_ptr(), view.as_ptr());
                drop(guard);
                assert_slot_free(&ring, slot);
            }
            2 => {
                // Abandoned pending SHM frame, reaped by TTL before late take.
                let slot = free_slot(&ring).expect("free slot for abandoned");
                let (id, identity) =
                    insert_shm(&transport, &ring, slot, &truth, meta, true).expect("abandoned");
                time.advance(30_000);
                assert!(transport.take(id).is_none());
                assert_slot_free(&ring, slot);
                assert!(transport.take_retained(&identity).is_none());
            }
            3 => {
                // Retained frame evicted by pending pressure; old view stays valid.
                let slot_a = free_slot(&ring).expect("slot A");
                let (id_a, idn_a) =
                    insert_shm(&transport, &ring, slot_a, &truth, meta.clone(), true)
                        .expect("insert retained");
                let view_a = transport.take(id_a).expect("take retained");
                assert_eq!(slot_state(&ring, slot_a), STATE_LEASED);
                let slot_b = free_slot(&ring).expect("slot B");
                let data_b = synthetic(len, 5000 + iteration);
                let meta_b = frame_meta(
                    &format!("kb-{}", iteration),
                    111,
                    iteration + 1,
                    256,
                    256,
                    PixelFormat::Rgba8,
                    ColorSpace::Srgb,
                );
                let (id_b, _) = insert_shm(&transport, &ring, slot_b, &data_b, meta_b, true)
                    .expect("insert pending B");
                let slot_c = free_slot(&ring).expect("slot C");
                let data_c = synthetic(len, 9000 + iteration);
                let meta_c = frame_meta(
                    &format!("kc-{}", iteration),
                    111,
                    iteration + 1,
                    256,
                    256,
                    PixelFormat::Rgba8,
                    ColorSpace::Srgb,
                );
                let (id_c, _) = insert_shm(&transport, &ring, slot_c, &data_c, meta_c, true)
                    .expect("insert pressure C");
                assert_slot_free(&ring, slot_a);
                assert!(transport.take_retained(&idn_a).is_none());
                assert_bytes_equal(&truth, &view_a, "old view after pressure");
                let _ = transport.take(id_b);
                let _ = transport.take(id_c);
                assert_invariants(&transport, &ring);
            }
            4 => {
                // Same slot A -> B reuse and late old-identity read.
                let slot = free_slot(&ring).expect("slot reuse");
                let (id_a, idn_a) = insert_shm(&transport, &ring, slot, &truth, meta.clone(), true)
                    .expect("insert A");
                let view_a = transport.take(id_a).expect("take A");
                let guard_a = transport.take_retained(&idn_a).expect("guard A");
                assert_bytes_equal(&truth, guard_a.as_slice(), "A slice");
                drop(guard_a);
                assert_slot_free(&ring, slot);
                let data_b = synthetic(len, 7000 + iteration);
                let meta_b = frame_meta(
                    &format!("reuse-{}", iteration),
                    111,
                    iteration + 50,
                    256,
                    256,
                    PixelFormat::Rgba8,
                    ColorSpace::Srgb,
                );
                let (id_b, idn_b) = insert_shm(&transport, &ring, slot, &data_b, meta_b, true)
                    .expect("insert B same slot");
                let view_b = transport.take(id_b).expect("take B");
                assert_bytes_equal(&data_b, &view_b, "B view");
                assert!(transport.take_retained(&idn_a).is_none());
                let mut wrong = idn_b.clone();
                wrong.frame_key = FrameKey::from("wrong-reuse-key");
                assert!(transport.take_retained(&wrong).is_none());
                let guard_b = transport.take_retained(&idn_b).expect("guard B");
                assert_bytes_equal(&data_b, guard_b.as_slice(), "B slice");
                assert_bytes_equal(&truth, &view_a, "old A view after reuse");
                drop(guard_b);
                assert_slot_free(&ring, slot);
                last_full = Some((id_b, idn_b, data_b, view_b));
            }
            _ => {
                // Epoch invalidation between take and cache read.
                let slot = free_slot(&ring).expect("slot invalidate");
                let (id, identity) =
                    insert_shm(&transport, &ring, slot, &truth, meta.clone(), true)
                        .expect("insert invalidate");
                let view = transport.take(id).expect("take invalidate");
                assert_eq!(slot_state(&ring, slot), STATE_LEASED);
                assert_eq!(transport.invalidate_epoch(iteration + 1), 1);
                assert_slot_free(&ring, slot);
                assert!(transport.take_retained(&identity).is_none());
                assert_bytes_equal(&truth, &view, "invalidated view still valid");
            }
        }
        if iteration % 17 == 0 {
            time.advance(1);
        }
        assert_invariants(&transport, &ring);
    }
    if let Some((_id, _identity, data, view)) = last_full {
        assert_bytes_equal(&data, &view, "last full view");
    }
    drop(transport);
    assert_all_free(&ring);
    assert_eq!(Arc::strong_count(&ring), 1);
    // Reuse all slots after stress.
    for slot in 0..SLOT_COUNT {
        let next = synthetic(len, 3000 + slot as u64);
        ring.write_slot_for_test(slot, &next);
        let lease = ring
            .take_lease(slot, next.len())
            .expect("lease after stress");
        assert_bytes_equal(&next, lease.as_slice(), "slot readback after stress");
        drop(lease);
        assert_slot_free(&ring, slot);
    }
    assert_eq!(Arc::strong_count(&ring), 1);
}

#[test]
fn concurrent_take_and_guard_drop_are_safe() {
    let time = FakeTime::new();
    let ring = Arc::new(ShmRing::create("cand-conc", 121).expect("create ring"));
    let transport = Arc::new(CandidateTransport::with_clock(time.clock()));
    let truth = synthetic(256 * 256 * 4, 16);
    let meta = frame_meta(
        "conc",
        121,
        1,
        256,
        256,
        PixelFormat::Rgba8,
        ColorSpace::Srgb,
    );
    ring.write_slot_for_test(0, &truth);
    let lease = ring.take_lease(0, truth.len()).expect("lease");
    let id = transport
        .insert_identified(FramePayload::Shm(lease), meta.clone(), true)
        .expect("insert");
    let identity = StrongIdentity::from_meta(id, meta, Some(0), truth.len());

    let barrier = Arc::new(Barrier::new(3));
    let mut handles = Vec::new();
    for _ in 0..2 {
        let t = Arc::clone(&transport);
        let b = Arc::clone(&barrier);
        handles.push(std::thread::spawn(move || {
            b.wait();
            t.take(id)
        }));
    }
    barrier.wait();
    let mut winners = 0;
    for handle in handles {
        if let Some(bytes) = handle.join().expect("take thread") {
            winners += 1;
            assert_bytes_equal(&truth, &bytes, "concurrent take winner");
        }
    }
    assert_eq!(winners, 1, "exactly one take may win");
    assert_eq!(slot_state(&ring, 0), STATE_LEASED);
    let guard = transport
        .take_retained(&identity)
        .expect("retained after race");
    assert_bytes_equal(&truth, guard.as_slice(), "guard after race");

    // Hold a guard while other threads mutate the transport / drop the guard.
    let barrier2 = Arc::new(Barrier::new(2));
    let b2 = Arc::clone(&barrier2);
    let (drop_tx, drop_rx) = std::sync::mpsc::channel::<()>();
    let holder = std::thread::spawn(move || {
        b2.wait();
        let _ = drop_rx.recv();
        assert_bytes_equal(&truth, guard.as_slice(), "held guard bytes");
        drop(guard);
    });
    barrier2.wait();
    let meta_owned = frame_meta("owned", 0, 2, 1, 1, PixelFormat::Rgba8, ColorSpace::Srgb);
    let mut write_handles = Vec::new();
    for thread in 0..4u8 {
        let t = Arc::clone(&transport);
        let m = meta_owned.clone();
        write_handles.push(std::thread::spawn(move || {
            for round in 0..100u8 {
                let payload = vec![thread, round, 0xAA, 0x55];
                let id = t
                    .insert_identified(FramePayload::Owned(payload.clone()), m.clone(), false)
                    .expect("owned insert");
                let got = t.take(id).expect("owned take");
                assert_eq!(got, payload);
                let _ = t.status();
            }
        }));
    }
    for handle in write_handles {
        handle.join().expect("writer thread");
    }
    drop_tx.send(()).expect("release guard");
    holder.join().expect("guard holder thread");
    assert_slot_free(&ring, 0);
    let status = transport.status();
    assert_eq!(status.inflight_guards, 0);
    assert_eq!(status.held_shm_leases, 0);
    assert_eq!(status.pending_entries, 0);
    assert_eq!(status.retain_clones, 0);
    assert_eq!(status.retain_clone_bytes, 0);
    assert_eq!(Arc::strong_count(&ring), 1);
    drop(transport);
    assert_all_free(&ring);
    assert_eq!(Arc::strong_count(&ring), 1);
}

#[test]
fn invalidate_during_take_copy_never_resurrects() {
    let time = FakeTime::new();
    let ring = Arc::new(ShmRing::create("cand-nores", 131).expect("create ring"));
    let transport = Arc::new(CandidateTransport::with_clock(time.clock()));
    let truth = synthetic(256 * 256 * 4, 71);
    let meta = frame_meta(
        "nores",
        131,
        1,
        256,
        256,
        PixelFormat::Rgba8,
        ColorSpace::Srgb,
    );
    let (id, identity) = insert_shm(&transport, &ring, 0, &truth, meta, true).expect("insert");

    let (entered_tx, entered_rx) = std::sync::mpsc::channel::<()>();
    let (release_tx, release_rx) = std::sync::mpsc::channel::<()>();
    let release_rx = std::sync::Mutex::new(release_rx);
    let hook: Arc<dyn Fn() + Send + Sync> = Arc::new(move || {
        let _ = entered_tx.send(());
        let _ = release_rx
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .recv();
    });
    transport.set_take_copy_hook(Some(hook));

    let t = Arc::clone(&transport);
    let join = std::thread::spawn(move || t.take(id));
    entered_rx
        .recv_timeout(Duration::from_secs(5))
        .expect("take copy hook reached");
    let status = transport.status();
    assert_eq!(status.retained_entries, 1);
    assert_eq!(status.retained_active_entries, 0);
    assert_eq!(slot_state(&ring, 0), STATE_LEASED);
    // Invalidate while `take` is copying outside the state lock. The entry is
    // removed; the in-flight local lease must release on completion and must
    // never be re-activated into the one-shot cache.
    assert!(transport.invalidate(id));
    assert_eq!(slot_state(&ring, 0), STATE_LEASED);
    release_tx.send(()).expect("release take copy hook");
    let view = join.join().expect("take thread").expect("webview vec");
    assert_bytes_equal(&truth, &view, "in-flight take bytes");
    assert_slot_free(&ring, 0);
    assert!(transport.take_retained(&identity).is_none());
    let status = transport.status();
    assert_eq!(status.retained_entries, 0);
    assert_eq!(status.retained_active_entries, 0);
    assert_eq!(status.held_shm_leases, 0);
    assert_eq!(status.inflight_guards, 0);
    assert_eq!(status.retain_clones, 0);
    assert_eq!(status.retain_clone_bytes, 0);
    assert_invariants(&transport, &ring);
    drop(transport);
    assert_all_free(&ring);
    assert_eq!(Arc::strong_count(&ring), 1);
}

#[test]
fn materialized_pending_identity_slot_becomes_none() {
    let time = FakeTime::new();
    let ring = Arc::new(ShmRing::create("cand-mat-id", 141).expect("create ring"));
    let transport = CandidateTransport::with_clock(time.clock());
    let data = synthetic(4, 1);
    let meta_a = frame_meta("na", 141, 1, 1, 1, PixelFormat::Rgba8, ColorSpace::Srgb);
    let (id_a, identity_a) =
        insert_shm(&transport, &ring, 0, &data, meta_a, true).expect("insert A");
    let meta_b = frame_meta("nb", 141, 2, 1, 1, PixelFormat::Rgba8, ColorSpace::Srgb);
    let (id_b, identity_b) =
        insert_shm(&transport, &ring, 1, &data, meta_b, true).expect("insert B");
    let meta_c = frame_meta("nc", 141, 3, 1, 1, PixelFormat::Rgba8, ColorSpace::Srgb);
    let (id_c, identity_c) =
        insert_shm(&transport, &ring, 2, &data, meta_c, true).expect("insert C");
    assert_slot_free(&ring, 0);
    assert_eq!(slot_state(&ring, 1), STATE_LEASED);
    assert_eq!(slot_state(&ring, 2), STATE_LEASED);

    let materialized = transport.identity_of(id_a).expect("identity retained");
    let mut expected = identity_a.clone();
    expected.slot = None;
    assert_eq!(materialized, expected);
    assert_eq!(materialized.slot, None);
    assert_eq!(transport.identity_of(id_b), Some(identity_b));
    assert_eq!(transport.identity_of(id_c), Some(identity_c));
    assert!(transport.take_retained(&identity_a).is_none());
    assert_eq!(transport.take(id_a), Some(data));
    let status = transport.status();
    assert_eq!(status.materialized_pending, 1);
    assert_eq!(status.held_shm_leases, 2);
    assert_invariants(&transport, &ring);
    drop(transport);
    assert_all_free(&ring);
    assert_eq!(Arc::strong_count(&ring), 1);
}

#[test]
fn frame_key_bounds_and_metadata_validation() {
    assert_eq!(MAX_FRAME_KEY_BYTES, 256);
    let empty = FrameKey::new(Vec::<u8>::new());
    assert_eq!(empty.len(), 0);
    assert!(empty.is_empty());
    assert_eq!(empty.validate(), Err(MetadataError::EmptyFrameKey));
    assert_eq!(
        FrameKey::try_new(Vec::<u8>::new()),
        Err(MetadataError::EmptyFrameKey)
    );
    let key1 = FrameKey::new(vec![0xAB]);
    assert_eq!(key1.validate(), Ok(()));
    let key256 = FrameKey::from(vec![7u8; 256]);
    assert_eq!(key256.validate(), Ok(()));
    let key257 = FrameKey::from(vec![8u8; 257]);
    assert_eq!(key257.validate(), Err(MetadataError::FrameKeyTooLarge));
    let huge = FrameKey::from(vec![9u8; 1024 * 1024]);
    assert_eq!(huge.len(), 1024 * 1024);
    assert_eq!(huge.validate(), Err(MetadataError::FrameKeyTooLarge));

    let mut big_cap = Vec::with_capacity(1024 * 1024);
    big_cap.extend_from_slice(b"key!");
    let short = FrameKey::new(big_cap);
    assert_eq!(short.as_bytes(), b"key!");
    assert_eq!(short.validate(), Ok(()));
    assert_eq!(short.clone().as_bytes(), b"key!");

    let make_meta = |frame_key: FrameKey| FrameMeta {
        frame_key,
        ring_generation: 1,
        epoch: 1,
        width: 1,
        height: 1,
        format: PixelFormat::Rgba8,
        color_space: ColorSpace::Srgb,
    };
    assert_eq!(
        make_meta(empty.clone()).validate(4),
        Err(MetadataError::EmptyFrameKey)
    );
    assert_eq!(
        make_meta(FrameKey::from(vec![1u8; 257])).validate(4),
        Err(MetadataError::FrameKeyTooLarge)
    );
    assert_eq!(
        make_meta(FrameKey::from(vec![1u8; 1024 * 1024])).validate(4),
        Err(MetadataError::FrameKeyTooLarge)
    );
    assert_eq!(make_meta(key1.clone()).validate(4), Ok(()));
    assert_eq!(make_meta(key256.clone()).validate(4), Ok(()));

    let make_identity = |frame_key: FrameKey| StrongIdentity {
        frame_id: 1,
        frame_key,
        ring_generation: 1,
        epoch: 1,
        slot: None,
        width: 1,
        height: 1,
        format: PixelFormat::Rgba8,
        color_space: ColorSpace::Srgb,
        byte_len: 4,
    };
    assert_eq!(
        make_identity(empty.clone()).validate_metadata(),
        Err(MetadataError::EmptyFrameKey)
    );
    assert_eq!(
        make_identity(FrameKey::from(vec![3u8; 257])).validate_metadata(),
        Err(MetadataError::FrameKeyTooLarge)
    );
    assert_eq!(make_identity(key1.clone()).validate_metadata(), Ok(()));
    assert_eq!(make_identity(key256.clone()).validate_metadata(), Ok(()));

    let time = FakeTime::new();
    let ring = Arc::new(ShmRing::create("cand-key", 142).expect("create ring"));
    let transport = CandidateTransport::with_clock(time.clock());
    let data = synthetic(4, 2);
    assert_eq!(
        insert_shm(&transport, &ring, 0, &data, make_meta(empty.clone()), true),
        Err(MetadataError::EmptyFrameKey)
    );
    assert_slot_free(&ring, 0);
    assert_eq!(
        insert_shm(
            &transport,
            &ring,
            0,
            &data,
            make_meta(FrameKey::from(vec![5u8; 1024 * 1024])),
            true
        ),
        Err(MetadataError::FrameKeyTooLarge)
    );
    assert_slot_free(&ring, 0);

    let (id1, idn1) = insert_shm(&transport, &ring, 0, &data, make_meta(key1), true)
        .expect("1-byte key accepted");
    assert_eq!(transport.identity_of(id1), Some(idn1));
    assert_eq!(transport.take(id1), Some(data.clone()));
    let (id256, idn256) =
        insert_shm(&transport, &ring, 0, &data, make_meta(key256), true)
            .expect("256-byte key accepted");
    assert_eq!(transport.identity_of(id256), Some(idn256));
    assert_eq!(transport.take(id256), Some(data.clone()));
    let (id_short, _) = insert_shm(&transport, &ring, 0, &data, make_meta(short), true)
        .expect("normalized short key accepted");
    assert_eq!(transport.take(id_short), Some(data.clone()));
    assert_slot_free(&ring, 0);

    let big_data = synthetic(256 * 256 * 4, 3);
    let (id_r, idn_r) = insert_shm(
        &transport,
        &ring,
        0,
        &big_data,
        frame_meta(
            "retain-valid",
            142,
            5,
            256,
            256,
            PixelFormat::Rgba8,
            ColorSpace::Srgb,
        ),
        true,
    )
    .expect("insert retainable");
    let _ = transport.take(id_r).expect("take retainable");
    assert_eq!(slot_state(&ring, 0), STATE_LEASED);
    let mut wrong_empty = idn_r.clone();
    wrong_empty.frame_key = empty;
    assert!(transport.take_retained(&wrong_empty).is_none());
    let mut wrong_long = idn_r.clone();
    wrong_long.frame_key = FrameKey::from(vec![0u8; 257]);
    assert!(transport.take_retained(&wrong_long).is_none());
    assert_eq!(slot_state(&ring, 0), STATE_LEASED);
    assert_eq!(transport.status().retained_entries, 1);
    let guard = transport.take_retained(&idn_r).expect("valid key guard");
    assert_bytes_equal(&big_data, guard.as_slice(), "valid key slice");
    drop(guard);
    assert_slot_free(&ring, 0);
    assert_invariants(&transport, &ring);
    drop(transport);
    assert_all_free(&ring);
    assert_eq!(Arc::strong_count(&ring), 1);
}

#[test]
fn advance_epoch_monotonic_and_generation_resets_epoch() {
    let time = FakeTime::new();
    let data = synthetic(256 * 256 * 4, 20);

    // Exact invalidate_epoch keeps exact deletion semantics: same epoch may
    // still be inserted until a monotonic floor is explicitly advanced.
    {
        let ring = Arc::new(ShmRing::create("cand-epoch-exact", 151).expect("create ring"));
        let transport = CandidateTransport::with_clock(time.clock());
        let meta = frame_meta(
            "exact",
            151,
            12,
            256,
            256,
            PixelFormat::Rgba8,
            ColorSpace::Srgb,
        );
        let (id, idn) = insert_shm(&transport, &ring, 0, &data, meta, true).expect("insert");
        let _ = transport.take(id).expect("take");
        assert_eq!(transport.invalidate_epoch(12), 1);
        assert_slot_free(&ring, 0);
        assert!(transport.take_retained(&idn).is_none());
        let (id2, idn2) = insert_shm(
            &transport,
            &ring,
            0,
            &data,
            frame_meta(
                "exact2",
                151,
                12,
                256,
                256,
                PixelFormat::Rgba8,
                ColorSpace::Srgb,
            ),
            true,
        )
        .expect("same epoch allowed after exact invalidation");
        let _ = transport.take(id2).expect("take exact2");
        let guard = transport.take_retained(&idn2).expect("exact2 guard");
        assert_bytes_equal(&data, guard.as_slice(), "exact2 bytes");
        drop(guard);
        assert_slot_free(&ring, 0);
        drop(transport);
        assert_all_free(&ring);
        assert_eq!(Arc::strong_count(&ring), 1);
    }

    // advance_epoch is monotonic, evicts older epochs, rejects late inserts,
    // and a ring generation advance resets the epoch floor for the new ring.
    {
        let old_ring = Arc::new(ShmRing::create("cand-epoch-old", 152).expect("create ring"));
        let transport = CandidateTransport::with_clock(time.clock());
        let meta_old = |key: &str, epoch: u64| {
            frame_meta(
                key,
                152,
                epoch,
                256,
                256,
                PixelFormat::Rgba8,
                ColorSpace::Srgb,
            )
        };

        let (id_a, idn_a) =
            insert_shm(&transport, &old_ring, 0, &data, meta_old("a", 11), true)
                .expect("insert epoch11");
        let _ = transport.take(id_a).expect("take A");
        let (id_b, idn_b) =
            insert_shm(&transport, &old_ring, 1, &data, meta_old("b", 12), true)
                .expect("insert epoch12");
        assert_eq!(slot_state(&old_ring, 0), STATE_LEASED);
        assert_eq!(slot_state(&old_ring, 1), STATE_LEASED);
        assert_eq!(transport.advance_epoch(12), 1);
        assert_slot_free(&old_ring, 0);
        assert_eq!(slot_state(&old_ring, 1), STATE_LEASED);
        assert!(transport.take_retained(&idn_a).is_none());
        assert_eq!(transport.identity_of(id_b), Some(idn_b));
        let status = transport.status();
        assert_eq!(status.min_epoch, 12);
        assert_eq!(status.min_ring_generation, 0);
        assert_eq!(status.held_shm_leases, 1);
        assert_invariants(&transport, &old_ring);

        assert_eq!(
            insert_shm(&transport, &old_ring, 0, &data, meta_old("late11", 11), true),
            Err(MetadataError::StaleEpoch)
        );
        assert_slot_free(&old_ring, 0);
        let (id_c, idn_c) =
            insert_shm(&transport, &old_ring, 0, &data, meta_old("c", 12), true)
                .expect("epoch floor accepted");
        let _ = transport.take(id_c).expect("take C");
        assert_eq!(slot_state(&old_ring, 0), STATE_LEASED);
        assert_eq!(transport.advance_epoch(11), 0);
        assert_eq!(transport.status().min_epoch, 12);

        assert_eq!(transport.advance_epoch(13), 2);
        assert_slot_free(&old_ring, 0);
        assert_slot_free(&old_ring, 1);
        assert!(transport.take_retained(&idn_c).is_none());
        assert!(transport.identity_of(id_b).is_none());
        assert_eq!(transport.status().min_epoch, 13);
        assert_eq!(
            insert_shm(&transport, &old_ring, 0, &data, meta_old("late12", 12), true),
            Err(MetadataError::StaleEpoch)
        );
        assert_slot_free(&old_ring, 0);

        let (_id_old13, _) =
            insert_shm(&transport, &old_ring, 0, &data, meta_old("old13", 13), true)
                .expect("epoch13 accepted before ring restart");
        assert_eq!(slot_state(&old_ring, 0), STATE_LEASED);
        assert_eq!(transport.advance_ring_generation(153), 1);
        assert_all_free(&old_ring);
        assert_eq!(Arc::strong_count(&old_ring), 1);
        let status = transport.status();
        assert_eq!(status.min_ring_generation, 153);
        assert_eq!(status.min_epoch, 0);
        assert_eq!(status.held_shm_leases, 0);
        assert_eq!(
            insert_shm(&transport, &old_ring, 0, &data, meta_old("old15", 15), true),
            Err(MetadataError::StaleGeneration)
        );
        assert_slot_free(&old_ring, 0);

        let new_ring = Arc::new(ShmRing::create("cand-epoch-new", 153).expect("create ring"));
        let meta_new = frame_meta(
            "new",
            153,
            1,
            256,
            256,
            PixelFormat::Rgba8,
            ColorSpace::Srgb,
        );
        let (id_new, idn_new) = insert_shm(&transport, &new_ring, 0, &data, meta_new, true)
            .expect("epoch reset allowed after generation advance");
        let view = transport.take(id_new).expect("take new");
        assert_bytes_equal(&data, &view, "new generation view");
        let guard = transport.take_retained(&idn_new).expect("new guard");
        assert_bytes_equal(&data, guard.as_slice(), "new generation guard");
        drop(guard);
        assert_slot_free(&new_ring, 0);
        drop(transport);
        assert_all_free(&old_ring);
        assert_all_free(&new_ring);
        assert_eq!(Arc::strong_count(&old_ring), 1);
        assert_eq!(Arc::strong_count(&new_ring), 1);
    }
}

#[test]
fn try_insert_identified_returns_original_payload_on_failure() {
    let transport = CandidateTransport::new();
    let truth = synthetic(64, 30);
    let expected = truth.clone();
    let ptr = truth.as_ptr();
    let bad_meta = frame_meta("", 0, 1, 4, 4, PixelFormat::Rgba8, ColorSpace::Srgb);
    let result = transport.try_insert_identified(FramePayload::Owned(truth), bad_meta, true);
    match result {
        Err((MetadataError::EmptyFrameKey, FramePayload::Owned(returned))) => {
            assert_eq!(returned.as_ptr(), ptr);
            assert_bytes_equal(&expected, &returned, "returned owned payload");
        }
        other => panic!("unexpected result: {:?}", other),
    }
    let ok_meta = frame_meta("ok", 0, 1, 1, 1, PixelFormat::Rgba8, ColorSpace::Srgb);
    let id = transport
        .try_insert_identified(
            FramePayload::Owned(vec![0x11, 0x22, 0x33, 0x44]),
            ok_meta,
            false,
        )
        .expect("valid try insert");
    assert_eq!(transport.take(id), Some(vec![0x11, 0x22, 0x33, 0x44]));

    let time = FakeTime::new();
    let ring = Arc::new(ShmRing::create("cand-try", 161).expect("create ring"));
    let shm_transport = CandidateTransport::with_clock(time.clock());
    let data = synthetic(256 * 256 * 4, 31);
    ring.write_slot_for_test(0, &data);
    let lease = ring.take_lease(0, data.len()).expect("lease");
    let mismatch_meta = frame_meta(
        "try",
        161,
        1,
        256,
        255,
        PixelFormat::Rgba8,
        ColorSpace::Srgb,
    );
    let result =
        shm_transport.try_insert_identified(FramePayload::Shm(lease), mismatch_meta, true);
    match result {
        Err((MetadataError::ByteLengthMismatch, FramePayload::Shm(returned))) => {
            assert_eq!(returned.slot(), 0);
            assert_eq!(returned.len(), data.len());
            assert_bytes_equal(&data, returned.as_slice(), "returned shm payload");
            assert_eq!(slot_state(&ring, 0), STATE_LEASED);
            let valid_meta = frame_meta(
                "try",
                161,
                1,
                256,
                256,
                PixelFormat::Rgba8,
                ColorSpace::Srgb,
            );
            let id = shm_transport
                .try_insert_identified(FramePayload::Shm(returned), valid_meta.clone(), true)
                .expect("retry with restored shm payload");
            let identity = StrongIdentity::from_meta(id, valid_meta, Some(0), data.len());
            let view = shm_transport.take(id).expect("take restored");
            assert_bytes_equal(&data, &view, "restored webview");
            let guard = shm_transport
                .take_retained(&identity)
                .expect("retry retained");
            assert_bytes_equal(&data, guard.as_slice(), "retried retained slice");
            drop(guard);
            assert_slot_free(&ring, 0);
        }
        other => panic!("unexpected result: {:?}", other),
    }

    assert_eq!(shm_transport.advance_epoch(5), 0);
    ring.write_slot_for_test(0, &data);
    let lease = ring.take_lease(0, data.len()).expect("lease stale");
    let stale_meta = frame_meta(
        "stale-try",
        161,
        4,
        256,
        256,
        PixelFormat::Rgba8,
        ColorSpace::Srgb,
    );
    match shm_transport.try_insert_identified(FramePayload::Shm(lease), stale_meta, false) {
        Err((MetadataError::StaleEpoch, FramePayload::Shm(returned))) => {
            assert_eq!(slot_state(&ring, 0), STATE_LEASED);
            assert_bytes_equal(&data, returned.as_slice(), "returned stale payload");
            drop(returned);
            assert_slot_free(&ring, 0);
        }
        other => panic!("unexpected result: {:?}", other),
    }
    assert_eq!(shm_transport.status().rejected_inserts, 2);
    assert_invariants(&shm_transport, &ring);
    drop(shm_transport);
    assert_all_free(&ring);
    assert_eq!(Arc::strong_count(&ring), 1);
}

#[allow(dead_code)]
fn _type_checks() {
    fn assert_send_sync<T: Send + Sync>() {}
    fn assert_send<T: Send>() {}
    assert_send_sync::<CandidateTransport>();
    assert_send_sync::<RetainedFrame>();
    assert_send::<RetainedFrame>();
    let _ = Duration::from_secs(0);
    let _ = Instant::now();
}
