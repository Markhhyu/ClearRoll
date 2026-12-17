"""Independent acceptance and rejection tests for GPU6-R (gpu_overlay & gpu_trace).

Offline synthetic tests only: no Vulkan driver, compiler, GPU, RAW files or
network access.  Covers frozen Round 1 criteria across clocks/timestamps,
Vulkan synchronization & non-intrusiveness, evidence integrity, performance
attribution, privacy/overlay isolation, and CI invariants.

By default imports modules from the sibling ``scripts/vulkan-study`` directory.
Set ``CLEARROLL_GPU_STUDY_ROOT`` to a repository root to evaluate an archived
tree without modifying the current checkout.
"""

from __future__ import annotations

import copy
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
STUDY_ROOT = Path(os.environ.get("CLEARROLL_GPU_STUDY_ROOT", HERE.parents[1])).resolve()
STUDY_DIR = STUDY_ROOT / "scripts" / "vulkan-study"
if str(STUDY_DIR) not in sys.path:
    sys.path.insert(0, str(STUDY_DIR))

gpu_overlay = importlib.import_module("gpu_overlay")
gpu_trace = importlib.import_module("gpu_trace")
raw_overlay = importlib.import_module("raw_overlay")
raw_pairs = importlib.import_module("raw_pairs")

API_12 = (1 << 22) | (2 << 12)
_DEFAULT = object()


def baseline_cpp() -> str:
    return raw_overlay.normalize_lf((STUDY_ROOT / raw_overlay.SOURCE_REL).read_bytes())


def make_fixture(base: Path, *, cpp_bytes: bytes | None = None, inc_bytes: bytes | None = None) -> Path:
    tree = base / "repo"
    script_dir = tree / "scripts" / "vulkan-study"
    script_dir.mkdir(parents=True)
    for name in ("raw_overlay.py", "gpu_overlay.py", "gpu_trace.inc"):
        src = STUDY_DIR / name
        dst = script_dir / name
        if name == "gpu_trace.inc" and inc_bytes is not None:
            dst.write_bytes(inc_bytes)
        else:
            shutil.copyfile(src, dst)
    target = tree / raw_overlay.SOURCE_REL
    target.parent.mkdir(parents=True)
    target.write_bytes(
        (STUDY_ROOT / raw_overlay.SOURCE_REL).read_bytes() if cpp_bytes is None else cpp_bytes
    )
    return tree


def run_overlay_cli(tree: Path, args: list[str], cwd: Path | None = None):
    script = tree / "scripts" / "vulkan-study" / "gpu_overlay.py"
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("CLEARROLL_RESEARCH_ARM", None)
    env.pop("CLEARROLL_GPU_TRACE", None)
    return subprocess.run(
        [sys.executable, "-B", str(script), *args],
        cwd=str(cwd or tree),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=60,
    )


def make_dir_link(link: Path, target: Path) -> bool:
    try:
        os.symlink(target, link, target_is_directory=True)
        return True
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt":
        finished = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        return finished.returncode == 0 and link.exists()
    return False


def brace_block(text: str, marker: str) -> str:
    start = text.index(marker)
    open_at = text.index("{", start)
    depth = 0
    for idx in range(open_at, len(text)):
        if text[idx] == "{":
            depth += 1
        elif text[idx] == "}":
            depth -= 1
            if depth == 0:
                return text[start : idx + 1]
    raise AssertionError(f"unclosed block for {marker!r}")


def make_counters(dispatches: int = 2, submits: int = 1, **overrides) -> dict:
    row = {
        "arm": "C",
        "loader": API_12,
        "api": API_12,
        "device_api": API_12,
        "vendor": 0x10DE,
        "device": 0x1234,
        "driver": 1,
        "feature": 0,
        "limit": 0,
        "entry": 0,
        "enabled": 0,
        "pools": 1,
        "allocs": dispatches,
        "updates": dispatches,
        "binds": dispatches,
        "pushes": 0,
        "dispatches": dispatches,
        "submits": submits,
        "max_bindings": 8,
        "layouts": 5,
        "push_layouts": 0,
        "resets": 1,
    }
    row.update(overrides)
    return row


def make_cap(**overrides) -> dict:
    cap = {
        "status": "ok",
        "reason": "",
        "queue_family": 0,
        "queue_valid_bits": 64,
        "transfer_family": 1,
        "transfer_valid_bits": 64,
        "period_ns": 1.0,
        "query_capacity": 512,
        "compute_supported": True,
        "transfer_supported": True,
        "transfer_reason": "",
    }
    cap.update(overrides)
    return cap


def make_cal(**overrides) -> dict:
    cal = {
        "status": "ok",
        "reason": "",
        "host_domain": "qpc",
        "device_domain": "device_timestamp",
        "host_frequency_hz": 10_000_000.0,
        "samples": 4,
        "max_deviation_ns": 25.0,
        "device_time": 1000,
        "host_time": 2000,
    }
    cal.update(overrides)
    return cal


def make_xfer(**overrides) -> dict:
    xfer = {kind: {"ops": 0, "bytes": 0} for kind in ("upload", "readback", "fill", "copy")}
    xfer.update(overrides)
    return xfer


def make_sub(
    bid: int = 0,
    kind: str = "compute",
    queue: str = "compute",
    dispatches: int = 1,
    threads: int = 128,
    mixed: bool = False,
    xfer: dict | None = None,
    cpu: dict | None = None,
    gpu=_DEFAULT,
) -> dict:
    if cpu is None:
        cpu = {"submit_ns": 100, "wait_ns": 900, "start_ns": 1000, "end_ns": 2000}
    if gpu is _DEFAULT:
        gpu = {"start_tick": 100, "end_tick": 300, "queries": 2 + 2 * dispatches}
    return {
        "t": "sub",
        "i": 0,
        "bid": bid,
        "kind": kind,
        "queue": queue,
        "dispatches": dispatches,
        "threads": threads,
        "mixed": mixed,
        "xfer": make_xfer() if xfer is None else xfer,
        "cpu": cpu,
        "gpu": gpu,
    }


def make_ker(
    bid: int = 0,
    name: str = "spk_mul",
    threads: int = 128,
    groups: int = 1,
    gpu=_DEFAULT,
    qstart: int = 2,
) -> dict:
    if gpu is _DEFAULT:
        gpu = {"start_tick": 120, "end_tick": 220, "qstart": qstart, "qend": qstart + 1}
    return {
        "t": "ker",
        "i": 0,
        "bid": bid,
        "name": name,
        "threads": threads,
        "groups": groups,
        "gpu": gpu,
    }


def make_snapshot(
    counters: dict,
    events: list[dict],
    *,
    cap: dict | None = None,
    cal: dict | None = None,
    err: str = "",
    totals: dict | None = None,
    seq: int = 1,
    version: int = 1,
) -> list[dict]:
    if totals is None:
        totals = {
            "dispatches": counters["dispatches"],
            "submits": counters["submits"],
            "queries": sum(
                ev["gpu"]["queries"] for ev in events if ev["t"] == "sub" and ev["gpu"] is not None
            ),
        }
    header = {
        "t": "snap",
        "v": version,
        "seq": seq,
        "events": len(events),
        "err": err,
        "totals": totals,
        "cap": make_cap() if cap is None else cap,
        "cal": make_cal() if cal is None else cal,
    }
    rows = [header]
    for index, event in enumerate(events):
        copied = copy.deepcopy(event)
        copied["i"] = index
        rows.append(copied)
    return rows


def valid_render_case(valid_bits: int = 64, phase_seq: int = 1):
    """Valid render snapshot (compute + readback) with Vulkan-legal validBits."""
    previous = make_counters(dispatches=2, submits=1)
    counters = make_counters(dispatches=4, submits=3)
    cap = make_cap(queue_valid_bits=valid_bits, transfer_valid_bits=valid_bits)
    comp = make_sub(
        bid=0,
        kind="compute",
        queue="compute",
        dispatches=2,
        threads=256,
        cpu={"submit_ns": 100, "wait_ns": 900, "start_ns": 1000, "end_ns": 2000},
        gpu={"start_tick": 100, "end_tick": 400, "queries": 6},
    )
    k1 = make_ker(
        bid=0,
        name="spk_view_grade_linear",
        threads=128,
        gpu={"start_tick": 120, "end_tick": 220, "qstart": 2, "qend": 3},
    )
    k2 = make_ker(
        bid=0,
        name="spk_matmul3",
        threads=128,
        gpu={"start_tick": 240, "end_tick": 360, "qstart": 4, "qend": 5},
    )
    readback = make_sub(
        bid=1,
        kind="readback",
        queue="compute",
        dispatches=0,
        threads=0,
        xfer=make_xfer(readback={"ops": 1, "bytes": 4096}),
        cpu={"submit_ns": 50, "wait_ns": 350, "start_ns": 2200, "end_ns": 2600},
        gpu={"start_tick": 500, "end_tick": 650, "queries": 2},
    )
    rows = make_snapshot(counters, [comp, k1, k2, readback], cap=cap, seq=phase_seq)
    return previous, counters, rows


class GpuOverlayIndependentTests(unittest.TestCase):
    """High-impact Vulkan spec, non-intrusiveness, and isolation checks."""

    @classmethod
    def setUpClass(cls):
        cls.baseline = baseline_cpp()
        cls.cpp, cls.inc, cls.raw_digest, cls.raw_audit, cls.gpu_audit = gpu_overlay.build_overlay(
            cls.baseline
        )

    def test_host_query_reset_requires_feature_gate_and_dedicated_transfer_branches(self):
        # VUID-vkCmdResetQueryPool-commandBuffer-cmdpool: vkCmdResetQueryPool is legal
        # on compute/graphics queue families (including when transfer_family_ supports
        # compute/graphics), but ILLEGAL on dedicated transfer-only families.
        # VUID-vkResetQueryPool-hostQueryReset-02661: host vkResetQueryPool is legal
        # ONLY after querying and explicitly enabling hostQueryReset = VK_TRUE for the
        # active trace; otherwise dedicated transfer timestamps must degrade cleanly.
        batch_begin = brace_block(self.inc, "void batch_begin(")
        self.assertIn("vkCmdResetQueryPool(", batch_begin)
        self.assertNotIn("vkResetQueryPool(", batch_begin)

        init_fn = brace_block(self.inc, "void initialize(")
        xfer_begin = brace_block(self.inc, "void transfer_begin(")
        if "vkCmdResetQueryPool(" in xfer_begin:
            # Transfer cmd reset is only valid when gated on compute/graphics family flags.
            self.assertRegex(
                init_fn,
                r"VK_QUEUE_COMPUTE_BIT",
                "initialize() must inspect transfer queue family flags before allowing cmd reset",
            )
            self.assertIn("transfer_host_reset_", init_fn)
            self.assertIn("transfer_host_reset_", xfer_begin)
            self.assertRegex(
                xfer_begin,
                r"if\s*\(\s*transfer_host_reset_\s*\)\s*\{?\s*vkResetQueryPool\(",
                "dedicated transfer-only branch must use host vkResetQueryPool, never cmd reset",
            )
        if "vkResetQueryPool(" in self.inc:
            self.assertIn("hostQueryReset", self.cpp)
            self.assertRegex(
                self.cpp,
                r"hostQueryReset\s*=\s*VK_TRUE",
                "vkResetQueryPool requires explicitly enabling hostQueryReset = VK_TRUE",
            )
            self.assertRegex(
                init_fn,
                r"host_query_reset|hostQueryReset",
                "initialize() must gate host reset on hostQueryReset availability",
            )
            self.assertIn("transfer_supported_ = false;", init_fn)

    def test_query_results_verify_availability_and_never_wait(self):
        # Query reads (via shared read_queries helper or direct calls) must request
        # 64-bit results WITH availability, use 2*sizeof(uint64_t) stride, check every
        # slot for non-zero availability, never pass WAIT_BIT, and serve both compute
        # and transfer paths.
        calls = re.findall(r"vkGetQueryPoolResults\([^;]*\);", self.inc, flags=re.DOTALL)
        self.assertGreaterEqual(len(calls), 1)
        for call in calls:
            with self.subTest(call=call[:80]):
                self.assertIn("VK_QUERY_RESULT_64_BIT", call)
                self.assertIn("VK_QUERY_RESULT_WITH_AVAILABILITY_BIT", call)
                self.assertNotIn("VK_QUERY_RESULT_WAIT_BIT", call)
                self.assertRegex(
                    call,
                    r"2\s*\)?\s*\*\s*sizeof\s*\(\s*uint64_t\s*\)|sizeof\s*\(\s*uint64_t\s*\)\s*\*\s*2",
                    "WITH_AVAILABILITY_BIT + 64_BIT requires 2*sizeof(uint64_t) stride",
                )
        if "bool read_queries(" in self.inc:
            helper = brace_block(self.inc, "bool read_queries(")
            self.assertIn("vkGetQueryPoolResults(", helper)
            self.assertRegex(
                helper,
                r"==\s*0",
                "read_queries() must reject unavailable (zero) availability slots",
            )
            compute_reader = (
                brace_block(self.inc, "void batch_publish(")
                if "void batch_publish(" in self.inc
                else brace_block(self.inc, "void batch_commit(")
            )
            xfer_reader = brace_block(self.inc, "void transfer_retired(")
            self.assertIn("read_queries(", compute_reader)
            self.assertIn("read_queries(", xfer_reader)
        else:
            self.assertGreaterEqual(len(calls), 2)

    def test_cpp_rejects_vulkan_illegal_timestamp_valid_bits_1_to_35(self):
        # Vulkan spec section 19.5: timestampValidBits must be 0 or in [36, 64].
        # C++ initialization must reject values in 1..35, not only > 64.
        init_fn = brace_block(self.inc, "void initialize(")
        self.assertRegex(
            init_fn,
            r"<\s*36|36\s*>",
            "initialize() must reject non-zero timestampValidBits below 36",
        )

    def test_timestamp_stages_valid_for_queue_and_no_sync_primitives(self):
        # Per Vulkan vkCmdWriteTimestamp, the second synchronization scope is only the
        # timestamp write itself, so same-stage (COMPUTE_SHADER_BIT / TRANSFER_BIT) or
        # TOP_OF_PIPE_BIT begin stamps do not block subsequent work.  Verify legal
        # per-queue stages and zero added barriers, waits, or submits.
        disp_begin = brace_block(self.inc, "void dispatch_begin(")
        disp_end = brace_block(self.inc, "void dispatch_end(")
        self.assertTrue(
            "VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT" in disp_begin
            or "VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT" in disp_begin,
            "dispatch_begin must write timestamp at COMPUTE_SHADER_BIT or TOP_OF_PIPE_BIT",
        )
        self.assertTrue(
            "VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT" in disp_end
            or "VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT" in disp_end,
            "dispatch_end must write timestamp at COMPUTE_SHADER_BIT or BOTTOM_OF_PIPE_BIT",
        )
        xfer_begin = brace_block(self.inc, "void transfer_begin(")
        xfer_end = brace_block(self.inc, "void transfer_end_command(")
        valid_transfer_stages = (
            "VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT",
            "VK_PIPELINE_STAGE_TRANSFER_BIT",
            "VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT",
            "VK_PIPELINE_STAGE_ALL_COMMANDS_BIT",
        )
        for name, block in (("transfer_begin", xfer_begin), ("transfer_end_command", xfer_end)):
            with self.subTest(fn=name):
                self.assertTrue(
                    any(stage in block for stage in valid_transfer_stages),
                    f"{name} must use a transfer-queue-legal pipeline stage",
                )
                self.assertNotIn("VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT", block)
                self.assertNotIn("VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT", block)
                self.assertNotIn("VK_PIPELINE_STAGE_VERTEX_SHADER_BIT", block)
        for forbidden in (
            "vkCmdPipelineBarrier(",
            "vkQueueWaitIdle(",
            "vkDeviceWaitIdle(",
            "vkQueueSubmit(",
            "vkWaitSemaphores(",
            "vkWaitForFences(",
            "VK_QUERY_RESULT_WAIT_BIT",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, self.inc)
        raw_text, _ = raw_overlay.build_overlay(self.baseline)
        for token in (
            "vkCmdPipelineBarrier(",
            "vkQueueSubmit(",
            "vkWaitSemaphores(",
            "vkWaitForFences(",
            "vkQueueWaitIdle(",
            "vkDeviceWaitIdle(",
            "finish_batch(",
        ):
            with self.subTest(unchanged_count=token):
                self.assertEqual(self.cpp.count(token), raw_text.count(token))

    def test_unsubmitted_or_abandoned_work_not_counted_in_totals(self):
        # total_dispatches_ must be credited only when the batch commits/publishes,
        # never at record time in dispatch_end; batch_abandon must catch transfer-only
        # batches too.
        disp_end = brace_block(self.inc, "void dispatch_end(")
        self.assertNotIn("total_dispatches_", disp_end)
        commit_fn = (
            brace_block(self.inc, "void batch_publish(")
            if "void batch_publish(" in self.inc
            else brace_block(self.inc, "void batch_commit(")
        )
        self.assertIn("total_dispatches_", commit_fn)
        abandon_fn = brace_block(self.inc, "void batch_abandon(")
        self.assertIn("batch_xfer_", abandon_fn)

    def test_overlay_accepts_crlf_checkout_of_inc_and_emits_lf(self):
        # Windows Git checkouts may have CRLF on both vulkan_gpu.cpp and gpu_trace.inc.
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cpp_crlf = self.baseline.replace("\n", "\r\n").encode("utf-8")
            inc_crlf = self.inc.replace("\n", "\r\n").encode("utf-8")
            tree = make_fixture(base, cpp_bytes=cpp_crlf, inc_bytes=inc_crlf)
            out = base / "out-crlf"
            result = run_overlay_cli(tree, ["--output", str(out)])
            self.assertEqual(result.returncode, 0, result.stderr)
            out_cpp = (out / "src" / "gpu" / "vulkan_gpu.cpp").read_bytes()
            out_inc = (out / "src" / "gpu" / "gpu_trace.inc").read_bytes()
            self.assertNotIn(b"\r", out_cpp)
            self.assertNotIn(b"\r", out_inc)
            self.assertEqual(out_cpp, self.cpp.encode("utf-8"))
            self.assertEqual(out_inc, self.inc.encode("utf-8"))

    def test_write_overlay_reads_inc_from_target_root_not_module_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            drifted_inc = self.inc.replace("batch_abandoned", "batch_drifted__", 1).encode("utf-8")
            tree = make_fixture(base, inc_bytes=drifted_inc)
            with self.assertRaises(gpu_overlay.OverlayError):
                gpu_overlay.write_overlay(tree, base / "out")

    def test_cli_refuses_symlinked_parent_and_never_echoes_secret_args(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            tree = make_fixture(base)
            # Bad CLI arguments must never echo private path tokens.
            marker = "MARKER-SECRET-ARG-9F31"
            for bad_args in (
                ["--output", str(base / marker), str(base / marker)],
                [f"--unknown={base / marker}"],
            ):
                with self.subTest(bad_args=bad_args):
                    result = run_overlay_cli(tree, bad_args)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertNotIn(marker, result.stdout + result.stderr)
                    self.assertNotIn(str(base), result.stdout + result.stderr)
            # Writing through a symlinked/junctioned parent directory must be refused.
            outside = base / "outside"
            outside.mkdir()
            link_outside = base / "link-outside"
            if not make_dir_link(link_outside, outside):
                self.skipTest("directory links unavailable")
            nested = link_outside / "nested-out"
            result = run_overlay_cli(tree, ["--output", str(nested)])
            self.assertEqual(result.returncode, 1)
            self.assertFalse((outside / "nested-out").exists())
            self.assertNotIn("link-outside", result.stdout + result.stderr)
            self.assertNotIn(str(base), result.stdout + result.stderr)

    def test_gating_and_raw_overlay_invariants_preserved(self):
        self.assertIn(
            'research_trace_active_ = research_arm_ == \'C\' && gpu_trace &&\n'
            '                                     std::strcmp(gpu_trace, "1") == 0;',
            self.cpp,
        )
        for token in gpu_overlay.FORBIDDEN_OUTPUT:
            self.assertNotIn(token, self.cpp)
            self.assertNotIn(token, self.inc)
        self.assertEqual(self.cpp.count('"CRVK {'), 1)
        self.assertEqual(self.cpp.count("emit_snapshot"), 1)
        self.assertNotIn("CRGPU", self.cpp)


class GpuTraceIndependentTests(unittest.TestCase):
    """High-impact strict validation, clock math, overlap, and privacy tests."""

    def test_positive_valid_36bit_and_64bit_snapshots_and_pure_json_output(self):
        for bits in (36, 48, 64):
            with self.subTest(bits=bits):
                previous, counters, rows = valid_render_case(valid_bits=bits)
                result = gpu_trace.read_snapshot(rows, counters, previous, "warm")
                self.assertTrue(result["capability"]["supported"])
                self.assertTrue(result["gpu"]["supported"])
                encoded = json.dumps(result, allow_nan=False)
                self.assertTrue(encoded.isascii())

    def test_rejects_illegal_vulkan_valid_bits_1_to_35(self):
        previous, counters, rows = valid_render_case(valid_bits=64)
        for illegal in (1, 8, 16, 20, 32, 35):
            with self.subTest(queue_bits=illegal):
                bad = copy.deepcopy(rows)
                bad[0]["cap"]["queue_valid_bits"] = illegal
                with self.assertRaises(raw_pairs.Reject):
                    gpu_trace.read_snapshot(bad, counters, previous, "warm")
            with self.subTest(transfer_bits=illegal):
                bad = copy.deepcopy(rows)
                bad[0]["cap"]["transfer_valid_bits"] = illegal
                with self.assertRaises(raw_pairs.Reject):
                    gpu_trace.read_snapshot(bad, counters, previous, "warm")
            with self.subTest(unsupported_queue_bits=illegal):
                bad_u = make_snapshot(
                    counters,
                    [
                        make_sub(bid=0, dispatches=2, threads=256, gpu=None),
                        make_ker(bid=0, threads=128, gpu=None),
                        make_ker(bid=0, name="spk_add", threads=128, gpu=None),
                        make_sub(
                            bid=1,
                            kind="readback",
                            dispatches=0,
                            threads=0,
                            xfer=make_xfer(readback={"ops": 1, "bytes": 4096}),
                            cpu={"submit_ns": 50, "wait_ns": 350, "start_ns": 2200, "end_ns": 2600},
                            gpu=None,
                        ),
                    ],
                    cap=make_cap(
                        status="unsupported",
                        reason="queue_timestamp_bits_zero",
                        queue_valid_bits=illegal,
                        transfer_valid_bits=0,
                        compute_supported=False,
                        transfer_supported=False,
                        transfer_reason="queue_timestamp_bits_zero",
                    ),
                )
                with self.assertRaises(raw_pairs.Reject):
                    gpu_trace.read_snapshot(bad_u, counters, previous, "warm")

    def test_64bit_modular_wrap_and_high_bit_precision(self):
        previous = make_counters(dispatches=2, submits=1)
        counters = make_counters(dispatches=3, submits=2)
        cap64 = make_cap(queue_valid_bits=64, transfer_valid_bits=64, period_ns=1.0)
        # High-bit precision above float64's 2^53 exact integer boundary.
        base_tick = (1 << 62) + 100
        sub_hi = make_sub(
            bid=0,
            dispatches=1,
            threads=128,
            mixed=True,
            xfer=make_xfer(readback={"ops": 1, "bytes": 4096}),
            gpu={"start_tick": base_tick, "end_tick": base_tick + 3, "queries": 4},
        )
        ker_hi = make_ker(
            bid=0,
            threads=128,
            gpu={"start_tick": base_tick + 1, "end_tick": base_tick + 2, "qstart": 2, "qend": 3},
        )
        res_hi = gpu_trace.read_snapshot(
            make_snapshot(counters, [sub_hi, ker_hi], cap=cap64), counters, previous, "warm"
        )
        self.assertAlmostEqual(res_hi["gpu"]["submits"]["gpu_ns"], 3.0)
        self.assertAlmostEqual(res_hi["gpu"]["kernels"]["total"]["gpu_ns"], 1.0)

        # Legitimate single wrap across 2^64 boundary must be accepted with exact delta.
        top64 = (1 << 64) - 200
        sub_wrap = make_sub(
            bid=0,
            dispatches=1,
            threads=128,
            mixed=True,
            xfer=make_xfer(readback={"ops": 1, "bytes": 4096}),
            gpu={"start_tick": top64, "end_tick": 100, "queries": 4},
        )
        ker_wrap = make_ker(
            bid=0,
            threads=128,
            gpu={"start_tick": top64 + 50, "end_tick": 50, "qstart": 2, "qend": 3},
        )
        res_wrap = gpu_trace.read_snapshot(
            make_snapshot(counters, [sub_wrap, ker_wrap], cap=cap64), counters, previous, "warm"
        )
        self.assertAlmostEqual(res_wrap["gpu"]["submits"]["gpu_ns"], 300.0)
        self.assertAlmostEqual(res_wrap["gpu"]["kernels"]["total"]["gpu_ns"], 200.0)

        # Reversed 64-bit timestamps (end < start by 100 ticks -> huge wrap) must reject.
        sub_rev = make_sub(
            bid=0,
            dispatches=1,
            threads=128,
            mixed=True,
            xfer=make_xfer(readback={"ops": 1, "bytes": 4096}),
            gpu={"start_tick": 500, "end_tick": 400, "queries": 4},
        )
        ker_rev = make_ker(
            bid=0,
            threads=128,
            gpu={"start_tick": 450, "end_tick": 480, "qstart": 2, "qend": 3},
        )
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(
                make_snapshot(counters, [sub_rev, ker_rev], cap=cap64), counters, previous, "warm"
            )

    def test_multi_wrap_ambiguity_for_valid_36bit_counter(self):
        previous = make_counters(dispatches=2, submits=1)
        counters = make_counters(dispatches=3, submits=2)
        cap36 = make_cap(queue_valid_bits=36, transfer_valid_bits=36, period_ns=1.0)
        # Single wrap well below 2^36 ns (~68.7 s): valid.
        top36 = (1 << 36) - 50
        sub_ok = make_sub(
            bid=0,
            dispatches=1,
            threads=128,
            mixed=True,
            xfer=make_xfer(readback={"ops": 1, "bytes": 4096}),
            cpu={"submit_ns": 100, "wait_ns": 900, "start_ns": 1000, "end_ns": 2000},
            gpu={"start_tick": top36, "end_tick": 50, "queries": 4},
        )
        ker_ok = make_ker(
            bid=0,
            threads=128,
            gpu={"start_tick": top36 + 10, "end_tick": 10, "qstart": 2, "qend": 3},
        )
        res = gpu_trace.read_snapshot(
            make_snapshot(counters, [sub_ok, ker_ok], cap=cap36), counters, previous, "warm"
        )
        self.assertAlmostEqual(res["gpu"]["submits"]["gpu_ns"], 100.0)

        # Host window of 70 s exceeds 2^36 ns wrap period -> ambiguous multi-wrap -> Reject.
        sub_ambig = make_sub(
            bid=0,
            dispatches=1,
            threads=128,
            mixed=True,
            xfer=make_xfer(readback={"ops": 1, "bytes": 4096}),
            cpu={"submit_ns": 100, "wait_ns": 70_000_000_000, "start_ns": 0, "end_ns": 70_000_000_200},
            gpu={"start_tick": 100, "end_tick": 200, "queries": 4},
        )
        ker_ambig = make_ker(
            bid=0,
            threads=128,
            gpu={"start_tick": 110, "end_tick": 190, "qstart": 2, "qend": 3},
        )
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(
                make_snapshot(counters, [sub_ambig, ker_ambig], cap=cap36), counters, previous, "warm"
            )

    def test_initial_phase_requires_previous_none_and_seq_zero(self):
        previous, counters, rows = valid_render_case(valid_bits=64, phase_seq=1)
        # previous=None is only valid for phase == "initial".
        init_counters = make_counters(dispatches=1, submits=1)
        init_sub = make_sub(
            bid=0,
            dispatches=1,
            threads=128,
            gpu={"start_tick": 10, "end_tick": 50, "queries": 4},
        )
        init_ker = make_ker(
            bid=0,
            name="spk_math_probe",
            threads=128,
            gpu={"start_tick": 20, "end_tick": 40, "qstart": 2, "qend": 3},
        )
        init_rows = make_snapshot(init_counters, [init_sub, init_ker], seq=0)
        gpu_trace.read_snapshot(init_rows, init_counters, None, "initial")
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(init_rows, init_counters, None, "switch")
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(rows, counters, previous, "initial")
        bad_seq = make_snapshot(init_counters, [init_sub, init_ker], seq=5)
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad_seq, init_counters, None, "initial")

    def test_phase_workload_semantics_and_hit_without_pack(self):
        # Zero-delta snapshots are valid for set/reset, but must reject for active work phases.
        counters = make_counters(dispatches=4, submits=2)
        empty = make_snapshot(
            counters,
            [],
            totals={"dispatches": counters["dispatches"], "submits": counters["submits"], "queries": 0},
            seq=2,
        )
        for quiet_phase in ("set", "reset"):
            with self.subTest(quiet_phase=quiet_phase):
                res = gpu_trace.read_snapshot(empty, counters, counters, quiet_phase)
                self.assertEqual(res["gpu"]["submits"]["count"], 0)
        for active_phase in ("open", "warm", "hit", "switch", "restore", "export"):
            with self.subTest(empty_active_phase=active_phase), self.assertRaises(raw_pairs.Reject):
                gpu_trace.read_snapshot(empty, counters, counters, active_phase)

        # Print-cache hit may reuse packed output (no spk_view_pack dispatch required).
        prev, cnt, rows = valid_render_case(valid_bits=64, phase_seq=3)
        res_hit = gpu_trace.read_snapshot(rows, cnt, prev, "hit")
        self.assertEqual(res_hit["phase"], "hit")
        self.assertNotIn("spk_view_pack", res_hit["gpu"]["kernels"]["by_name"])

    def test_rejects_stale_duplicate_or_backward_same_queue_submit_timestamps(self):
        previous = make_counters(dispatches=2, submits=1)
        counters = make_counters(dispatches=4, submits=3)
        # Two sequential compute submits returning identical stale [100, 300] ticks
        # inside a wide 5000 ns CPU span must be rejected, not silently accepted.
        sub0 = make_sub(
            bid=0,
            dispatches=1,
            threads=128,
            cpu={"submit_ns": 100, "wait_ns": 900, "start_ns": 1000, "end_ns": 2000},
            gpu={"start_tick": 100, "end_tick": 300, "queries": 4},
        )
        ker0 = make_ker(
            bid=0,
            threads=128,
            gpu={"start_tick": 120, "end_tick": 250, "qstart": 2, "qend": 3},
        )
        sub1 = make_sub(
            bid=1,
            dispatches=1,
            threads=128,
            mixed=True,
            xfer=make_xfer(readback={"ops": 1, "bytes": 4096}),
            cpu={"submit_ns": 100, "wait_ns": 900, "start_ns": 5000, "end_ns": 6000},
            gpu={"start_tick": 100, "end_tick": 300, "queries": 4},
        )
        ker1 = make_ker(
            bid=1,
            threads=128,
            gpu={"start_tick": 120, "end_tick": 250, "qstart": 2, "qend": 3},
        )
        rows_dup = make_snapshot(counters, [sub0, ker0, sub1, ker1])
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(rows_dup, counters, previous, "switch")

        # Overlapping/backward same-queue submit timestamps ([200, 400] then [150, 350]).
        sub1_back = copy.deepcopy(sub1)
        sub1_back["gpu"] = {"start_tick": 150, "end_tick": 350, "queries": 4}
        ker1_back = make_ker(
            bid=1,
            threads=128,
            gpu={"start_tick": 160, "end_tick": 300, "qstart": 2, "qend": 3},
        )
        sub0_hi = copy.deepcopy(sub0)
        sub0_hi["gpu"] = {"start_tick": 200, "end_tick": 400, "queries": 4}
        ker0_hi = make_ker(
            bid=0,
            threads=128,
            gpu={"start_tick": 220, "end_tick": 360, "qstart": 2, "qend": 3},
        )
        rows_back = make_snapshot(counters, [sub0_hi, ker0_hi, sub1_back, ker1_back])
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(rows_back, counters, previous, "switch")

    def test_concurrent_compute_and_transfer_queues_are_valid_not_falsely_rejected(self):
        # Compute queue and dedicated transfer queue share the same physical device
        # clock and can overlap in host wall time: 800 us compute [100k, 900k] +
        # 800 us transfer [200k, 1000k] inside an 1100 us CPU span has 900 us union
        # busy span and 700 us overlap, and must not fail a naive sum <= cpu_span check.
        previous = make_counters(dispatches=2, submits=1)
        counters = make_counters(dispatches=3, submits=3)
        comp = make_sub(
            bid=0,
            kind="compute",
            queue="compute",
            dispatches=1,
            threads=128,
            cpu={"submit_ns": 50_000, "wait_ns": 900_000, "start_ns": 1_000_000, "end_ns": 2_000_000},
            gpu={"start_tick": 100_000, "end_tick": 900_000, "queries": 4},
        )
        ker = make_ker(
            bid=0,
            threads=128,
            gpu={"start_tick": 150_000, "end_tick": 850_000, "qstart": 2, "qend": 3},
        )
        xfer = make_sub(
            bid=1,
            kind="readback",
            queue="transfer",
            dispatches=0,
            threads=0,
            xfer=make_xfer(readback={"ops": 1, "bytes": 65536}),
            cpu={"submit_ns": 50_000, "wait_ns": 900_000, "start_ns": 1_100_000, "end_ns": 2_100_000},
            gpu={"start_tick": 200_000, "end_tick": 1_000_000, "queries": 2},
        )
        rows = make_snapshot(counters, [comp, ker, xfer])
        result = gpu_trace.read_snapshot(rows, counters, previous, "export")
        self.assertEqual(result["gpu"]["submits"]["compute"], 1)
        self.assertEqual(result["gpu"]["submits"]["transfer"], 1)
        self.assertAlmostEqual(result["gpu"]["submits"]["gpu_ns"], 900_000.0)
        self.assertAlmostEqual(result["gpu"]["transfers"]["readback"]["gpu_ns"], 800_000.0)

    def test_transfer_degraded_without_host_query_reset_accepted_with_nonzero_bits(self):
        # A dedicated transfer-only queue may advertise valid timestampValidBits (e.g. 64)
        # yet degrade transfer_supported=False when hostQueryReset is unavailable.
        # read_snapshot must accept that valid capability combination with untimed transfer.
        previous = make_counters(dispatches=2, submits=1)
        counters = make_counters(dispatches=3, submits=3)
        cap = make_cap(
            queue_family=0,
            queue_valid_bits=64,
            transfer_family=1,
            transfer_valid_bits=64,
            compute_supported=True,
            transfer_supported=False,
            transfer_reason="transfer_queue_command_reset_unsupported",
        )
        comp = make_sub(
            bid=0,
            kind="compute",
            queue="compute",
            dispatches=1,
            threads=128,
            gpu={"start_tick": 100, "end_tick": 300, "queries": 4},
        )
        ker = make_ker(
            bid=0,
            threads=128,
            gpu={"start_tick": 120, "end_tick": 260, "qstart": 2, "qend": 3},
        )
        xfer = make_sub(
            bid=1,
            kind="readback",
            queue="transfer",
            dispatches=0,
            threads=0,
            xfer=make_xfer(readback={"ops": 1, "bytes": 65536}),
            cpu={"submit_ns": 50, "wait_ns": 450, "start_ns": 2200, "end_ns": 2700},
            gpu=None,
        )
        rows = make_snapshot(counters, [comp, ker, xfer], cap=cap)
        result = gpu_trace.read_snapshot(rows, counters, previous, "export")
        self.assertTrue(result["capability"]["supported"])
        self.assertFalse(result["capability"]["transfer_supported"])
        self.assertEqual(
            result["capability"]["transfer_reason"],
            "transfer_queue_command_reset_unsupported",
        )
        self.assertEqual(result["gpu"]["submits"]["timed"], 1)
        self.assertEqual(result["gpu"]["submits"]["untimed"], 1)
        self.assertEqual(result["gpu"]["transfers"]["readback"]["bytes"], 65536)

    def test_rejects_query_total_mismatch_zero_op_bytes_and_empty_kernel(self):
        previous, counters, rows = valid_render_case(valid_bits=64)
        # Header totals.queries smaller than queries in this snapshot must reject.
        bad_q = copy.deepcopy(rows)
        bad_q[0]["totals"]["queries"] = 0
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad_q, counters, previous, "warm")

        # Non-zero transfer bytes with zero ops (or vice versa) must reject.
        bad_bytes = copy.deepcopy(rows)
        bad_bytes[1]["xfer"]["upload"] = {"ops": 0, "bytes": 4096}
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad_bytes, counters, previous, "warm")
        bad_ops = copy.deepcopy(rows)
        bad_ops[4]["xfer"]["readback"] = {"ops": 1, "bytes": 0}
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad_ops, counters, previous, "warm")

        # Zero-thread or zero-group kernel dispatch cannot occur in VulkanGpu::dispatch.
        bad_thr = copy.deepcopy(rows)
        bad_thr[2]["threads"] = 0
        bad_thr[1]["threads"] = 128
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad_thr, counters, previous, "warm")
        bad_grp = copy.deepcopy(rows)
        bad_grp[2]["groups"] = 0
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad_grp, counters, previous, "warm")

    def test_rejects_same_queue_family_with_contradictory_timestamp_bits(self):
        previous, counters, rows = valid_render_case(valid_bits=64)
        bad = copy.deepcopy(rows)
        bad[0]["cap"]["queue_family"] = 0
        bad[0]["cap"]["transfer_family"] = 0
        bad[0]["cap"]["queue_valid_bits"] = 64
        bad[0]["cap"]["transfer_valid_bits"] = 0
        bad[0]["cap"]["transfer_supported"] = False
        bad[0]["cap"]["transfer_reason"] = "queue_timestamp_bits_zero"
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")

    def test_rejects_dirty_unavailable_calibration_and_untrusted_reason_strings(self):
        previous, counters, rows = valid_render_case(valid_bits=64)
        secret = "/private/token/secret_photo.arw"
        base_unavail_cal = {
            "status": "unavailable",
            "reason": "extension_unavailable",
            "host_domain": "",
            "device_domain": "",
            "host_frequency_hz": 0.0,
            "samples": 0,
            "max_deviation_ns": 0.0,
            "device_time": 0,
            "host_time": 0,
        }
        # Dirty unavailable calibration must reject rather than echoing values.
        for overrides in (
            {"host_frequency_hz": -1.0},
            {"max_deviation_ns": -5.0},
            {"samples": 4},
            {"host_domain": "qpc"},
            {"reason": secret},
        ):
            with self.subTest(cal_overrides=overrides):
                bad = copy.deepcopy(rows)
                bad[0]["cal"] = make_cal(**{**base_unavail_cal, **overrides})
                with self.assertRaises(raw_pairs.Reject) as caught:
                    gpu_trace.read_snapshot(bad, counters, previous, "warm")
                self.assertNotIn("token", str(caught.exception))
                self.assertNotIn("secret_photo", str(caught.exception))

        base_unsup_cap = {
            "status": "unsupported",
            "reason": "queue_timestamp_bits_zero",
            "queue_valid_bits": 0,
            "transfer_valid_bits": 0,
            "compute_supported": False,
            "transfer_supported": False,
            "transfer_reason": "queue_timestamp_bits_zero",
        }
        # Unsupported capability with path-like reason or contradictory validBits must reject.
        for cap_overrides in (
            {"reason": secret, "queue_valid_bits": 0},
            {"transfer_reason": secret, "queue_valid_bits": 0},
            {"reason": "queue_timestamp_bits_zero", "queue_valid_bits": 64},
        ):
            with self.subTest(cap_overrides=cap_overrides):
                bad = make_snapshot(
                    counters,
                    [
                        make_sub(bid=0, dispatches=2, threads=256, gpu=None),
                        make_ker(bid=0, threads=128, gpu=None),
                        make_ker(bid=0, name="spk_add", threads=128, gpu=None),
                        make_sub(
                            bid=1,
                            kind="readback",
                            dispatches=0,
                            threads=0,
                            xfer=make_xfer(readback={"ops": 1, "bytes": 4096}),
                            cpu={"submit_ns": 50, "wait_ns": 350, "start_ns": 2200, "end_ns": 2600},
                            gpu=None,
                        ),
                    ],
                    cap=make_cap(**{**base_unsup_cap, **cap_overrides}),
                )
                with self.assertRaises(raw_pairs.Reject) as caught:
                    gpu_trace.read_snapshot(bad, counters, previous, "warm")
                self.assertNotIn("token", str(caught.exception))
                self.assertNotIn("secret_photo", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
