"""Single-variable white reference test on a new, pinned splib07a batch."""
from copy import deepcopy
import json
from pathlib import Path
import sys

import numpy as np

from study import binding, collect, compare, rms
from capture import FILES, HERE, capture, distinct, peak, selected, sources
from fixtures import canon, digest, need, put

NEW = {
    "Painted_Aluminum_GDS333_LgGr_ASDFRa_AREF": (19509, "2bfce21568e95e0ef4f638ec478701e5843c8a0a0ce52e902866c6428f4667cc"),
    "Plastic_Tarp_GDS340_Blu_Wovn_ASDFRa_AREF": (19811, "ef9d11d56f2382007add330d37ad937edf62b7802cea85e02c545fb99878a5de"),
    "Plywood_GDS365_Fresh_Pine_ASDFRa_AREF": (19883, "6e1bc3f2e6021a5e2cbec83c12bbe995962ab0e633b860f983a0300089542bc8"),
}
IDS = ("GDS333", "GDS340", "GDS365")
EPS = 1e-8
TOL = 1e-10


def inputs(folder, eighth, ninth, tenth):
    # Reuse the original axis, bandwidth and all 15 + 99 + 24 exclusion tests.
    files = {k: v for k, v in FILES.items() if v[0] in (23, 29)} | NEW
    payload = sources(folder, eighth, ninth, files=files)
    prior = np.stack(list(selected(tenth))[2:])
    distinct(np.frombuffer(payload["rho.f64"], dtype="<f8").reshape(7, 81)[:3], prior)
    return payload


def score(delta):
    i, c = np.unravel_index(np.argmax(abs(delta)), delta.shape)
    return {"rms": rms(delta), "peak": peak(delta), "worst": IDS[i]+"-"+"RGB"[c],
            "signed": delta.tolist()}


def winner(s):
    for a, b in (("off", "on"), ("on", "off")):
        if s[a]["rms"]+EPS < s[b]["rms"] and s[a]["peak"] <= s[b]["peak"]+EPS:
            return a
    return "mixed"


def substitute(bare, direct):
    # One OFF anchor per light and layer. Never fit a second scale to the ON arm.
    return bare * (direct / direct[0])


def diagnose(d, n, light):
    # Axis order: off/on, materials then grey/white (plus A pair), RGB.
    direct, native = d[:, 4], n[:, 4]
    need(np.min(direct) > 0 and np.min(native) > 0, "white")
    mapped = substitute(native[0], direct)
    need(np.array_equal(mapped[0], native[0]), "off anchor")
    need(peak(substitute(native[0], direct*[.71, 19, 2.3])-mapped) < 1e-12, "units")
    target = d[0, :3]/direct[0]
    need(peak(d[:, 3]/direct-.18) < TOL, "direct grey")
    out = {"direct_white": direct.tolist(), "target": target.tolist(),
           "raw_step": (n[1, :3]-n[0, :3]).tolist()}
    for key, b in (("native", native), ("mapped", mapped)):
        q = n/b[:, None, :]
        need(peak(q*b[:, None, :]-n) < 1e-12, "fixed numerator")
        s = {arm: score(q[i, :3]-target) for i, arm in enumerate(("off", "on"))}
        s.update(den=b.tolist(), relative=q.tolist(), winner=winner(s),
                 grey=peak(q[:, 3]-.18), white=peak(q[:, 4]-1))
        if key == "native":
            need(max(s["grey"], s["white"]) <= TOL, "native neutral")
        if light == "A":
            gap = (d[0, 5]-d[0, 6])/direct[0]
            s.update(direct_pair=gap.tolist(), pair=peak(q[:, 5]-q[:, 6]))
            need(abs(gap[0]+.09485580047472782) <= TOL and s["pair"] <= TOL, "pair")
        out[key] = s

    # Signed telescoping identity. Hold N_on fixed across the last two terms.
    material = (n[1, :3]-n[0, :3])/native[0]
    white = n[1, :3]*(1/native[1]-1/native[0])
    change = n[1, :3]*(1/mapped[1]-1/native[1])
    diff = n[1, :3]/mapped[1]-n[0, :3]/mapped[0]
    need(peak(material+white+change-diff) < 1e-12, "closure")
    out["steps"] = {k: a.tolist() for k, a in (
        ("numerator", material), ("native_white", white), ("reference", change),
        ("native_total", material+white), ("mapped_total", diff))}
    out["protected"] = (max(out["mapped"]["grey"], out["mapped"]["white"]) <= TOL and
                        all(out["mapped"][k]["peak"] <= out["native"][k]["peak"]+EPS
                            for k in ("off", "on")))
    check = (np.array(out["mapped"]["relative"])-np.array(out["native"]["relative"]))
    need(peak(check[0]) == 0 and peak(check[1, :3]-change) < 1e-12, "fixed reference")
    return out


def analyze(data):
    d, n, projection, _ = binding(data, IDS)
    history = (HERE / "evidence.json").read_bytes()
    need(digest(history) == "edb262617d4b1e9d3fe0d958c851b7f018e45b899cdf19f109f17cd844f293d3",
         "#607 baseline")
    old = json.loads(history)
    need(data["pins"]["input"]["rho.f64"] ==
         "817be4b0401d3f41e430d423053c39c25ee6152f78152806fc91c5fcf91a3e1c", "samples")
    need(data["trace"] == old["trace"], "setup")
    for x, y in zip(data["rows"], old["rows"], strict=True):
        need(x["lut"] == y["lut"] and x["weights"] == y["weights"] and
             x["raw"] != y["raw"], "batch isolation")
    out = {"projection": projection}
    for name, sl in (("D55", slice(5)), ("A", slice(5, 12))):
        out[name] = diagnose(d[:, sl], n[:, sl], name)
    out["interaction"] = (np.array(out["A"]["steps"]["reference"]) -
                          np.array(out["D55"]["steps"]["reference"])).tolist()
    old_order, new_order = [[out[k][key]["winner"] for k in ("D55", "A")]
                            for key in ("native", "mapped")]
    protected = all(out[k]["protected"] for k in ("D55", "A"))
    if old_order != ["off", "on"]:
        verdict = "not replicated"
    elif new_order == old_order:
        verdict = "insufficient"
    elif new_order[0] == new_order[1] != "mixed" and protected:
        verdict = "eligible for review"
    else:
        verdict = "sensitivity only"
    out.update(verdict=verdict, protected=protected)
    return out


def controls(data):
    for i in range(4):
        bad = deepcopy(data)
        if i == 0:
            # Corrupt the ON white while keeping the direct grey/white ratio intact.
            for j in (8, 9):
                bad["direct"][1][j][0] *= 1.1
        elif i == 1:
            bad["rows"][0]["weights"] = bad["rows"][1]["weights"]
        elif i == 2:
            bad["rows"][2]["raw"] = bad["rows"][1]["raw"]
        else:
            bad["samples"].reverse()
        try:
            compare(data["result"], analyze(bad))
        except ValueError:
            continue
        raise ValueError(f"missed mutation {i}")


def main(args):
    if len(args) == 7 and args[0] == "capture":
        capture(*(Path(x).resolve() for x in args[1:]), prepare=inputs)
        return
    if args == ["replay"]:
        archive = (HERE / "white.json").read_bytes()
        need(digest(archive) == "c461832f0ff4b22b09f716fa4a5da85f458889272ec9173f26aad8d798c5c651",
             "white archive drift")
        data = json.loads(archive)
    elif len(args) == 6 and args[0] == "analyze":
        data = collect(*map(Path, args[1:]), prepare=inputs, ids=IDS)
        data["result"] = analyze(data)
    else:
        raise SystemExit("replay | capture BUILD RUN SELECTED EIGHTH NINTH TENTH | "
                         "analyze RUN SELECTED EIGHTH NINTH TENTH")
    result = analyze(data)
    compare(data["result"], result)
    controls(data)
    if args[0] == "analyze":
        put(Path(args[1]) / "white.json", canon(data)+b"\n")
    for light in ("D55", "A"):
        for key in ("native", "mapped"):
            row = result[light][key]
            print(light, key, row["winner"], row["grey"], row["white"])
            for arm in ("off", "on"):
                print(arm, *(row[arm][k] for k in ("rms", "peak", "worst")))
    print(result["verdict"], "protected:", result["protected"], "4 mutations rejected")


if __name__ == "__main__":
    main(sys.argv[1:])
