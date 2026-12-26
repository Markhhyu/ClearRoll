"""Evaluate RAW-02I once in an empty directory. A failed quality gate exits 2."""
import argparse
import csv
import json
from pathlib import Path

import numpy as np

import candidate
import raw02i_diagnostics as d
from synthetic_grid import GRID, require
from raw02h_evidence import digest, scan
from raw02h_replay import sample

# Preregistered by the independent reviewer before the first candidate replay.
GRID_PIN = "e83c5006d2a902c313ab22be9ec6d5760aa298a6655054a5c5ff47ed773428be"
SPANS = {"r": (5e-4, 1.35e-3, 5e-5), "k": (1.25e-3, 2.2e-3, 1e-4),
         "l": (2.5e-4, 7e-4, 3e-5)}
OFFSETS = [(0.015, 0, 0), (0, 0.015, 0), (0, 0, 0.015),
           (0.025, -0.010, -0.015), (0.010, 0.020, -0.020)]


def lab(xyz):
    # CIELAB D50, for a relative difference on fixed synthetic data only.
    t = xyz.astype(float)/[0.96422, 1., 0.82521]
    delta = 6/29
    x, y, z = np.where(t > delta**3, np.cbrt(t), t/(3*delta**2)+4/29).T
    return np.column_stack((116*y-16, 500*(x-y), 200*(y-z)))


def color(old, new):
    a, b = [lab(x)[:, 1:] for x in (old, new)]
    ca, cb = [np.linalg.norm(x, axis=1) for x in (a, b)]
    mild, strong = ca >= 1.5, ca >= 3
    delta = np.arctan2(a[:, 0]*b[:, 1]-a[:, 1]*b[:, 0], (a*b).sum(axis=1))
    return dict(n=len(ca), c15=int(mild.sum()), c3=int(strong.sum()),
                ratio_mean=float(cb[mild].mean()/ca[mild].mean()) if mild.any() else None,
                ratio_min=float((cb[strong]/ca[strong]).min()) if strong.any() else None,
                hue_max=float(np.degrees(abs(delta[strong])).max()) if strong.any() else None)


def check_gray(rows, failures):
    data = {(r["mode"], r["patch"]): r for r in rows}
    residuals = {"old": [], "new": []}
    results = {}
    for mode, (low, high, floor) in SPANS.items():
        scale = [data[mode, f"gray_{i}"] for i in range(-8, -3)]
        old, new, optical = [np.array([r[key+"_y"] for r in scale])
                             for key in ("old", "new", "optical")]
        residuals["old"].extend(old-optical)
        residuals["new"].extend(new-optical)
        first = d.START[mode] + 8
        steps = np.diff(new)
        total, middle = new[-1]-new[0], new[3]-new[1]
        shift = abs(new[0]-old[0])
        results[mode] = dict(old_step=float(np.diff(old)[first]), new_step=float(steps[first]),
                             optical_step=float(np.diff(optical)[first]), steps=steps.tolist(),
                             span=float(total), middle=float(middle), toe_shift=float(shift))
        if steps.min() < 1e-6:
            failures.append(mode+" gray steps")
        if shift > 4e-4:
            failures.append(mode+" toe shift")
        if not low <= total <= high or middle < floor:
            failures.append(mode+" dark contrast")
    rmse = {key: float(np.sqrt(np.mean(np.square(err)))) for key, err in residuals.items()}
    if rmse["new"] > rmse["old"]+5e-5:
        failures.append("optical RMSE")
    return dict(exposures=results, rmse=rmse)


def line(q, k, old, new, label, failures, near=False):
    pair = {name: d.curve_stats(q, k, vol) for name, vol in (("old", old), ("new", new))}
    step, drop = (5e-6, 1e-5) if near else (1e-6, 2e-6)
    if pair["new"]["min_step"] < -step or pair["new"]["fall"] > drop:
        failures.append(label)
    return pair


def profiles(k, old, new, cells, trajectory, failures):
    def positive(steps):
        return k["lo"][0]+np.arange(14*steps+1, dtype="f")/(steps*64*k["inv_span"][0])

    def grid(p):
        return (p-k["lo"])*k["inv_span"]*64

    eq = grid(positive(32)[:, None])
    idx = np.repeat((np.arange(449, dtype="f")/32)[:, None], 3, axis=1)
    curves = {name: line(q, k, old, new, name, failures)
              for name, q in (("equal", eq), ("index", idx))}
    for off in OFFSETS:
        for sign in (1, -1):
            p = positive(16)[:, None]+np.array(off, "f")*sign
            q = grid(p[(p >= k["lo"]).all(axis=1)])
            label = f"{sign} {off}"
            curves[label] = line(q, k, old, new, label, failures, near=True)
    local = {n: {tag: d.curve_stats(q, k, vol) for tag, vol in (("old", old), ("new", new))}
             for n, q in d.paths(trajectory, k, 4, 1024)}
    offsets = np.array(list(d.product([.25, .5, .75], repeat=3)), "f")
    bases = np.array([c for c in cells if max(c)-min(c) <= 1], "f")
    coords = (bases[:, None]+offsets).reshape(-1, 3)
    p = coords/(64*k["inv_span"])+k["lo"]
    interior = dict(n=len(p))
    failed = {}
    for name, v in (("old", old), ("new", new)):
        before, after = [scan(sample(a, k, v)["paper"], k)[:, 1] for a in (p, p+.005)]
        delta = after-before
        i = int(np.argmin(delta))
        failed[name] = delta < -5e-6
        interior[name] = dict(worst=float(delta[i]), at=coords[i].tolist(),
                              violations=int((delta < -5e-6).sum()))
    # Paired accounting on the same 810 samples. Counts alone can hide regressions.
    interior["introduced"] = int((failed["new"] & ~failed["old"]).sum())
    interior["persistent"] = int((failed["new"] & failed["old"]).sum())
    interior["resolved"] = int((failed["old"] & ~failed["new"]).sum())
    introduced = failed["new"] & ~failed["old"]
    nominated = np.repeat([tuple(b) in d.CELLS for b in bases], len(offsets))
    interior["introduced_in_nominated"] = int((introduced & nominated).sum())
    interior["introduced_in_neighbors"] = int((introduced & ~nominated).sum())
    if interior["new"]["violations"]:
        failures.append("near-neutral interiors")
    # Diagnostic split only. Acceptance always uses the full preregistered line.
    segments = {}
    for a, b in ((0, 4), (4, 5), (5, 8), (8, 14)):
        q = idx[a*32:b*32+1]
        segments[f"{a}-{b}"] = {
            name: d.curve_stats(q, k, vol) for name, vol in (("old", old), ("new", new))}
    return dict(frozen=curves, dense=local, interior=interior, index_segments=segments)


def colors(k, old, new, changed, grids, failures):
    voxel = tuple(np.array([v for v in changed if max(v)-min(v) >= 2], int).reshape(-1, 3).T)
    probes = color(scan(old[voxel], k), scan(new[voxel], k))
    if ((probes["c15"] and probes["ratio_mean"] < .8) or
            (probes["c3"] and (probes["ratio_min"] < .6 or probes["hue_max"] > 20))):
        failures.append("chromatic vertices")
    neutral = []
    for key in sorted(d.CORE):
        if key[0] == "u":
            continue
        a, b = [np.median(lab(scan(d.replay(grids[key]["negative"], k, v)["paper"], k)), axis=0)
                for v in (old, new)]
        neutral.append((np.linalg.norm(b[1:]), np.linalg.norm(a-b)))
    cmax, de = map(float, np.max(neutral, axis=0))
    if cmax > 2.2 or de > 2.5:
        failures.append("neutral color")
    return dict(vertices=probes, max_gray_chroma=cmax, max_gray_delta_e=de)


def check_limits(k, old, new, controls, failures):
    y0, y1 = [float(scan(vol[0, 0, 0][None], k)[0, 1]) for vol in (old, new)]
    if abs(y1-y0) > 1.5e-4:
        failures.append("black anchor")
    for key in ("from_negative", "from_trace"):
        p = controls[key]
        if p["paper"] > 2e-5 or p["xyz"] > 1e-6:
            failures.append("offline precision " + key)
    return dict(old_y=y0, new_y=y1, abs_change=abs(y1-y0))


def save_csv(file, records):
    with file.open("x", encoding="utf8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=records[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def run(out):
    require(digest(GRID.read_bytes().replace(b"\r\n", b"\n")) == GRID_PIN, "fixture drift")
    src = d.SOURCE.read_bytes()
    require(digest(src) == d.IDENTITY["file_sha256"], "wrong table")
    grids, k = d.read(), d.constants()
    old = d.volume(src)
    controls, _ = d.baseline(grids, k, old)
    q_core = {r["mode"]+"/"+r["patch"]: r["q_failed"] for r in controls
              if r["core"] and r["q_failed"]}
    strict = [r["mode"]+"/"+r["patch"] for r in controls
              if r["core"] and r["old_cpu_gpu_paper"] > 2e-6]
    require(q_core == d.IDENTITY["coordinate_exceptions"] and
            strict == d.IDENTITY["strict_paper_exceptions"], "H precision control mismatch")
    out.mkdir()
    target = out/"derived.lut3d"
    info = candidate.apply(src, target)
    data = target.read_bytes()
    verified = candidate.verify(src, data)
    require(verified["ok"] and verified["identity"]["candidate_sha256"] ==
            info["candidate_sha256"] == digest(data), "candidate identity")
    restored = candidate.rollback(src, data)
    require(restored == d.SOURCE.read_bytes() == src and data == candidate.generate(src),
            "rollback or regeneration failed")
    changed, cells = d.region(src, data)
    new = d.volume(data)
    boundary = d.seams(cells, old, new)
    require(boundary["max_density_gap"] == 0, "discontinuous cell boundary")
    dense = d.neighborhood(cells, old, new, k, 8)
    rows, trajectory = d.patch_report(grids, k, old, new)
    failures = d.guard_rows(rows)
    require(all(row["n_changed"] == 0 for row in rows
                if row["mode"] == "u" or row["patch"] in ("gray_+0", "gray_+1", "gray_+2", "white")),
            "midtones or highlights changed")
    extent = d.peak(old, new)
    slope = float(sum(np.max(abs(np.diff(new.astype(float), axis=i))) for i in range(3)))
    require(new.min() >= 0 and new.max() <= 5 and slope/4096 > 2e-6, "range or sampler")
    if extent > .45:
        failures.append("density shift")
    gray = check_gray(rows, failures)
    curves = profiles(k, old, new, cells, trajectory, failures)
    protection = colors(k, old, new, changed, grids, failures)
    precision = d.controls(grids, k, old, new)
    black = check_limits(k, old, new, precision, failures)
    result = dict(algorithm=candidate.ALGORITHM, source=digest(src), derived=digest(data),
                  restored=digest(restored), inputs=GRID_PIN, constants=d.IDENTITY["constants"],
                  generated_by=digest(Path(candidate.__file__).read_bytes().replace(b"\r\n", b"\n")),
                  changes_sha256=info["changes_sha256"], changed=len(changed),
                  max_density_change=extent, slope_sum=slope, cells=len(cells), faces=boundary,
                  gray=gray, profiles=curves, color=protection,
                  precision=precision, black_anchor=black,
                  prior_core_q_fail=q_core, prior_paper_strict_fail=strict,
                  prior_extra_q_fail=sum(row["q_failed"] for row in rows if not row["core"]),
                  core_points=sum(row["n"] for row in rows if row["core"]),
                  extra_points=sum(row["n"] for row in rows if not row["core"]),
                  changed_points=sum(row["n_changed"] for row in rows),
                  candidate_checks_failed=failures, candidate_gpu_measured=False)
    save_csv(out/"RAW02I-PATCHES.csv", rows)
    save_csv(out/"RAW02I-CELLS.csv", dense)
    save_csv(out/"RAW02I-VERTICES.csv",
             [dict(i=i, j=j, k=l, old_y=float(scan(old[i, j, l][None], k)[0, 1]),
                   new_y=float(scan(new[i, j, l][None], k)[0, 1]),
                   old_hex=old[i, j, l].tobytes().hex(), new_hex=new[i, j, l].tobytes().hex())
              for i, j, l in changed])
    (out/"RAW02I-RESULT.json").write_text(
        json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf8", newline="\n")
    print(json.dumps(dict(changed=len(changed), cells=len(cells), failures=failures)))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    verdict = run(parser.parse_args().out)
    raise SystemExit(2 if verdict["candidate_checks_failed"] else 0)
