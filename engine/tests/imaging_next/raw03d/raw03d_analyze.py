"""RAW-03D chunked stage-dump analyzer and desensitized summary.

Reads only synthetic/desensitized stage files written by raw03d_tap.hpp:
<prefix>_<stage>.json metadata + .f32/.u16 row-major chunked output.  It
streams rows in bounded chunks and emits counts/minima without paths, hashes,
digest keys or real image data.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np

import raw03d_ops as ops

STAGE_ORDER = ("film_in", "film_negative", "linear_in", "grade", "convert")


def load_meta(path: Path) -> dict:
    meta = json.loads(Path(path).read_text(encoding="utf-8"))
    for key in ("stage", "width", "height", "channels", "dtype", "chunk_rows", "chunks", "bytes"):
        if key not in meta:
            raise ValueError(f"stage metadata missing {key}")
    return meta


def stage_data_path(meta_path: Path) -> Path:
    meta = load_meta(meta_path)
    ext = "f32" if meta["dtype"] == "float32" else "u16"
    return Path(meta_path).with_suffix("." + ext)


def iter_rows(meta_path: Path, rows_per_chunk: int | None = None):
    """Yield (row_start, array[rows, width, channels]) in bounded chunks."""
    meta_path = Path(meta_path)
    meta = load_meta(meta_path)
    data_path = stage_data_path(meta_path)
    width, height, channels = int(meta["width"]), int(meta["height"]), int(meta["channels"])
    dtype = "<f4" if meta["dtype"] == "float32" else "<u2"
    itemsize = 4 if meta["dtype"] == "float32" else 2
    row_bytes = width * channels * itemsize
    chunk_rows = int(rows_per_chunk or meta["chunk_rows"] or height)
    chunk_rows = max(1, min(chunk_rows, height))
    with data_path.open("rb") as handle:
        row = 0
        while row < height:
            rows = min(chunk_rows, height - row)
            raw = handle.read(rows * row_bytes)
            if len(raw) != rows * row_bytes:
                raise ValueError("stage file truncated")
            arr = np.frombuffer(raw, dtype=dtype).reshape(rows, width, channels)
            yield row, arr
            row += rows


def stage_stats(meta_path: Path) -> dict:
    meta = load_meta(meta_path)
    dtype = meta["dtype"]
    negative = zero = positive = all_zero_pixels = single_channel_zero = 0
    nan_count = 0
    min_value = None
    min_positive = None
    min_code = None
    max_code = None
    total = 0
    for _row, arr in iter_rows(meta_path):
        a = arr.astype(np.float64) if dtype == "float32" else arr.astype(np.int64)
        total += int(a.size)
        if dtype == "float32":
            nan_count += int(np.sum(~np.isfinite(a)))
            negative += int(np.sum(a < 0.0))
            zero += int(np.sum(a == 0.0))
            positive += int(np.sum(a > 0.0))
            all_zero_pixels += int(np.sum(np.all(a == 0.0, axis=-1)))
            if a.shape[-1] > 1:
                single_channel_zero += int(np.sum(np.sum(a == 0.0, axis=-1) == a.shape[-1] - 1))
            finite = a[np.isfinite(a)]
            if finite.size:
                v = float(np.min(finite))
                min_value = v if min_value is None else min(min_value, v)
                pos = finite[finite > 0.0]
                if pos.size:
                    p = float(np.min(pos))
                    min_positive = p if min_positive is None else min(min_positive, p)
        else:
            rgb = a[..., :3] if a.shape[-1] >= 3 else a
            zero += int(np.sum(a == 0))
            positive += int(np.sum(a > 0))
            all_zero_pixels += int(np.sum(np.all(rgb == 0, axis=-1)))
            if rgb.shape[-1] > 1:
                single_channel_zero += int(np.sum(np.sum(rgb == 0, axis=-1) == rgb.shape[-1] - 1))
            nz = a[a > 0]
            if nz.size:
                cmin = int(np.min(nz))
                cmax = int(np.max(a))
                min_code = cmin if min_code is None else min(min_code, cmin)
                max_code = cmax if max_code is None else max(max_code, cmax)
    return {
        "stage": meta["stage"], "width": meta["width"], "height": meta["height"],
        "channels": meta["channels"], "dtype": dtype, "bytes": meta["bytes"],
        "chunk_rows": meta["chunk_rows"], "chunks": meta["chunks"],
        "negative_elements": negative, "zero_elements": zero,
        "positive_elements": positive, "nan_elements": nan_count,
        "all_zero_pixels": all_zero_pixels,
        "single_channel_zero_pixels": single_channel_zero,
        "min_value": min_value, "min_positive": min_positive,
        "min_nonzero_code": min_code, "max_code": max_code,
    }


def _meta_map(run_dir: Path) -> dict:
    out = {}
    for p in sorted(Path(run_dir).glob("*.json")):
        try:
            meta = load_meta(p)
        except Exception:
            continue
        out[meta["stage"]] = p
    return out


def trace_run(run_dir: Path, mode: int | None = None) -> dict:
    """Stream paired stage files and classify zero origins per channel sample."""
    metas = _meta_map(run_dir)
    if "out16" not in metas:
        raise ValueError("run_dir missing out16 stage")
    out_meta = load_meta(metas["out16"])
    width, height = int(out_meta["width"]), int(out_meta["height"])
    out_channels = int(out_meta["channels"])
    bits = int(out_meta.get("bits", 16))
    if bits != 16:
        raise ValueError("out16 requires 16 bits")
    if mode is None:
        mode = int(out_meta.get("target_cctf_mode", 0))
    required = [s for s in ("linear_in", "grade", "convert") if s in metas]
    for s in required:
        m = load_meta(metas[s])
        if (int(m["width"]), int(m["height"])) != (width, height):
            raise ValueError(f"stage shape mismatch: {s}")
    origin = Counter()
    first_stage = Counter()
    stage_stats_rows = {}
    for stage in list(STAGE_ORDER) + ["out16"]:
        if stage in metas:
            stage_stats_rows[stage] = stage_stats(metas[stage])
    min_linear_nonzero = None
    min_code = None
    max_code = None
    all_zero_out = 0
    single_channel_zero_out = 0
    nonzero_out = 0
    # Read paired streams row by row using iter_rows with small chunks.
    streams = {s: iter_rows(metas[s], rows_per_chunk=64) for s in required}
    out_stream = iter_rows(metas["out16"], rows_per_chunk=64)
    film_streams = {s: iter_rows(metas[s], rows_per_chunk=64)
                    for s in ("film_in", "film_negative") if s in metas}
    for (_, out_arr) in out_stream:
        row_arrays = {s: next(streams[s])[1] for s in required}
        film_arrays = {s: next(film_streams[s])[1] for s in film_streams}
        code = out_arr[..., :3].astype(np.int64) if out_arr.shape[-1] >= 3 else out_arr.astype(np.int64)
        if code.shape[-1] != 3:
            code = np.repeat(code, 3, axis=-1)[..., :3]
        lin = row_arrays.get("linear_in")
        grd = row_arrays.get("grade")
        cnv = row_arrays.get("convert")
        rows = code.shape[0]
        for r in range(rows):
            for x in range(code.shape[1]):
                if np.all(code[r, x] == 0):
                    all_zero_out += 1
                if int(np.sum(code[r, x] == 0)) == 2:
                    single_channel_zero_out += 1
                if np.any(code[r, x] > 0):
                    nonzero_out += 1
                    nz = code[r, x][code[r, x] > 0]
                    cmin = int(np.min(nz)); cmax = int(np.max(code[r, x]))
                    min_code = cmin if min_code is None else min(min_code, cmin)
                    max_code = cmax if max_code is None else max(max_code, cmax)
                    if lin is not None:
                        vals = lin[r, x].astype(np.float64)
                        pos = vals[(code[r, x] > 0) & (vals > 0)]
                        if pos.size:
                            p = float(np.min(pos))
                            min_linear_nonzero = p if min_linear_nonzero is None else min(min_linear_nonzero, p)
                for ch in range(3):
                    if int(code[r, x, ch]) != 0:
                        origin["nonzero"] += 1
                        continue
                    first = "quantization_zero"
                    if lin is not None and lin[r, x, ch] < 0:
                        first = "negative_clip_linear_in"
                    elif grd is not None and grd[r, x, ch] < 0:
                        first = "negative_clip_grade"
                    elif cnv is not None and cnv[r, x, ch] < 0:
                        first = "negative_clip_convert"
                    else:
                        for fs in ("film_in", "film_negative"):
                            if fs in film_arrays and film_arrays[fs][r, x, ch] < 0:
                                first = f"negative_clip_{fs}"
                                break
                        if first == "quantization_zero":
                            for name in ("linear_in", "grade", "convert"):
                                if name in row_arrays and row_arrays[name][r, x, ch] == 0:
                                    first = "true_zero"
                                    break
                            if first == "quantization_zero":
                                if cnv is not None:
                                    cls = ops.classify_zero(float(cnv[r, x, ch]), mode)
                                    if cls in ("negative_clip", "nan_clip"):
                                        first = "negative_clip_convert"
                                    elif cls == "true_zero":
                                        first = "true_zero"
                                    elif cls == "quantization_zero":
                                        first = "quantization_zero"
                    origin[first] += 1
                    first_stage[first] += 1
    return {
        "schema": "raw03d-stage-trace-v1",
        "mode": mode, "width": width, "height": height,
        "out16_channels": out_channels, "out16_bits": bits,
        "stages_present": sorted(metas),
        "stage_stats": stage_stats_rows,
        "out16": {"all_zero_pixels": all_zero_out,
                  "single_channel_zero_pixels": single_channel_zero_out,
                  "nonzero_pixels": nonzero_out,
                  "min_nonzero_code": min_code, "max_code": max_code},
        "zero_origins": dict(origin),
        "first_zero_stage": dict(first_stage),
        "min_positive_linear_in_nonzero_out16": min_linear_nonzero,
        "analytical_min_resolvable_input": ops.min_resolvable_input(mode),
    }


def probe_summary(mode: int = 0) -> dict:
    import raw03d_probes as probes
    report = probes.probe_report(mode)
    selftest = probes.identity_selftest()
    return {
        "schema": "raw03d-probe-summary-v1",
        "mode": mode, "cctf": ops.CCTF_MODES.get(mode, "unknown"),
        "identity_selftest": selftest,
        "analytical_min_resolvable_input": ops.min_resolvable_input(mode),
        "min_resolvable_by_mode": probes.min_resolvable_by_mode(),
        "probes": report["probes"],
        "checks": {"ok": selftest["ok"], "failures": selftest["failures"]},
    }


def strip_forbidden(summary: dict) -> dict:
    """Drop any accidental digest/path-like fields from a desensitized summary."""
    def clean(v):
        if isinstance(v, dict):
            return {str(k): clean(x) for k, x in v.items()
                    if not any(tok in str(k).lower() for tok in
                               ("sha256", "sha1", "md5", "blake", "digest", "hash", "path"))}
        if isinstance(v, list):
            return [clean(x) for x in v]
        return v
    return clean(summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--mode", type=int, default=None)
    parser.add_argument("--probes", action="store_true")
    args = parser.parse_args()
    if args.probes:
        summary = strip_forbidden(probe_summary(0 if args.mode is None else args.mode))
    else:
        if args.run_dir is None:
            parser.error("--run-dir or --probes required")
        summary = strip_forbidden(trace_run(args.run_dir, args.mode))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    ok = summary.get("checks", {}).get("ok", True)
    print(json.dumps({"ok": ok, "out": str(args.out)}, ensure_ascii=True))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
