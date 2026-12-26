"""Read RAW-02E fixed-grid dumps without mixing exposure, density and RGB units."""
import argparse
import importlib.util
import json
import math
from pathlib import Path

import numpy as np

DOMAINS = {
    "source": "linear_ProPhoto", "input": "linear_ProPhoto",
    "metered": "linear_ProPhoto", "base": "linear_ProPhoto",
    "exposed": "film_layer_exposure", "halation": "film_layer_exposure",
    "negative": "negative_density", "paper": "paper_density",
    "xyz": "XYZ", "glare": "XYZ", "linear": "linear_ProPhoto",
    "unsharp": "linear_ProPhoto", "scanner": "linear_ProPhoto",
    "edr": "linear_ProPhoto", "grade_in": "linear_ProPhoto",
    "grade": "linear_ProPhoto", "matrix": "linear_sRGB", "target": "linear_sRGB",
}
WEIGHTS = {"linear_ProPhoto": np.array([.288, .7119, .0001]),
           "linear_sRGB": np.array([.2126, .7152, .0722])}


def read_grid(directory, name, width, height):
    if name not in DOMAINS:
        raise ValueError("stage name")
    directory = Path(directory)
    expected = np.array([width, height], dtype="<u4").tobytes()
    if (directory / (name + ".wh")).read_bytes() != expected:
        raise ValueError("stage dimensions")
    count = len(range(8, height, 16)) * len(range(8, width, 16))
    path = directory / name
    if path.stat().st_size != count * 3 * 4:
        raise ValueError("stage length")
    a = np.fromfile(path, dtype="<f4").reshape(-1, 3)
    if not np.isfinite(a).all():
        raise ValueError("nonfinite stage")
    return a


def masks(spec, margin):
    w, h = spec["width"], spec["height"]
    if not isinstance(w, int) or not isinstance(h, int) or w < 32 or h < 32:
        raise ValueError("fixture size")
    if margin < 0 or not isinstance(margin, int):
        raise ValueError("patch margin")
    xx, yy = np.meshgrid(np.arange(8, w, 16), np.arange(8, h, 16))
    seen = set()
    result = []
    for patch in spec["patches"]:
        name, rect = patch["name"], patch["rect"]
        if name in seen or not isinstance(name, str) or len(rect) != 4:
            raise ValueError("patch identity")
        seen.add(name)
        x0, y0, x1, y1 = rect
        if any(type(v) is not int for v in rect) or not 0 <= x0 < x1 <= w or not 0 <= y0 < y1 <= h:
            raise ValueError("patch bounds")
        mask = ((xx >= x0 + margin) & (xx < x1 - margin) &
                (yy >= y0 + margin) & (yy < y1 - margin)).ravel()
        if not mask.any():
            raise ValueError("empty patch")
        result.append((patch, mask))
    if not result:
        raise ValueError("empty fixture")
    return result


def native_stats(a, domain):
    if domain not in set(DOMAINS.values()) or a.ndim != 2 or a.shape[1] != 3 or not len(a):
        raise ValueError("stage domain or shape")
    if not np.isfinite(a).all():
        raise ValueError("nonfinite")
    q = np.percentile(a.astype(float), [5, 50, 95], axis=0)
    out = dict(samples=len(a), min=a.min(axis=0).astype(float).tolist(),
               max=a.max(axis=0).astype(float).tolist(), mean=a.mean(axis=0, dtype=float).tolist(),
               p05=q[0].tolist(), p50=q[1].tolist(), p95=q[2].tolist(),
               zero=int(np.all(a == 0, axis=1).sum()), negative=int((a < 0).sum()))
    if domain in WEIGHTS:
        y = a.astype(float) @ WEIGHTS[domain]
        out["y"] = dict(zip(("p05", "p50", "p95"), np.percentile(y, [5, 50, 95]).tolist()))
    return out


def uniform_meter_expectation(source):
    """Only for a uniform frame; this is not a chart P50 exposure estimate."""
    a = np.asarray(source)
    if a.ndim != 2 or a.shape[1] != 3 or not len(a) or not np.isfinite(a).all():
        raise ValueError("source")
    spread = np.ptp(a.astype(float), axis=0)
    if np.max(spread) > 2e-5:
        raise ValueError("nonuniform source")
    y = float(np.mean(a.astype(float) @ WEIGHTS["linear_ProPhoto"]))
    if y <= 0:
        raise ValueError("zero luminance")
    return -math.log2(y / .184)


def diagnose(manifest, fixture, directory):
    if manifest.get("schema") != 1 or manifest.get("kind") != "encoded_srgb_rgb16":
        raise ValueError("manifest schema")
    spec = manifest["fixtures"][fixture]
    selections = masks(spec, manifest["margin"])
    directory = Path(directory)
    stages, grids = {}, {}
    for name, domain in DOMAINS.items():
        a_path, meta_path = directory / name, directory / (name + ".wh")
        if a_path.exists() != meta_path.exists():
            raise ValueError("incomplete stage")
        if not a_path.exists():
            continue
        a = read_grid(directory, name, spec["width"], spec["height"])
        grids[name] = a
        stages[name] = dict(domain=domain, patches={
            p["name"]: native_stats(a[m], domain) for p, m in selections})
    if "source" not in grids or "target" not in grids:
        raise ValueError("missing endpoint")
    evpath = directory / "ev"
    ev = None
    if evpath.exists():
        if evpath.stat().st_size != 8:
            raise ValueError("EV length")
        ev = float(np.fromfile(evpath, dtype="<f8")[0])
        if not math.isfinite(ev) or abs(ev) > 32:
            raise ValueError("EV range")
    checks = {}
    if "input" in grids and "metered" in grids:
        if ev is None:
            checks["ev_not_recorded"] = True
            checks["metered_vs_input_identity_max_abs"] = float(np.max(np.abs(
                grids["metered"].astype(float) - grids["input"].astype(float))))
        else:
            expected = grids["input"] * np.float32(2 ** ev)
            checks["metered_vs_input_gain_max_abs"] = float(np.max(np.abs(
                grids["metered"].astype(float) - expected.astype(float))))
    if spec.get("uniform"):
        try:
            checks["uniform_expected_auto_ev"] = uniform_meter_expectation(grids["source"])
        except ValueError as exc:
            checks["uniform_expected_auto_ev_unavailable"] = str(exc)
        if ev is not None and "uniform_expected_auto_ev" in checks:
            checks["actual_minus_expected_auto_ev"] = ev - checks["uniform_expected_auto_ev"]
    if "switches" in [p.name for p in directory.iterdir()]:
        data = (directory / "switches").read_bytes()
        if len(data) != 12:
            raise ValueError("switches length")
        checks["scene_latitude_scene_curve_minilab"] = np.frombuffer(data, dtype="<u4").tolist()
    effective = None
    if (directory / "effective_config").exists():
        module_spec = importlib.util.spec_from_file_location(
            "raw02g_effective", Path(__file__).with_name("effective.py"))
        module = importlib.util.module_from_spec(module_spec)
        module_spec.loader.exec_module(module)
        effective = module.read_effective(directory / "effective_config")
    return dict(schema=1, fixture=fixture, width=spec["width"], height=spec["height"],
                effective_config=effective,
                actual_ev=ev, stages=stages, checks=checks,
                limitation="native units; RGB statistics do not assign density-stage causal shares")


def compare(reference, changed):
    """Within-domain patch deltas; no linear weights or logarithms on density."""
    if (reference["fixture"], reference["width"], reference["height"]) != (
            changed["fixture"], changed["width"], changed["height"]):
        raise ValueError("different fixtures")
    rows = []
    for stage in sorted(reference["stages"].keys() & changed["stages"].keys()):
        r, c = reference["stages"][stage], changed["stages"][stage]
        if r["domain"] != c["domain"] or r["patches"].keys() != c["patches"].keys():
            raise ValueError("different stage domain or patches")
        for key in r["patches"]:
            before, after = r["patches"][key], c["patches"][key]
            row = dict(stage=stage, domain=r["domain"], patch=key,
                       delta_p50=(np.array(after["p50"]) - before["p50"]).tolist())
            if r["domain"] in WEIGHTS:
                y0, y1 = before["y"]["p50"], after["y"]["p50"]
                row["delta_y_p50"] = y1 - y0
                row["ratio_y_p50"] = y1 / y0 if y0 > 0 else None
                row["delta_y_ev"] = math.log2(y1 / y0) if y0 > 0 and y1 > 0 else None
            rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--fixture", required=True)
    parser.add_argument("--trace", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--reference", type=Path)
    args = parser.parse_args()
    report = diagnose(json.loads(args.manifest.read_text(encoding="utf8")),
                      args.fixture, args.trace)
    if args.reference:
        report["delta"] = compare(json.loads(args.reference.read_text(encoding="utf8")), report)
    with args.out.open("x", encoding="utf8") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
    print("wrote native-stage patch response")


if __name__ == "__main__":
    main()
