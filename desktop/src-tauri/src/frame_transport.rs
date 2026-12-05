//! One-shot store handing pixel payloads directly to the `spkframe://`
//! custom protocol handler so Rust-to-WebView large frame replies move ownership
//! without re-framing or copying an entire image buffer through `invoke()`.

use std::collections::HashMap;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use crate::shm_ring::{ShmLease, SLOT_COUNT};

pub const PROTOCOL_THRESHOLD_BYTES: usize = 256 * 1024;
const MAX_SLOTS: usize = 24;
const SLOT_TTL: Duration = Duration::from_secs(30);

pub enum FramePayload {
    Owned(Vec<u8>),
    Shm(ShmLease),
}

impl std::fmt::Debug for FramePayload {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Owned(v) => f.debug_tuple("Owned").field(&v.len()).finish(),
            Self::Shm(l) => f.debug_struct("Shm").field("slot", &l.slot()).field("len", &l.len()).finish(),
        }
    }
}

impl From<Vec<u8>> for FramePayload {
    fn from(bytes: Vec<u8>) -> Self {
        Self::Owned(bytes)
    }
}

impl From<ShmLease> for FramePayload {
    fn from(lease: ShmLease) -> Self {
        Self::Shm(lease)
    }
}

impl FramePayload {
    pub fn len(&self) -> usize {
        match self {
            Self::Owned(v) => v.len(),
            Self::Shm(l) => l.len(),
        }
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    pub fn is_shm(&self) -> bool {
        matches!(self, Self::Shm(_))
    }

    pub fn into_vec(self) -> Vec<u8> {
        match self {
            Self::Owned(v) => v,
            Self::Shm(lease) => lease.into_vec(),
        }
    }

    /// Spill a borrowed SHM lease into an owned buffer so its ring slot is
    /// freed for the native host while the pending `frame_id` remains valid.
    pub fn materialize(&mut self) {
        if !self.is_shm() {
            return;
        }
        let prev = std::mem::replace(self, Self::Owned(Vec::new()));
        if let Self::Shm(lease) = prev {
            *self = Self::Owned(lease.into_vec());
        }
    }
}

struct Slot {
    id: u64,
    payload: FramePayload,
    inserted_at: Instant,
}

pub struct FrameTransport {
    next_id: AtomicU64,
    slots: Mutex<HashMap<u64, Slot>>,
}

impl Default for FrameTransport {
    fn default() -> Self {
        Self::new()
    }
}

impl FrameTransport {
    pub fn new() -> Self {
        Self {
            next_id: AtomicU64::new(1),
            slots: Mutex::new(HashMap::new()),
        }
    }

    pub fn insert(&self, payload: impl Into<FramePayload>) -> u64 {
        let payload = payload.into();
        let now = Instant::now();
        let id = self.next_id.fetch_add(1, Ordering::Relaxed);
        let mut guard = self.slots.lock().unwrap();
        guard.retain(|_, slot| now.saturating_duration_since(slot.inserted_at) < SLOT_TTL);
        while guard.len() >= MAX_SLOTS {
            if let Some(oldest_key) = guard.values().min_by_key(|s| s.id).map(|s| s.id) {
                guard.remove(&oldest_key);
            } else {
                break;
            }
        }
        if payload.is_shm() {
            // Keep at least one SHM ring slot FREE so the C++ host can always
            // write the next frame directly without dropping queued frame IDs.
            let max_leased = SLOT_COUNT.saturating_sub(1);
            loop {
                let live_shm = guard.values().filter(|s| s.payload.is_shm()).count();
                if live_shm < max_leased {
                    break;
                }
                if let Some(oldest_shm_key) = guard
                    .values()
                    .filter(|s| s.payload.is_shm())
                    .min_by_key(|s| s.id)
                    .map(|s| s.id)
                {
                    if let Some(slot) = guard.get_mut(&oldest_shm_key) {
                        slot.payload.materialize();
                    }
                } else {
                    break;
                }
            }
        }
        guard.insert(id, Slot { id, payload, inserted_at: now });
        id
    }

    pub fn take(&self, id: u64) -> Option<Vec<u8>> {
        let now = Instant::now();
        let mut guard = self.slots.lock().unwrap();
        let slot = guard.remove(&id)?;
        if now.saturating_duration_since(slot.inserted_at) >= SLOT_TTL {
            return None;
        }
        Some(slot.payload.into_vec())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::Arc;

    #[test]
    fn stores_and_consumes_frame_once() {
        let transport = FrameTransport::new();
        let id = transport.insert(vec![1, 2, 3, 4]);
        assert_eq!(transport.take(id), Some(vec![1, 2, 3, 4]));
        assert_eq!(transport.take(id), None);
    }

    #[test]
    fn evicts_oldest_slot_when_over_capacity() {
        let transport = FrameTransport::new();
        let mut ids = Vec::new();
        for i in 0..(MAX_SLOTS + 3) {
            ids.push(transport.insert(vec![i as u8]));
        }
        assert_eq!(transport.take(ids[0]), None);
        assert_eq!(transport.take(ids[1]), None);
        assert_eq!(transport.take(ids[2]), None);
        assert_eq!(transport.take(ids[3]), Some(vec![3]));
        assert_eq!(transport.take(*ids.last().unwrap()), Some(vec![(MAX_SLOTS + 2) as u8]));
    }

    #[test]
    fn retains_shm_leases_zero_copy_and_materializes_oldest_to_keep_free_slot() {
        use crate::shm_ring::{ShmRing, STATE_FREE, STATE_READY};
        assert!(SLOT_COUNT >= 3);
        let ring = Arc::new(ShmRing::create("ft", 9).expect("create shm ring"));
        let transport = FrameTransport::new();
        let bytes0 = vec![0x11u8; 70 * 1024];
        let bytes1 = vec![0x22u8; 70 * 1024];
        let bytes2 = vec![0x33u8; 70 * 1024];

        ring.write_slot_for_test(0, &bytes0);
        let id0 = transport.insert(ring.take_lease(0, bytes0.len()).unwrap());
        ring.write_slot_for_test(1, &bytes1);
        let id1 = transport.insert(ring.take_lease(1, bytes1.len()).unwrap());
        // With SLOT_COUNT = 3, max_leased = 2: both slots 0 and 1 stay leased zero-copy.
        assert_eq!(ring.slot_state(0).load(Ordering::Acquire), STATE_READY);
        assert_eq!(ring.slot_state(1).load(Ordering::Acquire), STATE_READY);

        // Inserting a third SHM lease materializes oldest slot 0 to Owned so at least
        // one ring slot (slot 0) is freed immediately for the host, while id0 still resolves.
        ring.write_slot_for_test(2, &bytes2);
        let id2 = transport.insert(ring.take_lease(2, bytes2.len()).unwrap());
        assert_eq!(ring.slot_state(0).load(Ordering::Acquire), STATE_FREE);
        assert_eq!(ring.slot_state(1).load(Ordering::Acquire), STATE_READY);
        assert_eq!(ring.slot_state(2).load(Ordering::Acquire), STATE_READY);

        assert_eq!(transport.take(id0), Some(bytes0));
        assert_eq!(transport.take(id1), Some(bytes1));
        assert_eq!(ring.slot_state(1).load(Ordering::Acquire), STATE_FREE);
        assert_eq!(transport.take(id2), Some(bytes2));
        assert_eq!(ring.slot_state(2).load(Ordering::Acquire), STATE_FREE);
        ring.unlink_path();
    }
}
