"""Controls on public old synthetic grids, mutation detection and score semantics."""
import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import assess
import raw02i_diagnostics as d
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


    def test_black_anchor_and_offline_precision_are_scored(self):
        origin = d.volume(d.SOURCE.read_bytes())[:1, :1, :1]
        controls = dict(from_negative=dict(paper=2e-5, xyz=1e-6),
                        from_trace=dict(paper=2e-5, xyz=1e-6))
        failures = []
        k = d.constants()
        self.assertEqual(assess.check_limits(k, origin, origin, controls, failures)["abs_change"], 0)
        self.assertEqual(failures, [])
        controls["from_negative"]["xyz"] *= 1.01
        controls["from_trace"]["paper"] *= 1.01
        assess.check_limits(k, origin, origin+.2, controls, failures)
        self.assertEqual(failures, ["black anchor", "offline precision from_negative",
                                    "offline precision from_trace"])


class PublishedRejection(unittest.TestCase):
    """Reconstruct the evaluated bytes, independent of libm in the generator."""

    @staticmethod
    def rows(name):
        with (d.DOCS/f"RAW02I-{name}.csv").open(encoding="utf8", newline="") as stream:
            return list(csv.DictReader(stream))

    @classmethod
    def setUpClass(cls):
        cls.result = json.loads((d.DOCS/"RAW02I-RESULT.json").read_text(encoding="utf8"))
        cls.src = d.SOURCE.read_bytes()
        data = bytearray(cls.src)
        view = d.volume(data)
        for row in cls.rows("VERTICES"):
            index = tuple(int(row[k]) for k in "ijk")
            if view[index].tobytes().hex() != row["old_hex"]:
                raise ValueError("wrong original vertex")
            view[index] = np.frombuffer(bytes.fromhex(row["new_hex"]), "<f4")
        cls.data = bytes(data)
        cls.old, cls.new = d.volume(cls.src), d.volume(cls.data)
        cls.changed, cls.cells = d.region(cls.src, cls.data)

    def test_public_delta_and_incident_cells(self):
        r = self.result
        self.assertEqual(d.digest(self.src), r["source"])
        self.assertEqual(r["source"], r["restored"])
        self.assertEqual(d.digest(self.data), r["derived"])
        self.assertEqual(d.IDENTITY["constants"], r["constants"])
        self.assertEqual(r["inputs"], assess.GRID_PIN)
        self.assertEqual((len(self.changed), len(self.cells)), (34, 87))
        self.assertEqual(len(self.changed), len(self.rows("VERTICES")))
        self.assertEqual(d.seams(self.cells, self.old, self.new), r["faces"])
        dense = self.rows("CELLS")
        self.assertEqual([tuple(int(s[i]) for i in "ijk") for s in dense], self.cells)
        self.assertTrue(all(int(s["n"]) == 729 for s in dense))

    def test_published_failure_and_population(self):
        r = self.result
        self.assertFalse(r["candidate_gpu_measured"])
        self.assertEqual(d.IDENTITY["coordinate_exceptions"], r["prior_core_q_fail"])
        self.assertEqual(d.IDENTITY["strict_paper_exceptions"], r["prior_paper_strict_fail"])
        rows = self.rows("PATCHES")
        self.assertEqual(len(rows), 73)
        self.assertEqual(sum(int(s["n"]) for s in rows if s["core"] == "1"), 1920)
        self.assertEqual(sum(int(s["n"]) for s in rows if s["core"] == "0"), 2052)
        self.assertEqual(sum(int(s["n_changed"]) for s in rows), r["changed_points"])
        self.assertEqual(sum(int(s["q_failed"]) for s in rows), 7+65)
        self.assertIsNone(r["color"]["vertices"]["hue_max"])
        self.assertEqual(r["color"]["vertices"]["c3"], 0)
        interior = r["profiles"]["interior"]
        self.assertEqual(interior["resolved"]+interior["persistent"], 413)
        self.assertEqual(interior["introduced"]+interior["persistent"], 181)
        self.assertEqual(interior["introduced"], 89)
        self.assertEqual(interior["introduced_in_neighbors"], 89)
        self.assertEqual(interior["introduced_in_nominated"], 0)
        self.assertEqual(r["black_anchor"]["abs_change"], 0)
        self.assertIn("index", r["candidate_checks_failed"])

    def test_replay_both_improvements_and_vetoes(self):
        k = d.constants()
        cases = d.read()
        controls = d.controls(cases, k, self.old, self.new)
        for name in ("from_negative", "from_trace"):
            self.assertEqual(controls[name]["n"], 1920)
            self.assertLessEqual(controls[name]["paper"], 2e-5)
            self.assertLessEqual(controls[name]["xyz"], 1e-6)
        rows, trajectory = d.patch_report(cases, k, self.old, self.new)
        for row, stored in zip(rows, self.rows("PATCHES"), strict=True):
            self.assertEqual((row["mode"], row["patch"]), (stored["mode"], stored["patch"]))
            for name in ("old_y", "new_y"):
                self.assertAlmostEqual(row[name], float(stored[name]), delta=1e-6)
        failures = []
        g = assess.check_gray(rows, failures)
        for case in g["exposures"].values():
            self.assertLess(case["old_step"], 0)
            self.assertGreater(case["new_step"], 0)
        self.assertEqual(failures, ["l gray steps"])
        p = assess.profiles(k, self.old, self.new, self.cells, trajectory, failures)
        self.assertIn("index", failures)
        self.assertIn("near-neutral interiors", failures)
        self.assertNotIn("equal", failures)
        self.assertGreater(p["index_segments"]["4-5"]["new"]["fall"], 2e-4)
        self.assertEqual(p["index_segments"]["5-8"]["new"], p["index_segments"]["5-8"]["old"])
        self.assertGreater(p["interior"]["introduced"], 0)
