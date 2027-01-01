"""Replay the 12-row contractions, direct integrals and signed factorial contrasts."""
from copy import deepcopy
import json
from pathlib import Path
import sys

import numpy as np

from capture import ARMS, HERE, binary, peak, read, sources
from fixtures import FILM, canon, digest, need, put, source

IDS = ("GDS371", "GDS376", "GDS525")
LIGHTS = ("D55", "A")


def collect(root, *external, prepare=sources, ids=IDS):
    payload = prepare(*external)
    pins = json.loads((root / "pins.json").read_bytes())
    need(pins["input"] == {k: digest(v) for k, v in payload.items()}, "pins")
    for key, value in payload.items():
        need((root / key).read_bytes() == value, key)
    need(not (root / "trace.err").read_bytes(), "diagnostics")
    trace = (root / "trace.ndjson").read_bytes()
    rows = [json.loads(line) for line in trace.splitlines()]
    need(len(rows) == 3, "coverage")
    planes = {}
    for arm, row in zip(ARMS, rows, strict=True):
        wire = row.pop("wire")
        need(wire.pop("camera_ssf_profile") == "off", "camera")
        row["fixed"] = digest(canon(wire))
        path = root / arm / "off"
        for k, n in (("log", 81), ("sensitivity", 81), ("weights", 81),
                     ("lut", 192**2), ("raw", 12), ("cmy", 12)):
            x = read(path, k, n, 3)
            row[k] = digest(binary(x))
            if k in ("raw", "cmy", "weights"):
                planes[row[k]] = x.tolist()

    scene = read(root, "work", 12, 3)
    rho, cmf = read(root, "rho", 7, 81), read(root, "cmf", 81, 3)
    powers = []
    for name, i, n in (("D55", 0, 5), ("A", 5, 7)):
        light = read(root, name, 81)
        p = light*rho[:n]
        rgb = p @ cmf @ read(root, name+"inv", 3, 3).T
        need(peak(rgb/rgb[4]-scene[i:i+n]) < 1e-12, "observer")
        powers.append(p)
    unwindowed = np.array(planes[rows[1]["weights"]])
    expected = 10**np.array(json.loads(source()[FILM])["data"]["log_sensitivity"])
    need(np.allclose(unwindowed, expected, rtol=1e-12, atol=0), "50D reference")
    direct = [(np.vstack(powers) @ np.array(planes[r["weights"]])).tolist() for r in rows[1::-1]]
    return {"pins": pins, "trace": digest(trace), "rows": rows, "planes": planes,
            "work": scene.tolist(), "spectra": read(root, "spectra", 12, 81).tolist(),
            "direct": direct, "samples": list(ids)}


def binding(data, ids=IDS):
    baseline = (HERE.parent / "resource/evidence.json").read_bytes()
    need(digest(baseline) == "eb30733228d74a358212ee5590e0a196d3246eb03183de0345a51dbbb50d3431", "#604")
    ref = json.loads(baseline)["rows"][0]
    rows = data["rows"]
    need(len(rows) == 3 and data["samples"] == list(ids), "batch")
    for k, v in data["planes"].items():
        need(digest(binary(v)) == k and np.isfinite(v).all(), "plane")
    for i, r in enumerate(rows):
        need((r["root"], r["window"], r["hit"], r["miss"]) ==
             (ARMS[i], i != 1, int(i == 2), int(i != 2)), "arm")
        for key in ("mode", "fixed", "selected", "calls", "products", "grid", "base", "adapt",
                    "effective", "side", "log", "sensitivity", "invalid_lut", "invalid_weights"):
            need(r[key] == ref[key], key)
        for k in ("lut", "weights"):
            need((r[k] == ref[k]) == (i != 1), "window binding")
        need(np.shape(data["planes"][r["cmy"]]) == (12, 3), "density")
    need(rows[1]["weights"] == ref["sensitivity"], "bare")
    need(all(rows[0][k] == rows[2][k] for k in ("raw", "cmy", "lut", "weights")), "restore")
    work = np.asarray(data["work"])
    need(work.shape == (12, 3) and np.isfinite(work).all() and work.min() >= 0 and
         peak(work[[3, 4, 8, 9]]-np.array([[.18], [1], [.18], [1]])) < 1e-10, "scene")

    def stack(k):
        return np.array([data["planes"][r[k]] for r in rows[1::-1]])

    y, weights = stack("raw"), stack("weights")
    d, spectra = np.array(data["direct"]), np.array(data["spectra"])
    need(y.shape == d.shape == (2, 12, 3) and weights.shape == (2, 81, 3) and
         spectra.shape == (12, 81) and np.isfinite(d).all(), "shape")
    residual = [peak(spectra @ w - v) for w, v in zip(weights, y, strict=True)]
    need(max(residual) <= 1e-10, "spectral closure")
    white = peak(d[1, 4]/d[0, 4]-1)
    need(white <= 1e-10, "reference white")
    return d, y, residual, white


def rms(x):
    return float(np.sqrt(np.mean(x*x)))


def analyze(data):
    d, y, residual, white = binding(data)
    levels, out = {}, {"projection_error": residual, "D55_white_drift": white}
    for name, start, end in (("D55", 0, 5), ("A", 5, 12)):
        # path × window × patch × layer. Before normalization keep all numerators and whites.
        v = np.stack((d[:, start:end], y[:, start:end]))
        den = v[:, :, 4:5, :]
        need((den > 0).all(), "zero white")
        rel = v/den
        need(peak(rel[:, :, 3]-.18) <= 1e-10 and peak(rel[:, :, 4]-1) <= 1e-10, "neutral")
        if name == "A":
            pair = rel[:, :, 5]-rel[:, :, 6]
            gap = abs(float(pair[0, 0, 0]))
            need(gap > .09 and abs(gap-.09485580047472782) < 1e-10 and
                 peak(pair[1]) <= 1e-10, "metamer")
            out["pair"] = pair.tolist()
        levels[name] = rel[:, :, :3]
        off, on = (rel[1, i, :3]-rel[0, 0, :3] for i in range(2))
        out[name] = {"den": den[:, :, 0].tolist(), "off": [rms(off), peak(off)],
                     "on": [rms(on), peak(on)], "off_wins": rms(off) < rms(on) and
                     peak(off) <= peak(on)+1e-8, "neutral": peak(rel[:, :, 3]-.18)}

    f, a = levels["D55"], levels["A"]
    # Δ = A minus D55, native minus direct and on minus off, respectively.
    l = f[0, 0]-a[0, 0]
    r = f[1, 0]-f[0, 0]
    inc = a[1, 0]-f[1, 0]
    w = a[1, 1]-a[1, 0]
    total = a[1, 1]-a[0, 0]
    need(peak(total-l-r-inc-w) < 1e-12, "ledger")
    df, da = f[:, 1]-f[:, 0], a[:, 1]-a[:, 0]
    triple = (da[1]-da[0])-(df[1]-df[0])
    terms = {"L": l, "R": r, "I": inc, "W": w, "total": total, "D55_direct_window": df[0],
             "D55_native_window": df[1], "A_direct_window": da[0],
             "path_light_off": inc+l, "path_light_on": (a[1, 1]-a[0, 1])-(f[1, 1]-f[0, 1]),
             "path_window_D55": df[1]-df[0], "path_window_A": da[1]-da[0],
             "light_window_direct": da[0]-df[0], "light_window_native": da[1]-df[1],
             "triple": triple}
    need(peak(terms["path_light_on"]-terms["path_light_off"]-triple) < 1e-12, "interaction")
    out["terms"] = {k: {"signed": v.tolist(), "rms": rms(v), "peak": peak(v),
                        "by_sample": [rms(p) for p in v]} for k, v in terms.items()}
    out["triple_detected"] = peak(triple) > 1e-8
    out["priority"] = "mixed"
    for key, other in (("L", "R"), ("R", "L")):
        x, z = terms[key], terms[other]
        if rms(x) > 1.25*rms(z) and sum(rms(x[j]) > rms(z[j]) for j in range(3)) >= 2:
            out["priority"] = key
            out["larger_terms"] = [k for k in ("I", "W") if rms(terms[k]) > rms(x)]
    out["consider_off"] = all(out[k]["off_wins"] for k in LIGHTS)
    return out


def white_terms(data):
    """Post-hoc diagnostic only. Hold one factor at its window-off value, retain the product."""
    direct, native, _, _ = binding(data)
    details = {}
    for name, start in (("D55", 0), ("A", 5)):
        for label, plane in (("direct", direct), ("native", native)):
            n0, n1 = plane[:, start:start+3]
            b0, b1 = plane[:, start+4]
            delta = 1/b1-1/b0
            u, v, x = (n1-n0)/b0, n0*delta, (n1-n0)*delta
            need(peak(n1/b1-n0/b0-u-v-x) < 1e-12, "ratio closure")
            details[name+"_"+label] = {
                "white_relative_change": (b1/b0-1).tolist(),
                "terms": {key: [rms(a), a.tolist()] for key, a in
                          (("numerator", u), ("denominator", v), ("product", x))}}
    return details


def compare(a, b):
    if isinstance(b, dict):
        need(a.keys() == b.keys(), "keys")
        for k in b:
            compare(a[k], b[k])
    elif isinstance(b, list):
        for expected, actual in zip(a, b, strict=True):
            compare(expected, actual)
    elif isinstance(b, float):
        need(abs(a-b) <= 1e-12, "replay")
    else:
        need(a == b, "decision")


def controls(data):
    for k in range(4):
        bad = deepcopy(data)
        if k == 0:
            bad["rows"][1]["window"] = True
        elif k == 1:
            bad["direct"][0][9] = bad["direct"][0][4]
        elif k == 2:
            for arm in bad["direct"]:
                arm[:5], arm[5:10] = arm[5:10], arm[:5]
        else:
            bad["rows"][2]["raw"] = bad["rows"][1]["raw"]
        try:
            compare(data["result"], analyze(bad))
        except ValueError:
            continue
        raise ValueError(f"missed {k}")


if __name__ == "__main__":
    if sys.argv[1:] == ["replay"]:
        archive = (HERE / "evidence.json").read_bytes()
        need(digest(archive) == "edb262617d4b1e9d3fe0d958c851b7f018e45b899cdf19f109f17cd844f293d3",
             "observation drift")
        data = json.loads(archive)
    elif len(sys.argv) == 6 and sys.argv[1] == "analyze":
        data = collect(*(Path(x) for x in sys.argv[2:]))
        data["result"] = analyze(data)
    else:
        raise SystemExit("replay | analyze CAPTURE SELECTED EIGHTH NINTH")
    result = analyze(data)
    compare(data["result"], result)
    controls(data)
    if sys.argv[1] == "analyze":
        put(Path(sys.argv[2]) / "evidence.json", canon(data)+b"\n")
    print(json.dumps({k: v for k, v in result.items() if k != "terms"}))
    print(json.dumps({k: [v["rms"], v["peak"], v["by_sample"]] for k, v in result["terms"].items()}))
    print(json.dumps(white_terms(data)))
    print("3 arms x 12 inputs, 4 mutations rejected")
