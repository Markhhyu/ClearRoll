"""CPU-only tests of the analyzer CLI and manifest flow."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

import raw03a_model as model
import raw03a_synth as synth
from test_raw03a_metrics import _write_pv1_counterexample

HERE = Path(__file__).resolve().parent


class AnalyzeCliTest(unittest.TestCase):
    def test_manifest_and_pairs(self):
        with tempfile.TemporaryDirectory(prefix="raw03a-cli-") as tmp:
            tmp = Path(tmp)
            left = tmp / "left"
            right = tmp / "right"
            info = _write_pv1_counterexample(left)
            cam_b = info["cam16_rgb"].copy()
            cam_b[0, 1] = (0.5, 0.5, 0.5)
            cam_b[0, 4] = (0.5, 0.5, 0.5)
            cam_b[0, 2] = (0.0, 0.0, 0.0)
            packed_b = model.pack_codes(cam_b, 0, 16)
            synth.write_stage_dir(
                right, raw=info["raw"], meta=info["meta"], headroom=False, rcd=False,
                demosaic=info["demosaic"], print_rgb=info["print_rgb"],
                grade_rgb=info["grade_rgb"], grade_flags=info["grade_flags"],
                matrix_rgb=info["matrix_rgb"], cam16_rgb=cam_b, pack_mode=0,
                flags=np.zeros_like(info["flags"]), packed=packed_b)
            actual = tmp / "actual.u16"
            actual.write_bytes((left / "packed.u16").read_bytes())
            manifest = {
                "runs": {"pv1_left": str(left), "pv1_right": str(right)},
                "pairs": [["pv1_left", "pv1_right", "process_version"]],
                "actual_bytes": {"pv1_left": str(actual)},
            }
            manifest_path = tmp / "manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            out = tmp / "summary.json"
            subprocess.run([sys.executable, "-B", str(HERE / "raw03a_analyze.py"),
                            "--manifest", str(manifest_path), "--out", str(out)],
                           check=True, timeout=60)
            result = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(set(result["runs"]), {"pv1_left", "pv1_right"})
            self.assertIn("pv1_left__vs__pv1_right", result["comparisons"])
            self.assertTrue(result["runs"]["pv1_left"]["equivalence"]["actual_output"]["match"])
            self.assertFalse(result["runs"]["pv1_right"]["equivalence"]["actual_output"])
            comp = result["comparisons"]["pv1_left__vs__pv1_right"]
            self.assertEqual(comp["same_coordinate"]["clip_left_only"], 2)
            self.assertEqual(comp["same_coordinate"]["black_right_only"], 1)
            text = out.read_text(encoding="utf-8")
            self.assertNotIn("C:\\\\", text)
            self.assertNotIn(str(tmp), text)
            self.assertNotIn("sha256", text.lower())
            self.assertNotIn("digest", text.lower())
            self.assertNotIn("stage_digests", text)

    def test_run_pair_flags(self):
        with tempfile.TemporaryDirectory(prefix="raw03a-cli-") as tmp:
            tmp = Path(tmp)
            info = _write_pv1_counterexample(tmp / "a")
            packed = (tmp / "a" / "packed.u16").read_bytes()
            actual = tmp / "actual.u16"
            actual.write_bytes(packed)
            proc = subprocess.run(
                [sys.executable, "-B", str(HERE / "raw03a_analyze.py"),
                 "--run", f"a={tmp / 'a'}", "--actual-bytes", f"a={actual}"],
                check=True, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=60)
            result = json.loads(proc.stdout)
            self.assertTrue(result["runs"]["a"]["equivalence"]["actual_output"]["match"])
            bad = tmp / "bad.u16"
            bad.write_bytes(packed[:-2] + b"\x00\x00")
            proc = subprocess.run(
                [sys.executable, "-B", str(HERE / "raw03a_analyze.py"),
                 "--run", f"a={tmp / 'a'}", "--actual-bytes", f"a={bad}"],
                check=True, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=60)
            result = json.loads(proc.stdout)
            self.assertFalse(result["runs"]["a"]["equivalence"]["actual_output"]["match"])

    def test_rejects_bad_labels(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(HERE / "raw03a_analyze.py"), "--run", "bad label=x"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        self.assertNotEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
