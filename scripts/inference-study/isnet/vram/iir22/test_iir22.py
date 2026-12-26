#!/usr/bin/env python3
"""Static synthetic tests for DIR-22 three-version fair comparison and unpack analysis."""
from __future__ import annotations

import copy
import importlib
import importlib.util
import json
from pathlib import Path
import re
import sys
import unittest

_HERE = Path(__file__).resolve().parent
_VRAM = _HERE.parent

try:
    from . import iir22  # noqa: E402
except ImportError:
    _spec = importlib.util.spec_from_file_location(
        "_iir22_local", _HERE / "iir22.py")
    if _spec is None or _spec.loader is None:
        raise RuntimeError("cannot load iir22")
    _module = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_module)
    iir22 = _module


def _load_iir21_test():
    full_name = "iir21.test_iir21"
    if full_name in sys.modules:
        return sys.modules[full_name]
    saved_path = list(sys.path)
    inserted = str(_VRAM) not in sys.path
    if inserted:
        sys.path.insert(0, str(_VRAM))
    try:
        return importlib.import_module(full_name)
    finally:
        sys.path[:] = saved_path


_IIR21_TEST = _load_iir21_test()
_INITIAL_SYS_PATH = list(sys.path)


def _stats_512():
    return {
        version: _IIR21_TEST._stats_with_breakdown(version, 512, 512)
        for version in iir22.VERSIONS
    }


class Iir22Tests(unittest.TestCase):
    def test_interface_json_matches_payload(self):
        payload = json.loads(
            (_HERE / "interface.json").read_text(encoding="utf-8"))
        self.assertEqual(payload, iir22.interface_list())
        self.assertEqual(payload["schema"], "iir22-interface-v1")
        self.assertEqual(payload["module"], "iir22")
        self.assertEqual(payload["reused_module"], "iir21")
        self.assertEqual(payload["versions"], ["18", "19", "20"])
        self.assertTrue(payload["no_fourth_version"])
        self.assertFalse(payload["fourth_version"])
        self.assertEqual(payload["tiers"], [
            {"width": 37, "height": 341, "strip_rows": 85},
            {"width": 512, "height": 512, "strip_rows": 85},
        ])
        self.assertEqual(payload["comparison_tier"], {
            "width": 512, "height": 512, "strip_rows": 85})
        self.assertEqual(payload["unpack_origin"], "research_host_only")
        self.assertFalse(payload["product_path_uses_iir_tile_unpack"])
        self.assertFalse(payload["new_host_instrumentation_required"])
        self.assertEqual(payload["product_path_iir_files"], [
            "engine/src/pipeline/blur.cpp",
            "engine/src/core/numeric.hpp",
            "engine/src/core/halation_psf.hpp",
        ])
        self.assertEqual(
            payload["product_path_unrelated_unpack_pack_files"], [
                "engine/host/local_grade.cpp",
                "engine/src/io/raw_decoder.hpp",
            ])
        self.assertEqual(payload["trusted_source_files"], [
            "engine/src/pipeline/blur.cpp",
            "engine/src/core/numeric.hpp",
            "engine/src/core/halation_psf.hpp",
            "engine/host/local_grade.cpp",
            "engine/src/io/raw_decoder.hpp",
        ])
        self.assertEqual(payload["symbol_search_scope"],
                         "named trusted product source files only")
        self.assertFalse(payload["symlinks_followed"])
        self.assertFalse(payload["read_errors_ignored"])
        self.assertEqual(payload["trusted_read_checks"], [
            "symlink path components rejected",
            "junction path components rejected when platform is_junction is available",
            "resolved paths must remain within the trusted base",
        ])
        self.assertIn("MiB", payload["rate_unit"])
        self.assertIn("MB", payload["rate_unit"])
        self.assertEqual(payload["mib_bytes"], 1048576)
        self.assertEqual(payload["mb_bytes"], 1000000)
        self.assertIn("forbidden", payload["iir18_copies_policy"])
        self.assertIn("copies_model=4", payload["iir18_copies_policy"])
        self.assertEqual(payload["fairness_fields"],
                         list(iir22.FAIRNESS_FIELDS))
        self.assertEqual(payload["unpack_decomposition_fields"],
                         list(iir22.UNPACK_DECOMPOSITION_FIELDS))
        self.assertIn("unpack_bytes_mib",
                      payload["unpack_decomposition_fields"])
        self.assertIn("unpack_ms_per_mib",
                      payload["unpack_decomposition_fields"])
        self.assertIn("unpack_calls_per_mib",
                      payload["unpack_decomposition_fields"])
        self.assertEqual(payload["sync_transfer_total_cost_fields"],
                         list(iir22.SYNC_TRANSFER_TOTAL_COST_FIELDS))
        self.assertIn("fair_compare_512(stats_by_version)",
                      payload["api"])
        self.assertIn("unpack_analysis(stats_by_version)",
                      payload["api"])
        self.assertIn("source_evidence()", payload["api"])
        self.assertIn("named reviewed", payload["unpack_conclusion"])
        self.assertTrue(payload["hard_protections_preserved"])
        self.assertTrue(payload["qualification_37x341_preserved"])
        self.assertEqual(payload["streaming_4mib_versions"], ["19", "20"])
        self.assertTrue(payload["fp32_seam_tail_byte_equality"])
        self.assertTrue(payload["normal_counterexamples_separate"])
        self.assertTrue(payload["disconnected_negative_controls_separate"])
        self.assertTrue(payload["sync_transfer_total_cost_included"])
        self.assertIn("experiment_gate.py", payload["coordinator_gate"])
        self.assertTrue(payload["static_synthetic_only"])
        self.assertFalse(payload["dynamic_execution"])
        self.assertFalse(payload["network"])
        self.assertFalse(payload["device"])

    def test_model_and_no_fourth_version(self):
        model = iir22.model_512()
        self.assertEqual(model["schema"], "iir22-model-512-v1")
        self.assertEqual(model["versions"], ["18", "19", "20"])
        self.assertTrue(model["no_fourth_version"])
        self.assertFalse(model["fourth_version"])
        self.assertTrue(model["same_condition"])
        self.assertEqual(model["tier"], {
            "width": 512, "height": 512, "strip_rows": 85})
        self.assertEqual(set(model["iir21_model"]["versions"]),
                         {"18", "19", "20"})
        self.assertEqual(model["unpack_origin"], "research_host_only")
        self.assertFalse(model["product_path_uses_iir_tile_unpack"])
        self.assertFalse(model["new_host_instrumentation_required"])
        for bad in ("21", "22", 21, 22, "iir21", "vulkan22", 4):
            with self.assertRaises(ValueError):
                iir22.instrument(bad, "source")
        with self.assertRaises(ValueError):
            iir22.validate_breakdown("21", {})
        stats = _stats_512()
        missing = copy.deepcopy(stats)
        missing.pop("20")
        with self.assertRaises(ValueError):
            iir22.fair_compare_512(missing)
        extra = copy.deepcopy(stats)
        extra["21"] = copy.deepcopy(stats["20"])
        with self.assertRaises(ValueError):
            iir22.fair_compare_512(extra)

    def test_source_evidence_research_host_vs_product(self):
        evidence = iir22.source_evidence()
        self.assertEqual(evidence["schema"], "iir22-source-evidence-v1")
        self.assertEqual(set(evidence["research_hosts"]),
                         {"18", "19", "20"})
        r18 = evidence["research_hosts"]["18"]
        self.assertTrue(r18["has_full_frame_host_unpack"])
        self.assertFalse(r18["has_tile_staging_host_unpack"])
        self.assertIn("full-frame", r18["unpack_note"])
        self.assertIn("three sequential memcpys", r18["unpack_note"])
        self.assertIn("readback is one full-frame memcpy",
                      r18["unpack_note"])
        for version in ("19", "20"):
            record = evidence["research_hosts"][version]
            self.assertTrue(record["has_tile_staging_host_unpack"])
            self.assertFalse(record["has_full_frame_host_unpack"])
            self.assertIn("unpack_horizontal", record["tokens"])
            self.assertIn("unpack_vertical", record["tokens"])
        self.assertEqual(set(evidence["product_iir_files"]), set(
            iir22.PRODUCT_PATH_IIR_FILES))
        for rel, record in evidence["product_iir_files"].items():
            self.assertTrue(record["exists"])
            self.assertTrue(record["has_iir"])
            self.assertFalse(record["tile_staging_pack_unpack"])
        search = evidence["symbol_search"]
        self.assertEqual(search["scope"],
                         "named trusted product source files only")
        self.assertEqual(search["files"], list(iir22.TRUSTED_PRODUCT_FILES))
        self.assertEqual(search["symbols"], list(iir22.PRODUCT_SCAN_TOKENS))
        self.assertEqual(search["matches"], [])
        self.assertFalse(search["broad_scan"])
        self.assertFalse(search["symlinks_followed"])
        self.assertFalse(search["read_errors_ignored"])
        self.assertEqual(
            set(evidence["unrelated_product_unpack_pack"]), {
                "engine/host/local_grade.cpp",
                "engine/src/io/raw_decoder.hpp",
            })
        for rel, record in evidence["unrelated_product_unpack_pack"].items():
            self.assertEqual(record["classification"],
                             "unrelated_product_path_unpack_pack")
            self.assertFalse(record["iir_tile_staging"])
            self.assertIn("unpack_ms", record["tokens"])
        self.assertEqual(evidence["unpack_origin"], "research_host_only")
        self.assertFalse(evidence["product_path_uses_iir_tile_unpack"])
        self.assertFalse(evidence["new_host_instrumentation_required"])
        self.assertIn("named reviewed", evidence["conclusion"])
        self.assertIn("scoped to those files and symbols",
                      evidence["conclusion"])
        for forbidden in ("first-" + "touch", "page " + "fault",
                          "bottle" + "neck"):
            self.assertNotIn(forbidden, evidence["conclusion"])
            for record in evidence["research_hosts"].values():
                self.assertNotIn(forbidden, record["unpack_note"])

    def test_unpack_analysis_decomposition(self):
        stats = _stats_512()
        analysis = iir22.unpack_analysis(stats)
        self.assertEqual(analysis["schema"], "iir22-unpack-analysis-v1")
        self.assertEqual(set(analysis["versions"]), {"18", "19", "20"})
        self.assertEqual(analysis["unpack_origin"], "research_host_only")
        self.assertFalse(analysis["product_path_uses_iir_tile_unpack"])
        self.assertFalse(analysis["new_host_instrumentation_required"])
        self.assertEqual(analysis["source_evidence"]["unpack_origin"],
                         "research_host_only")
        p = 512 * 512 * 3 * 4
        v18 = analysis["versions"]["18"]
        v19 = analysis["versions"]["19"]
        v20 = analysis["versions"]["20"]
        self.assertEqual(v18["host_unpack_calls"], 1)
        self.assertEqual(v18["host_unpack_bytes"], p)
        self.assertEqual(v18["read_transfer_bytes"], p)
        self.assertEqual(v18["unpack_bytes_mib"], 3.0)
        self.assertEqual(v19["host_unpack_calls"], 100)
        self.assertEqual(v19["host_unpack_bytes"], 4 * p)
        self.assertEqual(v19["unpack_bytes_mib"], 12.0)
        self.assertEqual(v20["host_unpack_calls"], 20)
        self.assertEqual(v20["host_unpack_bytes"], 4 * p)
        self.assertEqual(v20["unpack_bytes_mib"], 12.0)
        self.assertEqual(v18["unpack_mode"],
                         "single_full_frame_readback_memcpy")
        self.assertAlmostEqual(v18["unpack_ms_per_mib"], 0.1 / 3.0)
        self.assertAlmostEqual(v19["unpack_ms_per_mib"], 0.1 / 12.0)
        self.assertAlmostEqual(v20["unpack_ms_per_mib"], 0.1 / 12.0)
        self.assertAlmostEqual(v18["unpack_calls_per_mib"], 1.0 / 3.0)
        self.assertAlmostEqual(v19["unpack_calls_per_mib"], 100.0 / 12.0)
        self.assertAlmostEqual(v20["unpack_calls_per_mib"], 20.0 / 12.0)
        for version in iir22.VERSIONS:
            record = analysis["versions"][version]
            self.assertGreater(record["host_unpack_ms"], 0)
            self.assertAlmostEqual(
                record["unpack_share_of_total_cost"],
                record["host_unpack_ms"] / record["total_cost_ms"])
            self.assertAlmostEqual(
                record["unpack_share_of_host_components"],
                record["host_unpack_ms"] / record["host_components_ms"])
            self.assertGreater(record["unpack_ms_per_mib"], 0)
            self.assertGreater(record["unpack_calls_per_mib"], 0)
            self.assertGreater(record["unpack_bytes_per_call"], 0)
            self.assertEqual(record["unpack_origin"],
                             "research_host_only")
            self.assertFalse(record["product_path_uses_iir_tile_unpack"])
        deltas = analysis["deltas"]
        self.assertEqual(set(deltas), {
            "20_vs_19", "20_vs_18", "19_vs_18"})
        self.assertEqual(deltas["20_vs_19"]["host_unpack_calls_delta"],
                         -80)
        self.assertEqual(deltas["20_vs_18"]["host_unpack_calls_delta"],
                         19)
        self.assertEqual(deltas["19_vs_18"]["host_unpack_calls_delta"],
                         99)
        self.assertEqual(deltas["20_vs_18"]["host_unpack_bytes_delta"],
                         3 * p)
        self.assertEqual(deltas["20_vs_19"]["host_unpack_bytes_delta"], 0)
        self.assertAlmostEqual(
            deltas["20_vs_19"]["unpack_ms_per_mib_delta"], 0.0)
        self.assertAlmostEqual(
            deltas["20_vs_18"]["unpack_ms_per_mib_delta"],
            0.1 / 12.0 - 0.1 / 3.0)
        self.assertAlmostEqual(
            deltas["19_vs_18"]["unpack_ms_per_mib_delta"],
            0.1 / 12.0 - 0.1 / 3.0)
        self.assertAlmostEqual(
            deltas["20_vs_19"]["unpack_calls_per_mib_delta"],
            -80.0 / 12.0)
        self.assertAlmostEqual(
            deltas["20_vs_18"]["unpack_calls_per_mib_delta"],
            20.0 / 12.0 - 1.0 / 3.0)
        self.assertAlmostEqual(
            deltas["19_vs_18"]["unpack_calls_per_mib_delta"], 8.0)
        for key in ("host_unpack_ms_delta",
                    "unpack_share_of_total_cost_delta",
                    "unpack_share_of_host_components_delta",
                    "unpack_ms_per_mib_delta",
                    "unpack_calls_per_mib_delta",
                    "read_transfer_bytes_delta",
                    "host_pack_ms_delta",
                    "total_cost_ms_delta"):
            self.assertIn(key, deltas["20_vs_19"])

    def test_fair_compare_512_sync_transfer_total_cost(self):
        stats = _stats_512()
        result = iir22.fair_compare_512(stats)
        self.assertEqual(result["schema"], "iir22-fair-512-v1")
        self.assertEqual(result["versions"], ["18", "19", "20"])
        self.assertTrue(result["no_fourth_version"])
        self.assertFalse(result["fourth_version"])
        self.assertTrue(result["same_condition"])
        self.assertTrue(result["fairness"]["same_condition"])
        self.assertTrue(result["fairness"]["all_equal"])
        for field in iir22.FAIRNESS_FIELDS:
            entry = result["fairness"]["fields"][field]
            self.assertTrue(entry["equal_across_versions"])
            self.assertTrue(entry["matches_expected"])
        self.assertEqual(result["comparison"]["schema"],
                         "iir21-compare-512-v1")
        self.assertEqual(result["unpack_origin"], "research_host_only")
        self.assertFalse(result["product_path_uses_iir_tile_unpack"])
        self.assertFalse(result["new_host_instrumentation_required"])
        p = 512 * 512 * 3 * 4
        sync = result["sync_transfer_total_cost"]
        self.assertEqual(set(sync), {"18", "19", "20"})
        self.assertEqual(sync["18"]["submissions"], 1)
        self.assertEqual(sync["18"]["fence_waits"], 1)
        self.assertEqual(sync["18"]["commands"], 100)
        self.assertEqual(sync["18"]["barriers"], 103)
        self.assertIsNone(sync["18"]["copies"])
        self.assertFalse(sync["18"]["copies_reported"])
        self.assertEqual(sync["18"]["copies_model"], 4)
        self.assertEqual(sync["18"]["write_transfer_bytes"], 96 + 2 * p)
        self.assertEqual(sync["18"]["read_transfer_bytes"], p)
        self.assertEqual(sync["18"]["total_transfer_bytes"], 96 + 3 * p)
        self.assertFalse(sync["18"]["stream_wall_available"])
        self.assertFalse(sync["18"]["external_full_frame_measured"])
        self.assertEqual(sync["19"]["submissions"], 100)
        self.assertEqual(sync["19"]["barriers"], 400)
        self.assertEqual(sync["19"]["copies"], 208)
        self.assertTrue(sync["19"]["copies_reported"])
        self.assertEqual(sync["19"]["copies_model"], 208)
        self.assertEqual(sync["19"]["write_transfer_bytes"], 96 + 5 * p)
        self.assertEqual(sync["19"]["read_transfer_bytes"], 4 * p)
        self.assertEqual(sync["20"]["submissions"], 14)
        self.assertEqual(sync["20"]["barriers"], 80)
        self.assertEqual(sync["20"]["copies"], 46)
        self.assertTrue(sync["20"]["copies_reported"])
        self.assertEqual(sync["20"]["copies_model"], 46)
        self.assertEqual(sync["20"]["host_unpack_ms"],
                         result["unpack"]["versions"]["20"]["host_unpack_ms"])
        for version in ("19", "20"):
            self.assertTrue(sync[version]["stream_wall_available"])
            self.assertTrue(sync[version]["external_full_frame_measured"])
            self.assertEqual(sync[version]["external_full_frame_bytes"],
                             3 * p)
        deltas = result["comparison"]["deltas"]
        self.assertIsNone(deltas["20_vs_18"]["stream_wall_ms_delta"])
        self.assertIsNone(deltas["20_vs_18"][
            "total_device_plus_external_peak_bytes_delta"])
        self.assertIsNone(deltas["19_vs_18"]["stream_wall_ms_delta"])
        self.assertIsNone(deltas["19_vs_18"][
            "total_device_plus_external_peak_bytes_delta"])
        self.assertIsNotNone(deltas["20_vs_19"]["stream_wall_ms_delta"])
        self.assertIsNotNone(deltas["20_vs_19"][
            "total_device_plus_external_peak_bytes_delta"])
        for version in iir22.VERSIONS:
            self.assertIn(version, result["comparison"]["measured"])
            for field in iir22.SYNC_TRANSFER_TOTAL_COST_FIELDS:
                self.assertIn(field, sync[version])

    def test_qualification_37x341_and_4mib_protections(self):
        checks = iir22.qualification_checks()
        self.assertEqual(checks["schema"], "iir22-qualification-v1")
        self.assertEqual(checks["versions"], ["18", "19", "20"])
        self.assertTrue(checks["no_fourth_version"])
        self.assertFalse(checks["fourth_version"])
        self.assertEqual(checks["tiers"], [
            {"width": 37, "height": 341, "strip_rows": 85},
            {"width": 512, "height": 512, "strip_rows": 85},
        ])
        self.assertEqual(checks["streaming_4mib_versions"], ["19", "20"])
        self.assertEqual(checks["budget_bytes"], 4 * 1024 * 1024)
        self.assertFalse(checks["dimension_expansion"])
        self.assertEqual(checks["unpack_origin"], "research_host_only")
        self.assertFalse(checks["product_path_uses_iir_tile_unpack"])
        self.assertFalse(checks["new_host_instrumentation_required"])
        for version in iir22.VERSIONS:
            plan = checks["primary_plans"][version]
            self.assertEqual((plan["tile_x"], plan["tile_y"]), (12, 85))
            self.assertEqual((plan["x_tiles"], plan["y_tiles"]), (4, 5))
            self.assertEqual(plan["x_seams"], [12, 24, 36])
            self.assertEqual(plan["y_seams"], [85, 170, 255, 340])
            self.assertEqual((plan["x_tail"], plan["y_tail"]), (1, 1))
            self.assertGreaterEqual(
                len(checks["hard_protection_tokens"][version]), 9)
            self.assertEqual(len(checks["fp32_shader_files"][version]), 2)
            with self.assertRaises(ValueError):
                iir22.iir21.READONLY_MODELS[version].tile_plan(64, 64, 85)
            with self.assertRaises(ValueError):
                iir22.iir21.READONLY_MODELS[version].tile_plan(
                    1024, 1024, 85)
        for version in ("19", "20"):
            alloc = iir22.iir21.READONLY_MODELS[version].allocations(
                512, 512, 85)
            self.assertTrue(alloc["fits_budget"])
            self.assertEqual(alloc["budget_bytes"], 4 * 1024 * 1024)
            self.assertEqual(alloc["allocation_count"], 6)

    def test_fp32_reference_and_disconnected_negative_controls(self):
        ref = iir22.reference_equivalence()
        self.assertEqual(ref["schema"], "iir22-reference-v1")
        self.assertEqual(ref["versions"], ["18", "19", "20"])
        self.assertTrue(ref["no_fourth_version"])
        self.assertTrue(ref["full_byte_equal_across_versions"])
        self.assertTrue(ref["packed_bytes_equal_across_versions"])
        self.assertTrue(ref["seam_tail_byte_equal_across_versions"])
        self.assertTrue(ref["seam_tail_both_sides_and_tail"])
        self.assertTrue(ref["seam_reset_checks"]["ok"])
        self.assertTrue(ref["negative_controls_disconnected"])
        self.assertEqual(ref["negative_control_modes"],
                         ["reset-x", "reset-y"])
        for mode in iir22.MODES:
            entry = ref["modes"][mode]
            self.assertTrue(entry["equal_across_versions"])
            self.assertTrue(entry["packed_byte_equal_across_versions"])
            self.assertTrue(entry["seam_tail_byte_equal_across_versions"])
            self.assertTrue(entry["seam_tail_both_sides"])
            self.assertTrue(entry["seam_tail_band_covered"])
            self.assertGreater(entry["seam_tail_word_count"], 0)
        exact = iir22.iir21.iir18.reference_mode("exact", 37, 341)
        reset_x = iir22.iir21.iir18.reference_mode("reset-x", 37, 341)
        reset_y = iir22.iir21.iir18.reference_mode("reset-y", 37, 341)
        self.assertNotEqual(exact, reset_x)
        self.assertNotEqual(exact, reset_y)
        self.assertNotEqual(reset_x, reset_y)
        for mode_name in ("reset-x", "reset-y"):
            for seam_item in ref["seam_reset_checks"]["checks"][mode_name]:
                self.assertGreater(seam_item["diff_word_count"], 0)

    def test_normal_counterexamples(self):
        stats = _stats_512()
        for field, bad_value in (
                ("flags", 7), ("active_mask", 3), ("fused_fma", False),
                ("mode", "reset-x"), ("width", 64), ("height", 64),
                ("output_bytes", 1)):
            bad = copy.deepcopy(stats)
            bad["19"][field] = bad_value
            self.assertNotEqual(
                json.dumps(bad, sort_keys=True),
                json.dumps(stats, sort_keys=True))
            with self.assertRaises(ValueError):
                iir22.fair_compare_512(bad)
        for version in iir22.VERSIONS:
            bad = copy.deepcopy(stats)
            bad[version]["width"] = 64
            with self.assertRaises(ValueError):
                iir22.unpack_analysis(bad)
            bad_mode = copy.deepcopy(stats)
            bad_mode[version]["mode"] = "reset-x"
            with self.assertRaises(ValueError):
                iir22.unpack_analysis(bad_mode)
            bad_breakdown = copy.deepcopy(stats)
            bad_breakdown[version]["dir21_breakdown"][
                "host_unpack_bytes"] = 1
            with self.assertRaises(ValueError):
                iir22.fair_compare_512(bad_breakdown)
            with self.assertRaises(ValueError):
                iir22.unpack_analysis(bad_breakdown)
        forged = copy.deepcopy(stats)
        forged["18"]["copies"] = 4
        with self.assertRaises(ValueError):
            iir22.fair_compare_512(forged)
        forged_none = copy.deepcopy(stats)
        forged_none["18"]["copies"] = None
        with self.assertRaises(ValueError):
            iir22.fair_compare_512(forged_none)
        missing_copies = copy.deepcopy(stats)
        missing_copies["19"].pop("copies")
        with self.assertRaises(ValueError):
            iir22.fair_compare_512(missing_copies)
        wrong_copies = copy.deepcopy(stats)
        wrong_copies["20"]["copies"] = 45
        with self.assertRaises(ValueError):
            iir22.fair_compare_512(wrong_copies)
        self.assertFalse(iir22.iir21.packed_bytes_equal(
            [0.0], [-0.0], "18"))
        exact = iir22.iir21.iir18.reference_mode("exact", 37, 341)
        reset_x = iir22.iir21.iir18.reference_mode("reset-x", 37, 341)
        reset_y = iir22.iir21.iir18.reference_mode("reset-y", 37, 341)
        missing = copy.deepcopy(reset_x)
        for y in range(341):
            for x in (11, 12):
                base = (y * 37 + x) * 3
                missing[base:base + 3] = exact[base:base + 3]
        self.assertFalse(iir22.iir21.reference_seam_checks(
            exact, missing, reset_y, 37, 341)["ok"])

    def test_instrument_delegates_without_new_host_anchors(self):
        self.assertFalse(iir22.NEW_HOST_INSTRUMENTATION_REQUIRED)
        for version in iir22.VERSIONS:
            source = iir22.iir21.HOST_PATHS[version].read_text(
                encoding="utf-8")
            out = iir22.instrument(version, source)
            self.assertEqual(out, iir22.iir21.instrument(version, source))
            self.assertEqual(out.count("dir21_breakdown"), 1)
            for anchor in iir22.iir21.ORIGINAL_INSTRUMENT_ANCHORS[version]:
                self.assertEqual(out.count(anchor), 1)
        with self.assertRaises(ValueError):
            iir22.instrument("21", "source")
        with self.assertRaises(ValueError):
            iir22.instrument("22", "source")

    def test_missing_evidence_and_untrusted_source_rejected(self):
        with self.assertRaises(ValueError):
            iir22._trusted_read(
                iir22._REPO, "README.md", set(iir22.TRUSTED_PRODUCT_FILES))
        with self.assertRaises(ValueError):
            iir22._trusted_read(
                iir22._REPO, "../README.md", {"../README.md"})
        with self.assertRaises(ValueError):
            iir22._trusted_read(
                iir22._REPO, "engine/src/pipeline/missing_iir_file.cpp",
                {"engine/src/pipeline/missing_iir_file.cpp"})
        with self.assertRaises(ValueError):
            iir22._trusted_read(
                iir22._VRAM, "iir18/iir18_vulkan.cpp",
                {"iir19/iir19_vulkan.cpp"})
        old_research = iir22.RESEARCH_HOST_EVIDENCE["18"]["tokens"]
        old_product_tokens = iir22.PRODUCT_PATH_UNRELATED_UNPACK_FILES[
            "engine/host/local_grade.cpp"]
        old_product_files = iir22.PRODUCT_PATH_IIR_FILES
        try:
            iir22.RESEARCH_HOST_EVIDENCE["18"]["tokens"] = (
                old_research + ("missing_evidence_token",))
            iir22._SOURCE_EVIDENCE_CACHE = None
            with self.assertRaises(ValueError):
                iir22.source_evidence()
            iir22.RESEARCH_HOST_EVIDENCE["18"]["tokens"] = old_research
            iir22.PRODUCT_PATH_UNRELATED_UNPACK_FILES[
                "engine/host/local_grade.cpp"] = (
                    old_product_tokens + ("missing_evidence_token",))
            iir22._SOURCE_EVIDENCE_CACHE = None
            with self.assertRaises(ValueError):
                iir22.source_evidence()
            iir22.PRODUCT_PATH_UNRELATED_UNPACK_FILES[
                "engine/host/local_grade.cpp"] = old_product_tokens
            iir22.PRODUCT_PATH_IIR_FILES = (
                "engine/host/local_grade.cpp",)
            iir22._SOURCE_EVIDENCE_CACHE = None
            with self.assertRaises(ValueError):
                iir22.source_evidence()
        finally:
            iir22.RESEARCH_HOST_EVIDENCE["18"]["tokens"] = old_research
            iir22.PRODUCT_PATH_UNRELATED_UNPACK_FILES[
                "engine/host/local_grade.cpp"] = old_product_tokens
            iir22.PRODUCT_PATH_IIR_FILES = old_product_files
            iir22._SOURCE_EVIDENCE_CACHE = None

    def test_package_imports_no_sys_path_pollution_and_hygiene(self):
        self.assertEqual(sys.path, _INITIAL_SYS_PATH)
        self.assertEqual(iir22.iir21.__name__, "iir21.iir21")
        self.assertEqual(_IIR21_TEST.__name__, "iir21.test_iir21")
        for version in iir22.VERSIONS:
            self.assertEqual(
                iir22.iir21.READONLY_MODELS[version].__name__,
                "iir%s.iir%s" % (version, version))
        abs_re = re.compile(
            r"(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+\\|"
            r"(?<![A-Za-z0-9_.:-])/(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+)")
        for path in (
                _HERE / "iir22.py", _HERE / "test_iir22.py",
                _HERE / "interface.json", _HERE / "README.md"):
            text = path.read_text(encoding="utf-8")
            body = "\n".join(
                line for line in text.splitlines()
                if not line.startswith("#!"))
            self.assertIsNone(abs_re.search(body), path.name)
            for token in ("input" + "_file", "output" + "_file",
                          "device" + "_name"):
                self.assertNotIn(token, text, path.name)


if __name__ == "__main__":
    unittest.main()
