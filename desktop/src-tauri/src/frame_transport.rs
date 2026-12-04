//! One-shot store handing pixel payloads directly to the `spkframe://`
//! custom protocol handler so Rust-to-WebView large frame replies move ownership
//! without re-framing or copying an entire image buffer through `invoke()`.

use std::collections::HashMap;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};

pub const PROTOCOL_THRESHOLD_BYTES: usize = 256 * 1024;
const MAX_SLOTS: usize = 24;
const SLOT_TTL: Duration = Duration::from_secs(30);

struct Slot {
    id: u64,
    bytes: Vec<u8>,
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

    pub fn insert(&self, bytes: Vec<u8>) -> u64 {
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
        guard.insert(id, Slot { id, bytes, inserted_at: now });
        id
    }

    pub fn take(&self, id: u64) -> Option<Vec<u8>> {
        let now = Instant::now();
        let mut guard = self.slots.lock().unwrap();
        let slot = guard.remove(&id)?;
        if now.saturating_duration_since(slot.inserted_at) >= SLOT_TTL {
            return None;
        }
        Some(slot.bytes)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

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
}
