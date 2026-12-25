"""CPU-only drift and separation tests for the out-of-tree probe generator."""

from __future__ import annotations

import hashlib
import shutil
import tempfile
import unittest
from pathlib import Path

import instrument

REPO = Path(__file__).resolve().parents[4]
SOURCES = {rel: (REPO / rel).read_text(encoding="utf-8") for rel in instrument.SOURCES}


class InstrumentTest(unittest.TestCase):
    def test_repository_sources_are_uninstrumented(self):
        for rel, text in SOURCES.items():
            self.assertNotIn("raw03a::", text, rel)
            self.assertNotIn("raw03a_flags", text, rel)

    def test_generated_markers_and_binding_counts(self):
        out = instrument.instrument_sources(SOURCES)
        raw = out["engine/src/io/raw_decoder.cpp"]
        self.assertIn('#include "raw03a_tap.hpp"', raw)
        self.assertIn("raw03a::write_raw(info, result.bayer.data(), error)", raw)
        self.assertLess(raw.index("raw03a::write_raw"), raw.index("out = std::move(result)"))
        engine = out["engine/src/pipeline/engine.cpp"]
        self.assertIn("raw03a::HighlightTap raw03a_highlight;", engine)
        self.assertIn("raw03a_highlight.rows(", engine)
        self.assertIn("raw03a::dump_demosaic(gpu, out_rgb", engine)
        self.assertIn('raw03a::dump_image(gpu, print, "print"', engine)
        self.assertIn("gpu::Arg::buf(raw03a_flags)})) return false;", engine)
        self.assertIn("gpu::Arg::buf(rgb.buf), gpu::Arg::buf(raw03a_flags)", engine)
        view = out["engine/src/pipeline/view_process.cpp"]
        self.assertIn("raw03a_use_flags=!di_lut&&!working_linear", view)
        self.assertIn('raw03a::dump_image(gpu,current,"grade"', view)
        self.assertIn('raw03a::dump_image(gpu,current,"matrix"', view)
        self.assertIn('raw03a::dump_image(gpu,current,"cam16"', view)
        self.assertIn("raw03a::dump_packed(gpu,packed.get()", view)
        self.assertIn("raw03a::write_text(\"path\"", view)
        self.assertIn('raw03a::append_receipt(raw03a_path.str(),error)', view)
        self.assertIn('raw03a_prepack_stage="matrix"', view)
        self.assertIn('raw03a_prepack_stage="cam16"', view)
        self.assertIn('RAW03A_DEMOSAIC', view)
        self.assertIn('RAW03A_OUTPUT', view)
        self.assertIn('invalid RAW03A_DEMOSAIC arm', engine)
        self.assertIn('invalid RAW03A_OUTPUT arm', engine)
        self.assertIn('raw03a_output_override', engine)
        self.assertIn('RAW03A_DEMOSAIC rcd requires at least 9x9', engine)
        gpu = out["engine/src/gpu/vulkan_gpu.cpp"]
        for line in (
            '{"spk_view_grade", 6, kWorkgroup}',
            '{"spk_view_grade_float", 6, kWorkgroup}',
            '{"spk_bayer_demosaic", 5, kWorkgroup}',
            '{"spk_bayer_rcd_finish", 8, kWorkgroup}',
            '{"spk_bayer_rcd_rgb_strip", 8, kWorkgroup}',
        ):
            self.assertIn(line, gpu)
        self.assertIn('{"spk_view_grade_di", 6, kWorkgroup}', gpu)
        self.assertIn('{"spk_view_grade_linear", 5, kWorkgroup}', gpu)
        self.assertIn('{"spk_bayer_chroma_denoise", 3, kWorkgroup}', gpu)
        self.assertIn("pHeapSizeLimit=limits.data()", gpu)
        self.assertIn("RAW01D_HEAPS", gpu)
        self.assertIn("RAW01D_STAGES", engine)
        self.assertIn("audit_faults", engine)
        self.assertIn("pending_bytes", engine)
        self.assertIn("system_peak_", gpu)
        demo = out["engine/src/shaders/vulkan/spk_bayer_demosaic.comp"]
        self.assertIn("binding = 4, std430) buffer Flags", demo)
        self.assertIn("raw03a_flags.v[idx] = r03_f;", demo)
        rcd = out["engine/src/shaders/vulkan/spk_bayer_rcd.comp"]
        self.assertIn("binding = 7, std430) buffer Flags", rcd)
        self.assertIn("raw03a_flags.values[r03_pixel.y * meta.output_width", rcd)
        self.assertEqual(rcd.count("raw03a_flags"), 2)
        grade = out["engine/src/shaders/vulkan/spk_view_grade_body.glsl"]
        self.assertIn("binding=5,std430) buffer Flags", grade)
        self.assertIn("#ifndef SPK_DI_VIEW", grade)
        self.assertEqual(grade.count("raw03a_flags.v[i]=r03_f;"), 1)

    def test_drift_is_rejected(self):
        for rel, transform in instrument.INSTRUMENTERS.items():
            doubled = SOURCES[rel] + SOURCES[rel]
            with self.assertRaises(ValueError, msg=rel):
                transform(doubled)
        with self.assertRaises(ValueError):
            instrument.instrument_sources({**SOURCES, "extra": "x"})
        with self.assertRaises(ValueError):
            instrument.apply_to_tree(REPO)

    def test_bounded_only_control(self):
        key = "engine/src/gpu/vulkan_gpu.cpp"
        out = instrument.bounded_only_sources({key: SOURCES[key]})
        self.assertEqual(set(out), {key})
        self.assertIn("pHeapSizeLimit=limits.data()", out[key])
        self.assertNotIn("raw03a::", out[key])
        self.assertNotIn("raw03a_flags", out[key])
        self.assertNotIn("RAW01D_HEAPS", out[key])
        self.assertNotIn("RAW01D_STAGES", out[key])
        self.assertNotIn("audit_faults", out[key])
        with self.assertRaises(ValueError):
            instrument.bounded_only_sources({key: out[key]})
        with self.assertRaises(ValueError):
            instrument.bounded_only_sources(SOURCES)

    def test_apply_to_tree_is_isolated_and_refuses_rerun(self):
        with tempfile.TemporaryDirectory(prefix="raw03a-instrument-") as tmp:
            fresh = Path(tmp) / "fresh"
            for rel in (*instrument.SOURCES, *instrument.HEADERS):
                dest = fresh / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                source = REPO / rel if rel in instrument.SOURCES else instrument.HERE / Path(rel).name
                shutil.copyfile(source, dest)
            before = {rel: hashlib.sha256((REPO / rel).read_bytes()).hexdigest()
                      for rel in instrument.SOURCES}
            written = instrument.apply_to_tree(fresh)
            self.assertEqual(len(written), len(instrument.SOURCES) + len(instrument.HEADERS))
            self.assertTrue((fresh / "engine/src/io/raw03a_tap.hpp").is_file())
            self.assertTrue((fresh / "engine/src/pipeline/raw03a_gpu_tap.hpp").is_file())
            for rel, digest in before.items():
                self.assertEqual(hashlib.sha256((REPO / rel).read_bytes()).hexdigest(), digest)
                self.assertNotIn("raw03a::", (REPO / rel).read_text(encoding="utf-8"))
            with self.assertRaises(ValueError):
                instrument.apply_to_tree(fresh)
            control = Path(tmp) / "control"
            for rel in instrument.SOURCES:
                dest = control / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO / rel, dest)
            written_control = instrument.apply_to_tree(control, bounded_only=True)
            self.assertEqual(written_control, ["engine/src/gpu/vulkan_gpu.cpp"])
            control_gpu = (control / "engine/src/gpu/vulkan_gpu.cpp").read_text(encoding="utf-8")
            self.assertIn("pHeapSizeLimit=limits.data()", control_gpu)
            self.assertNotIn("raw03a::", control_gpu)
            self.assertNotIn("RAW01D_HEAPS", control_gpu)
            self.assertFalse((control / "engine/src/io/raw03a_tap.hpp").exists())
            self.assertFalse((control / "engine/src/pipeline/raw03a_gpu_tap.hpp").exists())
            # No-op when the stage directory is unset: every writer checks it.
            tap = (fresh / "engine/src/io/raw03a_tap.hpp").read_text(encoding="utf-8")
            self.assertIn("if (stage_dir().empty()) return true;", tap)
            self.assertIn("RAW03A_RECEIPT", tap)
            gpu = (fresh / "engine/src/pipeline/raw03a_gpu_tap.hpp").read_text(encoding="utf-8")
            self.assertIn("if (stage_dir().empty()) return true;", gpu)

    def test_headers_are_balanced(self):
        for name in ("raw03a_tap.hpp", "raw03a_gpu_tap.hpp"):
            text = (Path(__file__).parent / name).read_text(encoding="utf-8")
            self.assertEqual(text.count("{"), text.count("}"), name)
            self.assertEqual(text.count("("), text.count(")"), name)
            self.assertNotIn("\t", text)


if __name__ == "__main__":
    unittest.main()
