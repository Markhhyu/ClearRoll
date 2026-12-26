"""CPU tests for RAW-03D out-of-tree low-light instrumentation generator."""
from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import raw03d_instrument as inst

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]


def baseline_sources() -> dict[str, str]:
    return {rel: (REPO / rel).read_text(encoding="utf-8") for rel in inst.SOURCES}


class InstrumentTest(unittest.TestCase):
    def test_transform_and_stage_hooks(self):
        sources = baseline_sources()
        modified = inst.instrument_sources(sources)
        self.assertEqual(set(modified), set(inst.SOURCES))
        view = modified["engine/src/pipeline/view_process.cpp"]
        engine = modified["engine/src/pipeline/engine.cpp"]
        slang = modified["engine/src/shaders/shared/layer2_linear.slang"]
        comp = modified["engine/src/shaders/vulkan/spk_view_grade_linear.comp"]
        self.assertIn('#include "raw03d_tap.hpp"', view)
        self.assertIn("raw03d::op_code", view)
        self.assertIn("RAW03D_OP D2 requires PV2 linear grade", view)
        self.assertIn("RAW03D_OP D2 k<0 impossible", view)
        self.assertIn("raw03d::validate_env", view)
        self.assertIn("RAW03D_DUMP_DIR requires PV2 linear grade", view)
        self.assertIn('raw03d::dump_f32_image(gpu,print,"linear_in"', view)
        self.assertIn('raw03d::dump_f32_image(gpu,current,"grade"', view)
        self.assertIn('raw03d::dump_f32_image(gpu,current,"convert"', view)
        self.assertIn("raw03d::dump_packed16(gpu,packed.get(),bytes", view)
        self.assertIn('"out16"', view)
        self.assertIn('"probe\\":\\"raw03d\\"', view)
        self.assertIn('"raw03d_op\\":\\"', view)
        self.assertIn("arm_requested", view)
        self.assertIn("arm_effective", view)
        self.assertIn("campaign_kind", view)
        self.assertIn("timing_claims_allowed", view)
        self.assertIn("raw03d::stage_config_json", view)
        self.assertIn("u[61]=float(raw03d_op);", view)
        self.assertIn('raw03d::stage_enabled("out16") && bits==16u', view)
        self.assertNotIn("out16 stage requires 16-bit output", view)
        self.assertIn('#include "raw03d_tap.hpp"', engine)
        self.assertIn("raw03d::begin_call", engine)
        self.assertIn("!request.proof_long_edge", engine)
        self.assertIn("!request.export_intent", engine)
        self.assertIn("RAW03D_FIRST_ONLY first preview requires full frame", engine)
        self.assertIn("source.w != session->source.w", engine)
        self.assertIn("source.h != session->source.h", engine)
        self.assertIn("request.tier != \"full\"", engine)
        self.assertIn("request.long_edge != 0", engine)
        self.assertIn('raw03d::dump_f32_image(gpu, source, "film_in"', engine)
        self.assertIn('raw03d::dump_f32_image(gpu, negative, "film_negative"', engine)
        self.assertIn("raw03d_D2", slang)
        self.assertIn("raw03d_D2_tone", slang)
        self.assertIn("settings[61]", slang)
        self.assertIn("raw03d_D2_0", comp)
        self.assertIn("raw03d_D2_tone_0", comp)
        self.assertIn("settings_0._data[uint(61)]", comp)
        self.assertIn("if (!(j > 1e-12))", slang)
        self.assertIn("if(!(j_0 > 1e-12))", comp)
        self.assertIn("max(1e-12, torig)", slang)
        self.assertIn("max(1e-12, torig_0)", comp)
        self.assertIn("k * (y - t)", slang)
        self.assertIn("k_0 * (y_0 - t_0)", comp)
        digest = hashlib.sha256(slang.encode()).hexdigest()
        self.assertIn(f"// Source SHA256: {digest}", comp.splitlines()[2])
        # A arm keeps exact baseline expression.
        self.assertIn(
            "_S11 = 0.18000000715255737 + (_S10 - 0.18000000715255737) * (1.0 + contrast_0 * 1.2000000476837158);",
            comp)
        # No C/D/D3 operators or raw03c names.
        for text in (view, engine, slang, comp):
            self.assertNotIn("raw03c", text)
            self.assertNotIn("raw03d_C", text)
            self.assertNotIn("raw03d_D3", text)
        self.assertIn("pHeapSizeLimit", modified["engine/src/gpu/vulkan_gpu.cpp"])
        self.assertIn("RAW01D_HEAPS", modified["engine/src/gpu/vulkan_gpu.cpp"])
        self.assertIn("RAW01D_STAGES", engine)
        header = (HERE / "raw03d_tap.hpp").read_text(encoding="utf-8")
        self.assertIn("RAW03D_OP", header)
        self.assertIn("RAW03D_DUMP_DIR", header)
        self.assertIn("RAW03D_STAGES", header)
        self.assertIn("RAW03D_CHUNK_ROWS", header)
        self.assertIn("RAW03D_FIRST_ONLY", header)
        self.assertIn("expected exact A or D2", header)
        self.assertIn("film_in", header)
        self.assertIn("film_negative", header)
        self.assertIn("dump_packed16", header)
        self.assertIn("begin_call", header)
        self.assertIn("stage_readback", header)
        self.assertIn("first_preview", header)
        self.assertIn("g_first_preview_claimed", header)
        self.assertIn("if (bits != 16u) return true;", header)
        self.assertNotIn("raw03c", header)
        self.assertFalse(header.endswith("\n\n"))

    def test_bounded_only(self):
        key = inst.HEAP_SOURCES[0]
        text = (REPO / key).read_text(encoding="utf-8")
        out = inst.bounded_only_sources({key: text})[key]
        self.assertIn("pHeapSizeLimit", out)
        self.assertNotIn("RAW01D_HEAPS", out)
        self.assertNotIn("audit_faults", out)
        with self.assertRaises(ValueError):
            inst.bounded_only_sources({key: out})

    def test_apply_to_fresh_tree_and_reject_reinstrument(self):
        with tempfile.TemporaryDirectory(prefix="raw03d-instrument-") as tmp:
            fresh = Path(tmp) / "fresh"
            fresh.mkdir()
            for rel in inst.SOURCES:
                path = fresh / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text((REPO / rel).read_text(encoding="utf-8"),
                                encoding="utf-8", newline="\n")
            with mock.patch.object(inst, "_find_slangc", return_value=None):
                written = inst.apply_to_tree(fresh)
            self.assertEqual(written, [inst.HEADER, *inst.SOURCES])
            self.assertTrue((fresh / inst.HEADER).is_file())
            self.assertEqual((fresh / inst.HEADER).read_text(encoding="utf-8"),
                             (HERE / "raw03d_tap.hpp").read_text(encoding="utf-8"))
            view = (fresh / "engine/src/pipeline/view_process.cpp").read_text(encoding="utf-8")
            self.assertIn("raw03d::op_code", view)
            self.assertIn("raw03d::dump_f32_image", view)
            with self.assertRaises(ValueError):
                with mock.patch.object(inst, "_find_slangc", return_value=None):
                    inst.apply_to_tree(fresh)
            # Hard-link rejection on a separate copy.
            other = Path(tmp) / "other"
            other.mkdir()
            for rel in inst.SOURCES:
                path = other / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text((REPO / rel).read_text(encoding="utf-8"),
                                encoding="utf-8", newline="\n")
            target = other / "engine/src/pipeline/view_process.cpp"
            link = other / "engine/src/pipeline/view_process_link.cpp"
            os.link(target, link)
            with self.assertRaises(ValueError):
                inst.apply_to_tree(other)

    def test_refuses_repo_worktree(self):
        with self.assertRaises(ValueError):
            inst.apply_to_tree(REPO)

    def test_slangc_discovery_no_fixed_fallback(self):
        with tempfile.TemporaryDirectory(prefix="raw03d-slangc-") as tmp:
            root = Path(tmp)
            explicit = root / "explicit-slangc.exe"
            env_bin = root / "env-slangc.exe"
            path_bin = root / "path-slangc.exe"
            for p in (explicit, env_bin, path_bin):
                p.write_text("stub", encoding="utf-8")
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("RAW03D_SLANGC", None)
                with mock.patch.object(inst.shutil, "which", return_value=None):
                    self.assertIsNone(inst._find_slangc(None))
                os.environ["RAW03D_SLANGC"] = str(env_bin)
                with mock.patch.object(inst.shutil, "which", return_value=None):
                    self.assertEqual(inst._find_slangc(None), str(env_bin))
                self.assertEqual(inst._find_slangc(str(explicit)), str(explicit))
                os.environ.pop("RAW03D_SLANGC", None)
                with mock.patch.object(inst.shutil, "which", return_value=str(path_bin)):
                    self.assertEqual(inst._find_slangc(None), str(path_bin))
        source = (HERE / "raw03d_instrument.py").read_text(encoding="utf-8")
        forbidden = "E:" + chr(92) + "agent"
        self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
