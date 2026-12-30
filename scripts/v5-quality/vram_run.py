"""One bounded attribution batch. The shared Windows measure gate must be the parent."""
import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import threading
import time

from cell import Stop, check, digest
from cross_cell import PRODUCT, describe, load, save, signature
from cross_run import Guard, GuardStop, device, observe
from guarded import BUDGET_MIB, HERE, TOOLS, alone, attach_private_job, owns_gate
from resource_watch import sample_gpu
from vram_meter import Accounts, ISNET, Scope, cuda, process_key
from vram_trial import ORDER
from vram_review import verify


def inputs(lab, source, prior):
    """Bind the runtime and preview anchor to the stopped X2 observation, never reuse a frame."""
    x = load(prior / "manifest.json")
    check(x["product"] == PRODUCT and not (prior / "complete.json").exists(), "prior")
    items = dict(plain=lab / "bin/clearroll-host.exe", cache=lab / "CMakeCache.txt",
                 host_smoke=lab / "engine/tests/host_smoke.py", source=source)
    files = {k: digest(p) for k, p in items.items()}
    assets = lab / "resources"
    files.update({"assets/" + p.relative_to(assets).as_posix(): digest(p)
                  for p in assets.rglob("*") if p.is_file()})
    check(len(files) == 342 and all(x["files"][k] == v for k, v in files.items()), "pins")
    for key, folder in (("capture", HERE), ("watch", TOOLS / "raw01_monitor"),
                        ("probe", TOOLS / "raw01d_probe")):
        files.update({key + "/" + p.name: digest(p) for p in folder.glob("*.py")})
    for name in ("state/tools/meter.py", "decay/diagnostics/observe.py"):
        files[name] = digest(ISNET / name)
    folder = prior / describe(x, 0)["tag"]
    prior_view = load(folder / "result.json")
    frames = prior_view["frames"]
    check(len(frames) == 2 and all(digest(folder / f"{i}.rgb") == f["pixels"] == frames[0]["pixels"]
                                   for i, f in enumerate(frames, 1)), "old_anchor")
    return dict(files=files, anchor=frames[0]["pixels"], recipe=frames[0]["recipe"],
                math=prior_view["math"],
                device=x["device"], product=PRODUCT)


class Study(Guard):
    def __init__(self, folder, tag, active, total, accounts):
        super().__init__(folder / "samples.jsonl", tag, active, total)
        self.scope = Scope(accounts, folder)
        self.read = lambda: self.scope.read(sample_gpu)

    def _record(self, stage, flags, **fields):
        if "vram_used_mib" in fields:
            fields["accounts"] = self.scope.row
        return super()._record(stage, flags, **fields)


def one(a, top, accounts, index, capacity, previous):
    m = dict(batch=top["batch"] + str(index), identity=signature(top), index=index, arm=ORDER[index],
             device=top["device"], luid=top["luid"], run=top["run"], product=PRODUCT)
    out = a.out / str(index)
    out.mkdir()
    save(out / "manifest.json", m)
    tag = describe(m, 0)["tag"]
    here = out / tag
    here.mkdir()
    mark = here / "stage"
    mark.write_text("startup", encoding="ascii")
    scans = []

    def empty():
        ready = alone(a.job, a.active)
        scans.append([time.monotonic(), ready])
        return ready

    command = [sys.executable, "-B", str(HERE / "vram_trial.py"), str(out)]
    if m["arm"] == "B":
        command.append(str(a.source))
    time.sleep(3)
    check(empty(), "other_work")
    with Study(here, tag, a.active, capacity, accounts) as w, (here / "worker.log").open("xb") as log:
        rows = w.admit(BUDGET_MIB, exclusive=owns_gate(a.active), clear=True)
        deadline = rows[-1]["ts_mono_s"] + 119
        p = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                             env=dict(os.environ, RAW01_STAGE=str(mark)),
                             creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            w.scope.worker = dict(pid=p.pid, birth=process_key(p._handle))
            save(here / "worker.json", w.scope.worker)
            w.follow(p, lambda: mark.read_text(encoding="ascii"), deadline - w.clock())
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=2)
        try:
            w.drain(empty)
            check(w.tick("drain")["vram_used_mib"] <= w.idle_peak + 128, "residual")
            w.finish(empty)
        finally:
            save(here / "scans.json", scans)
    return verify(out, top, index, previous, capacity)


def campaign(a, start):
    owner = load(a.active)
    a.job = attach_private_job()
    check(alone(a.job, a.active) and shutil.disk_usage(a.lab).free > 8 * 1024**3, "occupancy_or_space")
    a.out.mkdir()
    frozen = inputs(a.lab, a.source, a.prior)
    check(device() == frozen["device"], "device")
    _, _, luid = cuda(frozen["device"])
    accounts = Accounts(luid)
    try:
        top = dict(**frozen, batch=secrets.token_hex(10), order=ORDER, start=start, luid=luid,
                   acquired_utc=owner["started"], run=owner["run"], gate_pid=owner["pid"])
        save(a.out / "manifest.json", top)
        previous, capacity = start, None
        for n in (1, 2):
            previous, capacity = observe(a, f"{top['batch']}_idle{n}", previous, capacity)
        results = []
        for i, arm in enumerate(ORDER):
            check(inputs(a.lab, a.source, a.prior) == frozen and device() == top["device"], "before")
            check(time.monotonic() + 150 < start + 560, "reserve")
            print("begin", i, arm, flush=True)
            previous, stats = one(a, top, accounts, i, capacity, previous)
            check(inputs(a.lab, a.source, a.prior) == frozen and device() == top["device"], "after")
            results.append(stats)
            print("verified", i, arm, flush=True)
        check(alone(a.job, a.active), "end")
        save(a.out / "end.json", dict(end=time.monotonic(), identity=signature(top), results=results))
    finally:
        accounts.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("active", "lab", "source", "prior"):
        parser.add_argument("--" + name, type=Path, required=True)
    a = parser.parse_args()
    for key, path in vars(a).items():
        setattr(a, key, path.resolve(strict=True))
    a.out = a.lab / "batch"
    check(owns_gate(a.active) and not a.out.exists() and a.source.suffix.lower() == ".arw"
          and not any(a.lab.is_relative_to(p) for p in (HERE.parents[1], a.source.parent, a.prior)),
          "gate_or_paths")
    elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(load(a.active)["started"])).total_seconds()
    check(0 <= elapsed < 20, "start")
    start = time.monotonic() - elapsed
    timer = threading.Timer(560 - elapsed, lambda: os._exit(72))
    timer.start()
    try:
        campaign(a, start)
    finally:
        timer.cancel()
        timer.join()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("STOP", str(exc) if isinstance(exc, (Stop, GuardStop)) else type(exc).__name__)
        sys.exit(2)
