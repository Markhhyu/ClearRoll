"""RAW-02L: signed CPU minus device residuals on an already registered H/K pair.

decompose() keeps point arrays in memory for local inspection. Only summarize()
and analyze() return aggregate reports. No file I/O on measured data, no fit.
"""
from itertools import product
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "raw02i"))
import raw02i_diagnostics as d
from synthetic_grid import require
from raw02h_replay import replay, sample
from raw02h_evidence import scan


H_SHA = "b62650ec01430f17755467b602f6cf10fb887666dbf358f386e7586bb2225d26"
K_SHA = "bed1585db4befc747a7651ab4d161e14c457e23b759fd53159ab4b9badf99bac"
F32 = np.dtype("<f4")
PAPER, STRICT, XYZ, Q, REF = 1e-5, 2e-6, 1e-6, 1e-5, 2e-5
TERMS = ("positive", "coordinate", "sampler", "trace")
RESTARTS = ("total", "from_positive", "from_q")


def _same(a, b):
    return a.shape == b.shape and a.dtype == b.dtype and a.tobytes() == b.tobytes()


def _validate(h, k, old, new, constants):
    # Headers and actual device bindings are checked by the capture owner.
    with d.SOURCE.open("rb") as f:
        header = f.read(28)
    for vol, pin in ((old, H_SHA), (new, K_SHA)):
        require(isinstance(vol, np.ndarray) and vol.shape == (65, 65, 65, 3)
                and vol.dtype == F32 and d.digest(header+vol.tobytes()) == pin, "LUT identity")
    expected = d.constants()
    require(constants.keys() == expected.keys() and all(
        isinstance(constants[key], np.ndarray) and _same(constants[key], ref)
        for key, ref in expected.items()), "constant identity")
    required = ("negative", "positive", "q", "trace_paper", "paper", "xyz")
    optional = ("a", "v", "raw", "clamped", "frac", "cell", "outside", "indices")
    require(all(field in h and field in k for field in required), "missing paired stages")
    require(all((field in h) == (field in k) for field in optional), "asymmetric stages")
    require(isinstance(h["q"], np.ndarray) and h["q"].ndim == 2 and len(h["q"]), "empty grid")
    n = len(h["q"])
    for key in (*required, *optional):
        if key not in h:
            continue
        for obs in (h, k):
            x = obs[key]
            require(isinstance(x, np.ndarray), "missing array "+key)
            if key == "indices":
                require(x.shape == (n,) and x.dtype.kind in "iu" and x.min() >= 0 and
                        len(np.unique(x)) == n, "bad registration")
                continue
            valid = (x.dtype.kind in "iu" if key == "cell" else
                     x.dtype == np.bool_ if key == "outside" else x.dtype == F32)
            require(x.shape == (n, 3) and valid and np.isfinite(x).all(), "invalid stage "+key)
        if key not in ("trace_paper", "paper", "xyz"):
            require(_same(h[key], k[key]), "paired upstream drift "+key)
    q = h["q"]
    require(q.min() >= 0 and q.max() <= 64, "device q out of domain")
    if "raw" in h:
        require(np.array_equal(np.clip(h["raw"], 0, 1)*64, q), "raw/q mismatch")
    if "outside" in h:
        require("raw" in h and np.array_equal(h["outside"], (h["raw"] < 0) | (h["raw"] > 1)),
                "outside mismatch")
    for key, value in (("clamped", q/64), ("cell", np.floor(q)), ("frac", q-np.floor(q))):
        if key in h:
            require(np.array_equal(h[key], value), "device "+key+" mismatch")
    return (old.view("<u4") != new.view("<u4")).any(axis=3)


def _corners(q):
    # Direct grid units. At 64 use the upper face of cell 63, without ever
    # synthesizing a log-positive vector from the measured coordinates.
    q = q.astype(float)
    cell = np.minimum(q.astype(np.int64), 63)
    frac = q-cell
    for offset in product((0, 1), repeat=3):
        yield tuple((cell+offset).T), np.where(offset, frac, 1-frac).prod(axis=1)


def _paper64(q, volume):
    """Independent FP64 weighted sum, not the shader's nested FP32 lerps."""
    result = np.zeros(q.shape, float)
    for corner, weight in _corners(q):
        result += weight[:, None] * volume[corner]
    return result


def _scan64(paper, constants):
    # Only the double-precision reference uses bounded spectral work buffers.
    chd = constants["scan_chd"].astype(float).reshape(81, 3)
    ixs = constants["scan_ixs"].astype(float).reshape(81, 3)
    ep = constants["scan_ep"]
    result = np.empty_like(paper)
    for start in range(0, len(paper), 4096):
        part = slice(start, start+4096)
        density = paper[part] @ chd.T + constants["scan_base"]
        xyz = np.power(10., -density) @ ixs
        result[part] = np.maximum(0, xyz*ep[:3] + ep[3:]) + 1e-10
    return result


def _weight(q, touched):
    total = np.zeros(len(q), float)
    for corner, weight in _corners(q):
        total += weight * touched[corner]
    return total


def _minus(x, y):
    return np.subtract(x, y, dtype=np.float64)


def _terms(a, b, c, t, p, ref, observed=None):
    # A -> B replaces CPU recovered positive, B -> C replaces grid positioning,
    # C -> T replaces interpolation, T -> P bridges the separate diagnostic
    # dispatch to the original paper. Only XYZ has a final scanner term.
    end = p if observed is None else observed
    out = dict(positive=_minus(a, b), coordinate=_minus(b, c), sampler=_minus(c, t),
               trace=_minus(t, p), total=_minus(a, end), from_positive=_minus(b, end),
               from_q=_minus(c, end), fp32_minus_fp64=_minus(c, ref),
               fp64_minus_trace=_minus(ref, t))
    if observed is not None:
        out["scan"] = _minus(p, observed)
    return out


def _arm(cpu, pos, fixed, observed, volume, constants):
    nodes = (cpu["paper"], pos["paper"], fixed["paper"],
             observed["trace_paper"], observed["paper"])
    xyz = [scan(p, constants) for p in nodes]
    ref = _paper64(observed["q"], volume)
    paper = _terms(*nodes, ref)
    light = _terms(*xyz, _scan64(ref, constants), observed["xyz"])
    # Retain the original positive-input FP32/64 comparisons separately.
    # Neither substitutes for interpolation at the exact measured q.
    for name, value, p32, x32 in (("cpu", cpu["positive"], nodes[0], xyz[0]),
                                  ("positive", observed["positive"], nodes[1], xyz[1])):
        q = np.clip((value.astype(float)-constants["lo"])*constants["inv_span"], 0, 1)*64
        p64 = _paper64(q, volume)
        paper[name+"_fp32_minus_fp64"] = _minus(p32, p64)
        light[name+"_fp32_minus_fp64"] = _minus(x32, _scan64(p64, constants))
    return dict(paper=paper, xyz=light)


def _pairs(before, after):
    return dict(introduced=after & ~before, persistent=after & before,
                resolved=before & ~after, neither=~before & ~after)


def _strict(x, name):
    h, k = [abs(x[tag]["paper"][name]) > STRICT for tag in ("H", "K")]
    return _pairs(h.any(axis=1), k.any(axis=1)), _pairs(h, k)


def decompose(h, k, old, new, constants):
    """Return local arrays only. Call with entire original batches, in acquisition order.

    h and k carry aligned (N,3) FP32 negative, positive, q, trace_paper,
    paper and xyz. Supply matching unique integer indices if available.
    Registration, probe noninterference and actual device identity are external.
    """
    touched = _validate(h, k, old, new, constants)
    x = dict(n=len(h["q"]), registered_indices="indices" in h)
    # Never concatenate arms, subset to failures or re-batch CPU replay: the
    # original arithmetic and full batch shape define strict membership.
    for tag, obs, volume in (("H", h, old), ("K", k, new)):
        cpu = replay(obs["negative"], constants, volume)
        pos = sample(obs["positive"], constants, volume)
        fixed = sample(obs["q"], d.UNITS, volume)
        require(_same(fixed["q"], obs["q"]), "fixed q changed")
        upstream = {key: cpu[key] for key in ("a", "v", "positive")}
        for name, path in (("cpu", cpu), ("positive", pos), ("q", fixed)):
            for key in ("raw", "clamped", "outside", "q", "cell", "frac"):
                upstream[name+"/"+key] = path[key]
        if tag == "H":
            baseline = upstream
            x["upstream"] = {key: _minus(cpu[key], h[key]) for key in
                             ("a", "v", "positive", "raw", "clamped", "q") if key in h}
            x["q_error"] = x["upstream"]["q"]
            x["positive_error"] = x["upstream"]["positive"]
            x["restart_q_error"] = _minus(pos["q"], h["q"])
            x["recovery_q_error"] = _minus(cpu["q"], pos["q"])
            x["same_recovery_cell"] = (cpu["cell"] == pos["cell"]).all(axis=1)
            x["same_cell"] = (cpu["cell"] == fixed["cell"]).all(axis=1)
            x["outside"] = None
            if "raw" in h:
                device = (h["raw"] < 0) | (h["raw"] > 1)
                different = cpu["outside"] != device
                x["outside"] = dict(cpu_points=int(cpu["outside"].any(axis=1).sum()),
                                    device_points=int(device.any(axis=1).sum()),
                                    different_points=int(different.any(axis=1).sum()),
                                    different_channels=int(different.sum()))
            x["same_positive_cell"] = (pos["cell"] == fixed["cell"]).all(axis=1)
            x["weight"] = {key: _weight(z["q"], touched)
                           for key, z in (("cpu", cpu), ("positive", pos), ("q", fixed))}
            x["active"] = {key: w > 0 for key, w in x["weight"].items()}
        else:
            require(all(_same(upstream[key], value) for key, value in baseline.items()),
                    "CPU upstream changed")
        x[tag] = _arm(cpu, pos, fixed, obs, volume, constants)
        del cpu, pos, fixed
    x["unaffected_changes"] = {name: int((~x["active"]["q"] &
        (h[name].view("<u4") != k[name].view("<u4")).any(axis=1)).sum())
        for name in ("trace_paper", "paper", "xyz")}
    x["strict"], x["strict_channels"] = _strict(x, "total")
    return x


def _counts(pair):
    counts = {key: int(mask.sum()) for key, mask in pair.items()}
    return dict(counts, H=counts["persistent"]+counts["resolved"],
                K=counts["persistent"]+counts["introduced"])


def _peak(v):
    return float(np.max(abs(v))) if len(v) else None


def _stats(v, limit):
    require(np.isfinite(v).all(), "nonfinite residual")
    bad = abs(v) > limit
    return dict(max_abs=_peak(v), signed_min=v.min(axis=0).tolist(),
                signed_max=v.max(axis=0).tolist(), limit=limit,
                over_points=int(bad.any(axis=1).sum()), over_channels=int(bad.sum()))


def _budget(data, space, tag, hard):
    terms = TERMS if space == "paper" else TERMS+("scan",)
    normal = PAPER if space == "paper" else XYZ
    report = {}
    for key, v in data.items():
        limit = REF if space == "paper" and "fp64" in key else normal
        report[key] = _stats(v, limit)
        if report[key]["over_channels"]:
            hard.append(f"{tag} {space} {key}")
    # Check the signed identities at every sample/channel before reducing.
    # These checks bound only FP64 subtraction/addition of the residuals.
    closures = (data["total"]-sum(data[key] for key in terms),
                data["total"]-data["positive"]-data["from_positive"],
                data["from_positive"]-data["coordinate"]-data["from_q"],
                data["sampler"]-data["fp32_minus_fp64"]-data["fp64_minus_trace"])
    closure = max(_peak(x) for x in closures)
    scale = max(1., *(r["max_abs"] for r in report.values()))
    require(closure <= 16*np.finfo(float).eps*scale, "residual closure")
    smallest = np.minimum.reduce([data[key] for key in terms])
    largest = np.maximum.reduce([data[key] for key in terms])
    gross = sum(abs(data[key]) for key in terms)
    mixed = (smallest < 0) & (largest > 0)
    hidden = (np.maximum(-smallest, largest) > normal) & (abs(data["total"]) <= normal)
    report.update(max_closure_error=closure, opposite_sign_channels=int(mixed.sum()),
                  max_sum_abs=_peak(gross), hidden_hard_channels=int(hidden.sum()))
    return report


def _restarts(x):
    """Strict point and channel transitions on the same original rows."""
    result = {}
    for name in (*RESTARTS[1:], *TERMS, "fp32_minus_fp64", "fp64_minus_trace"):
        points, channels = _strict(x, name)
        r = dict(points=_counts(points), channels=_counts(channels))
        for tag in ("H", "K"):
            residual = x[tag]["paper"]
            stage = abs(residual[name]) > STRICT
            total = abs(residual["total"]) > STRICT
            r[tag] = dict(at_new_points=int((stage.any(axis=1) & x["strict"]["introduced"]).sum()),
                          hidden_points=int((stage.any(axis=1) & ~total.any(axis=1)).sum()),
                          hidden_channels=int((stage & ~total).sum()))
        result[name] = r
    return result


def _group(x, mask):
    r = dict(n=int(mask.sum()), same_cell=int(x["same_cell"][mask].sum()),
             changed_cell=int((~x["same_cell"][mask]).sum()),
             changed_restart_cell=int((~x["same_positive_cell"][mask]).sum()),
             q_over=int((abs(x["q_error"][mask]) > Q).any(axis=1).sum()),
             active={path: int(active[mask].sum()) for path, active in x["active"].items()})
    for tag in ("H", "K"):
        r[tag] = {space: {key: _peak(v[mask]) for key, v in x[tag][space].items()}
                  for space in ("paper", "xyz")}
    return r


def _cell_group(x, mask):
    # These transitions are common to H and K. Label the leg(s) on which
    # the integer cell changes, including a return to the starting cell.
    r = _group(x, mask)
    a = ~x["same_recovery_cell"][mask]
    b = ~x["same_positive_cell"][mask]
    r["crossings"] = dict(positive_only=int((a & ~b).sum()),
                          coordinate_only=int((b & ~a).sum()),
                          both=int((a & b).sum()), neither=int((~a & ~b).sum()))
    r["q_max_abs"] = {key: _peak(x[key][mask]) for key in
                      ("recovery_q_error", "restart_q_error", "q_error")}
    for name in ("strict", "strict_channels"):
        r[name] = _counts({key: flags[mask] for key, flags in x[name].items()})
    return r


def summarize(x):
    """JSON-safe aggregates. No raw values, row identifiers or image locations."""
    hard = []
    upstream = {key: _stats(v, Q) for key, v in x["upstream"].items()}
    upstream["restart_q"] = _stats(x["restart_q_error"], Q)
    # Full-chain q exceptions stay visible. Paired upstream equality was
    # required above. A failure remaining after a positive restart is hard.
    for key, r in upstream.items():
        if key != "q" and r["over_channels"]:
            hard.append("upstream "+key)
    if x["outside"] is not None and x["outside"]["different_channels"]:
        hard.append("common CPU-device outside")
    for key, n in x["unaffected_changes"].items():
        if n:
            hard.append("zero-weight "+key)
    strict, channels = _counts(x["strict"]), _counts(x["strict_channels"])
    result = dict(n=x["n"], sign="CPU-device", registered_indices=x["registered_indices"],
                  strict=strict, strict_channels=channels, strict_limit=STRICT,
                  strict_no_new=not strict["introduced"],
                  strict_no_new_channels=not channels["introduced"],
                  same_cell=int(x["same_cell"].sum()), changed_cell=int((~x["same_cell"]).sum()),
                  active={name: int(m.sum()) for name, m in x["active"].items()},
                  upstream=upstream, unaffected_changes=x["unaffected_changes"],
                  groups={key: _group(x, flags) for key, flags in x["strict"].items()},
                  cell_groups=dict(same=_cell_group(x, x["same_cell"]),
                                   changed=_cell_group(x, ~x["same_cell"])),
                  outside=x["outside"], restarts=_restarts(x), hard_errors=hard)
    for tag in ("H", "K"):
        result[tag] = {space: _budget(x[tag][space], space, tag, hard) for space in ("paper", "xyz")}
    return result


def analyze(h, k, old, new, constants):
    return summarize(decompose(h, k, old, new, constants))
