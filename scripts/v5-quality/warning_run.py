"""One synthetic Windows intervention under the original R-05 guard. No resumption."""
import argparse
import ctypes as c
from datetime import datetime, timezone
import os
from pathlib import Path
import secrets
import shutil
import sys
import tempfile
import threading
import time

from cell import Stop, check, digest
from cpu_run import identity
from cpu_trial import session
from cross_cell import PRODUCT, load, readings, save, signature
from cross_run import Study, device, guarded_process, idle_window, observe
from guarded import HERE, alone, attach_private_job, owns_gate
from recovery_study import margin
from resource_watch import Stop as GuardStop
from vram_meter import Accounts, ISNET, MIB, cuda, identify, process_key
from warning_review import HOLD, ORDER, TOL, arm, describe, exposure, intervention, owners


def pins(lab):
    files = identity(lab)
    for name in ("state/tools/meter.py", "decay/diagnostics/observe.py"):
        files[name] = digest(ISNET / name)
    return files


class Separate(Accounts):
    """Take our own live allocation out of the anonymous series, never out of card usage."""
    def collect(self):
        start, end, data = super().collect()
        check(process_key(-1) == self.owner["birth"] and os.getpid() == self.owner["pid"],
              "owner")
        check(os.getpid() in data["dedicated"], "owner_missing")
        self.value = data["dedicated"].pop(os.getpid())
        data["shared"].pop(os.getpid())
        return start, end, data


class Tracked(Study):
    def _record(self, stage, flags, **fields):
        if "vram_used_mib" in fields:
            a = self.scope.accounts
            fields.update(owner_mib=a.value, owner_binding=signature(
                [a.owner, a.luid, self.scope.row["pdh"], a.value]))
        return super()._record(stage, flags, **fields)


def worker(lab, i):
    out = lab / "batch"
    folder = out / str(i)
    m = load(out / "manifest.json")
    check(m["run"] == os.getenv("ORCA_EXPERIMENT_ACTIVE") and m["order"] == ORDER
          and os.getenv("RAW01_STAGE") == str(folder / "stage"), "worker")
    sys.path.insert(0, str(lab / "driver"))
    from host_smoke import Host

    class Traced(Host):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            identify(folder, self.p)

    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        session(lab, out, i, Path(tmp), Traced, ORDER[i])


def campaign(args, start):
    lab, out = args.lab, args.out
    gate = load(args.active)
    card = device()
    call, dev, luid = cuda(card)
    m = dict(batch=secrets.token_hex(12), run=gate["run"], acquired_utc=gate["started"],
             gate_pid=gate["pid"], start=start, device=card, luid=luid, order=ORDER,
             owner=dict(pid=os.getpid(), birth=process_key(-1)), amount=HOLD,
             product=PRODUCT, files=load(lab / "baseline.json"))
    save(out / "manifest.json", m)

    def intact():
        check(pins(lab) == m["files"] and load(out / "manifest.json") == m and device() == card
              and cuda(card)[2] == luid and alone(args.job, args.active), "integrity")

    intact()
    print("idle1", flush=True)
    previous, total = observe(args, m["batch"]+"_idle1", start, None)
    (out / (m["batch"]+"_idle1.jsonl")).rename(out / "idle1.jsonl")
    state, arms = {}, []

    def wait(name, after):
        print(name, flush=True)
        check(alone(args.job, args.active), "busy")
        folder = out / name
        folder.mkdir()
        tag = m["batch"]+"_"+name
        watch = Tracked(folder, tag, args.active, total, args.accounts)
        path = folder / "samples.jsonl"
        end, _ = idle_window(watch, path, tag, after, total)
        rows = readings(path)
        return end, rows, owners(rows, m)

    def cold(i, after):
        print(ORDER[i], flush=True)
        intact()
        check(time.monotonic() + 145 < start + 330, "reserve")
        folder = out / str(i)
        folder.mkdir()
        marker = folder / "stage"
        marker.write_text("startup", encoding="ascii")
        cmd = [sys.executable, "-B", str(Path(__file__).resolve()), "--lab", str(lab),
               "--worker", str(i)]
        guarded_process(args, folder, describe(m, i), total, cmd, marker, Tracked)
        end, stats = arm(lab, m, i, after, total, state)
        arms.append(stats)
        intact()
        return end

    args.accounts = Separate(luid)
    args.accounts.owner = m["owner"]
    ctx, ptr = c.c_void_p(), c.c_uint64()
    try:
        call("DevicePrimaryCtxRetain", c.byref(ctx), dev)
        call("CtxSetCurrent", ctx)
        call("CtxSynchronize")
        done = dict(primed=time.monotonic())
        time.sleep(2)
        previous, _, _ = wait("idle2", done["primed"])
        cold(0, previous)
        a = arms[0]
        exposure(a, [])
        check(margin(total, a["idle"] + max(0, a["tail"][-1]) + HOLD + TOL) > 0,
              "allocation_reserve")
        size = c.c_size_t(HOLD * MIB)
        call("MemAlloc_v2", c.byref(ptr), size)
        call("MemsetD8_v2", ptr, 73, size)
        call("CtxSynchronize")
        done["held"] = time.monotonic()
        time.sleep(2)
        previous, bridge, local = wait("held", done["held"])
        exposure(a, local)
        cold(1, previous)
        exposure(a, arms[1]["owner"])
        done["releasing"] = time.monotonic()
        call("MemFree_v2", ptr)
        ptr.value = 0
        call("CtxSynchronize")
        done["freed"] = time.monotonic()
        cold(2, done["freed"])
        intervention(arms, bridge, local)
    finally:
        args.accounts.close()
        if ptr.value:
            call("MemFree_v2", ptr)
        if ctx.value:
            call("CtxSetCurrent", None)
            call("DevicePrimaryCtxRelease_v2", dev)
    intact()
    save(out / "complete.json", dict(done, end=time.monotonic(), manifest=signature(m), clear=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lab", type=Path, required=True)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--prepare", action="store_true")
    choice.add_argument("--active", type=Path)
    choice.add_argument("--worker", type=int, choices=range(len(ORDER)))
    args = parser.parse_args()
    args.lab = args.lab.resolve(strict=True)
    args.out = args.lab / "batch"
    check(not args.lab.is_relative_to(HERE.parents[1]), "path")
    if args.worker is not None:
        return worker(args.lab, args.worker)
    if args.prepare:
        check(not args.out.exists(), "used")
        return save(args.lab / "baseline.json", pins(args.lab))
    check(owns_gate(args.active), "gate")
    acquired = datetime.fromisoformat(load(args.active)["started"])
    elapsed = (datetime.now(timezone.utc) - acquired).total_seconds()
    check(0 <= elapsed < 30 and shutil.disk_usage(args.lab).free > 8 * 1024**3, "start")
    start = time.monotonic() - elapsed
    args.out.mkdir()
    args.job = attach_private_job()
    timer = threading.Timer(330 - elapsed, lambda: os._exit(72))
    timer.start()
    try:
        campaign(args, start)
    finally:
        timer.cancel()
        timer.join()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("STOP", str(exc) if isinstance(exc, (Stop, GuardStop)) else type(exc).__name__)
        sys.exit(2)
