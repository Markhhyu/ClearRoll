"""Anchor and isolation tests against the checked-out research source."""

import unittest
from pathlib import Path

from instrument import instrument
from native_window import windowed

ENGINE = Path(__file__).resolve().parents[3]
SOURCE = (ENGINE / "src/pipeline/engine.cpp").read_text(encoding="utf-8")
VIEW = (ENGINE / "src/pipeline/view_process.cpp").read_text(encoding="utf-8")
HANDLERS = (ENGINE / "host/session_handlers.cpp").read_text(encoding="utf-8")


class ProbeTest(unittest.TestCase):
    def test_actual_transfer(self):
        engine, view = instrument(SOURCE, VIEW)
        self.assertIn("if (delivery)", engine)
        self.assertIn("working_linear || !request.no_film || request.proof_long_edge", engine)
        self.assertIn('"{\\"lightness_compression_active\\":false}"', engine)
        self.assertLess(view.index("linear input mismatch"), view.index("if(apply_gamut){"))
        self.assertLess(view.index('"spk_cam16ucs_compress"'), view.index("cam_dispatched=true"))
        self.assertLess(view.index("cam_dispatched=true"), view.index("RAW01C_RECEIPT"))
        self.assertNotIn("RAW01C", SOURCE + VIEW + HANDLERS)

    def test_anchor_drift(self):
        for engine, view in ((SOURCE + SOURCE, VIEW), (SOURCE, ""), ("", VIEW)):
            with self.assertRaises(ValueError):
                instrument(engine, view)

    def test_window_is_opt_in_at_build_time(self):
        engine, _ = instrument(SOURCE, VIEW)
        self.assertNotIn("invalid research window", engine)
        local, handlers = windowed(engine, HANDLERS)
        self.assertLess(local.index("dispatch_bayer_demosaic(engine->gpu"), local.index("invalid research window"))
        self.assertIn("std::memcpy(tile.data()", local)
        self.assertIn('opened.at("meta")', handlers)
        self.assertIn('staged.decoded.frame.width = int(w)', handlers)
        self.assertIn('staged.decoded.frame.height = int(h)', handlers)
        self.assertLess(handlers.index('research window requires'), handlers.index('handle = spk::view::open_bayer'))
        self.assertIn('!staged.bayer || (staged.gpu_lens && staged.gpu_lens->info.applied)', handlers)
        with self.assertRaises(ValueError):
            windowed(local, handlers)

    def test_window_receipt_and_parity(self):
        local, _ = windowed(SOURCE, HANDLERS)
        self.assertIn("(src.w >= src.h ? 3072u : 2048u) / scale", local)
        self.assertIn("(src.w >= src.h ? 2048u : 3072u) / scale", local)
        self.assertIn("(x | y | (src.w-width) | (src.h-height)) & 1u", local)
        self.assertIn('std::getenv("RAW01C_WINDOW")', local)
        self.assertIn("unsigned(x), unsigned(y), width, height", local)
        self.assertLess(local.index("src.buf.reset();"), local.index("upload(tile.data()"))
        with self.assertRaises(ValueError):
            windowed(SOURCE, HANDLERS + HANDLERS)
