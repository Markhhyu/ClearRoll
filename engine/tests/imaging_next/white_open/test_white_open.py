"""Synthetic counterexamples for the cross-open witness. Never start a host."""
from __future__ import annotations

import copy
import importlib.util
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest

import numpy as np

TOOLS = Path(__file__).resolve().parents[3] / "tools/imaging_next/white_open"
before = list(sys.path)
try:
    sys.path.insert(0, str(TOOLS))
    import route
    import warm
    spec = importlib.util.spec_from_file_location("white_capture", TOOLS / "capture.py")
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
finally:
    sys.path[:] = before


class WarmControls(unittest.TestCase):
    def test_sequence_and_counter_limits(self):
        self.assertEqual(warm.CASES, ("OA", "OB", "WAOA", "WBOB", "WAOB", "WBOA", "WAWBOB", "WBWAOA"))
        self.assertEqual(sum(map(len, warm.CASES)), 32)
        miss = dict(hits=0, misses=1, slots=1, same_prior=False, same_first=False)
        self.assertEqual(warm.classification(miss, {}, None, b"a", b"a", False), "correct_build")
        for change in ({"hits": True}, {"misses": 2}, {"slots": 0}, {"same_first": True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                warm.classification({**miss, **change}, {}, None, b"a", b"a", False)

    def test_ownership_and_target_are_both_required(self):
        start = dict(hits=0, misses=1)
        hit = dict(hits=1, misses=1, slots=1, same_prior=True, same_first=True)
        self.assertEqual(warm.classification(hit, start, b"x", b"x", b"x", True), "correct_reuse")
        self.assertEqual(warm.classification(hit, start, b"x", b"x", b"y", True), "old_warm_table")
        for old, current, cross in ((b"x", b"z", True), (b"x", b"x", False)):
            with self.assertRaises(ValueError):
                warm.classification(hit, start, old, current, b"y", cross)
        with self.assertRaises(ValueError):
            warm.classification(dict(hit, same_first=False, misses=2, slots=2),
                                dict(start, misses=2), b"x", b"x", b"y", True)
        miss = dict(hits=0, misses=2, slots=2, same_prior=False, same_first=False)
        self.assertEqual(warm.classification(miss, start, b"x", b"y", b"y", True), "correct_build")

    def test_raw_double_bits_not_approximate_equality(self):
        a = np.array([0., 2., 0., 0., 2., 0.], dtype="<f8")
        b = np.zeros_like(a)
        b[0] = -0.
        row = warm.difference(a.tobytes(), b.tobytes())
        self.assertEqual((row["elements"], row["points"], row["first"], row["peak_index"]),
                         (3, 2, 0, 1))
        self.assertEqual((row["mean"], row["p95"], row["peak"]), (2/3, 2, 2))
        self.assertIsNone(warm.difference(a.tobytes(), a.tobytes())["first"])
        b[2] = np.inf
        with self.assertRaises(ValueError):
            warm.difference(a.tobytes(), b.tobytes())


def dispatch():
    root = Path("isolated") / "files"
    pin = {"id": route.PACK, "version": "1.0.0"}
    roots = {"kind": "setProfileRoots", "roots": [str(root)]}
    opened = {"kind": "open", "path": "/owned/photo1.dng", "session": "sa",
              "params": dict(route.STOCKS), "processVersion": 1, "roots": [str(root)]}
    return root, {
        "saved_photo1": {"packs": {"film": dict(pin)}, "params": {
            "filmStock": "custom", "printStock": "kodak_2383",
        }},
        "open_photo1_A": {"sidecar_pin": pin, "dispatched": [roots, opened],
                          "profile_at_root": {"path": str(root / "custom.json"), "stock": "custom",
                                              "reference_illuminant": "D55", "sha256": route.PAYLOADS["A"]}},
        "host_events_initial": [{"kind": "close", "session": "old"}, copy.deepcopy(roots),
                                copy.deepcopy(opened), {"kind": "renderView", "session": "sa",
                                "tier": "live", "roots": [str(root)], "process_version": 1}],
    }


class TestCrossOpen(unittest.TestCase):
    def test_explicit_version_and_live(self):
        root, obj = dispatch()
        self.assertEqual(route.dispatch(obj, root, "A")["version"], "1.0.0")

    def test_swapped_pin_rejected_even_when_both_claim_the_same_version(self):
        root, obj = dispatch()
        for pin in (obj["open_photo1_A"]["sidecar_pin"], obj["saved_photo1"]["packs"]["film"]):
            pin["version"] = "2.0.0"
        with self.assertRaises(ValueError):
            route.dispatch(obj, root, "A")

    def test_wrong_paper_or_version_or_same_session(self):
        for key, bad in (("processVersion", 2), ("session", "old"), ("kind", "setParams"),
                         ("params", {"film_stock": "custom", "print_stock": "kodak_2393"})):
            root, obj = dispatch()
            for event in (obj["open_photo1_A"]["dispatched"][1], obj["host_events_initial"][2]):
                event[key] = bad
            if key == "session":
                obj["host_events_initial"][-1]["session"] = bad
            with self.subTest(key=key), self.assertRaises(ValueError):
                route.dispatch(obj, root, "A")

    def test_wrong_order_or_extra_open(self):
        for bad in ("reverse", "duplicate", "tiers"):
            root, obj = dispatch()
            events = obj["host_events_initial"]
            if bad == "reverse":
                events[1], events[2] = events[2], events[1]
            elif bad == "duplicate":
                events.append(events[2])
            else:
                events[3]["tier"] = "full"
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                route.dispatch(obj, root, "A")

    def test_no_remote_or_parent_path(self):
        for bad in ("//invalid/remote", "../relative"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                route.local(Path(bad))

    def test_duplicate_or_nonfinite_json_rejected(self):
        for raw in (b'{"v":"1","v":"2"}', b'{"x":NaN}', b'{"x":1e9999}'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                route.parse(raw)

    def test_hot_frame_classification_does_not_presume_an_error(self):
        old = np.array([0, 5, 2, 1, 3, 6], dtype="<u2")
        new = old + 1
        hot = new + 2
        result = probe.judge("ABA", 1, new, old, hot)
        self.assertEqual(result["to_target"]["pixels"], 2)
        self.assertEqual(result["to_target"]["peak"], 2)
        self.assertEqual(result["to_previous"]["peak"], 3)
        self.assertEqual(probe.judge("BAB", 1, old, new, old)["to_target"]["elements"], 0)
        with self.assertRaisesRegex(ValueError, "stale root"):
            probe.judge("ABA", 1, new, old, old)
        for seq, i in (("AA", 1), ("BB", 0), ("ABA", 2), ("BAB", 0)):
            with self.subTest(seq=seq), self.assertRaisesRegex(ValueError, "control drift"):
                probe.judge(seq, i, old, old, hot)

    def test_reject_unexpected_frames(self):
        for hdr, payload in (({"ok": True, "id": 2, "result": {}}, b""),
                             ({"ok": True, "id": 1, "result": {}}, b"x"),
                             ({"ok": False, "id": 1, "error": "conflict"}, b""),
                             ({"ok": True, "id": 1, "result": {"msg": "VK_ERROR_DEVICE_LOST"}}, b"")):
            raw = json.dumps(hdr).encode()
            buf = struct.pack("<II", len(raw), len(payload)) + raw + payload
            with self.subTest(hdr=hdr), tempfile.TemporaryDirectory() as td:
                path = Path(td)
                (path / "stderr.log").touch()
                child = SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(buf))
                with self.assertRaises(ValueError):
                    probe.Wire(child, path).call("hello")
                self.assertEqual((path / "stdout.bin").read_bytes(), buf)
