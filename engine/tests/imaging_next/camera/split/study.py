"""Analyze a finished batch or replay the archived exposure and density planes without I/O to sources."""
from copy import deepcopy
import json
from pathlib import Path
import sys

import numpy as np

from inputs import ARMS, HERE, LIGHTS, binary, peak, read, scene, sources
from fixtures import canon, digest, need, put


def collect(root, external, previous):
    payload = sources(external, previous)
    pins = json.loads((root / "pins.json").read_bytes())
    need(pins["input"] == {k: digest(v) for k, v in payload.items()}, "input pins")
    for k, v in payload.items():
        need((root / k).read_bytes() == v, k)
    need(not (root / "render.err").read_bytes() and not (root / "fit.err").read_bytes(), "stderr")
    trace = (root / "render.ndjson").read_bytes()
    rows = [json.loads(line) for line in trace.splitlines()]
    need(len(rows) == 3, "coverage")
    work, targets, pair, diff = scene(root)
    need(peak(pair-read(root, "pair", 2, 81)) < 1e-12, "pair")
    need(peak(work-read(root, "work", 410, 3)) < 1e-12, "reconstruction")
    work = read(root, "accepted", 410, 3)
    need(binary(work) == (root / "work.f64").read_bytes(), "native input")
    bank = {}
    for i, r in enumerate(rows):
        arm, mode = ARMS[i], "sony_a7m4" if i == 1 else "off"
        path = root / arm / mode
        wire = r.pop("wire")
        need(wire.pop("camera_ssf_profile") == mode, "request")
        r["fixed"] = digest(canon(wire))
        for key, n in (("log", 81), ("sensitivity", 81), ("weights", 81), ("lut", 192**2),
                       ("raw", 410), ("cmy", 410)):
            data = read(path, key, n, 3)
            r[key] = digest(binary(data))
            if n == 410:
                bank[r[key]] = data.tolist()
    return {"pins": pins, "trace": digest(trace), "rows": rows, "planes": bank,
            "work": work.tolist(), "accepted": digest(binary(work)), "targets": targets,
            "fit": read(root, "camera", 3, 3).tolist(), "joint_diff": diff.tolist(),
            "pair_range": [float(pair.min()), float(pair.max())]}


def check_binding(data):
    reference = (HERE.parent / "resource/evidence.json").read_bytes()
    need(digest(reference) == "eb30733228d74a358212ee5590e0a196d3246eb03183de0345a51dbbb50d3431", "#604")
    first = json.loads(reference)["rows"][:2]
    rows, bank = data["rows"], data["planes"]
    need(len(rows) == 3 and len(bank) == 4, "coverage")
    for key, values in bank.items():
        a = np.asarray(values)
        need(a.shape == (410, 3) and np.isfinite(a).all() and digest(binary(a)) == key, "plane")
    for i, r in enumerate(rows):
        ref = first[int(i == 1)]
        need(r["root"] == ARMS[i] and (r["miss"], r["hit"]) == (int(i == 0), int(i != 0)), "order")
        for key in ("mode", "fixed", "selected", "calls", "products", "grid", "base", "adapt",
                    "effective", "window", "side", "log", "weights", "sensitivity", "lut",
                    "invalid_weights", "invalid_lut"):
            need(r[key] == ref[key], "native "+key)
        for k in ("raw", "cmy"):
            need(r[k] in bank and (i != 2 or r[k] == rows[0][k]), "restore")
    work = np.asarray(data["work"])
    need(digest(binary(work)) == data["accepted"] and work.shape == (410, 3)
         and np.isfinite(work).all() and work.min() >= 0, "route")
    return [work] + [np.asarray(bank[rows[i][key]]) for key in ("raw", "cmy") for i in (0, 1)]


def score(err):
    patch, channel = np.unravel_index(abs(err).argmax(), err.shape)
    return {"rms": float(np.sqrt(np.mean(err**2))), "peak": peak(err),
            "worst": str(patch+1)+"RGB"[channel]}


def split(planes, target, n):
    # One illuminant: ideal, reconstructed, then one R/B swap before the frozen matrix.
    ideal, camera = (planes[0][i:i+n] for i in (0, n))
    need(target.shape == (n, 3) and np.isfinite(target).all(), "target")
    need(peak(ideal[99:101]-np.array([[.18], [1]])) <= 1e-10 and
         peak(camera[99:101]-ideal[99:101]) <= 1e-10, "neutral input")
    swap = [peak(v[-1]-v[n]) for v in planes[:3]]
    need(swap[0] > 1e-5 and min(swap[1:]) > 1e-8, "channel sentinel")
    neutral = max(peak(v[i+99:i+101]-ref[99:101]) for ref, stage in
                  ((planes[1], planes[1:3]), (planes[3], planes[3:5])) for v in stage for i in (0, n))
    need(neutral <= 1e-10, "grey or white")
    values = []
    for plane in planes[1:3]:
        for i in (0, n):
            white = plane[i+100]
            need((white > 0).all(), "white")
            values.append(plane[i:i+n]/white)
    o, c, p, q = (v[:99] for v in values)
    t = target[:99]
    r, inc, d, x = o-t, c-o, p-o, (q-c)-(p-o)
    need(peak(q-t-r-inc-d-x) < 1e-12, "interaction")
    cross = float(2*np.mean(r*inc))
    need(abs(np.mean((c-t)**2)-np.mean(r**2)-np.mean(inc**2)-cross) < 1e-12, "cross")
    metrics = {k: score(v) for k, v in (("R", r), ("I", inc), ("D", d), ("X", x),
                                       ("C", c-t), ("P", p-t), ("Q", q-t))}
    metrics["cross"] = cross
    metrics["neutral"] = neutral
    metrics["swap"] = swap
    metrics["interaction"] = peak(x) > 1e-8
    metrics["input_rms"] = score((camera-ideal)[:99])["rms"]
    metrics["density_change"] = [peak(v[:99]-v[n:n+99]) for v in planes[3:5]]
    metrics["on_wins"] = all(metrics[a]["rms"] < metrics[b]["rms"] and
                             metrics[a]["peak"] <= metrics[b]["peak"]+1e-8
                             for a, b in (("Q", "C"), ("P", "R")))
    return metrics, values


def analyze(data):
    planes = check_binding(data)
    out = {}
    for name, start, n in (("A", 0, 103), ("B3", 207, 101)):
        t = np.asarray(data["targets"][name])
        m, v = split([a[start:start+2*n+1] for a in planes], t, n)
        out[name] = m
        if name == "A":
            diff = np.array(data["joint_diff"])
            need(diff.shape == (9,) and peak(t[101]-t[102]-diff[6:]) < 1e-12, "witness direction")
            gap = max(peak(arm[101]-arm[102]) for arm in v)
            low, high = data["pair_range"]
            out["witness"] = {"observer": peak(diff[:6]), "exposure": gap,
                              "red_gap": abs(float(diff[6])),
                              "passes": 0 <= low < high <= 1 and peak(diff[:6]) <= 1e-12
                              and gap <= 1e-10 and abs(float(diff[6])) > 1e-4}
    rms = [(out[k]["R"]["rms"], out[k]["I"]["rms"], out[k]["C"]["rms"]) for k in LIGHTS]
    if all(inc > 1.25*r and c > r for r, inc, c in rms):
        out["priority"] = "input"
    elif all(r > 1.25*inc for r, inc, c in rms):
        out["priority"] = "ideal-path"
    else:
        out["priority"] = "mixed"
    out["retain_on"] = all(out[k]["on_wins"] for k in LIGHTS)
    return out


def match(expected, actual):
    if isinstance(actual, dict):
        need(actual.keys() == expected.keys(), "keys")
        for k, v in actual.items():
            match(expected[k], v)
    elif isinstance(actual, list):
        for a, b in zip(expected, actual, strict=True):
            match(a, b)
    elif isinstance(actual, float):
        need(abs(actual-expected) <= 1e-12, "numeric replay")
    else:
        need(actual == expected, "decision")


def verify(data):
    match(data["result"], analyze(data))


def controls(data):
    def lose_interaction(bad):
        bad["result"]["A"]["X"]["rms"] = 0.

    def reverse_routes(bad):
        x = bad["work"]
        x[:103], x[103:206] = x[103:206], x[:103]
        bad["accepted"] = digest(binary(x))  # route error even with a consistent checksum

    def restore_active(bad):
        bad["rows"][2]["raw"] = bad["rows"][1]["raw"]

    def false_bypass(bad):
        bad["rows"][0]["products"] = 1

    for mutate in (lose_interaction, reverse_routes, restore_active, false_bypass):
        bad = deepcopy(data)
        mutate(bad)
        try:
            verify(bad)
        except ValueError:
            continue
        raise ValueError("missed "+mutate.__name__)


if __name__ == "__main__":
    if sys.argv[1:] == ["replay"]:
        archive = (HERE / "evidence.json").read_bytes()
        need(digest(archive) == "802fbcac6ce16e68dbc4b86b6d8463541c33076fcc12436b798af54397902cdc",
             "archived observation drift")
        data = json.loads(archive)
    elif len(sys.argv) == 5 and sys.argv[1] == "analyze":
        data = collect(*(Path(x) for x in sys.argv[2:]))
        data["result"] = analyze(data)
    else:
        raise SystemExit("replay | analyze CAPTURE CIE PREVIOUS")
    verify(data)
    controls(data)
    if sys.argv[1] == "analyze":
        put(Path(sys.argv[2]) / "evidence.json", canon(data)+b"\n")
    print(json.dumps(data["result"], indent=2))
    print("2 lights, 99 holdouts each, 410 inputs x 3, 4 mutations rejected")
