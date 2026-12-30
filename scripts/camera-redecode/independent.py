"""Separate standard-library reader for the original C1-RAW-I1 receipts."""
import hashlib
import json
import math
from pathlib import Path
import struct
import sys

if not __debug__:
    raise RuntimeError("Run without -O")

H, EX, AU, OFF = "Sony ILCE-7M4", "sony_a7m4", "auto", "off"


def sha(x):
    return hashlib.sha256(x).hexdigest()


def unique(pairs):
    assert len(dict(pairs)) == len(pairs), "duplicate key"
    return dict(pairs)


def read(p):
    return json.loads(p.read_bytes(), object_pairs_hook=unique)


def trace(folder, n, mode):
    events = [r.split("|") for r in (folder / "route.txt").read_text().splitlines()]
    assert [e[0] for e in events] == [["open"], ["open", "promote"], ["open", "rebalance", "open"]][n]
    for j, event in enumerate(events):
        key = event[2]
        assert key in ({"0", "1"} if j == 2 else {"1"} if j == 0 else {"-1"})
        hint = H if key != "0" else ""
        selected = EX if mode == EX or (mode == AU and hint) else ""
        assert event[1:] == [str(1 + (j == 2)), key, hint, hint, mode, selected, "1", str(int(j < n))]
    raw = (folder / "tap.bin").read_bytes()
    magic, w, h, c, node, count, color, off, size = struct.unpack_from("<4s8I", raw)
    assert (magic, w, h, c, color, off, count) == (b"CB1T", 128, 96, 3, 1, int(mode == OFF), int(bool(selected)))
    k = 36 + size
    assert node in (1, 2) and raw[36:k] == hint.encode() and len(raw) == k + 180 + 294912 + 72
    base, eff, resp = (struct.unpack_from("<9d", raw, i) for i in (k, k+72, len(raw)-72))
    matrix = raw[k+144:k+180]
    assert all(map(math.isfinite, base + eff + resp)) and struct.pack("<9f", *eff) == matrix
    if count:
        for i in range(9):
            prod = sum(base[3*(i//3)+j] * resp[3*j+i%3] for j in range(3))
            assert math.isclose(prod, eff[i], abs_tol=1e-12, rel_tol=1e-12)
    else:
        assert not any(resp) and base == eff
    planes = raw[k+180:-72]
    for offset in [0, 147456]:
        rgb = list(struct.iter_unpack("<3f", planes[offset:offset+147456]))
        assert all(math.isfinite(x) for p in rgb for x in p) and any(r != g for r, g, b in rgb)
    return hint, selected, matrix, (base, node, sha(planes[:147456]), sha(planes[147456:]))


def check_host(d, n, mode, arm, sensors):
    status = read(d / "completion.json")
    assert status["exit"] == 0 and not status["errors"] and status["samples"]
    assert all(x["eof"] and not x["error_lines"] for x in status["streams"].values())
    assert not status["streams"]["stdout"]["tail_bytes"]
    for mem, swap, commit, rss, policy in status["samples"]:
        assert mem >= 6291456 and rss <= 2621440 and (policy != 2 or commit >= 6291456)
    rows = read(d / "rpc.json")
    assert [r["method"] for r in rows] == ["hello", "open", "get_params"] + ["redecode", "get_params"]*n + [
        "render_source", "render", "progress", "get_params", "close", "shutdown"]
    q = [r["params"] for r in rows]
    v = [r["reply"]["result"] for r in rows]
    assert all(r["reply"]["id"] == i and r["reply"]["ok"] is True for i, r in enumerate(rows, 1))
    assert v[0]["backend"]["api"] == "vulkan" and "llvmpipe" in v[0]["backend"]["device_name"].lower()
    assert all(p["session"] == v[1]["session"] for p in q[2:-1]) and v[-2:] == [{}, {}]
    assert q[1]["path"].endswith("/cam459/evidence/F01.dng")
    recipe = q[1]["params"]
    assert recipe["camera_ssf_profile"] == mode and "camera_model_hint" not in recipe
    assert (recipe["film_stock"], recipe["print_stock"], recipe["grain_seed"]) == ("kodak_vision3_50d", "kodak_2383", 12403)
    assert not any(recipe[k] for k in ["grain_active", "glare_active", "halation_active", "auto_exposure", "exposure_baseline_ev"])
    for j in range(n+1):
        i = 1+2*j
        half = j < n
        assert q[i]["process_version"] == 2 and q[i]["decode"] == dict(raw_mode="compatible16", half_size=half,
            white_balance={"mode": "as_shot"}, lens_correction=False, input_color_space_override="auto", color_calibration="decoder")
        r = v[i]
        assert r["session"] == v[1]["session"] and r["kind"] == "raw" and r["process_version"] == 2
        assert (r["width"], r["height"], r["full_resolution"]) == ((64, 48, False) if half else (128, 96, True))
        assert (r["metadata"]["make"], r["metadata"]["model"], r["metadata"]["orientation"]) == ("Sony", "ILCE-7M4", 1)
        assert not r["timings_ms"]["prefetch_hit"] and ("raw" in r["timings_ms"]) == (j != 1)
        assert r.get("bayer_reused") is (True if n == 1 and j else None)
        assert r["params"] == v[i+1]["params"] and recipe.items() <= r["params"].items() and "camera_model_hint" not in r["params"]
        if arm == "T":
            b = v[i+1]["b1"]
            assert b["revision"] == j and b["bayer_version"] == 2 and b["decode"]["half_size"] is half
            assert not any(b[k] for k in ["custom_white_balance", "lens_opcodes", "camera_profile_requested", "headroom"])
            if not half:
                sensors.add((tuple(b["wb"]), tuple(b["camera_to_output"]), b["restore"], b["color_calibration"]))
    src, img, pr = v[-6:-3]
    assert v[-7] == v[-3] and src["source"] == "decoded" and img["tier"] == "full" and not img["negative_was_cached"]
    assert pr["progress_id"] == img["engine_progress_id"] == q[-4]["engine_progress_id"] and pr["pct"] == 100
    assert not pr["memory_pressure_critical"] and "filming.expose.upsample" in pr["node_times"]
    for z, fmt, space in [(src, "rgba8", "sRGB"), (img, "rgba16", "ProPhoto RGB")]:
        im = z["image"]
        assert (im["width"], im["height"], im["format"], im["color_space"]) == (128, 96, fmt, space)
    if arm == "M":
        assert "b1" not in v[2] and not (d / "tap.bin").exists() and not (d / "route.txt").exists()
    return q[1]["path"]


def delta(a, b):
    change = peak = 0
    for x, y in zip(struct.iter_unpack("<4H", a), struct.iter_unpack("<4H", b), strict=True):
        assert x[3] == y[3]
        v = max(abs(x[i] - y[i]) for i in range(3))
        change += v > 0
        peak = max(peak, v)
    return [change, peak]


def audit(root):
    batch = (root / "batch.txt").read_text().splitlines()
    assert batch[1] == "1" and batch[3] == "6cd330c604047b94123ce07feadbc80a04c7751f"
    assert batch[5] == "073a7ad7195c9939ae7f5f52f26ca4d997377149"
    assert sha((root / "F01.dng").read_bytes()) == "2342cb6779445b2972b8a04bd57fcf44a1857646f75656e38904efb20d811825"
    m, t = [read(root / (a+".json")) for a in "MT"]
    assert m["host"] != t["host"] and m["resources"] == t["resources"] and m["resources"]
    for a, b in zip("MT", [m, t]):
        assert sha((root / (a+".commands")).read_bytes()) == b["commands"] == m["commands"]
    assert set(m["sources"]) == set(t["sources"])
    assert {p for p, v in m["sources"].items() if v != t["sources"][p]} == {
        "engine/src/pipeline/"+p for p in ["pipeline.cpp", "pipeline.hpp", "engine.cpp"]
    } | {"engine/host/session_handlers.cpp"}
    frames, observations, sources, paths, sensors = {}, {}, set(), set(), set()
    for arm in "MT":
        for route, n in [("A0", 0), ("A1", 1), ("A2", 2), ("repeat", 0)]:
            for mode in ([AU] if route == "repeat" else [OFF, EX, AU]):
                d = root / f"{arm}-{route}-{mode}"
                paths.add(check_host(d, n, mode, arm, sensors))
                source = (d / "render_source.bin").read_bytes()
                frame = (d / "render.bin").read_bytes()
                assert len(source) == 49152 and len(frame) == 98304
                sources.add(sha(source))
                key = (route, mode)
                if arm == "M":
                    frames[key] = frame
                else:
                    assert frame == frames[key], d
                    observations[key] = trace(d, n, mode)
    assert len(paths) == len(sensors) == len(sources) == len({x[3] for x in observations.values()}) == 1
    assert len(frames) == len(observations) == 10
    assert observations["repeat", AU] == observations["A0", AU] and frames["repeat", AU] == frames["A0", AU]
    assert len({observations["A2", k][0] for k in [EX, OFF, AU]}) == 1
    lost = not observations["A2", AU][0]
    for path in ["A0", "A1", "A2"]:
        for k in [EX, OFF, AU]:
            ref = OFF if k == OFF or (k == AU and path == "A2" and lost) else EX
            assert observations[path, k][1:] == observations["A0", ref][1:] and frames[path, k] == frames["A0", ref]
    effect = delta(frames["A0", AU], frames["A2", AU])
    control = delta(frames["A0", EX], frames["A0", OFF])
    separate = observations["A0", EX][2] != observations["A0", OFF][2] and control[0] > 0
    return dict(run=batch[0], hosts=20, identity="lost" if lost else "retained",
                pixel_effect=bool(lost and separate and effect == control), controls_separate=separate,
                A0_A1=delta(frames["A0", AU], frames["A1", AU]), A0_A2=effect, explicit_off=control,
                source=next(iter(sources)), inputs=observations["A0", AU][3][2:])


if __name__ == "__main__":
    print(json.dumps(audit(Path(sys.argv[1]))))
