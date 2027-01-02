"""Windows x64. Direct measure-gate child. No external images or interactive paths."""
import argparse
import os
from pathlib import Path
import secrets
import subprocess as sp
import sys
import time

import numpy as np

from replay import HERE, TEST, ORDER, assess, chart, digest, dump, finish, holdout, require

sys.path[:0] = [str(TEST/"raw01_monitor"), str(TEST/"raw01d_probe"), str(HERE.parent/"r46")]
from cpu_sensor import sensor  # noqa: E402
from guard import clear_of_known_jobs  # noqa: E402
from memory_guard import with_memory  # noqa: E402
from quality_watch import QualityWatch  # noqa: E402
from resource_watch import owns_gate  # noqa: E402

ACTIVE = Path.home()/".agents/orca-experiments/active.json"
BUDGET = 1024


class Monitor(with_memory(QualityWatch)):
    idle_cpu_limit = 40


def materials(build):
    engine = build/"engine"
    spv = sorted((engine/"resources/vulkan").glob("*.spv"))
    require(any(p.stem == "spk_bayer_rcd_rgb_strip" for p in spv), "shaders")
    paths = [build/f"r13_{t}.exe" for t in ("atlas", "control")]
    paths += [build/"CMakeCache.txt", build/"compile_commands.json", *spv]
    paths += [engine/("lib"+n+".a") for n in ("spektralab_core", "spektralab_engine", "spk_volk")]
    paths += [HERE/"CMakeLists.txt", *sorted(HERE.glob("*.py"))]
    paths += [TEST/"controls/chroma"/f for f in ("chroma_device.cpp", "chroma_readback.py", "chroma_witness.py")]
    for line in (build/"CMakeCache.txt").read_text().splitlines():
        if line.startswith(("SPEKTRALAB_GLSLANG:FILEPATH=", "CMAKE_CXX_COMPILER:FILEPATH=")):
            paths.append(Path(line.split("=", 1)[1]))
    return {p.name: digest(p) for p in paths}


def idle(monitor, seconds, count, span):
    points = []
    start = time.monotonic()
    while len(points) < count or time.monotonic()-start < seconds:
        time.sleep(.1)
        points.append(monitor.tick("idle", budget_mib=BUDGET)["vram_used_mib"])
        if span is not None and max(points) - min(points) > span:
            monitor._record("idle", ["idle_variation"])


def launch(build, root, key, nonce, env, *, quality_only=False):
    kind, role = key.split("-")
    cmd = [build/f"r13_{kind}.exe", build/"engine/resources", role, nonce, root/key]
    require(owns_gate(ACTIVE) and clear_of_known_jobs(), "occupied")
    # Legacy batches retain their frozen idle thresholds. G2 is never used for timings.
    watch = with_memory(QualityWatch) if quality_only else Monitor
    with sensor() as read, watch(root/f"{key}.jsonl", "host", read=read) as monitor:
        if role == "RGB":
            idle(monitor, 30, 120, None if quality_only else 96)
        idle(monitor, 5, 20, None if quality_only else 64)
        monitor.admit(BUDGET, exclusive=owns_gate(ACTIVE), clear=clear_of_known_jobs())
        with sp.Popen(cmd, env=env, cwd=root, stdin=sp.DEVNULL) as child:
            try:
                monitor.follow(child, lambda: "source", 119)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)

            def empty():
                return child.poll() == 0 and owns_gate(ACTIVE)

            monitor.drain(empty)
            monitor.finish(empty)


def capture(build, root):
    require(owns_gate(ACTIVE) and clear_of_known_jobs(), "gate")
    root.mkdir()
    gpu = sp.check_output(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"], timeout=5,
                          text=True).strip()
    require(gpu and len(gpu.splitlines()) == 1, "single GPU")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SPK_", "SPEKTRAFILM_"))}
    env["SPEKTRAFILM_VULKAN_PIPELINE_CACHE"] = "off"
    run_series(build, root, gpu, {"backend": "physical"}, lambda key, nonce: launch(build, root, key, nonce, env))


def run_series(build, root, gpu, device, run_arm):
    chart.atlas(holdout.scenes().astype("<f4")).tofile(root/"atlas.f32")
    plan = dict(gpu=gpu, device=device, arms={key: secrets.token_hex(16) for key in ORDER},
                inputs=materials(build), atlas=digest(root/"atlas.f32"),
                python=sys.version, numpy=np.__version__,
                source=sp.check_output(["git", "rev-parse", "HEAD"], cwd=HERE, text=True).strip())
    (root/"plan.json").write_bytes(dump(plan).encode())
    report = dict(control=[], atlas={})
    for key, nonce in plan["arms"].items():
        print("starting", key, flush=True)
        run_arm(key, nonce)
        assess(root, plan, key, report, True)
    finish(report)
    require(plan["inputs"] == materials(build) and owns_gate(ACTIVE) and clear_of_known_jobs(), "drift")
    (root/"report.json").write_bytes(dump(report).encode())
    receipt = {name: digest(root/name) for name in
               ("report.json", "plan.json", *(f"{key}.jsonl" for key in ORDER))}
    (root/"complete.json").write_bytes(dump(receipt).encode())
    print("complete", report["old"]["counts"], report["advance"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("batch", type=Path)
    args = parser.parse_args()
    capture(args.build.resolve(strict=True), args.batch.resolve())
