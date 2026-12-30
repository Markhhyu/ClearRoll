"""Offline R-05 tests. Expected pixels and route order are specified independently."""

from dataclasses import replace
import struct
import unittest

from output_study import Sample, classify, example, quantization, to8


VIEW = (129, 257, 385, 1, 2, 65535)
FILE = (385, 258, 129, 1, 2, 65535)
INPUT = struct.pack("<6f", .25, .5, .75, -.25, 0, 2)


def records(pv=1, style="none"):
    # The two targets collide in RGB8 at every pixel.
    if pv == 1:
        phases = [
            ("plain", None, VIEW, None, FILE),
            ("base", "matrix", VIEW, "cam16", FILE),
            ("both_off", "matrix", VIEW, "matrix", VIEW),
            ("both_on", "cam16", FILE, "cam16", FILE),
            ("reverse", "cam16", FILE, "matrix", VIEW),
            ("restore", "matrix", VIEW, "cam16", FILE),
        ]
    else:
        phases = [
            ("plain", None, FILE, None, FILE),
            ("base", "cam16_shoulder", FILE, "cam16_shoulder", FILE),
            ("restore", "cam16_shoulder", FILE, "cam16_shoulder", FILE),
        ]
    result = []
    expected = ("fixture-A", "2x1-unscaled", "sRGB", 16)
    for phase, left, a, right, b in phases:
        linear = None if phase == "plain" else INPUT
        for _ in range(2):
            result.append(Sample(len(result) + 1, phase, "view", pv, style, left, linear, a, *expected))
            result.append(Sample(len(result) + 1, phase, "file", pv, style, right, linear, b, *expected))
    return result


class Precision(unittest.TestCase):
    def test_integer_bins(self):
        self.assertEqual([to8(i) for i in range(65536)], [(i + 128) // 257 for i in range(65536)])
        self.assertEqual(quantization(), dict(levels=256, hidden_adjacent=65280,
                                              max_hidden_delta=256, min_delta_at_514=2))
        self.assertEqual((to8(128), to8(129), to8(65406), to8(65407)), (0, 1, 254, 255))
        for invalid in (-1, True, 65536, 255.0):
            with self.assertRaises(ValueError):
                to8(invalid)

    def test_equal_bytes_can_hide_different_words(self):
        self.assertNotEqual(VIEW, FILE)
        for endpoint in (VIEW, FILE):
            self.assertEqual(tuple(map(to8, endpoint)), (1, 1, 1, 0, 0, 255))
        sample = example()
        self.assertEqual(tuple(map(to8, sample[0].rgb)), (100, 100, 100, 0, 255, 100))
        self.assertEqual(tuple(map(to8, sample[1].rgb)), (100, 100, 100, 2, 255, 100))
        self.assertEqual(classify(sample, 1, "2383"), "consistent_with_transform")

    def test_lower_bounds_for_published_channel_peaks(self):
        values = [to8(x) for x in range(65536)]
        for span, minimum in ((45136, 175), (17688, 68), (18779, 73)):
            self.assertEqual(min(b - a for a, b in zip(values, values[span:])), minimum)


class Cross(unittest.TestCase):
    def test_independent_cells(self):
        for style in ("none", "2383", "2393"):
            self.assertEqual(classify(records(1, style), 1, style), "consistent_with_transform")
            self.assertEqual(classify(records(2, style), 2, style), "no_difference")
        flat = [replace(s, rgb=VIEW) for s in records()]
        self.assertEqual(classify(flat, 1, "none"), "no_difference")

    def test_declared_branch_alone_does_not_explain_pixels(self):
        for phase, expected in (("plain", "control_failed"), ("restore", "control_failed"),
                                ("both_off", "same_route_residual"), ("both_on", "same_route_residual"),
                                ("reverse", "reverse_failed")):
            # Change both repeats. In reverse this preserves the absolute error
            # exactly but fails to exchange the reference images.
            bad = [replace(s, rgb=FILE if s.rgb == VIEW else VIEW) if s.phase == phase else s
                   for s in records()]
            self.assertEqual(classify(bad, 1, "none"), expected, phase)
        bad = [replace(s, rgb=VIEW) if s.endpoint == "view" else s for s in records(2)]
        self.assertEqual(classify(bad, 2, "none"), "same_route_residual")

    def test_one_code_residual_and_unstable_repeat(self):
        data = records()
        for i in (8, 10):
            data[i] = replace(data[i], rgb=(130, *VIEW[1:]))
            expected = "unstable" if i == 8 else "same_route_residual"
            self.assertEqual(classify(data, 1, "none"), expected)

    def test_linear_evidence_required_even_if_outputs_fit(self):
        data = records()
        data[5] = replace(data[5], linear=struct.pack("<6f", .25, .5, .75, -.25, .125, 2))
        self.assertEqual(classify(data, 1, "none"), "upstream_differs")

    def test_missing_or_mismatched_evidence(self):
        data = records()
        for bad in (data[:-1], data + data[-1:], data[1:] + data[:1], [], None):
            self.assertEqual(classify(bad, 1, "none"), "incomparable")
        for change in (dict(sequence=4), dict(phase="plain"), dict(endpoint="file"),
                       dict(pv=True), dict(style="2393"), dict(route="cam16"),
                       dict(linear=None), dict(linear=INPUT[:-1]), dict(linear=b"\xff" * 24),
                       dict(frame="late"), dict(geometry="1x2-unscaled"), dict(target="P3"),
                       dict(bits=8), dict(rgb=()), dict(rgb=(False, *VIEW[1:])),
                       dict(rgb=(65536, *VIEW[1:]))):
            bad = data.copy()
            bad[4] = replace(data[4], **change)
            self.assertEqual(classify(bad, 1, "none"), "incomparable", change)
        pv2 = records(2)
        pv2[4] = replace(pv2[4], route="cam16")
        self.assertEqual(classify(pv2, 2, "none"), "incomparable")


if __name__ == "__main__":
    unittest.main()
