"""Arm the parent-death signal in a fresh interpreter before replacing it with the fixed host."""

from __future__ import annotations

import ctypes
import hashlib
import os
import signal
import sys
from pathlib import Path


def parent_guard(parent):
    # PR_SET_PDEATHSIG. Check after arming to close the fork/prctl race.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, int(signal.SIGKILL), 0, 0, 0) != 0 or os.getppid() != parent:
        raise RuntimeError("lost supervisor")


def start(parent, arm, sha):
    parent_guard(int(parent))
    scratch = Path.cwd()
    lab = scratch.parent
    if (
        arm not in ("base", "effective")
        or not scratch.name.startswith(arm + "-")
        or lab.name != "lab"
        or lab.parent.name != "white-host-v1"
        or os.getsid(0) != os.getppid()
    ):
        raise RuntimeError("unbound scratch directory")
    host = lab / arm / "clearroll-host"
    with host.open("rb") as stream:
        if host.resolve() != host or hashlib.file_digest(stream, "sha256").hexdigest() != sha:
            raise RuntimeError("unbound executable")
    os.execv(host, [str(host), "--resources", str(lab / "host/engine")])


if __name__ == "__main__":
    start(*sys.argv[1:])
