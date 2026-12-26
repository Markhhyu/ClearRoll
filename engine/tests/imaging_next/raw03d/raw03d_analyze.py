"""RAW-03D chunked stage-dump analyzer and desensitized summary.

Reads only synthetic/desensitized stage files written by raw03d_tap.hpp:
<prefix>_<stage>.json metadata + .f32/.u16 row-major chunked output.  It
streams rows in bounded chunks and emits counts/minima without paths, hashes,
digest keys or real image data.
"""
from __future__ import annotations

import argparse
import json
import struct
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
    """Stream paired stage files in 64-row NumPy chunks (vectorized trace)."""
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
    linear_stages = [s for s in STAGE_ORDER if s in metas]
    for s in linear_stages:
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
    streams = {s: iter_rows(metas[s], rows_per_chunk=64) for s in linear_stages}
    out_stream = iter_rows(metas["out16"], rows_per_chunk=64)
    for (_, out_arr) in out_stream:
        arrays = {s: next(streams[s])[1] for s in linear_stages}
        code = out_arr[..., :3].astype(np.int64) if out_arr.shape[-1] >= 3 else out_arr.astype(np.int64)
        if code.shape[-1] != 3:
            code = np.repeat(code, 3, axis=-1)[..., :3]
        all_zero_out += int(np.sum(np.all(code == 0, axis=-1)))
        single_channel_zero_out += int(np.sum(np.sum(code == 0, axis=-1) == 2))
        nonzero_out += int(np.sum(np.any(code > 0, axis=-1)))
        nz_all = code[code > 0]
        if nz_all.size:
            cmin = int(np.min(nz_all)); cmax = int(np.max(code))
            min_code = cmin if min_code is None else min(min_code, cmin)
            max_code = cmax if max_code is None else max(max_code, cmax)
        lin_all = arrays.get("linear_in")
        grd_all = arrays.get("grade")
        cnv_all = arrays.get("convert")
        for ch, ch_name in enumerate(channel_names):
            cv = code[..., ch]
            zero_mask = cv == 0
            nonzero_mask = ~zero_mask
            oc = out16_per_channel[ch_name]
            oc["zero_codes"] += int(np.sum(zero_mask))
            oc["nonzero_codes"] += int(np.sum(nonzero_mask))
            if np.any(nonzero_mask):
                nz = cv[nonzero_mask]
                cmin = int(np.min(nz)); cmax = int(np.max(cv))
                oc["min_nonzero_code"] = cmin if oc["min_nonzero_code"] is None else min(oc["min_nonzero_code"], cmin)
                oc["max_code"] = cmax if oc["max_code"] is None else max(oc["max_code"], cmax)
            n_nonzero = int(np.sum(nonzero_mask))
            if n_nonzero:
                origin["nonzero"] += n_nonzero
                per_channel_origins[ch_name]["nonzero"] += n_nonzero
                first_zero_by_channel[ch_name]["nonzero"] += n_nonzero
            lin = lin_all[..., ch] if lin_all is not None else None
            grd = grd_all[..., ch] if grd_all is not None else None
            cnv = cnv_all[..., ch] if cnv_all is not None else None
            rem = zero_mask.copy()

            def assign(mask, label):
                nonlocal rem
                m = rem & mask
                n = int(np.sum(m))
                if n:
                    origin[label] += n
                    per_channel_origins[ch_name][label] += n
                rem &= ~m

            if lin is not None:
                assign(lin < 0.0, "negative_clip_linear_in")
            if grd is not None:
                assign(grd < 0.0, "negative_clip_grade")
            if cnv is not None:
                assign(cnv < 0.0, "negative_clip_convert")
            for fs in ("film_in", "film_negative"):
                if fs in arrays:
                    assign(arrays[fs][..., ch] < 0.0, f"negative_clip_{fs}")
            tz = np.zeros_like(zero_mask)
            for name in ("linear_in", "grade", "convert"):
                if name in arrays:
                    tz |= (arrays[name][..., ch] == 0.0)
            assign(tz, "true_zero")
            if cnv is not None:
                assign(np.isnan(cnv), "negative_clip_convert")
            assign(np.ones_like(zero_mask), "quantization_zero")

            fz_rem = zero_mask.copy()
            stage_vals = [(name, arrays[name][..., ch]) for name in linear_stages]
            for name, v in stage_vals:
                m = fz_rem & (v < 0.0)
                n = int(np.sum(m))
                if n:
                    first_zero_by_channel[ch_name][name] += n
                fz_rem &= ~m
            if stage_vals:
                allzero = np.ones_like(zero_mask)
                for _name, v in stage_vals:
                    allzero &= (v == 0.0)
                m = fz_rem & allzero
                n = int(np.sum(m))
                if n:
                    first_zero_by_channel[ch_name]["true_zero"] += n
                fz_rem &= ~m
            for name, v in stage_vals:
                m = fz_rem & (v == 0.0)
                n = int(np.sum(m))
                if n:
                    first_zero_by_channel[ch_name][name] += n
                fz_rem &= ~m
            m = fz_rem
            n = int(np.sum(m))
            if n:
                first_zero_by_channel[ch_name]["quantize"] += n

            for (n0, v0), (n1, v1) in zip(stage_vals, stage_vals[1:]):
                m = (v0 != 0.0) & (v1 != 0.0) & ((v0 > 0.0) != (v1 > 0.0))
                n = int(np.sum(m))
                if n:
                    pair = f"{n0}->{n1}"
                    reversals[pair] += n
                    reversal_by_channel[ch_name][pair] += n

            for label, v in (("linear_in", lin), ("convert", cnv)):
                if v is None:
                    continue
                if label == "linear_in":
                    elig = np.ones_like(zero_mask)
                    if grd is not None:
                        elig &= (grd >= 0.0)
                    if cnv is not None:
                        elig &= (cnv > 0.0)
                    pos = (v > 0.0) & elig
                else:
                    pos = v > 0.0
                z = pos & (cv == 0)
                nz = pos & (cv != 0)
                pce = threshold[label]["per_channel"][ch_name]
                pce["below_threshold"] += int(np.sum(pos & (v < threshold_analytical)))
                pce["above_threshold"] += int(np.sum(pos & (v > threshold_analytical)))
                pce["at_threshold"] += int(np.sum(pos & (v == threshold_analytical)))
                if np.any(z):
                    val = float(np.max(v[z]))
                    pce["max_positive_zero_code"] = (val if pce["max_positive_zero_code"] is None
                                                     else max(pce["max_positive_zero_code"], val))
                if np.any(nz):
                    val = float(np.min(v[nz]))
                    pce["min_positive_nonzero_code"] = (val if pce["min_positive_nonzero_code"] is None
                                                        else min(pce["min_positive_nonzero_code"], val))
            if lin is not None:
                m = (cv > 0) & (lin > 0.0)
                if np.any(m):
                    val = float(np.min(lin[m]))
                    min_linear_nonzero = val if min_linear_nonzero is None else min(min_linear_nonzero, val)
            if cnv is not None:
                m = (cv > 0) & (cnv > 0.0)
                if np.any(m):
                    val = float(np.min(cnv[m]))
                    min_convert_nonzero = val if min_convert_nonzero is None else min(min_convert_nonzero, val)
    for label in ("linear_in", "convert"):
        entry = threshold[label]
        per = entry["per_channel"]
        entry["below_threshold"] = sum(per[n]["below_threshold"] for n in channel_names)
        entry["above_threshold"] = sum(per[n]["above_threshold"] for n in channel_names)
        entry["at_threshold"] = sum(per[n]["at_threshold"] for n in channel_names)
        zeros = [per[n]["max_positive_zero_code"] for n in channel_names
                 if per[n]["max_positive_zero_code"] is not None]
        nonzeros = [per[n]["min_positive_nonzero_code"] for n in channel_names
                    if per[n]["min_positive_nonzero_code"] is not None]
        entry["max_positive_zero_code"] = max(zeros) if zeros else None
        entry["min_positive_nonzero_code"] = min(nonzeros) if nonzeros else None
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
        tags[tag] = (kind, n, value, off)

    def values(tag: int) -> tuple:
        kind, n, value, off = tags[tag]
        fmt = {1: "B", 2: "s", 3: "H", 4: "I"}[kind]
        size = struct.calcsize("<" + fmt) * n
        raw = data[off + 8:off + 8 + size] if size <= 4 else data[value:value + size]
        if len(raw) != size:
            raise ValueError("truncated TIFF tag")
        return struct.unpack("<" + fmt * n, raw)

    strip_offsets = values(273)
    strip_bytes = values(279)
    if len(strip_offsets) != len(strip_bytes):
        raise ValueError("TIFF strip tables differ")
    return b"".join(data[o:o + c] for o, c in zip(strip_offsets, strip_bytes))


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
