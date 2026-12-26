"""Fully synthesized files, RPC and device responses. No engine or grid executable starts."""

import contextlib
import io
import os
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import print_inputs as pi
from print_inputs import base, canonical, ck, mat, old, path, wire
from test_print_baseline import hello


def tiff(rgb, space):
    icc = (old.ENGINE / "resources/io/sRGB.icc").read_bytes()
    if space == "Display P3":
        template = mat.p3_template()
        icc = template[:24] + struct.pack(">6H", 2026, 12, 26, 1, 2, 3) + template[36:]
    start = (184 + len(icc) + 15) & ~15
    entries = [
        (256, 4, 1, 320),
        (257, 4, 1, 240),
        (258, 3, 3, 176),
        (259, 3, 1, 1),
        (262, 3, 1, 2),
        (273, 4, 1, start),
        (274, 3, 1, 1),
        (277, 3, 1, 3),
        (278, 4, 1, 240),
        (279, 4, 1, len(rgb)),
        (284, 3, 1, 1),
        (34675, 7, len(icc), 184),
    ]
    head = b"II*\0\x08\0\0\0" + struct.pack("<H", len(entries))
    head += b"".join(struct.pack("<HHII", *tag) for tag in entries)
    head = head.ljust(176, b"\0") + struct.pack("<HHHH", 16, 16, 16, 0) + icc
    return head.ljust(start, b"\0") + rgb


def raw_metadata():
    return {
        "make": "Synthetic",
        "model": "WP3I Fixture",
        "orientation": 1,
        "lens_correction": {"applied": False},
        "profile": {
            "requested": False,
            "applied": False,
            "present": False,
            "source": "embedded",
            "unique_camera_model": "Synthetic WP3I",
            "encoding_ignored_for_2_5d": False,
            "white_point_k": 0,
            "weight_g": 1,
            "ignored": [],
            "reason": "DNG has no profile tables",
        },
        "lens_opcodes": {
            "requested": "ignore",
            "present": False,
            "applied": False,
            "applied_ids": [],
            "lists": {"1": 0, "2": 0, "3": 0},
            "skipped_optional": [],
            "skipped_unsupported": [],
            "deferred_full_size": False,
        },
        "color_calibration": {"requested": "decoder", "available": False},
    }


def grid(*args, **kwargs):
    layer = ck.decode(kwargs["input"])["adjustments"]["opticalDodgeBurn"][0]
    ev = layer["ev"]
    weight = mat.weights()
    plane = (0.0 + weight * ev).astype("<f4")
    raw = plane.tobytes() + np.floor(weight * 255 + 0.5).astype("u1").tobytes()
    return SimpleNamespace(stdout=raw, stderr=b"")


def diagnostics(warm):
    # Derive the two source labels and the six post-Z misses independently.
    cold = wire.expected_stderr(False)
    two = [("view_stage", "tier_image"), ("view_stage", "print_total")]
    expected = cold[:9] + two + cold[9:]
    if warm:
        expected += (
            two
            + [
                ("view_stage", label)
                for label in ("tier_image", "negative", "print_run", "print_pack", "print_total")
            ]
            * 6
        )
    return (
        b"\n".join([wire.DISPATCH, *(canonical({k: v, "ms": 0.4}).encode() for k, v in expected)]) + b"\n"
    )


class Synthetic:
    copy_red = False

    def __init__(self, cmd, folder, deadline):
        self.root, self.folder = cmd[2], folder
        self.count = 0
        self.ev = None
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            raw = diagnostics(self.folder.name == "warm")
            (self.folder / "stderr.txt").write_bytes(raw)
            old.save(
                self.folder / "exit.json",
                wire.receipt(
                    SimpleNamespace(pid=9, returncode=0),
                    raw.count(b"\n"),
                    0,
                    len(raw),
                    True,
                    False,
                    self.count + 1,
                ),
            )

    def call(self, method, params=None, **kwargs):
        self.count += 1
        if method == "hello":
            h = hello(self.root)
            h["methods"] += [
                "open",
                "redecode",
                "get_params",
                "render_linear_print",
                "render_source",
                "close",
                "memory_report",
                "progress",
                "shutdown",
            ]
            h.update(
                export_pipeline=False,
                build_info="spektrafilm-native 0.1.0 (Dec 26 2026 01:02:03, math=probed)",
            )
            h["capabilities"].update(engine="spektrafilm.native", version=h["build_info"])
            return h
        if method == "open":
            self.dng = params["path"].endswith(".dng")
            info = {
                "session": "s13",
                "process_version": 2,
                "kind": "raw" if self.dng else "png",
                "width": 320,
                "height": 240,
                "params": ck.EXPECTED,
                "timings_ms": {"prefetch_hit": False},
                "detected_input": dict(ck.ENCODING, input_color_space_source="caller"),
                "output_color_space": "ProPhoto RGB",
                "full_resolution": True,
            }
            if self.dng:
                info.update(metadata=raw_metadata())
                info["timings_ms"]["raw"] = {"fused_pack": False, "openmp_enabled": True, "workers": 1}
            else:
                info.update(
                    input_profile={
                        "source": "assumed-linear-prophoto",
                        "profile_name": "Linear ProPhoto RGB",
                    }
                )
            return info
        if method == "close":
            self.closed, self.ev = True, None
            return {}
        if method == "memory_report":
            cached = int(self.ev is not None)
            data = {
                "source_bytes": 0 if self.closed else 921600,
                "negatives": cached,
                "cached_view_bytes": cached * 921600,
                "cached_negative_bytes": cached * 921600,
                "print_exposure_map_bytes": 310000 if self.ev else 0,
            }
            sessions = [] if self.closed else [dict(data, residency_suspended=False, session_id="s52")]
            return {
                "persistent": dict(data, sessions=sessions),
                "pressure": {"critical_pending": False, "critical_events": 0, "warn_events": 0},
            }
        if method == "progress":
            return self.progress
        if method == "get_params":
            return {"params": ck.EXPECTED}
        return self.render(method, params)

    def render(self, method, args):
        source = method == "render_linear_print"
        layers = args["adjustments"].get("opticalDodgeBurn")
        current = layers[0]["ev"] if layers else 0
        active = bool(current)
        hit = not source and self.ev == current
        upload = not source and (self.ev or 0) != current
        nodes = set()
        if not source and not hit:
            nodes = ck.SCAN | (ck.OPTICAL if active else ck.TABLE)
            if self.ev is None:
                nodes |= ck.FILM
        if not source:
            self.ev = current
        self.progress = {
            "progress_id": f"p{self.count}",
            "node_times": {k: 0.1 for k in nodes},
            "auto_exposure_ev": None,
            "pct": 100,
            "done": True,
            "cancelled": False,
            "memory_pressure_critical": False,
        }
        optical = {
            "active": active,
            "uploaded": upload,
            "width": 320 if active else 0,
            "height": 240 if active else 0,
            "bytes": 307200 if active else 0,
            "ms": 0.3 if upload else 0,
        }
        reply = {"generation": args["generation"], "print_cached": hit, "optical_dodge_burn": optical}
        if source:
            rgb = mat.png_codes(mat.fixture("png")).astype(float) / 65535
            if self.dng:
                rgb *= (0.95, 0.86, 0.91)
            img = {
                "width": 320,
                "height": 240,
                "source_width": 320,
                "source_height": 240,
                "linear": True,
                "row_bytes": 3840,
                "format": "rgb32f",
                "color_space": "ProPhoto RGB",
            }
            return dict(reply, process_version=2, image=img), rgb.astype("<f4").tobytes()
        proof = method == "render_proof"
        color = mat.SPACES[args["display"]]
        img = np.full((240, 320, 4), 184 if active else 132, dtype="u1" if proof else "<u2")
        img[:, :, 3] = np.iinfo(img.dtype).max
        img[:, :, 1] = np.rint(img[:, :, 1] - mat.weights() * 40 * current)
        if color == "Display P3" and not self.copy_red:
            img[:20, -30:, 0] += 14
        reply["timings_ms"] = {"optical_dodge_burn": optical["ms"]}
        if method == "export_frame":
            data = tiff(img[:, :, :3].tobytes(), color)
            Path(args["path"]).write_bytes(data)
            return dict(
                reply,
                width=320,
                height=240,
                bytes=len(data),
                path=args["path"],
                color_space=color,
                exif_copied=True,
            )
        image = {
            "width": 320,
            "height": 240,
            "color_space": color,
            "row_bytes": 1280 if proof else 2560,
            "format": "rgba8" if proof else "rgba16",
        }
        if proof:
            reply.update(
                file_width=320,
                file_height=240,
                bit_depth=16,
                compression_simulated=False,
                color_space=color,
                stats={
                    "pixels": 76800,
                    "moved_fraction": 0.1,
                    "clipped_fraction": 0.1,
                    "outside_fraction": 0.1,
                },
            )
        else:
            image.update(source_width=320, source_height=240, geometry={}, processed=True)
            reply.update(process_version=2, tier="live")
        return dict(reply, image=image), img.tobytes()


@contextlib.contextmanager
def simulated():
    with (
        patch.object(pi, "Host", Synthetic),
        patch.object(pi.subprocess, "run", grid),
        patch.object(pi.subprocess, "Popen", side_effect=AssertionError("unexpected launch")),
        patch.object(os, "replace", side_effect=AssertionError("unexpected replace")),
    ):
        yield


@contextlib.contextmanager
def changed(file, data):
    before = file.read_bytes()
    try:
        file.write_bytes(data)
        yield
    finally:
        file.write_bytes(before)


class InputControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = root = Path(cls.tmp.name).resolve()
        cls.host, cls.grid = root / "host.mock", root / "grid.mock"
        cls.host.write_bytes(b"no actual executable")
        cls.grid.write_bytes(b"no actual grid")
        cls.resources = assets = root / "resources"
        (assets / "vulkan").mkdir(parents=True)
        for shader in pi.SHADERS:
            (assets / "vulkan" / f"{shader}.spv").write_bytes(shader.encode())
        for key in base.PINS:
            target = assets / key
            target.parent.mkdir(exist_ok=True)
            target.write_bytes((old.ENGINE / "resources" / key).read_bytes())
        cls.programs = cls.host, cls.resources, cls.grid
        cls.registry = root / "book.json"
        cls.roots = [root / ("-".join(cell)) for cell in pi.CELLS]
        with simulated():
            pi.register(*cls.programs, cls.registry)
            for cell, dest in zip(pi.CELLS, cls.roots, strict=True):
                pi.capture(*cell, *cls.programs, dest, cls.registry)

    def test_total(self):
        result = pi.compare(self.roots[::-1], self.registry)
        self.assertEqual((result["cells"], result["pairs"], result["processes"]), (12, 96, 108))
        self.assertEqual(len({v["linear"] for v in result["inputs"].values()}), 2)
        self.assertEqual(len((self.roots[0] / "stage").read_bytes().splitlines()), 50)
        for name, calls, lines in (("warm", 41, 66), ("cold08", 13, 34)):
            record = base.read(self.roots[0] / name / "exit.json")
            self.assertEqual((record["calls"], record["stderr_lines"]), (calls, lines))

    def test_unregistered_or_duplicate(self):
        with self.assertRaises(FileExistsError):
            pi.register(*self.programs, self.registry)
        with self.assertRaises(ValueError):
            pi.compare(self.roots, self.roots[0] / "registry.json")
        other = self.root / "other.json"
        pi.register(*self.programs, other)
        with self.assertRaises(ValueError):
            pi.compare(self.roots, other)
        with self.assertRaises(ValueError):
            pi.compare([self.roots[0]] * 12, self.registry)
        with self.assertRaises(ValueError):
            pi.compare(self.roots[:1], self.registry)
        for mutation in ("order", "batch"):
            book = base.read(self.registry)
            cells = book["cells"]
            if mutation == "order":
                cells.reverse()
            else:
                cells[2]["batch"] = cells[0]["batch"]
            with changed(self.registry, (canonical(book) + "\n").encode()), self.assertRaises(ValueError):
                pi.registration(self.registry)

    def test_same_color_names_with_copied_pixels(self):
        copy = self.root / "copied-red"
        with simulated(), patch.object(Synthetic, "copy_red", True):
            pi.capture("png", "display-p3", "preview", *self.programs, copy, self.registry)
        with self.assertRaisesRegex(ValueError, "red patch"):
            pi.compare([copy if i == 3 else r for i, r in enumerate(self.roots)], self.registry)

    def test_source_and_grid(self):
        self.assertEqual(len(mat.fixture("dng")), 154162)
        self.assertEqual(len(mat.p3_template()), 2520)
        for root, target in (
            (self.roots[0], "fixture.png"),
            (self.roots[6], "fixture.dng"),
            (self.roots[6], "K.bin"),
            (self.roots[9], "P.bin"),
            (self.roots[8], "U.bin"),
            (self.roots[3], "D.bin"),
        ):
            p = root / target
            data = bytearray(p.read_bytes())
            data[1001] ^= 1
            with self.subTest(target=target), changed(p, data), self.assertRaises(ValueError):
                pi.run_cell(root, base.read(root / "run.json"))
        for kind, root in (("png", self.roots[0]), ("dng", self.roots[6])):
            reply = base.read(root / "warm/source.json")["result"]
            rgb = np.frombuffer((root / "warm/source.f32").read_bytes(), "<f4").reshape(240, 320, 3).copy()
            rgb[5:15, 296:312] = rgb[69:79, 264:280]
            with self.assertRaises(ValueError):
                path.source(rgb.tobytes(), reply, kind)

    def test_frames(self):
        root = self.roots[0]
        for label in (
            "warm/01.rgba",
            "warm/07.rgba",
            "warm/08.rgba",
            "cold05/05.rgba",
            "cold01/source.f32",
            "cold08/08.rgba",
        ):
            where = root / label
            blob = bytearray(where.read_bytes())
            blob[0] ^= 1
            with self.subTest(label=label), changed(where, blob), self.assertRaises(ValueError):
                pi.run_cell(root, base.read(root / "run.json"))
        with (
            changed(root / "warm/04.rgba", (root / "warm/05.rgba").read_bytes()),
            self.assertRaises(ValueError),
        ):
            pi.run_cell(root, base.read(root / "run.json"))

    def test_batch_reseals_cannot_hide_wrong_content(self):
        root = self.roots[7]
        for tag in (50721, 50778):
            file = root / "fixture.dng"
            data = bytearray(file.read_bytes())
            entries = struct.unpack_from("<H", data, 8)[0]
            pos = next(
                p for p in range(10, 10 + entries * 12, 12) if struct.unpack_from("<H", data, p)[0] == tag
            )
            data[pos + 8 if tag == 50778 else struct.unpack_from("<I", data, pos + 8)[0]] ^= 1
            with self.subTest(tag=tag), changed(file, data):
                receipt = base.read(root / "receipt.json")
                receipt["files"][file.name] = old.digest(data)
                with (
                    changed(root / "receipt.json", canonical(receipt).encode()),
                    self.assertRaisesRegex(ValueError, "source file"),
                ):
                    pi.verify(root)
        blob = bytearray((root / "D.bin").read_bytes())
        blob[3] ^= 128
        with self.assertRaisesRegex(ValueError, "coverage or EV"):
            mat.check_grid(blob, "D")
        for step, key, value in (
            ("01", "alpha", None),
            ("07", "bit_depth", 8),
            ("08", "color_space", "Display P3"),
        ):
            file = root / f"warm/{step}.rgba"
            pixels = bytearray(file.read_bytes())
            result = base.read(file.with_suffix(".json"))["result"]
            if key == "alpha":
                pixels[3] ^= 1
            else:
                result[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                path.pixels(pixels, "proof", "srgb", result, "")

    def test_common_linear_shift_and_label_fault(self):
        png, dng = self.roots[0], self.roots[6]
        data = bytearray((png / "warm/source.f32").read_bytes())
        data[0] ^= 1
        with self.assertRaisesRegex(ValueError, "PNG linear"):
            path.source(data, base.read(png / "warm/source.json")["result"], "png")
        for row, col in ((68, 67), (77, 78)):
            data = bytearray((dng / "warm/source.f32").read_bytes())
            data[12 * (row * 320 + col)] ^= 1
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "DNG plateau"):
                path.source(data, base.read(dng / "warm/source.json")["result"], "dng")
        with (
            changed(dng / "warm/03.json", (dng / "cold03/03.json").read_bytes()),
            self.assertRaisesRegex(ValueError, "process"),
        ):
            pi.run_cell(dng, base.read(dng / "run.json"))

    def test_raw_config_and_status(self):
        root = self.roots[6]
        for label, keys, value in (
            ("warm/open", "opened.metadata.profile.applied", True),
            ("warm/open", "opened.metadata.model", "Aliased"),
            ("warm/open", "opened.timings_ms.raw.workers", True),
            ("warm/open", "opened.params.camera_ssf_profile", "auto"),
            ("warm/source", "memory.persistent.negatives", 1),
            ("warm/source", "memory.persistent.cached_view_bytes", 8),
            ("warm/source", "result.print_cached", True),
            ("warm/01", "memory.persistent.negatives", 0),
            ("warm/02", "progress.node_times", {"printing.minilab": 1}),
            ("warm/03", "result.optical_dodge_burn.active", False),
            ("warm/04", "batch", "f" * 32),
            ("warm/04", "args.geometry", {"flipH": True}),
            ("warm/04", "progress.progress_id", "p1"),
            ("warm/05", "result.image.color_space", "Display P3"),
            ("warm/05", "params.print_stock", "kodak_2393"),
            ("warm/06", "progress.node_times", {"printing.develop.print_curves": 0.2}),
            ("warm/08", "result.optical_dodge_burn.uploaded", False),
            ("warm/closed", "persistent.cached_negative_bytes", 5),
        ):
            f = root / (label + ".json")
            record = base.read(f)
            current = record
            parts = keys.split(".")
            for key in parts[:-1]:
                current = current[key]
            current[parts[-1]] = value
            with (
                self.subTest(label=label, field=keys),
                changed(f, canonical(record).encode()),
                self.assertRaises(ValueError),
            ):
                pi.run_cell(root, base.read(root / "run.json"))

    def test_profile_and_tiff_extent(self):
        raw = (self.roots[5] / "warm/01.tif").read_bytes()
        self.assertEqual(mat.tiff16(raw, "display-p3").shape, (240, 320, 3))
        with self.assertRaises(ValueError):
            mat.tiff16(raw, "srgb")
        for i in (0, 18, 154, 178, 184 + 36, 184 + 2519):
            corrupt = bytearray(raw)
            corrupt[i] ^= 1
            with self.subTest(i=i), self.assertRaises(ValueError):
                mat.tiff16(corrupt, "display-p3")
        stamp = 184 + 24
        with self.assertRaises(ValueError):
            mat.tiff16(raw[:stamp] + bytes(12) + raw[stamp + 12 :], "display-p3")
        dated = raw[:stamp] + struct.pack(">6H", 2020, 2, 29, 2, 0, 0) + raw[stamp + 12 :]
        self.assertTrue(np.array_equal(mat.tiff16(raw, "display-p3"), mat.tiff16(dated, "display-p3")))

    def test_resigned_close_device_faults(self):
        root = self.roots[0]
        name = "warm/closed.json"
        for case, reason in (("nested", "device result"), ("pressure", "device failure")):
            record = base.read(root / name)
            if case == "nested":
                record["nested"] = {"VkResult": -4}
            else:
                record["pressure"]["note"] = "device lost"
            data = canonical(record).encode()
            receipt = base.read(root / "receipt.json")
            receipt["files"][name] = old.digest(data)
            with (
                self.subTest(case=case),
                changed(root / name, data),
                changed(root / "receipt.json", canonical(receipt).encode()),
                self.assertRaisesRegex(ValueError, reason),
            ):
                pi.verify(root)

    def test_stderr_and_stage(self):
        for warm in (True, False):
            original = diagnostics(warm)
            lines = original.splitlines(keepends=True)
            for raw in (
                original[:-1],
                original + b'{"result":"device\\tlost"}\n',
                b"".join(lines[:10] + lines[12:]),
                b"".join(lines[:-1]),
            ):
                with self.assertRaises(ValueError):
                    path.check_stderr(raw, warm)
        root = self.roots[0]
        raw = (root / "stage").read_bytes()
        for item in (raw[:-1], raw + b"complete\n", raw[raw.index(b"\n") + 1 :]):
            with changed(root / "stage", item), self.assertRaises(ValueError):
                pi.verify(root)

    def test_host_exit_and_initial_error(self):
        for fail in (True, False):
            folder = self.root / f"exit-{fail}"
            folder.mkdir()
            data = canonical({"id": 1, "result": {}, "ok": True}).encode()
            p = SimpleNamespace(
                pid=10,
                returncode=int(fail),
                wait=lambda timeout, code=int(fail): code,
                stdin=io.BytesIO(),
                stderr=io.BytesIO(diagnostics(False)),
                stdout=io.BytesIO(struct.pack("<II", len(data), 0) + data),
                poll=lambda: 0,
                kill=lambda: None,
            )
            primary = PermissionError(5, "mock first error")
            with patch.object(wire.subprocess, "Popen", return_value=p):
                if fail:
                    with (
                        self.assertRaises(PermissionError) as error,
                        pi.Host(["mock"], folder, time.monotonic() + 5),
                    ):
                        raise primary
                    self.assertIs(primary, error.exception)
                else:
                    with pi.Host(["mock"], folder, time.monotonic() + 5):
                        pass

    def test_drift_and_append_failure(self):
        with simulated(), changed(self.host, b"unexpected"), self.assertRaises(ValueError):
            pi.capture(*pi.CELLS[0], *self.programs, self.root / "host-drift", self.registry)
        original = base.mark
        fault = PermissionError(5, "initial")

        def write(root, value):
            if value.startswith("running-warm-05 "):
                raise fault
            if value.startswith("failed-"):
                raise PermissionError(5, "secondary")
            original(root, value)

        out = self.root / "stopped"
        with simulated(), patch.object(base, "mark", write), self.assertRaises(PermissionError) as failure:
            pi.capture(*pi.CELLS[0], *self.programs, out, self.registry)
        self.assertIs(failure.exception, fault)
        self.assertFalse((out / "warm/05.json").exists())
        self.assertFalse((out / "receipt.json").exists())


if __name__ == "__main__":
    unittest.main()
