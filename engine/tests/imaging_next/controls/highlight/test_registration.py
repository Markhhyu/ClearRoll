"""Purely synthetic co-sited RGB frames, no Bayer interpolation or image files."""

import unittest
from itertools import product
from unittest.mock import patch

import numpy as np

from registration import RegistrationRejected, estimate, sample

MARKS = ((12, 12), (99, 12), (12, 83), (99, 83), (40, 32), (72, 32), (40, 64), (72, 64))
SHIFT = range(-8, 9)


def scene(dx4=0, dy4=0):
    """Separable analytic spot. Convolve the integer bin pattern with two fractional taps."""
    short = np.full((96, 112, 3), 64, dtype=np.uint16)
    long = short.copy()
    dx, rx = divmod(dx4, 4)
    dy, ry = divmod(dy4, 4)
    line = [1, 2, 1]
    kernel = 64 * np.outer(line, line)
    moved = 8 * np.outer(np.convolve(line, [4 - ry, ry]), np.convolve(line, [4 - rx, rx]))
    for x, y in MARKS:
        short[y - 1 : y + 2, x - 1 : x + 2] = 64 + kernel[..., None]
        long[y + dy - 1 : y + dy + 3, x + dx - 1 : x + dx + 3] = 64 + moved[..., None]
    return short, long


def nudge(frame, which, channel, amount, *, vertical=False):
    """Move energy between two neighbours. The resulting moment changes by twice amount."""
    x, y = MARKS[which]
    dx, dy = (0, 1) if vertical else (1, 0)
    frame[y - dy, x - dx, channel] = int(frame[y - dy, x - dx, channel]) - amount
    frame[y + dy, x + dx, channel] = int(frame[y + dy, x + dx, channel]) + amount


def ramp():
    y, x, c = np.indices((96, 112, 3))
    return (100 + 2 * x + 3 * y + 130 * c + (x * y % 67)).astype(np.uint16)


def scalar(frame, point, shift):
    # Independent triangular weights using distance, restricted to nonzero support.
    sx, sy = (4 * p - d for p, d in zip(point, shift, strict=True))
    total = [0, 0, 0]
    good = True
    for y, x in product(range(sy // 4 - 1, sy // 4 + 3), range(sx // 4 - 1, sx // 4 + 3)):
        w = max(0, 4 - abs(4 * y - sy)) * max(0, 4 - abs(4 * x - sx))
        if w:
            for c in range(3):
                code = int(frame[y, x, c])
                total[c] += w * code
                good &= 64 < code < 1088
    return total, good


class Registration(unittest.TestCase):
    def test_unexpected_errors_are_not_registration_rejections(self):
        self.assertTrue(issubclass(RegistrationRejected, ValueError))
        short, long = scene()
        for target, function, args in (
            ("registration.np.stack", estimate, (short, long)),
            ("registration.np.divmod", sample, (short, ((2, 3),), (0, 0))),
        ):
            problem = ValueError("unexpected internal failure")
            with (
                self.subTest(target=target),
                patch(target, side_effect=problem),
                self.assertRaises(ValueError) as caught,
            ):
                function(*args)
            self.assertIs(caught.exception, problem)
            self.assertNotIsInstance(caught.exception, RegistrationRejected)

    def test_entire_quarter_grid(self):
        for shift in product(SHIFT, repeat=2):
            with self.subTest(shift=shift):
                result = estimate(*scene(*shift))
                self.assertEqual(result, shift)
                self.assertTrue(all(type(v) is int for v in result))

    def test_colour_specific_symmetric_spots_and_unrelated_saturation(self):
        short, long = scene(-4, 4)
        x, y = MARKS[7]
        spot = np.array([[128, 64, 128], [64, 256, 64], [128, 64, 128]])
        short[y - 1 : y + 2, x - 1 : x + 2, 1] = 64 + spot
        long[y : y + 3, x - 2 : x + 1, 1] = 64 + 2 * spot
        short[48, 56] = [0, 512, 65535]
        long[48, 56] = [64, 1088, 1088]
        short.setflags(write=False)
        long.setflags(write=False)
        self.assertEqual(estimate(short, long), (-4, 4))

    def test_every_channel_and_marker_constrains_axes(self):
        for mark, channel, vertical, sign in product(range(8), range(3), (False, True), (-1, 1)):
            with self.subTest(mark=mark, channel=channel, vertical=vertical, sign=sign):
                short, long = scene()
                nudge(long, mark, channel, 64 * sign, vertical=vertical)
                self.assertEqual(estimate(short, long), (0, 0))
                # The smallest representable excess, 129/2048 instead of 128/2048.
                x, y = MARKS[mark]
                dx, dy = (0, sign) if vertical else (sign, 0)
                long[y, x, channel] -= 1
                long[y + dy, x + dx, channel] += 1
                with self.assertRaises(RegistrationRejected):
                    estimate(short, long)

    def test_opposite_residuals_cannot_cancel(self):
        short, long = scene()
        nudge(long, 0, 0, 32)
        nudge(long, 7, 2, -32)
        self.assertEqual(estimate(short, long), (0, 0))
        nudge(long, 7, 2, -1)
        with self.assertRaisesRegex(RegistrationRejected, "disagreement"):
            estimate(short, long)

    def test_local_motion_and_wrong_global_grid(self):
        short, long = scene()
        x, y = MARKS[4]
        moved = scene(1, -2)[1]
        long[y - 6 : y + 7, x - 6 : x + 7] = moved[y - 6 : y + 7, x - 6 : x + 7]
        with self.assertRaises(RegistrationRejected):
            estimate(short, long)
        short, long = scene()
        for mark, channel in product(range(8), range(3)):
            nudge(long, mark, channel, 128)
        with self.assertRaises(RegistrationRejected):
            estimate(short, long)
        for shift in ((9, 0), (-9, 0), (0, 10), (0, -12)):
            with self.subTest(shift=shift), self.assertRaises(RegistrationRejected):
                estimate(*scene(*shift))

    def test_missing_signal_wrong_exposure_and_blacked_edges(self):
        for mark, arm in product(range(8), (0, 1)):
            x, y = MARKS[mark]
            for fault in ("missing", "wrong total", "truncated", "below black", "edge"):
                frames = scene()
                target = frames[arm]
                if fault == "missing":
                    target[y - 6 : y + 7, x - 6 : x + 7] = 64
                elif fault == "wrong total":
                    target[y, x, 1] -= 1
                elif fault == "truncated":
                    target[y - 1, x - 1 : x + 2, 2] = 64
                elif fault == "below black":
                    target[y + 4, x, 0] = 63
                    target[y - 1, x, 0] += 1
                else:
                    for sign in (-1, 1):
                        target[y, x + sign, 0] -= 1
                        target[y, x + sign * 6, 0] += 1
                with self.subTest(mark=mark, arm=arm, fault=fault), self.assertRaises(RegistrationRejected):
                    estimate(*frames)
        short, long = scene()
        with self.assertRaises(RegistrationRejected):
            estimate(short, short)
        with self.assertRaises(RegistrationRejected):
            estimate(long, short)

    def test_same_energy_wrong_shape(self):
        x, y = MARKS[1]
        short, long = scene()
        # Keep total and centroid, but break the central reflection.
        short[y, x, 0] -= 1
        short[y - 1, x - 1, 0] -= 1
        short[y, x - 1, 0] += 1
        short[y - 1, x, 0] += 1
        with self.assertRaisesRegex(RegistrationRejected, "symmetry"):
            estimate(short, long)
        for arm in (0, 1):
            frames = scene()
            target = frames[arm]
            target[y, x, 1] += 2
            target[y, x - 1, 1] -= 1
            target[y, x + 1, 1] -= 1
            with self.assertRaisesRegex(RegistrationRejected, "range"):
                estimate(*frames)
        short, long = scene()
        for sign in (-1, 1):
            long[y, x + sign, 0] -= 1
            long[y, x + 2 * sign, 0] += 1
        with self.assertRaisesRegex(RegistrationRejected, "support"):
            estimate(short, long)

    def test_strict_frame_contract(self):
        short, long = scene()
        for bad in (
            None,
            short[1:],
            short[..., 0],
            short.transpose(1, 0, 2),
            short.astype(float),
            short.astype(bool),
            short.astype("i2"),
            np.ma.array(short, mask=False),
        ):
            for operation, args in (
                (estimate, (short, bad)),
                (estimate, (bad, long)),
                (sample, (bad, ((2, 3),), (0, 0))),
            ):
                with self.assertRaises(RegistrationRejected):
                    operation(*args)


class Projection(unittest.TestCase):
    def test_all_shifts_against_independent_weights(self):
        short = ramp()
        short[30, 30, 2] = 64
        short[89, 91, 0] = 65535
        points = ((3, 3), (30, 30), (105, 92), (91, 89), (5, 73), (30, 30))
        for shift in product(SHIFT, repeat=2):
            with self.subTest(shift=shift):
                values, valid = sample(short, points, shift)
                expected, good = zip(*(scalar(short, p, shift) for p in points), strict=True)
                self.assertEqual(values.dtype, np.int64)
                self.assertEqual(valid.dtype, np.bool_)
                self.assertEqual(values.shape, (len(points), 3))
                self.assertEqual(valid.shape, (len(points),))
                np.testing.assert_array_equal(values, expected)
                np.testing.assert_array_equal(valid, good)

    def test_endpoints_any_channel_any_positive_tap(self):
        for (j, i), channel, code in product(
            product((0, 1), repeat=2), range(3), (0, 64, 65, 1087, 1088, 65535)
        ):
            with self.subTest(tap=(i, j), channel=channel, code=code):
                frame = np.full((96, 112, 3), 204, dtype=np.uint16)
                frame[20 + j, 10 + i, channel] = code
                values, valid = sample(frame, ((10, 20),), (-1, -3))
                weight = ((3, 1)[i]) * ((1, 3)[j])
                self.assertEqual(values[0, channel], (16 - weight) * 204 + weight * code)
                self.assertEqual(bool(valid[0]), 64 < code < 1088)

    def test_zero_weight_and_exact_last_pixel(self):
        a = np.full((96, 112, 3), 64, dtype=np.uint16)
        a[95, 111] = [65, 1000, 1087]
        values, valid = sample(a, ((111, 95), (110, 95)), (0, 0))
        np.testing.assert_array_equal(values, [[1040, 16000, 17392], [1024] * 3])
        np.testing.assert_array_equal(valid, [True, False])
        a[0, 0] = 100
        a[1, 0] = 200
        values, valid = sample(a, ((0, 0),), (0, -1))
        np.testing.assert_array_equal(values, [[2000] * 3])
        self.assertTrue(valid[0])
        a[95, 111] = 65535
        values, valid = sample(a, ((109, 93),), (-8, -8))
        self.assertFalse(valid[0])
        np.testing.assert_array_equal(values, [[16 * 65535] * 3])

    def test_outside_long_and_inverse_domains(self):
        a = ramp()
        for point, shift in (
            ((-1, 2), (-4, 0)),
            ((112, 2), (4, 0)),
            ((5, 96), (0, 4)),
            ((5, -1), (0, -4)),
            ((0, 5), (1, 0)),
            ((111, 5), (-1, 0)),
            ((20, 0), (0, 1)),
            ((20, 95), (0, -1)),
        ):
            with self.subTest(point=point, shift=shift), self.assertRaises(RegistrationRejected):
                sample(a, ((33, 33), point), shift)

    def test_reject_coercions_and_bad_shapes(self):
        a = ramp()
        for pair in (
            1,
            (),
            [1, 2],
            np.array([1, 2]),
            (1,),
            (1, 2, 3),
            (True, 0),
            (np.bool_(False), 0),
            (0, 1.0),
            (0, np.float32(0)),
            ("1", 1),
            (2**70, 0),
            (0, np.uint64(2**64 - 1)),
        ):
            with self.subTest(pair=pair):
                with self.assertRaises(RegistrationRejected):
                    sample(a, (pair,), (0, 0))
                with self.assertRaises(RegistrationRejected):
                    sample(a, ((40, 50),), pair)
        for points in ((), None, [(1, 1)], (1, 2), np.array([[1, 2]])):
            with self.assertRaises(RegistrationRejected):
                sample(a, points, (0, 0))
        for shift in ((0, 9), (-9, 0)):
            with self.assertRaises(RegistrationRejected):
                sample(a, ((40, 40),), shift)
        typed = ((np.uint16(17), np.int64(29)),)
        sums, mask = sample(a, typed, (np.int8(4), np.uint64(8)))
        np.testing.assert_array_equal(sums[0], 16 * a[27, 16].astype(np.int64))
        self.assertTrue(mask[0])


if __name__ == "__main__":
    unittest.main()
