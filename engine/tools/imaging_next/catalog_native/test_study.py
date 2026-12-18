"""Counterexamples for pairing and filesystem isolation. Never touch a real catalogue."""
import os
import copy
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import study


def records():
    for case, batch, order, variant in study.schedule():
        values = {k: [100] * (3 if k in study.STEADY | {"insert", "update", "flip"} else 1) for k in study.REQUIRED}
        if variant == "B":
            values["walk"] = [30, 90, 1000] if order == "AB" else [80, 89, 101]
            values["flip"] = [106 if order == "BA" else 98] * 3
        values["wal_flip_bytes"] = [4152]
        n, pct, cluster, size = study.SHAPES[case]
        picks = n * pct // 100
        truth = dict(rows_initial=n, picks_initial=picks, pick_pages_initial=(picks+499)//500,
                     snapshot_pages_initial=n//1000, rows_final=n+3*size)
        plans = {key: ["SCAN entries"] for key in ("first", "deep", "control")}
        usage = {key + "_uses_entries_flag_path": False for key in plans}
        pool = dict(pool_cache_empty_after_error=True, pool_cache_reopened_after_retry=True)
        diag = dict(case=case, arm=variant, seed=65080, schema_version="3", sqlite_version="3.55.0",
                    fixture=dict(rows=n, pick_percent=pct, clustered=cluster, write_batch=size),
                    index_present_final=variant == "B", integrity_check="ok", foreign_key_faults=0,
                    journal_mode="wal", warmed=["first", "deep", "walk", "snapshot", "control"],
                    lock=pool, rollback=pool, plans_index_usage=usage,
                    wal_flip=dict(full_checkpoint={"log_frames": 1}, truth_preserved=True,
                                  truncate_before={"wal_bytes_after": 0}, frames_from_wal_bytes=1,
                                  wal_bytes=4152, page_size=4096))
        cost = dict(stmt="CREATE INDEX entries_flag_path ON entries(flag,path)", ms=2, wal_bytes=4152,
                    db_bytes_before=4096, db_bytes_after=8192, space_bytes=4096)
        yield [case, batch, order, variant,
               dict(metrics=values, truth=truth, plans=plans, diagnostics=diag, case=case, arm=variant,
                    index_build=cost if variant == "B" else None)]


class Pairing(unittest.TestCase):
    def test_strata(self):
        report = study.summarize(records())
        walk = report["primary.walk"]
        self.assertTrue(walk["signal"])
        self.assertEqual(walk["all"]["delta"], -10.5)
        self.assertEqual(walk["all"]["pct95"], -10)
        self.assertEqual(walk["all"]["b95"], 1000)
        self.assertTrue(report["small.flip"]["risk"])
        self.assertEqual(study.p95(list(range(1, 39))), 37)

    def test_archive_tamper(self):
        import json
        data = json.loads((study.HERE / "pairs.json").read_text(encoding="utf8"))
        study.replay(data)
        data["samples"][0][4]["walk"][1] += 1
        with self.assertRaisesRegex(ValueError, "archive digest"):
            study.replay(data)

    def test_reject(self):
        original = list(records())
        for change in (
            lambda r: r.pop(),
            lambda r: r.reverse(),
            lambda r: r[1][-1]["metrics"].pop("flip"),
            lambda r: r[1][-1]["metrics"]["first"].append(3),
            lambda r: r[1][-1]["metrics"]["walk"].__setitem__(1, float("nan")),
            lambda r: r[1][-1]["truth"].update(count=19),
            lambda r: r[1][-1].update(case="wrong"),
            lambda r: r[1][-1].update(arm="A"),
            lambda r: r[1][-1].update(index_build=None),
            lambda r: r[1][-1]["plans"].update(deep=[]),
            lambda r: r[1][-1]["diagnostics"].update(index_present_final=False),
            lambda r: r[1][-1]["diagnostics"].update(warmed=["first"]),
            lambda r: r[1][-1]["metrics"].update(wal_flip_bytes=[7]),
        ):
            rows = copy.deepcopy(original)
            change(rows)
            with self.assertRaises(ValueError):
                study.summarize(rows)


class Isolation(unittest.TestCase):
    def test_refuse_old_and_redirected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            binary = Path(shutil.copy2(study.executable("debug"), root))
            scratch = root / "catalog-synthetic"
            def refuse(*args):
                proc = subprocess.run([binary, *args], capture_output=True, timeout=15)
                self.assertNotEqual(proc.returncode, 0)
                self.assertFalse(proc.stdout)

            refuse("smoke", "A", "../escape.sqlite")
            refuse("../escape", "A")
            self.assertFalse(scratch.exists())
            proc = subprocess.run([binary, "fixture", "A"], input=b'{"path":"../old.sqlite"}',
                                  capture_output=True, timeout=15)
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(list(scratch.iterdir()), [scratch / "new.sqlite"])
            refuse("smoke", "A")
            (scratch / "new.sqlite").unlink()
            sentinel = scratch / "new.sqlite"
            sentinel.write_bytes(b"never-open")
            refuse("smoke", "A")
            self.assertEqual(sentinel.read_bytes(), b"never-open")
            self.assertEqual(list(scratch.iterdir()), [sentinel])
            scratch.rename(root / "protected")
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(str(root / "protected"), str(scratch))
                self.assertTrue(scratch.is_junction())
            else:
                scratch.symlink_to(root / "protected", target_is_directory=True)
            try:
                refuse("smoke", "B")
                self.assertEqual((root / "protected/new.sqlite").read_bytes(), b"never-open")
            finally:
                if os.name == "nt":
                    scratch.rmdir()
                else:
                    scratch.unlink()


if __name__ == "__main__":
    unittest.main()
