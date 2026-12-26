"""RAW-02I: fixed-grid controls for one derived table. Never installs a LUT."""
from itertools import product
import json

import numpy as np

from synthetic_grid import read, require
from raw02h_evidence import digest, scan
from raw02h_replay import replay, sample
from verify_published import DOCS, ROOT, table

CELLS = ((0, 0, 0), (1, 0, 0), (1, 0, 1), (1, 1, 1), (2, 1, 1), (2, 1, 2),
         (2, 2, 2), (3, 2, 2), (3, 2, 3), (3, 3, 3), (4, 3, 3))
BITS = tuple(product((0, 1), repeat=3))
REGION = {tuple(x+y for x, y in zip(c, b)) for c in CELLS for b in BITS}
IDENTITY = json.loads((DOCS / "RAW02H-ID.json").read_text(encoding="utf8"))
SOURCE = ROOT / "resources/minilab" / IDENTITY["name"]
UNITS = dict(lo=np.zeros(3, "f"), inv_span=np.full(3, 1/64, "f"))
START = {"r": -6, "k": -7, "l": -6}
CORE = {(r["mode"], r["patch"]) for r in table(DOCS, "PATH")}


def constants():
    by_key = {}
    for row in table(DOCS, "CONSTANTS"):
        data = by_key.setdefault(row["key"], [])
        require(int(row["index"]) == len(data), "constant order")
        data.append(float(row["fp32"]))
    k = {name: np.asarray(v, "<f4") for name, v in by_key.items()}
    require({("base_di" if n == "base" else n): digest(v.tobytes()) for n, v in k.items()}
            == IDENTITY["constants"], "constant drift")
    return k


def volume(data):
    require(len(data) == 28 + 65**3 * 12, "length")
    lut = np.frombuffer(data, "<f4", offset=28).reshape((65, 65, 65, 3))
    require(np.isfinite(lut).all(), "nonfinite volume")
    return lut


def region(old, new):
    require(digest(old) == IDENTITY["file_sha256"], "source")
    require(old[:28] == new[:28], "header")
    a, b = volume(old), volume(new)
    # This is intentionally stricter than the outer G2 box (index <= 12).
    # Only the preregistered 48 vertices and common CMY shifts are in scope.
    # Compare the bits (including signed zero), not numerical equality.
    touched = np.argwhere((a.view("<u4") != b.view("<u4")).any(axis=3))
    changed = {tuple(map(int, p)) for p in touched}
    require(bool(changed) and changed <= REGION, "empty or out of scope")
    require(all(len(set(v)) > 1 for v in changed), "diagonal anchor")
    increments = (b.astype(float) - a)[tuple(touched.T)]
    require(increments.min() >= 0 and np.max(np.ptp(increments, axis=1)) <= 5e-7,
            "unequal density increment")
    # Every incident cell, including neighbors beyond the nominated eleven.
    cells = {tuple(x-y for x, y in zip(c, b)) for c in changed for b in BITS}
    return sorted(changed), sorted(c for c in cells if min(c) >= 0 and max(c) < 64)


def peak(a, b):
    return float(np.max(abs(a.astype(float) - b)))


def summary(a):
    return float(np.median(a.astype(float)))


def precision(positive, k, vol):
    """G5 starts with the same FP32 positive, independently promotes LUT and scan."""
    p = sample(positive, k, vol)["paper"]
    q = ((positive.astype(float)-k["lo"])*k["inv_span"]).clip(0, 1)*64
    cell = np.minimum(q.astype(int), 63)
    frac = q-cell
    ref = np.zeros_like(q)
    for corner in BITS:
        w = np.prod(np.where(corner, frac, 1-frac), axis=1)
        ref += w[:, None]*vol[tuple((cell+corner).T)]
    spectra = ref @ k["scan_chd"].reshape(81, 3).T + k["scan_base"]
    light = np.power(10., -spectra) @ k["scan_ixs"].reshape(81, 3)
    ep = k["scan_ep"]
    ref_xyz = np.maximum(0, light*ep[:3]+ep[3:])+1e-10
    paper, xyz = peak(p, ref), peak(scan(p, k), ref_xyz)
    require(np.isfinite([paper, xyz]).all(), "nonfinite precision control")
    return dict(n=len(p), paper=paper, xyz=xyz)


def controls(grids, k, old, new):
    check = np.array([[15, 15, 15], [24, 20, 22], [32, 32, 32], [38, 32, 33],
                      [48, 44, 46], [60, 58, 59], [64, 64, 64]], "f")
    require(sample(check, UNITS, old)["paper"].tobytes() ==
            sample(check, UNITS, new)["paper"].tobytes(), "midtone grid changed")
    # A separate finite grid never stands in for every position in the middle and highlights.
    require(old[13:, 13:, 13:].tobytes() == new[13:, 13:, 13:].tobytes(), "high grid changed")
    neg, trace = [np.concatenate([grids[key][field] for key in sorted(CORE)])
                  for field in ("negative", "trace_positive")]
    return dict(from_negative=precision(replay(neg, k, new)["positive"], k, new),
                from_trace=precision(trace, k, new), midtone_grid_points=len(check))


def patch_report(grids, k, old, new):
    rows, trajectory = [], {}
    for (mode, name), data in grids.items():
        a, b = [replay(data["negative"], k, vol) for vol in (old, new)]
        for key in ("a", "v", "positive", "raw", "clamped", "outside", "q", "cell", "frac"):
            require(a[key].tobytes() == b[key].tobytes(), "upstream drift " + key)
        tr = data["trace_q"]
        require(np.array_equal(np.floor(tr), a["cell"]), "grid cell mismatch")
        if (mode, name) in CORE:
            require(not a["outside"].any(), "clamp")
        restarted = [sample(data["trace_positive"], k, vol) for vol in (old, new)]
        require(all(peak(t["q"], tr) <= 1e-5 for t in restarted), "q from trace")
        q_err = np.max(abs(a["q"].astype(float) - tr), axis=1)
        xa, xb = [scan(z["paper"], k) for z in (a, b)]
        ref = data.get("optical")
        row = dict(mode=mode, patch=name, core=int((mode, name) in CORE), n=len(tr),
                   q_failed=int((q_err > 1e-5).sum()), q_peak=float(q_err.max()),
                   old_cpu_gpu_paper=peak(a["paper"], data["paper"]),
                   old_cpu_gpu_xyz=peak(xa, data["xyz"]),
                   old_restart=peak(a["paper"], restarted[0]["paper"]),
                   new_restart=peak(b["paper"], restarted[1]["paper"]),
                   n_changed=int(np.sum(np.any(a["paper"] != b["paper"], axis=1))),
                   old_y=summary(xa[:, 1]), new_y=summary(xb[:, 1]),
                   optical_y="" if ref is None else summary(ref[:, 1]),
                   max_xyz_change=peak(xa, xb))
        for prefix, x in (("old", xa), ("new", xb)):
            row[prefix+"_max_optical"] = "" if ref is None else peak(x, ref)
            row[prefix+"_mae_y"] = "" if ref is None else float(
                np.mean(abs(x[:, 1].astype(float) - ref[:, 1])))
        rows.append(row)
        if name.startswith("gray_"):
            trajectory[(mode, int(name[5:]))] = a["q"]
    return rows, trajectory


def curve_stats(q, k, vol):
    xyz = scan(sample(q, UNITS, vol)["paper"], k)
    y = xyz[:, 1].astype(float)
    drop = np.maximum.accumulate(y) - y
    low = int(np.argmax(drop))
    high = int(np.argmax(y[:low+1]))
    return dict(fall=float(drop[low]), peak_q0=float(q[high, 0]), trough_q0=float(q[low, 0]),
                min_step=float(np.diff(y).min()), start=float(y[0]), end=float(y[-1]),
                n=len(q))


def paths(trajectory, k, end, steps):
    axis = np.linspace(0, end, end*steps+1, dtype=np.float32)
    require(np.ptp(k["lo"]) == 0, "nonuniform low endpoint")
    yield "index", np.repeat(axis[:, None], 3, axis=1)
    yield "equal", axis[:, None]*(k["inv_span"] / k["inv_span"][0])
    # Interpolate between actual recovery samples in grid space. These
    # segments test the LUT itself, not a hypothetical raw exposure model.
    for mode in START:
        medians = [np.median(trajectory[mode, i], axis=0) for i in range(-8, -3)]
        segments = [np.linspace(a, b, steps+1, dtype=np.float32)[:-1]
                    for a, b in zip(medians, medians[1:])]
        yield mode, np.vstack([*segments, medians[-1]])


def face(vol, cell, axis, side, fractions):
    """Evaluate a shared face from one cell's own eight vertices."""
    result = np.zeros((len(fractions), 3))
    t = np.insert(fractions, axis, side, axis=1)
    for offset in BITS:
        weight = np.prod(np.where(offset, t, 1-t), axis=1)
        result += weight[:, None]*vol[tuple(np.add(cell, offset))]
    return result


def seams(cells, old, new):
    fractions = np.array(list(product(np.linspace(0, 1, 9), repeat=2)))
    affected = set(cells)
    shared = exterior = 0
    worst = 0.
    for c in cells:
        for axis, side in product(range(3), range(2)):
            neighbor = list(c)
            neighbor[axis] += 2*side - 1
            neighbor = tuple(neighbor)
            if not (min(neighbor) >= 0 and max(neighbor) < 64):
                continue  # outer wall of the whole volume
            if neighbor in affected and neighbor < c:
                continue
            here = face(new, c, axis, side, fractions)
            there = face(new, neighbor, axis, 1-side, fractions)
            worst = max(worst, peak(here, there))
            if neighbor in affected:
                shared += 1
            else:
                exterior += 1
                worst = max(worst, peak(here, face(old, c, axis, side, fractions)))
    return dict(shared=shared, exterior=exterior, points_per_face=len(fractions),
                max_density_gap=worst)


def chromaticity(xyz):
    """CIE 1976 u', v' without a white point adaptation."""
    x, y, z = xyz.astype(float).T
    den = x + 15*y + 3*z
    require((den > 0).all(), "invalid chromaticity")
    return np.column_stack((4*x/den, 9*y/den))


def neighborhood(cells, old, new, k, divisions):
    # Evaluate every incident cell incl. all faces. Shared samples intentionally
    # count once per incident cell when reporting the within-cell diagnostics.
    frac = np.array(list(product(np.linspace(0, 1, divisions+1), repeat=3)), "f")
    results = []
    for i in range(0, len(cells), 16):
        part = cells[i:i+16]
        q = (np.array(part, "f")[:, None] + frac).reshape(-1, 3)
        xa, xb = [scan(sample(q, UNITS, v)["paper"], k) for v in (old, new)]
        uv = np.linalg.norm(chromaticity(xa) - chromaticity(xb), axis=1)
        for j, xyz in enumerate(part):
            r = slice(j*len(frac), (j+1)*len(frac))
            a, b = xa[r, 1].astype(float), xb[r, 1].astype(float)
            row = dict(i=xyz[0], j=xyz[1], k=xyz[2], nominated=int(xyz in CELLS),
                       n=len(a), max_abs_y=float(abs(b-a).max()), max_uv=float(uv[r].max()),
                       old_range=float(np.ptp(a)), new_range=float(np.ptp(b)))
            results.append(row)
    return results


def baseline(grids, k, old):
    require(len(grids) == 73 and len(CORE) == 16, "case count")
    require(sum(len(grids[c]["indices"]) for c in CORE) == 1920, "core count")
    require(sum(len(v["indices"]) for v in grids.values()) == 3972, "total count")
    rows, trace = patch_report(grids, k, old, old)
    require(max(r["old_cpu_gpu_paper"] for r in rows) <= 1e-5 and
            max(r["old_cpu_gpu_xyz"] for r in rows) <= 1e-6, "old replay")
    return rows, trace


def guard_rows(rows):
    """Failures count against the frozen claim. Keep numeric results for diagnosis."""
    failures = []
    for row in rows:
        key = row["mode"] + "/" + row["patch"]
        if row["new_restart"] > 1e-5:
            failures.append("restarted paper hard bound " + key)
        if (row["new_restart"] > 2e-6 and row["old_restart"] <= 2e-6
                and key not in IDENTITY["strict_paper_exceptions"]):
            failures.append("new strict paper exception " + key)
    return failures
