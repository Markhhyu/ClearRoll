"""RAW-03D static synthetic plan and chunked-output space estimate.

No GPU/build execution here.  The plan is the reviewed hand-off for the later
GPU run and for C real shots: chunked stage output uses the same env interface
implemented in raw03d_tap.hpp/raw03d_instrument.py.
"""
from __future__ import annotations

import json

STAGES_DEFAULT = ("linear_in", "grade", "convert", "out16")
STAGES_FILM = ("film_in", "film_negative", "linear_in", "grade", "convert", "out16")
ALLOWED_STAGES = ("linear_in", "grade", "convert", "out16", "film_in", "film_negative")
ARMS = ("A", "D2")
RECIPES = ("zero", "restore4", "pure15", "film50d2383")
FIXTURES = ("lowlight_ramp.dng", "nearzero_patches.dng")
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
    "RAW03D_DUMP_DIR with non-linear/PV1",
    "out16 with 8-bit/proof output",
)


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


def synthetic_plan() -> dict:
    runs = []
    for fixture in FIXTURES:
        for recipe in RECIPES:
            stages = STAGES_FILM if recipe == "film50d2383" else STAGES_DEFAULT
            # Original control (bounded-only, no probe) + probe A + probe D2.
            runs.append({"fixture": fixture, "recipe": recipe, "host": "control",
                         "arm": "original", "stages": []})
            for arm in ARMS:
                runs.append({"fixture": fixture, "recipe": recipe, "host": "probe",
                             "arm": arm, "stages": list(stages)})
    # PV1 A isolation and explicit error cases (no stage dumps expected).
    runs.append({"fixture": FIXTURES[0], "recipe": "zero", "host": "probe",
                 "arm": "A", "surface": "pv1", "stages": []})
    for case in ERROR_CASES:
        runs.append({"fixture": FIXTURES[0], "recipe": "zero", "host": "probe",
                     "arm": "D2", "expect_error": case, "stages": []})
    return {
        "schema": "raw03d-synthetic-plan-v1",
        "fixtures": list(FIXTURES),
        "recipes": list(RECIPES),
        "arms": list(ARMS),
        "stages_default": list(STAGES_DEFAULT),
        "stages_film": list(STAGES_FILM),
        "allowed_stages": list(ALLOWED_STAGES),
        "error_cases": list(ERROR_CASES),
        "run_count": len(runs),
        "runs": runs,
        "gpu_execution": "pending independent pre-review; synchronous 1M scheduling, RAW02B admission/QualityWatch/stop-batch, device-loss hard stop",
        "synthetic_only": True,
    }


def main() -> None:
    plan = synthetic_plan()
    print(json.dumps(plan, indent=2))


if __name__ == "__main__":
    main()
