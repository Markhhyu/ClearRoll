"""CPU-only drift, separation and guard tests. Never run a host in CI."""

import unittest

from film_probe import SOURCE, instrument
from heap_probe import bounded, ledger
from memory_guard import with_memory
from recipe import film_delta, matched

ENGINE = (SOURCE / "pipeline/engine.cpp").read_text(encoding="utf8")
VIEW = (SOURCE / "pipeline/view_process.cpp").read_text(encoding="utf8")
GPU = (SOURCE / "gpu/vulkan_gpu.cpp").read_text(encoding="utf8")
SHADER = (SOURCE / "shaders/vulkan/spk_cam16ucs_body.glsl").read_text(encoding="utf8")


class Sink:
    def _record(self, stage, flags, **fields):
        return stage, flags, fields


class ProbeTest(unittest.TestCase):
    def test_full_recipe(self):
        reference = film_delta(1536, 1024)
        self.assertEqual(reference["film_format_mm"], 36)
        self.assertEqual(film_delta(1200, 1600)["film_format_mm"], 32)
        export = reference.copy()
        del export["preview_long_edge"]
        self.assertTrue(matched(reference, reference, export, 1536, 1024))
        for key, value in (("film_format_mm", 35), ("scanner_unsharp_amount", 0.7),
                           ("grain_sublayers_active", True), ("halation_renormalize", True),
                           ("filter_shift_scale", 1), ("preview_long_edge", 1600)):
            self.assertFalse(matched(reference, {**reference, key: value}, export, 1536, 1024))
        self.assertFalse(matched(reference, reference, {}, 1536, 1024))
        self.assertFalse(matched(reference, reference, {**export, "grain_seed": True}, 1536, 1024))
        with self.assertRaises(ValueError):
            film_delta(True, 800)

    def test_memory(self):
        for stage, floor in (("idle", 16384), ("preview", 6144), ("drain", 6144)):
            for ram, commit, expected in (
                (floor + 1, floor + 1, []),
                (floor, 20000, ["sys_mem_breach"]),
                (20000, floor, ["commit_breach"]),
                (0, 0, ["sys_mem_breach", "commit_breach"]),
                (True, 20000, ["sys_mem_missing"]),
            ):
                with self.subTest(stage=stage, ram=ram, commit=commit):
                    monitor = with_memory(Sink, lambda a=ram, b=commit: (a, b))()
                    _, flags, row = monitor._record(stage, [], complete=True)
                    self.assertEqual(flags, expected)
                    self.assertEqual(row["complete"], not expected)

    def test_prior_breach_is_permanent(self):
        monitor = with_memory(Sink, lambda: (30000, 30000))()
        _, flags, row = monitor._record("export", ["stage_budget"], complete=True)
        self.assertEqual(flags, ["stage_budget"])
        self.assertFalse(row["complete"])

    def test_allocation(self):
        variant = bounded(GPU)
        self.assertNotIn("RAW01D", variant)
        self.assertLess(variant.index("pHeapSizeLimit"), variant.index("result = vmaCreateAllocator"))
        for anchor in ("local_count!=1 || other_count!=1", "1536ull:7168ull", "!is_device_heap(i)",
                       "VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT",
                       "b.bytes >= (64ull<<20)", "vma_alloc.memoryTypeBits = mask"):
            self.assertIn(anchor, variant)
        gpu, engine = ledger(variant, ENGINE)
        self.assertIn("pending_held + now.audit.over_releases", engine)
        self.assertIn("reclaim_while_encoding + now.audit.live_underflows", engine)
        self.assertIn("!staging && !is_device_heap", gpu)
        self.assertNotIn("RAW01D_ARM", engine)

    def test_control(self):
        engine, view = instrument(ENGINE, VIEW, SHADER)
        self.assertIn("delivery = working_linear ||", engine)
        self.assertIn("request.no_film || request.proof_long_edge || !request.rgba16", engine)
        self.assertIn("if (auto path = std::getenv(\"RAW01D_REFERENCE\"))", view)
        self.assertLess(view.index("linear input mismatch"), view.index("if(apply_gamut){"))
        self.assertLess(view.index("k[12]="), view.index('"spk_cam16ucs_compress"'))
        self.assertNotIn("k[15]=", view)
        self.assertLess(view.index("cam_dispatched=true"), view.index("RAW01D_RECEIPT"))
        self.assertNotIn("RAW01C_", engine + view)
        self.assertNotIn("RAW01D", ENGINE + VIEW + GPU)

    def test_drift(self):
        for text in ("", GPU + GPU):
            with self.assertRaises(ValueError):
                bounded(text)
        for bad in ("", SHADER + SHADER, SHADER.replace("constants.value[12]", "constants.value[13]")):
            with self.assertRaises(ValueError):
                instrument(ENGINE, VIEW, bad)
        with self.assertRaises(ValueError):
            instrument(ENGINE + ENGINE, VIEW, SHADER)
