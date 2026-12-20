// Compiled only into the external experimental Tauri copy. No host extension.
use serde_json::Value;
use std::sync::{Arc, Mutex};

const BAD: &str = "bad_request";
const MISS: &str = "wire_missing";
const CAP: usize = 1 << 20;

struct Entry {
    id: String,
    session: String,
    strokes: Arc<Value>,
}

#[derive(Default)]
struct Cache {
    entry: Option<Entry>,
    last: u64,
    counts: [u64; 4], // registrations, hits, misses, replacements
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
        && serde_json::to_vec(v).is_ok_and(|a| a.len() <= CAP)
}

fn restore(
    cache: &Mutex<Cache>,
    p: &mut Value,
    id: String,
    serial: u64,
    register: bool,
) -> Result<(), &'static str> {
    let session = p["session"]
        .as_str()
        .filter(|s| !s.is_empty() && s.len() <= 256)
        .ok_or(BAD)?
        .to_owned();
    if serial == 0
        || id.len() != 32
        || !id.bytes().all(|b| b.is_ascii_hexdigit())
        || p["process_version"] != 2
        || !matches!(p["tier"].as_str(), Some("live" | "full"))
        || !p["trace_id"].is_string()
    {
        return Err(BAD);
    }
    let layers = p
        .pointer_mut("/adjustments/localAdjustments")
        .and_then(Value::as_array_mut)
        .ok_or(BAD)?;
    let layer = layers
        .first_mut()
        .filter(|l| l["kind"] == "subject" && l.get("ref").is_none())
        .ok_or(BAD)?;
    if register {
        if !valid(&layer["strokes"]) {
            return Err(BAD);
        }
        let entry = Entry {
            id,
            session,
            strokes: Arc::new(layer["strokes"].clone()),
        };
        let old = {
            let mut c = cache.lock().map_err(|_| BAD)?;
            if serial <= c.last {
                c.counts[2] += 1;
                return Err(MISS);
            }
            c.last = serial;
            c.counts[0] += 1;
            if c.entry.is_some() {
                c.counts[3] += 1;
            }
            c.entry.replace(entry)
        };
        drop(old);
    } else {
        if layer.get("strokes") != Some(&Value::Null) {
            return Err(BAD);
        }
        let strokes = {
            let mut c = cache.lock().map_err(|_| BAD)?;
            let Some(e) = c
                .entry
                .as_ref()
                .filter(|e| c.last == serial && e.id == id && e.session == session)
            else {
                c.counts[2] += 1;
                return Err(MISS);
            };
            let strokes = Arc::clone(&e.strokes);
            c.counts[1] += 1;
            strokes
        };
        layer["strokes"] = (*strokes).clone();
    }
    Ok(())
}

#[cfg(not(test))]
pub mod desktop {
    use super::*;
    use std::sync::LazyLock;
    use tauri::{State, ipc::Response};
    static CACHE: LazyLock<Mutex<Cache>> = LazyLock::new(Default::default);
    pub fn clear() {
        if let Ok(mut c) = CACHE.lock() {
            c.entry = None;
        }
    }
    fn enabled() -> bool {
        static ON: LazyLock<bool> = LazyLock::new(|| {
            std::env::var("CLEARROLL_TEST_BRIDGE").as_deref() == Ok("1")
                && std::env::var("CR_WIRE_RESEARCH").as_deref() == Ok("1")
        });
        *ON
    }
    #[tauri::command]
    pub async fn wire_view(
        state: State<'_, crate::AppState>,
        method: String,
        mut params: Value,
        timeout_ms: Option<u64>,
        id: String,
        serial: u64,
        register: bool,
    ) -> Result<Response, String> {
        if !enabled() {
            return Err("wire_disabled".into());
        }
        if method != "render_view" {
            return Err(BAD.into());
        }
        restore(&CACHE, &mut params, id, serial, register)?;
        crate::host_request(state, method, params, timeout_ms).await
    }

    // Out of band. Destructive clear is for the missing-reference control only.
    #[tauri::command]
    pub fn wire_snapshot(reset: bool, audit: bool) -> Result<Value, String> {
        if !enabled() {
            return Err(BAD.into());
        }
        let c = CACHE.lock().map_err(|_| BAD)?;
        let strokes = if audit {
            c.entry.as_ref().map(|e| e.strokes.as_ref())
        } else {
            None
        };
        let result = serde_json::json!({"counts":c.counts,"strokes":strokes,"bytes":tauri::ipc::wire_read()});
        drop(c);
        if reset {
            clear()
        }
        Ok(result)
    }
}
#[cfg(not(test))]
pub use desktop::*;

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    fn value() -> Value {
        json!({"session":"s","trace_id":"view-1","process_version":2,"tier":"live",
        "adjustments":{"localAdjustments":[{"kind":"subject","strokes":[
        {"points":[[0.2,0.3]],"radius":0.05,"feather":1,"erase":false}
        ]}]}})
    }
    #[test]
    fn lease() {
        assert!(valid(&json!([{"points":[[0.4,0.8]]}])));
        assert!(!valid(&json!([{"points":[[0.4,0.8]],"radius":null}])));
        let c = Mutex::new(Cache::default());
        let run = |v: &mut Value, n, inline| restore(&c, v, "a".repeat(32), n, inline);
        let mut v = value();
        assert_eq!(run(&mut v, 1, false), Err(BAD));
        run(&mut v, 1, true).unwrap();
        let mut q = v.clone();
        q["adjustments"]["localAdjustments"][0]["strokes"] = Value::Null;
        let mut other = q.clone();
        other["session"] = json!("t");
        assert_eq!(run(&mut other, 1, false), Err(MISS));
        let mut copy = q.clone();
        run(&mut copy, 1, false).unwrap();
        assert_eq!(copy, v);
        for i in 2..11 {
            v["adjustments"]["localAdjustments"][0]["strokes"][0]["radius"] =
                json!(0.01 * i as f64);
            run(&mut v, i, true).unwrap();
        }
        assert_eq!(run(&mut q, 1, false), Err(MISS));
        assert_eq!(run(&mut v, 1, true), Err(MISS));
        assert_eq!(c.lock().unwrap().counts, [10, 1, 3, 9]);
        assert_eq!(restore(&c, &mut q, String::new(), 10, false), Err(BAD));
        let a = &mut v["adjustments"]["localAdjustments"][0]["strokes"];
        let s = a[0].clone();
        for n in [0, 129] {
            assert!(!valid(&json!(vec![s.clone(); n])))
        }
        for n in [0, 4097] {
            a[0]["points"] = json!(vec![[0, 0]; n]);
            assert!(!valid(a))
        }
        a[0]["points"] = json!(vec![[0, 0]; 4096]);
        assert!(valid(a));
        assert!(!valid(&json!(vec![a[0].clone(); 5])));
    }
}
