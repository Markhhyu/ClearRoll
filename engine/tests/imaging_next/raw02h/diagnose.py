"""Offline RAW-02H replay on a completed, isolated synthetic batch."""
import argparse
import csv
import json
from pathlib import Path

import numpy as np
import tifffile

from isolate import deviations, section
from collect import CASES, exact_pair, require
from raw02h_capture import sibling
from raw02h_evidence import load, scan
import raw02h_replay as replay

GRID = ("source", "negative", "paper", "xyz")
OPTICAL = {"r": "o", "k": "t", "l": "v"}
LOGS = ("negative", "a", "v", "positive", "raw", "clamped", "outside", "q",
        "cell", "frac", "paper", "xyz")


def error(a, b):
    return float(np.max(np.abs(a.astype(float) - b.astype(float))))


def same_grid(work, ref, fields):
    for tag in fields:
        for suffix in ("", ".wh"):
            name = tag + suffix
            require((work / name).read_bytes() == (ref / name).read_bytes(), f"G drift {name}")


def optics(work, previous, mode):
    if previous is None:
        return None
    # Only the four named synthetic arms and their matching G optical controls.
    chart = mode in OPTICAL
    base = previous / ("chart1" if chart else "u02")
    ref = base / ((mode if chart else "r") + "Abase")
    same_grid(work, ref, GRID)
    require((work / "effective_config").read_bytes() == (ref / "effective_config").read_bytes(),
            "G effective mismatch")
    require(np.array_equal(np.load(ref / "export.npy", allow_pickle=False),
                           tifffile.imread(work / "export_4.tif")), "G export drift")
    if not chart:
        return None
    optical = base / (OPTICAL[mode] + "Abase")
    same_grid(work, optical, GRID[:2])
    effective = sibling("h_effective", "raw02g/effective.py")
    settings = effective.read_effective(ref / "effective_config")
    settings.update(minilab_active=False, minilab_executed=False)
    require(effective.read_effective(optical / "effective_config") == settings, "optical arm")
    resp = sibling("h_response", "raw02g/response.py")
    return resp.read_grid(optical, "xyz", 768, 512)


def evaluate(gpu, constants, lut):
    result = replay.replay(gpu["negative"], constants, lut)
    result["negative"] = gpu["negative"]
    result["xyz"] = scan(result["paper"], constants)
    # Isolate the sampler and the scanner by feeding the GPU intermediate into each.
    sampled = replay.sample(gpu["positive"], constants, lut)
    result["sampling_only"] = sampled["paper"]
    result["scan_only"] = scan(gpu["paper"], constants)
    # Equal log-positive implies equal physical positive, not equal LUT index.
    level = np.mean(result["positive"], axis=1, dtype=np.float32, keepdims=True)
    neutral = replay.sample(np.repeat(level, 3, axis=1), constants, lut)
    result["neutral_xyz"] = scan(neutral["paper"], constants)
    result["neutral_level"] = level[:, 0]
    result["neutral_outside"] = neutral["outside"]
    result["neutral_paper"] = neutral["paper"]
    return result


def components(row, key, a):
    for index, val in enumerate(a):
        row[f"{key}_{index}"] = val.item()


def select(gpu, result, optical, mode, name, mask):
    # Save a real grid tuple closest to the median Y. Never compose a fictitious
    # path from independently median-filtered channels, vertices or weights.
    indices = np.flatnonzero(mask)
    ys = gpu["xyz"][indices, 1].astype(float)
    mid = float(np.median(ys))
    i = indices[np.argmin(abs(ys - mid))]
    record = dict(mode=mode, patch=name, n=len(indices), x=int(i % 48)*16 + 8,
                  y=int(i // 48)*16 + 8, y_gpu=mid,
                  y_cpu=float(np.median(result["xyz"][mask, 1].astype(float))),
                  y_equal=float(np.median(result["neutral_xyz"][mask, 1].astype(float))),
                  y_optical=float(np.median(optical[mask, 1].astype(float))) if optical is not None else "",
                  y_min=float(min(ys)), y_max=float(max(ys)),
                  outside_channels=int(gpu["outside"][mask].sum()),
                  edge_channels=int(np.isin(gpu["q"][mask], [0., 64.]).sum()),
                  neutral_outside=int(result["neutral_outside"][mask].sum()),
                  neutral_level=result["neutral_level"][i].item())
    for key in LOGS:
        components(record, key, result[key][i])
        if key != "negative":
            prefix = "gpu_" if key in ("paper", "xyz") else "trace_"
            components(record, prefix + key, gpu[key][i])
        record["max_" + key] = error(result[key][mask], gpu[key][mask])
    for key in ("neutral_xyz", "neutral_paper", "sampling_only", "scan_only"):
        components(record, key, result[key][i])
    components(record, "trace_paper", gpu["trace_paper"][i])
    record["max_trace_vs_original"] = error(gpu["trace_paper"][mask], gpu["paper"][mask])
    record["max_sampling_only"] = error(result["sampling_only"][mask], gpu["paper"][mask])
    record["max_scan_only"] = error(result["scan_only"][mask], gpu["xyz"][mask])
    corners = []
    for ordinal, (vertex, weight) in enumerate(zip(result["vertices"][i], result["weights"][i])):
        bits = f"{ordinal:03b}"
        where = np.minimum(result["cell"][i] + np.array(list(bits), int), 64)
        corner = dict(mode=mode, patch=name, corner=bits, weight=weight.item())
        components(corner, "index", where)
        components(corner, "paper", vertex)
        corners.append(corner)
    return record, corners


def write(out, name, rows):
    with (out / f"RAW02H-{name}.csv").open("x", newline="", encoding="utf8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def validate(receipt, health):
    require(set(receipt["rows"]) == {m + arm for m, _, _ in CASES for arm in "XUH"}
            and all(row["watch"]["ok"] and not row["watch"]["flags"]
                    and row["watch"]["complete"] and row["watch"]["drain_points"] >= 3
                    for row in receipt["rows"].values())
            and receipt["rows"]["rX"]["watch"]["idle_points"] >= 60
            and {(p["control"], p["probe"]) for p in receipt["pairs"]} ==
            {(m + "X", m + arm) for m, _, _ in CASES for arm in "UH"}
            and len(receipt["pairs"]) == 8
            and all(exact_pair(row) for row in receipt["pairs"]),
            "incomplete batch")
    require(health["event4101"] == health["loss"] == 0 and health["count"] == 12, "device failure")


def optical_reference():
    path = Path(__file__).resolve().parents[4] / "docs/imaging-next/RAW02G-PATCHES.csv"
    reference = {}
    with path.open(encoding="utf8", newline="") as f:
        for row in csv.DictReader(f):
            if (row["sample"], row["set"], row["stage"], row["domain"]) != (
                    "chart", "synthetic", "xyz", "XYZ"):
                continue
            if row["mode"] not in OPTICAL.values() or not row["patch"].startswith("gray_"):
                continue
            key = (row["mode"], row["patch"])
            require(key not in reference and int(row["samples"]) == 36, "optical reference")
            # The second XYZ component, not the RGB-only median_y column.
            reference[key] = float(row["median_g"])
    return reference


def check_stages(row):
    for key in ("a", "v", "positive", "raw", "clamped", "trace_vs_original",
                "sampling_only", "paper", "xyz", "scan_only"):
        limit = 1e-6 if key in ("xyz", "scan_only") else 1e-5
        require(0 <= float(row["max_" + key]) <= limit, f"{key} residual")
    require(float(row["max_cell"]) == float(row["max_outside"]) == 0 and
            not any(int(row[k]) for k in ("edge_channels", "outside_channels", "neutral_outside")),
            "cell or domain")
    q = float(row["max_q"])
    failures = int(row["q_failed_points"])
    require(np.isfinite(q) and q >= 0 and 0 <= failures <= int(row["n"]) and
            (q > 1e-5) == (failures > 0) and
            row["q_status"] == ("FAIL" if failures else "PASS"), "q verdict")
    # Keep a failed q observable. Never certify it, or attribute a reversal
    # to this LUT if the failure remains after bypassing the upstream stages.
    require(all(0 <= float(row["q_max_from_" + k]) <= 1e-5 for k in ("v", "positive")),
            "unlocalized q residual")


def check_rows(rows):
    ref = optical_reference()
    for row in rows:
        check_stages(row)
        if row["mode"] in OPTICAL:
            expected = ref[OPTICAL[row["mode"]], row["patch"]]
            require(float(row["y_optical"]) == expected, "optical reference mismatch")
    data = {(row["mode"], row["patch"]): row for row in rows}
    for mode, start in (("r", -6), ("k", -7), ("l", -6)):
        a, b = [data[mode, f"gray_{step}"] for step in (start, start+1)]
        drop = float(a["y_gpu"]) - float(b["y_gpu"])
        require(drop >= 1e-4 and max(float(r["max_xyz"]) for r in (a, b)) <= 0.05*drop and
                all(r["q_status"] == "PASS" for r in (a, b)) and
                all(float(a[k]) > float(b[k]) for k in ("y_cpu", "y_equal")) and
                float(a["y_optical"]) < float(b["y_optical"]), "inversion not established")


def publish_id(proofs, receipt, rows, previous):
    # Explicit allow-list. Do not publish local paths, receipt bodies or process data.
    result = {k: v for k, v in proofs[0].items() if k not in ("mode", "config")}
    result["prior_grid_and_export_checked"] = previous is not None
    result["configs"] = {p["mode"]: p["config"] for p in proofs}
    result["builds"] = {k: {field: cfg[field] for field in
                           ("exe_sha256", "resources_files", "resources_manifest_sha256")}
                        for k, cfg in receipt["bindings"].items()}
    result["residual_max"] = {k: max(row[k] for row in rows)
                              for k in rows[0] if k.startswith("max_")}
    result["coordinate_exceptions"] = {r["mode"] + "/" + r["patch"]: r["q_failed_points"]
                                       for r in rows if r["q_failed_points"]}
    result["strict_paper_exceptions"] = [r["mode"] + "/" + r["patch"]
                                         for r in rows if r["max_paper"] > 2e-6]
    return result


def analyze(batch, resources, previous, out):
    gen = sibling("h_fixture", "raw02g/fixture.py")
    resp = sibling("h_response", "raw02g/response.py")
    receipt = json.loads((batch / "completed.json").read_text())
    validate(receipt, json.loads((batch / "health.json").read_text()))
    rows, corners, proofs = [], [], []
    reference = optical_reference()
    for mode, fixture, ev in CASES:
        work = batch / (mode + "H")
        lut, constants, gpu, proof = load(work, resources, mode, ev)
        proofs.append(proof)
        optical = optics(work, previous, mode)
        result = evaluate(gpu, constants, lut)
        for patch, mask in resp.masks(gen.description(fixture), gen.MARGIN):
            if patch["name"] not in ["uniform"] + [f"gray_{i}" for i in range(-8, -3)]:
                continue
            row, vertices = select(gpu, result, optical, mode, patch["name"], mask)
            row.update(deviations(gpu, result, constants, lut, mask))
            if previous is None and mode in OPTICAL:
                row["y_optical"] = reference[OPTICAL[mode], patch["name"]]
            rows.append(row)
            corners.extend(vertices)
        print(mode, proof["name"], proof["sampler"]["name"], "K", len(constants["x"]) // 3)
    require(len(rows) == 16 and len(corners) == 128, "sample set")
    for key in ("file_sha256", "device_sha256", "sampler", "scanner", "constants"):
        require(all(p[key] == proofs[0][key] for p in proofs), f"{key} drift")
    check_rows(rows)
    out.mkdir()
    write(out, "SECTION", list(section(constants, lut)))
    write(out, "PATH", rows)
    write(out, "CORNERS", corners)
    write(out, "CONSTANTS", [dict(key=key, index=i, fp32=float(v))
                              for key, a in sorted(constants.items()) for i, v in enumerate(a)])
    (out / "RAW02H-ID.json").write_text(json.dumps(publish_id(proofs, receipt, rows, previous), indent=2,
                                                    allow_nan=False) + "\n", encoding="utf8")
    print({k: max(row[k] for row in rows) for k in rows[0] if k.startswith("max_")})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("batch", "resources", "out"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--previous", type=Path, help="also verify local RAW-02G synthetic grids and exports")
    args = parser.parse_args()
    analyze(args.batch, args.resources, args.previous, args.out)
