"""Exercise the actual export reader and window boundaries without Windows, AI or a GPU."""

import struct
import sys
import tempfile
import unittest
from contextlib import contextmanager
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


# Replace only the Windows dependencies. Keep the real TIFF reader and export checks.
with patch.dict(sys.modules), patch.object(sys, "path", sys.path.copy()):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lifecycle"))
    sys.modules["capture"] = Mock(require=require)
    sys.modules["measure"] = SimpleNamespace(
        require=require,
        clock=lambda: 0,
        tm=Mock(),
        Samples=object,
        status=lambda h: (90, h.loaded, ""),
        release=lambda h, expected: h.release(expected),
    )
    import capture2 as probe


def tiff(profile, red=1, orientation=1):
    # A 2 x 1 strip, three 16-bit channels. Header, IFD, depth table, profile, pixels.
    depth = 8 + 2 + 13 * 12 + 4
    tags = [
        (256, 4, 1, 2),
        (257, 4, 1, 1),
        (258, 3, 3, depth),
        (259, 3, 1, 1),
        (262, 3, 1, 2),
        (273, 4, 1, depth + 6 + len(profile)),
        (274, 3, 1, orientation),
        (277, 3, 1, 3),
        (278, 4, 1, 1),
        (279, 4, 1, 12),
        (284, 3, 1, 1),
        (317, 3, 1, 1),
        (34675, 7, len(profile), depth + 6),
    ]
    return (
        struct.pack("<2sHIH", b"II", 42, 8, len(tags))
        + b"".join(struct.pack("<HHII", *entry) for entry in tags)
        + struct.pack("<I3H", 0, 16, 16, 16)
        + profile
        + struct.pack("<6H", red, 2, 3, 4, 5, 6)
    )


class Simulated:
    def __init__(self, folder, arm, mutation):
        self.resources = folder
        self.sid = "session"
        self.loaded = arm != "A"
        self.mutation = mutation if arm == "B" else None
        self.level = 200
        self.windows = iter((1, 2, 3))
        self.profile = bytearray(128)
        self.profile[16:20] = b"RGB "
        self.profile[36:40] = b"acsp"
        (folder / "io").mkdir()
        (folder / "io/sRGB.icc").write_bytes(self.profile)

    def release(self, expected):
        require(self.loaded == expected, "unload")
        self.loaded = False

    def settled(self):
        return self.level

    def peak(self, start):
        require(start == next(self.windows), "window start")
        return self.level + 10

    def rpc(self, method, **kwargs):
        if method == "open":
            w, h = (1, 2) if self.mutation == "decoded" else (2, 1)
            return {"width": w, "height": h}, b"", 1
        if method == "render_view":
            self.level = 350
            height = 620 if self.mutation == "aspect" else 600
            return (
                {"generation": 1, "image": {"format": "rgba16", "width": 1200, "height": height}},
                bytes(1200 * height * 8),
                1,
            )
        if method == "probe":
            return {"kind": "raw", "width": 2, "height": 1}, b"", 1
        if method == "get_params":
            return {"params": {"grain_active": False, "exposure_compensation_ev": -0.125}}, b"", 1
        if method == "export_frame":
            self.level = 720
            require(kwargs["long_edge"] == 0 and kwargs["format"] == "tiff16", "recipe")
            if self.mutation == "profile":
                self.profile[50] = 7
            raw = tiff(
                self.profile,
                red=2 if self.mutation == "pixel" else 1,
                orientation=6 if self.mutation == "orientation" else 1,
            )
            Path(kwargs["path"]).write_bytes(raw)
            return (
                {
                    "width": 2,
                    "height": 1,
                    "color_space": "sRGB",
                    "bytes": len(raw),
                    "print_cached": self.mutation == "cache",
                    "timings_ms": {"print": 1, "encode_write": 1},
                },
                b"",
                1,
            )
        require(method in ("set_params", "close"), "unexpected rpc")


class ExportControls(unittest.TestCase):
    def run_pair(self, mutation=None):
        @contextmanager
        def process(build, work, ort, arm, floor, row):
            with tempfile.TemporaryDirectory() as tmp, patch.object(probe, "clock", side_effect=count(1)):
                host = Simulated(Path(tmp), arm, mutation)
                yield host, host, Path(tmp)

        with (
            patch.object(probe, "process", process),
            patch.object(probe, "open_image", side_effect=lambda host, *_: host.rpc("open")),
            patch.object(probe, "infer", return_value=b"mask"),
        ):
            return probe.single((None, None, None), Path("fixture"), "ABR", True, True, 5100)

    def test_separate_windows(self):
        # Provide an ORT placeholder without constructing a real runtime.
        for row in self.run_pair():
            self.assertEqual((row["inferPeak"], row["renderPeak"], row["exportPeak"]), (210, 360, 730))

    def test_wrong_output(self):
        for mutation in ("profile", "pixel", "orientation", "cache", "decoded", "aspect"):
            with self.subTest(mutation=mutation), self.assertRaises((ValueError, RuntimeError)):
                self.run_pair(mutation)
