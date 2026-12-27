"""Portable invariants only. No render or device access."""

import copy
import struct
import unittest
from pathlib import Path

from canvas import check_frames, frame, healthy, identify
from readback import HEIGHT, NAMES, WIDTH, compare, image_evidence, original, paired
from report import area, delta
from snapshot import apply, replacements


class Offline(unittest.TestCase):
    def test_floats(self):
        a = struct.pack("<6f", 1, 2, 3, 4, 5, 6)
        b = struct.pack("<6f", 1, 2, 4, 4, 8, 6)
        self.assertEqual(
            delta(a, b, 2, 1), {"channels": 2, "pixels": 2, "max_abs": 3, "peak": [1, 0, 1, -3]}
        )
        for bad in (b[:-4], b[:-4] + struct.pack("<f", float("nan"))):
            with self.assertRaises(ValueError):
                delta(a, bad, 2, 1)

    def test_area(self):
        a = bytearray(96 * 64 * 8)
        b = bytearray(a)
        b[8] = 255
        b[-8] = 1
        self.assertEqual(area(a, b), [2, 1, 95, 0, 63])
        with self.assertRaises(ValueError):
            area(a, a)


class Geometry(unittest.TestCase):
    def test_diagnostics(self):
        healthy({"result": {"err": None, "device_lost": False}, "VkResult": 0, "id": 2})
        for item in (
            "VkResult=-4",
            {"x": [{"VkResult": -4}]},
            {"vk_result": " -2"},
            "device\tlost",
            "out of memory",
            "VK_ERROR_DEVICE_LOST",
            "VUID-test",
            "SYNC-HAZARD-READ-AFTER-WRITE",
            "out_of_device_memory",
            "DeviceLost",
            {"device_lost": True},
            float("nan"),
        ):
            with self.subTest(item=item), self.assertRaises(ValueError):
                healthy({"event": {"value": [item]}})

    def test_backend(self):
        root = Path(__file__).resolve().parent
        host = {
            "api": "vulkan",
            "available": True,
            "render_core": "native-vulkan",
            "device_name": "test",
            "math_mode": "Vulkan probe passed",
        }
        low = {
            "render_core": "native-vulkan",
            "vulkan_api_version": "1.2",
            "working_precision": "float32",
            "gpu_available": True,
            "gpu": "test",
            "math_mode": host["math_mode"],
        }
        meta = {"resources_dir": str(root), "backend": host, "capabilities": {"backend": low}}
        self.assertIs(identify(meta, root, "test"), low)
        for data, name in (
            (host, "device_name"),
            (host, "math_mode"),
            (low, "gpu"),
            (low, "gpu_available"),
            (low, "vulkan_api_version"),
            (meta, "resources_dir"),
        ):
            old = data[name]
            data[name] = str(root.parent)
            with self.assertRaises(ValueError):
                identify(meta, root, "test")
            data[name] = old
        with self.assertRaises(ValueError):
            identify(meta, root, "different")

    @staticmethod
    def case(i, shape):
        flip = i in (2, 4)
        hit = i == 1 or shape == "cache" and i == 2
        actual_h = 214 if shape == "canvas" else 216
        req = {"generation": i % 4, "geometry": {"flipH": flip}}
        reply = {
            "image": {
                "source_width": 400,
                "source_height": 270,
                "width": 1,
                "height": 1,
                "row_bytes": 12,
                "format": "rgb32f",
                "color_space": "ProPhoto RGB",
                "linear": True,
            },
            "process_version": 2,
            "generation": i % 4,
            "print_cached": hit,
            "optical_dodge_burn": {
                "width": 320,
                "height": actual_h,
                "bytes": 4 * 320 * actual_h,
                "active": True,
                "uploaded": i in (0, 4),
            },
        }
        return req, reply, struct.pack("<3f", 1.0, 2.0, 4.0 if flip and not hit else 3.0)

    def test_frame(self):
        req, reply, data = self.case(0, "pass")
        frame(req, reply, data)
        for blob in (data[:8], bytes(12), data + data, struct.pack("<3f", 1.0, 2.0, float("inf"))):
            with self.assertRaises(ValueError):
                frame(req, reply, blob)
        for block, item in (
            (reply, "generation"),
            (reply, "print_cached"),
            (reply["image"], "width"),
            (reply["image"], "row_bytes"),
            (reply["optical_dodge_burn"], "bytes"),
            (reply["optical_dodge_burn"], "active"),
            (req["geometry"], "flipH"),
        ):
            old = block[item]
            block[item] = int(old) if type(old) is bool else bool(old)
            with self.assertRaises(ValueError):
                frame(req, reply, data)
            block[item] = old

    def test_sequence(self):
        for arm, outcome, n in (
            ("M", "canvas", 1),
            ("C", "canvas", 1),
            ("G", "cache", 3),
            ("CG", "pass", 5),
        ):
            rows = [frame(*self.case(i, outcome)) for i in range(n)]
            check_frames(rows, arm, outcome)
            with self.assertRaises(ValueError):
                check_frames(rows[1:], arm, outcome)
            for key, new in (
                ("index", 6),
                ("upload", False),
                ("grid", [320, 211]),
                ("bytes", 0),
                ("hit", True),
            ):
                guess = copy.deepcopy(rows)
                guess[0][key] = new
                with self.assertRaises(ValueError):
                    check_frames(guess, arm, outcome)
            if n >= 3:
                rows[2]["hash"] = "different"
                with self.assertRaises(ValueError):
                    check_frames(rows, arm, outcome)

    def test_hunks(self):
        a = b"1\n2\n3\n"
        b = b"1\n9\n3\n"
        hunks = replacements(a, b, b"@@ -1,3 +1,3 @@\n", 1)
        self.assertEqual(apply(a, hunks), b)
        self.assertEqual(apply(b, hunks, reverse=True), a)
        with self.assertRaises(ValueError):
            apply(a + a, hunks)
        with self.assertRaises(ValueError):
            replacements(a, b, b"@@ -1,1 +1,1 @@\n", 1)


class Cache(unittest.TestCase):
    def test_sequence(self):
        word = b"passed 010R1" + b"000111" * 11 + b"1101"
        self.assertEqual(
            original("C", word), {"calls": 75, "hits": 38, "misses": 36, "rejected": 4, "stale": False}
        )
        self.assertTrue(original("M", b"stale 010R1001")["stale"])
        for item in (word[:-1], word + b"1", word.replace(b"R", b"0"), word + b"\nextra"):
            with self.assertRaises(ValueError):
                original("C", item)

    @staticmethod
    def rgba(x):
        return struct.pack("<4H", 0, x, 0, 65535) * (WIDTH * HEIGHT)

    def test_full_range(self):
        m = self.rgba(0)
        c = self.rgba(65535)
        self.assertEqual(compare(m, c)["first"], [0, 0, 1, 0, 65535, -65535])
        self.assertEqual(compare(c, m)["max_abs"], 65535)
        with self.assertRaises(ValueError):
            compare(m, c[:-1] + b"\x00")
        with self.assertRaises(ValueError):
            compare(m[:-1], c)
        with self.assertRaises(ValueError):
            compare(bytes(len(m)), bytes(len(c)))

    def test_images(self):
        images = {k: self.rgba(v) for k, v in zip(NAMES, [0, 0, 1, 1, 0, 2, 1, 1], strict=True)}
        m = dict(image_evidence("M", images), grid="same", device="test")
        with self.assertRaises(ValueError):
            image_evidence("C", images)
        images["warm"] = images["again"] = images["cold"]
        c = dict(image_evidence("C", images), grid="same", device="test")
        paired(m, c)
        c["hashes"]["initial"] = "drift"
        with self.assertRaises(ValueError):
            paired(m, c)
        images["initial"] = images["after_invalid"] = images["blank"]
        with self.assertRaises(ValueError):
            image_evidence("C", images)


if __name__ == "__main__":
    unittest.main()
