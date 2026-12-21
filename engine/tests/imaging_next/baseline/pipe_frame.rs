// Only compiled in the disposable Tauri source copy or the standalone test crate.
use serde_json::{Value, json};
use std::sync::{
    Mutex,
    atomic::{AtomicU8, Ordering},
};

#[derive(Default)]
struct Slot(Option<(String, Value, Vec<u8>)>);
static CACHE: Mutex<Slot> = Mutex::new(Slot(None));
static MODE: AtomicU8 = AtomicU8::new(0);
static RECORD: Mutex<[[usize; 5]; 512]> = Mutex::new([[0; 5]; 512]);

pub fn clear() {
    if let Ok(mut c) = CACHE.lock() {
        c.0 = None;
    }
}

// Value equality alone loses object order and the sign of zero.
fn identical(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Object(x), Value::Object(y)) => {
            x.len() == y.len()
                && x.iter()
                    .zip(y)
                    .all(|((k, x), (l, y))| k == l && identical(x, y))
        }
        (Value::Array(x), Value::Array(y)) => {
            x.len() == y.len() && x.iter().zip(y).all(|(x, y)| identical(x, y))
        }
        (Value::Number(x), Value::Number(y)) if x.is_f64() => {
            y.is_f64() && x.as_f64().map(f64::to_bits) == y.as_f64().map(f64::to_bits)
        }
        _ => a == b,
    }
}

// Serialize the four containers on the path in their actual order. Every sibling
// (including geometry and all non-stroke layer fields) uses the ordinary encoder.
fn put(out: &mut Vec<u8>, v: &Value, path: &[&str], raw: &[u8]) -> Option<()> {
    if let Some((key, rest)) = path.split_first() {
        if *key == "0" {
            let [one] = v.as_array()?.as_slice() else {
                return None;
            };
            out.push(b'[');
            put(out, one, rest, raw)?;
            out.push(b']');
        } else {
            out.push(b'{');
            for (i, (k, x)) in v.as_object()?.iter().enumerate() {
                if i != 0 {
                    out.push(b',')
                }
                serde_json::to_writer(&mut *out, k).ok()?;
                out.push(b':');
                if k == key {
                    put(out, x, rest, raw)?
                } else {
                    serde_json::to_writer(&mut *out, x).ok()?
                }
            }
            out.push(b'}');
        }
    } else {
        out.extend_from_slice(raw)
    }
    Some(())
}

fn valid(v: &Value) -> bool {
    let Some(strokes) = v.as_array() else {
        return false;
    };
    let mut points = 0;
    let between = |n: &Value, lo, hi| n.as_f64().is_some_and(|x| x >= lo && x <= hi);
    !strokes.is_empty()
        && strokes.len() <= 128
        && strokes.iter().all(|s| {
            let Some(p) = s["points"].as_array() else {
                return false;
            };
            points += p.len();
            points <= 16384
                && (1..=4096).contains(&p.len())
                && s.as_object().is_some_and(|m| {
                    m.keys()
                        .all(|k| matches!(k.as_str(), "points" | "radius" | "feather" | "erase"))
                })
                && s.get("radius").is_none_or(|v| between(v, 0.0005, 0.5))
                && s.get("feather").is_none_or(|v| between(v, 0.01, 1.))
                && s.get("erase").is_none_or(Value::is_boolean)
                && p.iter().all(|xy| {
                    xy.as_array()
                        .is_some_and(|a| a.len() == 2 && a.iter().all(|x| between(x, 0., 1.)))
                })
        })
}

fn candidate(cache: &Mutex<Slot>, id: u32, p: &Value) -> Option<(Vec<u8>, usize, usize)> {
    let session = p["session"]
        .as_str()
        .filter(|s| !s.is_empty() && s.len() <= 256)?;
    let [layer] = p
        .pointer("/adjustments/localAdjustments")?
        .as_array()?
        .as_slice()
    else {
        return None;
    };
    if layer["kind"] != "subject"
        || layer.get("ref").is_some()
        || p["process_version"] != 2
        || !matches!(p["tier"].as_str(), Some("live" | "full"))
    {
        return None;
    }
    let v = &layer["strokes"];
    let strokes = v.as_array()?;
    if !(1..=128).contains(&strokes.len()) {
        return None;
    }
    let mut c = cache.lock().ok()?;
    let hit =
        c.0.as_ref()
            .is_some_and(|(s, x, _)| s == session && identical(x, v));
    if !hit {
        if !valid(v) {
            return None;
        }
        let bytes = serde_json::to_vec(v).ok()?;
        if bytes.len() > 1 << 20 {
            return None;
        }
        c.0 = Some((session.to_owned(), v.clone(), bytes));
    }
    let raw = &c.0.as_ref()?.2;
    let mut out = Vec::with_capacity(raw.len() + 8192);
    out.resize(8, 0);
    out.extend_from_slice(
        format!("{{\"id\":{id},\"method\":\"render_view\",\"params\":").as_bytes(),
    );
    put(
        &mut out,
        p,
        &["adjustments", "localAdjustments", "0", "strokes"],
        raw,
    )?;
    out.push(b'}');
    let len = u32::try_from(out.len() - 8).ok()?;
    out[..4].copy_from_slice(&len.to_le_bytes());
    Some((out, if hit { 2 } else { 1 }, raw.len()))
}

pub fn encode(
    id: u32,
    method: &str,
    p: &Value,
    payload: &[u8],
) -> (Vec<u8>, Option<(usize, usize, usize, usize)>) {
    let base = || crate::framing::encode(&json!({"id":id,"method":method,"params":p}), payload);
    let Some(i) = p
        .get("trace_id")
        .and_then(Value::as_str)
        .and_then(|s| s.strip_prefix("view-"))
        .and_then(|s| s.parse::<usize>().ok())
        .filter(|_| method == "render_view")
    else {
        return (base(), None);
    };
    let m = MODE.load(Ordering::Acquire);
    let (buf, tag, bytes) = if m & 1 != 0 {
        let test = if payload.is_empty() {
            candidate(&CACHE, id, p)
        } else {
            None
        };
        test.unwrap_or_else(|| (base(), 3, 0))
    } else {
        (base(), 0, 0)
    };
    let audit = if m & 2 == 0 {
        0
    } else if buf == base() {
        1
    } else {
        2
    };
    (buf, Some((i, tag, bytes, audit)))
}

pub fn sent(mark: Option<(usize, usize, usize, usize)>, n: usize) {
    if let Some((i, tag, bytes, audit)) = mark {
        let Ok(mut records) = RECORD.lock() else {
            return;
        };
        if let Some(row) = records.get_mut(i) {
            *row = [row[0] + 1, tag, n, bytes, audit]
        }
    }
}

#[cfg(not(test))]
#[tauri::command]
pub fn pipe_control(mode: u8, ids: Vec<usize>) -> Result<Vec<[usize; 5]>, String> {
    if std::env::var("CR_WIRE_RESEARCH").as_deref() != Ok("1")
        || std::env::var("CLEARROLL_TEST_BRIDGE").as_deref() != Ok("1")
    {
        return Err("disabled".into());
    }
    if mode > 4 || ids.len() > 512 || ids.iter().any(|i| *i >= 512) {
        return Err("control".into());
    }
    if mode < 4 {
        clear();
        MODE.store(mode, Ordering::Release);
    }
    let mut r = RECORD.lock().map_err(|_| "lock")?;
    ids.into_iter()
        .map(|i| {
            r.get_mut(i)
                .map(std::mem::take)
                .ok_or_else(|| "trace".to_owned())
        })
        .collect()
}
