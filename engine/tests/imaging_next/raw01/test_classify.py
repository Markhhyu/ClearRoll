"""Synthetic, in-memory self-tests for the RAW-01 declaration comparator."""

import copy
import unittest
from unittest.mock import patch

import classify as classifier
from classify import (
    FALLBACKS,
    FIELDS,
    FRAME_FIELDS,
    HALF_SIZE_SURFACES,
    INPUT_REASONS,
    LIBRAW_ALGORITHMS,
    RAW_MODES,
    REASON_CODES,
    SURFACES,
    classify,
)


def record():
    return {
        "pv": 2,
        "kernel": "rcd",
        "fallback": "none",
        "frame": {
            "sample": "syn-001",
            "session": "sess-1",
            "generation": 7,
            "sequence": 3,
            "build": "build-syn-1",
            "resources": "res-v3",
            "extent": "full",
        },
        "surface": "preview_full_quality",
        "raw_mode": "compatible16",
        "half_size": False,
        "src_width": 7008,
        "src_height": 4672,
        "cancelled": False,
        "cache_revision": "cache-rev-1",
        "output_pixel_class": "pix-class-a",
    }


def half_record():
    value = record()
    value.update(kernel="2x2", surface="preview_half_fast", half_size=True)
    value["frame"]["extent"] = "half"
    return value


def cpu_record(fallback="gpu_disabled", kernel="libraw:ahd"):
    value = record()
    value.update(fallback=fallback, kernel=kernel)
    return value


def cpu_half_record(fallback="gpu_disabled", surface="preview_half_fast"):
    value = record()
    value.update(
        kernel="libraw:half_size",
        fallback=fallback,
        half_size=True,
        surface=surface,
    )
    value["frame"]["extent"] = "half"
    return value


def pv1_record():
    value = record()
    value.update(pv=1, kernel="malvar")
    return value


def small_dim_record():
    value = record()
    value.update(kernel="malvar", src_width=8, src_height=9)
    return value


class _StrictDict(dict):
    def get(self, *args, **kwargs):
        raise AssertionError("subclass get called")

    def __contains__(self, key):
        raise AssertionError("subclass contains called")

    def __iter__(self):
        raise AssertionError("subclass iter called")

    def keys(self):
        raise AssertionError("subclass keys called")


def _strict_dict(payload):
    result = _StrictDict()
    for key, value in payload.items():
        dict.__setitem__(result, key, value)
    return result


class ClassifyTests(unittest.TestCase):
    def assert_result(self, result, status, reasons):
        self.assertEqual(set(result), {"status", "reasons"})
        self.assertEqual(result["status"], status)
        self.assertIsInstance(result["reasons"], tuple)
        self.assertEqual(result["reasons"], tuple(sorted(reasons)))
        self.assertEqual(result["reasons"], tuple(sorted(set(result["reasons"]))))
        self.assertTrue(set(result["reasons"]) <= set(REASON_CODES))

    def assert_pass(self, expected, observed):
        self.assert_result(classify(expected, observed), "pass", ())

    def test_reason_code_set_is_finite_and_complete(self):
        self.assertEqual(len(REASON_CODES), len(set(REASON_CODES)))
        for code in INPUT_REASONS:
            self.assertIn(code, REASON_CODES)
        for field in FIELDS:
            for suffix in ("expected_unknown", "observed_unknown", "mismatch"):
                self.assertIn(f"{field}_{suffix}", REASON_CODES)

    def test_pass_valid_branches(self):
        fixtures = (
            record,
            pv1_record,
            half_record,
            small_dim_record,
            lambda: cpu_record("gpu_disabled", "libraw:ahd"),
            lambda: cpu_record("pixel_changing_config", "libraw:dcb"),
            lambda: cpu_record("gpu_unavailable", "libraw:amaze"),
            lambda: cpu_record("gpu_error", "libraw:vng"),
            lambda: cpu_half_record("gpu_disabled", "preview_half_fast"),
            lambda: cpu_half_record("pixel_changing_config", "preview_fit_first"),
        )
        for fixture in fixtures:
            with self.subTest(fixture=fixture):
                self.assert_pass(fixture(), fixture())

    def test_libraw_algorithms_and_cpu_half(self):
        for algorithm in LIBRAW_ALGORITHMS:
            if algorithm == "half_size":
                for fallback in FALLBACKS[1:]:
                    for surface in HALF_SIZE_SURFACES:
                        with self.subTest(algorithm=algorithm, fallback=fallback,
                                          surface=surface):
                            value = cpu_half_record(fallback, surface)
                            self.assert_pass(value, copy.deepcopy(value))
            else:
                for fallback in FALLBACKS[1:]:
                    with self.subTest(algorithm=algorithm, fallback=fallback):
                        value = cpu_record(fallback, f"libraw:{algorithm}")
                        self.assert_pass(value, copy.deepcopy(value))

        bad_names = (
            "libraw:",
            "libraw:unknown",
            "libraw:..",
            "libraw:.",
            "libraw:...",
            "libraw:AHD",
            "libraw:123",
            "libraw:half",
            "libraw:half-size",
            "libraw:half_size2",
            "libraw:bogus",
            "libraw:not_real",
            "libraw:ahd\x7f",
            "libraw:ahd\x80",
            "libraw:ahd\n",
            "libraw:ahd/x",
            "libraw: ahd",
            "libraw:ahd ",
        )
        for bad in bad_names:
            with self.subTest(bad=bad, side="observed"):
                observed = record()
                observed["kernel"] = bad
                self.assert_result(
                    classify(record(), observed),
                    "unknown",
                    ("kernel_observed_unknown",),
                )
            with self.subTest(bad=bad, side="expected"):
                expected = record()
                expected["kernel"] = bad
                self.assert_result(
                    classify(expected, record()),
                    "unknown",
                    ("kernel_expected_unknown",),
                )

    def test_all_surfaces_and_raw_modes_self_pass(self):
        for surface in SURFACES:
            value = half_record() if surface == "preview_half_fast" else record()
            value["surface"] = surface
            with self.subTest(surface=surface):
                self.assert_pass(value, copy.deepcopy(value))
        for surface in HALF_SIZE_SURFACES:
            value = half_record()
            value["surface"] = surface
            self.assert_pass(value, copy.deepcopy(value))
        for surface in SURFACES:
            value = record()
            value["surface"] = surface
            if surface == "preview_half_fast":
                continue
            self.assert_pass(value, copy.deepcopy(value))
        for raw_mode in RAW_MODES:
            value = record()
            value["raw_mode"] = raw_mode
            self.assert_pass(value, copy.deepcopy(value))

    def test_surface_half_consistency(self):
        bad_half_surfaces = (
            "preview_full_quality",
            "preview_1to1",
            "proof",
            "tiff16",
            "export_base",
            "export_film",
        )
        for surface in bad_half_surfaces:
            with self.subTest(surface=surface):
                wrong = half_record()
                wrong["surface"] = surface
                self.assert_result(
                    classify(wrong, copy.deepcopy(wrong)),
                    "unknown",
                    ("expected_inconsistent", "observed_inconsistent"),
                )
                self.assert_result(
                    classify(half_record(), wrong),
                    "fail",
                    ("observed_inconsistent", "surface_mismatch"),
                )
                self.assert_result(
                    classify(wrong, half_record()),
                    "fail",
                    ("expected_inconsistent", "surface_mismatch"),
                )

        wrong_full = record()
        wrong_full["surface"] = "preview_half_fast"
        self.assert_result(
            classify(wrong_full, copy.deepcopy(wrong_full)),
            "unknown",
            ("expected_inconsistent", "observed_inconsistent"),
        )
        self.assert_result(
            classify(record(), wrong_full),
            "fail",
            ("observed_inconsistent", "surface_mismatch"),
        )
        self.assert_result(
            classify(wrong_full, record()),
            "fail",
            ("expected_inconsistent", "surface_mismatch"),
        )

        cpu_wrong = cpu_half_record()
        cpu_wrong["surface"] = "preview_full_quality"
        self.assert_result(
            classify(cpu_wrong, copy.deepcopy(cpu_wrong)),
            "unknown",
            ("expected_inconsistent", "observed_inconsistent"),
        )

        for surface in HALF_SIZE_SURFACES:
            value = half_record()
            value["surface"] = surface
            self.assert_pass(value, copy.deepcopy(value))
            full = record()
            if surface == "preview_fit_first":
                full["surface"] = surface
                self.assert_pass(full, copy.deepcopy(full))

    def test_surface_geometry_without_half_size(self):
        value = record()
        value["half_size"] = None
        value["frame"]["extent"] = "half"
        value["surface"] = "tiff16"
        observed_result = classify(record(), value)
        self.assertEqual(observed_result["status"], "fail")
        self.assertIn("observed_inconsistent", observed_result["reasons"])
        self.assertIn("half_size_observed_unknown", observed_result["reasons"])
        expected_result = classify(copy.deepcopy(value), record())
        self.assertEqual(expected_result["status"], "fail")
        self.assertIn("expected_inconsistent", expected_result["reasons"])
        self.assertIn("half_size_expected_unknown", expected_result["reasons"])
        self_result = classify(value, copy.deepcopy(value))
        self.assertEqual(self_result["status"], "unknown")
        for code in (
            "expected_inconsistent",
            "observed_inconsistent",
            "half_size_expected_unknown",
            "half_size_observed_unknown",
        ):
            self.assertIn(code, self_result["reasons"])

        full_surfaces = (
            "preview_full_quality",
            "preview_1to1",
            "proof",
            "tiff16",
            "export_base",
            "export_film",
        )
        for surface in full_surfaces:
            with self.subTest(extent="half", surface=surface):
                value = record()
                del value["half_size"]
                value["frame"]["extent"] = "half"
                value["surface"] = surface
                result = classify(record(), value)
                self.assertEqual(result["status"], "fail")
                self.assertIn("observed_inconsistent", result["reasons"])
                self.assertIn("half_size_observed_unknown", result["reasons"])

        value = record()
        del value["half_size"]
        value["frame"]["extent"] = "full"
        value["surface"] = "preview_half_fast"
        result = classify(record(), value)
        self.assertEqual(result["status"], "fail")
        self.assertIn("observed_inconsistent", result["reasons"])
        self.assertIn("half_size_observed_unknown", result["reasons"])
        result = classify(copy.deepcopy(value), record())
        self.assertEqual(result["status"], "fail")
        self.assertIn("expected_inconsistent", result["reasons"])
        self.assertIn("half_size_expected_unknown", result["reasons"])

        kernel_cases = (
            ("2x2", "none", "tiff16"),
            ("libraw:half_size", "gpu_disabled", "proof"),
            ("rcd", "none", "preview_half_fast"),
            ("libraw:ahd", "gpu_disabled", "preview_half_fast"),
        )
        for kernel, fallback, surface in kernel_cases:
            with self.subTest(kernel=kernel, surface=surface):
                value = record()
                value["kernel"] = kernel
                value["fallback"] = fallback
                value["surface"] = surface
                del value["half_size"]
                del value["frame"]["extent"]
                result = classify(record(), value)
                self.assertEqual(result["status"], "fail")
                self.assertIn("observed_inconsistent", result["reasons"])
                self.assertIn("half_size_observed_unknown", result["reasons"])
                own = classify(value, copy.deepcopy(value))
                self.assertEqual(own["status"], "unknown")
                self.assertIn("expected_inconsistent", own["reasons"])
                self.assertIn("observed_inconsistent", own["reasons"])

        fit = half_record()
        del fit["half_size"]
        fit["surface"] = "preview_fit_first"
        own = classify(fit, copy.deepcopy(fit))
        self.assertEqual(own["status"], "unknown")
        self.assertIn("half_size_expected_unknown", own["reasons"])
        self.assertIn("half_size_observed_unknown", own["reasons"])
        self.assertNotIn("expected_inconsistent", own["reasons"])
        self.assertNotIn("observed_inconsistent", own["reasons"])

    def test_input_invalid_and_unsupported_field(self):
        self.assert_result(classify([], {}), "unknown", ("expected_invalid",))
        self.assert_result(classify([], []), "unknown",
                           ("expected_invalid", "observed_invalid"))
        self.assert_result(classify(record(), []), "unknown", ("observed_invalid",))
        self.assert_result(classify(None, record()), "unknown", ("expected_invalid",))
        self.assert_result(classify("x", None), "unknown",
                           ("expected_invalid", "observed_invalid"))

        expected = record()
        expected["extra_private_field"] = "secret-synthetic-value"
        result = classify(expected, record())
        self.assert_result(result, "unknown", ("expected_unsupported_field",))
        self.assertNotIn("secret-synthetic-value", repr(result))

        observed = record()
        observed["documented_extra"] = {"ignored": True}
        self.assert_pass(record(), observed)

        observed = record()
        observed["raw_mode"] = "headroom"
        self.assert_result(
            classify(expected, observed),
            "fail",
            ("expected_unsupported_field", "raw_mode_mismatch"),
        )

        observed = record()
        observed["pv"] = 1
        observed["kernel"] = "malvar"
        self.assert_result(
            classify(expected, observed),
            "fail",
            ("expected_unsupported_field", "kernel_mismatch", "pv_mismatch"),
        )

    def test_single_top_level_field_mutations(self):
        mutations = (
            ("pv", 1, False),
            ("kernel", "malvar", False),
            ("fallback", "gpu_disabled", False),
            ("surface", "preview_1to1", True),
            ("raw_mode", "headroom", True),
            ("half_size", True, False),
            ("src_width", 4000, True),
            ("src_height", 3000, True),
            ("cancelled", True, False),
            ("cache_revision", "cache-rev-2", True),
            ("output_pixel_class", "pix-class-b", True),
        )
        for field, value, stays_consistent in mutations:
            with self.subTest(field=field, side="observed"):
                observed = record()
                observed[field] = value
                result = classify(record(), observed)
                expected_reasons = [f"{field}_mismatch"]
                if not stays_consistent:
                    expected_reasons.append("observed_inconsistent")
                self.assert_result(result, "fail", expected_reasons)
            with self.subTest(field=field, side="expected"):
                expected = record()
                expected[field] = value
                result = classify(expected, record())
                expected_reasons = [f"{field}_mismatch"]
                if not stays_consistent:
                    expected_reasons.append("expected_inconsistent")
                self.assert_result(result, "fail", expected_reasons)

    def test_single_frame_subfield_mutations(self):
        changes = {
            "sample": "syn-002",
            "session": "sess-2",
            "generation": 8,
            "sequence": 4,
            "build": "build-2",
            "resources": "res-v4",
            "extent": "half",
        }
        self.assertEqual(set(changes), set(FRAME_FIELDS))
        for key, value in changes.items():
            extra = "observed_inconsistent" if key == "extent" else None
            with self.subTest(key=key, side="observed"):
                observed = record()
                observed["frame"][key] = value
                reasons = ["frame_mismatch"] + ([extra] if extra else [])
                self.assert_result(classify(record(), observed), "fail", reasons)
            with self.subTest(key=key, side="expected"):
                expected = record()
                expected["frame"][key] = value
                expected_extra = (
                    "expected_inconsistent" if key == "extent" else None
                )
                reasons = ["frame_mismatch"] + (
                    [expected_extra] if expected_extra else []
                )
                self.assert_result(classify(expected, record()), "fail", reasons)

    def test_frame_missing_subkey_still_detects_mismatch(self):
        observed = record()
        del observed["frame"]["resources"]
        observed["frame"]["generation"] = 8
        self.assert_result(
            classify(record(), observed),
            "fail",
            ("frame_mismatch", "frame_observed_unknown"),
        )

        observed = record()
        del observed["frame"]["generation"]
        observed["frame"]["sample"] = "syn-002"
        self.assert_result(
            classify(record(), observed),
            "fail",
            ("frame_mismatch", "frame_observed_unknown"),
        )

        expected = record()
        del expected["frame"]["session"]
        expected["frame"]["generation"] = 8
        self.assert_result(
            classify(expected, record()),
            "fail",
            ("frame_expected_unknown", "frame_mismatch"),
        )

        expected = record()
        expected["frame"]["extra"] = "synthetic-extra"
        expected["frame"]["sequence"] = 4
        self.assert_result(
            classify(expected, record()),
            "fail",
            ("frame_expected_unknown", "frame_mismatch"),
        )

    def test_missing_fields_never_pass(self):
        for field in FIELDS:
            with self.subTest(field=field, side="observed"):
                observed = record()
                del observed[field]
                self.assert_result(
                    classify(record(), observed),
                    "unknown",
                    (f"{field}_observed_unknown",),
                )
            with self.subTest(field=field, side="expected"):
                expected = record()
                del expected[field]
                self.assert_result(
                    classify(expected, record()),
                    "unknown",
                    (f"{field}_expected_unknown",),
                )
            with self.subTest(field=field, value="None"):
                observed = record()
                observed[field] = None
                self.assert_result(
                    classify(record(), observed),
                    "unknown",
                    (f"{field}_observed_unknown",),
                )
                expected = record()
                expected[field] = None
                self.assert_result(
                    classify(expected, record()),
                    "unknown",
                    (f"{field}_expected_unknown",),
                )

    def test_missing_frame_subfields_never_pass(self):
        for key in FRAME_FIELDS:
            with self.subTest(key=key, side="observed"):
                observed = record()
                del observed["frame"][key]
                self.assert_result(
                    classify(record(), observed), "unknown",
                    ("frame_observed_unknown",),
                )
            with self.subTest(key=key, side="expected"):
                expected = record()
                del expected["frame"][key]
                self.assert_result(
                    classify(expected, record()), "unknown",
                    ("frame_expected_unknown",),
                )
        for side in ("expected", "observed"):
            value = record()
            value["frame"]["extra"] = "synthetic-extra"
            if side == "observed":
                result = classify(record(), value)
                self.assert_result(result, "unknown", ("frame_observed_unknown",))
            else:
                result = classify(value, record())
                self.assert_result(result, "unknown", ("frame_expected_unknown",))

    def test_missing_does_not_mask_known_mismatch(self):
        observed = record()
        del observed["surface"]
        observed["raw_mode"] = "headroom"
        self.assert_result(
            classify(record(), observed),
            "fail",
            ("raw_mode_mismatch", "surface_observed_unknown"),
        )

        observed = record()
        del observed["pv"]
        observed["kernel"] = "malvar"
        self.assert_result(
            classify(record(), observed),
            "fail",
            ("kernel_mismatch", "pv_observed_unknown"),
        )

        expected = record()
        del expected["surface"]
        observed = record()
        observed["raw_mode"] = "headroom"
        self.assert_result(
            classify(expected, observed),
            "fail",
            ("raw_mode_mismatch", "surface_expected_unknown"),
        )

    def test_invalid_booleans_never_pass(self):
        for field in ("half_size", "cancelled"):
            for bad in (1, 0, "true", None, [], {}):
                with self.subTest(field=field, bad=bad, side="observed"):
                    observed = record()
                    observed[field] = bad
                    self.assert_result(
                        classify(record(), observed),
                        "unknown",
                        (f"{field}_observed_unknown",),
                    )
                with self.subTest(field=field, bad=bad, side="expected"):
                    expected = record()
                    expected[field] = bad
                    self.assert_result(
                        classify(expected, record()),
                        "unknown",
                        (f"{field}_expected_unknown",),
                    )

        for field in ("pv", "src_width", "src_height"):
            for bad in (True, False):
                with self.subTest(field=field, bad=bad, side="observed"):
                    observed = record()
                    observed[field] = bad
                    self.assert_result(
                        classify(record(), observed),
                        "unknown",
                        (f"{field}_observed_unknown",),
                    )
                with self.subTest(field=field, bad=bad, side="expected"):
                    expected = record()
                    expected[field] = bad
                    self.assert_result(
                        classify(expected, record()),
                        "unknown",
                        (f"{field}_expected_unknown",),
                    )

        for key in ("sequence", "generation"):
            for bad in (True, False, -1, 1.5):
                with self.subTest(key=key, bad=bad, side="observed"):
                    observed = record()
                    observed["frame"][key] = bad
                    self.assert_result(
                        classify(record(), observed),
                        "unknown",
                        ("frame_observed_unknown",),
                    )
                with self.subTest(key=key, bad=bad, side="expected"):
                    expected = record()
                    expected["frame"][key] = bad
                    self.assert_result(
                        classify(expected, record()),
                        "unknown",
                        ("frame_expected_unknown",),
                    )

    def test_unknown_versions_and_invalid_values_never_pass(self):
        cases = (
            ("pv", (3, 0, -1, "2", "unknown")),
            ("raw_mode", ("unknown", "expanded", "", None)),
            ("kernel", ("unknown", "libraw:", "libraw:unknown",
                        "libraw:ahd/x", "RCD", "rcd ")),
            ("fallback", ("unknown", "cpu", None)),
            ("surface", ("unknown", "preview", None)),
            ("cache_revision", ("unknown", "missing", "n/a", "bad id",
                                "bad/id", None, 1)),
            ("output_pixel_class", ("unknown", "pix class", "", None, True)),
            ("src_width", (0, -1, 9.0, None)),
            ("src_height", (0, -1, 9.0, None)),
        )
        for field, bad_values in cases:
            for bad in bad_values:
                with self.subTest(field=field, bad=bad, side="observed"):
                    observed = record()
                    observed[field] = bad
                    self.assert_result(
                        classify(record(), observed),
                        "unknown",
                        (f"{field}_observed_unknown",),
                    )
                with self.subTest(field=field, bad=bad, side="expected"):
                    expected = record()
                    expected[field] = bad
                    self.assert_result(
                        classify(expected, record()),
                        "unknown",
                        (f"{field}_expected_unknown",),
                    )

        for key in ("sample", "session", "build", "resources"):
            for bad in ("unknown", "missing", "", "bad/id", "bad id"):
                with self.subTest(key=key, bad=bad, side="observed"):
                    observed = record()
                    observed["frame"][key] = bad
                    self.assert_result(
                        classify(record(), observed),
                        "unknown",
                        ("frame_observed_unknown",),
                    )
                with self.subTest(key=key, bad=bad, side="expected"):
                    expected = record()
                    expected["frame"][key] = bad
                    self.assert_result(
                        classify(expected, record()),
                        "unknown",
                        ("frame_expected_unknown",),
                    )

        for bad in ("FULL", "full ", "quarter", None):
            observed = record()
            observed["frame"]["extent"] = bad
            self.assert_result(
                classify(record(), observed), "unknown",
                ("frame_observed_unknown",),
            )

        expected = record()
        observed = record()
        expected["pv"] = 3
        observed["pv"] = 3
        self.assert_result(
            classify(expected, observed),
            "unknown",
            ("pv_expected_unknown", "pv_observed_unknown"),
        )

    def test_control_characters_never_pass(self):
        controls = (
            "\x00",
            "\x1b",
            "\x7f",
            "\x80",
            "\x85",
            "\x9f",
            "a\x7fb",
            "a\x80b",
            "a\x9fb",
        )
        for field in ("cache_revision", "output_pixel_class"):
            for bad in controls:
                with self.subTest(field=field, bad=repr(bad), side="observed"):
                    observed = record()
                    observed[field] = bad
                    self.assert_result(
                        classify(record(), observed),
                        "unknown",
                        (f"{field}_observed_unknown",),
                    )
                with self.subTest(field=field, bad=repr(bad), side="expected"):
                    expected = record()
                    expected[field] = bad
                    self.assert_result(
                        classify(expected, record()),
                        "unknown",
                        (f"{field}_expected_unknown",),
                    )
        for key in ("sample", "session", "build", "resources"):
            for bad in controls:
                with self.subTest(key=key, bad=repr(bad), side="observed"):
                    observed = record()
                    observed["frame"][key] = bad
                    self.assert_result(
                        classify(record(), observed),
                        "unknown",
                        ("frame_observed_unknown",),
                    )
                with self.subTest(key=key, bad=repr(bad), side="expected"):
                    expected = record()
                    expected["frame"][key] = bad
                    self.assert_result(
                        classify(expected, record()),
                        "unknown",
                        ("frame_expected_unknown",),
                    )
        for bad in ("full\x7f", "full\x80", "full\x9f", "ha\x80lf"):
            observed = record()
            observed["frame"]["extent"] = bad
            self.assert_result(
                classify(record(), observed),
                "unknown",
                ("frame_observed_unknown",),
            )
        observed = record()
        observed["cache_revision"] = "secret\x7f"
        result = classify(record(), observed)
        self.assertNotIn("\x7f", repr(result))

    def test_internal_consistency(self):
        inconsistent = (
            lambda v: v.update(half_size=True, kernel="2x2",
                               surface="preview_half_fast"),
            lambda v: (v.update(half_size=True, kernel="rcd"),
                       v["frame"].update(extent="half")),
            lambda v: v.update(kernel="malvar", src_width=9, src_height=9),
            lambda v: v.update(kernel="rcd", src_width=8, src_height=9),
            lambda v: v.update(pv=1, kernel="rcd"),
            lambda v: v.update(kernel="2x2"),
            lambda v: v.update(kernel="libraw:ahd"),
            lambda v: v.update(fallback="gpu_disabled", kernel="rcd"),
            lambda v: (v.update(half_size=True, fallback="gpu_disabled",
                                kernel="libraw:ahd",
                                surface="preview_half_fast"),
                       v["frame"].update(extent="half")),
            lambda v: (v.update(pv=1, kernel="malvar"),
                       v["frame"].update(extent="half")),
            lambda v: v.update(fallback="pixel_changing_config", kernel="rcd"),
            lambda v: v.update(fallback="pixel_changing_config",
                               kernel="libraw:half_size"),
            lambda v: v.update(cancelled=True),
        )
        for mutate in inconsistent:
            with self.subTest(mutate=mutate):
                value = record()
                mutate(value)
                result = classify(value, copy.deepcopy(value))
                self.assert_result(
                    result,
                    "unknown",
                    ("expected_inconsistent", "observed_inconsistent"),
                )

        boundary_cases = (
            lambda v: v.update(src_width=9, src_height=9),
            lambda v: v.update(src_width=8, src_height=9, kernel="malvar"),
            lambda v: v.update(src_width=9, src_height=8, kernel="malvar"),
            lambda v: v.update(pv=1, kernel="malvar"),
            lambda v: v.update(fallback="pixel_changing_config",
                               kernel="libraw:dcb"),
            lambda v: (v.update(half_size=True, kernel="2x2",
                                surface="preview_half_fast"),
                       v["frame"].update(extent="half")),
            lambda v: (v.update(half_size=True,
                                fallback="pixel_changing_config",
                                kernel="libraw:half_size",
                                surface="preview_half_fast"),
                       v["frame"].update(extent="half")),
            lambda v: (v.update(half_size=True, fallback="gpu_disabled",
                                kernel="libraw:half_size",
                                surface="preview_fit_first"),
                       v["frame"].update(extent="half")),
        )
        for mutate in boundary_cases:
            with self.subTest(boundary=mutate):
                value = record()
                mutate(value)
                self.assert_pass(value, copy.deepcopy(value))

        observed = record()
        observed["kernel"] = "malvar"
        self.assert_result(
            classify(record(), observed),
            "fail",
            ("kernel_mismatch", "observed_inconsistent"),
        )
        expected = record()
        expected["fallback"] = "gpu_disabled"
        self.assert_result(
            classify(expected, record()),
            "fail",
            ("expected_inconsistent", "fallback_mismatch"),
        )

    def test_partial_consistency_with_missing_fields(self):
        cases = (
            ("pv1_rcd_missing_width",
             lambda v: (v.update(pv=1, kernel="rcd"), v.pop("src_width")),
             "src_width"),
            ("width8_rcd_missing_height",
             lambda v: (v.update(src_width=8, kernel="rcd"),
                        v.pop("src_height")),
             "src_height"),
            ("full_2x2_missing_pv",
             lambda v: (v.update(kernel="2x2"), v.pop("pv")),
             "pv"),
            ("full_2x2_missing_half_size",
             lambda v: (v.update(kernel="2x2"), v.pop("half_size")),
             "half_size"),
            ("malvar_large_missing_half_size",
             lambda v: (v.update(kernel="malvar"), v.pop("half_size")),
             "half_size"),
            ("pv1_rcd_missing_height",
             lambda v: (v.update(pv=1, kernel="rcd"),
                        v.pop("src_height")),
             "src_height"),
        )
        for name, mutate, missing in cases:
            with self.subTest(case=name):
                value = record()
                mutate(value)
                self_result = classify(value, copy.deepcopy(value))
                self.assertEqual(self_result["status"], "unknown")
                self.assertIn("expected_inconsistent", self_result["reasons"])
                self.assertIn("observed_inconsistent", self_result["reasons"])
                self.assertIn(f"{missing}_expected_unknown",
                              self_result["reasons"])
                self.assertIn(f"{missing}_observed_unknown",
                              self_result["reasons"])

                observed_result = classify(record(), value)
                self.assertEqual(observed_result["status"], "fail")
                self.assertIn("observed_inconsistent", observed_result["reasons"])
                self.assertIn(f"{missing}_observed_unknown",
                              observed_result["reasons"])

                expected_result = classify(copy.deepcopy(value), record())
                self.assertEqual(expected_result["status"], "fail")
                self.assertIn("expected_inconsistent", expected_result["reasons"])
                self.assertIn(f"{missing}_expected_unknown",
                              expected_result["reasons"])

    def test_cancelled_true_with_delivered_pixels(self):
        cancelled = record()
        cancelled["cancelled"] = True
        self.assert_result(
            classify(cancelled, copy.deepcopy(cancelled)),
            "unknown",
            ("expected_inconsistent", "observed_inconsistent"),
        )
        self.assert_result(
            classify(record(), cancelled),
            "fail",
            ("cancelled_mismatch", "observed_inconsistent"),
        )
        self.assert_result(
            classify(cancelled, record()),
            "fail",
            ("cancelled_mismatch", "expected_inconsistent"),
        )

        cancelled_missing = record()
        cancelled_missing["cancelled"] = True
        del cancelled_missing["output_pixel_class"]
        result = classify(cancelled_missing, copy.deepcopy(cancelled_missing))
        self.assertEqual(result["status"], "unknown")
        self.assertIn("output_pixel_class_expected_unknown", result["reasons"])
        self.assertIn("output_pixel_class_observed_unknown", result["reasons"])
        self.assertNotIn("expected_inconsistent", result["reasons"])
        self.assertNotIn("observed_inconsistent", result["reasons"])

    def test_dict_subclass_top_level_rejected(self):
        strict = _strict_dict(record())
        self.assert_result(classify(strict, record()), "unknown",
                           ("expected_invalid",))
        self.assert_result(classify(record(), strict), "unknown",
                           ("observed_invalid",))
        self.assert_result(classify(strict, _strict_dict(record())), "unknown",
                           ("expected_invalid", "observed_invalid"))

    def test_dict_subclass_frame_rejected_layered(self):
        nested_expected = record()
        nested_expected["frame"] = _strict_dict(record()["frame"])
        self.assert_result(classify(nested_expected, record()), "unknown",
                           ("frame_expected_unknown",))
        nested_observed = record()
        nested_observed["frame"] = _strict_dict(record()["frame"])
        self.assert_result(classify(record(), nested_observed), "unknown",
                           ("frame_observed_unknown",))

    def test_result_contract_and_no_value_leak(self):
        expected = record()
        observed = record()
        observed["pv"] = 1
        observed["kernel"] = "malvar"
        observed["output_pixel_class"] = "secret-synthetic-class-xyz"
        observed["frame"]["sample"] = "secret-synthetic-sample-abc"
        del observed["cancelled"]
        result = classify(expected, observed)
        self.assertEqual(result["status"], "fail")
        for code in (
            "pv_mismatch",
            "kernel_mismatch",
            "output_pixel_class_mismatch",
            "frame_mismatch",
            "cancelled_observed_unknown",
        ):
            self.assertIn(code, result["reasons"])
        self.assertEqual(result["reasons"], tuple(sorted(result["reasons"])))
        self.assertEqual(len(result["reasons"]), len(set(result["reasons"])))
        self.assertTrue(set(result["reasons"]) <= set(REASON_CODES))
        text = repr(result)
        self.assertNotIn("secret-synthetic-class-xyz", text)
        self.assertNotIn("secret-synthetic-sample-abc", text)
        self.assertNotIn("7008", text)

    def test_no_file_io_no_mutation_and_deterministic(self):
        expected = record()
        observed = record()
        expected_before = copy.deepcopy(expected)
        observed_before = copy.deepcopy(observed)
        bad_observed = record()
        bad_observed["surface"] = "proof"
        with patch("builtins.open", side_effect=AssertionError("unexpected file I/O")):
            first = classifier.classify(expected, observed)
            second = classifier.classify(expected, observed)
            failed = classifier.classify(expected, bad_observed)
        self.assertEqual(first, {"status": "pass", "reasons": ()})
        self.assertEqual(first, second)
        self.assertEqual(
            failed, {"status": "fail", "reasons": ("surface_mismatch",)}
        )
        self.assertEqual(expected, expected_before)
        self.assertEqual(observed, observed_before)
        for forbidden in ("os", "sys", "pathlib", "io", "subprocess",
                          "socket", "open"):
            self.assertNotIn(forbidden, vars(classifier))


if __name__ == "__main__":
    unittest.main()
