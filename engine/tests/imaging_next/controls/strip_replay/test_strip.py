"""No GPU or real file decode. Deliberately corrupt only synthetic packets."""

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

if __package__:
    from . import strip_read as live
    from . import strip_read_a as reference
else:
    import strip_read as live
    import strip_read_a as reference

NONCE = "3a" * 16


def image():
    value = live.chart().astype("<f4") / np.float32(65535.0)
    return np.stack([value, value * 0.75, value * 0.5], axis=-1).astype("<f4")


def packet(role="TRGGB", src=None):
    data = image() if src is None else src
    observations = {
        "gpu": "test device",
        "vulkan_api_version": "1.2",
        "gpu_available": True,
        "working_precision": "float32",
        "render_core": "native-vulkan",
        "host": "native",
        "spectral": "native",
        "sequence": live.series(role),
        "math_mode": "Vulkan probe passed (test, full shader parity pending)",
    }
    result = {
        "manifest.json": json.dumps({"route": role, "nonce": NONCE, "observed": observations}).encode(),
        "mosaic.u16": live.chart().tobytes(),
    }
    for tag in live.LABELS:
        view = np.rot90(data, 3) if tag == "rotate" else data
        result[tag + ".bin"] = (NONCE + "/" + role + "/" + tag + "\n").encode() + view.tobytes()
    return result


def check(body, role="TRGGB"):
    return live.evaluate(body, role, NONCE, "test device")


def compare(where, src):
    all_rows = []
    for role in live.ORDER:
        body = packet(role, src)
        dest = where / role
        dest.mkdir()
        (dest / "mosaic.u16").write_bytes(body["mosaic.u16"])
        for label in live.LABELS:
            payload = body[label + ".bin"].split(b"\n", 1)[1]
            (dest / (label + ".f32")).write_bytes(payload)
        all_rows.append(check(body, role))
    return live.summarize(all_rows)


class StripReplay(unittest.TestCase):
    def test_agree(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            result = compare(folder, image())
            self.assertTrue(live.clean(result))
            self.assertEqual(result, reference.inspect(folder))
            self.assertEqual(len(result["rows"]), 24)
            name = folder / "URGGB" / "again.f32"
            bad = bytearray(name.read_bytes())
            bad[-4] ^= 1
            name.write_bytes(bad)
            with self.assertRaises(reference.Invalid):
                reference.inspect(folder)

    def test_affected_last_window(self):
        src = image()
        src[520, -1, 2] = 1.0
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            result = compare(root, src)
            self.assertEqual(result, reference.inspect(root))
            self.assertFalse(live.clean(result))
            for a, b in result["rows"].values():
                self.assertEqual(a[0], 0)
                self.assertEqual((b[0], b[3]), (1, 521 * 117 - 1))
                self.assertGreater(b[2], 0.5)

    def test_shift_one(self):
        for iy in (248, 504):
            src = image()
            src[iy : iy + 17] = src[iy - 127 : iy - 110]
            with self.assertRaises(ValueError):
                check(packet(src=src))

    def test_signed_zero(self):
        src = image()
        src[256, 0, 0] = -0.0
        src[128, 0, 0] = 0.0
        a = live.windows(src)
        self.assertEqual(a[0][0], 1)
        self.assertEqual(a[0][2:], [0, 256 * 117])
        self.assertEqual(a, reference.measure(src.tobytes(), "synthetic"))

    def test_controls(self):
        self.assertEqual(len(live.chart().tobytes()), 41886)
        self.assertEqual(live.chart().tobytes(), reference.expected_mosaic())
        packed = [0x02010100, 0x01020001, 0x01000201, 0x00010102]
        for p, y in zip(live.LAYOUTS, packed, strict=True):
            for i, step in enumerate(live.series("T" + p)):
                self.assertEqual(step["words"][4:8], [0x37800080] * 4)
                self.assertEqual(step["words"][18:], [0x477FFF00] * 4)
                self.assertEqual((step["cfa"], step["flip"]), (y, [0, 6, 0][i]))
                self.assertEqual(len(step["names"]), 18)

    def test_bad_link_or_path(self):
        for key, val in (
            ("words", [0] * 22),
            ("names", live.PASSES * 2),
            ("flip", 0),
            ("cfa", 0),
            ("names", ["spk_bayer_highlights_guided", *(live.PASSES * 3)[1:]]),
            ("names", list(reversed(live.PASSES * 3))),
            ("width", 39),
            ("pv", 1),
            ("mode", 1),
            ("words", live.series("TRGGB")[0]["words"][:18] + [0] * 4),
            ("done", True),
            ("done", 0),
        ):
            with self.subTest(key=key):
                data = packet()
                raw = json.loads(data["manifest.json"])
                raw["observed"]["sequence"][1][key] = val
                data["manifest.json"] = json.dumps(raw).encode()
                with self.assertRaises(ValueError):
                    check(data)

    def test_no_substitution(self):
        for k in packet():
            doc = packet()
            doc[k] = doc[k][:-1]
            with self.assertRaises(ValueError):
                check(doc)
        for key in ("open.bin", "rotate.bin", "again.bin", "mosaic.u16"):
            data = packet()
            contents = bytearray(data[key])
            contents[-2] ^= 1
            data[key] = bytes(contents)
            with self.assertRaises(ValueError):
                check(data)
        fake = packet()
        fake["rotate.bin"] = fake["rotate.bin"].split(b"\n", 1)[0] + b"\n" + image().tobytes()
        with self.assertRaises(ValueError):
            check(fake)
        with self.assertRaises(ValueError):
            live.evaluate(packet(), "TRGGB", "3b" * 16, "test device")

    def test_nonfinite_or_uniform(self):
        for v in (float("inf"), float("nan")):
            src = image()
            src[-1, -1, -1] = v
            with self.assertRaises(ValueError):
                check(packet(src=src))
        with self.assertRaises(ValueError):
            check(packet(src=image() * 0 + 0.5))

    def test_intervention_changes_one(self):
        values = [check(packet(tag), tag) for tag in live.ORDER]
        changed = live.ORDER[-1]
        src = image()
        src[-1, 0, 0] += 0.01
        values[-1] = check(packet(changed, src), changed)
        for group in (values, values[:-1], values[::-1]):
            with self.assertRaises(ValueError):
                live.summarize(group)

    def test_per_role_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            data = packet()
            for key, buf in data.items():
                (root / key).write_bytes(buf)
            self.assertEqual(live.read_batch(root, "TRGGB"), data)
            (root / "extra").touch()
            with self.assertRaises(ValueError):
                live.read_batch(root, "TRGGB")
