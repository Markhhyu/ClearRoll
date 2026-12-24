"""Run one synchronous diagnostics driver as a direct measure-gate child on Windows."""

import argparse
import ctypes
import os
import subprocess
import sys
from pathlib import Path

from resource_watch import Watch, owns_gate


def attach_private_job():
    """Closing the last handle on monitor exit also terminates descendants."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(k.CreateJobObjectW(None, None))
    if not handle or ctypes.sizeof(ctypes.c_void_p) != 8:
        raise OSError("requires a private Windows x64 job")
    limits = ctypes.create_string_buffer(144)  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION on x64
    ctypes.c_uint32.from_buffer(limits, 16).value = 0x2000  # KILL_ON_JOB_CLOSE
    if not k.SetInformationJobObject(handle, 9, limits, len(limits)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not k.AssignProcessToJobObject(handle, ctypes.c_void_p(-1)):
        raise ctypes.WinError(ctypes.get_last_error())
    # Intentionally keep this non-inheritable handle until process exit.
    return handle


def clear_of_known_jobs():
    tasks = subprocess.check_output(["tasklist", "/fo", "csv"], timeout=8).lower()
    return not any(name in tasks for name in (
        b'clearroll.exe', b'clearroll-host', b'cargo.exe', b'ninja.exe', b'ctest.exe', b'blender.exe'
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--active", type=Path, required=True)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--budget", type=int, required=True, help="additional MiB above idle")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if len(args.command) < 2 or args.command[0] != "--":
        parser.error("expected -- driver [args...]")
    folder = args.directory.resolve()
    folder.mkdir()
    stage = folder / "stage"
    stage.write_text("startup", encoding="ascii")
    with (folder / "driver.log").open("xb") as log:
        attach_private_job()
        exclusive = owns_gate(args.active)
        clear = clear_of_known_jobs()
        with Watch(folder / "samples.jsonl", "host") as watch:
            watch.admit(args.budget, exclusive=exclusive, clear=clear)
            child = subprocess.Popen(
                args.command[1:], env=dict(os.environ, RAW01_STAGE=str(stage)),
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW
            )
            try:
                watch.follow(child, lambda: stage.read_text(encoding="ascii"), 119)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=1)
            watch.finish()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001 - never echo private log or driver paths
        print("Batch stopped", type(exc).__name__, file=sys.stderr)
        sys.exit(1)
