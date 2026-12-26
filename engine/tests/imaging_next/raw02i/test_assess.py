"""Controls on public old synthetic grids, mutation detection and score semantics."""
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import assess
import diagnostics as d
import synthetic_grid


class Controls(unittest.TestCase):
    def test_grid_inventory_and_prior_replay(self):
        grid = synthetic_grid.GRID
        self.assertEqual(d.digest(grid.read_bytes().replace(b"\r\n", b"\n")), assess.GRID_PIN)
        rows, _ = d.baseline(d.read(), d.constants(), d.volume(d.SOURCE.read_bytes()))
        expected = {(r["mode"], r["patch"]): r for r in d.table(d.DOCS, "PATH")}
        for row in rows:
            self.assertEqual(row["n_changed"], 0)
            if row["core"]:
                saved = expected[row["mode"], row["patch"]]
                self.assertEqual(int(saved["n"]), row["n"])
                self.assertAlmostEqual(float(saved["y_cpu"]), row["old_y"], delta=1e-6)
            if row["mode"] == "u":
                self.assertEqual(row["optical_y"], "")
        failures = []
        data = assess.check_gray(rows, failures)
        self.assertEqual(set(failures), {m+" gray steps" for m in "rkl"} | {"k dark contrast"})
        self.assertLess(data["exposures"]["k"]["middle"], 0)
        for item in data["exposures"].values():
            self.assertLess(item["old_step"], -1e-4)
            self.assertGreater(item["optical_step"], 0)

    def test_reject_duplicate_and_missing_grid_points(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"invalid.csv"
            rows = synthetic_grid.GRID.read_text(encoding="ascii").splitlines()
            for extra, msg in ((rows[:2] + rows[1:], "duplicate"), (rows[:1]+rows[2:], "grid mismatch")):
                path.write_text("\n".join(extra), encoding="ascii")
                with self.assertRaisesRegex(ValueError, msg):
                    d.read(path)

    def test_no_unregistered_edits(self):
        src = d.SOURCE.read_bytes()
        self.assertEqual(len(d.REGION), 48)
        with self.assertRaisesRegex(ValueError, "empty"):
            d.region(src, src)
        for offset, msg in ((0, "header"), (28, "diagonal"), (-1, "scope")):
            blob = bytearray(src)
            blob[offset] ^= 1
            with self.assertRaisesRegex(ValueError, msg):
                d.region(src, blob)

    def test_face_and_dense_coverage(self):
        grid = np.indices((5, 5, 5)).transpose(1, 2, 3, 0).astype("f")
        other = grid.copy()
        other[2, 2, 2] += .01
        incident = list(d.product((1, 2), repeat=3))
        ok = d.seams(incident, grid, other)
        self.assertEqual((ok["exterior"], ok["shared"], ok["max_density_gap"]), (24, 12, 0))
        self.assertGreater(d.seams(incident[1:], grid, other)["max_density_gap"], 0)

    def test_flat_curve_cannot_pass(self):
        controls = []
        for m in "rkl":
            for n in range(-8, -3):
                controls.append(dict(mode=m, patch=f"gray_{n}", old_y=.004+(n+8)*.0002,
                                     new_y=.004, optical_y=.004+(n+8)*.0002))
        failures = []
        assess.check_gray(controls, failures)
        self.assertIn("optical RMSE", failures)
        for m in "rkl":
            self.assertIn(m+" dark contrast", failures)
            self.assertIn(m+" gray steps", failures)

    def test_preserve_precision_failures(self):
        row = dict(mode="r", patch="gray_-6", old_restart=0, new_restart=3e-6)
        self.assertEqual(len(d.guard_rows([row])), 1)
        row.update(mode="l", patch="gray_-8")
        self.assertFalse(d.guard_rows([row]))
        row["new_restart"] = 2e-5
        self.assertEqual(len(d.guard_rows([row])), 1)
