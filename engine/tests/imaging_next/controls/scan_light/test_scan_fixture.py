"""Wire, fixture, sample trace and evaluation controls, using synthetic data only."""

import ast
import copy
import hashlib
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

import numpy as np

if __package__:
    from . import scan_fixture as f
    from . import scan_report as report
else:
    import scan_fixture as f
    import scan_report as report


def headers(kind="G", i=0):
    controls = {"EFFECTS_OFF": {"adjust": False}, "ADJ": {}, "DECODE": {}, "GEOM": {}}
    defaults = {
        "film_stock": f.F,
        "print_stock": f.P,
        "scan_illuminant": "",
        "viewing_illuminant": "",
        "adjust": True,
    }
    opened, view = f.endpoint(kind, i, defaults, controls)
    h, w = f.image(kind).shape[:2]
    pv = view.get("process_version", 1)
    head = {
        "width": w,
        "height": h,
        "source_width": w,
        "source_height": h,
        "row_bytes": 8 * w,
        "processed": True,
        "format": "rgba16",
        "color_space": "sRGB",
    }
    data = {
        "open": {
            "process_version": pv,
            "output_color_space": "ProPhoto RGB",
            "width": w,
            "height": h,
            "params": dict(opened["params"]),
        },
        "view": {"process_version": pv, "tier": view["tier"], "print_cached": False, "image": head},
    }
    return controls, defaults, opened, view, data


def capture(kind="T", i=0, j=0, opts=1, shape=(512, 480), lamps=(50, 50)):
    xy = f.points(kind)
    samples = np.zeros((len(xy), 3), "<f4")
    return (
        struct.pack("<8I", i, j, *shape, opts, *lamps, len(xy))
        + np.eye(3, dtype="<f8").tobytes()
        + xy.tobytes()
        + samples.tobytes()
    )


def gray_traces(root):
    for i, lamp in enumerate([(50, 50), (50, 1), (65, 65), (65, 65)]):
        for j in range(8):
            flags = 1 if j == 0 else 3 if j == 5 else 0
            (root / f"scan-{i:03d}-{j}.dat").write_bytes(capture("L", i, j, flags, (128, 128), lamp))


class PathChecks(unittest.TestCase):
    def test_rgba_off_png_crc_and_sample_geometry(self):
        self.assertEqual(f.png("L"), f.png("G"))
        for kind in ("T", "L"):
            blob = f.png(kind)
            self.assertEqual(blob[:8], b"\x89PNG\r\n\x1a\n")
            ptr = 8
            records = {}
            for key in [b"IHDR", b"IDAT", b"IEND"]:
                size, tag = struct.unpack_from(">I4s", blob, ptr)
                self.assertEqual(tag, key)
                records[key] = blob[ptr + 8 : ptr + 8 + size]
                self.assertEqual(
                    struct.unpack_from(">I", blob, ptr + 8 + size)[0], zlib.crc32(key + records[key])
                )
                ptr += size + 12
            self.assertEqual(len(blob), ptr)
            w, h = (512, 480) if kind == "T" else (128, 128)
            self.assertEqual(struct.unpack(">IIBBBBB", records[b"IHDR"]), (w, h, 8, 2, 0, 0, 0))
            image = np.frombuffer(zlib.decompress(records[b"IDAT"]), np.uint8).reshape(h, 1 + w * 3)
            self.assertTrue((image[:, 0] == 0).all())
            np.testing.assert_array_equal(image[:, 1:].reshape(h, w, 3), f.image(kind))
        pts = f.points("T")
        self.assertEqual(
            pts[[0, 7, 20, 23, 24, 44, 48]].tolist(),
            [[32, 24], [480, 24], [288, 120], [480, 120], [32, 360], [288, 456], [256, 240]],
        )
        picks = f.image("T")[pts[:, 1], pts[:, 0]]
        np.testing.assert_array_equal(picks[:24], picks[24:48])
        np.testing.assert_array_equal(picks[[20, 44, 48]], np.full((3, 3), 160))

    def test_legacy_control_literals_are_bound_without_execution(self):
        original = (
            b"raise RuntimeError()\nADJ={}\nDECODE={}\nGEOM={}\nEFFECTS_OFF="
            + repr(dict.fromkeys("ABCDEF", False)).encode()
        )
        ast.parse(original)
        with tempfile.TemporaryDirectory() as d:
            engine = Path(d)
            worker = engine / "tests/imaging_next/controls/worker.py"
            source = engine / "tools/film_assessment/assess_film.py"
            for path, content in [(worker, b"pass"), (source, original)]:
                path.parent.mkdir(parents=True)
                path.write_bytes(content)
            with (
                mock.patch.object(f, "WORKER", hashlib.sha256(b"pass").hexdigest()),
                mock.patch.object(f, "ASSESS", hashlib.sha256(original).hexdigest()),
            ):
                self.assertEqual(len(f.schema(engine)["EFFECTS_OFF"]), 6)
                source.write_bytes(original + b"\n")
                with self.assertRaisesRegex(ValueError, "legacy"):
                    f.schema(engine)

    def test_missing_version_and_explicit_case_order(self):
        self.assertEqual("".join(k for _, _, k in f.primary("L")), "BASD")
        for kind in ("L", "G", "T"):
            for i, (pv, tier, k) in enumerate(f.primary(kind)):
                controls, defaults, op, view, receipt = headers(kind, i)
                self.assertTrue(defaults["adjust"])
                self.assertFalse(op["params"]["adjust"])
                for item in (op, view):
                    self.assertEqual("process_version" in item, kind != "L")
                    self.assertEqual(item.get("process_version", 1), pv)
                self.assertEqual(view["tier"], tier)
                self.assertEqual(
                    (op["params"]["scan_illuminant"], op["params"]["viewing_illuminant"]), f.WHICH[k]
                )
                f.bind(receipt, kind, i, op["params"], controls)
        self.assertEqual(tuple(p[2] for p in f.primary("G")), tuple("BSDA" * 4))

    def test_version_tier_space_and_light_must_match(self):
        ctrl, _, op, _, receipt = headers("T", 10)
        for k, v in (
            ("open.process_version", 1),
            ("view.tier", "full"),
            ("view.process_version", 1),
            ("open.width", 480),
            ("open.params.viewing_illuminant", ""),
            ("open.params.adjust", 0),
            ("open.output_color_space", "sRGB"),
            ("view.image.processed", False),
            ("view.image.format", "rgb8"),
            ("view.image.source_height", 512),
            ("view.image.color_space", "ProPhoto RGB"),
            ("view.print_cached", True),
        ):
            broken = copy.deepcopy(receipt)
            path = k.split(".")
            target = broken
            for name in path[:-1]:
                target = target[name]
            target[path[-1]] = v
            with self.subTest(k=k), self.assertRaises(ValueError):
                f.bind(broken, "T", 10, op["params"], ctrl)

    def test_wrong_stock_and_initial_light(self):
        ctrl, defaults, _, _, _ = headers()
        for k, v in (
            ("film_stock", "other"),
            ("print_stock", "other"),
            ("scan_illuminant", "D50"),
            ("viewing_illuminant", "A"),
        ):
            with self.assertRaises(ValueError):
                f.endpoint("G", 1, {**defaults, k: v}, ctrl)

    def test_trace_binding_and_corruption(self):
        frame = capture()
        m, p, flag = f.trace(frame, "T", 0, 0)
        self.assertEqual((m.shape, p.shape, flag), ((3, 3), (49, 3), 1))
        for pos, value in (
            (0, 1),
            (4, 1),
            (8, 480),
            (12, 512),
            (16, 5),
            (20, 65),
            (24, 65),
            (28, 48),
            (104, 33),
            (104 + 8 * 48, 32),
            (104 + 8 * 49, 0x7F800000),
            (36, 0x7FF80000),
        ):
            broken = bytearray(frame)
            struct.pack_into("<I", broken, pos, value)
            with self.subTest(pos=pos), self.assertRaises(ValueError):
                f.trace(broken, "T", 0, 0)
        for truncated in (frame[:-1], frame + b"0"):
            with self.assertRaises(ValueError):
                f.trace(truncated, "T", 0, 0)
        with self.assertRaises(ValueError):
            f.trace(capture(j=4), "T", 0, 4)

    def test_observed_compression_per_version(self):
        for index, expected in ((0, 3), (4, 3), (8, 0), (12, 0)):
            for flag in range(4):
                b = capture(i=index, j=5, opts=flag)
                if flag == expected:
                    f.trace(b, "T", index, 5)
                else:
                    with self.assertRaisesRegex(ValueError, "compression"):
                        f.trace(b, "T", index, 5)

    def test_each_frame_needs_all_matching_stages(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            gray_traces(root)
            series, mode = f.read_trace(root, "L")
            self.assertEqual((series["paper"].shape, mode), ((4, 1, 3), 1))
            t = root / "scan-001-7.dat"
            record = bytearray(t.read_bytes())
            struct.pack_into("<d", record, 32, 2.0)
            t.write_bytes(record)
            with self.assertRaisesRegex(ValueError, "matrix drift"):
                f.read_trace(root, "L")
            t.unlink()
            with self.assertRaisesRegex(ValueError, "coverage"):
                f.read_trace(root, "L")

    def test_full_frame_and_control_receipts(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for a in "XUW":
                path = root / ("L" + a)
                path.mkdir()
                for i in range(4):
                    (path / f"rgba-{i:03d}.u16").write_bytes(b"\xff" * 128 * 128 * 8)
            gray_traces(path)
            (path / "scan.active").write_bytes(b"B2-READ")
            data, _ = f.combined(root, "L")
            self.assertEqual(data["X"].shape, (4, 128, 128, 4))
            frame = root / "LU/rgba-002.u16"
            old = frame.read_bytes()
            for corruption, msg in (
                (old[:-1], "bytes"),
                (old[:-1] + b"a", "alpha"),
                (b"0" + old[1:], "instrumentation"),
            ):
                frame.write_bytes(corruption)
                with self.assertRaisesRegex(ValueError, msg):
                    f.combined(root, "L")
            frame.write_bytes(old)
            (root / "LX/scan.active").write_bytes(b"B2-READ")
            with self.assertRaisesRegex(ValueError, "leakage"):
                f.combined(root, "L")


class Accounting(unittest.TestCase):
    def test_chart_threshold_and_held_lower_row(self):
        codes = np.full((4, 49, 3), 10000, np.int64)
        x = np.zeros((4, 1, 1, 4), np.uint16)
        codes[1, 23, 1] += 131
        codes[1, 24:, 0] += 1000
        codes[3, 0, 2] -= 656
        codes[2] = codes[1]
        sample = {"X": x, "code": codes}
        self.assertEqual(report.original(sample, True)["passed"], [False, True, True])
        codes[1:3, 23, 1] += 1
        result = report.original(sample, True)
        self.assertEqual(result["passed"], [True, True, True])
        self.assertEqual(result["signed"][1][0], [0, 0, -656])
        self.assertEqual(len(result["signed"][0]), 24)
        gray = {
            "X": np.full((4, 128, 128, 4), 10000, np.uint16),
            "code": np.full((4, 1, 3), 10000, np.int64),
        }
        out = report.chart_controls(sample, gray)
        self.assertEqual(
            (out["over"], out["lower_over"], out["gray_over"], out["color_over"]), (1, 24, 1, 0)
        )
        self.assertEqual(out["duplicate_response"], 1000)

    def test_signed_mean_is_not_mean_magnitude(self):
        x = np.full((4, 128, 128, 4), 32000, np.uint16)
        x[1, :64, :, 2] += 512
        x[1, 64:, :, 2] -= 512
        x[2] = x[1]
        x[3, :, :, 2] -= 655
        t = report.original({"X": x}, False)
        self.assertEqual(t["signed"], [[0, 0, 0], [0, 0, -655 * 128 * 128], [0, 0, 0]])
        self.assertEqual(t["passed"], [False, False, True])

    def test_no_double_adaptation_in_each_node(self):
        zeros = np.zeros((4, 1, 3), np.float32)
        data = {
            "X": np.ones((4, 128, 128, 4), np.uint16),
            "compressed": np.ones(4, bool),
            "matrix": np.ones((4, 3, 3), np.float64),
            **{k: zeros.copy() for k in f.NODES},
        }
        self.assertEqual(report.group(data, "L", 0)["code"].shape, (4, 1, 3))
        data["paper"][3, 0, 1] = -0.0
        with self.assertRaisesRegex(ValueError, "mismatch"):
            report.group(data, "L", 0)
        data["paper"].fill(0)
        data["surface"][0, 0, 1] = 1.0
        with self.assertRaisesRegex(ValueError, "glare"):
            report.group(data, "L", 0)

    def test_unordered_table_extent_and_overlap(self):
        def pack(offset=232, name=b"B", ndim=1):
            hdr = struct.pack("<4s3I", b"SPKR", 1, 2, 0)
            a = struct.pack("<64s6I2Q", b"A", 0, 1, 1, 0, 0, 0, 224, 8)
            b = struct.pack("<64s6I2Q", name, 0, ndim, 1, 0, 0, 0, offset, 8)
            return hdr + a + b + struct.pack("<2d", 1.0, 2.0)

        self.assertEqual(f.unpack(pack())["B"].tolist(), [2.0])
        for bad in (pack(233), pack(224), pack(231), pack(name=b"A"), pack(ndim=0), pack()[:-1]):
            with self.assertRaises(ValueError):
                f.unpack(bad)
