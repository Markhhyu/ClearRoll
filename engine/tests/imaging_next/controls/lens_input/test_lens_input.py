"""Fail-closed controls for synthetic packets and the coordinate-only replay."""

import unittest
from pathlib import Path

import numpy as np

if __package__:
    from . import lens_extent as ext
    from . import lens_guard as guard
    from . import lens_input as f
    from . import lens_line as line
    from . import lens_reference as ref
    from . import lens_report as r
    from . import lens_scene as s
else:
    import lens_extent as ext
    import lens_guard as guard
    import lens_input as f
    import lens_line as line
    import lens_reference as ref
    import lens_report as r
    import lens_scene as s

NONCE = "abcd0123" * 4
SCALE = 1.078651785850525


def packet(i, side="cpu", bad=None):
    fields = list(f.signature(i, side))
    k, mode, o = f.ORDER[i]
    scale = SCALE if k == 3 else 1.0
    norm = 0.001875
    fields.extend([scale, 0.0, 1 / scale, norm, norm * s.CX, norm * s.CY, NONCE.encode()])
    if mode == 0:
        fields[19:22] = 1.0, 0.0, 0.0
    if bad:
        fields[bad[0]] = bad[1]
    img = f.ramp().astype("<f4")
    bits = f.bitfield() * int(k == 3)
    return (
        f.HEAD.pack(*fields)
        + f.orient(img, o).tobytes()
        + np.packbits(f.orient(bits, o), bitorder="little").tobytes()
    )


def stored():
    ns = 0.0018750000000000004
    par = np.array(
        [
            SCALE,
            np.float32(1) / np.float32(SCALE),
            ns,
            ns * s.CX,
            ns * s.CY,
            50.0,
            *np.array(
                [0.3472222089767456, 0.9042244553565979, 1.012, 0.988, -1.70940149, 1.71214068, -3.0486834],
                "<f4",
            ),
        ],
        "<f8",
    )
    _, coords = line.step(par, "accumulate")
    return par.tobytes() + coords.astype("<f4").tobytes()


class Packet(unittest.TestCase):
    def test_coverage(self):
        self.assertEqual(len(set(f.ORDER)), 44)
        for idx in range(4):
            rotations = sorted(o for k, m, o in f.ORDER if k == idx and m == 1)
            self.assertEqual(rotations, list(range(1, 9)))
        counts = [f.signature(i, "gpu")[10] for i in range(44)]
        self.assertEqual([counts.count(k) for k in range(3)], [3, 22, 19])
        self.assertEqual(sum(counts), 60)

    def test_orientation_and_channel_order(self):
        for i in range(36, 44):
            rgb, bits, z, error = f.unpack(packet(i), i, "cpu", NONCE)
            np.testing.assert_array_equal(rgb, f.ramp().astype("<f4"))
            np.testing.assert_array_equal(bits, f.bitfield())
            self.assertEqual((z, error), (SCALE, 0.0))
        tile = np.arange(6).reshape(2, 3)
        np.testing.assert_array_equal(f.orient(tile, 6), [[3, 0], [4, 1], [5, 2]])
        np.testing.assert_array_equal(f.orient(tile, 8), [[2, 5], [1, 4], [0, 3]])

    def test_header_and_extent(self):
        data = packet(36)
        for damaged in (data[:-1], data + b"x", packet(36, "gpu"), packet(37)):
            with self.assertRaises(ValueError):
                f.unpack(damaged, 36, "cpu", NONCE)
        with self.assertRaises(ValueError):
            f.unpack(data, 36, "cpu", "9" * 32)
        for j, value in enumerate(f.signature(36, "cpu")):
            with self.assertRaises(ValueError):
                f.unpack(packet(36, bad=(j, value + 1)), 36, "cpu", NONCE)

    def test_parameters(self):
        for j, value in (
            (16, 0.0),
            (16, float("nan")),
            (17, -1.0),
            (17, 2.1e-5),
            (18, 1.0),
            (19, float("inf")),
            (20, 0.0),
            (21, 0.0),
        ):
            with self.assertRaises(ValueError):
                f.unpack(packet(36, "gpu", (j, value)), 36, "gpu", NONCE)
        self.assertEqual(f.unpack(packet(36, "gpu", (17, 2.0e-5)), 36, "gpu", NONCE)[3], 2.0e-5)
        with self.assertRaises(ValueError):
            f.unpack(packet(36, bad=(17, 1.0e-9)), 36, "cpu", NONCE)
        with self.assertRaises(ValueError):
            f.unpack(packet(0, bad=(19, 0.001875)), 0, "cpu", NONCE)

    def test_rgb_and_mask(self):
        blob = bytearray(packet(2))
        blob[-1] = 1
        with self.assertRaises(ValueError):
            f.unpack(blob, 2, "cpu", NONCE)
        blob[-1] = 0
        blob[f.HEAD.size : f.HEAD.size + 4] = np.array([np.inf], "<f4").tobytes()
        with self.assertRaises(ValueError):
            f.unpack(blob, 2, "cpu", NONCE)

    def test_real_harness(self):
        root = Path(__file__).resolve().parents[4]
        data = (root / "tests/gpu_vulkan_lens_correct.cpp").read_bytes()
        header = ref.header(data)
        guarded = guard.sources(root)
        out = guarded["lens_kernels.hpp"]
        self.assertTrue(out.startswith(header.split(b"void run_gpu_passes(")[0]))
        self.assertIn(b"calls=run_gpu_passes(", guarded["lens_native.cpp"])
        self.assertEqual(out.count(b"++calls;"), 2)
        self.assertEqual(out.count(b"gpu->dispatch("), 2)
        self.assertLess(out.index(b"gpu->flush"), out.index(b"read(cur.get(),in_rgb.size()"))
        self.assertNotIn(b"test_kernel_parity", out)
        self.assertNotIn(b"int main(", out)
        with self.assertRaises(ValueError):
            guard.header(data + b"\n")
        with self.assertRaises(ValueError):
            guard.caller(b"")
        with self.assertRaises(ValueError):
            guard.once(b"abcabc", b"abc", b"def")


class Grid(unittest.TestCase):
    def test_point_and_colour(self):
        grid = r.coordinates(SCALE, 3, 1)
        truth, green = r.clip_truth(grid)
        self.assertEqual(int(truth.sum()), 9792)
        self.assertEqual(int(f.bitfield().sum()), 9699)
        self.assertGreater(np.count_nonzero(truth != f.bitfield()), 0)
        self.assertGreater(np.count_nonzero(truth != green), 0)
        self.assertFalse(truth[45, 43])
        self.assertTrue(green[45, 43])
        self.assertAlmostEqual(grid[45, 43, 0, 0], 46.99976247158742, places=10)
        self.assertEqual(r.exterior(grid), [268, 4, 0])
        self.assertEqual(r.exterior(r.coordinates(1.0, 2, 0)), [0, 0, 0])

    def test_edges(self):
        grid = r.coordinates(1.0, 3, 0)
        for i, v in enumerate(
            [47.0, np.nextafter(47.0, 0), 126.0, np.nextafter(126.0, 127.0), -0.1, 384.0]
        ):
            grid[52, 72 + i, 0, 0] = v
        truth, green = r.clip_truth(grid)
        np.testing.assert_array_equal(truth[52, 72:78], [True, False, True, False, False, False])
        self.assertTrue(green[52, 72:78].all())

    def test_cubic(self):
        for center in [-1, 0, 0.5, 7.2, 35, 40]:
            ix, w = r.weights(center, 36)
            self.assertTrue(np.all((ix >= 0) & (ix < 36)))
            self.assertAlmostEqual(w.sum(), 1.0)
        ix, w = r.weights(10.5, 36)
        np.testing.assert_allclose(w, [-0.0625, 0.5625, 0.5625, -0.0625])
        self.assertAlmostEqual(ix @ w, 10.5)

    def test_isolated_ramp_mutations(self):
        fake = f.ramp().astype("<f4")
        grid = r.coordinates(SCALE, 3, 1)
        truth, green = r.clip_truth(grid)
        result = r.joint(fake, truth, SCALE)
        self.assertFalse(result["passed"])
        for anchor in result["anchors"]:
            x, y = anchor["xy"]
            fake[y, x] = anchor["expected"]
        self.assertTrue(r.joint(fake, truth, SCALE)["passed"])
        for wrong in (f.bitfield(), green):
            self.assertFalse(r.joint(fake, wrong, SCALE)["passed"])
        one = truth.copy()
        one[45, 43] = True
        self.assertEqual(r.joint(fake, one, SCALE)["wrong_clipped"], 1)

    def test_accumulation_regression(self):
        raw = stored()
        mark = r.clip_truth(line.read(raw, SCALE)[1])[0]
        report = line.diagnose(raw, np.repeat(mark[None], 8, axis=0).astype(np.uint8), SCALE)
        self.assertEqual(report["analytical_mismatches"], [1] * 8)
        self.assertEqual(report["native_replay_mismatches"], [0] * 8)
        modes = report["models"]
        self.assertEqual(modes["accumulate"]["probes"][0]["xy"], [43, 45])
        for k in ("direct32", "direct64"):
            self.assertEqual(modes[k]["truth_mismatch"], 0)
            self.assertLess(
                modes[k]["peak_coordinate_shift_px"], modes["accumulate"]["peak_coordinate_shift_px"]
            )

    def test_bad_coordinate_file(self):
        raw = stored()
        with self.assertRaises(ValueError):
            line.read(raw, 1.0)
        with self.assertRaises(ValueError):
            line.read(raw[1:], SCALE)
        damaged = bytearray(raw)
        damaged[-1] ^= 1
        with self.assertRaises(ValueError):
            line.diagnose(damaged, np.zeros((8, f.H, f.W), np.uint8), SCALE)
        with self.assertRaises(ValueError):
            line.read(raw[:-4] + np.array([np.nan], "<f4").tobytes(), SCALE)


class Extent(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pieces = []
        for w, h in ext.DIMS:
            ns = np.hypot(36, 24) / np.hypot(w, h) / 50
            par = np.array(
                [
                    np.float32(1.001),
                    np.float32(1) / np.float32(1.001),
                    ns,
                    (w - 1) * 0.5 * ns,
                    (h - 1) * 0.5 * ns,
                    50,
                    np.float32(1.012),
                    np.float32(0.988),
                ],
                "<f8",
            )
            indices = np.array([w, h, 0, (h - 1) // 2, h - 1], "<u4")
            _, grids = ext.controls(w, h, par, indices[2:])
            pieces.extend([indices.tobytes(), par.tobytes(), grids["accumulate"].astype("<f4").tobytes()])
        cls.payload = b"".join(pieces)

    def test_rows(self):
        data, _ = ext.decode(self.payload)
        self.assertEqual(sum(data[f"c{i}"].size for i in range(7)), 666504)
        rows = ext.evaluate(self.payload)
        for row in rows:
            arms = row["measures"]
            for c in range(3):
                base = arms["accumulate"][c]
                self.assertEqual(base["valid"], sum(base["valid_rows"]))
                self.assertEqual(base["common"] + base["leave"], base["valid"])
                self.assertEqual(base["common"] + base["enter"], base["inside"])
                self.assertEqual(base["over"][1], 0)
                for method in ("direct32", "direct64"):
                    alt = arms[method][c]
                    self.assertEqual(alt["peak"][1], base["peak"][1])
                    self.assertEqual(alt["valid"], base["valid"])
                    self.assertEqual(alt["over"], [0, 0])
        self.assertGreater(rows[3]["measures"]["accumulate"][1]["peak"][0], 0.18)
        self.assertLess(rows[-1]["measures"]["accumulate"][1]["peak"][0], 0.011)
        self.assertEqual(rows[0]["measures"]["accumulate"][0]["valid_rows"], [0, 378, 0])

    def test_identity_and_vertical_control(self):
        for k in (0, 12, 20, 84 + 4, len(self.payload) - 3):
            damaged = bytearray(self.payload)
            damaged[k] ^= 1
            with self.assertRaises(ValueError):
                ext.evaluate(damaged)
        with self.assertRaises(ValueError):
            ext.decode(self.payload[:-1])

    def test_diagnostic_line_and_empty_domain(self):
        truth = np.array([[[0.0, 0.0], [0.0, 0.0], [0.0, -1.0]]])
        native = np.array([[[0.05, 0.05], [0.06, -0.1], [0.0, 0.0]]])
        row = ext.summarize(truth, native, native, 4, 2)
        self.assertEqual(row["over"], [1, 1])
        self.assertEqual((row["leave"], row["enter"], row["common"]), (1, 1, 1))
        empty = ext.summarize(truth - 2, native, native, 4, 2)
        self.assertIsNone(empty["peak"])
        self.assertEqual(empty["valid"], 0)

    def test_input_bands(self):
        a = np.zeros((f.H, f.W, 3), "<f4")
        b = a.copy()
        b[1, 1, 0] = 1
        counts = ext.differences(a, a, b)
        self.assertEqual(counts[0], {"n": f.N, "peak": 1.0, "over": 1})
        self.assertIsNone(counts[-1]["peak"])
        counts = ext.differences(b, a, b)
        self.assertEqual(counts[-1], {"n": 5, "peak": 1.0, "over": 1})
        self.assertEqual(counts[0]["over"], 0)
