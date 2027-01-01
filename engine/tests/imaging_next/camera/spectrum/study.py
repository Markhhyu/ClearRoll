"""Analyze a single offline capture. Replay uses only derived observations and #604."""
from copy import deepcopy
import json
from pathlib import Path
import sys

import numpy as np

from spectra import ARMS, CAMERA, CIE, HERE, NM, files
from fixtures import FILM, MODES, canon, digest, inputs, need, put, source


def peak(v):
    return float(np.max(np.abs(v)))


def raw_bytes(v):
    return np.asarray(v, dtype="<f8").tobytes()


def read(path, name, size):
    a = np.fromfile(path / (name+".f64"), dtype="<f8").reshape(size, 3)
    need(np.isfinite(a).all(), name)
    return a


def comparison(a, b, axis):
    diff = np.abs(a/a.max(axis=axis) - b/b.max(axis=axis))
    return {"rms": np.sqrt((diff**2).mean(axis=0)).tolist(), "max": diff.max(axis=0).tolist(),
            "at_nm": NM[diff.argmax(axis=0)].tolist()}


def derive(root, external):
    payload = files(external)
    pins = json.loads((root / "pins.json").read_bytes())
    need(pins["input"] == {k: digest(v) for k, v in payload.items()}, "input pins")
    for k, v in payload.items():
        need(v == (root / k).read_bytes(), k)
    need(not (root / "trace.err").read_bytes(), "diagnostics")
    trace = (root / "trace.ndjson").read_bytes()
    rows = [json.loads(line) for line in trace.splitlines()]
    need(len(rows) == 12, "coverage")
    bank = {}
    for i, r in enumerate(rows):
        arm, mode = ARMS[i//2], MODES[i%2]
        need((r["root"], r["mode"]) == (arm, mode), "order")
        wire = r.pop("wire")
        need(wire.pop("camera_ssf_profile") == mode, "request")
        r["fixed"] = digest(canon(wire))
        path = root / arm / mode
        for k, n in (("log", 81), ("sensitivity", 81), ("weights", 81), ("lut", 192**2),
                     ("raw", 84), ("cmy", 84)):
            v = read(path, k, n)
            r[k] = digest(raw_bytes(v))
            if n == 84:
                bank[r[k]] = v.tolist()
        if i % 2 and arm not in ("original", "restore"):
            for k in ("generated", "used"):
                r[k] = digest(raw_bytes(read(root / arm, k, 81)))

    est = read(root / "witness", "generated", 81)
    wet = read(root / "measured", "curve", 81)
    need((est >= 0).all() and (est.max(axis=0) > 0).all(), "estimate")
    sensor = {}
    light = np.frombuffer(payload["d65.f64"], dtype="<f8")
    rho = np.frombuffer(payload["rho.f64"], dtype="<f8").reshape(15, 81)

    def response(v):
        return ((rho * light) @ v) / (light @ v)

    for name, values in (("estimate", est), ("weta", wet)):
        sensor[name] = {"hash": digest(raw_bytes(values)), "peak_nm": NM[values.argmax(axis=0)].tolist(),
                        "ratio": (values.max(axis=0)/values.max()).tolist(),
                        "d65": response(values).tolist()}
    mid = wet[1:-1] - (wet[2:]+wet[:-2])/2
    sensor["midpoints"] = int((np.max(abs(mid), axis=1) < 1e-12).sum())
    sensor["global"] = comparison(est, wet, None)
    sensor["channel"] = comparison(est, wet, 0)
    scene = read(root, "scene", 84)
    xyz = read(root, "cmf", 81) @ read(root, "inverse", 3).T
    need(np.array_equal(scene[:68], inputs()) and np.array_equal(scene[-1], np.ones(3))
         and peak(response(xyz) - scene[68:83]) < 1e-12, "holdout")
    film = read(root / "original" / "off", "sensitivity", 81)
    log = np.array(json.loads(source()[FILM])["data"]["log_sensitivity"])
    need(np.allclose(film, 10**log, rtol=1e-12, atol=0), "target")
    return {"camera": CAMERA, "cie": CIE, "pins": pins, "trace": digest(trace),
            "rows": rows, "planes": bank, "sensor": sensor, "scene": scene[68:].tolist(),
            "target": response(film).tolist()}


def score(v, target):
    err = abs(v[68:83]/v[-1] - target)
    patch, channel = np.unravel_index(err[:14].argmax(), (14, 3))
    return {"rmse": float(np.sqrt((err[:14]**2).mean())), "worst": peak(err[:14]),
            "patch": int(patch+1), "layer": "RGB"[channel], "skin": peak(err[14])}


def verify(data):
    baseline = (HERE.parent / "resource/evidence.json").read_bytes()
    need(digest(baseline) == "eb30733228d74a358212ee5590e0a196d3246eb03183de0345a51dbbb50d3431", "#604")
    first = json.loads(baseline)["rows"][:2]
    rows, sensor, bank = data["rows"], data["sensor"], data["planes"]
    pins = data["pins"]["input"]
    need(len(rows) == 12 and data["cie"] == CIE and data["camera"] == CAMERA, "coverage or source")
    need(sensor["weta"]["hash"] == pins["measured/curve.f64"], "measurement")
    for k, v in bank.items():
        a = np.asarray(v)
        need(a.shape == (84, 3) and np.isfinite(a).all() and digest(raw_bytes(a)) == k, "plane")

    def plane(i, key):
        return np.array(bank[rows[i][key]])

    for i, r in enumerate(rows):
        arm, mode = ARMS[i//2], MODES[i%2]
        active = i % 2
        native = arm in ("original", "restore")
        observed = active and not native
        need((r["root"], r["mode"], r["native"], r["visits"]) ==
             (arm, mode, native, int(observed)), "route")
        if observed:
            est = sensor["estimate"]["hash"]
            expected = est if arm == "witness" else pins[arm+"/curve.f64"]
            need(r["generated"] == est and r["used"] == expected, "injection")
        need((r["selected"], r["calls"], r["products"]) ==
             (mode if active else "", active, active), "selection")
        need((r["miss"], r["hit"]) == (int(i == 0), int(i != 0)), "cache")
        ref = first[active]
        for k in ("fixed", "grid", "base", "side", "window", "invalid_lut", "invalid_weights",
                  "lut", "log", "weights", "sensitivity"):
            need(r[k] == ref[k], k)
        b, a, m = (np.array(r[k]).reshape(3, 3) for k in ("base", "adapt", "effective"))
        need(peak(b @ a - m) < 1e-12 and peak((m-b) @ np.ones(3)) <= 1e-10, "matrix")
        if not active or native or arm == "witness":
            need(a.ravel().tolist() == ref["adapt"] and m.ravel().tolist() == ref["effective"], "baseline")
            for key in ("raw", "cmy"):
                need(r[key] == rows[active][key] and
                     digest(raw_bytes(plane(i, key)[:68])) == ref[key], "recovery")
        if active:
            need(peak(m-b) > 1e-8, "identity")
            for key in ("raw", "cmy"):
                need(peak((plane(i, key)-plane(0, key))[[65, 66, 67, 83]]) <= 1e-10, "grey")
    rgb = np.array(sensor["estimate"]["d65"]) - np.array(sensor["weta"]["d65"])
    need(max(sensor["channel"]["rms"]) > 0.02 and peak(rgb) > 0.01, "difference")
    need(rows[9]["used"] != rows[5]["used"] and
         peak(np.diff(np.array(sensor["weta"]["d65"])[:, [0, 2]], axis=1)) > 0.01, "swap")
    delta = {}
    for name, i, j in (("change", 5, 1), ("rescale", 7, 5), ("swap", 9, 5)):
        d = {k: peak(np.array(rows[i][k])-np.array(rows[j][k])) for k in ("effective", "adapt")}
        for key in ("raw", "cmy"):
            diff = plane(i, key) - plane(j, key)
            d[key] = peak(diff[:65])
            d[key+"_cie"] = peak(diff[68:83])
            d[key+"_neutral"] = peak(diff[[65, 66, 67, 83]])
        delta[name] = d
    need(max(delta["rescale"].values()) <= 1e-10, "scale")
    need(min(delta["change"][k] for k in ("effective", "raw", "cmy", "raw_cie", "cmy_cie")) > 1e-8,
         "no effect")
    target = np.asarray(data["target"])
    need(target.shape == (15, 3) and np.isfinite(target).all(), "target")
    off, old, new = (score(plane(i, "raw"), target) for i in (0, 1, 5))
    keep = all(new["rmse"] < ref["rmse"] and new["worst"] <= ref["worst"]+1e-8 and
               new["skin"] <= ref["skin"]+1e-8 for ref in (off, old))
    return {"camera_rgb_max": peak(rgb), "delta": delta, "off": off, "estimate": old,
            "measured": new, "keep_for_assessment": keep}


def controls(data):
    rows = data["rows"]
    for i, k, v in ((5, "used", rows[3]["generated"]), (5, "used", rows[9]["used"]),
                    (5, "products", 2), (4, "calls", 1), (5, "effective", rows[1]["effective"]),
                    (11, "raw", rows[5]["raw"]), (6, "cmy", rows[5]["cmy"])):
        bad = deepcopy(data)
        bad["rows"][i][k] = v
        try:
            verify(bad)
        except ValueError:
            continue
        raise ValueError(f"missed {i} {k}")


if __name__ == "__main__":
    if sys.argv[1:] == ["replay"]:
        archive = (HERE / "evidence.json").read_bytes()
        need(digest(archive) == "9b8ba049833bab4c1e72ccfa8438c5e750a7115210acb84faa73e8637e360a1a",
             "archived input and sensor summary")
        data = json.loads(archive)
    elif len(sys.argv) == 4 and sys.argv[1] == "analyze":
        data = derive(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        raise SystemExit("replay | analyze CAPTURE EXTERNAL")
    metrics = verify(data)
    controls(data)
    if sys.argv[1] == "analyze":
        data["metrics"] = metrics
        put(Path(sys.argv[2]) / "evidence.json", canon(data)+b"\n")
    else:
        for name in ("off", "estimate", "measured"):
            for k, v in metrics[name].items():
                old = data["metrics"][name][k]
                need(abs(v-old) < 1e-12 if isinstance(v, float) else v == old, "score")
        need(metrics["keep_for_assessment"] == data["metrics"]["keep_for_assessment"], "decision")
    print(json.dumps({k: v for k, v in data["sensor"].items() if k not in ("estimate", "weta")}))
    for name in ("estimate", "weta"):
        print(name, data["sensor"][name]["peak_nm"], data["sensor"][name]["ratio"])
    print(json.dumps(metrics, indent=2))
    print("12 rows, 7 receipt mutations rejected")
