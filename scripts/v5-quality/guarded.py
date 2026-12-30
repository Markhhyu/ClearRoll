"""Run one six-cell Windows half-size check under the shared measurement lock."""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parents[1] / "engine/tests/imaging_next"
sys.path[:0] = [str(TOOLS / "raw01_monitor"), str(TOOLS / "raw01d_probe")]
from guard import attach_private_job, clear_of_known_jobs
from memory_guard import with_memory
from quality_watch import QualityWatch
from resource_watch import owns_gate, Stop

# Distinct workload. This cap does not admit any native-resolution run.
BUDGET_MIB = 3100
CELLS = [(pv, style) for pv in (1, 2) for style in ("none", "2383", "2393")]


class Monitor(with_memory(QualityWatch)):
    idle_cpu_limit = 40


def alone(job, active):
    """The guard must be the only remaining process in its private Windows job."""
    if not owns_gate(active) or not clear_of_known_jobs():
        return False
    accounting = ctypes.create_string_buffer(48)
    if not ctypes.windll.kernel32.QueryInformationJobObject(job, 1, accounting, 48, None):
        raise OSError("private_job")
    return ctypes.c_uint32.from_buffer(accounting, 40).value == 1


def one(args, pv, style):
    folder = args.out / f"pv{pv}-{style}"
    folder.mkdir()
    marker = folder / "stage"
    marker.write_text("startup", encoding="ascii")
    command = [sys.executable, "-B", str(HERE / "cell.py"), "--pv", str(pv), "--style", style,
               "--out", str(folder / "data")]
    for key in ("product", "host", "resources", "source"):
        command.extend(("--" + key, str(getattr(args, key))))
    empty = lambda: owns_gate(args.active) and clear_of_known_jobs()
    time.sleep(3)
    clear = clear_of_known_jobs()
    with (folder / "worker.log").open("xb") as log, Monitor(folder / "samples.jsonl", "host") as watch:
        watch.admit(BUDGET_MIB, exclusive=owns_gate(args.active), clear=clear)
        proc = subprocess.Popen(command, stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                                env=dict(os.environ, RAW01_STAGE=str(marker)),
                                creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            watch.follow(proc, lambda: marker.read_text(encoding="ascii"), 119)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=2)
        watch.drain(empty)
        watch.finish(empty)
    rows = [json.loads(x) for x in (folder / "samples.jsonl").read_text(encoding="ascii").splitlines()]
    result = json.loads((folder / "data/result.json").read_text(encoding="ascii"))
    if not rows[-1]["complete"] or not result["complete"] or result["pv"] != pv or result["style"] != style:
        raise Stop("result")
    print(pv, style, "complete", len(rows), max(r["vram_used_mib"] for r in rows), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("active", "product", "host", "resources", "source", "out"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    if not owns_gate(args.active):
        raise Stop("ownership")
    for k, p in vars(args).items():
        setattr(args, k, p.resolve(strict=k != "out"))
    if any(args.out.is_relative_to(p) for p in (
            HERE.parents[1], args.product, args.host.parent, args.resources, args.source.parent)):
        raise Stop("output_location")
    args.out.mkdir()
    attach_private_job()

    def identity():
        def checksum(p):
            with p.open("rb") as stream:
                return hashlib.file_digest(stream, "sha256").digest()

        return tuple(map(checksum, (args.source, args.host, args.resources / "io/sRGB.icc",
                                    HERE / "cell.py", TOOLS / "raw01d_probe/recipe.py",
                                    args.product / "engine/tests/host_smoke.py")))

    initial = identity()
    for pv, style in CELLS:
        one(args, pv, style)
        if identity() != initial:
            raise Stop("identity")
    print("complete 6/6")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("stopped", str(exc) if isinstance(exc, Stop) else type(exc).__name__)
        sys.exit(1)
