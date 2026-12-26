"""Include both standalone synthetic control suites in the locked research matrix."""

import subprocess
import sys
from pathlib import Path

import pytest

REPLAY = (
    Path(__file__).resolve().parents[4] / "scripts" / "inference-study" / "isnet" / "fallback" / "m_replay"
)


@pytest.mark.parametrize(
    ("script", "count"), [("test_snapshot.py", 6), ("test_cases.py", 13), ("test_wire.py", 2)]
)
def test_inference_tools(tmp_path, script, count):
    # Run as scripts, just as on a developer machine. Neither needs Git, an engine nor a GPU.
    run = subprocess.run(
        [sys.executable, "-B", "-W", "error::RuntimeWarning", str(REPLAY / script)],
        cwd=tmp_path,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    assert f"Ran {count} tests in " in run.stderr
    assert run.stderr.rstrip().endswith("OK")
