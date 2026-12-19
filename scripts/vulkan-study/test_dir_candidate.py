"""Offline tests for CR-65D-80D7 DIR fusion candidate and truth.

No GPU, compiler, network, private data or product checkout modification:
all apply tests work on temporary external source copies.  Run with
``python -B scripts/vulkan-study/test_dir_candidate.py -v``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import dir_candidate
import dir_candidate_truth as truth

TARGET_REL = dir_candidate.TARGET_REL
TARGET_STR = TARGET_REL.as_posix()
SHADER = HERE / "dir_candidate.comp"


def baseline_text() -> str:
    return dir_candidate.normalize_lf((ROOT / TARGET_REL).read_bytes())


def make_tree(base: Path, *, source: bytes | None = None, siblings: bool = True) -> Path:
    root = base / "copy"
    target = root / TARGET_REL
    target.parent.mkdir(parents=True)
    data = (ROOT / TARGET_REL).read_bytes() if source is None else source
    target.write_bytes(data)
    if siblings:
        (root / "engine/src/pipeline/blur.cpp").write_text("// non-target blur\n", encoding="utf-8")
        (root / "engine/src/pipeline/pipeline.hpp").write_text("// non-target header\n", encoding="utf-8")
        (root / "README.txt").write_text("outside tree\n", encoding="utf-8")
        (root / "engine/src/shaders").mkdir(parents=True)
        (root / "engine/src/shaders/other.comp").write_text("#version 450\n", encoding="utf-8")
    return root


def file_hashes(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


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


class ApplyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = Path(tempfile.gettempdir()) / f"dir_candidate_test_{os.getpid()}_{uuid.uuid4().hex}"
        self.base.mkdir()

    def tearDown(self) -> None:
        shutil.rmtree(self.base, ignore_errors=True)

    def test_baseline_pin_and_expected_counts(self) -> None:
        text = baseline_text()
        self.assertEqual(dir_candidate.lf_sha256(text), dir_candidate.BASELINE_LF_SHA256)
        self.assertEqual(text.count("SPK_NODE("), 54)
        self.assertEqual(text.count("gpu_->node_barrier(error)"), 18)
        self.assertEqual(text.count("blur_.lincomb("), 24)
        self.assertEqual(text.count("edge_delta"), 4)
        self.assertEqual(text.count("neg_one"), 3)
        self.assertIn("bool Pipeline::node_dir_couplers(", text)

    def test_apply_fuses_only_target_and_reports_counts(self) -> None:
        root = make_tree(self.base)
        before = file_hashes(root)
        result = dir_candidate.apply(root)
        after = file_hashes(root)

        self.assertEqual(result["target"], TARGET_STR)
        self.assertEqual(result["baseline_lf_sha256"], dir_candidate.BASELINE_LF_SHA256)
        self.assertEqual(result["replacements"], ["drop-unused-neg-one", "fuse-dir-eff"])
        self.assertEqual(
            result["counts"],
            {
                "lincomb_calls_before": 24,
                "lincomb_calls_after": 22,
                "node_barriers_before": 18,
                "node_barriers_after": 17,
                "node_dir_couplers_barriers_after": 11,
                "spk_dir_eff_dispatches": 1,
            },
        )
        self.assertIn("discard", result["rollback"])

        target_bytes = (root / TARGET_REL).read_bytes()
        candidate = target_bytes.decode("utf-8")
        self.assertEqual(result["candidate_lf_sha256"], dir_candidate.lf_sha256(candidate))
        self.assertEqual(result["output_sha256"], hashlib.sha256(target_bytes).hexdigest())
        self.assertEqual(result["output_bytes"], len(target_bytes))
        self.assertEqual(candidate, dir_candidate.build_candidate(baseline_text())[0])
        self.assertNotIn("\r", candidate)
        self.assertNotIn("edge_delta", candidate)
        self.assertNotIn("neg_one", candidate)
        self.assertEqual(candidate.count("SPK_NODE("), 54)
        self.assertEqual(candidate.count("gpu_->node_barrier(error)"), 17)
        self.assertEqual(candidate.count("blur_.lincomb("), 22)
        self.assertEqual(candidate.count('gpu_->dispatch("spk_dir_eff",'), 1)
        self.assertIn(
            "{gpu::Arg::buf(d_in.buf), gpu::Arg::buf(d1.buf),\n"
            "                             gpu::Arg::buf(d1_flat.buf), gpu::Arg::inline_bytes(d_eff_n, 1),\n"
            "                             gpu::Arg::buf(d_eff.buf)}",
            candidate,
        )
        self.assertTrue(
            re.search(
                r'(?s)if \(!gpu_->dispatch\("spk_dir_eff",.*?error\)\) return false;\n'
                r"\s*d1_flat\.buf\.reset\(\);\n"
                r"\s*if \(!gpu_->node_barrier\(error\)\) return false;",
                candidate,
            )
        )
        base_text = baseline_text()
        for token in ("std::chrono", "Timestamp", "getenv", "vkCmdWriteTimestamp"):
            self.assertEqual(candidate.count(token), base_text.count(token), token)
        replacement_text = dir_candidate.REPLACEMENTS[1][2]
        for token in ("std::chrono", "Timestamp", "getenv", "vkCmdWriteTimestamp", "query"):
            self.assertNotIn(token, replacement_text)

        for rel, digest in before.items():
            if rel != TARGET_STR:
                self.assertEqual(after[rel], digest, rel)
        self.assertEqual(set(after), set(before))
        self.assertFalse(list((root / TARGET_REL).parent.glob(".dir_candidate-*")))
        self.assertEqual(result["counts"]["node_dir_couplers_barriers_after"], 11)
        serialized = json.dumps(result, sort_keys=True)
        self.assertNotIn(str(self.base), serialized)

    def test_apply_is_deterministic_across_fresh_copies(self) -> None:
        first = make_tree(self.base / "a")
        second = make_tree(self.base / "b")
        report_a = dir_candidate.apply(first)
        report_b = dir_candidate.apply(second)
        self.assertEqual(report_a, report_b)
        self.assertEqual((first / TARGET_REL).read_bytes(), (second / TARGET_REL).read_bytes())

    def test_apply_accepts_relative_external_root_and_rejects_bad_type(self) -> None:
        make_tree(self.base)
        old = os.getcwd()
        try:
            os.chdir(self.base)
            report = dir_candidate.apply(Path("copy"))
        finally:
            os.chdir(old)
        self.assertEqual(report["target"], TARGET_STR)
        with self.assertRaises(dir_candidate.CandidateError):
            dir_candidate.apply(None)  # type: ignore[arg-type]

    def test_apply_normalizes_crlf_checkout_to_lf(self) -> None:
        crlf = baseline_text().replace("\n", "\r\n").encode("utf-8")
        root = make_tree(self.base, source=crlf)
        result = dir_candidate.apply(root)
        data = (root / TARGET_REL).read_bytes()
        self.assertNotIn(b"\r", data)
        self.assertEqual(result["baseline_lf_sha256"], dir_candidate.BASELINE_LF_SHA256)
        self.assertEqual(dir_candidate.lf_sha256(data.decode("utf-8")), result["candidate_lf_sha256"])

    def test_apply_rejects_repository_root(self) -> None:
        root = make_tree(self.base)
        original = (root / TARGET_REL).read_bytes()
        with (
            mock.patch.object(dir_candidate, "REPO_ROOT", root),
            self.assertRaises(dir_candidate.CandidateError),
        ):
            dir_candidate.apply(root)
        self.assertEqual((root / TARGET_REL).read_bytes(), original)
        with (
            mock.patch.object(dir_candidate, "REPO_ROOT", self.base),
            self.assertRaises(dir_candidate.CandidateError),
        ):
            dir_candidate.apply(root)
        self.assertEqual((root / TARGET_REL).read_bytes(), original)

    def test_apply_rejects_external_git_worktree(self) -> None:
        git_dir = make_tree(self.base / "gitdir")
        (git_dir / ".git").mkdir()
        original = (git_dir / TARGET_REL).read_bytes()
        with self.assertRaises(dir_candidate.CandidateError):
            dir_candidate.apply(git_dir)
        self.assertEqual((git_dir / TARGET_REL).read_bytes(), original)

        git_file = make_tree(self.base / "gitfile")
        (git_file / ".git").write_text("gitdir: ../real-worktree\n", encoding="utf-8")
        original = (git_file / TARGET_REL).read_bytes()
        with self.assertRaises(dir_candidate.CandidateError):
            dir_candidate.apply(git_file)
        self.assertEqual((git_file / TARGET_REL).read_bytes(), original)

        outer = self.base / "outer"
        outer.mkdir()
        (outer / ".git").mkdir()
        nested = make_tree(outer / "inner")
        original = (nested / TARGET_REL).read_bytes()
        with self.assertRaises(dir_candidate.CandidateError):
            dir_candidate.apply(nested)
        self.assertEqual((nested / TARGET_REL).read_bytes(), original)

    def test_apply_rejects_root_and_path_links(self) -> None:
        root = make_tree(self.base)
        original = (root / TARGET_REL).read_bytes()
        linked_root = self.base / "linked-root"
        if make_dir_link(linked_root, root):
            with self.assertRaises(dir_candidate.CandidateError):
                dir_candidate.apply(linked_root)
        # A linked engine/src/pipeline directory in an otherwise external tree.
        other = self.base / "other"
        linked_tree = other / "copy"
        linked_target = linked_tree / TARGET_REL
        linked_target.parent.mkdir(parents=True)
        linked_target.parent.rmdir()
        if make_dir_link(linked_target.parent, root / TARGET_REL.parent):
            with self.assertRaises(dir_candidate.CandidateError):
                dir_candidate.apply(linked_tree)
        self.assertEqual((root / TARGET_REL).read_bytes(), original)

    def test_apply_rejects_drift_and_invalid_sources(self) -> None:
        mutated_text = baseline_text().replace("// Step 2: iterate only", "// Step 2: drifted only", 1)
        self.assertNotEqual(mutated_text, baseline_text())
        mutated = mutated_text.encode()
        self.assertNotEqual(dir_candidate.lf_sha256(mutated.decode()), dir_candidate.BASELINE_LF_SHA256)
        root = make_tree(self.base / "drift", source=mutated)
        original = (root / TARGET_REL).read_bytes()
        with self.assertRaises(dir_candidate.CandidateError):
            dir_candidate.apply(root)
        self.assertEqual((root / TARGET_REL).read_bytes(), original)

        missing = self.base / "missing"
        with self.assertRaises(dir_candidate.CandidateError):
            dir_candidate.apply(missing)

        not_dir = self.base / "file-root"
        not_dir.write_text("x", encoding="utf-8")
        with self.assertRaises(dir_candidate.CandidateError):
            dir_candidate.apply(not_dir)

        root_bad = make_tree(self.base / "utf8", source=b"\xff\xfe\x00")
        with self.assertRaises(dir_candidate.CandidateError):
            dir_candidate.apply(root_bad)
        self.assertEqual((root_bad / TARGET_REL).read_bytes(), b"\xff\xfe\x00")

        root_no_target = make_tree(self.base / "no-target")
        (root_no_target / TARGET_REL).unlink()
        with self.assertRaises(dir_candidate.CandidateError):
            dir_candidate.apply(root_no_target)

    def test_apply_rejects_duplicate_and_missing_anchors(self) -> None:
        base = baseline_text()
        old_block = dir_candidate.REPLACEMENTS[1][1]
        duplicate = (base + "\n" + old_block + "\n").encode()
        root_dup = make_tree(self.base / "dup", source=duplicate)
        original = (root_dup / TARGET_REL).read_bytes()
        with (
            mock.patch.object(
                dir_candidate, "BASELINE_LF_SHA256", dir_candidate.lf_sha256(duplicate.decode())
            ),
            self.assertRaises(dir_candidate.CandidateError),
        ):
            dir_candidate.apply(root_dup)
        self.assertEqual((root_dup / TARGET_REL).read_bytes(), original)

        missing = base.replace(old_block, "", 1).encode()
        root_missing = make_tree(self.base / "missing-anchor", source=missing)
        original_missing = (root_missing / TARGET_REL).read_bytes()
        with (
            mock.patch.object(
                dir_candidate, "BASELINE_LF_SHA256", dir_candidate.lf_sha256(missing.decode())
            ),
            self.assertRaises(dir_candidate.CandidateError),
        ):
            dir_candidate.apply(root_missing)
        self.assertEqual((root_missing / TARGET_REL).read_bytes(), original_missing)

    def test_apply_rejects_node_boundary_and_barrier_drift(self) -> None:
        base = baseline_text()
        barrier = "gpu_->node_barrier(error)"
        idx = base.index(barrier)
        mutated = (base[:idx] + "gpu_->node_barrier_removed" + base[idx + len(barrier) :]).encode()
        root = make_tree(self.base / "barrier", source=mutated)
        original = (root / TARGET_REL).read_bytes()
        with (
            mock.patch.object(
                dir_candidate, "BASELINE_LF_SHA256", dir_candidate.lf_sha256(mutated.decode())
            ),
            self.assertRaises(dir_candidate.CandidateError),
        ):
            dir_candidate.apply(root)
        self.assertEqual((root / TARGET_REL).read_bytes(), original)

        node_macro = base.replace("#define SPK_NODE(call)", "#define SPK_NODE_DRIFTED(call)", 1).encode()
        root_node = make_tree(self.base / "node", source=node_macro)
        original_node = (root_node / TARGET_REL).read_bytes()
        with (
            mock.patch.object(
                dir_candidate, "BASELINE_LF_SHA256", dir_candidate.lf_sha256(node_macro.decode())
            ),
            self.assertRaises(dir_candidate.CandidateError),
        ):
            dir_candidate.apply(root_node)
        self.assertEqual((root_node / TARGET_REL).read_bytes(), original_node)

    def test_atomic_write_failure_leaves_copy_unchanged(self) -> None:
        root = make_tree(self.base)
        original = (root / TARGET_REL).read_bytes()
        with (
            mock.patch.object(dir_candidate.os, "replace", side_effect=OSError("simulated")),
            self.assertRaises(dir_candidate.CandidateError),
        ):
            dir_candidate.apply(root)
        self.assertEqual((root / TARGET_REL).read_bytes(), original)
        self.assertFalse(list((root / TARGET_REL).parent.glob(".dir_candidate-*")))

    def test_pre_replace_verification_failure_leaves_copy_unchanged(self) -> None:
        root = make_tree(self.base)
        original = (root / TARGET_REL).read_bytes()
        with (
            mock.patch.object(dir_candidate, "_verify_temp_file", side_effect=OSError("simulated")),
            self.assertRaises(dir_candidate.CandidateError),
        ):
            dir_candidate.apply(root)
        self.assertEqual((root / TARGET_REL).read_bytes(), original)
        self.assertFalse(list((root / TARGET_REL).parent.glob(".dir_candidate-*")))

    def test_temp_file_verification_rejects_mismatch(self) -> None:
        temp = self.base / "verify.tmp"
        temp.write_bytes(b"candidate")
        dir_candidate._verify_temp_file(temp, b"candidate")
        with self.assertRaises(dir_candidate.CandidateError):
            dir_candidate._verify_temp_file(temp, b"different")

    def test_apply_does_not_read_target_after_replace(self) -> None:
        root = make_tree(self.base)
        calls: list[str] = []
        original_read = Path.read_bytes

        def tracking(path: Path) -> bytes:
            calls.append(path.name)
            return original_read(path)

        with mock.patch.object(Path, "read_bytes", tracking):
            dir_candidate.apply(root)
        self.assertEqual(calls.count("pipeline.cpp"), 1)
        self.assertEqual(len(calls), 2)

    def test_d4_documentation_explains_barrier_not_flush(self) -> None:
        doc = dir_candidate.__doc__ or ""
        self.assertNotIn("flushed above", doc)
        self.assertNotIn("already been flushed", doc)
        self.assertIn("not a guaranteed submit/flush", doc)
        self.assertIn("dispatch order", doc)
        self.assertIn("memory dependencies", doc)
        self.assertIn("active references", doc)
        self.assertIn("SPK_NODE", doc)
        replacement = dir_candidate.REPLACEMENTS[1][2]
        self.assertNotIn("flushed", replacement)
        self.assertIn("adaptive node_barrier", replacement)
        self.assertIn("not a guaranteed submit/flush", replacement)
        self.assertIn("memory dependencies", replacement)
        self.assertIn("live", replacement)
        self.assertIn("The d_eff barrier below is kept.", replacement)

    def test_reapply_on_candidate_is_refused(self) -> None:
        root = make_tree(self.base)
        dir_candidate.apply(root)
        candidate = (root / TARGET_REL).read_bytes()
        with self.assertRaises(dir_candidate.CandidateError):
            dir_candidate.apply(root)
        self.assertEqual((root / TARGET_REL).read_bytes(), candidate)

    def test_cli_json_and_no_path_echo(self) -> None:
        root = make_tree(self.base)
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        script = HERE / "dir_candidate.py"
        ok = subprocess.run(
            [sys.executable, "-B", str(script), "--root", str(root)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            check=False,
            timeout=60,
        )
        self.assertEqual(ok.returncode, 0, ok.stderr)
        report = json.loads(ok.stdout)
        self.assertEqual(report["target"], TARGET_STR)
        self.assertNotIn(str(self.base), ok.stdout + ok.stderr)
        again = subprocess.run(
            [sys.executable, "-B", str(script), "--root", str(root)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            check=False,
            timeout=60,
        )
        self.assertEqual(again.returncode, 1)
        self.assertIn("baseline source drifted", again.stderr)
        self.assertNotIn(str(self.base), again.stdout + again.stderr)


class ShaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        raw = SHADER.read_bytes()
        cls.text = raw.decode("utf-8")
        cls.raw = raw

    def test_shader_interface_and_fp32_order(self) -> None:
        self.assertNotIn("\r", self.text)
        self.assertTrue(self.text.endswith("\n"))
        self.assertIn("#version 450", self.text)
        self.assertIn("layout(local_size_x = 256) in;", self.text)
        bindings = re.findall(r"layout\(set = 0, binding = (\d), std430\) ([^\n]+)", self.text)
        self.assertEqual([b[0] for b in bindings], ["0", "1", "2", "3", "4"])
        declarations = [b[1] for b in bindings]
        self.assertEqual(
            declarations,
            [
                "readonly buffer DIn { float value[]; } d_in_data;",
                "readonly buffer D1 { float value[]; } d1_data;",
                "readonly buffer D1Flat { float value[]; } d1_flat_data;",
                "readonly buffer Count { uint value[]; } count_data;",
                "writeonly buffer Output { float value[]; } output_data;",
            ],
        )
        self.assertIn("uint spk_global_index() {", self.text)
        self.assertIn("gl_NumWorkGroups.x * gl_WorkGroupSize.x", self.text)
        self.assertIn("if (i >= count_data.value[0]) return;", self.text)

        sub_pos = self.text.index("precise float delta = d1_data.value[i] - d1_flat_data.value[i];")
        add_pos = self.text.index("precise float result = d_in_data.value[i] + delta;")
        store_pos = self.text.index("output_data.value[i] = result;")
        self.assertLess(sub_pos, add_pos)
        self.assertLess(add_pos, store_pos)
        self.assertNotIn("d_in_data.value[i] + d1_data.value[i]", self.text)
        self.assertNotIn("i % 3", self.text)
        self.assertNotIn("half", self.text)
        self.assertNotIn("fp16", self.text)

    def test_shader_matches_push_31_declaration(self) -> None:
        # Mirrors the binding-3 scalar push transform in VulkanPushBindings.cmake.
        pattern = re.compile(
            r"layout[ \t]*\([^\n]*binding[ \t]*=[ \t]*3[ \t]*[,)]([^\n]*\))?[ \t]*"
            r"readonly[ \t]+buffer[ \t]+[A-Za-z0-9_]+[ \t]*\{[ \t\n]*(float|uint|int)[ \t]+"
            r"([A-Za-z0-9_]+)[ \t]*(\[\])?[ \t]*;[ \t\n]*\}[ \t]*([A-Za-z0-9_]*)"
            r"[ \t]*;"
        )
        match = pattern.search(self.text)
        self.assertIsNotNone(match)
        self.assertEqual(match.group(2), "uint")
        self.assertEqual(match.group(3), "value")
        self.assertEqual(match.group(4), "[]")
        self.assertEqual(match.group(5), "count_data")
        transformed = self.text.replace(
            match.group(0),
            "layout(push_constant, std430) uniform SpkInline {\n"
            "    layout(offset = 0) uint b3[1];\n"
            "} spk_inline;",
            1,
        )
        transformed = transformed.replace("count_data.value[", "spk_inline.b3[")
        self.assertIn("spk_inline.b3[0]", transformed)
        self.assertNotIn("count_data", transformed)
        self.assertNotIn("binding = 3", transformed)
        self.assertNotIn("spk_inline;;", transformed)


class TruthTests(unittest.TestCase):
    def test_baseline_and_candidate_are_bitwise_equal(self) -> None:
        for triple in (truth.ASSOC_TRAP_NORMAL, truth.ASSOC_TRAP_LARGE):
            self.assertEqual(
                truth.f32_bits(truth.baseline_value(*triple)),
                truth.f32_bits(truth.candidate_value(*triple)),
            )
        # Deterministic finite sweep including signs, zeros and small values.
        state = 0x12345678
        for _ in range(600):
            state = (1664525 * state + 1013904223) & 0xFFFFFFFF
            d_in = truth.f32((state / 2**32) * 8.0 - 4.0)
            state = (1664525 * state + 1013904223) & 0xFFFFFFFF
            d1 = truth.f32((state / 2**32) * 8.0 - 4.0)
            state = (1664525 * state + 1013904223) & 0xFFFFFFFF
            d1_flat = truth.f32((state / 2**32) * 8.0 - 4.0)
            self.assertEqual(
                truth.f32_bits(truth.baseline_value(d_in, d1, d1_flat)),
                truth.f32_bits(truth.candidate_value(d_in, d1, d1_flat)),
            )

    def test_associativity_error_detected(self) -> None:
        normal = truth.ASSOC_TRAP_NORMAL
        self.assertNotEqual(
            truth.f32_bits(truth.candidate_value(*normal)),
            truth.f32_bits(truth.reassociated_value(*normal)),
        )
        self.assertLess(
            abs(truth.candidate_value(*normal) - truth.reassociated_value(*normal)),
            truth.FLOAT_TOLERANCE,
        )
        large = truth.ASSOC_TRAP_LARGE
        diff = abs(truth.candidate_value(*large) - truth.reassociated_value(*large))
        self.assertGreater(diff, truth.FLOAT_TOLERANCE)
        want = truth.candidate_dir_eff([large[0]], [large[1]], [large[2]])
        got = truth.reassociated_dir_eff([large[0]], [large[1]], [large[2]])
        result = truth.compare_raw(got, want)
        self.assertFalse(result["ok"])
        self.assertFalse(result["bitwise_equal"])
        self.assertGreater(result["max_abs_float"], truth.FLOAT_TOLERANCE)

    def test_non_finite_values_rejected_by_both_comparators(self) -> None:
        cases = [
            ([0.0, float("nan"), 0.0], [0.0, 0.0, 0.0], 1, 0),
            ([0.0, 0.0, 0.0], [0.0, float("nan"), 0.0], 0, 1),
            ([0.0, float("inf"), 0.0], [0.0, float("inf"), 0.0], 1, 1),
            ([0.0, float("-inf"), 0.0], [0.0, 0.0, 0.0], 1, 0),
            ([0.0, 0.0, 0.0], [0.0, float("inf"), 0.0], 0, 1),
            ([0.0, 1e39, 0.0], [0.0, 0.0, 0.0], 1, 0),
        ]
        for got, want, got_bad, want_bad in cases:
            for compare in (truth.compare_raw, truth.parity_metrics):
                result = compare(got, want)
                self.assertFalse(result["ok"], (compare.__name__, got, want))
                self.assertEqual(result["error"], "non_finite")
                self.assertEqual(result["non_finite_got"], got_bad)
                self.assertEqual(result["non_finite_want"], want_bad)
        for bad in (float("nan"), float("inf"), float("-inf"), 1e39):
            with self.assertRaises(ValueError):
                truth.to_counts(bad)

    def test_color_edges_pass_all_truth_levels(self) -> None:
        fixture = truth.color_edge_fixture()
        d_in, d1, d1_flat = fixture["d_in"], fixture["d1"], fixture["d1_flat"]
        self.assertEqual(len(d_in), fixture["width"] * fixture["height"] * 3)
        self.assertGreater(len(set(d_in[0::3])), 10)
        self.assertNotEqual(d_in[0::3], d_in[1::3])
        self.assertNotEqual(d1[0::3], d1[2::3])
        want_d_eff = truth.baseline_dir_eff(d_in, d1, d1_flat)
        got_d_eff = truth.candidate_dir_eff(d_in, d1, d1_flat)
        self.assertEqual([truth.f32_bits(x) for x in got_d_eff], [truth.f32_bits(x) for x in want_d_eff])
        raw_metrics = truth.compare_raw(got_d_eff, want_d_eff)
        self.assertTrue(raw_metrics["ok"])
        self.assertTrue(raw_metrics["bitwise_equal"])

        want_dir = truth.dir_stage_proxy(want_d_eff)
        got_dir = truth.dir_stage_proxy(got_d_eff)
        self.assertEqual([truth.f32_bits(x) for x in got_dir], [truth.f32_bits(x) for x in want_dir])

        want_pixels = truth.pixel_proxy(want_dir)
        got_pixels = truth.pixel_proxy(got_dir)
        pixel_metrics = truth.parity_metrics(got_pixels, want_pixels)
        self.assertTrue(pixel_metrics["ok"])
        self.assertTrue(pixel_metrics["bitwise_equal"])
        for channel in ("R", "G", "B"):
            self.assertLessEqual(
                pixel_metrics["per_channel"][channel]["max_abs_float"],
                truth.FLOAT_TOLERANCE,
            )

    def test_neutral_counterexample_masks_wrong_channel(self) -> None:
        neutral = truth.neutral_counterexample_fixture()
        want_d_eff = truth.baseline_dir_eff(neutral["d_in"], neutral["d1"], neutral["d1_flat"])
        wrong_d_eff = truth.wrong_channel_dir_eff(neutral["d_in"], neutral["d1"], neutral["d1_flat"])
        # Neutral R=G=B data hides a channel rotation; this is the masking trap.
        self.assertEqual([truth.f32_bits(x) for x in wrong_d_eff], [truth.f32_bits(x) for x in want_d_eff])
        self.assertTrue(truth.compare_raw(wrong_d_eff, want_d_eff)["ok"])

        color = truth.color_edge_fixture()
        want_color = truth.baseline_dir_eff(color["d_in"], color["d1"], color["d1_flat"])
        wrong_color = truth.wrong_channel_dir_eff(color["d_in"], color["d1"], color["d1_flat"])
        raw_bad = truth.compare_raw(wrong_color, want_color)
        self.assertFalse(raw_bad["ok"])
        self.assertFalse(raw_bad["bitwise_equal"])
        self.assertTrue(any(v["outlier_count"] > 0 for v in raw_bad["per_channel"].values()))
        dir_want = truth.dir_stage_proxy(want_color)
        dir_bad = truth.dir_stage_proxy(wrong_color)
        pixel_want = truth.pixel_proxy(dir_want)
        pixel_bad = truth.pixel_proxy(dir_bad)
        pixel_bad_metrics = truth.parity_metrics(pixel_bad, pixel_want)
        self.assertFalse(pixel_bad_metrics["ok"])
        self.assertTrue(any(v["outlier_count"] > 0 for v in pixel_bad_metrics["per_channel"].values()))

    def test_operand_order_error_detected(self) -> None:
        color = truth.color_edge_fixture()
        d_in, d1, d1_flat = color["d_in"], color["d1"], color["d1_flat"]
        want = truth.baseline_dir_eff(d_in, d1, d1_flat)
        swapped = [truth.f32(truth.f32(x + y) - z) for x, y, z in zip(d_in, d1_flat, d1)]
        result = truth.compare_raw(swapped, want)
        self.assertFalse(result["ok"])
        self.assertFalse(result["bitwise_equal"])

    def test_threshold_boundaries(self) -> None:
        tol = truth.f32(1e-5)
        self.assertTrue(truth.compare_raw([tol], [0.0], float_tol=tol)["ok"])
        self.assertFalse(truth.compare_raw([tol], [0.0], float_tol=tol * 0.5)["ok"])
        self.assertFalse(truth.compare_raw([0.0, 1.0], [0.0])["ok"])

        # Default 1e-5 outlier fraction with >1 code difference and float <= 3e-5.
        n = 100_000
        jump = truth.f32(1.5 / 65535.0)
        want = [0.0] * n
        one_outlier = [jump] + [0.0] * (n - 1)
        two_outliers = [jump, jump] + [0.0] * (n - 2)
        good = truth.compare_raw(one_outlier, want)
        self.assertTrue(good["ok"], good)
        self.assertEqual(good["outlier_count"], 1)
        self.assertEqual(good["outlier_fraction"], 1e-5)
        bad = truth.compare_raw(two_outliers, want)
        self.assertFalse(bad["ok"], bad)
        self.assertEqual(bad["outlier_count"], 2)

        # parity_metrics mirrors count diff > 1 (not >= 1) semantics.
        want_value = (100.49) / 65535.0
        self.assertEqual(truth.to_counts(want_value), 100)
        want_pixels = [want_value] * n
        got_one = list(want_pixels)
        got_one[0] = 101 / 65535.0
        metrics_one = truth.parity_metrics(got_one, want_pixels)
        self.assertTrue(metrics_one["ok"], metrics_one)
        self.assertEqual(metrics_one["outlier_count"], 0)
        self.assertEqual(metrics_one["max_count_delta"], 1)
        got_two = list(want_pixels)
        got_two[0] = 102 / 65535.0
        metrics_two = truth.parity_metrics(got_two, want_pixels)
        self.assertTrue(metrics_two["ok"], metrics_two)
        self.assertEqual(metrics_two["outlier_count"], 1)
        self.assertEqual(metrics_two["max_count_delta"], 2)
        self.assertLessEqual(metrics_two["max_abs_float"], truth.FLOAT_TOLERANCE)
        got_two_more = list(got_two)
        got_two_more[1] = 102 / 65535.0
        metrics_two_more = truth.parity_metrics(got_two_more, want_pixels)
        self.assertFalse(metrics_two_more["ok"], metrics_two_more)
        self.assertEqual(metrics_two_more["outlier_count"], 2)

    def test_repeat_determinism_requires_bitwise(self) -> None:
        fixture = truth.color_edge_fixture()
        first = truth.candidate_dir_eff(fixture["d_in"], fixture["d1"], fixture["d1_flat"])
        second = truth.candidate_dir_eff(fixture["d_in"], fixture["d1"], fixture["d1_flat"])
        self.assertEqual([truth.f32_bits(x) for x in first], [truth.f32_bits(x) for x in second])
        perturbed = list(first)
        perturbed[0] = truth.f32(first[0] + 1e-6)
        metrics = truth.compare_raw(perturbed, first)
        self.assertFalse(metrics["bitwise_equal"])
        self.assertLessEqual(metrics["max_abs_float"], truth.FLOAT_TOLERANCE)


if __name__ == "__main__":
    unittest.main()
