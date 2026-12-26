"""RAW-02K offline gates. Read public H/I controls and score one supplied FP32 LUT.

The caller owns file identity, rollback and any continuous-domain enclosure.
No LUT is generated, selected, installed or written by this module.
"""
from itertools import product
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "raw02j"))
import raw02j_scope as scope
import raw02j_joint as joint
import raw02j_chroma as chroma
from raw02j_chroma import original as d, prior, require, scan, sample


def _profiles(e, volume, errors):
    # J recomputes the running maximum on each supplied table. Its recovery
    # paths interpolate FP32 medians from the actual negative replay.
    curves, specs = joint.evaluate_curves(dict(e, new=volume))
    names = {f"offset/{s}{off}": f"offset{s*i:+}" for i, off in enumerate(scope.OFFSETS, 1)
             for s in (1, -1)}
    results = {}
    for spec in specs:
        name = spec["name"]
        label = names.get(name, name)
        pair = curves[name]
        row = pair["new"]
        steps = row["n"]-1
        results[label] = dict(row, steps=steps, step_fails=row["failed_steps"],
                              fall_fails=row["prefix_violating_samples"],
                              old_min_step=pair["old"]["min_step"], old_fall=pair["old"]["fall"])
        if row["step_fail"]:
            errors.append(f"G3 {label} step")
        if row["prefix_fall_fail"]:
            errors.append(f"G3 {label} prefix fall")
    expected = dict(equal=448, index=448)
    expected.update(zip(names.values(), (224, 217, 224, 217, 224, 217, 217, 213, 215, 215),
                        strict=True))
    expected.update({f"traj/{m}": 4096 for m in d.START})
    require({name: r["steps"] for name, r in results.items()} == expected, "profile inventory")
    return results


def _gray(rows, errors):
    issues = []
    result = prior.check_gray(rows, issues)
    errors.extend(("G3 " if issue.endswith("gray steps") else "G4 ")+issue for issue in issues)
    patches = {(r["mode"], r["patch"]): r for r in rows}
    failed = 0
    for mode, report in result["exposures"].items():
        scale = [patches[mode, f"gray_{i}"] for i in range(-8, -3)]
        require(all(r["n"] == 36 for r in scale), "gray sample count")
        for key in ("old_y", "new_y", "optical_y"):
            report[key] = [r[key] for r in scale]
        report["failed_from_ev"] = [i-8 for i, dy in enumerate(report["steps"])
                                    if dy < scope.GRAY_STEP]
        failed += len(report["failed_from_ev"])
    return dict(result, n=12, violations=failed, optical_blocks=15, samples_per_block=36)


def _local(e, volume, errors):
    # The domain is fixed even for the unchanged H control. Do not restrict
    # it to cells touched by this table or to the old I nomination.
    k = e["constants"]
    bases = [c for c in product(range(13), repeat=3) if max(c)-min(c) <= 1]
    frac = np.array(list(product((.25, .5, .75), repeat=3)), "f")
    q = (np.array(bases, "f")[:, None]+frac).reshape(-1, 3)
    p = q/(64*k["inv_span"])+k["lo"]

    def step(v):
        before, after = [sample(t, k, v) for t in (p, p+np.float32(.005))]
        require(np.array_equal(before["cell"], after["cell"]) and
                np.array_equal(before["cell"], np.floor(q)), "step left cell")
        y0, y1 = [scan(z["paper"], k)[:, 1].astype(float) for z in (before, after)]
        return y1-y0, before["q"], after["q"]

    old, rejected = [step(e[key])[0] for key in ("old", "new")]
    new, q0, q1 = step(volume)
    h, i, fail = [x < scope.NEAR_STEP for x in (old, rejected, new)]
    prior_89 = i & ~h
    require((len(bases), len(q), h.sum(), i.sum(), prior_89.sum()) == (85, 2295, 568, 336, 89),
            "H/I controls drift")
    if fail.any():
        errors.append("G3 near-neutral interiors")
    pair = []
    for y in (8.25, 8.75):
        index, = np.flatnonzero((q == (8.25, y, 7.25)).all(axis=1))
        pair.append(dict(at=q[index].tolist(), q0=q0[index].tolist(), q1=q1[index].tolist(),
                         old=float(old[index]), new=float(new[index]), failed=bool(fail[index])))
    worst = int(new.argmin())
    prior_at = q[prior_89]
    return dict(n=len(q), cells=len(bases), threshold=scope.NEAR_STEP,
                violations=int(fail.sum()), introduced=int((fail & ~h).sum()),
                persistent=int((fail & h).sum()), resolved=int((~fail & h).sum()),
                worst=float(new[worst]), at=q[worst].tolist(),
                prior_i_89=dict(n=int(prior_89.sum()), violations=int(fail[prior_89].sum()),
                                worst=float(new[prior_89].min()), at=prior_at.tolist(),
                                failed_at=q[prior_89 & fail].tolist()),
                pair_887=pair)


def _counts(gray, profiles, local):
    n = gray["n"] + local["n"]
    bad = gray["violations"] + local["violations"]
    traj_n = traj_bad = 0
    for label, p in profiles.items():
        if label.startswith("traj/"):
            traj_n += 2*p["steps"]
            traj_bad += p["step_fails"] + p["fall_fails"]
        else:
            n += 2*p["steps"]
            bad += p["step_fails"] + p["fall_fails"]
    require((n, traj_n) == (8465, 24576), "G3 denominator")
    return dict(n=n, violations=bad, trajectory_n=traj_n, trajectory_violations=traj_bad)


def _influence(result, touched):
    corners = np.minimum(result["cell"][:, None] + chroma.BITS, 64)
    mask = touched[tuple(corners.transpose(2, 0, 1))]
    return (result["weights"] * mask).sum(axis=1)


def _guards(e, volume, rows, touched, errors):
    k, old = e["constants"], e["old"]
    # The grid pin fixes the input vectors AND original sample indices.
    # Retain the individual H/I patch labels and membership as well as totals.
    reference = scope._doc_csv("RAW02I-PATCHES.csv")
    for r, saved in zip(rows, reference, strict=True):
        require((r["mode"], r["patch"], r["n"], r["core"]) ==
                (saved["mode"], saved["patch"], int(saved["n"]), int(saved["core"])),
                "patch inventory drift")
        require(abs(r["old_y"]-float(saved["old_y"])) <= 1e-6, "H patch replay drift")
    cases = [e["grids"][r["mode"], r["patch"]] for r in rows]
    negative = np.concatenate([case["negative"] for case in cases])
    trace = np.concatenate([case["trace_positive"] for case in cases])
    a, b = [d.replay(negative, k, v) for v in (old, volume)]
    ta, tb = [sample(trace, k, v) for v in (old, volume)]
    active = _influence(a, touched) > 0
    trace_active = _influence(ta, touched) > 0
    different = (a["paper"].view("<u4") != b["paper"].view("<u4")).any(axis=1)
    trace_diff = (ta["paper"].view("<u4") != tb["paper"].view("<u4")).any(axis=1)
    if np.any(different & ~active) or np.any(trace_diff & ~trace_active):
        errors.append("G4 changed paper outside nonzero support")
    groups, black, patches, pos = {}, {}, {}, 0
    for r in rows:
        mode, patch = r["mode"], r["patch"]
        if mode == "u":
            group = "uniform"
        elif patch == "black":
            group = "black"
            black[mode] = {key: r[key] for key in ("old_y", "new_y", "optical_y")}
        elif patch.startswith("colour_"):
            group = "color"
        elif r["core"]:
            group = "dark_gray"
        elif patch == "white" or patch.startswith("gray_+"):
            group = "mid_high"
        else:
            group = "other_gray"
        item = groups.setdefault(group, dict(n=0, blocks=0, active=0, changed=0,
                                             trace_changed=0, max_xyz_change=0.))
        part = slice(pos, pos+r["n"])
        pos += r["n"]
        patch_record = dict(n=r["n"], active=int(active[part].sum()), changed=int(different[part].sum()),
                            trace_changed=int(trace_diff[part].sum()), max_xyz_change=r["max_xyz_change"])
        patches[f"{mode}/{patch}"] = patch_record
        item["blocks"] += 1
        for key in ("n", "active", "changed", "trace_changed"):
            item[key] += patch_record[key]
        item["max_xyz_change"] = max(item["max_xyz_change"], r["max_xyz_change"])
    require({key: value["n"] for key, value in groups.items()} ==
            dict(uniform=1380, black=108, color=1188, dark_gray=540, mid_high=432, other_gray=324),
            "guard inventory")
    for key in ("uniform", "color", "mid_high"):
        if any(groups[key][field] for field in ("changed", "trace_changed", "max_xyz_change")):
            errors.append(f"G4 {key} changed")
    return dict(groups=groups, patches=patches, n=pos, changed=int(different.sum()), chart_black=black,
                active=int(active.sum()), unweighted_changes=int((different & ~active).sum()),
                trace_unweighted_changes=int((trace_diff & ~trace_active).sum()))

def _panel(label, q, old, new, errors, *, tiers=True):
    """Score only positive-weight samples. Every stratum is defined by H."""
    a, b = [prior.lab(x) for x in (old, new)]
    ca, cb = [np.linalg.norm(x[:, 1:], axis=1) for x in (a, b)]
    uv = np.linalg.norm(d.chromaticity(old) - d.chromaticity(new), axis=1)
    de = np.linalg.norm(a-b, axis=1)
    low = ca < 1.5
    stats = dict(n=int(low.sum()), status="N/A", to_c15=int((cb[low] >= 1.5).sum()),
                 to_c3=int((cb[low] >= 3).sum()))
    if low.any():
        stats.update(max_c=float(cb[low].max()), max_delta_e=float(de[low].max()),
                     max_gain=float((cb-ca)[low].max()), max_uv=float(uv[low].max()),
                     peak_c_at=q[low][cb[low].argmax()].tolist(),
                     peak_de_at=q[low][de[low].argmax()].tolist(),
                     uv_fails=int((uv[low] > .015).sum()),
                     c_fails=int((cb[low] > 2.2).sum()), de_fails=int((de[low] > 2.5).sum()))
        bad = stats["c_fails"] or stats["de_fails"]
        stats["status"] = "FAIL" if bad or stats["uv_fails"] else "PASS"
        if bad:
            errors.append(f"G4 {label} low chroma or delta E")
    result = dict(n=len(q), low=stats,
                  to_c3=int(((ca < 3) & (cb >= 3)).sum()),
                  max_uv=float(uv.max()) if len(q) else None,
                  peak_uv_at=q[uv.argmax()].tolist() if len(q) else None,
                  uv_fails=int((uv > .015).sum()))
    if result["uv_fails"]:
        errors.append(f"G4 {label} delta uv")
    if tiers:
        # J's ratio is the ratio of mean chromas. Do not pool different
        # panels or count unaffected samples towards either tested stratum.
        result.update(chroma.strata(old, new))
        hue = np.degrees(abs(np.arctan2(a[:, 1]*b[:, 2]-a[:, 2]*b[:, 1],
                                       (a[:, 1:]*b[:, 1:]).sum(axis=1))))
        for tier, threshold in (("c15", 1.5), ("c3", 3.)):
            s = result[tier]
            if not s["n"]:
                continue
            mask = ca >= threshold
            s["min_ratio_at"] = q[mask][(cb[mask]/ca[mask]).argmin()].tolist()
            s["max_deg_at"] = q[mask][hue[mask].argmax()].tolist()
            s["mean_fail"] = tier == "c15" and s["mean_ratio"] < .80
            bad = s["mean_fail"] or s["ratio_fails"] or s["hue_fails"] or s["uv_fails"]
            s["status"] = "FAIL" if bad else "PASS"
            if bad:
                errors.append(f"G4 {label} {tier}")
    return result


def _colors(e, volume, touched, vertices, cells, errors):
    k, old = e["constants"], e["old"]
    problems = []
    gray = prior.colors(k, old, volume, vertices, e["grids"], problems)
    errors.extend("G4 "+x for x in problems)
    result = dict(max_gray_chroma=gray["max_gray_chroma"],
                  max_gray_delta_e=gray["max_gray_delta_e"], gray_blocks=15)

    def panel(label, data, **kw):
        result[label] = _panel(label, data[:, :3], data[:, 3:6], data[:, 6:], errors, **kw)

    v = np.asarray(vertices, dtype=int).reshape(-1, 3)
    data = np.column_stack([v, *(scan(vv[tuple(v.T)], k) for vv in (old, volume))])
    panel("vertices", data)
    panel("spread_vertices", data[np.ptp(v, axis=1) >= 2])

    # 9^3 per incident cell as in I. Faces shared by several cells count
    # once per cell. Strict 7^3 and 2^3 samples are each unique in space.
    frac = np.array(list(product(np.arange(9)/8, repeat=3)), "f")
    weighted = []
    max_y = max_uv = 0.
    for start in range(0, len(cells), 16):
        part = np.array(cells[start:start+16], "f")
        q = (part[:, None]+frac).reshape(-1, 3)
        a = sample(q, d.UNITS, old)
        b = sample(q, d.UNITS, volume)
        active = _influence(a, touched) > 0
        require(a["paper"][~active].tobytes() == b["paper"][~active].tobytes(),
                "unweighted neighborhood changed")
        x, y = [scan(z["paper"], k) for z in (a, b)]
        max_y = max(max_y, d.peak(x[:, 1], y[:, 1]))
        max_uv = max(max_uv, float(np.linalg.norm(d.chromaticity(x)-d.chromaticity(y), axis=1).max()))
        weighted.append(np.column_stack([q, x, y])[active])
    data = np.concatenate(weighted) if weighted else np.empty((0, 9), "f")
    fractions = data[:, :3] % 1
    inside = (fractions > 0).all(axis=1)
    quarter = ((fractions == .25) | (fractions == .75)).all(axis=1)
    require(inside.sum() == 343*len(cells) and quarter.sum() == 8*len(cells),
            "incomplete weighted interiors")
    panel("interiors", data[inside])
    panel("quarter", data[quarter])
    panel("boundary", data[~inside], tiers=False)
    result["dense"] = dict(n=729*len(cells), active=len(data), max_abs_y=max_y, max_uv=max_uv)
    return result


# Pin the published Windows evidence independently of local FP32 behavior.
HISTORY = {
    "RAW02H-PATH.csv": "accdeba9f88923835bc26f0197958c84693532fe6027bc51475aa82c327b8490",
    "RAW02H-ID.json": "9934700be240cc307c54275f4a338182419be348b2cca3afaf5ad6188c380d97",
    "RAW02I-PATCHES.csv": "41377383bc2f11556765b5fda3fa6d05e43b71da1fb654f65476b607c30538c5",
    "RAW02I-RESULT.json": "47d8db1ac9b4d134e592b4c91c4c1dfc11750b61fbd63c960fb9739b9946ada6",
}


def _label(row):
    return row["mode"]+"/"+row["patch"]


def _history(e, rows):
    for name, pin in HISTORY.items():
        require(d.digest((d.DOCS/name).read_bytes().replace(b"\r\n", b"\n")) == pin,
                "historical evidence drift "+name)
    saved = scope._doc_csv("RAW02I-PATCHES.csv")
    h = d.table(d.DOCS, "PATH")
    require(len(saved) == 73 and len(h) == 16, "historical inventory")
    for s, r, (key, grid) in zip(saved, rows, e["grids"].items(), strict=True):
        require((s["mode"], s["patch"]) == key == (r["mode"], r["patch"]) and
                int(s["n"]) == len(grid["indices"]) == r["n"] and
                int(s["core"]) == int(key in d.CORE) == r["core"], "historical patch inventory")
    for a, b in zip(h, (s for s in saved if int(s["core"])), strict=True):
        require(_label(a) == _label(b) and a["n"] == b["n"] and
                int(a["q_failed_points"]) == int(b["q_failed"]) and
                float(a["max_q"]) == float(b["q_peak"]) and
                float(a["max_paper"]) == float(b["old_cpu_gpu_paper"]) and
                float(a["max_xyz"]) == float(b["old_cpu_gpu_xyz"]), "historical H/I mismatch")
    core = {_label(r): int(r["q_failed_points"]) for r in h if int(r["q_failed_points"])}
    extra = sum(int(s["q_failed"]) for s in saved if not int(s["core"]))
    strict = [_label(r) for r in h if float(r["max_paper"]) > 2e-6]
    result = e["result"]
    require(core == d.IDENTITY["coordinate_exceptions"] == result["prior_core_q_fail"] and
            extra == result["prior_extra_q_fail"] == 65 and
            strict == d.IDENTITY["strict_paper_exceptions"] == result["prior_paper_strict_fail"],
            "historical exceptions drift")
    return saved, dict(prior_core_q_fail=core, prior_extra_q_fail=extra,
                       prior_paper_strict_fail=strict)


def _q_channels(e, volume, rows):
    # Preserve the original per-patch batch shape. A count alone can hide a
    # different failing point or channel. patch_report also checks every
    # upstream stage bytewise, cell identity and both trace-positive restarts.
    channels = {}
    for r in rows:
        case = e["grids"][r["mode"], r["patch"]]
        label, indices = _label(r), case["indices"]
        a, b = [d.replay(case["negative"], e["constants"], v)["q"] for v in (e["old"], volume)]
        ref = case["trace_q"]
        require(a.shape == b.shape == ref.shape == (len(indices), 3), "q shape "+label)
        da, db = [abs(x.astype(float)-ref) for x in (a, b)]
        ma, mb = da > 1e-5, db > 1e-5
        require(np.array_equal(ma, mb), "q exception mask drift "+label)
        require(a.tobytes() == b.tobytes(), "q coordinate drift "+label)
        require(int(ma.any(axis=1).sum()) == r["q_failed"] and float(da.max()) == r["q_peak"],
                "local q summary drift "+label)
        if ma.any():
            channels[label] = [[int(indices[i]), int(c)] for i, c in np.argwhere(ma)]
    return channels


def _local_replay(rows, saved, channels, errors):
    # Historical CPU/GPU strict exceptions are not an exemption from the
    # same-machine comparison between the two CPU starting points.
    core, extra = {}, {}
    strict, q_drift, strict_drift = [], [], []
    h_restart, restart, added = [], [], []
    issues = d.guard_rows(rows)
    for r, s in zip(rows, saved, strict=True):
        label = _label(r)
        if r["q_failed"]:
            (core if r["core"] else extra)[label] = r["q_failed"]
        if r["q_failed"] != int(s["q_failed"]):
            q_drift.append(label)
        if r["old_cpu_gpu_paper"] > 2e-6:
            strict.append(label)
        if (r["old_cpu_gpu_paper"] > 2e-6) != (float(s["old_cpu_gpu_paper"]) > 2e-6):
            strict_drift.append(label)
        if r["old_restart"] > 1e-5:
            issues.append("H restarted paper hard bound "+label)
        if r["old_restart"] > 2e-6:
            h_restart.append(label)
        if r["new_restart"] > 2e-6:
            restart.append(label)
            if r["old_restart"] <= 2e-6:
                added.append(label)
                issue = "new strict paper exception "+label
                if issue not in issues:
                    issues.append(issue)
    errors.extend("G5 "+issue for issue in issues)
    n = sum(r["n"] for r in rows)
    return dict(points=n, channels=3*n, core_q_fail=core, extra_q_fail=sum(extra.values()),
                extra_q_by_patch=extra, q_channels=channels, q_drift=q_drift,
                paper_strict_fail=strict, strict_drift=strict_drift,
                h_restart_above_strict=h_restart, restart_above_strict=restart, new_strict=added)


def _precision(e, volume, rows, errors):
    old, k = e["old"], e["constants"]
    saved, historical = _history(e, rows)
    local = _local_replay(rows, saved, _q_channels(e, volume, rows), errors)
    controls = d.controls(e["grids"], k, old, volume)
    issues = []
    anchor = prior.check_limits(k, old, volume, controls, issues)
    errors.extend(("G4 " if issue == "black anchor" else "G5 ")+issue for issue in issues)
    maxima = {field: max(r[field] for r in rows) for field in
              ("q_peak", "old_cpu_gpu_paper", "old_cpu_gpu_xyz", "old_restart", "new_restart")}
    require(maxima["old_cpu_gpu_paper"] <= 1e-5 and maxima["old_cpu_gpu_xyz"] <= 1e-6,
            "local H vs historical GPU residual drift")
    report = dict(controls, core_points=sum(r["n"] for r in rows if r["core"]),
                  extra_points=sum(r["n"] for r in rows if not r["core"]),
                  local_replay=local, **historical,
                  core_q_peak=max(r["q_peak"] for r in rows if r["core"]),
                  extra_q_peak=max(r["q_peak"] for r in rows if not r["core"]),
                  maxima=maxima, gpu_measured=False,
                  restart_above_strict=local["restart_above_strict"])
    require((report["core_points"], report["extra_points"]) == (1920, 2052), "precision inventory")
    return report, anchor


def assess(volume: np.ndarray) -> dict:
    """Return all G3/G4/G5 findings. Invalid inputs or invalid controls raise ValueError."""
    require(isinstance(volume, np.ndarray) and volume.shape == (65, 65, 65, 3)
            and volume.dtype == np.dtype("<f4"), "expected a 65^3 x 3 FP32 volume")
    require(np.isfinite(volume).all() and volume.min() >= 0 and volume.max() <= 5,
            "nonfinite or out-of-range density")
    e = scope.load_evidence()
    require(e["result"]["inputs"] == prior.GRID_PIN, "grid pin")
    old = e["old"]
    touched = (old.view("<u4") != volume.view("<u4")).any(axis=3)
    vertices = [tuple(v) for v in np.argwhere(touched).tolist()]
    cells = [tuple(v) for v in chroma.neighbors(vertices).tolist()] if vertices else []
    errors = []
    extent = d.peak(old, volume)
    if extent > .45:
        errors.append("G4 density shift")
    faces = d.seams(cells, old, volume)
    incidence = scope.boundary_info(cells)
    faces["walls"] = incidence["outer_wall_faces"]
    require(faces["shared"] == incidence["shared_pair_count"] and
            faces["exterior"] == incidence["outside_region_adjacent_faces"] and
            2*faces["shared"]+faces["exterior"]+faces["walls"] == 6*len(cells), "face inventory")
    if faces["max_density_gap"]:
        errors.append("G4 discontinuous boundary")
    rows, _ = d.patch_report(e["grids"], e["constants"], old, volume)
    gray = _gray(rows, errors)
    profiles = _profiles(e, volume, errors)
    local = _local(e, volume, errors)
    guards = _guards(e, volume, rows, touched, errors)
    color = _colors(e, volume, touched, vertices, cells, errors)
    precision, black = _precision(e, volume, rows, errors)
    return dict(errors=errors, changed=len(vertices), cells=len(cells), faces=faces,
                max_density_change=extent, G3=_counts(gray, profiles, local),
                gray=gray, profiles=profiles, local=local, guards=guards,
                color=color, precision=precision, black_anchor=black)
