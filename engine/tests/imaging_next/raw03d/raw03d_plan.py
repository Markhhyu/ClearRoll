"""RAW-03D static synthetic plan and chunked-output space estimate.

No GPU/build execution here.  The plan is the reviewed hand-off for the later
GPU run and for C real shots: chunked stage output uses the same env interface
implemented in raw03d_tap.hpp/raw03d_instrument.py.  The same-process sequence
preview -> proof -> preview -> export -> export is exercised with
RAW03D_FIRST_ONLY=1 (first ordinary preview reads full stages; later calls keep
compatible receipts and never let 8-bit proof block the sequence).
"""
from __future__ import annotations

import json

STAGES_DEFAULT = ("linear_in", "grade", "convert", "out16")
STAGES_FILM = ("film_in", "film_negative", "linear_in", "grade", "convert", "out16")
ALLOWED_STAGES = ("linear_in", "grade", "convert", "out16", "film_in", "film_negative")
ARMS = ("A", "D2")
RECIPES = ("zero", "restore4", "pure15", "film50d2383")
FIXTURES = ("lowlight_ramp.dng", "nearzero_patches.dng")
SEQUENCE = ("preview", "proof", "preview", "export", "export")
ERROR_CASES = (
    "RAW03D_OP empty",
    "RAW03D_OP C",
    "RAW03D_OP D",
    "RAW03D_OP D3",
    "RAW03D_OP lowercase d2",
    "RAW03D_OP D2 on PV1",
    "RAW03D_OP D2 k<0 contrast -84",
    "RAW03D_STAGES unknown",
    "RAW03D_STAGES empty",
    "RAW03D_CHUNK_ROWS zero",
    "RAW03D_DUMP_DIR with PV1",
    "RAW03D_FIRST_ONLY invalid",
)
BASE_ADJUSTMENTS = {
    "enabled": True, "exposure": 0.0, "contrast": 0.0, "brightness": 0.0,
    "highlights": 0.0, "shadows": 0.0, "blackPoint": 0.0, "whitePoint": 0.0,
    "saturation": 0.0, "temperature": 0.0, "tint": 0.0,
}
FILM_OPEN = {
    "film_stock": "kodak_vision3_50d", "print_stock": "kodak_2383",
    "grain_seed": 211, "auto_exposure": False, "exposure_compensation_ev": 0,
    "grain_active": False, "halation_active": False, "glare_active": False,
    "print_grain_amount": 0, "scan_film": False, "film_format_mm": 36,
    "grain_sublayers_active": False, "halation_renormalize": False,
    "filter_shift_scale": 40, "scanner_unsharp_amount": 0,
    "preview_long_edge": 2560, "digital_intermediate": False,
}
ADJUSTMENTS = {
    "zero": dict(BASE_ADJUSTMENTS),
    "restore4": {**BASE_ADJUSTMENTS, "exposure": 0.18, "contrast": 4.0,
                 "brightness": 13.0, "highlights": -45.0, "shadows": 1.0},
    "pure15": {**BASE_ADJUSTMENTS, "contrast": 15.0},
    "film50d2383": dict(BASE_ADJUSTMENTS),
}
DNG_MIN_POSITIVE_RAW_LINEAR = 1.0 / 65535.0
ZERO_GRADE_SRGB_QUANT_THRESHOLD = 5.905194232467655e-07
COVERAGE = {
    "dng_min_positive_raw_linear": DNG_MIN_POSITIVE_RAW_LINEAR,
    "zero_grade_srgb_quant_threshold": ZERO_GRADE_SRGB_QUANT_THRESHOLD,
    "ratio_raw_min_to_zero_grade_threshold": DNG_MIN_POSITIVE_RAW_LINEAR / ZERO_GRADE_SRGB_QUANT_THRESHOLD,
    "zero_grade_below_raw_lsb": "covered by CPU linear FP32 probes; 16-bit Bayer DNG minimum positive raw code is 1/65535",
    "raw_transition_coverage": {
        "restore4": {"d2_raw_approx": 42, "a_raw_approx": 543},
        "pure15": {"d2_raw_approx": 90, "a_raw_approx": 1806},
    },
    "raw_code_range": "0..32 dense plus logarithmic steps to 2048",
}


def stage_bytes(width: int, height: int, stage: str, out16_channels: int = 3) -> int:
    px = int(width) * int(height)
    if stage == "out16":
        return px * int(out16_channels) * 2
    return px * 3 * 4


def estimate_peak_space(width: int = 7028, height: int = 4688,
                        stages=STAGES_DEFAULT, out16_channels: int = 3,
                        chunk_rows: int = 256) -> dict:
    """Estimate disk and additional host RAM for chunked stage output.

    No extra persistent GPU plane is allocated; stage reads reuse existing
    buffers.  Peak CPU staging is one row-chunk buffer at a time.
    """
    width, height = int(width), int(height)
    chunk_rows = max(1, min(int(chunk_rows), height))
    per_stage = {s: stage_bytes(width, height, s, out16_channels) for s in stages}
    disk = sum(per_stage.values())
    max_chunk = 0
    for s in stages:
        ch = out16_channels if s == "out16" else 3
        item = 2 if s == "out16" else 4
        max_chunk = max(max_chunk, chunk_rows * width * ch * item)
    return {
        "width": width, "height": height, "pixels": width * height,
        "stages": list(stages), "out16_channels": int(out16_channels),
        "chunk_rows": chunk_rows,
        "per_stage_bytes": per_stage,
        "disk_bytes": disk,
        "disk_mib": disk / (1024.0 * 1024.0),
        "disk_gib": disk / (1024.0 * 1024.0 * 1024.0),
        "host_chunk_bytes": max_chunk,
        "host_chunk_mib": max_chunk / (1024.0 * 1024.0),
        "extra_gpu_planes": 0,
        "recommended_free_disk_mib": round(disk / (1024.0 * 1024.0) + 512.0, 1),
    }


def _run(label, host, arm, fixture, recipe, *, first_only=False, stage=True,
         sequence=SEQUENCE, process_version=2, expect_error=False,
         expect_error_contains=None, stages=None, chunk_rows=256,
         extra_env=None):
    no_film = recipe != "film50d2383"
    if stages is None:
        stages = list(STAGES_FILM if recipe == "film50d2383" else STAGES_DEFAULT)
    item = {
        "label": label, "host": host, "op": arm, "fixture": fixture,
        "recipe": recipe, "dng": fixture, "adjustments": dict(ADJUSTMENTS[recipe]),
        "process_version": process_version, "no_film": no_film,
        "sequence": list(sequence), "stage": bool(stage),
        "first_only": bool(first_only), "stages": list(stages),
        "chunk_rows": int(chunk_rows), "format": "rgba16",
        "expect_error": bool(expect_error),
    }
    if not no_film:
        item["open_params"] = dict(FILM_OPEN)
    if expect_error_contains:
        item["expect_error_contains"] = expect_error_contains
    if extra_env:
        item["extra_env"] = dict(extra_env)
    return item


def synthetic_plan() -> dict:
    runs = []
    zero_pairs = []
    exact_pairs = []
    # 1) Main matrix: 2 fixtures x 4 recipes x (control, probe A, probe D2).
    for fixture in FIXTURES:
        for recipe in RECIPES:
            stages = STAGES_FILM if recipe == "film50d2383" else STAGES_DEFAULT
            runs.append(_run(f"control_orig_{recipe}_{fixture[:-4]}", "control", "orig",
                             fixture, recipe, stage=False, first_only=False))
            for arm in ARMS:
                runs.append(_run(f"probe_{arm}_{recipe}_{fixture[:-4]}", "probe", arm,
                                 fixture, recipe, first_only=True, stage=True,
                                 stages=list(stages)))
            if recipe == "zero":
                zero_pairs.append({
                    "fixture": fixture, "recipe": recipe,
                    "control": f"control_orig_{recipe}_{fixture[:-4]}",
                    "probe": f"probe_A_{recipe}_{fixture[:-4]}",
                    "expect_exact": True,
                })
                zero_pairs.append({
                    "fixture": fixture, "recipe": recipe,
                    "control": f"control_orig_{recipe}_{fixture[:-4]}",
                    "probe": f"probe_D2_{recipe}_{fixture[:-4]}",
                    "expect_exact": True,
                })
    # 2) FIRST_ONLY=0 multi-surface: proof 8-bit must skip out16, not block.
    runs.append(_run("probe_A_zero_lowlight_ramp_first_only_off", "probe", "A",
                     "lowlight_ramp.dng", "zero", first_only=False, stage=True))
    # 3) Stage-dump disabled receipts still compatible for the same sequence.
    runs.append(_run("probe_A_zero_lowlight_ramp_nostage", "probe", "A",
                     "lowlight_ramp.dng", "zero", first_only=True, stage=False))
    exact_pairs.append({
        "kind": "stage_dump_vs_no_stage",
        "left": "probe_A_zero_lowlight_ramp",
        "right": "probe_A_zero_lowlight_ramp_nostage",
        "expect_exact": True,
    })
    exact_pairs.append({
        "kind": "pv1_a_isolation",
        "control": "control_orig_zero_lowlight_pv1",
        "probe": "probe_A_zero_lowlight_pv1",
        "fixture": "lowlight_ramp.dng",
        "recipe": "zero",
        "expect_exact": True,
    })
    # 4) Default op unset (A) with first-only sequence.
    runs.append(_run("probe_default_zero_lowlight_ramp", "probe", "default",
                     "lowlight_ramp.dng", "zero", first_only=True, stage=True))
    # 5) PV1 isolation: control + probe A (no stage dump; dump dir requires PV2).
    for host, arm in (("control", "orig"), ("probe", "A")):
        runs.append(_run(f"{host}_{arm}_zero_lowlight_pv1", host, arm,
                         "lowlight_ramp.dng", "zero", first_only=False, stage=False,
                         sequence=("preview", "export"), process_version=1))
    # 6) Explicit error/rejection cases.
    error_specs = [
        ("probe_bad_op_empty", "probe", "", "lowlight_ramp.dng", "zero", 2,
         {"op": ""}, "invalid RAW03D_OP"),
        ("probe_bad_op_C", "probe", "C", "lowlight_ramp.dng", "zero", 2,
         {}, "invalid RAW03D_OP"),
        ("probe_bad_op_D", "probe", "D", "lowlight_ramp.dng", "zero", 2,
         {}, "invalid RAW03D_OP"),
        ("probe_bad_op_D3", "probe", "D3", "lowlight_ramp.dng", "zero", 2,
         {}, "invalid RAW03D_OP"),
        ("probe_bad_op_lower_d2", "probe", "d2", "lowlight_ramp.dng", "zero", 2,
         {}, "invalid RAW03D_OP"),
        ("probe_D2_pv1_error", "probe", "D2", "lowlight_ramp.dng", "zero", 1,
         {"stage": False}, "requires PV2 linear grade"),
        ("probe_D2_kneg_error", "probe", "D2", "lowlight_ramp.dng", "zero", 2,
         {"adjustments": {**BASE_ADJUSTMENTS, "contrast": -84.0}},
         "outside feasible range"),
        ("probe_stage_unknown", "probe", "A", "lowlight_ramp.dng", "zero", 2,
         {"stages": ["bogus"]}, "invalid RAW03D_STAGES"),
        ("probe_stage_empty", "probe", "A", "lowlight_ramp.dng", "zero", 2,
         {"stages": []}, "RAW03D_STAGES must not be empty"),
        ("probe_chunk_zero", "probe", "A", "lowlight_ramp.dng", "zero", 2,
         {"chunk_rows": 0}, "RAW03D_CHUNK_ROWS"),
        ("probe_dump_pv1_error", "probe", "A", "lowlight_ramp.dng", "zero", 1,
         {"stage": True}, "RAW03D_DUMP_DIR requires PV2 linear grade"),
        ("probe_first_only_invalid", "probe", "A", "lowlight_ramp.dng", "zero", 2,
         {"extra_env": {"RAW03D_FIRST_ONLY": "1"}}, "RAW03D_FIRST_ONLY"),
    ]
    for label, host, arm, fixture, recipe, pv, extra, needle in error_specs:
        if label == "probe_first_only_invalid":
            extra = {"extra_env": {"RAW03D_FIRST_ONLY": "2"}}
        runs.append(_run(label, host, arm, fixture, recipe,
                         first_only=False, stage=bool(extra.get("stage", False)),
                         sequence=("preview",), process_version=pv,
                         expect_error=True, expect_error_contains=needle,
                         stages=extra.get("stages"), chunk_rows=extra.get("chunk_rows", 256),
                         extra_env=extra.get("extra_env")))
        if "adjustments" in extra:
            runs[-1]["adjustments"] = dict(extra["adjustments"])
        if "op" in extra:
            runs[-1]["op"] = extra["op"]
    return {
        "schema": "raw03d-synthetic-plan-v1",
        "fixtures": list(FIXTURES),
        "recipes": list(RECIPES),
        "arms": list(ARMS),
        "stages_default": list(STAGES_DEFAULT),
        "stages_film": list(STAGES_FILM),
        "allowed_stages": list(ALLOWED_STAGES),
        "sequence": list(SEQUENCE),
        "cpu_window_ms": 50,
        "schedule": "synchronous-1M",
        "coverage": COVERAGE,
        "error_cases": list(ERROR_CASES),
        "zero_pairs": zero_pairs,
        "exact_pairs": exact_pairs,
        "run_count": len(runs),
        "runs": runs,
        "gpu_execution": "pending independent release; not executed by this plan module",
        "synthetic_only": True,
    }


def main() -> None:
    plan = synthetic_plan()
    print(json.dumps(plan, indent=2))


if __name__ == "__main__":
    main()
