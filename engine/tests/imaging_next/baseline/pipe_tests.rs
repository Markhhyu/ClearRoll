#[cfg(test)]
mod tests {
    use super::*;
    fn fixture(n: usize, k: usize) -> Value {
        let pen = json!({"radius":0.08,"feather":1,"points":vec![[0.125,0.25];k]});
        json!({"session":"a","trace_id":"view-6","process_version":2,"tier":"live","geometry":[1,2],"adjustments":{"localAdjustments":[{"kind":"subject","strokes":vec![pen;n]}]}})
    }
    fn verify(slot: &Mutex<Slot>, p: &Value, kind: usize) {
        let (raw, tag, _) = candidate(slot, 7, p).unwrap();
        assert_eq!(kind, tag);
        assert_eq!(
            raw,
            framing::encode(&json!({"id":7,"method":"render_view","params":p}), &[])
        );
    }
    #[test]
    fn mutation() {
        let c = Mutex::default();
        let mut p = fixture(2, 2);
        let a = p.clone();
        verify(&c, &p, 1);
        p["geometry"] = json!([2, 1]);
        verify(&c, &p, 2);
        let path = "/adjustments/localAdjustments/0/strokes";
        for z in [0.225, 0.325, 0., -0.] {
            p.pointer_mut(path).unwrap()[0]["points"][0][0] = json!(z);
            verify(&c, &p, 1);
        }
        p.pointer_mut(path).unwrap()[0]["points"]
            .as_array_mut()
            .unwrap()
            .reverse();
        verify(&c, &p, 1);
        p.pointer_mut(path)
            .unwrap()
            .as_array_mut()
            .unwrap()
            .reverse();
        verify(&c, &p, 1);
        verify(&c, &a, 1);
        verify(&c, &p, 1);
        p["session"] = json!("b");
        verify(&c, &p, 1);
        let layer = p["adjustments"]["localAdjustments"][0].clone();
        p["adjustments"]["localAdjustments"]
            .as_array_mut()
            .unwrap()
            .push(layer);
        assert!(candidate(&c, 7, &p).is_none());
    }
    #[test]
    fn simultaneous() {
        let c = std::sync::Arc::new(Mutex::default());
        std::thread::scope(|s| {
            for i in 0..8 {
                let slot = c.clone();
                s.spawn(move || {
                    let mut p = fixture(2, i + 1);
                    p["session"] = json!(i.to_string());
                    for id in 0..50 {
                        let (f, _, _) = candidate(&slot, id, &p).unwrap();
                        assert_eq!(
                            f,
                            framing::encode(
                                &json!({"id":id,"method":"render_view","params":p}),
                                &[]
                            )
                        );
                    }
                });
            }
        });
    }
    #[test]
    fn fallback() {
        MODE.store(3, Ordering::Release);
        let mut bad = fixture(1, 1);
        bad["adjustments"]["localAdjustments"][0]["strokes"][0]["extra"] = json!(true);
        for p in [
            bad,
            fixture(0, 0),
            fixture(129, 2),
            fixture(5, 4096),
            fixture(1, 4097),
        ] {
            let (_, m) = encode(7, "render_view", &p, &[]);
            assert_eq!(m, Some((6, 3, 0, 1)));
        }
        let p = fixture(4, 4096);
        assert_eq!(encode(7, "render_view", &p, &[7]).1, Some((6, 3, 0, 1)));
        for k in [1, 2, 1] {
            let (f, m) = encode(7, "render_view", &p, &[]);
            sent(m, f.len());
            assert_eq!(m.unwrap().1, k);
            assert_eq!(m.unwrap().3, 1);
            if k == 2 {
                clear()
            }
        }
        assert!(encode(7, "export_frame", &p, &[]).1.is_none());
    }
    #[test]
    fn bench() {
        let p = fixture(128, 64);
        let slot = Mutex::default();
        verify(&slot, &p, 1);
        let mut ns = [vec![], vec![]];
        for i in 0..32 {
            for mode in [i % 2, 1 - i % 2] {
                let start = std::time::Instant::now();
                let f = if mode == 0 {
                    framing::encode(&json!({"id":7,"method":"render_view","params":p}), &[])
                } else {
                    candidate(&slot, 7, &p).unwrap().0
                };
                ns[mode].push(start.elapsed().as_nanos());
                drop(std::hint::black_box(f));
            }
        }
        for x in &mut ns {
            x.sort()
        }
        let mid = |v: &[u128]| (v[15] + v[16]) / 2;
        println!("synthetic encode median ns {} {}", mid(&ns[0]), mid(&ns[1]));
        assert!(mid(&ns[1]) < mid(&ns[0]));
    }
}
