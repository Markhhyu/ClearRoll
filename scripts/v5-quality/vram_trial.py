"""Single private-job worker for the R-05 memory study. No file delivery or transform override."""
import ctypes as c
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace

from cell import Stop, check, isolated, stage
from cross_cell import describe, load, run, save, signature
from vram_meter import MIB, cuda, process_key

ORDER = "CABBA"
ALLOC_MIB = 256
DURATION = 2.5


def identify(here, proc):
    target = dict(pid=proc.pid, birth=process_key(proc._handle), ready=time.monotonic())
    save(here / "target.tmp", target)
    (here / "target.tmp").rename(here / "target.json")
    return target


def blank(here, tmp):
    # Same interpreter and child lifetime in A and the calibration. No host, image or GPU API.
    return subprocess.Popen([sys.executable, "-B", "-c", f"import time; time.sleep({DURATION})"],
                            env=isolated(tmp), stdin=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW)


def control(here, tmp, manifest):
    call, dev, luid = cuda(manifest["device"])
    check(luid == manifest["luid"], "control_card")
    ctx, ptr = c.c_void_p(), c.c_uint64()
    call("DevicePrimaryCtxRetain", c.byref(ctx), dev)
    call("CtxSetCurrent", ctx)
    call("CtxSynchronize")
    stamps = dict(primed=time.monotonic())
    time.sleep(2)
    proc = blank(here, tmp)
    target = identify(here, proc)
    # Control's blank child exits during the hold. The group itself is still running.
    time.sleep(.45)
    stamps["before"] = time.monotonic()
    size = c.c_size_t(ALLOC_MIB * MIB)
    call("MemAlloc_v2", c.byref(ptr), size)
    call("MemsetD8_v2", ptr, 73, size)
    call("CtxSynchronize")
    stamps["held"] = time.monotonic()
    check(proc.wait(timeout=8) == 0, "blank_exit")
    ended = time.monotonic()
    time.sleep(5.9)
    stamps["releasing"] = time.monotonic()
    call("MemFree_v2", ptr)
    call("CtxSynchronize")
    stamps["freed"] = time.monotonic()
    time.sleep(2)
    stamps["unbinding"] = time.monotonic()
    call("CtxSetCurrent", None)
    call("DevicePrimaryCtxRelease_v2", dev)
    return target, ended, stamps


def preview(lab, out, here, tmp, manifest, source):
    sys.path.insert(0, str(lab / "engine/tests"))
    from host_smoke import Host

    class Traced(Host):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.target = identify(here, self.p)

        def call(self, method, params=None, payload=b""):
            if method == "close":
                # Hold the live session to match the blank, never wait after shutdown.
                time.sleep(max(0, self.target["ready"] + DURATION - time.monotonic()))
            return super().call(method, params, payload)

    cfg = SimpleNamespace(host=lab / "bin/clearroll-host.exe", source=source,
                          out=out, resources=lab / "resources")
    result = run(cfg, manifest, describe(manifest, 0), {}, tmp, Traced)
    save(here / "result.json", result)
    return load(here / "target.json"), result["started"] + result["seconds"], None


def trial():
    out = Path(sys.argv[1]).resolve(strict=True)
    lab = out.parents[1]
    m = load(out / "manifest.json")
    here = out / describe(m, 0)["tag"]
    check(os.environ.get("ORCA_EXPERIMENT_ACTIVE") == m["run"]
          and os.environ.get("RAW01_STAGE") == str(here / "stage")
          and m["arm"] == ORDER[m["index"]], "identity")
    started = time.monotonic()
    with TemporaryDirectory(dir=here) as directory:
        tmp = Path(directory)
        if m["arm"] == "C":
            target, ended, stamps = control(here, tmp, m)
        elif m["arm"] == "A":
            proc = blank(here, tmp)
            target = identify(here, proc)
            check(proc.wait(timeout=8) == 0, "blank_exit")
            ended, stamps = time.monotonic(), None
        else:
            target, ended, stamps = preview(lab, out, here, tmp, m, Path(sys.argv[2]))
    stage("drain")
    save(here / "trial.json", dict(identity=signature(m), target=target, ended=ended,
                                  started=started, worker=os.getpid(), control=stamps))


if __name__ == "__main__":
    try:
        trial()
    except Exception as exc:
        print("STOP", str(exc) if isinstance(exc, Stop) else type(exc).__name__)
        sys.exit(2)
