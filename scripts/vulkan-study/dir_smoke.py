"""Synthetic-only Vulkan validation in research CI."""

import subprocess
import sys
import tempfile
from pathlib import Path

from raw_pairs import check
from reopen_smoke import validate_diagnostics, validation_log


def run(build):
    with tempfile.TemporaryDirectory(dir=build) as folder:
        log = validation_log(Path(folder))
        child = subprocess.run(
            [build / "dir_smoke", build / "study/engine/resources/vulkan"],
            cwd=folder,
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        diagnostics = child.stdout + child.stderr
        if log.is_file():
            diagnostics += log.read_text("utf8", errors="replace")
        try:
            check(
                child.returncode == 0 and "771 FP32 values and guard matched" in child.stdout,
                "probe failed",
            )
            validate_diagnostics(diagnostics, True)
        except ValueError:
            print(diagnostics, file=sys.stderr)
            raise
        print("771 FP32 values and guard matched with synchronization validation")


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(strict=True))
