"""Offline synthetic unit and integration tests for R4-02/R4-04 filter-head controls.

No real engine library, GPU, network, or personal files required. Uses pure Python
standard library (and exercises NumPy coercion as well when NumPy is installed).
"""
from __future__ import annotations

from array import array
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import filter_heads_core as core  # noqa: E402
import filter_heads_worker as worker  # noqa: E402
import run_filter_heads as cli  # noqa: E402


def _make_node_times(path_id: str, extra: dict[str, float] | None = None) -> dict[tuple[str, str], dict[str, float]]:
    base = (
        {"printing.minilab": 0.42, "scanning.scan_spectral": 0.15}
        if path_id == core.PATH_DEFAULT
        else {"printing.develop.print_curves": 0.61, "scanning.scan_spectral": 0.15}
    )
    if extra:
        base.update(extra)
    return {key: dict(base) for key in core.CANONICAL_RENDER_ORDER}


def _make_uniform_frames(
    zero_rgb_by_head: dict[str, tuple[int, int, int]],
    deltas_by_cond_head: dict[str, dict[str, tuple[int, int, int]]],
) -> dict[tuple[str, str], bytes]:
    frames: dict[tuple[str, str], bytes] = {}
    for cond_id, head in core.CANONICAL_RENDER_ORDER:
        base = zero_rgb_by_head[head]
        if cond_id == core.ZERO_CONDITION:
            rgb = base
        else:
            delta = deltas_by_cond_head[cond_id][head]
            rgb = tuple(base[c] + delta[c] for c in range(3))
        frames[(cond_id, head)] = core.pack_uniform_rgb16(rgb)
    return frames


def _build_synthetic_pair(
    *,
    default_plus04_deltas: dict[str, tuple[int, int, int]],
    optical_plus04_deltas: dict[str, tuple[int, int, int]],
    default_zero: dict[str, tuple[int, int, int]] | None = None,
    optical_zero: dict[str, tuple[int, int, int]] | None = None,
    default_small: dict[str, dict[str, tuple[int, int, int]]] | None = None,
    optical_small: dict[str, dict[str, tuple[int, int, int]]] | None = None,
    default_nodes: dict[tuple[str, str], dict[str, float]] | None = None,
    optical_nodes: dict[tuple[str, str], dict[str, float]] | None = None,
) -> dict[str, dict[str, object]]:
    d_zero = default_zero or {h: (30000, 22000, 15000) for h in core.HEADS}
    o_zero = optical_zero or {
        "custom": (29800, 21900, 14900),
        "durst_digital_light": (29840, 21910, 14925),
        "edmund_optics": (29770, 21880, 14885),
        "thorlabs": (29815, 21902, 14912),
    }

    d_small = default_small or {
        "m_plus_0p05": {
            "custom": (12, -45, 8),
            "durst_digital_light": (14, -48, 9),
            "edmund_optics": (11, -42, 7),
            "thorlabs": (13, -46, 8),
        },
        "m_minus_0p05": {
            "custom": (-12, 46, -8),
            "durst_digital_light": (-13, 49, -9),
            "edmund_optics": (-11, 43, -7),
            "thorlabs": (-13, 47, -8),
        },
        "y_plus_0p05": {
            "custom": (5, 9, -52),
            "durst_digital_light": (6, 10, -56),
            "edmund_optics": (4, 8, -49),
            "thorlabs": (5, 9, -54),
        },
        "y_minus_0p05": {
            "custom": (-5, -9, 53),
            "durst_digital_light": (-6, -10, 57),
            "edmund_optics": (-4, -8, 50),
            "thorlabs": (-5, -9, 55),
        },
    }
    o_small = optical_small or {
        "m_plus_0p05": {
            "custom": (18, -60, 11),
            "durst_digital_light": (21, -66, 13),
            "edmund_optics": (15, -54, 9),
            "thorlabs": (19, -62, 12),
        },
        "m_minus_0p05": {
            "custom": (-17, 61, -10),
            "durst_digital_light": (-20, 67, -12),
            "edmund_optics": (-15, 55, -9),
            "thorlabs": (-18, 63, -11),
        },
        "y_plus_0p05": {
            "custom": (7, 13, -70),
            "durst_digital_light": (8, 15, -77),
            "edmund_optics": (6, 11, -64),
            "thorlabs": (7, 14, -72),
        },
        "y_minus_0p05": {
            "custom": (-7, -13, 72),
            "durst_digital_light": (-8, -15, 79),
            "edmund_optics": (-6, -11, 66),
            "thorlabs": (-7, -14, 74),
        },
    }

    d_deltas = {"my_plus_0p4": default_plus04_deltas, **d_small}
    o_deltas = {"my_plus_0p4": optical_plus04_deltas, **o_small}
    return {
        core.PATH_DEFAULT: {
            "status": "OK",
            "returncode": 0,
            "frames": _make_uniform_frames(d_zero, d_deltas),
            "node_times": default_nodes if default_nodes is not None else _make_node_times(core.PATH_DEFAULT),
        },
        core.PATH_OPTICAL: {
            "status": "OK",
            "returncode": 0,
            "frames": _make_uniform_frames(o_zero, o_deltas),
            "node_times": optical_nodes if optical_nodes is not None else _make_node_times(core.PATH_OPTICAL),
        },
    }


def _create_dummy_resources(root: Path) -> tuple[Path, Path]:
    lib = root / "clearroll_engine_fake.dll"
    lib.write_bytes(b"FAKE-LIBRARY-BYTES-FOR-OFFLINE-TEST")
    res = root / "resources"
    (res / "minilab").mkdir(parents=True)
    (res / "profiles").mkdir(parents=True)
    lut_name = "kodak_vision3_50d__kodak_2383.lut3d"
    (res / "minilab" / lut_name).write_bytes(b"\x00" * 64)
    (res / "minilab" / "index.json").write_text(
        json.dumps(
            {
                "version": 1,
                "pairs": {
                    core.STOCK_PAIR_KEY: {
                        "ProPhoto RGB": {"file": lut_name, "side": 65},
                        "sRGB": {"file": lut_name, "side": 65},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    (res / "profiles" / f"{core.FILM_STOCK}.json").write_text("{}", encoding="utf-8")
    (res / "profiles" / f"{core.PRINT_STOCK}.json").write_text("{}", encoding="utf-8")
    return lib, res


def _write_fake_worker(
    path: Path,
    *,
    default_plus04_deltas: dict[str, tuple[int, int, int]] | None = None,
    default_nodes: dict[str, float] | None = None,
) -> Path:
    d_04 = default_plus04_deltas or {
        "custom": (100, -300, -400),
        "durst_digital_light": (120, -340, -430),
        "edmund_optics": (90, -280, -370),
        "thorlabs": (122, -341, -430),  # durst|thorlabs = 2 <= 5
    }
    d_nt = default_nodes or {"printing.minilab": 0.5, "scanning.scan_spectral": 0.1}
    path.write_text(
        textwrap.dedent(
            f"""\
            import json, sys
            from pathlib import Path
            sys.path.insert(0, {str(HERE)!r})
            import filter_heads_core as core
            import filter_heads_worker as worker

            path_id = sys.argv[1]
            env_audit = worker.audit_worker_environment(path_id)
            if path_id == core.PATH_DEFAULT:
                zero = {{h: (30000, 22000, 15000) for h in core.HEADS}}
                deltas_04 = {d_04!r}
                nt = {d_nt!r}
            else:
                zero = {{
                    "custom": (29800, 21900, 14900),
                    "durst_digital_light": (29840, 21910, 14925),
                    "edmund_optics": (29770, 21880, 14885),
                    "thorlabs": (29815, 21902, 14912),
                }}
                deltas_04 = {{
                    "custom": (150, -420, -550),
                    "durst_digital_light": (190, -480, -610),
                    "edmund_optics": (110, -370, -500),
                    "thorlabs": (170, -450, -580),
                }}
                nt = {{"printing.develop.print_curves": 0.8, "scanning.scan_spectral": 0.1}}

            small = {{
                "m_plus_0p05": {{h: (10, -40, 6) for h in core.HEADS}},
                "m_minus_0p05": {{h: (-10, 41, -6) for h in core.HEADS}},
                "y_plus_0p05": {{h: (4, 8, -50) for h in core.HEADS}},
                "y_minus_0p05": {{h: (-4, -8, 51) for h in core.HEADS}},
            }}
            all_deltas = {{"my_plus_0p4": deltas_04, **small}}
            chunks = []
            renders = []
            for cond_id, head in core.CANONICAL_RENDER_ORDER:
                base = zero[head]
                rgb = base if cond_id == "zero" else tuple(base[c] + all_deltas[cond_id][head][c] for c in range(3))
                raw = core.pack_uniform_rgb16(rgb)
                chunks.append(raw)
                renders.append({{
                    "condition": cond_id,
                    "head": head,
                    "shape": list(core.PATCH_SHAPE),
                    "frame_sha256": core.sha256_bytes(raw),
                    "elapsed_ms": 1.25,
                    "node_times": nt,
                    "printing_nodes": sorted(k for k in nt if k.startswith("printing.")),
                    "path_node_ok": core.validate_path_nodes(path_id, nt)["ok"],
                }})
            packed = b"".join(chunks)
            Path("frames.u16").write_bytes(packed)
            Path("evidence.json").write_text(json.dumps({{
                "schema": core.EVIDENCE_SCHEMA_VERSION,
                "path_id": path_id,
                "build_info": "synthetic-offline-test",
                "backend_capabilities": {{"api": "synthetic"}},
                "env_audit": env_audit,
                "frames_file": "frames.u16",
                "frames_dtype": "uint16_le",
                "frame_shape": list(core.PATCH_SHAPE),
                "frames_sha256": core.sha256_bytes(packed),
                "frames_order": [[c, h] for c, h in core.CANONICAL_RENDER_ORDER],
                "renders": renders,
            }}), encoding="utf-8")
            """
        ),
        encoding="utf-8",
    )
    return path


def _run_verify_cli(out_dir: Path) -> tuple[int, str, str]:
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        code = cli.main(["--verify-output", str(out_dir)])
    return code, out_buf.getvalue(), err_buf.getvalue()


class FilterHeadsMatrixTests(unittest.TestCase):
    def test_matrix_definition_matches_spec(self):
        self.assertEqual(core.FILM_STOCK, "kodak_vision3_50d")
        self.assertEqual(core.PRINT_STOCK, "kodak_2383")
        self.assertEqual(core.PATCH_SHAPE, (64, 64, 3))
        self.assertEqual(core.PATCH_RGB, (0.35, 0.18, 0.08))
        self.assertEqual(len(core.HEADS), 4)
        self.assertEqual(len(core.HEAD_PAIRS), 6)
        self.assertEqual(
            core.CONDITION_IDS,
            ("zero", "my_plus_0p4", "m_plus_0p05", "m_minus_0p05", "y_plus_0p05", "y_minus_0p05"),
        )
        self.assertEqual(len(core.CANONICAL_RENDER_ORDER), 24)
        p = core.render_params("m_minus_0p05", "thorlabs")
        self.assertEqual(p["film_stock"], "kodak_vision3_50d")
        self.assertEqual(p["print_stock"], "kodak_2383")
        self.assertEqual(p["enlarger_dichroics"], "thorlabs")
        self.assertEqual(p["m_filter_shift"], -0.05)
        self.assertEqual(p["y_filter_shift"], 0.0)
        with self.assertRaises(ValueError):
            core.render_params("unknown_shift", "custom")
        with self.assertRaises(ValueError):
            core.render_params("zero", "invalid_head")

    def test_historical_default_failure_never_cancelled_by_zero_or_optical(self):
        # Default +0.4 collapses durst_digital_light vs thorlabs to 3 <= 5,
        # while default zero is identical and reference_optical passes > 5 on all pairs.
        inputs = _build_synthetic_pair(
            default_plus04_deltas={
                "custom": (100, -300, -400),
                "durst_digital_light": (120, -340, -430),
                "edmund_optics": (90, -280, -370),
                "thorlabs": (123, -342, -431),  # max abs diff vs durst = 3 <= 5
            },
            optical_plus04_deltas={
                "custom": (150, -420, -550),
                "durst_digital_light": (190, -480, -610),
                "edmund_optics": (110, -370, -500),
                "thorlabs": (170, -450, -580),
            },
        )
        report = core.evaluate_experiment(inputs)
        verdict = report["verdict"]
        self.assertEqual(verdict["overall_status"], "FAIL")
        self.assertEqual(verdict["exit_code"], core.EXIT_FAIL)
        self.assertEqual(verdict["original_criterion_status"], "FAIL")
        self.assertEqual(verdict["controls_status"], "PASS")
        self.assertEqual(verdict["path_proof_status"], "PASS")
        self.assertEqual(verdict["failed_criteria"], ["original_default_my_plus_0p4_all_pairs_over_5"])
        self.assertEqual(
            report["criteria"]["original_default_my_plus_0p4_all_pairs_over_5"]["failing_pairs"],
            {"durst_digital_light|thorlabs": 3},
        )
        self.assertTrue(report["paths"][core.PATH_DEFAULT]["base_tint_differences"]["all_zero_identical"])
        self.assertFalse(report["paths"][core.PATH_OPTICAL]["base_tint_differences"]["all_zero_identical"])
        self.assertEqual(
            core.verify_report_recomputation(
                report,
                frames_by_path={p: inputs[p]["frames"] for p in core.PATHS},
                node_times_by_path={p: inputs[p]["node_times"] for p in core.PATHS},
            ),
            [],
        )

    def test_exact_threshold_boundary_five_fails_six_passes(self):
        optical_ok = {
            "custom": (100, -400, -500),
            "durst_digital_light": (120, -430, -540),
            "edmund_optics": (80, -370, -460),
            "thorlabs": (110, -415, -520),
        }
        # Exact diff = 5 -> MUST FAIL (strictly > 5).
        inputs_5 = _build_synthetic_pair(
            default_plus04_deltas={
                "custom": (0, 0, 0),
                "durst_digital_light": (0, 0, 10),
                "edmund_optics": (0, 0, 20),
                "thorlabs": (0, 0, 25),  # edmund|thorlabs == 5
            },
            optical_plus04_deltas=optical_ok,
        )
        rep_5 = core.evaluate_experiment(inputs_5)
        self.assertEqual(rep_5["verdict"]["overall_status"], "FAIL")
        self.assertEqual(rep_5["verdict"]["exit_code"], 1)
        self.assertEqual(
            rep_5["criteria"]["original_default_my_plus_0p4_all_pairs_over_5"]["failing_pairs"],
            {"edmund_optics|thorlabs": 5},
        )

        # Exact diff = 6 -> MUST PASS.
        inputs_6 = _build_synthetic_pair(
            default_plus04_deltas={
                "custom": (0, 0, 0),
                "durst_digital_light": (0, 0, 10),
                "edmund_optics": (0, 0, 20),
                "thorlabs": (0, 0, 26),  # edmund|thorlabs == 6
            },
            optical_plus04_deltas=optical_ok,
        )
        rep_6 = core.evaluate_experiment(inputs_6)
        self.assertEqual(rep_6["verdict"]["overall_status"], "PASS")
        self.assertEqual(rep_6["verdict"]["exit_code"], 0)
        self.assertEqual(rep_6["verdict"]["failed_criteria"], [])

    def test_controls_failing_also_block_pass(self):
        passing_default = {
            "custom": (0, 0, 0),
            "durst_digital_light": (0, 0, 10),
            "edmund_optics": (0, 0, 20),
            "thorlabs": (0, 0, 30),
        }
        passing_optical = {
            "custom": (0, 0, 0),
            "durst_digital_light": (0, 0, 15),
            "edmund_optics": (0, 0, 30),
            "thorlabs": (0, 0, 45),
        }
        # 1. Default zero-shift non-identity fails even if +0.4 passes.
        bad_zero = {h: (30000, 22000, 15000) for h in core.HEADS}
        bad_zero["thorlabs"] = (30001, 22000, 15000)
        rep = core.evaluate_experiment(
            _build_synthetic_pair(
                default_plus04_deltas=passing_default,
                optical_plus04_deltas=passing_optical,
                default_zero=bad_zero,
            )
        )
        self.assertEqual(rep["verdict"]["overall_status"], "FAIL")
        self.assertEqual(rep["verdict"]["original_criterion_status"], "PASS")
        self.assertEqual(rep["verdict"]["controls_status"], "FAIL")
        self.assertEqual(rep["verdict"]["failed_criteria"], ["control_default_zero_identity"])

        # 2. Optical +0.4 collapse fails even if default passes.
        collapsed_optical_zero = {h: (29000, 21000, 14000) for h in core.HEADS}
        collapsed_optical_04 = {
            "custom": (0, 0, 10),
            "durst_digital_light": (0, 0, 14),  # custom|durst == 4 <= 5
            "edmund_optics": (0, 0, 30),
            "thorlabs": (0, 0, 50),
        }
        rep2 = core.evaluate_experiment(
            _build_synthetic_pair(
                default_plus04_deltas=passing_default,
                optical_plus04_deltas=collapsed_optical_04,
                optical_zero=collapsed_optical_zero,
            )
        )
        self.assertEqual(rep2["verdict"]["overall_status"], "FAIL")
        self.assertEqual(rep2["verdict"]["failed_criteria"], ["control_optical_my_plus_0p4_all_pairs_over_5"])

    def test_small_shifts_are_purely_diagnostic_without_posthoc_thresholds(self):
        passing_default = {
            "custom": (0, 0, 0),
            "durst_digital_light": (0, 0, 10),
            "edmund_optics": (0, 0, 20),
            "thorlabs": (0, 0, 30),
        }
        passing_optical = {
            "custom": (0, 0, 0),
            "durst_digital_light": (0, 0, 20),
            "edmund_optics": (0, 0, 40),
            "thorlabs": (0, 0, 60),
        }
        zero_small = {
            cond: {h: (0, 0, 0) for h in core.HEADS}
            for cond in core.DIAGNOSTIC_CONDITIONS
        }
        rep = core.evaluate_experiment(
            _build_synthetic_pair(
                default_plus04_deltas=passing_default,
                optical_plus04_deltas=passing_optical,
                default_small=zero_small,
                optical_small=zero_small,
            )
        )
        self.assertEqual(rep["verdict"]["overall_status"], "PASS")
        self.assertEqual(rep["verdict"]["exit_code"], 0)
        self.assertIsNone(rep["experiment"]["diagnostic_thresholds"])

        # Same-sign asymmetric small shifts still do NOT fail a passing experiment.
        weird_small = {
            "m_plus_0p05": {h: (10, 20, 30) for h in core.HEADS},
            "m_minus_0p05": {h: (5, 25, 35) for h in core.HEADS},
            "y_plus_0p05": {h: (-10, -20, -30) for h in core.HEADS},
            "y_minus_0p05": {h: (-10, -20, -30) for h in core.HEADS},
        }
        rep_weird = core.evaluate_experiment(
            _build_synthetic_pair(
                default_plus04_deltas=passing_default,
                optical_plus04_deltas=passing_optical,
                default_small=weird_small,
                optical_small=weird_small,
            )
        )
        self.assertEqual(rep_weird["verdict"]["overall_status"], "PASS")
        sym_m = rep_weird["paths"][core.PATH_DEFAULT]["small_shift_symmetry_diagnostic"]["m_0p05"]["custom"]
        self.assertEqual(sym_m["sum_plus_minus_mean_rgb16"], [15.0, 45.0, 65.0])
        self.assertEqual(sym_m["span_plus_minus_mean_rgb16"], [5.0, -5.0, -5.0])
        self.assertEqual(sym_m["opposite_sign_by_channel"], [False, False, False])

    def test_non_uniform_frames_pixelwise_max_and_algebraic_decomposition(self):
        # Construct spatially non-uniform frames where mean diff == 0 but pixel max_abs == 12!
        def make_checker(base_rgb: tuple[int, int, int], offset_even: int, offset_odd: int) -> bytes:
            buf = array("H")
            for idx in range(core.PATCH_PIXEL_COUNT):
                off = offset_even if (idx % 2 == 0) else offset_odd
                buf.append(base_rgb[0] + off)
                buf.append(base_rgb[1])
                buf.append(base_rgb[2])
            if sys.byteorder != "little":
                buf.byteswap()
            return buf.tobytes()

        inputs = _build_synthetic_pair(
            default_plus04_deltas={
                "custom": (0, 0, 0),
                "durst_digital_light": (0, 0, 10),
                "edmund_optics": (0, 0, 20),
                "thorlabs": (0, 0, 30),
            },
            optical_plus04_deltas={
                "custom": (0, 0, 0),
                "durst_digital_light": (0, 0, 20),
                "edmund_optics": (0, 0, 40),
                "thorlabs": (0, 0, 60),
            },
        )
        # Replace optical custom and thorlabs at my_plus_0p4 with opposite checker patterns around same mean!
        inputs[core.PATH_OPTICAL]["frames"][("my_plus_0p4", "custom")] = make_checker((29800, 21900, 14900), +6, -6)
        inputs[core.PATH_OPTICAL]["frames"][("my_plus_0p4", "thorlabs")] = make_checker((29800, 21900, 14900), -6, +6)

        report = core.evaluate_experiment(inputs)
        opt = report["paths"][core.PATH_OPTICAL]
        self.assertFalse(opt["all_frames_spatially_uniform"])
        self.assertEqual(opt["renders"]["my_plus_0p4"]["custom"]["max_spatial_span"], 12)
        pair = opt["pairwise_differences"]["my_plus_0p4"]["raw_pairs"]["custom|thorlabs"]
        self.assertEqual(pair["signed_mean_rgb16"], [0.0, 0.0, 0.0])
        self.assertEqual(pair["max_abs_rgb16"], 12)
        self.assertEqual(pair["max_abs_by_channel_rgb16"], [12, 0, 0])
        self.assertEqual(
            core.verify_report_recomputation(
                report,
                frames_by_path={p: inputs[p]["frames"] for p in core.PATHS},
                node_times_by_path={p: inputs[p]["node_times"] for p in core.PATHS},
            ),
            [],
        )

    def test_path_node_proof_rejects_wrong_or_missing_nodes(self):
        good_deltas = {
            "custom": (0, 0, 0),
            "durst_digital_light": (0, 0, 10),
            "edmund_optics": (0, 0, 20),
            "thorlabs": (0, 0, 30),
        }
        # 1. Default silently falling back to optical -> ERROR (exit 2), NEVER PASS!
        rep_fallback = core.evaluate_experiment(
            _build_synthetic_pair(
                default_plus04_deltas=good_deltas,
                optical_plus04_deltas=good_deltas,
                default_nodes=_make_node_times(core.PATH_OPTICAL),
            )
        )
        self.assertEqual(rep_fallback["verdict"]["overall_status"], "ERROR")
        self.assertEqual(rep_fallback["verdict"]["exit_code"], core.EXIT_ERROR)
        self.assertFalse(rep_fallback["integrity"]["default_minilab_path_proof"])

        # 2. Optical running printing.negative_hue -> ERROR (exit 2).
        rep_neghue = core.evaluate_experiment(
            _build_synthetic_pair(
                default_plus04_deltas=good_deltas,
                optical_plus04_deltas=good_deltas,
                optical_nodes=_make_node_times(core.PATH_OPTICAL, extra={"printing.negative_hue": 0.1}),
            )
        )
        self.assertEqual(rep_neghue["verdict"]["overall_status"], "ERROR")
        self.assertEqual(rep_neghue["verdict"]["exit_code"], core.EXIT_ERROR)
        self.assertFalse(rep_neghue["integrity"]["reference_optical_path_proof"])

        # 3. Optical unfused enlarger_spectral + print_exposure + print_curves -> VALID PASS!
        rep_unfused = core.evaluate_experiment(
            _build_synthetic_pair(
                default_plus04_deltas=good_deltas,
                optical_plus04_deltas=good_deltas,
                optical_nodes=_make_node_times(
                    core.PATH_OPTICAL,
                    extra={
                        "printing.expose.enlarger_spectral": 0.2,
                        "printing.expose.print_exposure": 0.1,
                    },
                ),
            )
        )
        self.assertEqual(rep_unfused["verdict"]["overall_status"], "PASS")
        self.assertEqual(rep_unfused["verdict"]["exit_code"], core.EXIT_PASS)

        # 4. Missing or invalid node_times -> ERROR (exit 2).
        bad_nodes = _make_node_times(core.PATH_DEFAULT)
        bad_nodes[("zero", "custom")] = {}
        rep_empty = core.evaluate_experiment(
            _build_synthetic_pair(
                default_plus04_deltas=good_deltas,
                optical_plus04_deltas=good_deltas,
                default_nodes=bad_nodes,
            )
        )
        self.assertEqual(rep_empty["verdict"]["overall_status"], "ERROR")
        self.assertEqual(rep_empty["verdict"]["exit_code"], core.EXIT_ERROR)

        # 5. Negative or NaN or bool timing rejected.
        self.assertFalse(core.validate_path_nodes(core.PATH_DEFAULT, {"printing.minilab": -0.1})["ok"])
        self.assertFalse(core.validate_path_nodes(core.PATH_DEFAULT, {"printing.minilab": float("nan")})["ok"])
        self.assertFalse(core.validate_path_nodes(core.PATH_DEFAULT, {"printing.minilab": True})["ok"])

    def test_recomputation_detects_tampering(self):
        inputs = _build_synthetic_pair(
            default_plus04_deltas={
                "custom": (0, 0, 0),
                "durst_digital_light": (0, 0, 3),
                "edmund_optics": (0, 0, 20),
                "thorlabs": (0, 0, 30),
            },
            optical_plus04_deltas={
                "custom": (0, 0, 0),
                "durst_digital_light": (0, 0, 15),
                "edmund_optics": (0, 0, 30),
                "thorlabs": (0, 0, 45),
            },
        )
        report = core.evaluate_experiment(inputs)
        self.assertEqual(core.verify_report_recomputation(report), [])

        # Tampering verdict to pretend PASS when original failed must be caught!
        fake_pass = copy.deepcopy(report)
        fake_pass["verdict"]["overall_status"] = "PASS"
        fake_pass["verdict"]["exit_code"] = 0
        errs = core.verify_report_recomputation(fake_pass)
        self.assertTrue(any("non-cancellation" in e for e in errs))

        # Tampering a signed_sum_rgb16 value must be caught!
        tampered = copy.deepcopy(report)
        tampered["paths"][core.PATH_DEFAULT]["pairwise_differences"]["my_plus_0p4"]["raw_pairs"][
            "custom|durst_digital_light"
        ]["signed_sum_rgb16"][2] += 1
        errs2 = core.verify_report_recomputation(tampered)
        self.assertTrue(errs2)

    def test_frame_coercion_and_optional_numpy(self):
        raw = core.pack_uniform_rgb16((100, 200, 300))
        self.assertEqual(core.coerce_frame_rgb16(raw), raw)
        arr = array("H", [100, 200, 300] * core.PATCH_PIXEL_COUNT)
        self.assertEqual(core.coerce_frame_rgb16(arr), raw)
        small = [[[1, 2, 3], [4, 5, 6]]]
        self.assertEqual(len(core.coerce_frame_rgb16(small, expected_shape=(1, 2, 3))), 12)
        with self.assertRaises(ValueError):
            core.coerce_frame_rgb16(b"\x00" * 10)
        with self.assertRaises(ValueError):
            core.coerce_frame_rgb16([[[True, 0, 0]]], expected_shape=(1, 1, 3))
        with self.assertRaises(ValueError):
            core.coerce_frame_rgb16([[[65536, 0, 0]]], expected_shape=(1, 1, 3))
        try:
            import numpy as np
        except ModuleNotFoundError:
            np = None
        if np is not None:
            np_frame = np.full(core.PATCH_SHAPE, [100, 200, 300], dtype=np.uint16)
            self.assertEqual(core.coerce_frame_rgb16(np_frame), raw)

    def test_environment_scrubbing_and_worker_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dirty = {
                "PATH": "x",
                "SPK_V2_REFERENCE_OPTICAL": "1",
                "SPK_NEGATIVE_HUE": "force",
                "SPK_REFERENCE_COUPLERS": "1",
                "PYTHONOPTIMIZE": "1",
                "CLEARROLL_SHADER_RELOAD_DIR": "/bad",
            }
            env_def = cli.build_worker_env(core.PATH_DEFAULT, root / "d", base_env=dirty)
            self.assertNotIn("SPK_V2_REFERENCE_OPTICAL", env_def)
            self.assertNotIn("SPK_NEGATIVE_HUE", env_def)
            self.assertNotIn("SPK_REFERENCE_COUPLERS", env_def)
            self.assertNotIn("PYTHONOPTIMIZE", env_def)
            self.assertEqual(env_def["SPEKTRAFILM_NODE_TIMINGS"], "1")
            for k in cli.ISOLATED_ENV_DIR_KEYS:
                self.assertTrue(Path(env_def[k]).resolve().is_relative_to((root / "d").resolve()))
            audit_def = worker.audit_worker_environment(core.PATH_DEFAULT, env_def)
            self.assertIsNone(audit_def["SPK_V2_REFERENCE_OPTICAL"])

            env_opt = cli.build_worker_env(core.PATH_OPTICAL, root / "o", base_env=dirty)
            self.assertEqual(env_opt["SPK_V2_REFERENCE_OPTICAL"], "1")
            self.assertNotIn("SPK_NEGATIVE_HUE", env_opt)
            audit_opt = worker.audit_worker_environment(core.PATH_OPTICAL, env_opt)
            self.assertEqual(audit_opt["SPK_V2_REFERENCE_OPTICAL"], "1")

            # Worker rejects wrong env combinations.
            with self.assertRaises(RuntimeError):
                worker.audit_worker_environment(core.PATH_DEFAULT, env_opt)
            with self.assertRaises(RuntimeError):
                worker.audit_worker_environment(core.PATH_OPTICAL, env_def)
            with self.assertRaises(RuntimeError):
                worker.audit_worker_environment(
                    core.PATH_DEFAULT,
                    {"SPEKTRAFILM_NODE_TIMINGS": "0"},
                )

    def test_missing_inputs_and_output_guards_never_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "out_missing"
            with mock.patch("run_filter_heads.subprocess.Popen") as popen, \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                code = cli.main(
                    [
                        "--library",
                        str(root / "absent.dll"),
                        "--resources",
                        str(root / "absent_res"),
                        "--output",
                        str(out),
                    ]
                )
                popen.assert_not_called()
            self.assertEqual(code, core.EXIT_ERROR)
            report = json.loads((out / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["verdict"]["overall_status"], "NOT_RUN")
            self.assertEqual(report["verdict"]["exit_code"], core.EXIT_ERROR)

            # Reusing a non-empty output directory is rejected with exit 2.
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code_reuse = cli.main(
                    [
                        "--library",
                        str(root / "absent.dll"),
                        "--resources",
                        str(root / "absent_res"),
                        "--output",
                        str(out),
                    ]
                )
            self.assertEqual(code_reuse, core.EXIT_ERROR)

            # Output inside resources or adjacent resources_product is rejected.
            lib, res = _create_dummy_resources(root)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(
                    cli.main(["--library", str(lib), "--resources", str(res), "--output", str(res / "bad_out")]),
                    core.EXIT_ERROR,
                )
                self.assertEqual(
                    cli.main(
                        [
                            "--library",
                            str(lib),
                            "--resources",
                            str(res),
                            "--output",
                            str(root / "resources_product" / "bad_out"),
                        ]
                    ),
                    core.EXIT_ERROR,
                )

    def test_timeout_kills_worker_and_sets_exit_124(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib, res = _create_dummy_resources(root)
            out = root / "out_timeout"
            with mock.patch("run_filter_heads.subprocess.Popen") as popen:
                child = popen.return_value.__enter__.return_value
                child.wait.side_effect = [
                    subprocess.TimeoutExpired("worker", 1),
                    -9,
                    subprocess.TimeoutExpired("worker", 1),
                    -9,
                ]
                report, code = cli.run_experiment(lib, res, out, timeout_seconds=1)
            self.assertEqual(code, core.EXIT_TIMEOUT)
            self.assertEqual(report["verdict"]["overall_status"], "TIMEOUT")
            self.assertEqual(popen.call_count, 2)
            self.assertEqual(child.kill.call_count, 2)

    def test_end_to_end_offline_cli_and_verify_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib, res = _create_dummy_resources(root)
            out = root / "e2e_out"

            # Synthetic fake worker script (pure stdlib, NO engine/GPU).
            fake_worker = root / "fake_worker.py"
            fake_worker.write_text(
                textwrap.dedent(
                    f"""\
                    import json, os, sys
                    from pathlib import Path
                    sys.path.insert(0, {str(HERE)!r})
                    import filter_heads_core as core
                    import filter_heads_worker as worker

                    path_id = sys.argv[1]
                    env_audit = worker.audit_worker_environment(path_id)
                    if path_id == core.PATH_DEFAULT:
                        zero = {{h: (30000, 22000, 15000) for h in core.HEADS}}
                        deltas_04 = {{
                            "custom": (100, -300, -400),
                            "durst_digital_light": (120, -340, -430),
                            "edmund_optics": (90, -280, -370),
                            "thorlabs": (122, -341, -430),  # durst|thorlabs = 2 <= 5
                        }}
                        nt = {{"printing.minilab": 0.5, "scanning.scan_spectral": 0.1}}
                    else:
                        zero = {{
                            "custom": (29800, 21900, 14900),
                            "durst_digital_light": (29840, 21910, 14925),
                            "edmund_optics": (29770, 21880, 14885),
                            "thorlabs": (29815, 21902, 14912),
                        }}
                        deltas_04 = {{
                            "custom": (150, -420, -550),
                            "durst_digital_light": (190, -480, -610),
                            "edmund_optics": (110, -370, -500),
                            "thorlabs": (170, -450, -580),
                        }}
                        nt = {{"printing.develop.print_curves": 0.8, "scanning.scan_spectral": 0.1}}

                    small = {{
                        "m_plus_0p05": {{h: (10, -40, 6) for h in core.HEADS}},
                        "m_minus_0p05": {{h: (-10, 41, -6) for h in core.HEADS}},
                        "y_plus_0p05": {{h: (4, 8, -50) for h in core.HEADS}},
                        "y_minus_0p05": {{h: (-4, -8, 51) for h in core.HEADS}},
                    }}
                    all_deltas = {{"my_plus_0p4": deltas_04, **small}}
                    chunks = []
                    renders = []
                    for cond_id, head in core.CANONICAL_RENDER_ORDER:
                        base = zero[head]
                        rgb = base if cond_id == "zero" else tuple(base[c] + all_deltas[cond_id][head][c] for c in range(3))
                        raw = core.pack_uniform_rgb16(rgb)
                        chunks.append(raw)
                        renders.append({{
                            "condition": cond_id,
                            "head": head,
                            "shape": list(core.PATCH_SHAPE),
                            "frame_sha256": core.sha256_bytes(raw),
                            "elapsed_ms": 1.25,
                            "node_times": nt,
                            "printing_nodes": sorted(k for k in nt if k.startswith("printing.")),
                            "path_node_ok": True,
                        }})
                    packed = b"".join(chunks)
                    Path("frames.u16").write_bytes(packed)
                    Path("evidence.json").write_text(json.dumps({{
                        "schema": core.EVIDENCE_SCHEMA_VERSION,
                        "path_id": path_id,
                        "build_info": "synthetic-offline-test",
                        "backend_capabilities": {{"api": "synthetic"}},
                        "env_audit": env_audit,
                        "frames_file": "frames.u16",
                        "frames_dtype": "uint16_le",
                        "frame_shape": list(core.PATCH_SHAPE),
                        "frames_sha256": core.sha256_bytes(packed),
                        "frames_order": [[c, h] for c, h in core.CANONICAL_RENDER_ORDER],
                        "renders": renders,
                    }}), encoding="utf-8")
                    """
                ),
                encoding="utf-8",
            )

            out_buf = io.StringIO()
            err_buf = io.StringIO()
            with mock.patch.object(cli, "WORKER_SCRIPT", fake_worker), \
                    contextlib.redirect_stdout(out_buf), \
                    contextlib.redirect_stderr(err_buf):
                code = cli.main(
                    [
                        "--library",
                        str(lib),
                        "--resources",
                        str(res),
                        "--output",
                        str(out),
                        "--timeout",
                        "30",
                    ]
                )
            self.assertEqual(code, core.EXIT_FAIL)
            self.assertIn("overall=FAIL", out_buf.getvalue())
            report_text = (out / "report.json").read_text(encoding="utf-8")
            # No personal/temp root path leaked into report.json.
            self.assertNotIn(str(root), report_text)
            report = json.loads(report_text)
            self.assertEqual(report["verdict"]["overall_status"], "FAIL")
            self.assertEqual(report["verdict"]["original_criterion_status"], "FAIL")
            self.assertEqual(report["verdict"]["controls_status"], "PASS")
            self.assertEqual(report["verdict"]["path_proof_status"], "PASS")
            self.assertEqual(
                report["criteria"]["original_default_my_plus_0p4_all_pairs_over_5"]["failing_pairs"],
                {"durst_digital_light|thorlabs": 2},
            )

            # Offline independent recomputation succeeds (exit 0).
            verify_out = io.StringIO()
            with contextlib.redirect_stdout(verify_out), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(["--verify-output", str(out)]), core.EXIT_PASS)
            self.assertIn("VERIFY OK", verify_out.getvalue())

            # Corrupting 1 byte in frames.u16 is caught by --verify-output (exit 2).
            frames_file = out / core.PATH_DEFAULT / "frames.u16"
            blob = bytearray(frames_file.read_bytes())
            blob[0] ^= 0x01
            frames_file.write_bytes(bytes(blob))
            verify_err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(verify_err):
                self.assertEqual(cli.main(["--verify-output", str(out)]), core.EXIT_ERROR)
            self.assertIn("SHA-256", verify_err.getvalue())


    def test_worker_tests_root_locates_spk_ctypes(self):
        self.assertTrue((worker.TESTS_ROOT / "spk_ctypes.py").is_file())

    def test_mixed_path_failure_and_timeout_precedence(self):
        inputs = _build_synthetic_pair(
            default_plus04_deltas={
                "custom": (0, 0, 0),
                "durst_digital_light": (0, 0, 2),
                "edmund_optics": (0, 0, 20),
                "thorlabs": (0, 0, 30),
            },
            optical_plus04_deltas={
                "custom": (0, 0, 0),
                "durst_digital_light": (0, 0, 20),
                "edmund_optics": (0, 0, 40),
                "thorlabs": (0, 0, 60),
            },
        )
        # Optical crashes -> overall ERROR (2), while default original FAIL is still recorded.
        err_inputs = {
            core.PATH_DEFAULT: inputs[core.PATH_DEFAULT],
            core.PATH_OPTICAL: {"status": "ERROR", "returncode": 1, "error": "boom"},
        }
        rep_err = core.evaluate_experiment(err_inputs)
        self.assertEqual(rep_err["verdict"]["overall_status"], "ERROR")
        self.assertEqual(rep_err["verdict"]["exit_code"], core.EXIT_ERROR)
        self.assertEqual(rep_err["verdict"]["original_criterion_status"], "FAIL")
        self.assertIsNone(rep_err["cross_path"])

        # Optical times out -> overall TIMEOUT (124), original FAIL still recorded.
        to_inputs = {
            core.PATH_DEFAULT: inputs[core.PATH_DEFAULT],
            core.PATH_OPTICAL: {"status": "TIMEOUT", "returncode": -9, "error": "timeout"},
        }
        rep_to = core.evaluate_experiment(to_inputs)
        self.assertEqual(rep_to["verdict"]["overall_status"], "TIMEOUT")
        self.assertEqual(rep_to["verdict"]["exit_code"], core.EXIT_TIMEOUT)
        self.assertEqual(rep_to["verdict"]["original_criterion_status"], "FAIL")

    def test_resource_preflight_catches_missing_lut_profiles_and_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib, res = _create_dummy_resources(root)
            _, missing = cli.inspect_inputs(lib, res)
            self.assertEqual(missing, [])

            # Missing LUT file.
            lut = res / "minilab" / "kodak_vision3_50d__kodak_2383.lut3d"
            lut.unlink()
            _, missing_lut = cli.inspect_inputs(lib, res)
            self.assertTrue(any(m.startswith("minilab_lut:") for m in missing_lut))
            lut.write_bytes(b"\x00" * 64)

            # Missing print profile.
            prof = res / "profiles" / f"{core.PRINT_STOCK}.json"
            prof.unlink()
            _, missing_prof = cli.inspect_inputs(lib, res)
            self.assertTrue(any(m.startswith("print_profile:") for m in missing_prof))
            prof.write_text("{}", encoding="utf-8")

            # Path traversal in minilab/index.json rejected.
            (res / "minilab" / "index.json").write_text(
                json.dumps({"version": 1, "pairs": {core.STOCK_PAIR_KEY: {"ProPhoto RGB": {"file": "../evil.lut3d"}}}}),
                encoding="utf-8",
            )
            _, missing_trav = cli.inspect_inputs(lib, res)
            self.assertTrue(any(m.startswith("minilab_index_entry:") for m in missing_trav))

            # Duplicate key in minilab/index.json rejected via strict JSON parser (R4-03 alignment).
            dup_index = (
                '{"version": 1, "pairs": {'
                f'"{core.STOCK_PAIR_KEY}": {{"ProPhoto RGB": {{"file": "bad.lut3d"}}}}, '
                f'"{core.STOCK_PAIR_KEY}": {{"ProPhoto RGB": {{"file": "kodak_vision3_50d__kodak_2383.lut3d"}}}}'
                "}}"
            )
            (res / "minilab" / "index.json").write_text(dup_index, encoding="utf-8")
            _, missing_dup = cli.inspect_inputs(lib, res)
            self.assertIn("minilab_index_invalid_json:minilab/index.json", missing_dup)

    def test_load_path_evidence_rejects_truncation_and_bad_env_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            # Missing evidence.json
            loaded, err = cli.load_path_evidence(core.PATH_DEFAULT, d)
            self.assertIsNone(loaded)
            self.assertIn("missing evidence.json", err)

            # Bad env_audit (SPK_V2_REFERENCE_OPTICAL set on default path)
            packed = b"".join(core.pack_uniform_rgb16((1, 2, 3)) for _ in core.CANONICAL_RENDER_ORDER)
            (d / "frames.u16").write_bytes(packed)
            good_ev = {
                "schema": core.EVIDENCE_SCHEMA_VERSION,
                "path_id": core.PATH_DEFAULT,
                "env_audit": {
                    "SPK_V2_REFERENCE_OPTICAL": "1",
                    "SPEKTRAFILM_NODE_TIMINGS": "1",
                    "other_spk_vars": [],
                },
                "frames_file": "frames.u16",
                "frames_dtype": "uint16_le",
                "frame_shape": list(core.PATCH_SHAPE),
                "frames_sha256": core.sha256_bytes(packed),
                "frames_order": [[c, h] for c, h in core.CANONICAL_RENDER_ORDER],
                "renders": [
                    {
                        "condition": c,
                        "head": h,
                        "shape": list(core.PATCH_SHAPE),
                        "elapsed_ms": 1.0,
                        "frame_sha256": core.sha256_bytes(core.pack_uniform_rgb16((1, 2, 3))),
                        "node_times": {"printing.minilab": 0.5},
                        "printing_nodes": ["printing.minilab"],
                        "path_node_ok": True,
                    }
                    for c, h in core.CANONICAL_RENDER_ORDER
                ],
            }
            (d / "evidence.json").write_text(json.dumps(good_ev), encoding="utf-8")
            loaded, err = cli.load_path_evidence(core.PATH_DEFAULT, d)
            self.assertIsNone(loaded)
            self.assertIn("SPK_V2_REFERENCE_OPTICAL", err)

            # Fix env_audit, truncate frames.u16 by 2 bytes -> rejected!
            good_ev["env_audit"]["SPK_V2_REFERENCE_OPTICAL"] = None
            (d / "evidence.json").write_text(json.dumps(good_ev), encoding="utf-8")
            (d / "frames.u16").write_bytes(packed[:-2])
            loaded, err = cli.load_path_evidence(core.PATH_DEFAULT, d)
            self.assertIsNone(loaded)
            self.assertIn("byte size", err)

    def test_tampering_max_abs_or_summary_detected_without_raw_frames(self):
        inputs = _build_synthetic_pair(
            default_plus04_deltas={
                "custom": (0, 0, 0),
                "durst_digital_light": (0, 0, 3),
                "edmund_optics": (0, 0, 20),
                "thorlabs": (0, 0, 30),
            },
            optical_plus04_deltas={
                "custom": (0, 0, 0),
                "durst_digital_light": (0, 0, 15),
                "edmund_optics": (0, 0, 30),
                "thorlabs": (0, 0, 45),
            },
        )
        report = core.evaluate_experiment(inputs)
        bad_max = copy.deepcopy(report)
        bad_max["paths"][core.PATH_DEFAULT]["pairwise_differences"]["my_plus_0p4"]["raw_pairs"][
            "custom|durst_digital_light"
        ]["max_abs_rgb16"] = 99
        self.assertTrue(core.verify_report_recomputation(bad_max))

        bad_summary = copy.deepcopy(report)
        bad_summary["paths"][core.PATH_DEFAULT]["pairwise_differences"]["my_plus_0p4"]["raw_summary"][
            "min_pair_max_abs_rgb16"
        ] = 10
        self.assertTrue(core.verify_report_recomputation(bad_summary))

    def test_verify_output_rejects_tampered_experiment_and_execution_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib, res = _create_dummy_resources(root)
            out = root / "valid_fail"
            fake_worker = _write_fake_worker(root / "fw.py")
            with mock.patch.object(cli, "WORKER_SCRIPT", fake_worker), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                run_code = cli.main(["--library", str(lib), "--resources", str(res), "--output", str(out)])
            self.assertEqual(run_code, core.EXIT_FAIL)

            # Baseline complete FAIL report verifies cleanly and explicitly marks FAIL.
            code, stdout, stderr = _run_verify_cli(out)
            self.assertEqual(code, core.EXIT_PASS, stderr)
            self.assertIn("VERIFY OK (report_verdict=FAIL, original_criterion=FAIL)", stdout)

            report_path = out / "report.json"
            original_text = report_path.read_text(encoding="utf-8")
            base_doc = json.loads(original_text)

            mutations = [
                ("film_stock", lambda d: d["experiment"].__setitem__("film_stock", "kodak_portra_400"), "experiment.film_stock"),
                ("threshold_int", lambda d: d["experiment"].__setitem__("original_criterion_threshold_rgb16", 1), "original_criterion_threshold_rgb16"),
                ("threshold_bool", lambda d: d["experiment"].__setitem__("original_criterion_threshold_rgb16", True), "original_criterion_threshold_rgb16"),
                ("returncode_8", lambda d: d["execution"][core.PATH_DEFAULT].__setitem__("returncode", 8), "returncode"),
                ("returncode_bool", lambda d: d["execution"][core.PATH_DEFAULT].__setitem__("returncode", False), "returncode"),
                ("build_info", lambda d: d["execution"][core.PATH_DEFAULT].__setitem__("build_info", "forged"), "build_info"),
                ("diagnostic_thresholds", lambda d: d["experiment"].__setitem__("diagnostic_thresholds", {"m": 1}), "diagnostic_thresholds"),
            ]
            for label, mutate, expected_hint in mutations:
                with self.subTest(mutation=label):
                    doc = copy.deepcopy(base_doc)
                    mutate(doc)
                    report_path.write_text(json.dumps(doc), encoding="utf-8")
                    v_code, _, v_err = _run_verify_cli(out)
                    self.assertEqual(v_code, core.EXIT_ERROR, f"{label} unexpectedly passed")
                    self.assertIn(expected_hint, v_err)
            report_path.write_text(original_text, encoding="utf-8")

    def test_verify_output_rejects_duplicate_json_keys_and_deep_nesting(self):
        # Direct strict parser checks for NaN, Infinity, duplicate keys, and recursion depth.
        self.assertIsNotNone(core.parse_json_strict('{"a": 1, "a": 1}')[1])
        self.assertIsNotNone(core.parse_json_strict('{"a": NaN}')[1])
        self.assertIsNotNone(core.parse_json_strict('{"a": Infinity}')[1])
        deep = "[" * 1500 + "]" * 1500
        parsed_deep, err_deep = core.parse_json_strict(deep)
        self.assertIsNone(parsed_deep)
        self.assertTrue("depth" in err_deep.lower() or "recursion" in err_deep.lower(), err_deep)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib, res = _create_dummy_resources(root)
            out = root / "dup_test"
            fake_worker = _write_fake_worker(root / "fw.py")
            with mock.patch.object(cli, "WORKER_SCRIPT", fake_worker), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                cli.main(["--library", str(lib), "--resources", str(res), "--output", str(out)])

            # Duplicate top-level "verdict" key in report.json must be rejected with exit 2.
            report_path = out / "report.json"
            original_text = report_path.read_text(encoding="utf-8")
            verdict_json = json.dumps(json.loads(original_text)["verdict"])
            dup_report_text = original_text.rstrip()[:-1] + f', "verdict": {verdict_json}}}'
            report_path.write_text(dup_report_text, encoding="utf-8")
            v_code, _, v_err = _run_verify_cli(out)
            self.assertEqual(v_code, core.EXIT_ERROR)
            self.assertIn("duplicate JSON key 'verdict'", v_err)
            report_path.write_text(original_text, encoding="utf-8")

            # Duplicate key in worker evidence.json must also be rejected with exit 2.
            ev_path = out / core.PATH_DEFAULT / "evidence.json"
            orig_ev = ev_path.read_text(encoding="utf-8")
            dup_ev = orig_ev.rstrip()[:-1] + ', "path_id": "default_minilab"}'
            ev_path.write_text(dup_ev, encoding="utf-8")
            v_code2, _, v_err2 = _run_verify_cli(out)
            self.assertEqual(v_code2, core.EXIT_ERROR)
            self.assertIn("duplicate JSON key 'path_id'", v_err2)
            ev_path.write_text(orig_ev, encoding="utf-8")

    def test_verify_output_rejects_malformed_structures_without_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib, res = _create_dummy_resources(root)
            out = root / "malformed"
            fake_worker = _write_fake_worker(root / "fw.py")
            with mock.patch.object(cli, "WORKER_SCRIPT", fake_worker), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                cli.main(["--library", str(lib), "--resources", str(res), "--output", str(out)])

            report_path = out / "report.json"
            base_doc = json.loads(report_path.read_text(encoding="utf-8"))

            def _del_path(d):
                del d["paths"][core.PATH_OPTICAL]

            def _del_exec(d):
                del d["execution"][core.PATH_OPTICAL]

            def _del_rgb16_sum(d):
                del d["paths"][core.PATH_DEFAULT]["renders"]["zero"]["custom"]["rgb16_sum"]

            def _short_rgb16_sum(d):
                d["paths"][core.PATH_DEFAULT]["renders"]["zero"]["custom"]["rgb16_sum"] = [1, 2]

            def _bool_rgb16_sum(d):
                d["paths"][core.PATH_DEFAULT]["renders"]["zero"]["custom"]["rgb16_sum"] = [True, 2, 3]

            def _renders_array(d):
                d["paths"][core.PATH_DEFAULT]["renders"] = []

            def _base_array(d):
                d["paths"][core.PATH_DEFAULT]["base_tint_differences"] = []

            def _pw_null(d):
                d["paths"][core.PATH_DEFAULT]["pairwise_differences"] = None

            def _verdict_array(d):
                d["verdict"] = []

            cases = [
                ("missing_optical_path", _del_path),
                ("missing_optical_exec", _del_exec),
                ("deleted_rgb16_sum", _del_rgb16_sum),
                ("short_rgb16_sum", _short_rgb16_sum),
                ("bool_rgb16_sum", _bool_rgb16_sum),
                ("renders_as_array", _renders_array),
                ("base_as_array", _base_array),
                ("pairwise_as_null", _pw_null),
                ("verdict_as_array", _verdict_array),
            ]
            for label, mutate in cases:
                with self.subTest(malformed=label):
                    doc = copy.deepcopy(base_doc)
                    mutate(doc)
                    report_path.write_text(json.dumps(doc), encoding="utf-8")
                    v_code, _, v_err = _run_verify_cli(out)
                    self.assertEqual(v_code, core.EXIT_ERROR, f"{label} did not return exit 2")
                    self.assertIn("VERIFY ERROR:", v_err)

            # Top-level JSON array instead of object.
            report_path.write_text("[]", encoding="utf-8")
            v_code, _, v_err = _run_verify_cli(out)
            self.assertEqual(v_code, core.EXIT_ERROR)
            self.assertIn("VERIFY ERROR:", v_err)

    def test_verify_output_rejects_not_run_timeout_and_wrong_node_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # 1. NOT_RUN report produced without library/resources MUST be rejected by --verify-output!
            out_not_run = root / "not_run"
            with mock.patch("run_filter_heads.subprocess.Popen"), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                run_code = cli.main(
                    [
                        "--library",
                        str(root / "absent.dll"),
                        "--resources",
                        str(root / "absent_res"),
                        "--output",
                        str(out_not_run),
                    ]
                )
            self.assertEqual(run_code, core.EXIT_ERROR)
            v_code, _, v_err = _run_verify_cli(out_not_run)
            self.assertEqual(v_code, core.EXIT_ERROR)
            self.assertIn("NOT_RUN", v_err)

            # 2. Wrong printing node on default_minilab (silent optical fallback) -> ERROR -> rejected by --verify-output!
            lib, res = _create_dummy_resources(root)
            out_wrong_node = root / "wrong_node"
            bad_node_worker = _write_fake_worker(
                root / "fw_wrong_node.py",
                default_plus04_deltas={
                    "custom": (0, 0, 0),
                    "durst_digital_light": (0, 0, 10),
                    "edmund_optics": (0, 0, 20),
                    "thorlabs": (0, 0, 30),
                },
                default_nodes={"printing.develop.print_curves": 0.5},
            )
            with mock.patch.object(cli, "WORKER_SCRIPT", bad_node_worker), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                run_code2 = cli.main(["--library", str(lib), "--resources", str(res), "--output", str(out_wrong_node)])
            self.assertEqual(run_code2, core.EXIT_ERROR)
            v_code2, _, v_err2 = _run_verify_cli(out_wrong_node)
            self.assertEqual(v_code2, core.EXIT_ERROR)
            self.assertIn("path_proof", v_err2)

            # 3. Complete valid PASS report verifies cleanly with exit 0 and explicit PASS marking.
            out_pass = root / "valid_pass"
            pass_worker = _write_fake_worker(
                root / "fw_pass.py",
                default_plus04_deltas={
                    "custom": (0, 0, 0),
                    "durst_digital_light": (0, 0, 10),
                    "edmund_optics": (0, 0, 20),
                    "thorlabs": (0, 0, 30),
                },
            )
            with mock.patch.object(cli, "WORKER_SCRIPT", pass_worker), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                run_code3 = cli.main(["--library", str(lib), "--resources", str(res), "--output", str(out_pass)])
            self.assertEqual(run_code3, core.EXIT_PASS)
            v_code3, v_out3, v_err3 = _run_verify_cli(out_pass)
            self.assertEqual(v_code3, core.EXIT_PASS, v_err3)
            self.assertIn("VERIFY OK (report_verdict=PASS, original_criterion=PASS)", v_out3)

    def test_verify_output_rejects_tampered_evidence_render_fields_and_huge_numbers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib, res = _create_dummy_resources(root)
            out = root / "ev_tamper"
            fake_worker = _write_fake_worker(root / "fw.py")
            with mock.patch.object(cli, "WORKER_SCRIPT", fake_worker), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                cli.main(["--library", str(lib), "--resources", str(res), "--output", str(out)])

            ev_path = out / core.PATH_DEFAULT / "evidence.json"
            orig_ev_text = ev_path.read_text(encoding="utf-8")
            base_ev = json.loads(orig_ev_text)

            mutations = [
                ("path_node_ok_false", lambda d: d["renders"][0].__setitem__("path_node_ok", False), "path_node_ok"),
                ("shape_wrong", lambda d: d["renders"][0].__setitem__("shape", [4, 1, 3]), "invalid shape"),
                (
                    "printing_nodes_other_path",
                    lambda d: d["renders"][0].__setitem__("printing_nodes", ["printing.develop.print_curves"]),
                    "printing_nodes",
                ),
                ("elapsed_ms_negative", lambda d: d["renders"][0].__setitem__("elapsed_ms", -2), "elapsed_ms"),
                ("elapsed_ms_overflow", lambda d: d["renders"][0].__setitem__("elapsed_ms", 10**385), "elapsed_ms"),
                (
                    "node_times_overflow",
                    lambda d: d["renders"][0]["node_times"].__setitem__("printing.minilab", 10**385),
                    "invalid node_times",
                ),
            ]
            for label, mutate, expected_hint in mutations:
                with self.subTest(evidence_mutation=label):
                    doc = copy.deepcopy(base_ev)
                    mutate(doc)
                    ev_path.write_text(json.dumps(doc), encoding="utf-8")
                    v_code, _, v_err = _run_verify_cli(out)
                    self.assertEqual(v_code, core.EXIT_ERROR, f"{label} unexpectedly passed")
                    self.assertIn(expected_hint, v_err)
            ev_path.write_text(orig_ev_text, encoding="utf-8")

            # Confirm huge int in report.json signed_sum_rgb16 also fails cleanly without OverflowError.
            rep_path = out / "report.json"
            rep_doc = json.loads(rep_path.read_text(encoding="utf-8"))
            rep_doc["paths"][core.PATH_DEFAULT]["base_tint_differences"]["pairs"][
                "custom|durst_digital_light"
            ]["signed_sum_rgb16"] = [10**385, 0, 0]
            rep_path.write_text(json.dumps(rep_doc), encoding="utf-8")
            v_code_rep, _, v_err_rep = _run_verify_cli(out)
            self.assertEqual(v_code_rep, core.EXIT_ERROR)
            self.assertIn("VERIFY ERROR:", v_err_rep)


if __name__ == "__main__":
    unittest.main()
