"""RAW02J-D CSV export interface tests (no file writes)."""
from __future__ import annotations

import csv
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import raw02j_tables as tables  # noqa: E402


class TableChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = tables.export_tables(sample_step=1)

    def test_table_counts(self):
        counts = {k: len(v) for k, v in self.tables.items()}
        self.assertEqual(counts, {
            "original_failures": 10955,
            "i_failures": 728,
            "i_legacy_349_diagnostic": 349,
            "support_vertices": 26,
            "support_affected_cells": 101,
            "near_cells": 442,
            "curves": 15,
            "prefix_fall_violations": 7805,
            "interfaces": 1128,
            "identity_audit": 29,
        })

    def test_original_and_i_failure_mapping_columns(self):
        rows = self.tables["original_failures"]
        self.assertTrue(all(int(r["capacity_ok"]) == 1 for r in rows))
        self.assertTrue(all(int(r["structural_reachable"]) == 1 for r in rows))
        row = rows[0]
        for key in ("nonzero_start", "nonzero_end", "vertices_start", "weights_start",
                    "vertices_end", "weights_end", "active_vertices",
                    "active_I_changed", "active_I_frozen_incl_diagonal",
                    "support_active_vertices", "support_dof_vertices",
                    "boundary_shared_pairs", "boundary_exterior_faces",
                    "capacity_ok", "structural_reachable"):
            self.assertIn(key, row)
        # Newly affected cell (4,4,5) old failures are mapped and supported.
        c45 = [r for r in rows if "near_old/(4, 4, 5)/" in r["id"]]
        self.assertEqual(len(c45), 13)
        self.assertTrue(all(int(r["support_dof_vertices"]) > 0 for r in c45))
        irows = self.tables["i_failures"]
        persistent = [r for r in irows if r["old_failure_status"] == "old_fail_persistent"]
        regression = [r for r in irows if r["old_failure_status"] == "I_new_only_regression"]
        self.assertEqual(len(persistent), 601)
        self.assertEqual(len(regression), 127)
        self.assertEqual(sum(int(r["regression_protection"]) for r in irows), 127)
        reg_cells = {r["id"].split("/")[1] for r in regression
                     if r["id"].startswith("near_new/")}
        self.assertEqual(len(reg_cells), 7)
        legacy = self.tables["i_legacy_349_diagnostic"]
        self.assertEqual(len(legacy), 349)
        self.assertTrue(all("legacy fixed-peak-pair" in r["note"] for r in legacy))

    def test_support_vertices_and_closed_affected_cells(self):
        sv = self.tables["support_vertices"]
        self.assertEqual(len(sv), 26)
        self.assertEqual(sum(int(r["diagonal"]) for r in sv), 8)
        self.assertEqual(sum(int(r["non_diagonal"]) for r in sv), 18)
        self.assertEqual(sum(int(r["in_structural_support"]) for r in sv), 11)
        self.assertTrue(all(r["capacity_witness"] for r in sv))
        self.assertNotIn("structural_witnesses", sv[0])
        self.assertIn("structural_witness_count", sv[0])
        self.assertIn("structural_witness_example", sv[0])
        for row in sv:
            count = int(row["structural_witness_count"])
            self.assertGreaterEqual(count, 0)
            self.assertEqual(bool(row["structural_witness_example"]), count > 0)
        cells = self.tables["support_affected_cells"]
        self.assertEqual(len(cells), 101)
        self.assertTrue(all(int(r["support_vertex_count"]) >= 1 for r in cells))
        self.assertTrue(all(int(r["in_g2_scope"]) == 1 for r in cells))
        self.assertEqual(sum(int(r["is_near_neutral_range_le_1"]) for r in cells), 57)
        self.assertEqual(sum(int(r["newly_affected_near_vs_I30"]) for r in cells), 27)
        self.assertTrue(all("shared_neighbor_cells" in r and
                            "exterior_boundary_neighbors" in r for r in cells))

    def test_near_cells_curves_prefix_and_interfaces(self):
        near = self.tables["near_cells"]
        self.assertEqual(len(near), 442)
        self.assertEqual(sum(int(r["in_g2_scope"]) for r in near), 85)
        self.assertEqual(sum(int(r["old_fail"]) for r in near), 603)
        self.assertEqual(sum(int(r["new_fail"]) for r in near), 371)
        self.assertEqual(sum(int(r["old_fail"]) for r in near
                             if int(r["in_g2_scope"]) == 1), 568)
        self.assertEqual(sum(int(r["old_fail"]) for r in near
                             if int(r["in_g2_scope"]) == 0), 35)
        self.assertEqual(sum(int(r["affected_by_support"]) for r in near), 57)
        self.assertTrue(all(int(r["points"]) == 27 for r in near))
        curves = self.tables["curves"]
        self.assertEqual(len(curves), 15)
        self.assertEqual(sum(int(r["n_points_actual"]) for r in curves), 15382)
        self.assertEqual(sum(int(r["steps_actual"]) for r in curves), 15367)
        self.assertEqual(sum(int(r["old_prefix_violating_samples"]) for r in curves), 7551)
        self.assertEqual(sum(int(r["new_prefix_violating_samples"]) for r in curves), 254)
        offs = [r for r in curves if r["curve"].startswith("offset/")]
        self.assertEqual(len(offs), 10)
        self.assertLess(sum(int(r["n_points_actual"]) for r in offs), 2250)
        pf = self.tables["prefix_fall_violations"]
        self.assertEqual(len(pf), 7805)
        self.assertEqual(sum(1 for r in pf if r["base_table"] == "H_old"), 7551)
        self.assertEqual(sum(1 for r in pf if r["base_table"] == "I_new"), 254)
        self.assertTrue(all("nonzero_start" in r and "nonzero_end" in r
                            and "support_active_vertices" in r for r in pf))
        iface = self.tables["interfaces"]
        self.assertEqual(len(iface), 1128)
        self.assertEqual(sum(1 for r in iface if r["scope"] == "I_cells"), 87 * 6)
        self.assertEqual(sum(1 for r in iface if r["scope"] == "original_support_cells"), 101 * 6)
        self.assertTrue(all(int(r["points"]) == 81 for r in iface))

    def test_identity_audit_table(self):
        rows = {r["key"]: r["value"] for r in self.tables["identity_audit"]}
        for key in ("H_sha256_matches_RAW02H_ID",
                    "I_reconstructed_sha256_matches_RAW02I_derived",
                    "constants_match_ID_and_result",
                    "H_coordinate_exceptions_match",
                    "H_strict_paper_exceptions_match",
                    "I_prior_extra_q_fail_65",
                    "I_candidate_gpu_not_measured",
                    "I_faces_192_shared_102_exterior_gap0"):
            self.assertEqual(rows[key], True)
        self.assertEqual(rows["I_frozen_diagonal_count"], 5)
        self.assertEqual(rows["I_changed_non_diagonal_count"], 34)

    def test_default_csv_dictreader_reads_all_exported_tables(self):
        self.assertEqual(csv.field_size_limit(), 131072)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "csv"
            counts = tables.write_csvs(out, tables=self.tables)
            self.assertEqual(csv.field_size_limit(), 131072)
            expected = {f"RAW02J-{k}.csv": len(v) for k, v in self.tables.items()}
            validation = tables.validate_csv_dir(out)
            self.assertEqual(
                {k: v["rows"] for k, v in validation.items()}, expected)
            self.assertEqual(counts, {k: len(v) for k, v in self.tables.items()})
            for path in sorted(out.glob("*.csv")):
                with path.open(encoding="utf8", newline="") as fp:
                    reader = csv.DictReader(fp)
                    self.assertTrue(reader.fieldnames)
                    for row in reader:
                        self.assertNotIn(None, row)
                        for value in row.values():
                            self.assertIsInstance(value, str)
                            self.assertLess(len(value), 131072)
            with (out / "RAW02J-support_vertices.csv").open(
                    encoding="utf8", newline="") as fp:
                sv_rows = list(csv.DictReader(fp))
            self.assertEqual(len(sv_rows), 26)
            self.assertNotIn("structural_witnesses", sv_rows[0])
            self.assertIn("structural_witness_count", sv_rows[0])
            self.assertIn("structural_witness_example", sv_rows[0])


if __name__ == "__main__":
    unittest.main()
