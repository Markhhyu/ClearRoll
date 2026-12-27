"""B2 offline accounting. All branches are fixed before device capture."""

import json
from pathlib import Path

import numpy as np

if __package__:
    from . import scan_fixture as f
    from . import scan_optics as optics
else:
    import scan_fixture as f
    import scan_optics as optics


must = f.must


def peak(v):
    must(np.isfinite(v).all(), "nonfinite peak")
    return float(np.abs(v).max())


def same(a, b):
    return a.shape == b.shape and a.dtype == b.dtype and a.tobytes() == b.tobytes()


def group(data, kind, number):
    index = [0, 2, 3, 1] if kind == "L" else [4 * number + j for j in range(4)]
    expected = kind == "L" or number < 2
    block = {k: v[index] for k, v in data.items() if k not in ("U", "W")}
    must(np.all(block["compressed"] == expected), "version output")
    for k, v in block.items():
        must(same(v[1], v[2]), "D65 mismatch at " + k)
    must(same(block["surface"], block["pre"]), "glare path")
    x, y = f.points(kind).T
    block["code"] = block["X"][:, y, x, :3].astype(np.int64)
    return block


def diff(series):
    return np.stack((series[1] - series[0], series[3] - series[0], series[2] - series[1]))


def original(block, chart):
    x = block["X"][:, :, :, :3]
    if chart:
        representative = block["code"][:, :24]
        signed = diff(representative)
        old = diff(representative / 65535.0)
        high = np.abs(signed).max(axis=(1, 2))
        exact = [500 * int(high[0]) > 65535, 100 * int(high[1]) > 65535, 5000 * int(high[2]) < 65535]
        factor = 1
    else:
        old = diff((x.astype(np.float64) / 65535.0).mean(axis=(1, 2)))
        raw = optics.gray_checks(*x)
        order = ("scan", "view", "no_double_adaptation")
        signed = np.array([raw["signed_sums"][key] for key in order])
        exact = [raw[key] for key in order]
        factor = 128 * 128
    peaks = [peak(v) for v in old]
    passed = [peaks[0] > 0.002, peaks[1] > 0.01, peaks[2] < 0.0002]
    must(passed == exact, "integer vs historical boundary")
    return {"peak": peaks, "passed": passed, "signed": signed.tolist(), "divisor": factor}


def check_light(g, materials, chart):
    full = slice(24) if chart else slice(1)

    def integrate(cmy, name, short=False):
        return optics.integrate(
            cmy, materials["base"], materials["dyes"], materials[name], materials["cmf"], truncate=short
        )

    whites = {k: optics.white(materials[k], materials["cmf"]) for k in ("D50", "D65", "A")}

    def mat(scan, view):
        return optics.matrix(
            whites[scan], whites[view], materials["white"], materials["rgb"], materials["cat"]
        )

    exact = []
    vectors = []
    xyz_error = []
    mat_error = []
    post_delta = []
    wrong = []
    short = []
    for i, case in enumerate(f.CASES):
        source, view = f.LIGHTS[case]
        cmy = g["paper"][i]
        xyz = g["xyz"][i].astype(float)
        ref = integrate(cmy, source)
        xerr = peak(ref - xyz)
        must(xerr <= 1e-5, "XYZ")
        xyz_error.append(xerr)
        exact.append(ref)
        wrong.append(peak((xyz - integrate(cmy, "D65" if source == "D50" else "D50"))[full]))
        short.append(peak((xyz - integrate(cmy, source, True))[full]))
        if chart:
            must(wrong[-1] > 1e-3 and short[-1] > 1e-4, "insensitive spectral control")
        m = mat(source, view)
        mat_error.append(peak(g["matrix"][i] - m))
        must(mat_error[-1] <= 2.0e-12, "CAT02")
        v = g["pre"][i].astype(float) @ m.T
        post_delta.append(peak(g["post"][i] - v))
        if not g["compressed"][i]:
            must(post_delta[-1] <= 1.0e-5, "linear projection")
        vectors.append(v)
    baseline = g["pre"][3].astype(float)
    omit = baseline @ mat("D50", "D50").T
    # Deliberate error: normalize the simulated viewing white back to the
    # output white. This can erase the entire proofing effect.
    cat = materials["cat"]
    change = np.linalg.solve(cat, np.diag((cat @ whites["A"]) / (cat @ whites["D50"])) @ cat)
    wash = baseline @ (mat("A", "A") @ change).T
    left = peak((omit - vectors[3])[full])
    right = peak((wash - vectors[3])[full])
    if chart:
        must(min(left, right) > 1e-3, "insensitive viewing control")
    # Check both paths of the 2x2 counterfactual. Allow different paper
    # densities: those are an upstream effect, not a scan integral error.
    rb, rs = exact[:2]
    cross = integrate(g["paper"][0], "D65")
    back = integrate(g["paper"][1], "D50")
    xyz = g["xyz"].astype(float)
    residual = (xyz[1] - xyz[0]) - (rs - rb)
    must(peak(residual) <= 2.0e-5 and peak((xyz[3] - xyz[0]) - (exact[3] - rb)) <= 2.0e-5, "closure")
    if same(g["paper"][3], g["paper"][0]):
        must(same(g["xyz"][3], g["xyz"][0]), "viewing changed fixed scan")
    return {
        "xyz": max(xyz_error),
        "matrix": max(mat_error),
        "post": max(post_delta),
        "wrong": wrong,
        "short": short,
        "omit": left,
        "wash": right,
        "coincide": peak(wash - omit),
        "split": [
            peak(v[full]) for v in (cross - rb, rs - cross, back - rb, rs - back, xyz[1] - xyz[0], residual)
        ],
        "matrix_change": [peak(g["matrix"][j] - g["matrix"][0]) for j in (1, 3)],
    }, np.stack(vectors)


def stage_changes(g, rgb, compare, where):
    values = []
    for key in (*f.NODES, "code"):
        a = g[key].astype(float)
        values.append(peak((a[compare] - a[0])[where]))
    # Values in successive stages use different units. Do not subtract peaks.
    first = next((k for k, v in zip((*f.NODES, "code"), values, strict=True) if v > 0), None)
    pre = g["pre"].astype(float)
    m = g["matrix"]
    fixed = pre[compare] @ m[0].T
    return {
        "stages": values,
        "first": first,
        "raw_rgb": [peak(t[where]) for t in (fixed - rgb[0], rgb[compare] - fixed, rgb[compare] - rgb[0])],
    }


def chart_controls(g, gray):
    delta = diff(g["code"])
    upper = delta[0, :24]
    counts = np.max(np.abs(upper), axis=1)
    over = counts * 500 > 65535
    a = g["code"]
    full = gray["X"][:, :, :, :3].astype(np.int64)
    at_center = gray["code"][:, 0]
    at_mean = full.mean(axis=(1, 2))
    values = a[:, [20, 44, 48], :]
    return {
        "max_codes": counts.tolist(),
        "over": int(over.sum()),
        "gray_over": int(over[16:].sum()),
        "color_over": int(over[:16].sum()),
        "lower_over": int((np.abs(delta[0, 24:48]).max(axis=1) * 500 > 65535).sum()),
        "all_signed": delta.tolist(),
        "duplicate_output": peak(a[:, :24] - a[:, 24:48]),
        "duplicate_response": peak(delta[:, :24] - delta[:, 24:48]),
        "vs_gray_center": [peak(p - at_center) for p in np.moveaxis(values, 1, 0)],
        "vs_gray_mean": [peak(p - at_mean) for p in np.moveaxis(values, 1, 0)],
        "output_at_160": values.tolist(),
        "clipped_center_codes": int(((a[:, :24] == 0) | (a[:, :24] == 65535)).sum()),
    }


def evaluate(data, materials):
    results = {}
    groups = {}
    for kind in "LGT":
        for j, (pv, tier) in enumerate(f.MODES[:1] if kind == "L" else f.MODES):
            name = "L" if kind == "L" else kind + str(pv) + tier
            g = group(data[kind], kind, j)
            groups[name] = g
            chart = kind == "T"
            stats = original(g, chart)
            test, rgb = check_light(g, materials, chart)
            slices = (
                {"all": slice(24), "color": slice(16), "gray": slice(16, 24), "160": 20}
                if chart
                else {"all": slice(1)}
            )
            changes = {
                case: {k: stage_changes(g, rgb, i, where) for k, where in slices.items()}
                for case, i in (("S", 1), ("A", 3))
            }
            report = {
                "old": stats,
                "tests": test,
                "changes": changes,
                "compressed": bool(g["compressed"][0]),
            }
            if chart:
                report["chart"] = chart_controls(g, groups["G" + name[1:]])
            results[name] = report
    for key in groups["L"]:
        must(same(groups["L"][key], groups["G1live"][key]), "implicit version " + key)
    return results


def analyze(root, resources):
    data = {}
    flags = {}
    for kind in "LGT":
        data[kind], flags[kind] = f.combined(root, kind)
    materials = f.material(resources)
    return data, materials, {"paths": flags, "groups": evaluate(data, materials)}


if __name__ == "__main__":
    import sys

    _, _, out = analyze(*map(Path, sys.argv[1:]))
    print(json.dumps(out, allow_nan=False))
