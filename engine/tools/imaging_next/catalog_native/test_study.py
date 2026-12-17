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
        values = {k: [100] * (3 if k in study.STEADY else 1) for k in study.REQUIRED}
        if variant == "B":
            values["walk"] = [30, 90, 1000] if order == "AB" else [80, 89, 101]
            values["flip"] = [106 if order == "BA" else 98]
        yield [case, batch, order, variant,
               dict(metrics=values, truth={"count": 20}, plans=["test"], diagnostics=["test"])]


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

    def test_reject(self):
        original = list(records())
        for change in (
            lambda r: r.pop(),
            lambda r: r.reverse(),
            lambda r: r[1][-1]["metrics"].pop("flip"),
            lambda r: r[1][-1]["metrics"]["first"].append(3),
            lambda r: r[1][-1]["metrics"]["walk"].__setitem__(1, float("nan")),
            lambda r: r[1][-1]["truth"].update(count=19),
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
            scratch.mkdir()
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
