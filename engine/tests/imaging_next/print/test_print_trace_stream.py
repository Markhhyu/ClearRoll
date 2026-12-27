"""In-memory dispatch records and isolated mock RPCs. Never execute any native code."""

import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import print_narrow_run as run
import print_trace_stream as stream
import test_print_baseline as dummy
from test_print_narrow_math import synthetic, toggle
from test_print_trace_check import _fixture, _raw, _shader_sample

ck = stream.ck
BASE = Path(__file__).resolve().parent
GROUP = "87" * 16
NONCE = "af" * 16


def streams():
    frames, _ = _fixture()
    axis = np.linspace(-3, 4, 256)
    grids = {key: ck.reference_grid(key)[0].tobytes() for key in "CQ"}
    for arm, row in frames.items():
        if arm == "TA":
            continue
        row.update(
            k=256,
            curve_x=_raw(np.repeat(axis, 3)),
            curve_inv=_raw(np.repeat(1 / np.diff(axis), 3)),
            curve_y=_raw(np.repeat(axis + 1.25, 3)),
        )
        if arm == "TF":
            row["fused_meta"][2] = 256
            continue
        row["curve_meta"][0] = 256
        if arm != "TS":
            row["original_map"] = grids["Q" if arm == "TQ" else "C"]
            if arm != "TB":
                row["readback_map"] = row["effective_map"] = row["original_map"]
            grid = np.frombuffer(row["effective_map"], "<f4").reshape(240, 320)
            before = np.frombuffer(row["exposure"], "<f4").reshape(240, 320, 3)
            after = _shader_sample(grid, before, False)
            row.update(
                curve_input=_raw(after),
                cmy=_raw(after + np.float32(1.25)),
                working=_raw(2 - (after + np.float32(1.25))),
            )
    return frames, grids


def encode(entries):
    return b"".join(f"{key} {len(raw)}\n".encode() + raw for key, raw in entries.items())


def record(arm, surface, nonce, frames):
    items = {"id": stream.cfg(surface, arm, nonce), "tier": b"live" if surface == "preview" else b"full"}
    if arm[0] == "T":
        row = frames[arm]
        b = frames["TB"]
        if "effective_map" in row:
            items.update(
                original_map=row["original_map"],
                effective_map=row["effective_map"],
                state_hash=stream.map_hash(row["effective_map"]),
            )
        for key in stream.UPLOADED:
            items["host_" + key] = b[key]
        items["recipe"] = b["ep"] + b["gain"]
        held = {"negative": row["negative"]}
        for index, name in enumerate(row["ops"]):
            tag = f"k{index}"
            items[tag] = stream.description(name)
            layout = stream.BINDINGS[name]
            for slot, meaning in stream.operands(name, index == len(row["ops"]) - 2).items():
                v = {**stream.BOUNDS, "pixels": 76800}.get(meaning, row.get(meaning))
                if isinstance(v, int):
                    v = [v]
                if isinstance(v, list):
                    v = struct.pack("<" + "I" * len(v), *v)
                mapping = held if layout[slot] in "rw" else items
                mapping[f"{tag}_{slot}"] = v
            items[tag + "_bindings"] = layout.encode()
            items[f"s{index}"] = items[f"f{index}"] = b"1"
        items.update(held)
        items["read"] = str(sum(map(len, held.values()))).encode()
    items["done"] = arm[1].encode()
    return items


class StreamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.frames, cls.grids = streams()

    def test_all_paths(self):
        traces, details = {}, {}
        for arm in stream.ORDER:
            buf = encode(record(arm, "preview", NONCE, self.frames))
            row, note = stream.parse(buf, "preview", arm, NONCE, stream.digest(buf))
            if row is None:
                self.assertEqual(arm[0], "U")
                self.assertFalse(note)
            else:
                self.assertEqual(row, self.frames[arm])
                traces[arm] = row
                details[arm] = note
        old, samples = synthetic("preview")
        result = stream.validate_combination("preview", old, samples, traces, details, self.grids)
        self.assertTrue(result["display"]["visible_pass"])
        self.assertEqual(sum(note["read"] for note in details.values()), 27_719_508)
        self.assertEqual(stream.map_hash(bytes(307200)).hex(), "25e3876908d46e15")
        with self.assertRaises(ValueError):
            stream.validate_combination(
                "preview", old, {k: samples[k] for k in stream.visible.MAIN}, traces, details, self.grids
            )

    def test_tamper(self):
        original = record("TB", "tiff16", NONCE, self.frames)

        def reject(entries):
            buf = encode(entries)
            with self.assertRaises(ValueError):
                stream.parse(buf, "tiff16", "TB", NONCE, stream.digest(buf))

        for name in [
            "id",
            "tier",
            "done",
            "k0",
            "k1",
            "s0",
            "f5",
            "k2_bindings",
            "k3_bindings",
            "read",
            "host_matrix",
            "host_chd",
            "host_curve_inv",
            "host_curve_x",
            "k5_1",
            "recipe",
            "k0_4",
            "k2_2",
            "k4_5",
            "effective_map",
            "state_hash",
        ]:
            with self.subTest(name=name):
                reject({**original, name: toggle(original[name], 0)})
        reject({**original, "over": b"1"})
        reject({k: v for k, v in original.items() if k != "f2"})
        reject(dict(reversed(list(original.items()))))
        k0 = original["k0"].replace(b"300 1", b"299 1")
        reject(dict(original, k0=k0))
        buf = encode(original)
        with self.assertRaises(ValueError):
            stream.parse(buf, "tiff16", "TB", NONCE, "1" * 64)
        for bad in (b"", b"x 1\n", b"x 01\nz", b"x 1\nax 1\nb", b"x 1048577\nb", buf[:-1], buf + b"a"):
            with self.assertRaises(ValueError):
                stream.split(bad)

    def test_counterfeit(self):
        for surface in stream.LANES:
            for arm in ("UB", "US", "UF"):
                source = record(arm, surface, NONCE, self.frames)
                for bad in [
                    dict(source, done=b""),
                    dict(source, extra=b"c"),
                    dict(source, id=stream.cfg(surface, "T" + arm[1], NONCE)),
                ]:
                    buf = encode(bad)
                    with self.assertRaises(ValueError):
                        stream.parse(buf, surface, arm, NONCE, stream.digest(buf))
        with self.assertRaises(ValueError):
            stream.cfg("preview", "TC", "f" * 31)

    def test_standard_bindings(self):
        self.assertEqual(
            stream.description("spk_minilab_image_linear"),
            b"spk_minilab_image spk_minilab_image_linear spk_minilab_image_linear_push 76800 300 1 13",
        )
        self.assertEqual(
            stream.description("spk_matmul3"), b"spk_matmul3 spk_matmul3 spk_matmul3_compact 76800 300 1 4"
        )
        self.assertEqual(
            stream.description("spk_optical_dodge_burn"),
            b"spk_optical_dodge_burn spk_optical_dodge_burn spk_optical_dodge_burn 76800 300 1 4",
        )
        self.assertEqual(
            stream.description("spk_print_exposure"),
            b"spk_print_exposure spk_print_exposure spk_print_exposure_push 230400 900 1 4",
        )
        self.assertEqual(stream.BINDINGS["spk_print_expose_develop"], "rrrrrrrrpw")
        self.assertEqual(stream.BINDINGS["spk_optical_dodge_burn"], "rriw")

    def test_cold_replay_and_source_seals(self):
        self._exercise("preview")

    def test_proof(self):
        self._exercise("proof")

    def test_tiff(self):
        self._exercise("tiff16")

    def test_pinned_header(self):
        lo = np.frombuffer(bytes.fromhex("c2410bc0" * 3), "<f4")
        hi = np.frombuffer(bytes.fromhex("ec51383f" * 3), "<f4")
        self.assertEqual(
            stream.BOUNDS, {"low": lo.tobytes(), "inv_span": (np.float32(1) / (hi - lo)).tobytes()}
        )

    def test_earliest_failed_process(self):
        for fault in ("k0_4", "k1_4", "k0_10", "k0_11", "skip", "drift", "visible"):
            with self.subTest(fault=fault):
                self._exercise("preview", fault)

    def test_header_and_negative_build_controls(self):
        marker = b"spektrafilm-native 0.1.0 ("
        stamp = b"Sep  9 2026 01:02:03, math=probe"
        self.assertEqual(run.build_stamp(marker + stamp), (marker + stamp + b"d)").decode())
        for bad in (marker, stamp, marker + stamp * 2, marker + stamp[:-1]):
            with self.assertRaises(ValueError):
                run.build_stamp(bad)
        for fault in ("stamp", "bytes", "split"):
            with self.subTest(fault=fault):
                self._exercise("preview", fault)

    def _exercise(self, surface, fault=None):
        frames = self.frames
        old, samples = synthetic(surface)
        if fault == "visible":
            for key in ("UB", "TB", "US", "TS"):
                samples[key] = toggle(samples[key], 0)
        if fault == "split":
            samples["US"] = toggle(samples["US"], 0)
        seen = []
        builds = {"U": "mock first", "T": "mock second"}

        class Fake(dummy.Synthetic):
            def call(self, method, args=None, **kw):
                reply = super().call(method, args, **kw)
                if method == "hello":
                    arm = (self.folder / "trace.cfg").read_bytes()[:2].decode()
                    reply["build_info"] = builds["T" if arm == "UB" and fault == "stamp" else arm[0]]
                if method == "memory_report" and self.map is not None and fault != "bytes":
                    held = reply["persistent"]
                    held["print_exposure_map_bytes"] = held["sessions"][0]["print_exposure_map_bytes"] = (
                        307200
                    )
                return reply

            def render(self, method, args):
                result = super().render(method, args)
                path = self.folder
                (path / "isolated").mkdir()
                cfg = (path / "trace.cfg").read_bytes().decode()
                role = cfg[1]
                if role in "SF":
                    nodes = self.progress["node_times"]
                    del nodes["printing.minilab"]
                    nodes["printing.develop.print_curves"] = 1.0
                    if role == "S":
                        nodes.update(
                            {
                                "printing.expose.enlarger_spectral": 1.0,
                                "printing.expose.print_exposure": 1.0,
                            }
                        )
                data = record(cfg[:2], surface, cfg[3:], frames)
                seen.append(cfg[:2])
                if cfg[:2] == "TA" and fault in ("k0_4", "k1_4", "k0_10", "k0_11"):
                    data[fault] = toggle(data[fault], 0)
                if cfg[:2] == "TC" and fault == "skip":
                    data["k2_3"] = data["k1_3"]
                if cfg[:2] == "TQ" and fault == "drift":
                    data["k0_6"] = toggle(data["k0_6"], 0)
                (path / "trace.bin").write_bytes(encode(data))
                if surface == "tiff16":
                    data = dummy.encode_tiff(samples[cfg[:2]])
                    Path(args["path"]).write_bytes(data)
                    return dict(result, bytes=len(data))
                return result[0], samples[cfg[:2]]

        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp).resolve()
            history = d / "history"
            history.mkdir()
            (history / "fixture.png").write_bytes(ck.old.fixture())
            for k in "CQ":
                (history / (k + ".bin")).write_bytes(b"".join(v.tobytes() for v in ck.reference_grid(k)))
            resources = ck.old.ENGINE / "resources"
            mock = d / "mock"
            mock.mkdir()
            hosts = {name: mock / name for name in "UT"}
            grid = mock / "grid"
            for item in [*hosts.values(), grid]:
                item.write_bytes(item.name.encode())
            role = surface
            target = d / role

            def simulated(binary, r, g):
                return {
                    "variant": {
                        key: {
                            "base": run.core.BASE,
                            "host": str(f),
                            "host_sha": run.core.digest(f),
                            "grid": str(g),
                            "grid_sha": run.core.digest(g),
                            "resources": str(r),
                            "materials": run.core.PINS,
                            "spv": {k: "1" * 64 for k in run.core.SHADERS},
                            "scripts": run.core.tools(),
                            "flags": run.wire.FLAGS,
                            "limit": run.wire.LIMIT,
                        }
                        for key, f in binary.items()
                    },
                    "tools": run.tools(),
                    "builds": builds,
                    "kernel": {
                        stream.description(n).split()[2].decode() + ".spv": "2" * 64
                        for n in stream.BINDINGS
                    },
                }

            approval = simulated(hosts, resources, grid)
            plan = run.plan(target, GROUP, role, approval)
            with (
                patch.object(stream, "anchors", return_value=(old, self.grids)),
                patch.object(run, "identity", simulated),
                patch.object(run.wire, "Host", Fake),
                patch.object(run.core.subprocess, "Popen", side_effect=AssertionError("mock only")),
            ):
                args = (target, history, GROUP, role, approval, hosts, resources, grid)
                with self.assertRaises(ValueError):
                    run.capture(*args, lambda: False)
                self.assertFalse(target.exists())
                if fault:
                    with self.assertRaises(ValueError):
                        run.capture(*args, lambda: True)
                    count = {"skip": 2, "drift": 3, "visible": 5, "stamp": 3, "bytes": 2, "split": 6}.get(
                        fault, 1
                    )
                    self.assertEqual(seen, list(stream.ORDER[:count]))
                    self.assertFalse((target / "receipt.json").exists())
                    if fault in ("bytes", "stamp"):
                        # A stamp failure is visible at open, prior to render.
                        last = 4 if fault == "stamp" else 2
                        self.assertFalse((target / f"cold{last + 1:02}").exists())
                        self.assertTrue(
                            (target / "stage").read_bytes().splitlines()[-1].startswith(b"failed-")
                        )
                        return
                    self.assertFalse((target / f"cold{count + 1:02}").exists())
                    self.assertTrue(
                        (target / "stage")
                        .read_bytes()
                        .splitlines()[-1]
                        .startswith(f"failed-done-cold{count:02} ".encode())
                    )
                    if fault == "visible":
                        report = run.core.read(target / "visible-failure.json")
                        self.assertFalse(report["far_pass"])
                        self.assertFalse(report["visible_pass"])
                    return
                receipt = run.capture(*args, lambda: True)
                snapshot = run.replay(target, history, plan, receipt)
                self.assertTrue(snapshot["report"]["display"]["visible_pass"])
                self.assertEqual(len(snapshot["files"]), 9)
                with self.assertRaises(ValueError):
                    run.capture(*args, lambda: True)
                for change in [
                    dict(plan, group="ac" * 16),
                    dict(plan, surface="proof" if surface != "proof" else "preview"),
                ]:
                    with self.assertRaises(ValueError):
                        run.replay(target, history, change, receipt)
                with self.assertRaises(ValueError):
                    run.replay(target, history, plan, "0" * 64)
                for name in (
                    "cold01/trace.cfg",
                    "cold01/trace.bin",
                    "cold01/01.tif" if surface == "tiff16" else "cold01/01.rgba",
                    "cold01/stderr.txt",
                    "cold02/04.json",
                    "stage",
                ):
                    p = target / name
                    original = p.read_bytes()
                    with self.subTest(member=name), self.assertRaises(ValueError):
                        p.write_bytes(toggle(original, 0))
                        run.replay(target, history, plan, receipt)
                    p.write_bytes(original)
            with self.assertRaises(ValueError):
                stream.anchors(history, role)

    def test_disallow_ordinary_operation(self):
        for group in ("", None, "B" * 32, "7" * 33, 42):
            with self.assertRaises(ValueError):
                run.signature(group, "preview")
        for role in ("F", "S"):
            bad = {"progress": {"node_times": dict.fromkeys(ck.FILM | ck.SCAN | ck.TABLE, 1)}}
            with self.assertRaises(ValueError):
                stream.request_path(role, bad)
            with self.assertRaises(ValueError):
                stream.request_path(role, bad, True)


if __name__ == "__main__":
    unittest.main()
