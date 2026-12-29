"""Offline checks for the actual acquisition gate, with no process or device."""
import copy
import unittest

import numpy as np

import capture
import independent
from checks import Trial, delta, frame, original
from prepare import apply


class Controls(unittest.TestCase):
    def setUp(self):
        self.args = original.request("preview", "brush", 1)
        self.reply = dict(
            generation=2, tier="live", process_version=2, print_cached=False,
            image=dict(source_width=320, source_height=240, width=192, height=144, processed=True,
                       row_bytes=1536, format="rgba16", color_space="sRGB",
                       geometry=copy.deepcopy(self.args["geometry"])),
            optical_dodge_burn=dict(active=True, uploaded=False, width=320, height=240, bytes=307200, ms=0),
        )
        self.blank = np.zeros((144, 192, 4), "<u2")
        self.blank[:, :, 3] = 65535
        self.blank[:, :, 1] = 1
        self.cold = self.blank.copy()
        self.cold[41, 46, 0] = 999
        self.wrong = self.blank.copy()
        self.wrong[41, 145, 0] = 999

    def test_witnesses(self):
        for arm in "MCGU":
            trial = Trial(arm, {})
            trial.frames.update(blankF=self.blank, coldF=self.cold)
            self.reply["print_cached"] = arm != "C"
            sample = self.cold if arm == "C" else self.wrong
            trial.check("flip2", "F", self.args, self.reply, sample.tobytes())
            other = self.wrong if arm == "C" else self.cold
            with self.assertRaisesRegex(ValueError, "signature"):
                trial.preview("flip2", "F", other)

    def test_bad_metadata(self):
        for key, value in (("print_cached", True), ("generation", 1), ("process_version", 1)):
            with self.assertRaises(ValueError):
                frame("C", "flip2", "F", self.args, dict(self.reply, **{key: value}), self.cold.tobytes())
        self.reply["image"]["geometry"]["flipH"] = False
        with self.assertRaisesRegex(ValueError, "geometry"):
            frame("C", "flip2", "F", self.args, self.reply, self.cold.tobytes())

    def test_bad_payload(self):
        raw = self.cold.tobytes()
        for altered in (raw[:-1], raw[:-1] + b"\0", b"\0" * len(raw)):
            with self.assertRaises(ValueError):
                frame("C", "flip2", "F", self.args, self.reply, altered)

    def test_grid(self):
        trial = Trial("G", {})
        trial.frames["grid0"] = self.cold
        trial.grid("grid1", self.cold)
        with self.assertRaisesRegex(ValueError, "discrimination"):
            trial.grid("grid1", self.wrong)
        self.assertEqual(delta(self.cold, self.wrong)["box"], [46, 41, 145, 41])

    def test_reversal(self):
        chunks = [(b"source", b"change")]
        self.assertEqual(apply(apply(b"source", chunks), chunks, reverse=True), b"source")
        for invalid in (b"", b"sourcesource"):
            with self.assertRaises(ValueError):
                apply(invalid, chunks)

    def test_inputs_and_requests(self):
        self.assertEqual(independent.fixture("A"), original.fixture())
        for name, key in (("flip2", 1), ("pan2", 2), ("blankP", 2)):
            args = original.request("preview", "blank" if name == "blankP" else "brush", key)
            self.assertEqual(independent.request(name, "s1", 1), dict(args, generation=1, session="s1"))
        self.assertEqual(capture.GRID, independent.GRID)


if __name__ == "__main__":
    unittest.main()
