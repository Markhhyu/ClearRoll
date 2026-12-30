"""Offline counterexamples for the Linux witness. Never start an engine or access user media."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[3] / "tools/imaging_next/white_host"
NAMES = (
    "prepare",
    "host_trial",
    "run",
    "child",
    "variant",
    "capture",
    "route",
    "frame_wire",
    "frame_check",
    "composition",
    "cache_fixture",
    "freeze",
    "host_smoke",
)
saved = {n: sys.modules.pop(n) for n in NAMES if n in sys.modules}
before = sys.path[:]
try:
    sys.path.insert(0, str(TOOLS))
    import host_trial as study
    import prepare
    import run as runner
finally:
    sys.path[:] = before
    for name in NAMES:
        sys.modules.pop(name, None)
    sys.modules.update(saved)

FRAME = bytes(128 * 96 * 3 * 2)
OTHER = b"\x01" + FRAME[1:]
BAD = b"\x02" + FRAME[1:]


class HostControls(unittest.TestCase):
    def test_all_histories_and_counts(self):
        self.assertEqual(study.ARMS, ("base", "effective"))
        self.assertEqual(
            study.HISTORIES, ("A", "B", "AA", "BB", "ABA", "BAB", "WAOA", "WBOB", "WAOB", "WBOA")
        )
        result = {"counts": dict.fromkeys(runner.REQUIRED, 0), "completed": [], "different": []}
        for arm in study.ARMS:
            for name in study.HISTORIES:
                w, opens = study.decode_history(name)
                receipt = {
                    "arm": arm,
                    "history": name,
                    "requests": 2 + 2 * bool(w) + 13 * len(opens),
                    "frames": [
                        {
                            "comparisons": {
                                k: {"to_target": {"elements": 0}} for k in ("live", "view", "tiff")
                            }
                        }
                        for _ in opens
                    ],
                }
                if w:
                    receipt["warm"] = {}
                runner.count(result, receipt)
        self.assertEqual(result["counts"], runner.REQUIRED)
        self.assertEqual(result["different"], [])
        self.assertEqual(len(set(map(tuple, result["completed"]))), 20)
        for extra in ("WB", "AB", "AWB", "WAOBA", "BA"):
            with self.assertRaises(ValueError):
                study.decode_history(extra)

    def test_only_four_expected_base_positions_can_differ(self):
        allowed = {("ABA", 1), ("BAB", 1), ("WAOB", 0), ("WBOA", 0)}
        for arm in study.ARMS:
            for name in study.HISTORIES:
                w, opens = study.decode_history(name)
                for i, letter in enumerate(opens):
                    with self.subTest(arm=arm, name=name, step=i):
                        prev = opens[i - 1] if i else w
                        before = (FRAME if prev == letter else OTHER) if prev else None
                        ok = study.assess(arm, name, i, FRAME, FRAME, before)
                        self.assertEqual(ok["to_target"]["elements"], 0)
                        if arm == "base" and (name, i) in allowed:
                            issue = study.assess(arm, name, i, BAD, FRAME, before)
                            self.assertEqual(issue["to_target"]["elements"], 1)
                            self.assertEqual(issue["to_target"]["pixels"], 1)
                            self.assertEqual(issue["to_target"]["peak"], 2)
                            self.assertEqual(issue["to_previous"]["peak"], 1)
                            with self.assertRaisesRegex(ValueError, "stale"):
                                study.assess(arm, name, i, OTHER, FRAME, before)
                        else:
                            with self.assertRaisesRegex(ValueError, "drift"):
                                study.assess(arm, name, i, BAD, FRAME, before)
        for wrong in (("WAOB", 0, None), ("A", 0, FRAME), ("ABA", 3, FRAME)):
            with self.assertRaises(ValueError):
                study.assess("base", wrong[0], wrong[1], FRAME, FRAME, wrong[2])

    def test_same_cold_stops_and_previous_frame_is_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for c, frame in (("A/0", FRAME), ("B/0", OTHER), ("ABA/1", BAD)):
                file = root / "base" / f"{c}.view"
                file.parent.mkdir(parents=True)
                file.write_bytes(frame)
            with self.assertRaisesRegex(ValueError, "indistinguishable"):
                study.compare(root, "base", "B", 0, "view", FRAME)
            result = study.compare(root, "base", "ABA", 2, "view", FRAME)
            self.assertEqual(result["to_previous"]["peak"], 1)
            self.assertEqual(result["to_previous_frame"]["peak"], 2)
            with self.assertRaisesRegex(ValueError, "drift"):
                study.compare(root, "effective", "B", 0, "view", FRAME)

    def test_success_envelope_cannot_hide_failed_preheat_step(self):
        good = {
            **study.STOCKS,
            "already_warm": False,
            "render_core": "native-vulkan",
            "steps": [{"name": k, "ok": True} for k in ("profiles", "pipeline", "kernels")],
        }
        study.warm_ok(good)
        corrupt = [
            dict(good, film_stock="other"),
            dict(good, already_warm=0),
            dict(good, steps=good["steps"][::-1]),
            dict(good, steps=good["steps"][:2]),
        ]
        for index in range(3):
            for patch_fields in ({"ok": False}, {"error": "ignored"}, {"ok": 1}):
                item = deepcopy(good)
                item["steps"][index].update(patch_fields)
                corrupt.append(item)
        for reply in corrupt:
            with self.assertRaises((ValueError, RuntimeError, AssertionError)):
                study.warm_ok(reply)

    def test_only_a_single_software_device(self):
        text = "  deviceType = PHYSICAL_DEVICE_TYPE_CPU\n  deviceName = llvmpipe (LLVM, 256 bits) \n"
        device = {
            "backend": {
                "device_name": prepare.device_info(text),
                "available": True,
                "api": "vulkan",
                "render_core": "native-vulkan",
                "math_mode": "split",
            }
        }
        study.sw_device(device)
        for wrong in (text * 2, text.replace("CPU", "DISCRETE_GPU"), text.replace("llvmpipe", "other")):
            with self.assertRaises(ValueError):
                prepare.device_info(wrong)
        for change in (
            {"available": 1},
            {"api": "other"},
            {"render_core": "mock"},
            {"device_name": "hardware"},
            {"math_mode": "storage buffers past the advertised limit"},
        ):
            with self.assertRaises(ValueError):
                study.sw_device({"backend": {**device["backend"], **change}})
        with patch.dict(os.environ, {"GITHUB_ACTIONS": "false"}), self.assertRaises(ValueError):
            prepare.hosted()
        with (
            patch.dict(os.environ, {"SPEKTRAFILM_VULKAN_STRICT_LIMITS": "0"}),
            self.assertRaises(ValueError),
        ):
            prepare.icd()
        self.assertEqual(runner.ENV["SPEKTRAFILM_VULKAN_STRICT_LIMITS"], "1")

    def test_exactly_one_object_must_change(self):
        base = {
            "host": "a",
            "setup": "s",
            "objects": {"o/setup_cache.cpp.o": "1", "o/a.o": "2"},
            "resources": {"a.spv": "c"},
            "commands": "d",
            "compile_setup": "e",
            "tests": ["f"],
        }
        changed = dict(base, host="b", setup="t", objects={"o/setup_cache.cpp.o": "3", "o/a.o": "2"})
        self.assertEqual(
            prepare.validate_build({"base": base, "effective": changed}), ["o/setup_cache.cpp.o"]
        )
        for fields in (
            {"objects": base["objects"]},
            {"objects": {}},
            {"host": "a"},
            {"setup": "s"},
            {"objects": {"o/setup_cache.cpp.o": "3", "o/a.o": "4"}},
            {"commands": "x"},
            {"tests": []},
            {"resources": {}},
            {"compile_setup": "x"},
        ):
            with self.assertRaises(ValueError):
                prepare.validate_build({"base": base, "effective": {**changed, **fields}})

    def test_ctest_requires_passed_complete_inventory(self):
        names = [
            "spk_core_setup",
            "spk_vulkan_smoke",
            "spk_host_process_version_workflow",
            "spk_host_view_tier_cache_workflow",
        ]
        raw = (
            '<testsuite tests="4">'
            + "".join(f'<testcase name="{n}" status="run"></testcase>' for n in names)
            + "</testsuite>"
        )
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "ctest.xml"
            self.assertEqual(prepare.ctest_receipt(report, names)["xml"], "absent")
            report.write_text("<testsuite>")
            self.assertEqual(prepare.ctest_receipt(report, names)["xml"], "incomplete")
            report.write_text(raw.replace("></testcase>", "><failure>details</failure></testcase>"))
            record = prepare.ctest_receipt(report, names)
            self.assertNotIn("details", str(record))
            self.assertEqual(record["cases"][0]["issues"], ["failure"])
            report.write_text(raw)
            self.assertEqual(prepare.passed_tests(report, names), sorted(names))
            for bad, requested in (
                (raw, names + ["missing"]),
                (raw.replace("run", "notrun"), names),
                (raw.replace("></testcase>", "><skipped/></testcase>"), names),
                ('<testsuite tests="0"/>', []),
            ):
                report.write_text(bad)
                with self.assertRaises(ValueError):
                    prepare.passed_tests(report, requested)

    def test_retain_only_raw_frames_and_identifiable_partial_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            scratch, case = Path(tmp) / "scratch", Path(tmp) / "case"
            scratch.mkdir()
            case.mkdir()
            for name in ("0.live", ".0.tif.partial-21-0", "1.tif", "1.other", ".2.tif.partial-x", "HOME"):
                (scratch / name).write_bytes(b"test")
            runner.retain_partial(scratch, case)
            self.assertEqual(
                sorted(p.name for p in case.iterdir()), ["0.live", "0.tif.partial-21-0", "1.tif"]
            )
            (scratch / "1.tif").write_bytes(b"replacement")
            with self.assertRaises(ValueError):
                runner.retain_partial(scratch, case)
            self.assertEqual((case / "1.tif").read_bytes(), b"test")

    def test_budgets_fail_closed(self):
        mb = 1024**2
        good = {
            "mem": 1024 * mb + 1,
            "disk": 2048 * mb + 1,
            "rss": 4096 * mb - 1,
            "total": 192 * mb,
            "largest": 12 * mb,
        }
        runner.guard(**good)
        for key, value in good.items():
            change = -1 if key in ("mem", "disk") else 1
            with self.assertRaises(ValueError):
                runner.guard(**{**good, key: value + change})

    def test_only_publish_success_after_accounting_for_final_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            evidence = Path(tmp)
            summary = {"complete": True, "completed": [["base", "A"]]}
            runner.checkpoint(evidence, summary)
            name = evidence / "summary.json"
            limit = {"total": runner.TOTAL - 1, "largest": 50, "mem": 2**32, "disk": 2**33, "rss": 0}
            with patch.object(runner, "sampled", return_value=limit), self.assertRaises(ValueError):
                runner.publish(evidence, summary, time.monotonic())
            partial = json.loads(name.read_bytes())
            self.assertIs(partial["complete"], False)
            self.assertEqual(partial["completed"], summary["completed"])
            with patch.object(runner, "sampled", return_value={**limit, "total": 1024}):
                runner.publish(evidence, summary, time.monotonic())
            self.assertIs(json.loads(name.read_bytes())["complete"], True)
            self.assertEqual(
                json.loads((evidence / "sha256.json").read_bytes())["summary.json"], prepare.digest(name)
            )


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(HostControls)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.testsRun != 10 or result.skipped or not result.wasSuccessful():
        raise SystemExit("incomplete or failed host counterexamples")
