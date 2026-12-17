#![cfg(test)]
#![allow(dead_code)]

#[path = "../binding.rs"]
mod binding;
#[path = "../candidate.rs"]
mod candidate;
#[path = "../../../desktop/src-tauri/src/frame_transport.rs"]
mod frame_transport;
#[path = "../../../desktop/src-tauri/src/shm_ring.rs"]
mod shm_ring;

use binding::Transport;
use frame_transport::FramePayload;
use serde_json::{json, Value};
use shm_ring::{ShmRing, STATE_FREE};
use std::sync::{atomic::Ordering, Arc};

fn publish(bus: &Transport, ring: &Arc<ShmRing>, trace: u64, generation: u64) -> u64 {
    let bytes = vec![trace as u8; 256 * 256 * 8];
    ring.write_slot_for_test(0, &bytes);
    let p = json!({"_study_ring":7,"generation":generation,"trace_id":format!("view-{trace}")});
    let mut result = p.clone();
    result["image"] = json!({"width":256,"height":256,"format":"rgba16","color_space":"sRGB"});
    result["tier"] = json!("full");
    bus.insert(
        ring.take_lease(0, bytes.len()).unwrap().into(),
        true,
        "render_view",
        &p,
        &result,
    )
}

fn metadata(n: u64) -> Value {
    json!({"image":{"width":256,"height":256,"format":"rgba16","colorSpace":"sRGB",
        "tier":"full","trace":{"id": format!("view-{n}")}}})
}

#[test]
fn independent_ticket_and_invalidation() {
    let ring = Arc::new(ShmRing::create("adapter", 7).unwrap());
    let bus = Transport::new();
    bus.observe(7, Some(11));
    for trace in 1..=4 {
        let id = publish(&bus, &ring, trace, if trace == 4 { 12 } else { 11 });
        let web = bus.take(id).unwrap();
        assert_eq!(
            ring.slot_state(0).load(Ordering::Acquire),
            shm_ring::STATE_LEASED
        );
        assert!(web.iter().all(|&b| b == trace as u8));
        assert!(bus.consume(id, &metadata(trace + 1)).is_none());
        let mut wrong = metadata(trace);
        wrong["image"]["format"] = json!("rgba8");
        wrong["image"]["width"] = json!(512);
        assert!(bus.consume(id, &wrong).is_none());
        match trace {
            1 => {
                let guard = bus.consume(id, &metadata(trace)).unwrap();
                assert!(guard.is_lease_backed());
                assert_eq!(guard.as_slice(), web);
            }
            2 => bus.clear(),
            3 => bus.observe(7, Some(12)),
            _ => bus.observe(8, None),
        }
        assert!(bus.consume(id, &metadata(trace)).is_none());
        assert_eq!(ring.slot_state(0).load(Ordering::Acquire), STATE_FREE);
    }
}

#[test]
fn auxiliary_and_stale_view() {
    let ring = Arc::new(ShmRing::create("falls", 7).unwrap());
    let bus = Transport::new();
    bus.observe(7, Some(12));
    let id = publish(&bus, &ring, 1, 11);
    assert_eq!(bus.take(id).unwrap().len(), 524288);
    assert!(bus.consume(id, &metadata(1)).is_none());
    let original = vec![12u8; 524288];
    let id = bus.insert(
        FramePayload::Owned(original.clone()),
        true,
        "original",
        &json!({}),
        &json!({}),
    );
    assert_eq!(bus.take(id).unwrap(), original);
    let saved = bus.consume(id, &json!({"image":{}})).unwrap();
    assert!(!saved.is_lease_backed());
    assert_eq!(saved.as_slice(), original);
    assert!(bus.consume(id, &json!({})).is_none());
}
