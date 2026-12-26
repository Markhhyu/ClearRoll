"""Published controls and stop conditions. All input here is synthetic."""
from pathlib import Path
import sys
import unittest

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from diagnose import check_rows, validate
from verify_published import DOCS, check, table


class Tables(unittest.TestCase):
    def test_public_replay(self):
        data = check()
        self.assertEqual(data["cases"], 16)
        self.assertLess(data["delta_y"], -1e-4)
        self.assertLess(data["equal_delta_y"], -1e-4)

    def test_identity_and_scope(self):
        rows = table(DOCS, "PATH")
        self.assertEqual(sum(int(r["n"]) for r in rows), 1920)
        self.assertEqual(sum(int(r["outside_channels"]) for r in rows), 0)
        self.assertEqual(sum(int(r["edge_channels"]) for r in rows), 0)
        self.assertEqual(sum(int(r["neutral_outside"]) for r in rows), 0)
        self.assertEqual(sum(int(r["q_failed_points"]) for r in rows), 7)
        for row in rows:
            failed = row["mode"] == "l" and row["patch"] == "gray_-8"
            self.assertEqual(float(row["max_q"]) > 1e-5, failed)
            self.assertLessEqual(float(row["q_max_from_v"]), 1e-5)
            self.assertLessEqual(float(row["max_paper"]), 1e-5)
            self.assertLessEqual(float(row["max_scan_only"]), 1e-6)
            self.assertLessEqual(float(row["max_xyz"]), 1e-6)
            self.assertEqual(float(row["max_cell"]), 0)

    def test_integer_check_alone_misses_interior(self):
        rows = table(DOCS, "SECTION")
        self.assertEqual(len(rows), 65)
        y = np.array([float(r["index_y"]) for r in rows])
        self.assertTrue(np.all(np.diff(y[::16]) > 0))
        self.assertGreater(y[8] - y[16], 1e-4)
        self.assertGreater(float(rows[8]["equal_y"]) - float(rows[16]["equal_y"]), 1e-4)

    def test_public_stage_guards(self):
        rows = table(DOCS, "PATH")
        for key in ("max_trace_vs_original", "max_paper", "max_sampling_only", "max_scan_only",
                    "max_xyz", "max_a", "max_q", "q_max_from_v", "y_optical"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                check_rows([dict(rows[0], **{key: 0.1}), *rows[1:]])
        with self.assertRaisesRegex(ValueError, "q verdict"):
            check_rows([dict(r, q_status="PASS") for r in rows])

    def test_batch_completeness(self):
        snapshot = dict(ok=True, complete=True, flags=[], drain_points=4, idle_points=61)
        surfaces = {k: dict(exact=True, pixels=768*512, differing_channels=0)
                    for k in ("view_1.u16", "view_3.u16", "view.u16",
                              "proof_2.bin", "export_4.tif", "export_5.tif")}
        receipt = dict(rows={m+a: dict(watch=snapshot.copy()) for m in "rklu" for a in "XUH"},
                       pairs=[dict(control=m+"X", probe=m+a, exact=True, files_compared=6,
                                   surfaces=surfaces.copy())
                              for m in "rklu" for a in "UH"])
        good = dict(event4101=0, loss=0, count=12)
        validate(receipt, good)
        for key in ("event4101", "loss", "count"):
            with self.assertRaises(ValueError):
                validate(receipt, {**good, key: 1})
        receipt["rows"]["lU"]["watch"]["complete"] = False
        with self.assertRaises(ValueError):
            validate(receipt, good)
        receipt["rows"]["lU"]["watch"]["complete"] = True
        del receipt["pairs"][0]["surfaces"]["view_1.u16"]
        with self.assertRaises(ValueError):
            validate(receipt, good)
        receipt["pairs"][0] = receipt["pairs"][1]
        with self.assertRaises(ValueError):
            validate(receipt, good)


if __name__ == "__main__":
    unittest.main()
