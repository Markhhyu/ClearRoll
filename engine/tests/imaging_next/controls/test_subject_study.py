"""Include both standalone synthetic control suites in the locked research matrix."""

import subprocess
import sys
from pathlib import Path

import pytest

GPU = Path(__file__).resolve().parents[4] / "scripts" / "subject-study" / "gpu"


@pytest.mark.parametrize(("script", "count"), [("test_gpu_snapshot.py", 7), ("test_readback.py", 8)])
def test_subject_tools(tmp_path, script, count):
    # Run as scripts, just as on a developer machine. Neither needs Git, an engine nor a GPU.
    run = subprocess.run(
        [sys.executable, "-B", "-W", "error::RuntimeWarning", str(GPU / script)],
        cwd=tmp_path,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    assert f"Ran {count} tests in " in run.stderr
    assert run.stderr.rstrip().endswith("OK")
