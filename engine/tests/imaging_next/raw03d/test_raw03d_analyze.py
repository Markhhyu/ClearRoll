"""CPU tests for RAW-03D chunked stage analyzer and desensitized summaries."""
from __future__ import annotations

import json
import re
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

import raw03d_analyze as analyze
import raw03d_ops as ops


def write_stage(run_dir: Path, stage: str, arr: np.ndarray, *, dtype: str,
                chunk_rows: int = 1, extra: dict | None = None):
    run_dir.mkdir(parents=True, exist_ok=True)
    arr = np.asarray(arr)
    h, w, c = arr.shape
    if dtype == "float32":
        data = arr.astype("<f4").tobytes()
        ext = "f32"
        meta_dtype = "float32"
    else:
        data = arr.astype("<u2").tobytes()
        ext = "u16"
        meta_dtype = "uint16"
    (run_dir / f"{stage}.{ext}").write_bytes(data)
    meta = {
        "stage": stage, "width": w, "height": h, "channels": c,
        "dtype": meta_dtype, "chunk_rows": chunk_rows,
        "chunks": (h + chunk_rows - 1) // chunk_rows,
        "bytes": len(data),
    }
    if extra:
        meta.update(extra)
    (run_dir / f"{stage}.json").write_text(json.dumps(meta), encoding="utf-8")


def write_multistrip_tiff(path: Path, pixels: np.ndarray):
    """Minimal 16-bit RGB TIFF with two strips, like host exports."""
    h, w, c = pixels.shape
    raw = pixels.astype("<u2").tobytes()
    strip_rows = 1
    strip_bytes = w * strip_rows * c * 2
    strip_count = (h + strip_rows - 1) // strip_rows
    ifd = 8
    n_tags = 10
    extra = 8 + 2 + 12 * n_tags + 4
    bits_off = extra
    bits = struct.pack("<HHH", 16, 16, 16)
    offsets_off = bits_off + len(bits)
    pixel_off = offsets_off + 8 + 8
    strip_offsets = [pixel_off + i * strip_bytes for i in range(strip_count)]
    strip_counts = [min(strip_bytes, len(raw) - i * strip_bytes)
                    for i in range(strip_count)]
    entries = []

    def entry(tag, kind, n, value, inline=False):
        field = struct.pack("<H", value) + b"\0\0" if inline else struct.pack("<I", value)
        entries.append(struct.pack("<HHI", tag, kind, n) + field)

    entry(256, 4, 1, w)
    entry(257, 4, 1, h)
    entry(258, 3, 3, bits_off)
    entry(259, 3, 1, 1, inline=True)
    entry(262, 3, 1, 2, inline=True)
    entry(273, 4, strip_count, offsets_off)
    entry(277, 3, 1, c, inline=True)
    entry(278, 4, 1, strip_rows)
    entry(279, 4, strip_count, offsets_off + 8)
    entry(284, 3, 1, 1, inline=True)
    data = (b"II*\0" + struct.pack("<I", ifd) + struct.pack("<H", n_tags)
            + b"".join(entries) + struct.pack("<I", 0) + bits
            + struct.pack("<" + "I" * strip_count, *strip_offsets)
            + struct.pack("<" + "I" * strip_count, *strip_counts) + raw)
    path.write_bytes(data)


class AnalyzeTest(unittest.TestCase):
    def test_import_without_windows_ctypes(self):
        code = (
            "import ctypes, sys\n"
            "for name in ('WinDLL', 'windll'):\n"
            "    if hasattr(ctypes, name): delattr(ctypes, name)\n"
            f"sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})\n"
            "import raw03d_ops, raw03d_probes, raw03d_analyze, raw03d_instrument, raw03d_synth, raw03d_run\n"
            "print('ok')\n"
        )
        proc = subprocess.run([sys.executable, "-B", "-c", code],
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    def test_stage_stats_and_chunked_rows(self):
        with tempfile.TemporaryDirectory(prefix="raw03d-analyze-") as tmp:
            run = Path(tmp) / "run"
            arr = np.array([[[0.0, 1e-6, -1e-6], [0.0, 0.0, 0.0]],
                            [[0.5, 0.0, 0.0], [1e-7, 2e-7, 3e-7]]], dtype=np.float32)
            write_stage(run, "linear_in", arr, dtype="float32", chunk_rows=1)
            rows = list(analyze.iter_rows(run / "linear_in.json", rows_per_chunk=1))
            self.assertEqual(len(rows), 2)
            stats = analyze.stage_stats(run / "linear_in.json")
            self.assertEqual(stats["width"], 2)
            self.assertEqual(stats["height"], 2)
            self.assertEqual(stats["channels"], 3)
            self.assertEqual(stats["negative_elements"], 1)
            self.assertEqual(stats["zero_elements"], 6)
            self.assertEqual(stats["all_zero_pixels"], 1)
            self.assertEqual(stats["single_channel_zero_pixels"], 1)
            self.assertAlmostEqual(stats["min_value"], -1e-6, delta=1e-12)
            self.assertAlmostEqual(stats["min_positive"], 1e-7, delta=1e-12)
            self.assertIsNone(stats["min_nonzero_code"])

    def test_trace_zero_origins_and_min_input(self):
        with tempfile.TemporaryDirectory(prefix="raw03d-analyze-") as tmp:
            run = Path(tmp) / "run"
            # 8 pixels x 1 row x 3 channels; each pixel exercises one origin.
            thr = ops.min_resolvable_input(0)
            lin = np.zeros((1, 8, 3), dtype=np.float32)
            grd = np.zeros((1, 8, 3), dtype=np.float32)
            cnv = np.zeros((1, 8, 3), dtype=np.float32)
            code = np.zeros((1, 8, 3), dtype=np.uint16)
            # pixel 0: nonzero (all channels)
            lin[0, 0] = [1e-3, 2e-3, 3e-3]
            grd[0, 0] = lin[0, 0]; cnv[0, 0] = lin[0, 0]; code[0, 0] = [100, 200, 300]
            # pixel 1: negative at linear_in
            lin[0, 1] = [-1e-4, 1e-4, 1e-4]
            grd[0, 1] = lin[0, 1]; cnv[0, 1] = lin[0, 1]; code[0, 1] = [0, 100, 100]
            # pixel 2: negative at grade
            lin[0, 2] = [1e-4, 1e-4, 1e-4]
            grd[0, 2] = [1e-4, -1e-4, 1e-4]
            cnv[0, 2] = [1e-4, -1e-4, 1e-4]; code[0, 2] = [100, 0, 100]
            # pixel 3: negative at convert
            lin[0, 3] = [1e-4, 1e-4, 1e-4]
            grd[0, 3] = [1e-4, 1e-4, 1e-4]
            cnv[0, 3] = [1e-4, 1e-4, -1e-4]; code[0, 3] = [100, 100, 0]
            # pixel 4: quantization zero (positive below threshold)
            lin[0, 4] = [thr * 0.5, 1e-4, 1e-4]
            grd[0, 4] = lin[0, 4]; cnv[0, 4] = lin[0, 4]
            code[0, 4] = [0, 100, 100]
            # pixel 5: true zero (all zero)
            # pixel 6: all-zero RGB pixel
            # pixel 7: single-channel zero (only R nonzero)
            lin[0, 7] = [1e-4, 0.0, 0.0]
            grd[0, 7] = lin[0, 7]; cnv[0, 7] = lin[0, 7]; code[0, 7] = [100, 0, 0]
            write_stage(run, "linear_in", lin, dtype="float32", chunk_rows=1)
            write_stage(run, "grade", grd, dtype="float32", chunk_rows=1)
            write_stage(run, "convert", cnv, dtype="float32", chunk_rows=1)
            write_stage(run, "out16", code, dtype="uint16", chunk_rows=1,
                        extra={"bits": 16, "target_cctf_mode": 0})
            summary = analyze.trace_run(run)
            self.assertEqual(summary["schema"], "raw03d-stage-trace-v2")
            self.assertEqual(summary["width"], 8)
            self.assertEqual(summary["height"], 1)
            self.assertEqual(summary["out16"]["all_zero_pixels"], 2)
            self.assertEqual(summary["out16"]["single_channel_zero_pixels"], 1)
            origins = summary["zero_origins"]
            self.assertGreater(origins.get("nonzero", 0), 0)
            self.assertEqual(origins.get("negative_clip_linear_in"), 1)
            self.assertEqual(origins.get("negative_clip_grade"), 1)
            self.assertEqual(origins.get("negative_clip_convert"), 1)
            self.assertEqual(origins.get("quantization_zero"), 1)
            self.assertEqual(origins.get("true_zero"), 8)
            self.assertAlmostEqual(summary["min_positive_linear_in_nonzero_out16"],
                                   1e-4, delta=1e-9)
            self.assertEqual(summary["out16"]["min_nonzero_code"], 100)
            self.assertIn("per_channel_origins", summary)
            self.assertEqual(set(summary["per_channel_origins"]), {"R", "G", "B"})
            self.assertEqual(set(summary["first_zero_stage"]), {"R", "G", "B"})
            self.assertIn("reversal_by_channel", summary)
            self.assertIn("threshold", summary)
            self.assertIn("out16_per_channel", summary)
            self.assertAlmostEqual(summary["threshold"]["analytical_threshold"],
                                   ops.min_resolvable_input(0), delta=1e-18)
            text = json.dumps(summary)
            self.assertIsNone(re.search(r"\b[0-9a-fA-F]{64}\b", text))
            self.assertNotIn(str(run), text)
            self.assertNotIn("C:\\", text)
            self.assertNotIn("E:\\", text)

    def test_missing_out16_and_probe_summary(self):
        with tempfile.TemporaryDirectory(prefix="raw03d-analyze-") as tmp:
            run = Path(tmp) / "run"
            run.mkdir()
            with self.assertRaises(ValueError):
                analyze.trace_run(run)
        summary = analyze.probe_summary(0)
        self.assertTrue(summary["checks"]["ok"], summary["checks"]["failures"])
        self.assertEqual(summary["cctf"], "sRGB")
        self.assertIn("identity_selftest", summary)
        cleaned = analyze.strip_forbidden({"path": "x", "hash_sha256": "y", "ok": 1})
        self.assertEqual(cleaned, {"ok": 1})

    def test_film_stage_zero_origin_trace(self):
        with tempfile.TemporaryDirectory(prefix="raw03d-analyze-film-") as tmp:
            run = Path(tmp) / "film"
            lin = np.array([[[1e-4, 1e-4, 1e-4], [1e-4, 1e-4, 1e-4]]],
                           dtype=np.float32)
            grd = lin.copy()
            cnv = lin.copy()
            fin = np.array([[[1e-4, 1e-4, 1e-4], [1e-4, 1e-4, 1e-4]]],
                           dtype=np.float32)
            fneg = np.array([[[1e-4, 1e-4, 1e-4], [1e-4, -1e-4, 1e-4]]],
                            dtype=np.float32)
            code = np.array([[[100, 100, 100], [100, 0, 100]]],
                            dtype=np.uint16)
            write_stage(run, "film_in", fin, dtype="float32", chunk_rows=1)
            write_stage(run, "film_negative", fneg, dtype="float32", chunk_rows=1)
            write_stage(run, "linear_in", lin, dtype="float32", chunk_rows=1)
            write_stage(run, "grade", grd, dtype="float32", chunk_rows=1)
            write_stage(run, "convert", cnv, dtype="float32", chunk_rows=1)
            write_stage(run, "out16", code, dtype="uint16", chunk_rows=1,
                        extra={"bits": 16, "target_cctf_mode": 0})
            summary = analyze.trace_run(run)
            self.assertIn("film_in", summary["stages_present"])
            self.assertIn("film_negative", summary["stages_present"])
            self.assertEqual(summary["zero_origins"].get("negative_clip_film_negative"), 1)
            self.assertGreater(summary["zero_origins"].get("nonzero", 0), 0)

    def test_per_channel_reversal_and_threshold_context(self):
        with tempfile.TemporaryDirectory(prefix="raw03d-analyze-thr-") as tmp:
            run = Path(tmp) / "run"
            thr = ops.min_resolvable_input(0)
            # One pixel, three channels: R below threshold zero, G above nonzero,
            # B positive at linear_in then negative at convert (sign reversal).
            lin = np.array([[[thr * 0.5, thr * 2.0, 1e-4]]], dtype=np.float32)
            grd = np.array([[[thr * 0.5, thr * 2.0, 1e-4]]], dtype=np.float32)
            cnv = np.array([[[thr * 0.5, thr * 2.0, -1e-4]]], dtype=np.float32)
            code = np.array([[[0, 10, 0]]], dtype=np.uint16)
            write_stage(run, "linear_in", lin, dtype="float32", chunk_rows=1)
            write_stage(run, "grade", grd, dtype="float32", chunk_rows=1)
            write_stage(run, "convert", cnv, dtype="float32", chunk_rows=1)
            write_stage(run, "out16", code, dtype="uint16", chunk_rows=1,
                        extra={"bits": 16, "target_cctf_mode": 0})
            summary = analyze.trace_run(run)
            self.assertEqual(summary["zero_origins"].get("negative_clip_convert"), 1)
            self.assertEqual(summary["zero_origins"].get("quantization_zero"), 1)
            self.assertEqual(summary["reversal_by_channel"]["B"].get("grade->convert"), 1)
            self.assertEqual(summary["threshold"]["convert"]["per_channel"]["R"]["max_positive_zero_code"],
                             float(lin[0, 0, 0]))
            self.assertEqual(summary["threshold"]["convert"]["per_channel"]["G"]["min_positive_nonzero_code"],
                             float(lin[0, 0, 1]))
            self.assertGreaterEqual(summary["threshold"]["convert"]["below_threshold"], 1)
            self.assertGreaterEqual(summary["threshold"]["convert"]["above_threshold"], 1)

    def test_compare_pixel_bytes_and_work_outputs(self):
        a = np.array([[[100, 200, 300, 65535], [0, 0, 0, 65535]]], dtype="<u2").tobytes()
        b = np.array([[[100, 201, 300, 65535], [0, 0, 0, 65535]]], dtype="<u2").tobytes()
        exact = analyze.compare_pixel_bytes(a, a, channels=4, bits=16)
        self.assertTrue(exact["exact"])
        self.assertEqual(exact["differing_channels"], 0)
        diff = analyze.compare_pixel_bytes(a, b, channels=4, bits=16)
        self.assertFalse(diff["exact"])
        self.assertEqual(diff["differing_pixels"], 1)
        self.assertEqual(diff["differing_channels"], 1)
        self.assertEqual(diff["per_channel_diff"], [0, 1, 0, 0])
        self.assertEqual(diff["max_abs_diff"], 1)
        with tempfile.TemporaryDirectory(prefix="raw03d-compare-") as tmp:
            left, right = Path(tmp) / "control", Path(tmp) / "probe"
            left.mkdir(); right.mkdir()
            (left / "view.u16").write_bytes(a)
            (right / "view.u16").write_bytes(a)
            same = analyze.compare_work_outputs(left, right)
            self.assertTrue(same["exact"])
            self.assertEqual(same["files_compared"], 1)
            (right / "view.u16").write_bytes(b)
            different = analyze.compare_work_outputs(left, right)
            self.assertFalse(different["exact"])
            self.assertEqual(different["total_differing_channels"], 1)
            (right / "view.u16").unlink()
            missing = analyze.compare_work_outputs(left, right)
            self.assertFalse(missing["exact"])
            self.assertTrue(missing["surfaces"]["view.u16"]["missing"])

    def test_vectorized_trace_run_64x64(self):
        with tempfile.TemporaryDirectory(prefix="raw03d-vector-") as tmp:
            run_dir = Path(tmp) / "run"
            h = w = 64
            rng = np.random.default_rng(1234)
            lin = rng.uniform(0.0, 0.002, size=(h, w, 3)).astype(np.float32)
            lin[0, 0] = 0.0
            lin[1, 1] = -1e-6
            grd = lin.copy()
            cnv = lin.copy()
            cnv[2, 2] = -1e-4
            code = np.where(cnv > 5.905194e-7, 100, 0).astype(np.uint16)
            write_stage(run_dir, "linear_in", lin, dtype="float32", chunk_rows=16)
            write_stage(run_dir, "grade", grd, dtype="float32", chunk_rows=16)
            write_stage(run_dir, "convert", cnv, dtype="float32", chunk_rows=16)
            write_stage(run_dir, "out16", code, dtype="uint16", chunk_rows=16,
                        extra={"bits": 16, "target_cctf_mode": 0})
            started = time.monotonic()
            summary = analyze.trace_run(run_dir)
            elapsed = time.monotonic() - started
            self.assertLess(elapsed, 1.0)
            self.assertEqual(summary["width"], w)
            self.assertEqual(summary["height"], h)
            self.assertEqual(summary["out16"]["nonzero_pixels"], int(np.sum(np.any(code > 0, axis=-1))))
            self.assertEqual(summary["out16"]["all_zero_pixels"], int(np.sum(np.all(code == 0, axis=-1))))
            self.assertEqual(sum(summary["zero_origins"].values()), h * w * 3)
            self.assertEqual(sum(sum(v.values()) for v in summary["per_channel_origins"].values()),
                             h * w * 3)
            self.assertIn("rows_per_chunk=64", Path(analyze.__file__).read_text(encoding="utf-8"))

    def test_multistrip_tiff_compare(self):
        with tempfile.TemporaryDirectory(prefix="raw03d-tiff-") as tmp:
            left, right = Path(tmp) / "left", Path(tmp) / "right"
            left.mkdir(); right.mkdir()
            pixels = np.array([[[1, 2, 3], [4, 5, 6]],
                               [[7, 8, 9], [10, 11, 12]]], dtype="<u2")
            write_multistrip_tiff(left / "export_1.tif", pixels)
            write_multistrip_tiff(right / "export_1.tif", pixels)
            parsed = analyze._parse_tiff_rgb(left / "export_1.tif")
            self.assertEqual(parsed, pixels.tobytes())
            same = analyze.compare_work_outputs(left, right)
            self.assertTrue(same["exact"])
            changed = pixels.copy()
            changed[1, 1, 2] = 13
            write_multistrip_tiff(right / "export_1.tif", changed)
            diff = analyze.compare_work_outputs(left, right)
            self.assertFalse(diff["exact"])
            self.assertEqual(diff["total_differing_channels"], 1)

    def test_strip_forbidden_no_digest_or_path_keys(self):
        summary = analyze.probe_summary(0)
        cleaned = analyze.strip_forbidden(summary)
        text = json.dumps(cleaned)
        self.assertNotIn("path", text.lower())
        self.assertNotIn("sha256", text.lower())
        self.assertNotIn("digest", text.lower())


if __name__ == "__main__":
    unittest.main()
