"""CPU tests for RAW-03C synthetic batch analyzer helpers and checks."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

import raw03c_analyze as analyze
import raw03c_ops as ops


def write_run(work: Path, meta: dict, view: np.ndarray, grade_in=None, grade_out=None):
    work.mkdir(parents=True, exist_ok=True)
    (work / "run.json").write_text(json.dumps(meta), encoding="utf-8")
    h, w, _ = view.shape
    rgba = np.concatenate([view.astype("<u2"),
                           np.full((h, w, 1), 65535, dtype="<u2")], axis=2)
    (work / "view.u16").write_bytes(rgba.astype("<u2").tobytes())
    if grade_in is not None:
        stage = work / "stage"
        stage.mkdir(exist_ok=True)
        grade_in.astype("<f4").tofile(stage / "grade_in.f32")
        grade_out.astype("<f4").tofile(stage / "grade.f32")


class AnalyzeTest(unittest.TestCase):
    def test_import_without_windows_ctypes(self):
        """CPU analysis and host driver must import on Linux without WinDLL."""
        code = (
            "import ctypes, sys\n"
            "for name in ('WinDLL', 'windll'):\n"
            "    if hasattr(ctypes, name): delattr(ctypes, name)\n"
            f"sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})\n"
            "import raw03c_analyze, raw03c_run\n"
            "assert raw03c_analyze.strip_digests({'payload_sha256': 'x'}) == {}\n"
            "assert not hasattr(raw03c_run, '_K32')\n"
            "try:\n"
            "    raw03c_run._win_api()\n"
            "except OSError:\n"
            "    pass\n"
            "else:\n"
            "    raise AssertionError('expected OSError without WinDLL')\n"
        )
        proc = subprocess.run([sys.executable, "-B", "-c", code],
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    def test_stage_and_final_stats(self):
        rgb = np.array([[[-0.1, 0.2, 0.2], [0.0, 0.0, 0.0], [1.2, 0.5, 0.5]]],
                       dtype=np.float32)
        stats = analyze.stage_stats(rgb)
        self.assertEqual(stats["negative_pixels"], 1)
        self.assertEqual(stats["all_zero_pixels"], 1)
        self.assertEqual(stats["above_one_pixels"], 1)
        self.assertEqual(stats["nonpositive_pixels"], 1)
        final = np.array([[[65535, 10, 10], [0, 0, 0], [0, 20, 30]]], dtype=np.int32)
        fstats = analyze.final_stats(final)
        self.assertEqual(fstats["clip_pixels"], 1)
        self.assertEqual(fstats["all_zero_pixels"], 1)

    def test_operator_checks_pass(self):
        checks = analyze.operator_checks()
        self.assertTrue(checks["ok"], checks["failures"])

    def test_ramp_summary(self):
        h, w = 8, 16
        x = np.linspace(0, 1, w, dtype=np.float32)
        lin = np.stack([np.repeat(x[:, None], 3, axis=1)] * h, axis=0)
        final = np.clip(lin * 65535, 0, 65535).astype(np.int32)
        out = analyze.ramp_summary(lin, lin, final)
        self.assertTrue(out["final_monotonic_non_decreasing"])
        self.assertTrue(out["grade_monotonic_non_decreasing"])

    def test_mini_batch_and_mismatch(self):
        with tempfile.TemporaryDirectory(prefix="raw03c-analyze-") as tmp:
            root = Path(tmp)
            out = root / "out"
            h, w = 4, 8
            rng = np.random.default_rng(3)
            gin = rng.uniform(0.0, 0.6, size=(h, w, 3)).astype(np.float32)
            recipe = {"enabled": True, "exposure": 0.18, "contrast": 4.0,
                      "brightness": 13.0, "highlights": -45.0, "shadows": 1.0,
                      "blackPoint": 0.0, "whitePoint": 0.0, "saturation": 0.0,
                      "temperature": 0.0, "tint": 0.0}
            cases = {"patches": {
                "block": 4, "cols": 2, "rows": 1,
                "blocks": [
                    {"row": 0, "col": 0, "name": "dark", "rgb_linear": [0.0, 0.0, 0.0]},
                    {"row": 0, "col": 1, "name": "grey", "rgb_linear": [0.18, 0.18, 0.18]},
                ]}}
            final_a = np.clip(ops.grade_model(gin, recipe, "A") * 65535,
                              0, 65535).astype(np.int32)
            final_d2 = np.clip(ops.grade_model(gin, recipe, "D2") * 65535,
                              0, 65535).astype(np.int32)
            runs = []
            base_meta = {"host": "baseline", "op": "orig", "case": "patches",
                         "recipe": "recipe", "status": "ok",
                         "view": {"width": w, "height": h,
                                  "payload_sha256": "a" * 64},
                         "adjustments": recipe,
                         "process_version": 2, "no_film": True,
                         "admission": {"exclusive": True, "clear": True,
                                       "idle_points": 65, "idle_peak_mib": 1.0,
                                       "ceiling_mib": 2561.0},
                         "watch": {"present": True, "complete": True, "ok": True,
                                   "flags": [], "drain_points": 4, "samples": 80}}
            write_run(out / "base_patches_recipe", dict(base_meta, label="base_patches_recipe"),
                      final_a)
            runs.append({"label": "base_patches_recipe", "status": "ok"})
            for arm, final, op in (("A", final_a, "A"), ("D2", final_d2, "D2")):
                meta = {"label": f"{arm}_patches_recipe", "host": "probe", "op": op,
                        "case": "patches", "recipe": "recipe", "status": "ok",
                        "view": {"width": w, "height": h}, "adjustments": recipe,
                        "receipt_ok": True, "receipt": {"raw03c_op": op},
                        "process_version": 2, "no_film": True, "stage": True,
                        "receipt_lines": 1,
                        "calls": [{"index": 1, "method": "render_view",
                                   "payload_sha256": "b" * 64,
                                   "icc_sha256": "c" * 64,
                                   "rgb_sha256": "d" * 64}],
                        "memory_report": {"audit_faults": 0, "pending_bytes": 0},
                        "heaps": {"present": True, "nonlocal_peak_mib": 1.0,
                                  "device_peak_mib": 1.0},
                        "stages_log_present": True, "stages_end_ok": True,
                        "stages_audit_faults": 0, "stages_pending_bytes": 0,
                        "admission": {"exclusive": True, "clear": True, "idle_points": 65,
                                      "idle_peak_mib": 1.0, "ceiling_mib": 2561.0},
                        "watch": {"present": True, "complete": True, "ok": True,
                                  "flags": [], "drain_points": 4, "samples": 80,
                                  "max_temp_c": 50.0, "max_vram_used_mib": 1000.0,
                                  "min_physical_mib": 30000, "min_commit_mib": 30000}}
                gout = ops.grade_model(gin, recipe, arm)
                write_run(out / f"{arm}_patches_recipe", meta, final, gin, gout)
                runs.append({"label": f"{arm}_patches_recipe", "status": "ok",
                             "idle_points": 65})
            binding = {"checks": {"exe": True, "shader": True,
                                  "resources_manifest": True, "resources_files": True}}
            batch = {"runs": runs, "bindings": {"probe": binding, "baseline": binding},
                     "bindings_after": {"probe": binding, "baseline": binding}}
            summary = analyze.analyze(out, cases, batch)
            self.assertTrue(summary["checks"]["ok"], summary["checks"]["failures"])
            def keys(value):
                if isinstance(value, dict):
                    for key, item in value.items():
                        yield str(key)
                        yield from keys(item)
                elif isinstance(value, list):
                    for item in value:
                        yield from keys(item)
            digest_keys = [key for key in keys(summary)
                           if any(token in key.lower()
                                  for token in ("sha256", "sha1", "md5", "blake", "digest", "hash"))]
            self.assertEqual(digest_keys, [])
            encoded = json.dumps(summary)
            for fake in ("a" * 64, "b" * 64, "c" * 64, "d" * 64):
                self.assertNotIn(fake, encoded)
            self.assertEqual(len(summary["baseline_comparisons"]), 1)
            self.assertTrue(all(c["exact_bytes"] for c in summary["baseline_comparisons"]))
            # Corrupt A's view: the comparison must fail.
            work = out / "A_patches_recipe"
            rgba = np.frombuffer((work / "view.u16").read_bytes(), dtype="<u2").copy()
            rgba[0] ^= 1
            (work / "view.u16").write_bytes(rgba.tobytes())
            summary = analyze.analyze(out, cases, batch)
            self.assertFalse(summary["checks"]["ok"])
            self.assertTrue(any("differs from baseline" in f
                                for f in summary["checks"]["failures"]))


if __name__ == "__main__":
    unittest.main()
