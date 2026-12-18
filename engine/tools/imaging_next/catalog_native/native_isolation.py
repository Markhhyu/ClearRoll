"""Require the built native binary. Run explicitly after cargo build on both CI platforms."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import study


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
            refuse("path-smoke", "AB", "../escape.sqlite")
            refuse("path-primary", "BA")  # release only
            refuse("path-fixture", "AB")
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
            refuse("path-fixture", "B")
            refuse("path-smoke", "BA")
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
                refuse("path-smoke", "AB")
                self.assertEqual((root / "protected/new.sqlite").read_bytes(), b"never-open")
            finally:
                if os.name == "nt":
                    scratch.rmdir()
                else:
                    scratch.unlink()


if __name__ == "__main__":
    unittest.main()
