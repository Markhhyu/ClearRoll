"""Source-generation tests for the CLEARROLL_RESEARCH_ARM=C GPU overlay.

Offline only: no Vulkan driver, compiler, GPU, RAW, subprocess build or
network.  Synthetic fixtures and source-level checks cover pinned digests,
exact anchors, output layout, inactive gating, timestamp-only additions and
the exclusive external output directory.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import unittest
import uuid
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import gpu_overlay
import raw_overlay

TARGET_REL = raw_overlay.SOURCE_REL.as_posix()
FINAL_CPP_SHA256 = "025e4c902c4c0a61d05258d56753edf02d0b05a6aa8bb996fddfe990b0781399"
FINAL_CPP_BYTES = 164234
INC_BYTES = 41775


def baseline_text() -> str:
    return raw_overlay.normalize_lf((ROOT / raw_overlay.SOURCE_REL).read_bytes())


def raw_text() -> str:
    text, _ = raw_overlay.build_overlay(baseline_text())
    return text


def sanitize_cpp(text: str) -> str:
    out = list(text)
    i, n = 0, len(text)
    state = "code"
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if state == "code":
            if ch == "/" and nxt in ("/", "*"):
                state = "line" if nxt == "/" else "block"
                continue
            if ch in "\"'":
                state = "string" if ch == '"' else "char"
                continue
            i += 1
        elif state == "line":
            if ch == "\n":
                state = "code"
            else:
                out[i] = " "
            i += 1
        elif state == "block":
            if ch == "*" and nxt == "/":
                out[i] = out[i + 1] = " "
                i += 2
                state = "code"
            else:
                out[i] = "\n" if ch == "\n" else " "
                i += 1
        else:
            quote = '"' if state == "string" else "'"
            if ch == "\\" and i + 1 < n:
                out[i] = "\n" if ch == "\n" else " "
                out[i + 1] = "\n" if text[i + 1] == "\n" else " "
                i += 2
                continue
            if ch == quote:
                state = "code"
            elif ch != "\n":
                out[i] = " "
            i += 1
    return "".join(out)


def check_delimiters(text: str) -> None:
    pairs = {"(": ")", "{": "}", "[": "]"}
    closing = {v: k for k, v in pairs.items()}
    stack: list[str] = []
    for index, ch in enumerate(sanitize_cpp(text)):
        if ch in pairs:
            stack.append(ch)
        elif ch in closing and (not stack or stack.pop() != closing[ch]):
            raise AssertionError(f"unbalanced {ch!r} at offset {index}")
    if stack:
        raise AssertionError(f"unclosed delimiters: {stack}")


def brace_block(text: str, start_marker: str) -> str:
    sanitized = sanitize_cpp(text)
    start = text.index(start_marker)
    open_at = sanitized.index("{", start + len(start_marker) - 1)
    depth = 0
    for index in range(open_at, len(sanitized)):
        if sanitized[index] == "{":
            depth += 1
        elif sanitized[index] == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    raise AssertionError(f"unclosed block for {start_marker!r}")


def make_fixture(base: Path, source: bytes | None = None, inc_bytes: bytes | None = None) -> Path:
    tree = base / "repo"
    script_dir = tree / "scripts" / "vulkan-study"
    script_dir.mkdir(parents=True)
    for name in ("raw_overlay.py", "gpu_overlay.py", "gpu_trace.py", "gpu_trace.inc"):
        shutil.copyfile(HERE / name, script_dir / name)
    if inc_bytes is not None:
        (script_dir / "gpu_trace.inc").write_bytes(inc_bytes)
    target = tree / raw_overlay.SOURCE_REL
    target.parent.mkdir(parents=True)
    target.write_bytes((ROOT / raw_overlay.SOURCE_REL).read_bytes() if source is None else source)
    return tree


def run_cli(tree: Path, args: list[str]):
    script = tree / "scripts" / "vulkan-study" / "gpu_overlay.py"
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("CLEARROLL_RESEARCH_ARM", None)
    env.pop("CLEARROLL_GPU_TRACE", None)
    return subprocess.run(
        [sys.executable, "-B", str(script), *args],
        cwd=str(tree),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=60,
    )


def files_under(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


@contextmanager
def scratch_dir():
    # Create a normal-permission child inside our own scripts directory.  The
    # Windows AppContainer sandbox cannot enter dirs made by tempfile.mkdtemp
    # with owner-only permissions, and this tree is the only allowed output.
    path = HERE / ("_tmp_gpu_" + uuid.uuid4().hex)
    os.mkdir(path)
    try:
        yield path
    finally:
        shutil.rmtree(path)


class OverlaySourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline = baseline_text()
        cls.raw = raw_text()
        cls.text, cls.inc, cls.raw_digest, cls.raw_audit, cls.gpu_audit = gpu_overlay.build_overlay(
            cls.baseline
        )

    def test_pins_baseline_raw_overlay_and_inc(self):
        self.assertEqual(raw_overlay.lf_sha256(self.baseline), raw_overlay.SOURCE_LF_SHA256)
        self.assertEqual(raw_overlay.lf_sha256(self.raw), gpu_overlay.RAW_OVERLAY_SHA256)
        self.assertEqual(self.raw_digest, gpu_overlay.RAW_OVERLAY_SHA256)
        inc_bytes = (HERE / "gpu_trace.inc").read_bytes()
        self.assertEqual(hashlib.sha256(inc_bytes).hexdigest(), gpu_overlay.INC_SHA256)
        self.assertNotIn(b"\r", inc_bytes)
        self.assertTrue(self.inc.endswith("\n"))

    def test_deterministic_output_and_audit(self):
        again = gpu_overlay.build_overlay(self.baseline)
        self.assertEqual(again[0], self.text)
        self.assertEqual(again[1], self.inc)
        self.assertEqual(again[3], self.raw_audit)
        self.assertEqual(again[4], self.gpu_audit)
        ids = [name for name, _, _ in gpu_overlay.REPLACEMENTS]
        self.assertEqual(self.gpu_audit, ids)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertNotIn("\r", self.text)
        data = self.text.encode("utf-8")
        self.assertEqual(len(data), FINAL_CPP_BYTES)
        self.assertEqual(hashlib.sha256(data).hexdigest(), FINAL_CPP_SHA256)
        self.assertEqual(len(self.inc.encode("utf-8")), INC_BYTES)

    def test_each_gpu_anchor_missing_or_duplicated_is_rejected(self):
        for name, old, _ in gpu_overlay.REPLACEMENTS:
            for mutated in (self.raw.replace(old, "", 1), self.raw + "\n" + old):
                with self.subTest(name=name), self.assertRaises(gpu_overlay.OverlayError) as caught:
                    gpu_overlay._apply_replacements(mutated)
                self.assertIn(name, str(caught.exception))

    def test_source_and_raw_overlay_drift_are_refused(self):
        drifted = self.baseline + "\n// drift\n"
        with self.assertRaises(gpu_overlay.OverlayError):
            gpu_overlay.build_overlay(drifted)
        # A raw_overlay output changed after the pinned stage is rejected too.
        altered = self.raw.replace("CRVK {", "CRVK  {", 1)
        with self.assertRaises(gpu_overlay.OverlayError):
            gpu_overlay.apply_gpu_replacements(altered)
        self.assertEqual(gpu_overlay.apply_gpu_replacements(self.raw)[0], self.text)

    def test_gating_is_only_arm_c_and_gpu_trace_one(self):
        self.assertIn('std::getenv("CLEARROLL_GPU_TRACE")', self.text)
        self.assertIn(
            "research_trace_active_ = research_arm_ == 'C' && gpu_trace &&",
            self.text,
        )
        self.assertIn('std::strcmp(gpu_trace, "1") == 0;', self.text)
        self.assertIn("research_trace_.configure(research_trace_active_);", self.text)
        self.assertIn("if (research_trace_active_) {\n            research_trace_.initialize(", self.text)
        self.assertIn("bool research_trace_active_ = false;", self.text)
        # Inactive instrument calls are all guarded; query pool creation lives
        # behind GpuTrace::initialize's active check.
        self.assertIn("if (!active_) return;", self.inc)
        self.assertIn("if (research_trace_.active())", self.text)
        self.assertNotIn("vkCmdWriteTimestamp(", self.text)
        self.assertNotIn("vkCreateQueryPool(", self.text)
        self.assertNotIn("vkGetQueryPoolResults(", self.text)

    def test_no_added_submissions_waits_barriers_dispatch_or_budget_changes(self):
        for token in (
            "vkQueueSubmit(",
            "vkWaitSemaphores(",
            "vkWaitForFences(",
            "vkDeviceWaitIdle(",
            "vkQueueWaitIdle(",
            "vkCmdPipelineBarrier(",
            "vkCmdDispatch(",
            "vkEndCommandBuffer(",
            "finish_batch(",
            "adapt_batch_budget(",
            "submit_timeline(",
            "wait_timeline(",
        ):
            with self.subTest(token=token):
                self.assertEqual(self.text.count(token), self.raw.count(token))
        # The instrumentation file adds no queue operations or barriers.
        for token in (
            "vkQueueSubmit(",
            "vkQueueWaitIdle(",
            "vkDeviceWaitIdle(",
            "vkWaitSemaphores(",
            "vkWaitForFences(",
            "vkCmdPipelineBarrier(",
            "vkCmdDispatch(",
            "vkCmdCopyBuffer(",
            "vkCmdFillBuffer(",
            "vkResetCommandBuffer(",
            "VK_QUERY_RESULT_WAIT_BIT",
        ):
            with self.subTest(inc_token=token):
                self.assertNotIn(token, self.inc)
        # Adaptive budget, batch constants and submit creation are untouched.
        self.assertEqual(self.raw.count("kBatchMaxDispatches"), self.text.count("kBatchMaxDispatches"))
        self.assertIn("adapt_batch_budget(submit_ms, dispatches);", self.text)
        self.assertIn("batch_started_ = Clock::now();", self.text)

    def test_timestamps_only_on_declared_stages_and_no_extra_results_wait(self):
        for token in (
            "vkCmdWriteTimestamp(command, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, batch_pool_, 0);",
            "vkCmdWriteTimestamp(command, VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT, batch_pool_, 1);",
            "VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT",
            "VK_PIPELINE_STAGE_TRANSFER_BIT",
            "VK_QUERY_TYPE_TIMESTAMP",
            "VK_QUERY_RESULT_64_BIT",
            "VK_QUERY_RESULT_WITH_AVAILABILITY_BIT",
            "VkDeviceSize(2) * sizeof(uint64_t)",
            "vkCmdResetQueryPool(",
            "vkResetQueryPool(",
            "vkGetQueryPoolResults(",
            "read_queries(",
            "kBatchQueryCapacity",
            "kTransferQueryCapacity",
            "timestamp_valid_bits",
            "timestamp_period",
        ):
            if token in ("timestamp_valid_bits", "timestamp_period"):
                continue
            with self.subTest(token=token):
                self.assertIn(token, self.inc)
        self.assertIn("properties.limits.timestampPeriod", self.inc)
        self.assertIn("timestampValidBits", self.inc)
        self.assertIn("std::isfinite(period_ns_)", self.inc)
        self.assertIn("valid_bits_ < 36", self.inc)
        self.assertIn("transfer_valid_bits_ < 36", self.inc)
        self.assertIn('cap_reason_ = "queue_timestamp_bits_zero"', self.inc)
        self.assertIn('transfer_reason_ = "transfer_queue_command_reset_unsupported"', self.inc)
        self.assertIn("if (transfer_host_reset_)", self.inc)
        self.assertEqual(self.inc.count("vkResetQueryPool("), 1)
        self.assertIn("vkCmdResetQueryPool(command, batch_pool_,", self.inc)
        self.assertIn("vkCmdResetQueryPool(command, transfer_pool_,", self.inc)
        batch_begin = brace_block(self.inc, "    void batch_begin(VkCommandBuffer command) {")
        self.assertNotIn("vkResetQueryPool(", batch_begin)
        self.assertIn("vkCmdResetQueryPool(", batch_begin)
        transfer_begin = brace_block(
            self.inc, "    void transfer_begin(size_t slot, VkCommandBuffer command,"
        )
        self.assertIn("if (transfer_host_reset_)", transfer_begin)
        self.assertIn("vkResetQueryPool(", transfer_begin)
        self.assertIn("vkCmdResetQueryPool(", transfer_begin)
        self.assertIn("hostQueryReset", self.text)
        self.assertIn("if (research_host_query_reset_enabled) enabled.hostQueryReset = VK_TRUE;", self.text)
        self.assertIn("research_host_query_reset_supported_ =", self.text)
        self.assertIn("VK_EXT_calibrated_timestamps", self.text)
        self.assertIn("VK_KHR_calibrated_timestamps", self.text)
        self.assertIn("VK_EXT_calibrated_timestamps", self.inc)
        self.assertIn("VK_KHR_calibrated_timestamps", self.inc)
        self.assertIn("vkGetCalibratedTimestampsKHR", self.inc)
        self.assertIn("vkGetCalibratedTimestampsEXT", self.inc)
        self.assertIn("QueryPerformanceFrequency", self.inc)
        self.assertIn("max_deviation", self.inc)
        self.assertIn("host_frequency", self.inc)
        self.assertIn('cal_host_domain_ = "qpc";', self.inc)
        self.assertIn("query_capacity_exceeded", self.inc)
        self.assertIn("query_results_failed", self.inc)
        self.assertIn("query_unavailable", self.inc)
        self.assertIn("if (availability == 0)", self.inc)
        self.assertNotIn("availability != 1", self.inc)
        self.assertIn('note_transfer("upload", uint64_t(lut->bytes))', self.text)
        for forbidden in (
            "VK_KHR_push_descriptor",
            "vkCmdPushDescriptorSetKHR",
            "vkCmdPushDescriptorSet2",
            "vkCmdPushDescriptorSetWithTemplate",
        ):
            self.assertNotIn(forbidden, self.text + self.inc)

    def test_crgpu_lines_only_from_device_heap_capacity_snapshot(self):
        fn = self.text.index("uint64_t device_heap_capacity_bytes() const override {")
        guard = self.text.index("if (research_arm_) {", fn)
        crvk = self.text.index('"CRVK {', fn)
        crgpu = self.text.index("research_trace_.emit_snapshot();", fn)
        early = self.text.index(
            "if (properties_.deviceType != VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU) return 0;", fn
        )
        self.assertLess(fn, guard)
        self.assertLess(guard, crvk)
        self.assertLess(crvk, crgpu)
        self.assertLess(crgpu, early)
        self.assertEqual(self.text.count("CRVK"), 1)
        self.assertNotIn("CRGPU", self.text)
        self.assertEqual(self.text.count("emit_snapshot"), 1)
        stats = brace_block(self.text, "    PoolStats pool_stats() const override {")
        self.assertNotIn("CRVK", stats)
        self.assertNotIn("CRGPU", stats)
        self.assertNotIn("fprintf", stats)
        self.assertNotIn("fflush", stats)
        self.assertNotIn("research_trace_", stats)
        # All CRGPU formatting is inside emit_snapshot, which has no file I/O.
        emit = self.inc.index("    void emit_snapshot() {")
        private = self.inc.index("private:", emit)
        self.assertEqual(self.inc[emit:private].count("fprintf"), self.inc.count("fprintf"))
        self.assertIn('"CRGPU {\\"t\\":\\"snap\\"', self.inc)
        self.assertIn('"CRGPU {\\"t\\":\\"sub\\"', self.inc)
        self.assertIn('"CRGPU {\\"t\\":\\"ker\\"', self.inc)
        for forbidden in ("fopen", "ifstream", "ofstream", "fstream", "fwrite", "std::flush", "::flush"):
            self.assertNotIn(forbidden, self.inc)
        self.assertTrue(self.inc.isascii())

    def test_crkv_unchanged_and_both_prefixes_emitted(self):
        start = self.text.index('"CRVK {')
        end = self.text.index(");", start)
        raw_start = self.raw.index('"CRVK {')
        raw_end = self.raw.index(");", raw_start)
        self.assertIn('CRVK {\\"arm\\":\\"%c\\"', self.text[start:end])
        self.assertEqual(self.text[start:end], self.raw[raw_start:raw_end])
        after = self.text.index("std::fflush(stderr);", end - 100)
        self.assertLess(after, self.text.index("research_trace_.emit_snapshot();", after))
        self.assertIn("std::fflush(stderr);", self.inc[self.inc.index("void emit_snapshot") :])

    def test_capture_abandon_publish_keeps_adaptation_timing(self):
        finish = brace_block(self.text, "    bool finish_batch(std::string& error) {")
        capture_at = finish.index("research_trace_.batch_capture(")
        abandon_at = finish.index("abandon();", capture_at)
        adapt_at = finish.index("adapt_batch_budget(submit_ms, dispatches);")
        publish_at = finish.index("research_trace_.batch_publish();")
        self.assertLess(capture_at, abandon_at)
        self.assertLess(abandon_at, adapt_at)
        self.assertLess(adapt_at, publish_at)
        abandon = brace_block(finish, "        auto abandon = [&]() {")
        self.assertNotIn("research_trace_", abandon)
        self.assertGreaterEqual(finish.count("batch_abandon"), 4)
        # Transfer retire publishes only after the existing readback copy.
        start = self.text.index("        auto retire = [&](TransferSlot& slot) {")
        end = self.text.index("        auto submit_chunk = [&](TransferSlot& slot", start)
        retire = self.text[start:end]
        self.assertLess(
            retire.index("std::memcpy(static_cast<unsigned char*>(readback)"),
            retire.index("research_trace_.transfer_retired("),
        )

    def test_delimiters_preprocessor_and_ascii_are_balanced(self):
        check_delimiters(self.text)
        check_delimiters(self.inc)
        raw_overlay._check_preprocessor_balance(self.text)
        raw_overlay._check_preprocessor_balance(self.inc)
        self.assertTrue(self.inc.isascii())

    def test_validation_rejects_mutated_generated_outputs(self):
        with self.assertRaises(gpu_overlay.OverlayError):
            gpu_overlay.validate_output(self.text + "VK_KHR_push_descriptor\n", self.raw, self.inc)
        with self.assertRaises(gpu_overlay.OverlayError):
            gpu_overlay.validate_output(self.text.replace("emit_snapshot", "x"), self.raw, self.inc)
        with self.assertRaises(gpu_overlay.OverlayError):
            gpu_overlay.validate_output(
                self.text,
                self.raw,
                self.inc.replace(
                    'std::fprintf(stderr,\n            "CRGPU {\\"t\\":\\"snap\\"',
                    'std::fprintf(stderr,\n            "X"',
                ),
            )
        # An extra queue submit or barrier in the cpp is refused.
        with self.assertRaises(gpu_overlay.OverlayError):
            gpu_overlay.validate_output(
                self.text.replace(
                    "research_trace_.emit_snapshot();",
                    "research_trace_.emit_snapshot(); vkQueueWaitIdle(queue_);",
                    1,
                ),
                self.raw,
                self.inc,
            )
        # Moving the snapshot call into pool_stats is refused.
        with self.assertRaises(gpu_overlay.OverlayError):
            gpu_overlay.validate_output(
                self.text.replace(
                    "if (research_trace_.active()) research_trace_.emit_snapshot();", "", 1
                ).replace(
                    "        PoolStats out;\n",
                    "        PoolStats out; research_trace_.emit_snapshot();\n",
                    1,
                ),
                self.raw,
                self.inc,
            )

    def test_trace_activation_and_no_io_in_inc(self):
        self.assertNotIn("CLEARROLL_GPU_TRACE", self.raw)
        self.assertEqual(self.text.count("CLEARROLL_GPU_TRACE"), 1)
        self.assertNotIn("CRGPU", self.raw)
        self.assertNotIn("gpu_trace.inc", self.raw)
        self.assertIn("emit_snapshot", self.inc)
        self.assertEqual(self.text.count("fprintf"), self.raw.count("fprintf"))


class OverlayCliTests(unittest.TestCase):
    def test_cli_writes_engine_relative_files_and_deterministic_report(self):
        with scratch_dir() as tmp:
            base = Path(tmp)
            tree = make_fixture(base)
            out1 = base / "out1"
            result = run_cli(tree, ["--output", str(out1)])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            report = json.loads(result.stdout)
            self.assertEqual(report["source"], TARGET_REL)
            self.assertEqual(report["source_lf_sha256"], raw_overlay.SOURCE_LF_SHA256)
            self.assertEqual(report["raw_overlay"]["output_sha256"], gpu_overlay.RAW_OVERLAY_SHA256)
            self.assertEqual(report["layout"], "engine")
            self.assertEqual(
                [item["path"] for item in report["files"]],
                ["src/gpu/vulkan_gpu.cpp", "src/gpu/gpu_trace.inc"],
            )
            self.assertEqual(
                files_under(out1),
                ["src/gpu/gpu_trace.inc", "src/gpu/vulkan_gpu.cpp"],
            )
            self.assertNotIn(str(base), result.stdout + result.stderr)
            self.assertNotIn("engine/", json.dumps(report["files"]))
            cpp = (out1 / "src/gpu/vulkan_gpu.cpp").read_bytes()
            inc = (out1 / "src/gpu/gpu_trace.inc").read_bytes()
            self.assertEqual(hashlib.sha256(cpp).hexdigest(), FINAL_CPP_SHA256)
            self.assertEqual(report["files"][0]["sha256"], FINAL_CPP_SHA256)
            self.assertEqual(report["files"][1]["sha256"], hashlib.sha256(inc).hexdigest())
            self.assertEqual(inc, (HERE / "gpu_trace.inc").read_bytes())
            # Second run in a new directory produces identical bytes/report.
            out2 = base / "out2"
            second = run_cli(tree, ["--output", str(out2)])
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertEqual(second.stdout, result.stdout)
            self.assertEqual((out2 / "src/gpu/vulkan_gpu.cpp").read_bytes(), cpp)
            self.assertEqual((out2 / "src/gpu/gpu_trace.inc").read_bytes(), inc)

    def test_cli_refuses_existing_or_inside_output_and_echoes_no_path(self):
        with scratch_dir() as tmp:
            base = Path(tmp)
            tree = make_fixture(base)
            existing = base / "existing"
            existing.mkdir()
            result = run_cli(tree, ["--output", str(existing)])
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, "")
            self.assertIn("already exists", result.stderr)
            self.assertNotIn(str(base), result.stderr)
            self.assertEqual(files_under(existing), [])
            inside = tree / "output"
            result = run_cli(tree, ["--output", str(inside)])
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, "")
            self.assertIn("outside", result.stderr)
            self.assertNotIn(str(base), result.stderr)
            self.assertFalse(inside.exists())

    def test_cli_refuses_drifted_source_and_inc(self):
        with scratch_dir() as tmp:
            base = Path(tmp)
            tree = make_fixture(base)
            source = tree / raw_overlay.SOURCE_REL
            source.write_bytes(source.read_bytes() + b"\n// drift\n")
            out = base / "out"
            result = run_cli(tree, ["--output", str(out)])
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, "")
            self.assertIn("drifted", result.stderr)
            self.assertNotIn(str(base), result.stderr)
            self.assertFalse(out.exists())

        with scratch_dir() as tmp:
            base = Path(tmp)
            inc = (HERE / "gpu_trace.inc").read_bytes() + b"\n// drift\n"
            tree = make_fixture(base, inc_bytes=inc)
            out = base / "out"
            result = run_cli(tree, ["--output", str(out)])
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, "")
            self.assertIn("drifted", result.stderr)
            self.assertNotIn(str(base), result.stderr)
            self.assertFalse(out.exists())

    def test_cli_refuses_missing_source_and_missing_parent(self):
        with scratch_dir() as tmp:
            base = Path(tmp)
            tree = make_fixture(base)
            (tree / raw_overlay.SOURCE_REL).unlink()
            result = run_cli(tree, ["--output", str(base / "out")])
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, "")
            self.assertIn("missing baseline source", result.stderr)
            self.assertNotIn(str(base), result.stderr)
        with scratch_dir() as tmp:
            base = Path(tmp)
            tree = make_fixture(base)
            result = run_cli(tree, ["--output", str(base / "missing" / "out")])
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, "")
            self.assertIn("cannot create", result.stderr)
            self.assertNotIn(str(base), result.stderr)
            self.assertFalse((base / "missing").exists())

    def test_inc_is_required_and_pinned(self):
        with scratch_dir() as tmp:
            base = Path(tmp)
            tree = make_fixture(base)
            (tree / "scripts" / "vulkan-study" / "gpu_trace.inc").unlink()
            result = run_cli(tree, ["--output", str(base / "out")])
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, "")
            self.assertIn("gpu_trace.inc", result.stderr)
            self.assertNotIn(str(base), result.stderr)


if __name__ == "__main__":
    unittest.main()
