"""RAW-03C synthetic batch analyzer (desensitized summary, CPU only).

Reads the private batch output directory produced by raw03c_run.py, checks
operator properties, compares A (and default) against the uninstrumented
baseline host per pixel, checks GPU stage output against the Python operator
model, and writes a summary without local paths, photo data or digest fields.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

import raw03c_ops as ops

GAIN_TOL = 1e-4
MODEL_TOL = 2e-4
_DIGEST_TOKENS = ("sha256", "sha1", "md5", "blake", "digest", "hash")


def strip_digests(value):
    """Recursively drop digest/hash fields from a summary before writing."""
    if isinstance(value, dict):
        return {
            key: strip_digests(item)
            for key, item in value.items()
            if not any(token in str(key).lower() for token in _DIGEST_TOKENS)
        }
    if isinstance(value, list):
        return [strip_digests(item) for item in value]
    return value


def load_f32(path: Path, w: int, h: int) -> np.ndarray:
    data = np.fromfile(path, dtype="<f4")
    if data.size != w * h * 3:
        raise ValueError(f"{path.name}: unexpected float32 element count {data.size}")
    return data.reshape(h, w, 3)


def load_rgba16(path: Path, w: int, h: int) -> np.ndarray:
    raw = path.read_bytes()
    if len(raw) != w * h * 8:
        raise ValueError(f"{path.name}: unexpected rgba16 byte count {len(raw)}")
    arr = np.frombuffer(raw, dtype="<u2").reshape(h, w, 4)
    return arr[..., :3].astype(np.int32)


def stage_stats(rgb: np.ndarray) -> dict:
    finite = np.isfinite(rgb)
    neg = finite & (rgb < 0.0)
    pos = finite & (rgb > 1.0)
    nonpos = finite & (rgb <= 0.0)
    zero = finite & (rgb == 0.0)
    return {
        "pixels": int(rgb.shape[0] * rgb.shape[1]),
        "nonfinite_pixels": int((~finite).any(axis=2).sum()),
        "negative_channels": [int(v) for v in neg.sum(axis=(0, 1))],
        "negative_pixels": int(neg.any(axis=2).sum()),
        "nonpositive_pixels": int(nonpos.all(axis=2).sum()),
        "above_one_channels": [int(v) for v in pos.sum(axis=(0, 1))],
        "above_one_pixels": int(pos.any(axis=2).sum()),
        "zero_channels": [int(v) for v in zero.sum(axis=(0, 1))],
        "all_zero_pixels": int(zero.all(axis=2).sum()),
        "min": [float(v) if np.isfinite(v) else None for v in rgb.min(axis=(0, 1))],
        "max": [float(v) if np.isfinite(v) else None for v in rgb.max(axis=(0, 1))],
    }


def final_stats(rgb16: np.ndarray) -> dict:
    clip = rgb16 >= 65535
    zero = rgb16 == 0
    return {
        "pixels": int(rgb16.shape[0] * rgb16.shape[1]),
        "clip_pixels": int(clip.any(axis=2).sum()),
        "all_zero_pixels": int(zero.all(axis=2).sum()),
        "zero_any_pixels": int(zero.any(axis=2).sum()),
        "clip_channels": [int(v) for v in clip.sum(axis=(0, 1))],
        "zero_channels": [int(v) for v in zero.sum(axis=(0, 1))],
        "min": [int(v) for v in rgb16.min(axis=(0, 1))],
        "max": [int(v) for v in rgb16.max(axis=(0, 1))],
    }


def center_slice(block: int) -> slice:
    offset = block // 4
    return slice(offset, block - offset)


def patch_summary(meta: dict, grade_in, grade_out, final) -> list[dict]:
    block = int(meta["block"])
    sl = center_slice(block)
    rows = []
    for item in meta["blocks"]:
        r, c = int(item["row"]), int(item["col"])
        y0, x0 = r * block, c * block
        region = final[y0:y0 + block, x0:x0 + block][sl, sl]
        entry = {
            "row": r, "col": c, "name": item["name"],
            "target_linear": item["rgb_linear"],
            "final_mean_rgb16": [round(float(v), 2) for v in region.mean(axis=(0, 1))],
            "final_clip_pixels": int((region >= 65535).any(axis=2).sum()),
            "final_all_zero_pixels": int((region == 0).all(axis=2).sum()),
            "final_pixels": int(region.shape[0] * region.shape[1]),
        }
        if grade_in is not None:
            gin = grade_in[y0:y0 + block, x0:x0 + block][sl, sl]
            entry["grade_in_mean"] = [round(float(v), 7) for v in gin.mean(axis=(0, 1))]
        if grade_out is not None:
            gout = grade_out[y0:y0 + block, x0:x0 + block][sl, sl]
            entry["grade_out_mean"] = [round(float(v), 7) for v in gout.mean(axis=(0, 1))]
            entry["grade_out_min"] = round(float(gout.min()), 7)
            entry["grade_out_negative_pixels"] = int((gout < 0).any(axis=2).sum())
        rows.append(entry)
    return rows


def ramp_summary(grade_in, grade_out, final) -> dict:
    h = final.shape[0]
    rows = slice(h // 4, h - h // 4)
    final_curve = final[rows].mean(axis=0)  # (w, 3)
    out = {
        "final_monotonic_non_decreasing": bool(np.all(np.diff(final_curve, axis=0) >= -1e-9)),
        "final_min_step": float(np.min(np.diff(final_curve, axis=0))),
        "final_max_step": float(np.max(np.diff(final_curve, axis=0))),
    }
    if grade_out is not None:
        lin = grade_out[rows].mean(axis=0)
        diffs = np.diff(lin, axis=0)
        out.update({
            "grade_monotonic_non_decreasing": bool(np.all(diffs >= -1e-7)),
            "grade_min_step": float(diffs.min()),
            "grade_max_step": float(diffs.max()),
            "grade_min": float(lin.min()),
            "grade_max": float(lin.max()),
            "grade_negative_x": int((lin < 0).any(axis=1).sum()),
        })
        if grade_in is not None:
            lin_in = grade_in[rows].mean(axis=0)
            out["input_max_abs_step_error"] = float(np.max(np.abs(np.diff(lin_in, axis=0))))
    return out


def compare_views(a_path: Path, b_path: Path, w: int, h: int) -> dict:
    a = load_rgba16(a_path, w, h)
    b = load_rgba16(b_path, w, h)
    diff = np.abs(a - b)
    return {
        "exact_bytes": a_path.read_bytes() == b_path.read_bytes(),
        "differing_pixels": int((diff != 0).any(axis=2).sum()),
        "max_abs_code_diff": int(diff.max()),
        "total_abs_code_diff": int(diff.sum()),
    }


def compare_exports(a_path: Path, b_path: Path) -> dict:
    import raw03c_run as runmod
    a = runmod.parse_tiff_rgb(a_path)
    b = runmod.parse_tiff_rgb(b_path)
    if (a["width"], a["height"], len(a["raw"])) != (b["width"], b["height"], len(b["raw"])):
        return {"shape_equal": False, "l1": None, "peak": None, "icc_equal": False}
    left = np.frombuffer(a["raw"], dtype="<u2").astype(np.int64)
    right = np.frombuffer(b["raw"], dtype="<u2").astype(np.int64)
    diff = np.abs(left - right)
    return {
        "shape_equal": True,
        "l1": int(diff.sum()),
        "peak": int(diff.max()) if diff.size else 0,
        "icc_equal": a["icc"] == b["icc"],
        "icc_bytes": len(a["icc"]),
    }


def operator_checks() -> dict:
    report = ops.property_report()
    failures = []
    inv04 = ops.invariant04_report()
    failures.extend(inv04["failures"])
    inv07 = ops.invariant07_report()
    failures.extend(inv07["failures"])
    for row in report["calibration"]:
        s = row["contrast_percent"]
        if s == 0:
            continue
        if not row["domain"] == "calibrated":
            failures.append(f"s={s}: unexpected domain {row['domain']}")
        target = max(row["g_A"], ops.SLOPE_FLOOR)
        if (abs(row["g_D"] - target) > 1e-9 or abs(row["g_C"] - target) > 1e-9
                or abs(row["g_D2"] - target) > 1e-9):
            failures.append(f"s={s}: calibrated slope {row['g_D']}/{row['g_C']}/{row['g_D2']} != {target}")
        if not (0.0 < row["g_C"] < ops.GAIN_CAP):
            failures.append(f"s={s}: C exponent outside range {row['g_C']}")
        if row["g_C"] > 1.0 and row["x_cap_C"] <= ops.MID_GREY * 2.0 ** 0.05:
            failures.append(f"s={s}: C cap enters +/-0.05EV local check")
        if -30 <= s <= 50 and row["g_C"] > 1.0 and row["x_cap_C"] <= ops.MID_GREY * ops.SQRT2:
            failures.append(f"s={s}: C cap enters midtone band")
        if row["g_C"] < 1.0 and row["x_cap_C"] >= ops.MID_GREY:
            failures.append(f"s={s}: C low-end cap above pivot")
    for arm, rows in report["arms"].items():
        for row in rows:
            s = row["contrast_percent"]
            if row["pivot_error"] > 1e-9:
                failures.append(f"{arm} s={s}: pivot error {row['pivot_error']}")
            if arm != "A" and row["min_secant"] < -1e-9:
                failures.append(f"{arm} s={s}: non-monotonic secant {row['min_secant']}")
            if arm == "A" and s > -83.3333 and row["min_secant"] < -1e-9:
                failures.append(f"A s={s}: unexpected non-monotonic secant")
            if not row["finite"]:
                failures.append(f"{arm} s={s}: non-finite")
            if row["max_secant"] > ops.GAIN_CAP + GAIN_TOL:
                failures.append(f"{arm} s={s}: slope above cap {row['max_secant']}")
            if row["max_true_derivative"] > ops.GAIN_CAP + GAIN_TOL:
                failures.append(f"{arm} s={s}: true derivative above cap")
            if s == 0:
                if row["identity_at_zero"] != 0.0:
                    failures.append(f"{arm} s=0: identity error {row['identity_at_zero']}")
                if row["zero_value"] != 0.0:
                    failures.append(f"{arm} s=0: zero value {row['zero_value']}")
                continue
            if arm == "A":
                expected_zero = ops.MID_GREY * (1.0 - ops.slope_a(s))
                if abs(row["zero_value"] - expected_zero) > 1e-9:
                    failures.append(f"A s={s}: zero {row['zero_value']} != {expected_zero}")
                if abs(row["low_end_true_derivative"] - ops.slope_a(s)) > 1e-9:
                    failures.append(f"A s={s}: low-end derivative {row['low_end_true_derivative']}")
                if row["rgb_ratio_bounded"] or row["rgb_ratio_bound_kind"] != "unbounded":
                    failures.append(f"A s={s}: RGB ratio should be unbounded")
                db = row.get("math_derivative_bounds")
                if not db or abs(db[0] - ops.slope_a(s)) > 1e-9 or abs(db[1] - ops.slope_a(s)) > 1e-9:
                    failures.append(f"A s={s}: math derivative bounds {db}")
                if row.get("math_ratio_bounds") is not None:
                    failures.append(f"A s={s}: math ratio bounds should be unbounded")
            else:
                if abs(row["zero_value"]) > 1e-12:
                    failures.append(f"{arm} s={s}: zero maps to {row['zero_value']}")
                if row["negative_identity_error"] > 1e-9:
                    failures.append(f"{arm} s={s}: negative identity error")
                expected_kind = {"C": "gain_cap", "D": "piecewise_bounded",
                                 "D2": "d2_piecewise"}[arm]
                if not row["rgb_ratio_bounded"] or row["rgb_ratio_bound_kind"] != expected_kind:
                    failures.append(f"{arm} s={s}: RGB ratio bound missing")
                if row["max_rgb_ratio"] > ops.GAIN_CAP + GAIN_TOL:
                    failures.append(f"{arm} s={s}: RGB ratio above cap {row['max_rgb_ratio']}")
                db = row.get("math_derivative_bounds")
                rb = row.get("math_ratio_bounds")
                if not db or not rb:
                    failures.append(f"{arm} s={s}: math bounds missing")
                else:
                    if row["sampled_max_true_derivative"] > db[1] + GAIN_TOL:
                        failures.append(f"{arm} s={s}: sampled derivative above math bound {db}")
                    if row["sampled_max_true_derivative"] < db[0] - GAIN_TOL:
                        failures.append(f"{arm} s={s}: sampled derivative below math bound {db}")
                    if row["sampled_max_rgb_ratio"] > rb[1] + GAIN_TOL:
                        failures.append(f"{arm} s={s}: sampled ratio above math bound {rb}")
                    if row["sampled_max_rgb_ratio"] < rb[0] - GAIN_TOL:
                        failures.append(f"{arm} s={s}: sampled ratio below math bound {rb}")
                if arm == "D":
                    if abs(row["low_end_true_derivative"] - 1.0) > 1e-9:
                        failures.append(f"{arm} s={s}: low-end derivative "
                                        f"{row['low_end_true_derivative']} != 1")
                elif arm == "D2":
                    expected = 0.0 if s > 0 else 1.0
                    if abs(row["low_end_true_derivative"] - expected) > 1e-9:
                        failures.append(f"D2 s={s}: low-end derivative "
                                        f"{row['low_end_true_derivative']} != {expected}")
                elif arm == "C":
                    expected = ops.GAIN_CAP if s < 0 else 0.0
                    if abs(row["low_end_true_derivative"] - expected) > 1e-9:
                        failures.append(f"C s={s}: low-end derivative "
                                        f"{row['low_end_true_derivative']} != {expected}")
            chroma = row.get("chromaticity")
            if chroma:
                if chroma["neutral_channel_spread"] > 1e-6:
                    failures.append(f"{arm} s={s}: neutral spread {chroma['neutral_channel_spread']}")
                if not math.isfinite(chroma["chromaticity_ratio_max_abs_error"]):
                    failures.append(f"{arm} s={s}: non-finite chromaticity error")
                if arm in ("D", "D2") and chroma["chromaticity_ratio_max_abs_error"] > 1e-4:
                    failures.append(f"{arm} s={s}: chromaticity not preserved")
                if chroma["chroma_relative_shift_max"] > ops.GAIN_CAP:
                    failures.append(f"{arm} s={s}: chroma shift above cap")
    return {
        "ok": not failures, "failures": failures,
        "calibration": report["calibration"],
        "properties": report["arms"],
        "invariant04": inv04,
        "invariant07": inv07,
    }


def analyze(out_dir: Path, cases: dict, batch: dict) -> dict:
    op_checks = operator_checks()
    failures = list(op_checks["failures"])
    runs = []
    for item in batch["runs"]:
        label = item["label"]
        work = out_dir / label
        meta_path = work / "run.json"
        if not meta_path.is_file():
            runs.append({"label": label, "status": "missing_meta"})
            continue
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        view_meta = meta.get("view") or {}
        w, h = int(view_meta.get("width", 0)), int(view_meta.get("height", 0))
        entry = {
            "label": label, "host": meta.get("host"), "op": meta.get("op"),
            "case": meta.get("case"), "recipe": meta.get("recipe"),
            "process_version": meta.get("process_version", 2),
            "no_film": meta.get("no_film", True),
            "sequence": meta.get("sequence"), "stage": meta.get("stage"),
            "status": meta.get("status"), "error": meta.get("error"),
            "adjustments": meta.get("adjustments"),
            "view": view_meta, "receipt_ok": meta.get("receipt_ok"),
            "receipt_lines": meta.get("receipt_lines"),
            "memory_report": meta.get("memory_report"),
            "heaps": meta.get("heaps"),
            "admission": meta.get("admission"),
            "watch": meta.get("watch"),
            "watch_error": meta.get("watch_error"),
            "stages_log_present": meta.get("stages_log_present"),
            "stages_log_lines": meta.get("stages_log_lines"),
            "stages_end_ok": meta.get("stages_end_ok"),
            "stages_audit_faults": meta.get("stages_audit_faults"),
            "stages_pending_bytes": meta.get("stages_pending_bytes"),
            "calls": meta.get("calls"),
            "elapsed_s": meta.get("elapsed_s"),
        }
        if meta.get("status") == "ok" and w > 0 and h > 0:
            final = load_rgba16(work / "view.u16", w, h)
            entry["final"] = final_stats(final)
            stage = work / "stage"
            grade_in = grade_out = None
            if (meta.get("stage") and (stage / "grade_in.f32").is_file()
                    and (stage / "grade.f32").is_file()):
                grade_in = load_f32(stage / "grade_in.f32", w, h)
                grade_out = load_f32(stage / "grade.f32", w, h)
                entry["grade_in"] = stage_stats(grade_in)
                entry["grade_out"] = stage_stats(grade_out)
                arm = (meta.get("receipt") or meta.get("receipt_last") or {}).get("raw03c_op")
                if arm in ops.ARMS and int(meta.get("process_version", 2)) == 2:
                    predicted = ops.grade_model(grade_in, meta.get("adjustments"), arm)
                    diff = np.abs(predicted - grade_out)
                    pred_stats = stage_stats(predicted)
                    entry["model"] = {
                        "arm": arm,
                        "max_abs_diff": float(diff.max()),
                        "mean_abs_diff": float(diff.mean()),
                        "negative_pixels_match": pred_stats["negative_pixels"] == entry["grade_out"]["negative_pixels"],
                        "nonpositive_pixels_match": pred_stats["nonpositive_pixels"] == entry["grade_out"]["nonpositive_pixels"],
                        "above_one_pixels_match": pred_stats["above_one_pixels"] == entry["grade_out"]["above_one_pixels"],
                        "ok": bool(float(diff.max()) <= MODEL_TOL),
                    }
            case_name = meta.get("case")
            if case_name == "patches" and "patches" in cases:
                entry["patches"] = patch_summary(cases["patches"], grade_in, grade_out, final)
                if grade_in is not None and grade_out is not None:
                    color_rows = []
                    for item in cases["patches"]["blocks"]:
                        if item["row"] != 2 or item["name"].endswith("_dup"):
                            continue
                        block = int(cases["patches"]["block"])
                        sl = center_slice(block)
                        y0, x0 = item["row"] * block, item["col"] * block
                        gin = grade_in[y0:y0 + block, x0:x0 + block][sl, sl].mean(axis=(0, 1))
                        gout = grade_out[y0:y0 + block, x0:x0 + block][sl, sl].mean(axis=(0, 1))
                        h_in, c_in, _ = ops.oklab_hue_chroma(gin.astype(np.float64))
                        h_out, c_out, _ = ops.oklab_hue_chroma(gout.astype(np.float64))
                        dh = float((h_out - h_in + 180.0) % 360.0 - 180.0)
                        color_rows.append({
                            "name": item["name"],
                            "hue_shift_deg": dh,
                            "hue_in": float(h_in), "hue_out": float(h_out),
                            "Y_in": float(gin.astype(np.float64) @ ops.LUMA.astype(np.float64)),
                            "chroma_ratio": float(c_out / max(c_in, 1e-12)),
                        })
                    entry["color_audit"] = color_rows
            if case_name == "ramp":
                entry["ramp"] = ramp_summary(grade_in, grade_out, final)
        runs.append(entry)

    # A (and default) against the uninstrumented baseline host, per pixel.
    comparisons = []
    for entry in runs:
        if entry.get("host") not in ("baseline", "control") or entry.get("status") != "ok":
            continue
        case, recipe = entry.get("case"), entry.get("recipe")
        pv, film = entry.get("process_version", 2), entry.get("no_film", True)
        base_label = entry["label"]
        for other in runs:
            if (other.get("host") == "probe" and other.get("status") == "ok"
                    and other.get("case") == case and other.get("recipe") == recipe
                    and other.get("process_version", 2) == pv
                    and other.get("no_film", True) == film
                    and (other.get("op") in ("A", "default")
                         or recipe in ("zero", "disabled", "film_c0"))):
                w, h = int(entry["view"]["width"]), int(entry["view"]["height"])
                comp = compare_views(out_dir / base_label / "view.u16",
                                     out_dir / other["label"] / "view.u16", w, h)
                base_calls = entry.get("calls") or []
                probe_calls = other.get("calls") or []
                surfaces = {"view_exact": comp["exact_bytes"]}
                view_files = []
                for i in range(1, 8):
                    p1 = out_dir / base_label / f"view_{i}.u16"
                    p2 = out_dir / other["label"] / f"view_{i}.u16"
                    if p1.is_file() and p2.is_file():
                        view_files.append({"index": i, "identical": p1.read_bytes() == p2.read_bytes()})
                surfaces["views"] = view_files
                for method in ("render_proof", "export_frame"):
                    b_list = [c for c in base_calls if c.get("method") == method]
                    p_list = [c for c in probe_calls if c.get("method") == method]
                    if method == "render_proof" and b_list and p_list:
                        b1 = out_dir / base_label / f"proof_{b_list[-1]['index']}.bin"
                        p1 = out_dir / other["label"] / f"proof_{p_list[-1]['index']}.bin"
                        if b1.is_file() and p1.is_file():
                            bb, pb = b1.read_bytes(), p1.read_bytes()
                            if len(bb) == len(pb):
                                peak = max((abs(x - y) for x, y in zip(bb, pb)), default=0)
                                surfaces["proof_peak"] = int(peak)
                                surfaces["proof_exact"] = bb == pb
                            else:
                                surfaces["proof_exact"] = False
                                surfaces["proof_peak"] = None
                    if method == "export_frame" and b_list and p_list:
                        b1 = out_dir / base_label / f"export_{b_list[-1]['index']}.tif"
                        p1 = out_dir / other["label"] / f"export_{p_list[-1]['index']}.tif"
                        if b1.is_file() and p1.is_file():
                            surfaces["export"] = compare_exports(b1, p1)
                comparisons.append({
                    "baseline": base_label, "probe": other["label"],
                    "case": case, "recipe": recipe, "op": other["op"],
                    "process_version": pv, "no_film": film,
                    "width": w, "height": h, **comp, "surfaces": surfaces,
                })

    # Only the target operator may change: grade_in must match across arms.
    input_groups = {}
    for entry in runs:
        if entry.get("host") == "probe" and entry.get("status") == "ok" and "grade_in" in entry:
            key = (entry.get("case"), entry.get("recipe"),
                   entry.get("process_version", 2), entry.get("no_film", True))
            input_groups.setdefault(key, []).append(entry)
    input_checks = []
    for (case, recipe, pv, film), group in sorted(input_groups.items()):
        if len(group) < 2:
            continue
        ref = group[0]
        ref_path = out_dir / ref["label"] / "stage" / "grade_in.f32"
        ref_bytes = ref_path.read_bytes()
        same = []
        for other in group[1:]:
            other_bytes = (out_dir / other["label"] / "stage" / "grade_in.f32").read_bytes()
            same.append({"label": other["label"], "identical": ref_bytes == other_bytes})
        input_checks.append({"case": case, "recipe": recipe,
                             "process_version": pv, "no_film": film,
                             "reference": ref["label"], "comparisons": same})

    # GPU colour audit on the synthetic colour patches (INV-07).
    color_groups = {}
    for entry in runs:
        if (entry.get("host") == "probe" and entry.get("case") == "patches"
                and "color_audit" in entry and entry.get("recipe") in
                ("pos15", "neg25", "neg50", "c50", "c100")
                and entry.get("no_film", True) and entry.get("process_version", 2) == 2):
            key = (entry.get("recipe"), entry.get("process_version", 2), entry.get("no_film", True))
            color_groups.setdefault(key, {})[entry.get("op")] = entry["color_audit"]
    color_checks = []
    warnings = []
    contrast_by_recipe = {"pos15": 0.15, "neg25": -0.25, "neg50": -0.50, "c50": 0.50, "c100": 1.00}
    for key, arms in sorted(color_groups.items(), key=lambda kv: str(kv[0])):
        a_rows = {r["name"]: r for r in arms.get("A", [])}
        for arm in ("C", "D", "D2"):
            if arm not in arms or not a_rows:
                continue
            rows = {r["name"]: r for r in arms[arm]}
            max_abs = 0.0
            max_deg = 0.0
            max_diff = 0.0
            max_abs_prot = 0.0
            max_deg_prot = 0.0
            c = contrast_by_recipe.get(key[0], 0.0)
            for name, row in rows.items():
                if name not in a_rows:
                    continue
                a = a_rows[name]
                max_abs = max(max_abs, abs(row["hue_shift_deg"]))
                max_deg = max(max_deg, abs(row["hue_shift_deg"]) - abs(a["hue_shift_deg"]))
                max_diff = max(max_diff, abs((row["hue_out"] - a["hue_out"] + 180.0) % 360.0 - 180.0))
                if 0.01 <= row["Y_in"] <= 0.40 and -0.30 <= c <= 0.50:
                    max_abs_prot = max(max_abs_prot, abs(row["hue_shift_deg"]))
                    max_deg_prot = max(max_deg_prot,
                                       abs(row["hue_shift_deg"]) - abs(a["hue_shift_deg"]))
            ok = max_abs_prot <= 12.0 and max_deg_prot <= 3.0
            if not ok:
                warnings.append(f"GPU INV-07 protection line {arm} {key}: "
                                f"abs={max_abs_prot:.2f} deg={max_deg_prot:.2f}")
            color_checks.append({
                "recipe": key[0], "process_version": key[1], "no_film": key[2],
                "arm": arm, "max_abs_hue_shift_deg": max_abs,
                "max_hue_degradation_vs_A_deg": max_deg,
                "max_hue_vs_A_deg": max_diff,
                "max_abs_hue_shift_deg_protection": max_abs_prot,
                "max_hue_degradation_vs_A_deg_protection": max_deg_prot,
                "ok": ok,
            })

    watch_ok_count = 0
    max_idle_points = 0
    for item in batch.get("runs", []):
        max_idle_points = max(max_idle_points, int(item.get("idle_points") or 0))
    if max_idle_points < 60:
        failures.append(f"batch idle points below 60: {max_idle_points}")
    resource_rows = []
    for comp in comparisons:
        if not comp["exact_bytes"]:
            failures.append(f"arm differs from baseline: {comp['probe']} vs {comp['baseline']}")
        surfaces = comp.get("surfaces", {})
        for vf in surfaces.get("views", []):
            if not vf["identical"]:
                failures.append(f"repeat view differs: {comp['probe']} view {vf['index']}")
        if surfaces.get("proof_exact") is False:
            failures.append(f"proof differs from baseline: {comp['probe']} peak={surfaces.get('proof_peak')}")
        export = surfaces.get("export")
        if export:
            if not export.get("shape_equal") or export.get("l1") != 0 or export.get("peak") != 0:
                failures.append(f"export differs from baseline: {comp['probe']} {export}")
            if not export.get("icc_equal"):
                failures.append(f"ICC differs from baseline: {comp['probe']}")
    for item in input_checks:
        for comp in item["comparisons"]:
            if not comp["identical"]:
                failures.append(f"grade_in changed: {comp['label']} vs {item['reference']}")
    for entry in runs:
        if entry.get("status") in ("ok", "expected_error"):
            watch = entry.get("watch") or {}
            if not watch.get("present") or not watch.get("complete"):
                failures.append(f"QualityWatch incomplete: {entry['label']}: {entry.get('watch_error')}")
            if watch.get("flags"):
                failures.append(f"QualityWatch flags: {entry['label']}: {watch['flags']}")
            if int(watch.get("drain_points") or 0) < 3:
                failures.append(f"QualityWatch drain points <3: {entry['label']}")
            admission = entry.get("admission") or {}
            if not admission.get("exclusive") or not admission.get("clear"):
                failures.append(f"admission not exclusive/clear: {entry['label']}")
            if watch.get("ok"):
                watch_ok_count += 1
            resource_rows.append({
                "label": entry["label"],
                "watch_ok": watch.get("ok"),
                "idle_points": admission.get("idle_points"),
                "drain_points": watch.get("drain_points"),
                "max_temp_c": watch.get("max_temp_c"),
                "max_vram_used_mib": watch.get("max_vram_used_mib"),
                "min_physical_mib": watch.get("min_physical_mib"),
                "min_commit_mib": watch.get("min_commit_mib"),
                "idle_peak_mib": admission.get("idle_peak_mib"),
                "ceiling_mib": admission.get("ceiling_mib"),
                "samples": watch.get("samples"),
                "stage_pending_max_bytes": entry.get("stages_pending_bytes"),
            })
        if entry.get("status") == "ok":
            model = entry.get("model")
            if model and not model["ok"]:
                failures.append(f"model mismatch {entry['label']}: {model['max_abs_diff']}")
            if entry.get("host") == "probe" and not entry.get("receipt_ok"):
                failures.append(f"missing probe receipt: {entry['label']}")
            if entry.get("host") == "probe":
                mr = entry.get("memory_report") or {}
                if mr.get("audit_faults") != 0 or mr.get("pending_bytes") != 0:
                    failures.append(f"R-HEAP audit not clean: {entry['label']}: {mr}")
                if not entry.get("stages_log_present"):
                    failures.append(f"R-HEAP stages log missing: {entry['label']}")
                else:
                    if not entry.get("stages_end_ok"):
                        failures.append(f"R-HEAP stage end not successful: {entry['label']}")
                    if entry.get("stages_audit_faults") not in (0, 0.0):
                        failures.append(f"R-HEAP stage audit faults: {entry['label']}")
                heaps = entry.get("heaps") or {}
                if not heaps.get("present"):
                    failures.append(f"R-HEAP log missing: {entry['label']}")
                else:
                    if heaps.get("nonlocal_peak_mib") is None or heaps.get("device_peak_mib") is None:
                        failures.append(f"R-HEAP peaks missing: {entry['label']}")
                    else:
                        if heaps["nonlocal_peak_mib"] > 7168.0:
                            failures.append(f"nonlocal heap peak {heaps['nonlocal_peak_mib']} MiB")
                        if heaps["device_peak_mib"] > 1536.0:
                            failures.append(f"device heap peak {heaps['device_peak_mib']} MiB")
                if entry.get("receipt_lines", 0) < 1:
                    failures.append(f"receipt lines missing: {entry['label']}")
            calls = entry.get("calls") or []
            for call in calls:
                if call.get("method") == "render_proof":
                    if not isinstance(call.get("stats"), dict) or not call.get("payload_bytes"):
                        failures.append(f"proof call incomplete: {entry['label']}")
                    if call.get("matches_export_rgb8") is False:
                        failures.append(f"proof differs from export RGB8: {entry['label']}")
                if call.get("method") == "export_frame":
                    if not call.get("tiff_ok"):
                        failures.append(f"export TIFF check failed: {entry['label']}")
                    if (entry.get("process_version", 2) == 2
                            and call.get("matches_first_view_rgb16") is False):
                        failures.append(f"export differs from preview: {entry['label']}")
                    if (entry.get("process_version", 2) == 2
                            and call.get("proof_matches_export") is False):
                        failures.append(f"export differs from proof RGB8: {entry['label']}")
    binding_ok = all(
        all(v.get("checks", {}).values()) for v in batch.get("bindings", {}).values()
    ) and bool(batch.get("bindings")) and batch.get("bindings") == batch.get("bindings_after")
    if not binding_ok:
        failures.append("build binding verification failed")
    summary = {
        "schema": "raw03c-summary-v1",
        "operator_checks": op_checks,
        "runs": runs,
        "baseline_comparisons": comparisons,
        "grade_input_identity": input_checks,
        "gpu_color_audit": color_checks,
        "resource_admission": {
            "watch_ok_runs": watch_ok_count,
            "total_runs": len(resource_rows),
            "max_batch_idle_points": max_idle_points,
            "rows": resource_rows,
        },
        "binding_ok": binding_ok,
        "checks": {"ok": not failures, "failures": failures, "warnings": warnings},
    }
    return strip_digests(summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--batch", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    batch_path = args.batch or (args.out_dir / "batch.json")
    batch = json.loads(batch_path.read_text(encoding="utf-8"))
    cases = json.loads(args.cases.read_text(encoding="utf-8"))
    summary = analyze(args.out_dir, cases, batch)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps({"ok": summary["checks"]["ok"],
                      "failures": summary["checks"]["failures"],
                      "warnings": summary["checks"].get("warnings", []),
                      "runs": len(summary["runs"]),
                      "comparisons": len(summary["baseline_comparisons"])},
                     ensure_ascii=True))
    return 0 if summary["checks"]["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
