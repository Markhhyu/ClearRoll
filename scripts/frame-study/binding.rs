// Adapter for the isolated single-open experiment. No extra wire fields.
// A view trace identifies an individual request, not a persistent cache key.
use crate::candidate::{CandidateTransport, ColorSpace, FrameKey, FrameMeta, PixelFormat, RetainedFrame};
use crate::frame_transport::FramePayload;
use serde_json::Value;

fn shape(image: &Value, color: &str, trace: &str, epoch: u64) -> Option<FrameMeta> {
    trace.strip_prefix("view-")?.parse::<u64>().ok()?;
    Some(FrameMeta {
        frame_key: FrameKey::new(trace.as_bytes()),
        ring_generation: 1, // exactly one foreground open in the isolated process
        epoch,
        width: image["width"].as_u64()?.try_into().ok()?,
        height: image["height"].as_u64()?.try_into().ok()?,
        format: PixelFormat::parse(image["format"].as_str()?)?,
        color_space: ColorSpace::parse(image[color].as_str()?)?,
    })
}

pub fn insert(
    frames: &CandidateTransport,
    payload: FramePayload,
    retain: bool,
    params: &Value,
    result: &Value,
) -> Option<u64> {
    let meta = (|| {
        if !retain || result["tier"] != "full" || params["trace_id"] != result["trace_id"]
            || params["generation"] != result["generation"] {
            return None;
        }
        shape(&result["image"], "color_space", result["trace_id"].as_str()?,
            result["generation"].as_u64()?)
    })();
    if let Some(m) = meta.filter(|m| m.validate(payload.len()).is_ok()) {
        // A rejected insert never returns bytes for a different request.
        return frames.insert_identified(payload, m, true).ok();
    }
    Some(frames.insert_with_policy(payload, false))
}

pub fn consume(frames: &CandidateTransport, id: u64, metadata: &Value) -> Option<RetainedFrame> {
    let ticket = frames.identity_of(id)?;
    let image = &metadata["image"];
    if image["tier"] != "full" {
        return None;
    }
    let caller = shape(image, "colorSpace", image["trace"]["id"].as_str()?, ticket.epoch)?;
    frames.take_retained(&caller.identity(id, ticket.slot, ticket.byte_len))
}
