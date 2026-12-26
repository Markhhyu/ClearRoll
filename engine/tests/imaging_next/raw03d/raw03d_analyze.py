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
    channel_names = ("R", "G", "B", "A")
    per_channel = {}
    channels = int(meta["channels"])
    for ch in range(channels):
        per_channel[channel_names[ch] if ch < 4 else str(ch)] = {
            "negative_elements": 0, "zero_elements": 0, "positive_elements": 0,
            "min_value": None, "min_positive": None, "min_nonzero_code": None,
            "max_code": None,
        }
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
            for ch in range(a.shape[-1]):
                key = channel_names[ch] if ch < 4 else str(ch)
                v = a[..., ch]
                entry = per_channel[key]
                entry["negative_elements"] += int(np.sum(v < 0.0))
                entry["zero_elements"] += int(np.sum(v == 0.0))
                entry["positive_elements"] += int(np.sum(v > 0.0))
                finite_ch = v[np.isfinite(v)]
                if finite_ch.size:
                    mn = float(np.min(finite_ch))
                    entry["min_value"] = mn if entry["min_value"] is None else min(entry["min_value"], mn)
                    pos_ch = finite_ch[finite_ch > 0.0]
                    if pos_ch.size:
                        mp = float(np.min(pos_ch))
                        entry["min_positive"] = mp if entry["min_positive"] is None else min(entry["min_positive"], mp)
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
            for ch in range(rgb.shape[-1]):
                key = channel_names[ch] if ch < 4 else str(ch)
                v = rgb[..., ch]
                entry = per_channel[key]
                entry["zero_elements"] += int(np.sum(v == 0))
                entry["positive_elements"] += int(np.sum(v > 0))
                nz_ch = v[v > 0]
                if nz_ch.size:
                    cmin_ch = int(np.min(nz_ch)); cmax_ch = int(np.max(v))
                    entry["min_nonzero_code"] = (cmin_ch if entry["min_nonzero_code"] is None
                                                 else min(entry["min_nonzero_code"], cmin_ch))
                    entry["max_code"] = (cmax_ch if entry["max_code"] is None
                                         else max(entry["max_code"], cmax_ch))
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
        "per_channel": per_channel,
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
    """Stream paired stage files: per-channel zero/reversal/threshold trace."""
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
    film_present = [s for s in ("film_in", "film_negative") if s in metas]
    linear_stages = [s for s in STAGE_ORDER if s in metas]
    for s in required + film_present:
        m = load_meta(metas[s])
        if (int(m["width"]), int(m["height"])) != (width, height):
            raise ValueError(f"stage shape mismatch: {s}")
    channel_names = ("R", "G", "B")
    origin = Counter()
    per_channel_origins = {name: Counter() for name in channel_names}
    first_zero_by_channel = {name: Counter() for name in channel_names}
    reversal_by_channel = {name: Counter() for name in channel_names}
    reversals = Counter()
    stage_stats_rows = {}
    for stage in list(STAGE_ORDER) + ["out16"]:
        if stage in metas:
            stage_stats_rows[stage] = stage_stats(metas[stage])
    threshold_analytical = ops.min_resolvable_input(mode)
    threshold = {
        "analytical_threshold": threshold_analytical,
        "linear_in": {"below_threshold": 0, "at_threshold": 0, "above_threshold": 0,
                      "max_positive_zero_code": None, "min_positive_nonzero_code": None,
                      "per_channel": {n: {"below_threshold": 0, "at_threshold": 0,
                                          "above_threshold": 0,
                                          "max_positive_zero_code": None,
                                          "min_positive_nonzero_code": None}
                                      for n in channel_names}},
        "convert": {"below_threshold": 0, "at_threshold": 0, "above_threshold": 0,
                    "max_positive_zero_code": None, "min_positive_nonzero_code": None,
                    "per_channel": {n: {"below_threshold": 0, "at_threshold": 0,
                                        "above_threshold": 0,
                                        "max_positive_zero_code": None,
                                        "min_positive_nonzero_code": None}
                                    for n in channel_names}},
    }
    min_linear_nonzero = None
    min_convert_nonzero = None
    min_code = None
    max_code = None
    all_zero_out = 0
    single_channel_zero_out = 0
    nonzero_out = 0
    out16_per_channel = {
        name: {"zero_codes": 0, "nonzero_codes": 0, "min_nonzero_code": None,
               "max_code": None}
        for name in channel_names
    }
    # Read paired streams row by row using iter_rows with small chunks.
    streams = {s: iter_rows(metas[s], rows_per_chunk=64) for s in required}
    out_stream = iter_rows(metas["out16"], rows_per_chunk=64)
    film_streams = {s: iter_rows(metas[s], rows_per_chunk=64) for s in film_present}
    for (_, out_arr) in out_stream:
        row_arrays = {s: next(streams[s])[1] for s in required}
        film_arrays = {s: next(film_streams[s])[1] for s in film_streams}
        all_arrays = {**film_arrays, **row_arrays}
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
                    if cnv is not None:
                        vals = cnv[r, x].astype(np.float64)
                        pos = vals[(code[r, x] > 0) & (vals > 0)]
                        if pos.size:
                            p = float(np.min(pos))
                            min_convert_nonzero = p if min_convert_nonzero is None else min(min_convert_nonzero, p)
                for ch in range(3):
                    ch_name = channel_names[ch]
                    cv = int(code[r, x, ch])
                    if cv != 0:
                        origin["nonzero"] += 1
                        per_channel_origins[ch_name]["nonzero"] += 1
                        first_zero_by_channel[ch_name]["nonzero"] += 1
                        oc = out16_per_channel[ch_name]
                        oc["nonzero_codes"] += 1
                        oc["min_nonzero_code"] = cv if oc["min_nonzero_code"] is None else min(oc["min_nonzero_code"], cv)
                        oc["max_code"] = cv if oc["max_code"] is None else max(oc["max_code"], cv)
                    else:
                        out16_per_channel[ch_name]["zero_codes"] += 1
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
                        per_channel_origins[ch_name][first] += 1
                        # First zero stage in pipeline order.
                        stage_vals = [(name, float(all_arrays[name][r, x, ch]))
                                      for name in linear_stages if name in all_arrays]
                        neg = [name for name, v in stage_vals if v < 0.0]
                        zeros = [name for name, v in stage_vals if v == 0.0]
                        if neg:
                            first_zero_by_channel[ch_name][neg[0]] += 1
                        elif stage_vals and len(zeros) == len(stage_vals):
                            first_zero_by_channel[ch_name]["true_zero"] += 1
                        elif zeros:
                            first_zero_by_channel[ch_name][zeros[0]] += 1
                        else:
                            first_zero_by_channel[ch_name]["quantize"] += 1
                    # Sign reversal across consecutive present linear stages.
                    stage_vals_all = [(name, float(all_arrays[name][r, x, ch]))
                                      for name in linear_stages if name in all_arrays]
                    for (n0, v0), (n1, v1) in zip(stage_vals_all, stage_vals_all[1:]):
                        if v0 != 0.0 and v1 != 0.0 and (v0 > 0.0) != (v1 > 0.0):
                            pair = f"{n0}->{n1}"
                            reversals[pair] += 1
                            reversal_by_channel[ch_name][pair] += 1
                    # Threshold left/right and side counts for convert/linear_in.
                    for label, arr in (("linear_in", lin), ("convert", cnv)):
                        if arr is None:
                            continue
                        v = float(arr[r, x, ch])
                        if label == "linear_in":
                            if grd is not None and grd[r, x, ch] < 0.0:
                                continue
                            if cnv is not None and cnv[r, x, ch] <= 0.0:
                                continue
                        if v > 0.0:
                            entry = threshold[label]
                            pce = entry["per_channel"][ch_name]
                            if v < threshold_analytical:
                                entry["below_threshold"] += 1; pce["below_threshold"] += 1
                            elif v > threshold_analytical:
                                entry["above_threshold"] += 1; pce["above_threshold"] += 1
                            else:
                                entry["at_threshold"] += 1; pce["at_threshold"] += 1
                            if cv == 0:
                                if entry["max_positive_zero_code"] is None or v > entry["max_positive_zero_code"]:
                                    entry["max_positive_zero_code"] = v
                                if pce["max_positive_zero_code"] is None or v > pce["max_positive_zero_code"]:
                                    pce["max_positive_zero_code"] = v
                            else:
                                if entry["min_positive_nonzero_code"] is None or v < entry["min_positive_nonzero_code"]:
                                    entry["min_positive_nonzero_code"] = v
                                if pce["min_positive_nonzero_code"] is None or v < pce["min_positive_nonzero_code"]:
                                    pce["min_positive_nonzero_code"] = v
    return {
        "schema": "raw03d-stage-trace-v2",
        "mode": mode, "width": width, "height": height,
        "out16_channels": out_channels, "out16_bits": bits,
        "stages_present": sorted(metas),
        "stage_stats": stage_stats_rows,
        "out16": {"all_zero_pixels": all_zero_out,
                  "single_channel_zero_pixels": single_channel_zero_out,
                  "nonzero_pixels": nonzero_out,
                  "min_nonzero_code": min_code, "max_code": max_code},
        "out16_per_channel": out16_per_channel,
        "zero_origins": dict(origin),
        "per_channel_origins": {k: dict(v) for k, v in per_channel_origins.items()},
        "first_zero_stage": {k: dict(v) for k, v in first_zero_by_channel.items()},
        "first_zero_by_channel": {k: dict(v) for k, v in first_zero_by_channel.items()},
        "reversals": dict(reversals),
        "reversal_by_channel": {k: dict(v) for k, v in reversal_by_channel.items()},
        "threshold": threshold,
        "min_positive_linear_in_nonzero_out16": min_linear_nonzero,
        "min_positive_convert_nonzero_out16": min_convert_nonzero,
        "analytical_min_resolvable_input": threshold_analytical,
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


def compare_pixel_bytes(left: bytes, right: bytes, *, channels: int = 4,
                        bits: int = 16) -> dict:
    """Exact per-pixel/per-channel comparison for packed output bytes."""
    if len(left) != len(right):
        return {"exact": False, "left_bytes": len(left), "right_bytes": len(right),
                "differing_pixels": None, "differing_channels": None,
                "per_channel_diff": None, "max_abs_diff": None}
    if bits == 16:
        dtype = np.uint16
        raw_left = np.frombuffer(left, dtype="<u2")
        raw_right = np.frombuffer(right, dtype="<u2")
    elif bits == 8:
        dtype = np.uint8
        raw_left = np.frombuffer(left, dtype=np.uint8)
        raw_right = np.frombuffer(right, dtype=np.uint8)
    else:
        raise ValueError("bits must be 8 or 16")
    if raw_left.size % channels != 0:
        raise ValueError("pixel byte length is not channel-aligned")
    a = raw_left.reshape(-1, channels).astype(np.int64)
    b = raw_right.reshape(-1, channels).astype(np.int64)
    diff = a != b
    per_channel = [int(np.sum(diff[:, ch])) for ch in range(channels)]
    return {
        "exact": bool(left == right),
        "channels": channels, "bits": bits, "pixels": int(a.shape[0]),
        "differing_pixels": int(np.sum(np.any(diff, axis=1))),
        "differing_channels": int(np.sum(diff)),
        "per_channel_diff": per_channel,
        "max_abs_diff": int(np.max(np.abs(a - b))) if diff.size else 0,
    }


def _parse_tiff_rgb(path: Path) -> bytes:
    data = Path(path).read_bytes()
    if data[:4] != b"II*\0":
        raise ValueError("not little-endian TIFF")
    ifd = int.from_bytes(data[4:8], "little")
    count = int.from_bytes(data[ifd:ifd + 2], "little")
    tags = {}
    for i in range(count):
        off = ifd + 2 + 12 * i
        tag, kind, n, value = (int.from_bytes(data[off:off + 2], "little"),
                               int.from_bytes(data[off + 2:off + 4], "little"),
                               int.from_bytes(data[off + 4:off + 8], "little"),
                               int.from_bytes(data[off + 8:off + 12], "little"))
        tags[tag] = (kind, n, value)
    strip_off, strip_bytes = tags[273][2], tags[279][2]
    return data[strip_off:strip_off + strip_bytes]


def compare_work_outputs(control_dir: Path, probe_dir: Path) -> dict:
    """Compare common output surfaces of a control/probe zero arm by pixels."""
    control_dir, probe_dir = Path(control_dir), Path(probe_dir)
    names = set()
    for directory in (control_dir, probe_dir):
        if not directory.is_dir():
            raise FileNotFoundError("missing comparison directory")
        for p in directory.iterdir():
            if p.is_file() and (p.name == "view.u16" or
                                (p.name.startswith("view_") and p.name.endswith(".u16")) or
                                (p.name.startswith("proof_") and p.name.endswith(".bin")) or
                                (p.name.startswith("export_") and p.name.endswith(".tif"))):
                names.add(p.name)
    surfaces = {}
    exact = bool(names)
    total_diff_pixels = 0
    total_diff_channels = 0
    for name in sorted(names):
        left_path, right_path = control_dir / name, probe_dir / name
        if not left_path.is_file() or not right_path.is_file():
            surfaces[name] = {"exact": False, "missing": True}
            exact = False
            continue
        if name.endswith(".u16"):
            result = compare_pixel_bytes(left_path.read_bytes(), right_path.read_bytes(),
                                         channels=4, bits=16)
        elif name.endswith(".bin"):
            result = compare_pixel_bytes(left_path.read_bytes(), right_path.read_bytes(),
                                         channels=4, bits=8)
        else:
            result = compare_pixel_bytes(_parse_tiff_rgb(left_path), _parse_tiff_rgb(right_path),
                                         channels=3, bits=16)
        surfaces[name] = result
        exact = exact and bool(result.get("exact"))
        if result.get("differing_pixels") is not None:
            total_diff_pixels += int(result["differing_pixels"])
            total_diff_channels += int(result["differing_channels"])
    return {
        "schema": "raw03d-zero-compare-v1",
        "exact": bool(exact),
        "files_compared": len(names),
        "total_differing_pixels": total_diff_pixels,
        "total_differing_channels": total_diff_channels,
        "surfaces": surfaces,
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
    parser.add_argument("--control-dir", type=Path)
    parser.add_argument("--probe-dir", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--mode", type=int, default=None)
    parser.add_argument("--probes", action="store_true")
    args = parser.parse_args()
    if args.control_dir or args.probe_dir:
        if not (args.control_dir and args.probe_dir):
            parser.error("--control-dir and --probe-dir must be given together")
        summary = strip_forbidden(compare_work_outputs(args.control_dir, args.probe_dir))
    elif args.probes:
        summary = strip_forbidden(probe_summary(0 if args.mode is None else args.mode))
    else:
        if args.run_dir is None:
            parser.error("--run-dir or --probes required")
        summary = strip_forbidden(trace_run(args.run_dir, args.mode))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    ok = summary.get("checks", {}).get("ok", summary.get("exact", True))
    print(json.dumps({"ok": ok, "out": str(args.out)}, ensure_ascii=True))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
