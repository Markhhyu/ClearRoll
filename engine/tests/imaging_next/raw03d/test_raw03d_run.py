"""CPU tests for RAW-03D driver helpers, receipts, chunk files and zero arms."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

import raw03d_run as run


def make_receipt(*, op="A", pv=2, width=2, height=2, adjustments=None,
                 stage_enabled=True, first_only=True, stages=None,
                 chunk_rows=256, stage_readback=False, first_preview=False,
                 proof_long_edge=0):
    adj = {"enabled": True, "exposure": 0.0, "contrast": 0.0, "brightness": 0.0,
           "highlights": 0.0, "shadows": 0.0, "blackPoint": 0.0, "whitePoint": 0.0,
           "saturation": 0.0, "temperature": 0.0, "tint": 0.0}
    if adjustments:
        adj.update(adjustments)
    return {
        "probe": "raw03d", "host_kind": "probe", "arm_requested": op,
        "arm_effective": op, "raw03d_op": op, "campaign_kind": "quality_only",
        "timing_claims_allowed": False,
        "grade_kernel": "spk_view_grade_linear" if pv == 2 else "spk_view_grade_float",
        "process_version": pv, "working_linear": pv == 2,
        "adjustments": adj, "print_w": width, "print_h": height,
        "stage_dump": stage_enabled, "first_only": bool(first_only and stage_enabled),
        "stages": list(stages or ["linear_in", "grade", "convert", "out16"]),
        "chunk_rows": chunk_rows if stage_enabled else 256,
        "stage_readback": stage_readback, "first_preview": first_preview,
        "proof_long_edge": proof_long_edge,
    }


def write_stage_files(stage_dir: Path, *, width=2, height=2, chunk_rows=1,
                      prefix="", out16_channels=3):
    stage_dir.mkdir(parents=True, exist_ok=True)
    for stage in ("linear_in", "grade", "convert"):
        name = f"{prefix}{stage}"
        data = np.zeros((height, width, 3), dtype="<f4").tobytes()
        (stage_dir / f"{name}.f32").write_bytes(data)
        rows = min(chunk_rows, height)
        meta = {"stage": stage, "width": width, "height": height, "channels": 3,
                "dtype": "float32", "chunk_rows": rows,
                "chunks": (height + rows - 1) // rows,
                "bytes": len(data)}
        (stage_dir / f"{name}.json").write_text(json.dumps(meta), encoding="utf-8")
    name = f"{prefix}out16"
    data = np.zeros((height, width, out16_channels), dtype="<u2").tobytes()
    (stage_dir / f"{name}.u16").write_bytes(data)
    rows = min(chunk_rows, height)
    row_bytes = width * out16_channels * 2
    if row_bytes % 4 != 0 and rows % 2 != 0 and rows < height:
        rows += 1
    meta = {"stage": "out16", "width": width, "height": height, "channels": out16_channels,
            "bits": 16, "dtype": "uint16", "chunk_rows": rows,
            "chunks": (height + rows - 1) // rows,
            "bytes": len(data), "target_cctf_mode": 0}
    (stage_dir / f"{name}.json").write_text(json.dumps(meta), encoding="utf-8")


class RunTest(unittest.TestCase):
    def test_constants_and_sequence(self):
        self.assertEqual(run.CPU_WINDOW_MS, 50)
        self.assertEqual(run.SYNC_SCHEDULE, "synchronous-1M")
        seq = run.normalize_sequence({"sequence": ["preview", "proof", "preview", "export", "export"]})
        self.assertEqual([s["method"] for s in seq],
                         ["render_view", "render_proof", "render_view",
                          "export_frame", "export_frame"])
        self.assertEqual(run.expected_readback_flags(seq, True),
                         [True, False, False, False, False])
        self.assertEqual(run.expected_readback_flags(seq, False),
                         [True, True, True, True, True])

    def test_child_env_first_only_and_chunk(self):
        with tempfile.TemporaryDirectory(prefix="raw03d-env-") as tmp:
            work = Path(tmp)
            env = run.child_env(work, gate_run="r", op="D2", stage=work / "stage",
                                receipt=work / "receipt.jsonl", heaps=work / "h.log",
                                stages_log=work / "s.log", first_only=True,
                                stages=["linear_in", "grade", "out16"],
                                chunk_rows=128, run_label="shot1",
                                extra_env={"RAW03D_FIRST_ONLY": "1"})
            self.assertEqual(env["RAW03D_OP"], "D2")
            self.assertEqual(env["RAW03D_DUMP_DIR"], str(work / "stage"))
            self.assertEqual(env["RAW03D_STAGES"], "linear_in,grade,out16")
            self.assertEqual(env["RAW03D_CHUNK_ROWS"], "128")
            self.assertEqual(env["RAW03D_RUN"], "shot1")
            self.assertEqual(env["RAW03D_FIRST_ONLY"], "1")
            self.assertEqual(env["RAW03A_RECEIPT"], str(work / "receipt.jsonl"))
            self.assertEqual(env["SPEKTRAFILM_VULKAN_SYNC_DISPATCH"], "1")
            self.assertEqual(env["SPEKTRAFILM_VULKAN_BATCH_BUDGET_PX"], "1000000")
            self.assertNotIn("RAW03A_STAGE_DIR", env)
            env2 = run.child_env(work, gate_run="r", op=None, stage=None,
                                 receipt=None, heaps=None, stages_log=None)
            self.assertNotIn("RAW03D_OP", env2)
            self.assertNotIn("RAW03D_DUMP_DIR", env2)
            self.assertEqual(env2["SPEKTRAFILM_VULKAN_SYNC_DISPATCH"], "1")
            self.assertEqual(env2["SPEKTRAFILM_VULKAN_BATCH_BUDGET_PX"], "1000000")
            self.assertTrue(run.has_sync_dispatch_marker(b"vulkan dispatch: sync\n"))
            self.assertFalse(run.has_sync_dispatch_marker(b"vulkan dispatch: batched\n"))

    def test_validate_stage_files(self):
        with tempfile.TemporaryDirectory(prefix="raw03d-stages-") as tmp:
            stage = Path(tmp) / "stage"
            write_stage_files(stage)
            result = run.validate_stage_files(
                stage, ["linear_in", "grade", "convert", "out16"], 2, 2, 1)
            self.assertEqual(result["stage_count"], 4)
            self.assertEqual(result["stages"]["out16"]["channels"], 3)
            with self.assertRaises(RuntimeError):
                run.validate_stage_files(stage, ["linear_in", "grade"], 2, 2, 1)
            with self.assertRaises(RuntimeError):
                run.validate_stage_files(stage, ["linear_in", "grade", "convert", "out16"], 3, 2, 1)
            meta = json.loads((stage / "linear_in.json").read_text(encoding="utf-8"))
            meta["chunk_rows"] = 2
            (stage / "linear_in.json").write_text(json.dumps(meta), encoding="utf-8")
            with self.assertRaises(RuntimeError):
                run.validate_stage_files(stage, ["linear_in", "grade", "convert", "out16"], 2, 2, 1)

    def test_validate_stage_files_prefix_and_odd_boundary(self):
        with tempfile.TemporaryDirectory(prefix="raw03d-stages-prefix-") as tmp:
            stage = Path(tmp) / "stage"
            write_stage_files(stage, prefix="shot1_")
            result = run.validate_stage_files(
                stage, ["linear_in", "grade", "convert", "out16"], 2, 2, 1)
            self.assertEqual(result["stage_count"], 4)
            (stage / "shot1_linear_in.f32").rename(stage / "linear_in.f32")
            with self.assertRaises(RuntimeError):
                run.validate_stage_files(
                    stage, ["linear_in", "grade", "convert", "out16"], 2, 2, 1)
        with tempfile.TemporaryDirectory(prefix="raw03d-stages-odd-") as tmp:
            for requested in (1, 3):
                stage = Path(tmp) / f"stage{requested}"
                write_stage_files(stage, width=3, height=3, chunk_rows=requested)
                meta = json.loads((stage / "out16.json").read_text(encoding="utf-8"))
                self.assertLessEqual(meta["chunk_rows"], 3)
                expected_out_rows = 2 if requested == 1 else 3
                self.assertEqual(meta["chunk_rows"], expected_out_rows)
                result = run.validate_stage_files(
                    stage, ["linear_in", "grade", "convert", "out16"], 3, 3, requested)
                self.assertEqual(result["stage_count"], 4)

    def test_validate_receipts_first_only_and_compat(self):
        seq = run.normalize_sequence({"sequence": ["preview", "proof", "preview", "export", "export"]})
        adj = make_receipt()["adjustments"]
        lines = []
        for idx, item in enumerate(seq):
            first_preview = idx == 0
            proof_edge = 2 if item["method"] == "render_proof" else 0
            lines.append(make_receipt(
                stage_readback=first_preview, first_preview=first_preview,
                proof_long_edge=proof_edge))
        problems = run.validate_receipt_lines(
            lines, expected_op="A", sequence=seq, process_version=2,
            adjustments=adj, first_view={"width": 2, "height": 2},
            stage_enabled=True, first_only=True,
            stages=["linear_in", "grade", "convert", "out16"], chunk_rows=256)
        self.assertEqual(problems, [])
        # Later receipt must keep compatibility fields but stage_readback false.
        bad = [dict(line) for line in lines]
        bad[1]["stage_readback"] = True
        problems = run.validate_receipt_lines(
            bad, expected_op="A", sequence=seq, process_version=2,
            adjustments=adj, first_view={"width": 2, "height": 2},
            stage_enabled=True, first_only=True,
            stages=["linear_in", "grade", "convert", "out16"], chunk_rows=256)
        self.assertTrue(any("stage_readback" in p for p in problems))
        # Non-first-only: every call reads back, proof 8-bit still has a receipt.
        lines2 = []
        for idx, item in enumerate(seq):
            lines2.append(make_receipt(
                first_only=False, stage_readback=True, first_preview=False,
                proof_long_edge=2 if item["method"] == "render_proof" else 0))
        problems = run.validate_receipt_lines(
            lines2, expected_op="A", sequence=seq, process_version=2,
            adjustments=adj, first_view={"width": 2, "height": 2},
            stage_enabled=True, first_only=False,
            stages=["linear_in", "grade", "convert", "out16"], chunk_rows=256)
        self.assertEqual(problems, [])
        # Stage dump disabled: compatible receipt, no readback.
        lines3 = [make_receipt(stage_enabled=False, first_only=False,
                               stage_readback=False, first_preview=False,
                               proof_long_edge=2 if item["method"] == "render_proof" else 0)
                  for item in seq]
        problems = run.validate_receipt_lines(
            lines3, expected_op="A", sequence=seq, process_version=2,
            adjustments=adj, first_view={"width": 2, "height": 2},
            stage_enabled=False, first_only=False,
            stages=["linear_in", "grade", "convert", "out16"], chunk_rows=256)
        self.assertEqual(problems, [])
        # Stage-disabled receipts always expect default stages, even if the
        # caller passes a different stage list.
        problems = run.validate_receipt_lines(
            lines3, expected_op="A", sequence=seq, process_version=2,
            adjustments=adj, first_view={"width": 2, "height": 2},
            stage_enabled=False, first_only=False,
            stages=["linear_in"], chunk_rows=256)
        self.assertEqual(problems, [])
        # PV1 A isolation.
        seq_pv1 = run.normalize_sequence({"sequence": ["preview", "export"]})
        lines4 = [make_receipt(pv=1, stage_enabled=False, first_only=False,
                               stage_readback=False, first_preview=False)
                  for _ in seq_pv1]
        problems = run.validate_receipt_lines(
            lines4, expected_op="A", sequence=seq_pv1, process_version=1,
            adjustments=adj, first_view={"width": 2, "height": 2},
            stage_enabled=False, first_only=False,
            stages=["linear_in", "grade", "convert", "out16"], chunk_rows=256)
        self.assertEqual(problems, [])

    def test_receipt_print_dims_per_surface(self):
        seq = run.normalize_sequence({"sequence": ["preview", "export"]})
        adj = make_receipt()["adjustments"]
        lines = [make_receipt(width=8, height=8, stage_enabled=False,
                              first_only=False, stage_readback=False,
                              first_preview=False) for _ in seq]
        problems = run.validate_receipt_lines(
            lines, expected_op="A", sequence=seq, process_version=2,
            adjustments=adj, first_view={"width": 4, "height": 4},
            stage_enabled=False, first_only=False,
            stages=["linear_in", "grade", "convert", "out16"], chunk_rows=256,
            expected_print={"width": 8, "height": 8})
        self.assertEqual(problems, [])
        problems = run.validate_receipt_lines(
            lines, expected_op="A", sequence=seq, process_version=2,
            adjustments=adj, first_view={"width": 4, "height": 4},
            stage_enabled=False, first_only=False,
            stages=["linear_in", "grade", "convert", "out16"], chunk_rows=256,
            expected_print={"width": 4, "height": 4})
        self.assertTrue(any("print size" in p for p in problems))

    def test_all_error_runs_inject_target_env(self):
        import raw03d_plan as planmod
        plan = planmod.synthetic_plan()
        errors = [r for r in plan["runs"] if r["expect_error"]]
        self.assertEqual(len(errors), 12)
        seen = set()
        with tempfile.TemporaryDirectory(prefix="raw03d-error-env-") as tmp:
            work = Path(tmp)
            for item in errors:
                label = item["label"]
                stage = work / label / "stage" if item["stage"] else None
                env = run.child_env(
                    work / label, gate_run="r",
                    op=(None if item["op"] == "default" else item["op"]),
                    stage=stage, receipt=None, heaps=None, stages_log=None,
                    first_only=item["first_only"], stages=item["stages"],
                    chunk_rows=item["chunk_rows"], run_label=label,
                    extra_env=item.get("extra_env"))
                if label == "probe_bad_op_empty":
                    pass
                if label == "probe_bad_op_empty":
                    self.assertEqual(env.get("RAW03D_OP"), ""); seen.add("op")
                elif label in ("probe_bad_op_C", "probe_bad_op_D",
                               "probe_bad_op_D3", "probe_bad_op_lower_d2"):
                    self.assertEqual(env.get("RAW03D_OP"), item["op"]); seen.add("op")
                elif label in ("probe_D2_pv1_error", "probe_D2_kneg_error"):
                    self.assertEqual(env.get("RAW03D_OP"), "D2"); seen.add("op")
                elif label == "probe_stage_unknown":
                    self.assertEqual(env.get("RAW03D_STAGES"), "bogus"); seen.add("stages")
                elif label == "probe_stage_empty":
                    self.assertEqual(env.get("RAW03D_STAGES"), ""); seen.add("stages")
                elif label == "probe_chunk_zero":
                    self.assertEqual(env.get("RAW03D_CHUNK_ROWS"), "0"); seen.add("chunk")
                elif label == "probe_dump_pv1_error":
                    self.assertIn("RAW03D_DUMP_DIR", env); seen.add("dump")
                elif label == "probe_first_only_invalid":
                    self.assertEqual(env.get("RAW03D_FIRST_ONLY"), "2"); seen.add("first_only")
            self.assertEqual(seen, {"op", "stages", "chunk", "dump", "first_only"})

    def test_analysis_runs_after_watch_finish(self):
        source = Path(run.__file__).read_text(encoding="utf-8")
        self.assertGreater(source.index("analysis = analyze.trace_run(stage)"),
                           source.index("watch.finish(empty)"))
        self.assertIn("missing vulkan dispatch: sync", source)
        self.assertIn("first preview must use full frame", source)
        self.assertIn("first preview is not full frame", source)
        self.assertIn('watch.tick("startup")', source)
        self.assertIn('"skipped": "aborted"', source)

    def test_compare_plan_pairs(self):
        with tempfile.TemporaryDirectory(prefix="raw03d-pairs-") as tmp:
            out = Path(tmp)
            for label in ("control", "probe"):
                (out / label).mkdir()
                data = np.array([[[1, 2, 3, 65535]]], dtype="<u2").tobytes()
                (out / label / "view.u16").write_bytes(data)
            plan = {"zero_pairs": [{"control": "control", "probe": "probe",
                                    "fixture": "x", "recipe": "zero", "expect_exact": True}],
                    "exact_pairs": []}
            result = run.compare_plan_pairs(plan, out)
            self.assertTrue(result["ok"])
            self.assertTrue(result["pairs"][0]["exact"])
            data = np.array([[[1, 2, 4, 65535]]], dtype="<u2").tobytes()
            (out / "probe" / "view.u16").write_bytes(data)
            result = run.compare_plan_pairs(plan, out)
            self.assertFalse(result["ok"])
            self.assertEqual(result["pairs"][0]["total_differing_channels"], 1)

    def test_binding_compute_and_verify(self):
        with tempfile.TemporaryDirectory(prefix="raw03d-bind-") as tmp:
            root = Path(tmp)
            exe = root / "host.exe"
            exe.write_bytes(b"host")
            resources = root / "resources"
            (resources / "vulkan").mkdir(parents=True)
            (resources / "vulkan" / "spk_view_grade_linear.spv").write_bytes(b"spv")
            (resources / "a.txt").write_text("a", encoding="utf-8")
            tree = root / "src"
            for rel in ("engine/src/pipeline/view_process.cpp",
                        "engine/src/pipeline/raw03d_tap.hpp",
                        "engine/src/shaders/shared/layer2_linear.slang",
                        "engine/src/shaders/vulkan/spk_view_grade_linear.comp",
                        "engine/src/gpu/vulkan_gpu.cpp",
                        "engine/src/pipeline/engine.cpp"):
                path = tree / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(rel, encoding="utf-8")
            binding = run.compute_binding(exe, resources, tree)
            self.assertEqual(binding["schema"], "raw03d-binding-v1")
            self.assertEqual(binding["resources"]["files"], 2)
            self.assertIn("engine/src/pipeline/raw03d_tap.hpp", binding["source"]["files"])
            out = root / "binding.json"
            out.write_text(json.dumps(binding), encoding="utf-8")
            cfg = {"name": "probe", "exe": str(exe), "resources": str(resources),
                   "binding": str(out)}
            verified = run.verify_binding(cfg)
            self.assertTrue(verified["binding"])
            (resources / "a.txt").write_text("b", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                run.verify_binding(cfg)


if __name__ == "__main__":
    unittest.main()
