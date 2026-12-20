"""Synthetic protocol faults, never a substitute for the native measurements."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import raw_study as study
from raw_pairs import (
    GROUPS,
    METRICS,
    SCHEDULE,
    Reject,
    check_gpu,
    delta,
    group_interval,
    percentile,
    summarize,
)


def gpu(arm, count):
    push = arm == "B"
    sets = 0 if push else count
    modern = int(arm != "C")
    return {
        "arm": arm,
        "vendor": 0x10DE,
        "device": 1,
        "driver": 2,
        "loader": 0x404123,
        "device_api": 0x404321,
        "api": 0x402000 + 0x2000 * modern,
        "feature": modern,
        "limit": 16 * modern,
        "entry": modern,
        "enabled": int(push),
        "pools": int(not push),
        "allocs": sets,
        "updates": sets,
        "binds": sets,
        "pushes": count - sets,
        "dispatches": count,
        "submits": count // 2,
        "max_bindings": 8,
        "layouts": 2,
        "push_layouts": 2 if push else 0,
        "resets": sets // 2,
    }


def record(group, order, arm):
    def stage(i):
        start, end = gpu(arm, i), gpu(arm, i + 6)
        return start, end, delta(start, end, arm)

    values = {k: 100 for k in METRICS}
    if arm == "B":
        values["switch"] += group * (1 if order == "AB" else -3)
    return {
        "group": group,
        "order": order,
        "arm": arm,
        "matched": True,
        "export_cached": True,
        "preflight": {"free_mib": 4000, "busy_pct": 1, "temp_c": 60},
        "metrics": values,
        "gpu": gpu(arm, 26),
        "switch": stage(10),
        "export": stage(20),
    }


def batch():
    return [record(*item) for item in SCHEDULE]


class Checks(unittest.TestCase):
    def test_crossover(self):
        rows = batch()
        report = summarize(rows)
        self.assertEqual([report[a]["runs"] for a in "ABC"], [16, 16, 8])
        self.assertEqual(report["B"]["calls"]["switch"]["pushes"], 96)
        self.assertEqual(report["A"]["calls"]["switch"]["binds"], 96)
        self.assertEqual(report["switch"]["pct"], -4.5)
        self.assertEqual(report["switch"]["orders_pct"]["AB"]["p50"], 4.5)
        self.assertEqual(report["switch"]["orders_pct"]["BA"]["p50"], -13.5)
        self.assertEqual(report["switch"]["groups_below_minus5"], 3)
        self.assertEqual(report["switch"]["pair_pct"]["p95"], 8)

    def test_nearest_rank_and_cluster_interval(self):
        self.assertEqual(percentile(range(1, 39), 95), 37)
        self.assertEqual(group_interval([7] * 8), [7, 7])
        self.assertEqual(group_interval([0] * 4 + [1] * 4), [0, 1])
        with self.assertRaises(Reject):
            group_interval([1] * 16)

    def test_mixed_and_unavailable(self):
        for arm, key, bad in [
            ("A", "api", 0x402000),
            ("B", "loader", 0x403FFF),
            ("B", "device_api", 0x403FFF),
            ("B", "feature", 0),
            ("B", "limit", 15),
            ("B", "entry", 0),
            ("B", "enabled", 0),
            ("B", "layouts", 0),
            ("B", "push_layouts", 1),
            ("A", "push_layouts", 1),
            ("B", "resets", 1),
            ("B", "pools", 1),
            ("B", "binds", 1),
            ("B", "allocs", 1),
            ("B", "pushes", 0),
            ("A", "pools", False),
            ("A", "enabled", 1),
            ("A", "binds", 0),
            ("A", "updates", 0),
            ("C", "api", 0x404000),
            ("C", "pushes", 1),
            ("C", "vendor", 0),
            ("A", "submits", 0),
            ("B", "max_bindings", 0),
            ("B", "arm", "A"),
        ]:
            with self.subTest(arm=arm, key=key), self.assertRaises(Reject):
                check_gpu({**gpu(arm, 4), key: bad}, arm)

    def test_startup_probe_does_not_count(self):
        for arm in "ABC":
            with self.assertRaises(Reject):
                delta(gpu(arm, 4), gpu(arm, 4), arm)
            with self.assertRaises(Reject):
                delta(gpu(arm, 4), gpu(arm, 5), arm)  # dispatch, no submit
            with self.assertRaises(Reject):
                delta(gpu(arm, 6), gpu(arm, 4), arm)

    def test_no_filter_or_resort(self):
        for mutate in (
            lambda r: r.pop(),
            lambda r: r.reverse(),
            lambda r: r[2].update(group=1),
            lambda r: r[-1].update(matched=False),
            lambda r: r[4]["gpu"].update(driver=9),
            lambda r: r[3]["switch"][2].update(dispatches=0),
            lambda r: r[1]["metrics"].update(switch=float("nan")),
            lambda r: r[1]["metrics"].update(switch=True),
            lambda r: r[1]["metrics"].update(export=0),
            lambda r: r[1]["metrics"].update(film=0),
            lambda r: r[1]["metrics"].update(readback=0),
            lambda r: r[1]["metrics"].update(extra=123),
            lambda r: r[0].update(extra=123),
            lambda r: r[0].update(export_cached=False),
        ):
            rows = batch()
            mutate(rows)
            with self.assertRaises(Reject):
                summarize(rows)

    def test_isolation(self):
        with self.assertRaises(Reject):
            study.unique_fields([("api", 1), ("api", 2)])
        with patch.dict(
            "os.environ",
            {
                "SPEKTRAFILM_NODE_TIMINGS": "1",
                "VK_INSTANCE_LAYERS": "x",
                "CLEARROLL_HOST_CRASH_DUMP_DIR": "shared",
            },
        ):
            env = study.environment("temporary", "B")
        self.assertEqual(env["CLEARROLL_RESEARCH_ARM"], "B")
        self.assertEqual(env["LOCALAPPDATA"], "temporary")
        self.assertFalse(
            {
                "SPEKTRAFILM_NODE_TIMINGS",
                "VK_INSTANCE_LAYERS",
                "CLEARROLL_HOST_CRASH_DUMP_DIR",
            }.intersection(env)
        )

    def test_private_failure_stops_and_preserves_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            args = SimpleNamespace(build=folder / "build", copies=folder / "copies", out=folder / "out")
            args.build.mkdir()
            args.copies.mkdir()
            for i in GROUPS:
                (args.copies / f"{i}.ARW").write_bytes(bytes([i]))
            host = args.build / "engine/host/clearroll-host.exe"
            host.parent.mkdir(parents=True)
            host.touch()
            with (
                patch.object(study, "preflight", return_value={}),
                patch.object(study, "identity", return_value={"host_sha256": study.sha(host)}),
                patch.object(study, "run_arm", side_effect=OSError("private token")) as arm,
            ):
                with self.assertRaises(OSError):
                    study.run(args)
                arm.assert_called_once()
            failure = json.loads((args.out / "failure.json").read_text())
            self.assertEqual(
                failure,
                {
                    "status": "failed",
                    "reason": "OSError",
                    "completed": 0,
                    "phase": "preflight",
                    "group": 1,
                    "order": "AB",
                    "arm": "A",
                    "exit_code": None,
                },
            )
            self.assertFalse((args.out / "report.json").exists())
            with self.assertRaises(FileExistsError):
                study.run(args)
            args.out = args.copies / "bad"
            with self.assertRaises(Reject):
                study.paths(args)

    def test_internally_valid_but_different_gpu_work(self):
        for field in ("layouts", "submits", "max_bindings", "dispatches"):
            rows = batch()
            b = rows[1]
            before, after, _ = b["switch"]
            for g in (after, b["export"][0], b["export"][1], b["gpu"]):
                g[field] += 1
                if field == "dispatches":
                    g["pushes"] += 1
                if field == "layouts":
                    g["push_layouts"] += 1
                check_gpu(g, "B")
            b["switch"] = (before, after, delta(before, after, "B"))
            with self.subTest(field=field), self.assertRaisesRegex(Reject, "different work"):
                summarize(rows)

    def test_failure_slot_device_lost_timeout_and_mismatch(self):
        for fault in ("device lost", "host timeout", "cross-run pixel mismatch"):

            def fake_arm(_build, _file, _digest, _out, arm, _deadline, audit, fault=fault):
                audit.update(phase="switch", last_gpu=gpu(arm, 10))
                if arm == "B" and fault != "cross-run pixel mismatch":
                    audit.update(
                        exit_code=3 if fault == "device lost" else 1, timeout=fault == "host timeout"
                    )
                    raise EOFError("private token")
                audit.update(exit_code=0)
                return record(1, "AB", arm), arm, "fixed"

            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                args = SimpleNamespace(build=root / "build", copies=root / "copies", out=root / "out")
                args.build.mkdir()
                args.copies.mkdir()
                for i in GROUPS:
                    (args.copies / f"{i}.ARW").write_bytes(bytes([i]))
                with (
                    patch.object(study, "binary", return_value="fixed"),
                    patch.object(study, "identity", return_value={"host_sha256": "fixed"}),
                    patch.object(study, "preflight", return_value={}),
                    patch.object(study, "run_arm", side_effect=fake_arm),
                    self.assertRaises((EOFError, Reject)),
                ):
                    study.run(args)
                failure = json.loads((args.out / "failure.json").read_text())
                self.assertEqual(failure["reason"], fault)
                self.assertEqual(failure["completed"], 1)
                self.assertEqual(failure["arm"], "B")
                self.assertEqual(failure["last_gpu"]["arm"], "B")
                self.assertFalse((args.out / "report.json").exists())

    def test_retry_driver_lock_and_clear_private_files_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp).resolve()
            remove = study.shutil.rmtree
            with (
                patch.object(study, "sleep"),
                patch.object(study.shutil, "rmtree", side_effect=[PermissionError(), None]) as retry,
                self.assertRaises(Reject),
                study.scratch(parent) as folder,
            ):
                for name in ("frame.arw", "frame.tif", "host.log"):
                    (folder / name).touch()
                raise Reject("aborted")
            self.assertEqual(retry.call_count, 2)
            self.assertFalse(list(folder.iterdir()))
            remove(folder)

    def test_unbalanced_duration_and_opposite_orders(self):
        rows = batch()
        for row in rows:
            scale = 10 if row["group"] > 4 else 1
            pct = 0 if row["arm"] != "B" else -10 if scale == 1 else 10
            row["metrics"]["switch"] = (100 + pct) * scale
            pct = 0 if row["arm"] != "B" else -5 if row["order"] == "AB" else 5
            row["metrics"]["render"] = 100 + pct
        result = summarize(rows)
        self.assertEqual(result["switch"]["pct"], 0)
        self.assertEqual(result["switch"]["ms"], 45)
        self.assertEqual(result["render"]["pct"], 0)
        self.assertEqual(result["render"]["orders_pct"]["BA"]["p50"], 5)


if __name__ == "__main__":
    unittest.main()
