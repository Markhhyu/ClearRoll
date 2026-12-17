//! Candidate frame transport prototype under `scripts/frame-study`.
//!
//! It reuses the real `crate::shm_ring` and `crate::frame_transport` types
//! unmodified. Large cacheable SHM frames return an independent WebView
//! `Vec<u8>` (one SHM -> Vec copy) while keeping a bounded one-shot lease on
//! the SHM slot as the cache reference. There is no retain-time `Vec::clone`
//! and no second full-frame allocation. Owned payloads and frames without a
//! strong identity may still be served to the WebView, but they are never
//! retained; the caller falls back to the WebView-side cache write.
//!
//! Only `std` and `crate::{shm_ring, frame_transport}` are used. All code is
//! safe Rust.

use std::collections::HashMap;
use std::fmt;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use crate::frame_transport::FramePayload;
use crate::shm_ring::{ShmLease, SLOT_BYTES, SLOT_COUNT};

pub const PROTOCOL_THRESHOLD_BYTES: usize = 256 * 1024;
pub const MAX_IMAGE_BYTES: usize = 64 * 1024 * 1024;
pub const MAX_SLOTS: usize = 24;
pub const MAX_TOTAL_BYTES: usize = 512 * 1024 * 1024;
pub const SLOT_TTL: Duration = Duration::from_secs(30);
pub const RETAINED_TTL: Duration = Duration::from_secs(15);
pub const MAX_RETAINED_LEASES: usize = 1;
pub const MAX_TOTAL_SHM_LEASES: usize = SLOT_COUNT.saturating_sub(1);
pub const MAX_DIMENSION: u32 = 16384;
pub const MAX_FRAME_KEY_BYTES: usize = 256;

/// Injectable monotonic clock for deterministic TTL tests.
pub type Clock = Arc<dyn Fn() -> Instant + Send + Sync>;

/// Bounds used by the candidate. Defaults match the frozen gate constants.
#[derive(Clone, Debug)]
pub struct Limits {
    pub max_slots: usize,
    pub max_total_bytes: usize,
    pub slot_ttl: Duration,
    pub retained_ttl: Duration,
    pub max_retained_leases: usize,
    pub max_total_shm_leases: usize,
    pub threshold_bytes: usize,
    pub max_image_bytes: usize,
}

impl Limits {
    pub fn baseline() -> Self {
        Self {
            max_slots: MAX_SLOTS,
            max_total_bytes: MAX_TOTAL_BYTES,
            slot_ttl: SLOT_TTL,
            retained_ttl: RETAINED_TTL,
            max_retained_leases: MAX_RETAINED_LEASES,
            max_total_shm_leases: MAX_TOTAL_SHM_LEASES,
            threshold_bytes: PROTOCOL_THRESHOLD_BYTES,
            max_image_bytes: MAX_IMAGE_BYTES,
        }
    }

    fn clamped(mut self) -> Self {
        let ring_cap = SLOT_COUNT.saturating_sub(1);
        if self.max_total_shm_leases > ring_cap {
            self.max_total_shm_leases = ring_cap;
        }
        if self.max_retained_leases > self.max_total_shm_leases {
            self.max_retained_leases = self.max_total_shm_leases;
        }
        if self.max_slots == 0 {
            self.max_slots = 1;
        }
        self
    }
}

impl Default for Limits {
    fn default() -> Self {
        Self::baseline()
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum PixelFormat {
    Rgba8,
    Rgba16,
}

impl PixelFormat {
    pub const fn bytes_per_pixel(self) -> usize {
        match self {
            Self::Rgba8 => 4,
            Self::Rgba16 => 8,
        }
    }

    pub fn parse(value: &str) -> Option<Self> {
        match value {
            "rgba8" => Some(Self::Rgba8),
            "rgba16" => Some(Self::Rgba16),
            _ => None,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum ColorSpace {
    Srgb,
    DisplayP3,
}

impl ColorSpace {
    pub fn parse(value: &str) -> Option<Self> {
        match value {
            "sRGB" => Some(Self::Srgb),
            "Display P3" => Some(Self::DisplayP3),
            _ => None,
        }
    }
}

/// Opaque caller-supplied key compared byte-for-byte.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct FrameKey(Box<[u8]>);

impl FrameKey {
    pub fn new(bytes: impl Into<Vec<u8>>) -> Self {
        Self(bytes.into().into_boxed_slice())
    }

    pub fn try_new(bytes: impl Into<Vec<u8>>) -> Result<Self, MetadataError> {
        let key = Self::new(bytes);
        key.validate()?;
        Ok(key)
    }

    pub fn as_bytes(&self) -> &[u8] {
        &self.0
    }

    pub fn len(&self) -> usize {
        self.0.len()
    }

    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }

    pub fn validate(&self) -> Result<(), MetadataError> {
        if self.0.is_empty() {
            return Err(MetadataError::EmptyFrameKey);
        }
        if self.0.len() > MAX_FRAME_KEY_BYTES {
            return Err(MetadataError::FrameKeyTooLarge);
        }
        Ok(())
    }
}

impl From<&str> for FrameKey {
    fn from(value: &str) -> Self {
        Self(value.as_bytes().into())
    }
}

impl From<String> for FrameKey {
    fn from(value: String) -> Self {
        Self(value.into_bytes().into_boxed_slice())
    }
}

impl From<&[u8]> for FrameKey {
    fn from(value: &[u8]) -> Self {
        Self(value.into())
    }
}

impl From<Vec<u8>> for FrameKey {
    fn from(value: Vec<u8>) -> Self {
        Self(value.into_boxed_slice())
    }
}

/// Strong identity supplied by the caller before the transport assigns `frame_id`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct FrameMeta {
    pub frame_key: FrameKey,
    pub ring_generation: u64,
    pub epoch: u64,
    pub width: u32,
    pub height: u32,
    pub format: PixelFormat,
    pub color_space: ColorSpace,
}

impl FrameMeta {
    pub fn validate(&self, byte_len: usize) -> Result<(), MetadataError> {
        self.frame_key.validate()?;
        validate_metadata(self.width, self.height, self.format, byte_len)
    }

    pub fn identity(&self, frame_id: u64, slot: Option<usize>, byte_len: usize) -> StrongIdentity {
        StrongIdentity {
            frame_id,
            frame_key: self.frame_key.clone(),
            ring_generation: self.ring_generation,
            epoch: self.epoch,
            slot,
            width: self.width,
            height: self.height,
            format: self.format,
            color_space: self.color_space,
            byte_len,
        }
    }
}

/// Full identity required for every retained-cache read. All fields are exact.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct StrongIdentity {
    pub frame_id: u64,
    pub frame_key: FrameKey,
    pub ring_generation: u64,
    pub epoch: u64,
    pub slot: Option<usize>,
    pub width: u32,
    pub height: u32,
    pub format: PixelFormat,
    pub color_space: ColorSpace,
    pub byte_len: usize,
}

impl StrongIdentity {
    pub fn from_meta(frame_id: u64, meta: FrameMeta, slot: Option<usize>, byte_len: usize) -> Self {
        StrongIdentity {
            frame_id,
            frame_key: meta.frame_key,
            ring_generation: meta.ring_generation,
            epoch: meta.epoch,
            slot,
            width: meta.width,
            height: meta.height,
            format: meta.format,
            color_space: meta.color_space,
            byte_len,
        }
    }

    pub fn validate_metadata(&self) -> Result<(), MetadataError> {
        self.frame_key.validate()?;
        validate_metadata(self.width, self.height, self.format, self.byte_len)?;
        if let Some(slot) = self.slot {
            if slot >= SLOT_COUNT {
                return Err(MetadataError::InvalidSlot);
            }
            if self.byte_len > SLOT_BYTES {
                return Err(MetadataError::LengthExceedsSlot);
            }
        }
        Ok(())
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum MetadataError {
    ZeroDimension,
    DimensionTooLarge,
    DimensionOverflow,
    ByteLengthMismatch,
    InvalidSlot,
    LengthExceedsSlot,
    PayloadTooLarge,
    StaleGeneration,
    StaleEpoch,
    EmptyFrameKey,
    FrameKeyTooLarge,
}

impl fmt::Display for MetadataError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let text = match self {
            Self::ZeroDimension => "width and height must be non-zero",
            Self::DimensionTooLarge => "width or height exceeds 16384",
            Self::DimensionOverflow => "dimension byte-length overflow",
            Self::ByteLengthMismatch => "payload length does not match metadata",
            Self::InvalidSlot => "shared-memory slot is out of range",
            Self::LengthExceedsSlot => "payload exceeds shared-memory slot size",
            Self::PayloadTooLarge => "payload exceeds pending queue budget",
            Self::StaleGeneration => "ring generation is older than the restart generation",
            Self::StaleEpoch => "epoch is older than the monotonic epoch floor",
            Self::EmptyFrameKey => "frame key must not be empty",
            Self::FrameKeyTooLarge => "frame key exceeds 256 bytes",
        };
        f.write_str(text)
    }
}

impl std::error::Error for MetadataError {}

impl AsRef<[u8]> for FrameKey {
    fn as_ref(&self) -> &[u8] {
        self.as_bytes()
    }
}

fn validate_metadata(
    width: u32,
    height: u32,
    format: PixelFormat,
    byte_len: usize,
) -> Result<(), MetadataError> {
    if width == 0 || height == 0 {
        return Err(MetadataError::ZeroDimension);
    }
    if width > MAX_DIMENSION || height > MAX_DIMENSION {
        return Err(MetadataError::DimensionTooLarge);
    }
    let pixels = (width as u64)
        .checked_mul(height as u64)
        .ok_or(MetadataError::DimensionOverflow)?;
    let expected = pixels
        .checked_mul(format.bytes_per_pixel() as u64)
        .ok_or(MetadataError::DimensionOverflow)?;
    if expected != byte_len as u64 {
        return Err(MetadataError::ByteLengthMismatch);
    }
    Ok(())
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct TransportStatus {
    pub pending_entries: usize,
    pub pending_shm_leases: usize,
    pub retained_entries: usize,
    pub retained_active_entries: usize,
    pub retained_bytes: usize,
    pub retained_shm_leases: usize,
    pub inflight_guards: usize,
    pub held_shm_leases: usize,
    pub max_total_shm_leases: usize,
    pub max_retained_leases: usize,
    pub min_ring_generation: u64,
    pub min_epoch: u64,
    pub retain_clones: u64,
    pub retain_clone_bytes: u64,
    pub lease_backed_retains: u64,
    pub owned_passthroughs: u64,
    pub retain_skips: u64,
    pub evicted_retained: u64,
    pub evicted_pending: u64,
    pub materialized_pending: u64,
    pub materialized_incoming: u64,
    pub expired_pending: u64,
    pub expired_retained: u64,
    pub invalidated_entries: u64,
    pub rejected_inserts: u64,
    pub rejected_reads: u64,
    pub consumed: u64,
    pub unidentified_inserts: u64,
    pub webview_takes: u64,
}

#[derive(Clone, Debug, Default)]
struct Counters {
    retain_clones: u64,
    retain_clone_bytes: u64,
    lease_backed_retains: u64,
    owned_passthroughs: u64,
    retain_skips: u64,
    evicted_retained: u64,
    evicted_pending: u64,
    materialized_pending: u64,
    materialized_incoming: u64,
    expired_pending: u64,
    expired_retained: u64,
    invalidated_entries: u64,
    rejected_inserts: u64,
    rejected_reads: u64,
    consumed: u64,
    unidentified_inserts: u64,
    webview_takes: u64,
}

/// One shared SHM lease. `held_shm` is decremented exactly when the last
/// owner releases the lease, so in-flight guards/copies stay accounted for.
struct SharedLease {
    lease: Option<ShmLease>,
    held: Arc<AtomicUsize>,
}

impl SharedLease {
    fn new(lease: ShmLease, held: Arc<AtomicUsize>) -> Arc<Self> {
        held.fetch_add(1, Ordering::AcqRel);
        Arc::new(Self {
            lease: Some(lease),
            held,
        })
    }

    fn as_slice(&self) -> &[u8] {
        match &self.lease {
            Some(lease) => lease.as_slice(),
            None => &[],
        }
    }

    fn len(&self) -> usize {
        match &self.lease {
            Some(lease) => lease.len(),
            None => 0,
        }
    }

    fn slot(&self) -> usize {
        match &self.lease {
            Some(lease) => lease.slot(),
            None => usize::MAX,
        }
    }
}

impl Drop for SharedLease {
    fn drop(&mut self) {
        if let Some(lease) = self.lease.take() {
            // Releases the ring slot back to STATE_FREE before accounting.
            drop(lease);
            self.held.fetch_sub(1, Ordering::AcqRel);
        }
    }
}

enum SlotPayload {
    Owned(Vec<u8>),
    Shm(Arc<SharedLease>),
}

impl SlotPayload {
    fn len(&self) -> usize {
        match self {
            Self::Owned(bytes) => bytes.len(),
            Self::Shm(lease) => lease.len(),
        }
    }

    fn is_shm(&self) -> bool {
        matches!(self, Self::Shm(_))
    }
}

struct Slot {
    id: u64,
    payload: SlotPayload,
    inserted_at: Instant,
    retain_for_cache: bool,
    identity: Option<StrongIdentity>,
}

struct RetainedEntry {
    identity: StrongIdentity,
    lease: Arc<SharedLease>,
    served_at: Instant,
    order: u64,
    active: bool,
}

struct State {
    next_id: u64,
    next_order: u64,
    slots: HashMap<u64, Slot>,
    retained: HashMap<u64, RetainedEntry>,
    min_ring_generation: u64,
    min_epoch: u64,
    counters: Counters,
}

enum Incoming {
    Owned(Vec<u8>),
    Shm {
        lease: ShmLease,
        slot: usize,
        len: usize,
    },
}

impl Incoming {
    fn from_payload(payload: FramePayload) -> Self {
        match payload {
            FramePayload::Owned(bytes) => Self::Owned(bytes),
            FramePayload::Shm(lease) => {
                let slot = lease.slot();
                let len = lease.len();
                Self::Shm { lease, slot, len }
            }
        }
    }

    fn len(&self) -> usize {
        match self {
            Self::Owned(bytes) => bytes.len(),
            Self::Shm { len, .. } => *len,
        }
    }

    fn slot(&self) -> Option<usize> {
        match self {
            Self::Owned(_) => None,
            Self::Shm { slot, .. } => Some(*slot),
        }
    }

    fn into_payload(self) -> FramePayload {
        match self {
            Self::Owned(bytes) => FramePayload::Owned(bytes),
            Self::Shm { lease, .. } => FramePayload::Shm(lease),
        }
    }
}

enum TakeNext {
    Owned(Vec<u8>),
    Lease {
        lease: Arc<SharedLease>,
        retained_order: Option<u64>,
    },
}

/// Bounded one-shot cache reference backed directly by the leased SHM slot.
pub struct RetainedFrame {
    lease: Option<Arc<SharedLease>>,
    identity: StrongIdentity,
    inflight: Arc<AtomicUsize>,
}

impl RetainedFrame {
    /// Borrows the SHM slot payload directly; no copy and no allocation.
    pub fn as_slice(&self) -> &[u8] {
        match &self.lease {
            Some(lease) => lease.as_slice(),
            None => &[],
        }
    }

    pub fn len(&self) -> usize {
        match &self.lease {
            Some(lease) => lease.len(),
            None => 0,
        }
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    pub fn is_lease_backed(&self) -> bool {
        self.lease.is_some()
    }

    pub fn identity(&self) -> &StrongIdentity {
        &self.identity
    }

    pub fn slot(&self) -> Option<usize> {
        self.identity.slot
    }

    pub fn into_vec(mut self) -> Vec<u8> {
        let bytes = self.as_slice().to_vec();
        self.release();
        bytes
    }

    fn release(&mut self) {
        if let Some(lease) = self.lease.take() {
            drop(lease);
            self.inflight.fetch_sub(1, Ordering::AcqRel);
        }
    }
}

impl AsRef<[u8]> for RetainedFrame {
    fn as_ref(&self) -> &[u8] {
        self.as_slice()
    }
}

impl Drop for RetainedFrame {
    fn drop(&mut self) {
        self.release();
    }
}

impl fmt::Debug for RetainedFrame {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("RetainedFrame")
            .field("frame_id", &self.identity.frame_id)
            .field("slot", &self.identity.slot)
            .field("len", &self.len())
            .field("lease_backed", &self.is_lease_backed())
            .finish()
    }
}

pub struct CandidateTransport {
    state: Arc<Mutex<State>>,
    clock: Clock,
    limits: Limits,
    held_shm: Arc<AtomicUsize>,
    inflight_guards: Arc<AtomicUsize>,
    #[cfg(test)]
    take_copy_hook: Mutex<Option<Arc<dyn Fn() + Send + Sync>>>,
}

impl Default for CandidateTransport {
    fn default() -> Self {
        Self::new()
    }
}

impl CandidateTransport {
    pub fn new() -> Self {
        Self::with_limits_and_clock(Limits::baseline(), Arc::new(Instant::now))
    }

    pub fn with_limits(limits: Limits) -> Self {
        Self::with_limits_and_clock(limits, Arc::new(Instant::now))
    }

    pub fn with_clock(clock: Clock) -> Self {
        Self::with_limits_and_clock(Limits::baseline(), clock)
    }

    pub fn with_limits_and_clock(limits: Limits, clock: Clock) -> Self {
        let limits = limits.clamped();
        Self {
            state: Arc::new(Mutex::new(State {
                next_id: 1,
                next_order: 1,
                slots: HashMap::new(),
                retained: HashMap::new(),
                min_ring_generation: 0,
                min_epoch: 0,
                counters: Counters::default(),
            })),
            clock,
            limits,
            held_shm: Arc::new(AtomicUsize::new(0)),
            inflight_guards: Arc::new(AtomicUsize::new(0)),
            #[cfg(test)]
            take_copy_hook: Mutex::new(None),
        }
    }

    /// Test-only deterministic pause point after a retained entry is prepared
    /// and before the WebView copy starts.
    #[cfg(test)]
    pub fn set_take_copy_hook(&self, hook: Option<Arc<dyn Fn() + Send + Sync>>) {
        *self
            .take_copy_hook
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner()) = hook;
    }

    /// Legacy entry point: payload is deliverable to the WebView, but without
    /// a strong identity it is never retained for cache writes.
    pub fn insert(&self, payload: impl Into<FramePayload>) -> u64 {
        self.insert_legacy(payload.into(), true)
    }

    /// Legacy policy entry point. `retain_for_cache` is recorded, but retention
    /// still requires strong identity and a lease-backed SHM payload.
    pub fn insert_with_policy(
        &self,
        payload: impl Into<FramePayload>,
        retain_for_cache: bool,
    ) -> u64 {
        self.insert_legacy(payload.into(), retain_for_cache)
    }

    /// Insert with a strong identity. Invalid metadata is rejected before any
    /// transport state changes; the supplied lease (if any) is released.
    pub fn insert_identified(
        &self,
        payload: impl Into<FramePayload>,
        meta: FrameMeta,
        retain_for_cache: bool,
    ) -> Result<u64, MetadataError> {
        self.try_insert_identified(payload.into(), meta, retain_for_cache)
            .map_err(|(error, payload)| {
                drop(payload);
                error
            })
    }

    /// Failure-preserving insert for adapters: on any rejection the original
    /// `FramePayload` (including its live SHM lease) is returned untouched and
    /// no pending/retained state changes.
    pub fn try_insert_identified(
        &self,
        payload: FramePayload,
        meta: FrameMeta,
        retain_for_cache: bool,
    ) -> Result<u64, (MetadataError, FramePayload)> {
        let incoming = Incoming::from_payload(payload);
        let byte_len = incoming.len();
        if let Err(error) = meta.validate(byte_len) {
            self.rejected_insert();
            return Err((error, incoming.into_payload()));
        }
        let shm_bounds = match &incoming {
            Incoming::Shm { slot, len, .. } => Some((*slot, *len)),
            Incoming::Owned(_) => None,
        };
        if let Some((slot, len)) = shm_bounds {
            if slot >= SLOT_COUNT {
                self.rejected_insert();
                return Err((MetadataError::InvalidSlot, incoming.into_payload()));
            }
            if len > SLOT_BYTES {
                self.rejected_insert();
                return Err((MetadataError::LengthExceedsSlot, incoming.into_payload()));
            }
        }
        if byte_len > self.limits.max_total_bytes {
            self.rejected_insert();
            return Err((MetadataError::PayloadTooLarge, incoming.into_payload()));
        }
        let now = (self.clock)();
        let mut state = self.lock();
        if meta.ring_generation < state.min_ring_generation {
            state.counters.rejected_inserts += 1;
            return Err((MetadataError::StaleGeneration, incoming.into_payload()));
        }
        if meta.epoch < state.min_epoch {
            state.counters.rejected_inserts += 1;
            return Err((MetadataError::StaleEpoch, incoming.into_payload()));
        }
        let id = state.next_id;
        state.next_id = state.next_id.wrapping_add(1);
        self.commit_incoming(&mut state, id, incoming, Some(meta), retain_for_cache, now);
        Ok(id)
    }

    /// Alias for adapters that name the strong-identity entry point explicitly.
    pub fn insert_with_identity(
        &self,
        payload: impl Into<FramePayload>,
        meta: FrameMeta,
        retain_for_cache: bool,
    ) -> Result<u64, MetadataError> {
        self.insert_identified(payload, meta, retain_for_cache)
    }

    fn insert_legacy(&self, payload: FramePayload, retain_for_cache: bool) -> u64 {
        let incoming = Incoming::from_payload(payload);
        let byte_len = incoming.len();
        let now = (self.clock)();
        let mut state = self.lock();
        let id = state.next_id;
        state.next_id = state.next_id.wrapping_add(1);
        state.counters.unidentified_inserts += 1;
        if byte_len > self.limits.max_total_bytes {
            state.counters.rejected_inserts += 1;
            drop(incoming);
            return id;
        }
        match &incoming {
            Incoming::Shm { slot, len, .. } => {
                if *slot >= SLOT_COUNT || *len > SLOT_BYTES {
                    state.counters.rejected_inserts += 1;
                    drop(incoming);
                    return id;
                }
            }
            Incoming::Owned(_) => {}
        }
        self.commit_incoming(&mut state, id, incoming, None, retain_for_cache, now);
        id
    }

    fn commit_incoming(
        &self,
        state: &mut State,
        id: u64,
        incoming: Incoming,
        meta: Option<FrameMeta>,
        retain_for_cache: bool,
        now: Instant,
    ) {
        let byte_len = incoming.len();
        let mut identity =
            meta.map(|m| StrongIdentity::from_meta(id, m, incoming.slot(), byte_len));

        self.purge_locked(state, now);

        // Pending queue limits (baseline semantics, with strict single-frame
        // oversized payloads rejected by callers before reaching here).
        loop {
            let total: usize = state.slots.values().map(|slot| slot.payload.len()).sum();
            let over_slots = state.slots.len() >= self.limits.max_slots;
            let over_bytes = !state.slots.is_empty()
                && total.saturating_add(byte_len) > self.limits.max_total_bytes;
            if !over_slots && !over_bytes {
                break;
            }
            let oldest = state
                .slots
                .values()
                .min_by_key(|slot| slot.id)
                .map(|slot| slot.id);
            let Some(oldest_id) = oldest else {
                break;
            };
            if let Some(slot) = state.slots.remove(&oldest_id) {
                drop(slot.payload);
                state.counters.evicted_pending += 1;
            } else {
                break;
            }
        }

        // Ring-pressure order: evict retained first, then materialize the
        // oldest pending SHM frame, and only then materialize the new frame.
        let mut incoming = incoming;
        if matches!(incoming, Incoming::Shm { .. }) {
            while self.held_shm.load(Ordering::Acquire).saturating_add(1)
                > self.limits.max_total_shm_leases
            {
                if self.evict_oldest_retained(state) {
                    continue;
                }
                if self.materialize_oldest_pending(state) {
                    continue;
                }
                break;
            }
            if self.held_shm.load(Ordering::Acquire).saturating_add(1)
                > self.limits.max_total_shm_leases
            {
                let old = std::mem::replace(&mut incoming, Incoming::Owned(Vec::new()));
                if let Incoming::Shm { lease, .. } = old {
                    let bytes = lease.into_vec();
                    state.counters.materialized_incoming += 1;
                    incoming = Incoming::Owned(bytes);
                }
            }
        }

        let payload = match incoming {
            Incoming::Owned(bytes) => {
                if let Some(identity) = identity.as_mut() {
                    identity.slot = None;
                }
                SlotPayload::Owned(bytes)
            }
            Incoming::Shm { lease, slot, .. } => {
                let shared = SharedLease::new(lease, Arc::clone(&self.held_shm));
                debug_assert_eq!(shared.slot(), slot);
                SlotPayload::Shm(shared)
            }
        };
        state.slots.insert(
            id,
            Slot {
                id,
                payload,
                inserted_at: now,
                retain_for_cache,
                identity,
            },
        );
    }

    /// Deliver the frame bytes to the WebView as an independent `Vec<u8>`.
    /// For a cacheable SHM frame this copies the SHM bytes once and keeps the
    /// SHM lease alive for the one-shot cache read (`STATE_LEASED`).
    pub fn take(&self, id: u64) -> Option<Vec<u8>> {
        let now = (self.clock)();
        let next = {
            let mut state = self.lock();
            self.purge_locked(&mut state, now);
            let slot = state.slots.remove(&id)?;
            let Slot {
                payload,
                inserted_at,
                retain_for_cache,
                identity,
                ..
            } = slot;
            if now.saturating_duration_since(inserted_at) >= self.limits.slot_ttl {
                drop(payload);
                state.counters.expired_pending += 1;
                return None;
            }
            state.counters.webview_takes += 1;
            match payload {
                SlotPayload::Owned(bytes) => {
                    state.counters.owned_passthroughs += 1;
                    TakeNext::Owned(bytes)
                }
                SlotPayload::Shm(lease) => {
                    let len = lease.len();
                    let can_retain = retain_for_cache
                        && identity.is_some()
                        && self.limits.max_retained_leases > 0
                        && len >= self.limits.threshold_bytes
                        && len <= self.limits.max_image_bytes;
                    if can_retain {
                        let identity = match identity {
                            Some(identity) => identity,
                            None => unreachable!(),
                        };
                        while state.retained.len() >= self.limits.max_retained_leases {
                            if !self.evict_oldest_retained(&mut state) {
                                break;
                            }
                        }
                        let order = state.next_order;
                        state.next_order = state.next_order.wrapping_add(1);
                        state.retained.insert(
                            id,
                            RetainedEntry {
                                identity,
                                lease: Arc::clone(&lease),
                                served_at: now,
                                order,
                                active: false,
                            },
                        );
                        TakeNext::Lease {
                            lease,
                            retained_order: Some(order),
                        }
                    } else {
                        state.counters.retain_skips += 1;
                        TakeNext::Lease {
                            lease,
                            retained_order: None,
                        }
                    }
                }
            }
        };

        match next {
            TakeNext::Owned(bytes) => Some(bytes),
            TakeNext::Lease {
                lease,
                retained_order,
            } => {
                #[cfg(test)]
                if retained_order.is_some() {
                    let hook = self
                        .take_copy_hook
                        .lock()
                        .unwrap_or_else(|poisoned| poisoned.into_inner())
                        .clone();
                    if let Some(hook) = hook {
                        hook();
                    }
                }
                // The single WebView copy; the lease stays held if retained.
                let bytes = lease.as_slice().to_vec();
                if let Some(order) = retained_order {
                    let current = (self.clock)();
                    let mut state = self.lock();
                    let mut activated = false;
                    let mut remove_expired = false;
                    if let Some(entry) = state.retained.get(&id) {
                        if entry.order == order && !entry.active {
                            if current.saturating_duration_since(entry.served_at)
                                < self.limits.retained_ttl
                            {
                                activated = true;
                            } else {
                                remove_expired = true;
                            }
                        }
                    }
                    if remove_expired {
                        if let Some(entry) = state.retained.remove(&id) {
                            drop(entry.lease);
                            state.counters.expired_retained += 1;
                        }
                    } else if activated {
                        if let Some(entry) = state.retained.get_mut(&id) {
                            entry.active = true;
                        }
                        state.counters.lease_backed_retains += 1;
                    }
                }
                drop(lease);
                Some(bytes)
            }
        }
    }

    /// One-shot cache read requiring the full exact identity. A mismatch is
    /// rejected without consuming the entry; the exact read consumes it.
    pub fn take_retained(&self, expected: &StrongIdentity) -> Option<RetainedFrame> {
        let now = (self.clock)();
        let mut state = self.lock();
        self.purge_locked(&mut state, now);
        if expected.validate_metadata().is_err() {
            state.counters.rejected_reads += 1;
            return None;
        }

        let mut found = false;
        let mut active = false;
        let mut expired = false;
        let mut identity_matches = false;
        let mut lease_matches = false;
        if let Some(entry) = state.retained.get(&expected.frame_id) {
            found = true;
            active = entry.active;
            expired = now.saturating_duration_since(entry.served_at) >= self.limits.retained_ttl;
            identity_matches = entry.identity == *expected;
            let slot = entry.lease.slot();
            let len = entry.lease.len();
            lease_matches = entry.identity.slot == Some(slot)
                && entry.identity.byte_len == len
                && slot < SLOT_COUNT
                && len <= SLOT_BYTES
                && entry.identity.validate_metadata().is_ok();
        }
        if !found {
            state.counters.rejected_reads += 1;
            return None;
        }
        if expired {
            if let Some(entry) = state.retained.remove(&expected.frame_id) {
                drop(entry.lease);
                state.counters.expired_retained += 1;
            }
            return None;
        }
        if !active || !identity_matches {
            state.counters.rejected_reads += 1;
            return None;
        }
        if !lease_matches {
            if let Some(entry) = state.retained.remove(&expected.frame_id) {
                drop(entry.lease);
            }
            state.counters.rejected_reads += 1;
            return None;
        }
        let Some(entry) = state.retained.remove(&expected.frame_id) else {
            return None;
        };
        self.inflight_guards.fetch_add(1, Ordering::AcqRel);
        state.counters.consumed += 1;
        Some(RetainedFrame {
            lease: Some(entry.lease),
            identity: entry.identity,
            inflight: Arc::clone(&self.inflight_guards),
        })
    }

    /// Return the stored strong identity for a pending or retained frame, if
    /// one was supplied at insert time. Useful for adapters and diagnostics.
    pub fn identity_of(&self, frame_id: u64) -> Option<StrongIdentity> {
        let state = self.lock();
        if let Some(slot) = state.slots.get(&frame_id) {
            return slot.identity.clone();
        }
        state
            .retained
            .get(&frame_id)
            .map(|entry| entry.identity.clone())
    }

    /// Drop pending and retained entries for one frame id, releasing leases.
    pub fn invalidate(&self, frame_id: u64) -> bool {
        let mut state = self.lock();
        let mut removed = 0usize;
        if let Some(slot) = state.slots.remove(&frame_id) {
            drop(slot.payload);
            removed += 1;
        }
        if let Some(entry) = state.retained.remove(&frame_id) {
            drop(entry.lease);
            removed += 1;
        }
        if removed > 0 {
            state.counters.invalidated_entries += removed as u64;
            true
        } else {
            false
        }
    }

    /// Drop all pending and retained entries with the exact epoch.
    pub fn invalidate_epoch(&self, epoch: u64) -> usize {
        let mut state = self.lock();
        let slot_ids: Vec<u64> = state
            .slots
            .iter()
            .filter(|(_, slot)| {
                slot.identity
                    .as_ref()
                    .map_or(false, |identity| identity.epoch == epoch)
            })
            .map(|(id, _)| *id)
            .collect();
        let retained_ids: Vec<u64> = state
            .retained
            .iter()
            .filter(|(_, entry)| entry.identity.epoch == epoch)
            .map(|(id, _)| *id)
            .collect();
        let mut removed = 0usize;
        for id in slot_ids {
            if let Some(slot) = state.slots.remove(&id) {
                drop(slot.payload);
                removed += 1;
            }
        }
        for id in retained_ids {
            if let Some(entry) = state.retained.remove(&id) {
                drop(entry.lease);
                removed += 1;
            }
        }
        state.counters.invalidated_entries += removed as u64;
        removed
    }

    /// Single-foreground monotonic epoch advance: evict pending/retained
    /// frames below `epoch` and reject late inserts below the floor. The exact
    /// deletion `invalidate_epoch` keeps its separate semantics.
    pub fn advance_epoch(&self, epoch: u64) -> usize {
        let mut state = self.lock();
        if epoch > state.min_epoch {
            state.min_epoch = epoch;
        }
        let floor = state.min_epoch;
        let slot_ids: Vec<u64> = state
            .slots
            .iter()
            .filter(|(_, slot)| {
                slot.identity
                    .as_ref()
                    .map_or(false, |identity| identity.epoch < floor)
            })
            .map(|(id, _)| *id)
            .collect();
        let retained_ids: Vec<u64> = state
            .retained
            .iter()
            .filter(|(_, entry)| entry.identity.epoch < floor)
            .map(|(id, _)| *id)
            .collect();
        let mut removed = 0usize;
        for id in slot_ids {
            if let Some(slot) = state.slots.remove(&id) {
                drop(slot.payload);
                removed += 1;
            }
        }
        for id in retained_ids {
            if let Some(entry) = state.retained.remove(&id) {
                drop(entry.lease);
                removed += 1;
            }
        }
        state.counters.invalidated_entries += removed as u64;
        removed
    }

    /// Drop all pending and retained entries with the exact ring generation.
    pub fn invalidate_generation(&self, generation: u64) -> usize {
        let mut state = self.lock();
        let slot_ids: Vec<u64> = state
            .slots
            .iter()
            .filter(|(_, slot)| {
                slot.identity
                    .as_ref()
                    .map_or(false, |identity| identity.ring_generation == generation)
            })
            .map(|(id, _)| *id)
            .collect();
        let retained_ids: Vec<u64> = state
            .retained
            .iter()
            .filter(|(_, entry)| entry.identity.ring_generation == generation)
            .map(|(id, _)| *id)
            .collect();
        let mut removed = 0usize;
        for id in slot_ids {
            if let Some(slot) = state.slots.remove(&id) {
                drop(slot.payload);
                removed += 1;
            }
        }
        for id in retained_ids {
            if let Some(entry) = state.retained.remove(&id) {
                drop(entry.lease);
                removed += 1;
            }
        }
        state.counters.invalidated_entries += removed as u64;
        removed
    }

    /// Host restart: reject generations older than `new_generation` now and
    /// on future inserts, and drop every older/unidentified pending/retained
    /// entry (releasing its SHM lease immediately).
    pub fn advance_ring_generation(&self, new_generation: u64) -> usize {
        let mut state = self.lock();
        if new_generation > state.min_ring_generation {
            state.min_ring_generation = new_generation;
            state.min_epoch = 0;
        }
        let floor = state.min_ring_generation;
        let slot_ids: Vec<u64> = state
            .slots
            .iter()
            .filter(|(_, slot)| {
                slot.identity
                    .as_ref()
                    .map_or(true, |identity| identity.ring_generation < floor)
            })
            .map(|(id, _)| *id)
            .collect();
        let retained_ids: Vec<u64> = state
            .retained
            .iter()
            .filter(|(_, entry)| entry.identity.ring_generation < floor)
            .map(|(id, _)| *id)
            .collect();
        let mut removed = 0usize;
        for id in slot_ids {
            if let Some(slot) = state.slots.remove(&id) {
                drop(slot.payload);
                removed += 1;
            }
        }
        for id in retained_ids {
            if let Some(entry) = state.retained.remove(&id) {
                drop(entry.lease);
                removed += 1;
            }
        }
        state.counters.invalidated_entries += removed as u64;
        removed
    }

    /// Alias for host-restart adapters.
    pub fn on_ring_restart(&self, new_generation: u64) -> usize {
        self.advance_ring_generation(new_generation)
    }

    /// Passive cleanup for expired pending slots and retained leases.
    pub fn purge_expired(&self) -> usize {
        let now = (self.clock)();
        let mut state = self.lock();
        self.purge_locked(&mut state, now)
    }

    pub fn status(&self) -> TransportStatus {
        let now = (self.clock)();
        let mut state = self.lock();
        self.purge_locked(&mut state, now);
        let pending_entries = state.slots.len();
        let pending_shm_leases = state
            .slots
            .values()
            .filter(|slot| slot.payload.is_shm())
            .count();
        let retained_entries = state.retained.len();
        let retained_active_entries = state.retained.values().filter(|entry| entry.active).count();
        let retained_bytes: usize = state
            .retained
            .values()
            .map(|entry| entry.identity.byte_len)
            .sum();
        let retained_shm_leases = state
            .retained
            .values()
            .filter(|entry| entry.lease.lease.is_some())
            .count();
        let counters = &state.counters;
        TransportStatus {
            pending_entries,
            pending_shm_leases,
            retained_entries,
            retained_active_entries,
            retained_bytes,
            retained_shm_leases,
            inflight_guards: self.inflight_guards.load(Ordering::Acquire),
            held_shm_leases: self.held_shm.load(Ordering::Acquire),
            max_total_shm_leases: self.limits.max_total_shm_leases,
            max_retained_leases: self.limits.max_retained_leases,
            min_ring_generation: state.min_ring_generation,
            min_epoch: state.min_epoch,
            retain_clones: counters.retain_clones,
            retain_clone_bytes: counters.retain_clone_bytes,
            lease_backed_retains: counters.lease_backed_retains,
            owned_passthroughs: counters.owned_passthroughs,
            retain_skips: counters.retain_skips,
            evicted_retained: counters.evicted_retained,
            evicted_pending: counters.evicted_pending,
            materialized_pending: counters.materialized_pending,
            materialized_incoming: counters.materialized_incoming,
            expired_pending: counters.expired_pending,
            expired_retained: counters.expired_retained,
            invalidated_entries: counters.invalidated_entries,
            rejected_inserts: counters.rejected_inserts,
            rejected_reads: counters.rejected_reads,
            consumed: counters.consumed,
            unidentified_inserts: counters.unidentified_inserts,
            webview_takes: counters.webview_takes,
        }
    }

    fn lock(&self) -> std::sync::MutexGuard<'_, State> {
        self.state
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    fn rejected_insert(&self) {
        let mut state = self.lock();
        state.counters.rejected_inserts += 1;
    }

    fn purge_locked(&self, state: &mut State, now: Instant) -> usize {
        let mut removed = 0usize;
        let expired_slots: Vec<u64> = state
            .slots
            .iter()
            .filter(|(_, slot)| {
                now.saturating_duration_since(slot.inserted_at) >= self.limits.slot_ttl
            })
            .map(|(id, _)| *id)
            .collect();
        for id in expired_slots {
            if let Some(slot) = state.slots.remove(&id) {
                drop(slot.payload);
                state.counters.expired_pending += 1;
                removed += 1;
            }
        }
        let expired_retained: Vec<u64> = state
            .retained
            .iter()
            .filter(|(_, entry)| {
                now.saturating_duration_since(entry.served_at) >= self.limits.retained_ttl
            })
            .map(|(id, _)| *id)
            .collect();
        for id in expired_retained {
            if let Some(entry) = state.retained.remove(&id) {
                drop(entry.lease);
                state.counters.expired_retained += 1;
                removed += 1;
            }
        }
        removed
    }

    fn evict_oldest_retained(&self, state: &mut State) -> bool {
        let oldest = state
            .retained
            .values()
            .min_by_key(|entry| entry.order)
            .map(|entry| entry.identity.frame_id);
        let Some(id) = oldest else {
            return false;
        };
        if let Some(entry) = state.retained.remove(&id) {
            drop(entry.lease);
            state.counters.evicted_retained += 1;
            true
        } else {
            false
        }
    }

    fn materialize_oldest_pending(&self, state: &mut State) -> bool {
        let oldest = state
            .slots
            .values()
            .filter(|slot| slot.payload.is_shm())
            .min_by_key(|slot| slot.id)
            .map(|slot| slot.id);
        let Some(id) = oldest else {
            return false;
        };
        let mut done = false;
        if let Some(slot) = state.slots.get_mut(&id) {
            let old = std::mem::replace(&mut slot.payload, SlotPayload::Owned(Vec::new()));
            match old {
                SlotPayload::Shm(shared) => {
                    // F07 (accepted low risk): this bounded single-frame copy
                    // stays under the state mutex; safely narrowing it needs
                    // a placeholder state machine, so correctness stays
                    // explicit here without widening the lock region.
                    let bytes = shared.as_slice().to_vec();
                    slot.payload = SlotPayload::Owned(bytes);
                    if let Some(identity) = slot.identity.as_mut() {
                        identity.slot = None;
                    }
                    drop(shared);
                    done = true;
                }
                other => {
                    slot.payload = other;
                }
            }
        }
        if done {
            state.counters.materialized_pending += 1;
        }
        done
    }
}
