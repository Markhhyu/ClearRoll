"""CPU tests for the RAW-03C out-of-tree instrumentation generator."""

from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import raw03c_instrument as inst

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]


def baseline_sources() -> dict[str, str]:
    return {rel: (REPO / rel).read_text(encoding="utf-8") for rel in inst.SOURCES}


class InstrumentSourcesTest(unittest.TestCase):
    def test_transform_and_binding(self):
        sources = baseline_sources()
        modified = inst.instrument_sources(sources)
        self.assertEqual(set(modified), set(inst.SOURCES))
        slang = modified["engine/src/shaders/shared/layer2_linear.slang"]
        comp = modified["engine/src/shaders/vulkan/spk_view_grade_linear.comp"]
        view = modified["engine/src/pipeline/view_process.cpp"]
        self.assertIn("raw03c_D2", slang)
        self.assertIn("raw03c_D2_tone", slang)
        self.assertIn("raw03c_D2_tone_0", comp)
        self.assertIn("RAW03C_OP D2 k<0 impossible", view)
        self.assertIn("raw03c_k = 1.0 + 1.2 * (raw03c_cv / 100.0)", view)
        self.assertIn("if (!(j > 1e-12))", slang)
        self.assertIn("if(!(j_0 > 1e-12))", comp)
        self.assertIn("const float j = 1.5 * t;", slang)
        self.assertIn("torig = (k / 3.0) * y * r * r;", slang)
        self.assertIn("return max(1e-12, torig);", slang)
        self.assertIn("return rgb * max(1e-12 / y, (k / 3.0) * r * r);", slang)
        self.assertIn("const float torig = k * (y - t);", slang)
        self.assertIn("float j_0 = 1.5 * t_0;", comp)
        self.assertIn("torig_0 = (k_0 / 3.0) * y_0 * r_0 * r_0;", comp)
        self.assertIn("return max(1e-12, torig_0);", comp)
        self.assertIn("return rgb_0 * max(1e-12 / y_0, (k_0 / 3.0) * r_0 * r_0);", comp)
        self.assertIn("float torig_0 = k_0 * (y_0 - t_0);", comp)
        self.assertIn("raw03c_C1", slang)
        self.assertIn("raw03c_D", slang)
        self.assertIn("settings[61]", slang)
        self.assertIn("raw03c_D2_0", comp)
        self.assertIn("raw03c_C1_0", comp)
        self.assertIn("raw03c_D_0", comp)
        self.assertIn("settings_0._data[uint(61)]", comp)
        digest = hashlib.sha256(slang.encode()).hexdigest()
        self.assertIn(f"// Source SHA256: {digest}", comp.splitlines()[2])
        # The A arm keeps the exact baseline expression string.
        self.assertIn(
            "_S11 = 0.18000000715255737 + (_S10 - 0.18000000715255737) * (1.0 + contrast_0 * 1.2000000476837158);",
            comp)
        self.assertIn("raw03c::op_code", view)
        self.assertIn("RAW03C_OP C/D/D2 requires PV2 linear grade", view)
        self.assertIn("std::atomic<unsigned> raw03c_calls", view)
        self.assertIn("raw03c_call", view)
        self.assertIn("#include <atomic>", view)
        self.assertIn("arm_requested", view)
        self.assertIn("arm_effective", view)
        self.assertIn("campaign_kind", view)
        self.assertIn("timing_claims_allowed", view)
        self.assertIn("RAW03C_OP", (HERE / "raw03c_tap.hpp").read_text(encoding="utf-8"))
        self.assertIn("empty or other values rejected",
                      (HERE / "raw03c_tap.hpp").read_text(encoding="utf-8"))
        self.assertIn('dump_image(gpu,print,"grade_in"', view)
        self.assertIn('dump_image(gpu,current,"grade"', view)
        self.assertIn('write_text("path"', view)
        self.assertIn('"probe\\":\\"raw03c\\"', view)
        self.assertIn("u[61]=float(raw03c_op);", view)
        self.assertIn("if (g < 1.0)", slang)
        self.assertIn("if(g_0 < 1.0)", comp)
        self.assertIn("max(gA, 0.05)", slang)
        self.assertIn("max(gA_0, 0.05000000074505806)", comp)
        self.assertIn("(2.0 - u) * (2.0 - u)", slang)
        self.assertIn("(2.0 - u_0) * (2.0 - u_0)", comp)
        gpu = modified["engine/src/gpu/vulkan_gpu.cpp"]
        engine = modified["engine/src/pipeline/engine.cpp"]
        self.assertIn("pHeapSizeLimit", gpu)
        self.assertIn("RAW01D_HEAPS", gpu)
        self.assertIn("RAW01D_STAGES", engine)
        self.assertIn('j.set("audit_faults"', engine)
        self.assertIn('j.set("pending_bytes"', engine)

    def test_bounded_only(self):
        key = inst.HEAP_SOURCES[0]
        text = (REPO / key).read_text(encoding="utf-8")
        out = inst.bounded_only_sources({key: text})[key]
        self.assertIn("pHeapSizeLimit", out)
        self.assertNotIn("RAW01D_HEAPS", out)
        self.assertNotIn("audit_faults", out)
        with self.assertRaises(ValueError):
            inst.bounded_only_sources({key: out})

    def test_rejects_tampered_anchor(self):
        sources = baseline_sources()
        key = "engine/src/pipeline/view_process.cpp"
        sources[key] = sources[key].replace("raw03c", "raw03c")
        sources[key] = sources[key].replace("Image current=allocate(gpu,print.w,print.h,error);if(!current.valid())return false;",
                                            "Image current=allocate(gpu,print.w,print.h,error);if(!current.valid())return false; // x")
        with self.assertRaises(ValueError):
            inst.instrument_sources(sources)

    def test_refuses_repo_worktree(self):
        with self.assertRaises(ValueError):
            inst.apply_to_tree(REPO)

    def test_apply_to_fresh_tree_and_reject_reinstrument(self):
        sources = baseline_sources()
        with tempfile.TemporaryDirectory(prefix="raw03c-instrument-") as tmp:
            fresh = Path(tmp) / "fresh"
            for rel, text in sources.items():
                path = fresh / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8", newline="\n")
            # Deterministic manual-fallback path even if slangc is on PATH.
            with mock.patch.object(inst, "_find_slangc", return_value=None):
                written = inst.apply_to_tree(fresh)
            self.assertEqual(written, [inst.HEADER, *inst.SOURCES])
            self.assertTrue((fresh / inst.HEADER).is_file())
            self.assertIn("raw03c::", (fresh / "engine/src/pipeline/view_process.cpp").read_text(encoding="utf-8"))
            with self.assertRaises(ValueError):
                inst.apply_to_tree(fresh)
            # bounded-only control tree
            control = Path(tmp) / "control"
            key = inst.HEAP_SOURCES[0]
            path = control / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(sources[key], encoding="utf-8", newline="\n")
            written = inst.apply_to_tree(control, bounded_only=True)
            self.assertEqual(written, [key])
            self.assertIn("pHeapSizeLimit", path.read_text(encoding="utf-8"))
            with self.assertRaises(ValueError):
                inst.apply_to_tree(control, bounded_only=True)
            # Reparse/junction rejection is covered by the existing RAW03A
            # guard; here we verify hard-link rejection.
            other = Path(tmp) / "hardlink"
            other.mkdir()
            for rel in inst.SOURCES:
                path = other / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(sources[rel], encoding="utf-8", newline="\n")
            target = other / "engine/src/pipeline/view_process.cpp"
            link = other / "engine/src/pipeline/hard.cpp"
            try:
                import os
                os.link(target, link)
            except OSError:
                self.fail("hard links unavailable")
            with self.assertRaises(ValueError):
                inst.apply_to_tree(other)

    def test_slangc_discovery_no_fixed_fallback(self):
        with tempfile.TemporaryDirectory(prefix="raw03c-slangc-") as tmp:
            root = Path(tmp)
            explicit = root / "explicit.exe"
            env_bin = root / "env.exe"
            path_bin = root / "path.exe"
            for item in (explicit, env_bin, path_bin):
                item.write_text("x", encoding="utf-8")
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("RAW03C_SLANGC", None)
                with mock.patch.object(inst.shutil, "which", return_value=None):
                    self.assertIsNone(inst._find_slangc(None))
                os.environ["RAW03C_SLANGC"] = str(env_bin)
                with mock.patch.object(inst.shutil, "which", return_value=None):
                    self.assertEqual(inst._find_slangc(None), str(env_bin))
                self.assertEqual(inst._find_slangc(str(explicit)), str(explicit))
                os.environ.pop("RAW03C_SLANGC", None)
                with mock.patch.object(inst.shutil, "which", return_value=str(path_bin)):
                    self.assertEqual(inst._find_slangc(None), str(path_bin))
        source = (HERE / "raw03c_instrument.py").read_text(encoding="utf-8")
        forbidden = "E:" + chr(92) + "agent"
        self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
