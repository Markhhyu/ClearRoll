// Isolated desktop only. Preserve the original retention behavior for auxiliary
// images. Only a traceable foreground full view is a lease candidate.
use crate::candidate::{
    CandidateTransport, ColorSpace, FrameKey, FrameMeta, PixelFormat, RetainedFrame,
    StrongIdentity, MAX_SLOTS, RETAINED_TTL, SLOT_TTL,
};
use crate::frame_transport::FramePayload;
use serde_json::Value;
use std::collections::VecDeque;
use std::sync::Mutex;
use std::time::Instant;

fn shape(image: &Value, color: &str, trace: &str, ring: u64, epoch: u64) -> Option<FrameMeta> {
    if trace.len() > 64 {
        return None;
    }
    trace.strip_prefix("view-")?.parse::<u64>().ok()?;
    Some(FrameMeta {
        frame_key: FrameKey::new(trace.as_bytes()),
        ring_generation: ring,
        epoch,
        width: image["width"].as_u64()?.try_into().ok()?,
        height: image["height"].as_u64()?.try_into().ok()?,
        format: PixelFormat::parse(image["format"].as_str()?)?,
        color_space: ColorSpace::parse(image[color].as_str()?)?,
    })
}

pub enum Saved {
    View(RetainedFrame),
    Auxiliary(Vec<u8>),
}
impl Saved {
    pub fn as_slice(&self) -> &[u8] {
        match self {
            Self::View(v) => v.as_slice(),
            Self::Auxiliary(v) => v,
        }
    }
    pub fn is_lease_backed(&self) -> bool {
        matches!(self, Self::View(_))
    }
}

enum Ticket {
    View(StrongIdentity),
    Auxiliary(Option<Vec<u8>>),
}

#[derive(Default)]
struct Book {
    ring: u64,
    epoch: u64,
    pending: VecDeque<(u64, Instant, Ticket)>,
    served: VecDeque<(u64, Instant, Ticket)>,
}

#[derive(Default)]
pub struct Transport {
    frames: CandidateTransport,
    book: Mutex<Book>,
}

impl Transport {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn observe(&self, ring: u64, epoch: Option<u64>) {
        let mut book = self.book.lock().unwrap();
        if ring > book.ring {
            self.frames.on_ring_restart(ring);
            *book = Book {
                ring,
                ..Book::default()
            };
        }
        if let Some(next) = epoch.filter(|&n| ring == book.ring && n > book.epoch) {
            self.frames.advance_epoch(next);
            book.epoch = next;
            book.pending
                .retain(|(_, _, t)| !matches!(t, Ticket::View(_)));
            book.served
                .retain(|(_, _, t)| !matches!(t, Ticket::View(_)));
        }
    }

    pub fn clear(&self) {
        let mut book = self.book.lock().unwrap();
        for (id, _, _) in &book.served {
            self.frames.invalidate(*id);
        }
        book.served.clear();
        // Pending WebView fetches can still complete. Remove their cache tickets.
        book.pending.clear();
    }

    pub fn insert(
        &self,
        payload: FramePayload,
        retain: bool,
        method: &str,
        params: &Value,
        result: &Value,
    ) -> u64 {
        let mut book = self.book.lock().unwrap();
        book.pending.retain(|(_, t, _)| t.elapsed() < SLOT_TTL);
        book.served.retain(|(_, t, _)| t.elapsed() < RETAINED_TTL);
        if !retain {
            return self.frames.insert_with_policy(payload, false);
        }
        let (id, ticket) = if method == "render_view" {
            let slot = match &payload {
                FramePayload::Shm(lease) => Some(lease.slot()),
                _ => None,
            };
            let len = payload.len();
            let meta = (|| {
                let ring = params["_study_ring"].as_u64()?;
                let epoch = params["generation"].as_u64()?;
                if ring != book.ring
                    || epoch != book.epoch
                    || result["tier"] != "full"
                    || params["trace_id"] != result["trace_id"]
                    || params["generation"] != result["generation"]
                    || slot.is_none()
                {
                    return None;
                }
                shape(
                    &result["image"],
                    "color_space",
                    params["trace_id"].as_str()?,
                    ring,
                    epoch,
                )
            })();
            let Some(m) = meta else {
                return self.frames.insert_with_policy(payload, false);
            };
            match self.frames.try_insert_identified(payload, m.clone(), true) {
                Ok(id) => (id, Ticket::View(m.identity(id, slot, len))),
                Err((_, payload)) => return self.frames.insert_with_policy(payload, false),
            }
        } else {
            (
                self.frames.insert_with_policy(payload, false),
                Ticket::Auxiliary(None),
            )
        };
        if book.pending.len() == MAX_SLOTS {
            book.pending.pop_front();
        }
        book.pending.push_back((id, Instant::now(), ticket));
        id
    }

    pub fn take(&self, id: u64) -> Option<Vec<u8>> {
        let now = Instant::now();
        let bytes = self.frames.take(id)?;
        let auxiliary = self
            .book
            .lock()
            .unwrap()
            .pending
            .iter()
            .any(|(fid, _, t)| *fid == id && matches!(t, Ticket::Auxiliary(_)));
        // Same extra copy as baseline, outside the lock and only for auxiliary frames.
        let copy = auxiliary.then(|| bytes.clone());
        let mut book = self.book.lock().unwrap();
        if let Some(pos) = book.pending.iter().position(|item| item.0 == id) {
            let (_, _, mut ticket) = book.pending.remove(pos)?;
            if let Ticket::Auxiliary(saved) = &mut ticket {
                *saved = copy;
            }
            if book.served.len() == 2 {
                if let Some((old, _, _)) = book.served.pop_front() {
                    self.frames.invalidate(old);
                }
            }
            book.served.push_back((id, now, ticket));
        } else {
            self.frames.invalidate(id);
        }
        Some(bytes)
    }

    pub fn consume(&self, id: u64, metadata: &Value) -> Option<Saved> {
        let mut book = self.book.lock().unwrap();
        book.served.retain(|(_, t, _)| t.elapsed() < RETAINED_TTL);
        let pos = book.served.iter().position(|item| item.0 == id)?;
        match &book.served[pos].2 {
            Ticket::View(expected) => {
                let image = &metadata["image"];
                if image["tier"] != "full" {
                    return None;
                }
                let caller = shape(
                    image,
                    "colorSpace",
                    image["trace"]["id"].as_str()?,
                    book.ring,
                    book.epoch,
                )?;
                if caller.identity(id, expected.slot, expected.byte_len) != *expected {
                    return None;
                }
                let guard = self.frames.take_retained(expected)?;
                book.served.remove(pos);
                Some(Saved::View(guard))
            }
            Ticket::Auxiliary(_) => match book.served.remove(pos)?.2 {
                Ticket::Auxiliary(Some(bytes)) if metadata["image"]["trace"]["id"].is_null() => {
                    Some(Saved::Auxiliary(bytes))
                }
                _ => None,
            },
        }
    }
}
