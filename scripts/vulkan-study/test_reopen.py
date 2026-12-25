"""Offline contracts. No process launch, GPU, or external fixtures."""

import io
import json
import struct
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import reopen
import reopen_audit as audit
import reopen_overlay
import reopen_smoke
from raw_pairs import GROUPS, Reject


def reply(rid, body=b"", **extra):
    header = json.dumps({"id": rid, "ok": True, "result": {}, **extra}).encode()
    return struct.pack("<II", len(header), len(body)) + header + body


def opening():
    raw = dict.fromkeys(["open", "unpack", "convert"], 1)
    raw.update(total=5, process=0, openmp_enabled=True, workers=4)
    return {"timings_ms": {"raw": raw, "decode": 6, "open": 2, "prefetch_hit": False}}


def records():
    rows = []
    for i, (g, arm, cell) in enumerate(reopen.schedule("one"), 1):
        fresh = cell == "fresh"
        export = fresh or cell.endswith("_export")
        steps = audit.sequence(fresh, export)
        metrics = dict.fromkeys([k for k, m in steps if m != "memory_report"], 1)
        metrics.update(dict.fromkeys([*reopen.gpu.STAGES, "render", "rss_mib", "heap_mib", "cpu_ms"], 1))
        if export:
            metrics["encode_write"] = 1
        opens = {"open": audit.decode(opening())}
        if not fresh:
            opens["photo_open"] = audit.decode(opening())
        work = {}
        if arm == "C":
            phases = [k for k in reopen.gpu.PHASES[1:] if k in metrics]
            for p in phases:
                n = 0 if p in ("set", "reset") else 2 if p == "switch" else 1
                work[p] = {
                    "dispatches": n,
                    "allocs": n,
                    "updates": n,
                    "binds": n,
                    "submits": 1,
                    "pushes": 0,
                }
        rows.append(
            {
                "group": g,
                "arm": arm,
                "cell": cell,
                "ordinal": i,
                "metrics": metrics,
                "opens": opens,
                "work": work,
                "trace": {},
                "matched": True,
                "last_ok": "shutdown",
                "requests": len(steps),
                "exit_code": 0,
            }
        )
    return rows


class Classify(unittest.TestCase):
    def setUp(self):
        self.where = {
            "phase": "photo_open",
            "method": "open",
            "state": "await_reply",
            "closed_first": True,
            "last_ok": "photo_probe",
            "exit_code": audit.HEAP,
            "request": 27,
        }

    def test_signed_and_unsigned(self):
        for code in (audit.HEAP, audit.HEAP - (1 << 32)):
            report = audit.failure({**self.where, "exit_code": code}, EOFError("secret"))
            self.assertTrue(report["target_signature"])
            self.assertEqual(report["exit_hex"], "0xC0000374")
            self.assertNotIn("secret", json.dumps(report))

    def test_wrong_request_or_previous_state(self):
        for key, value in (
            ("state", "validate"),
            ("state", "send"),
            ("phase", "photo_open_snapshot"),
            ("method", "memory_report"),
            ("phase", "photo_first"),
            ("last_ok", "close"),
            ("closed_first", False),
        ):
            with self.subTest(key=key, value=value):
                report = audit.failure({**self.where, key: value}, EOFError())
                self.assertFalse(report["target_signature"])
                self.assertEqual(report["reason"], "heap_corruption")
        self.assertFalse(audit.failure(self.where, ValueError())["target_signature"])

    def test_timeout_and_exit_are_separate(self):
        self.assertEqual(audit.failure({}, TimeoutError())["reason"], "timeout")
        for update, reason in (
            ({"timeout": True}, "timeout"),
            ({"forced": True}, "forced_cleanup"),
            ({"exit_code": 0}, "eof"),
            ({"exit_code": 3}, "device_lost"),
            ({"exit_code": 5}, "nonzero_exit"),
            ({"exit_code": None}, "eof"),
        ):
            report = audit.failure({**self.where, **update}, EOFError())
            self.assertFalse(report["target_signature"])
            self.assertEqual(report["reason"], reason)
        report = audit.failure({"exit_code": 0}, Reject("private value"))
        self.assertNotIn("private", json.dumps(report))
        self.assertEqual(report["reason"], "invalid_evidence")

    def test_reject_unexpected_reply(self):
        self.assertEqual(audit.read_reply(io.BytesIO(reply(1, b"ok")), 1, pixels=True), ({}, b"ok"))
        for data in (
            reply(2),
            reply(True),
            reply(1.0),
            reply(1, event="wrong"),
            reply(1, ok=1),
            reply(1, ok=False),
            reply(1, error={"message": "failed"}),
            struct.pack("<II", 1, 1 << 28),
        ):
            with self.assertRaises(Reject):
                audit.read_reply(io.BytesIO(data), 1)

    def test_reject_bad_header_before_body_eof(self):
        for data in (reply(23, b"x"), reply(24, b"x", error={}), reply(24, b"x")):
            with self.assertRaises(Reject):
                audit.read_reply(io.BytesIO(data[:-1]), 24)
        for field in ("result", "error"):
            event = json.dumps({"event": "progress", field: {}}).encode()
            data = struct.pack("<II", len(event), 0) + event + reply(24)
            with self.assertRaises(Reject):
                audit.read_reply(io.BytesIO(data), 24)

    def test_no_duplicate_after_shutdown(self):
        audit.end_of_stream(io.BytesIO())
        with self.assertRaises(Reject):
            audit.end_of_stream(io.BytesIO(reply(33)))

    def test_layer_must_be_active_with_sync(self):
        enabled = "Khronos Validation Layer Active:\nCurrent Enables: VK_VALIDATION_FEATURE_ENABLE_SYNCHRONIZATION_VALIDATION_EXT."
        reopen_smoke.validate_diagnostics(enabled, True)
        reopen_smoke.validate_diagnostics(enabled.replace("_EXT.", "."), True)
        for line in (
            "WARNING layer VK_LAYER_KHRONOS_validation was requested but was not loaded",
            "VK_LAYER_KHRONOS_validation",
            "Khronos Validation Layer Active:\nCurrent Enables: None.",
            enabled.replace("Enables:", "Enables:\nCurrent Disables:"),
            enabled.replace("Enables:", "Enables: \r\nCurrent Disables:"),
            enabled + "\nSYNC-HAZARD",
            enabled + "\nVUID-error",
            enabled + "\nruntime error:",
        ):
            with self.assertRaises(Reject):
                reopen_smoke.validate_diagnostics(line, True)

    def test_truncation_at_each_boundary(self):
        data = reply(7, b"body")
        for n in range(len(data)):
            with self.assertRaises(EOFError):
                audit.read_reply(io.BytesIO(data[:n]), 7, pixels=True)

    def test_fresh_session_required(self):
        host = object.__new__(audit.Host)
        host.next_id = 1
        host.steps = [("photo_open", "open")]
        host.sessions = ["s1"]
        host.audit, host.ids, host.metrics = {}, {}, {}
        host.p = io.BytesIO()
        host.p.stdout = io.BytesIO(reply(1, result=dict(opening(), session="s1")))
        with patch.object(host, "send", return_value=1), self.assertRaisesRegex(Reject, "stale session"):
            host.request("open")
        self.assertNotIn("last_ok", host.audit)

    def test_prefetch_or_unusable_timing(self):
        for key, value in (
            ("unpack", 0),
            ("total", 2),
            ("process", -1),
            ("process", False),
            ("open", float("inf")),
            ("convert", float("nan")),
            ("workers", 0),
        ):
            r = opening()
            r["timings_ms"]["raw"][key] = value
            with self.assertRaises(Reject):
                audit.decode(r)
        r = opening()
        r["timings_ms"]["prefetch_hit"] = True
        with self.assertRaises(Reject):
            audit.decode(r)


class Controls(unittest.TestCase):
    def test_process_38_and_interleaving(self):
        one, two = map(reopen.schedule, ("one", "two"))
        self.assertEqual(one[37], (2, "C", "different_export"))
        self.assertEqual(
            audit.sequence(False, True)[24:28],
            [
                ("close", "close"),
                ("photo_probe", "probe"),
                ("photo_open", "open"),
                ("photo_open_snapshot", "memory_report"),
            ],
        )
        combined = Counter(one[16:] + two[16:])
        for g in GROUPS:
            for arm in "AC":
                for cell in reopen.CELLS:
                    self.assertEqual(combined[g, arm, cell], 1)
        for block in (one, two):
            self.assertEqual(len(block), 48)
            for a, b in zip(block[::2], block[1::2], strict=True):
                self.assertNotEqual(a[1], b[1])
                self.assertEqual(a[::2], b[::2])
        self.assertEqual(len(reopen.schedule("trace")), 16)
        self.assertIn((2, "D", "different_export"), reopen.schedule("trace"))

    def test_no_wrong_or_stale_pixels(self):
        a = ((1, b"a"), (1, b"alt"), "rgb", "icc")
        b = ((1, b"b"), (1, b"other"), "other", "icc")
        refs = {}
        for i, img in enumerate((a, b), 1):
            reopen.compare(refs, i, "fresh", img, None)
        reopen.compare(refs, 1, "different_export", a, b[0])
        reopen.compare(refs, 1, "same", (*a[:2], None, None), a[0])
        for cell, img, second in (
            ("same_export", a, b[0]),
            ("different_export", a, a[0]),
            ("different_export", b, b[0]),
            ("different_export", (*a[:3], "bad"), b[0]),
            ("different_export", (*a[:2], "changed", "icc"), b[0]),
            ("different_export", a, (1, b"third")),
            ("same", a, a[0]),
            ("fresh", b, None),
        ):
            with self.assertRaises(Reject):
                reopen.compare(refs, 1, cell, img, second)
        with self.assertRaises(Reject):
            reopen.compare(refs, 3, "fresh", a, None)

    def test_no_partial_batch(self):
        batch = records()
        self.assertEqual(reopen.summarize(batch, "one")["A_same"]["n"], 4)
        for wrong in (batch[:-1], batch + [batch[0]], batch[1:] + [batch[0]], batch[:37] + batch[38:]):
            with self.assertRaises(Reject):
                reopen.summarize(wrong, "one")

    def test_failed_sample_stops_before_next_launch(self):
        # In-memory transport classification only. No host is launched.
        with tempfile.TemporaryDirectory() as tmp:
            # The mocked gpu.paths must return the same canonical parent as
            # the real CLI, including on Windows runners with a short TEMP path.
            out = Path(tmp).resolve(strict=True) / "out"
            files = [Path(tmp) / str(g) for g in GROUPS]
            for i, p in enumerate(files):
                p.write_bytes(bytes([i]))
            with (
                patch.object(
                    reopen.gpu, "paths", return_value=({"A": None, "B": None, "C": None}, files, out)
                ),
                patch.object(reopen, "identity", return_value={"builds": {"A": {"host_sha256": "stub"}}}),
                patch.object(reopen.raw, "preflight", return_value={}),
                patch.object(reopen.raw, "binary", return_value="stub"),
                patch.object(reopen, "capture", side_effect=EOFError("do not echo")) as simulated,
                self.assertRaises(EOFError),
            ):
                reopen.run(unittest.mock.Mock(block="one"))
            self.assertEqual(simulated.call_count, 1)
            self.assertFalse((out / "report.json").exists())
            failure = (out / "failure.json").read_text(encoding="utf8")
            self.assertNotIn("do not echo", failure)
            self.assertEqual(json.loads(failure)["reason"], "eof")

    def test_no_invalid_row(self):
        for field, value in (
            ("requests", 1),
            ("matched", 1),
            ("exit_code", 3),
            ("exit_code", False),
            ("last_ok", "photo_first"),
            ("trace", {"x": 1}),
            ("work", {}),
            ("opens", {}),
        ):
            batch = records()
            batch[37][field] = value
            with self.subTest(field=field), self.assertRaises(Reject):
                reopen.summarize(batch, "one")
        for key in ("work", "opens"):
            batch = records()
            if key == "work":
                batch[37]["work"] = {"open": -1}
            else:
                batch[37]["opens"]["open"]["raw_total"] = 1
            with self.assertRaises(Reject):
                reopen.summarize(batch, "one")
        for v in (False, 0, float("nan"), float("inf")):
            batch = records()
            batch[37]["metrics"]["photo_open"] = v
            with self.assertRaises(Reject):
                reopen.summarize(batch, "one")

    def test_trace_ownership_and_completeness(self):
        valid = b"CR65 0 +init 1\nCR65 0 -init 2\nCR65 8 +release 3\nCR65 8 -release 5\n"
        ids = {8: "close"}
        self.assertEqual(audit.stages(valid, ids, {})["close"]["release"], 0.000002)
        for bad in (
            valid.replace(b"8 ", b"7 "),
            valid + valid,
            valid.replace(b"5", b"2"),
            valid.split(b"-release")[0][:-7],
        ):
            with self.assertRaises((Reject, ValueError)):
                audit.stages(bad, ids, {})
        partial = {}
        with self.assertRaises(Reject):
            audit.stages(valid.splitlines(keepends=True)[0], ids, partial)
        self.assertEqual(partial["active"], ["init"])

    def test_cross_request_reversal(self):
        data = b"CR65 0 +init 1\nCR65 0 -init 2\nCR65 8 +release 5\nCR65 8 -release 6\nCR65 9 +probe_file 3\nCR65 9 -probe_file 4\n"
        with self.assertRaisesRegex(Reject, "reversed request time"):
            audit.stages(data, {8: "close", 9: "photo_probe"}, {})

    def test_external_overlay_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "overlay"
            reopen_overlay.generate(out)
            with self.assertRaises(FileExistsError):
                reopen_overlay.generate(out)
            generated = (out / "engine/host/session_handlers.cpp").read_text(encoding="utf8")
            self.assertIn('cr65::mark("+warm", q.id)', generated)
            self.assertEqual(generated.count("join_warmer.finish();"), 1)
            main = (out / "engine/host/main.cpp").read_text(encoding="utf8")
            self.assertEqual(main.count('cr65::mark("+init");'), 1)
            self.assertIn(
                'cr65::mark("+init");\ng.engine = spk_engine_create(resources.c_str(), nullptr);\ncr65::mark("-init");',
                main,
            )
        with self.assertRaises(ValueError):
            reopen_overlay.instrument("host/main.cpp", "drift")
        with self.assertRaises(ValueError):
            reopen_overlay.generate(reopen_overlay.ROOT)


class ReopenParity(unittest.TestCase):
    @staticmethod
    def example(order, export_first):
        rows = []
        for i, key in enumerate(order):
            last = i == len(order) - 1
            export = last or (i == 0 and export_first)
            rows.append((key, (key, "icc") if export else None, key + "-edit" if last else None))
        return rows

    def test_fresh_then_reopen_and_switch(self):
        calls = []

        def execute(order, export_first):
            calls.append((order, export_first))
            return self.example(order, export_first)

        reopen_smoke.verify_reopens(execute)
        self.assertEqual(
            calls,
            [("a", True), ("b", True), ("aa", False), ("aba", True), ("ba", False), ("bb", True)],
        )

    def test_wrong_photo_export_profile_and_edit_stop_the_batch(self):
        for index, value in ((0, "b"), (1, ("b", "icc")), (1, ("a", "other")), (2, "b-edit")):
            with self.subTest(index=index, value=value):
                calls = []

                def execute(order, export_first, calls=calls, index=index, value=value):
                    calls.append(order)
                    rows = self.example(order, export_first)
                    if order == "ba":
                        row = list(rows[-1])
                        row[index] = value
                        rows[-1] = tuple(row)
                    return rows

                with self.assertRaises(Reject):
                    reopen_smoke.verify_reopens(execute)
                self.assertEqual(calls[-1], "ba")

    def test_partial_or_indistinct_input_is_not_a_pass(self):
        for invalid in ("partial", "same"):
            with self.subTest(invalid=invalid):

                def execute(order, export_first, invalid=invalid):
                    if invalid == "same":
                        return self.example("a", export_first)
                    return self.example(order, export_first)[:1]

                with self.assertRaises(Reject):
                    reopen_smoke.verify_reopens(execute)


if __name__ == "__main__":
    unittest.main()
