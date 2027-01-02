"""Separate software Vulkan batch. No hardware results or performance claims."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import re
import subprocess as sp
import time

from capture import ACTIVE, clear_of_known_jobs, digest, dump, owns_gate, require, run_series
from memory_guard import available_mib
from resource_watch import cpu_times


def identify(text):
    def values(field):
        return re.findall(r"(?m)^\s*" + field + r"[ \t]*=[ \t]*(.+)$", text)
    require(values("deviceType") == ["PHYSICAL_DEVICE_TYPE_CPU"], "single CPU device required")
    names = values("deviceName")
    require(len(names) == 1 and names[0].startswith(("SwiftShader Device", "llvmpipe")), "software driver")
    versions = values("apiVersion")
    require(len(versions) == 1 and tuple(map(int, versions[0].split(".")[:2])) >= (1, 2), "API")
    require(any("COMPUTE" in x for x in values("queueFlags")), "compute")
    for flag in ("timelineSemaphore", "scalarBlockLayout"):
        require(set(values(flag)) == {"true"}, flag)
    return names[0], versions[0]


def binding(icd):
    dll = (icd.parent/json.loads(icd.read_bytes())["ICD"]["library_path"]).resolve(strict=True)
    loader = Path(os.environ["SystemRoot"])/"System32/vulkan-1.dll"
    return {p.name: digest(p) for p in (icd, dll, loader)}


def launch(build, root, key, nonce, env):
    kind, role = key.split("-")
    cmd = [build/f"r13_{kind}.exe", build/"engine/resources", role, nonce, root/key]
    require(clear_of_known_jobs() and owns_gate(ACTIVE), "occupied")
    with (root/f"{key}.jsonl").open("x", encoding="ascii") as out:
        previous = time.monotonic()
        start = previous
        baseline = cpu_times()

        def tick(stage, **fields):
            nonlocal previous
            time.sleep(.15)
            now = time.monotonic()
            gap, previous = now-previous, now
            physical, commit = available_mib()
            power = ctypes.create_string_buffer(12)
            ac = bool(ctypes.windll.kernel32.GetSystemPowerStatus(power)) and power.raw[0] == 1
            t = cpu_times()
            row = dict(stage=stage, elapsed=now-start, gap=gap, physical=physical, commit=commit,
                       ac=ac, cpu_times=t, **fields)
            print(dump(row), file=out, flush=True)
            require(ac and 0 < gap <= 1 and min(physical, commit) > (16384 if stage == "idle" else 6144),
                    "host resource breach")
            return t

        points, duration = (120, 30) if role == "RGB" else (0, 0)
        count = 0
        while time.monotonic()-start < duration or count < points:
            tick("idle")
            count += 1
        arm = time.monotonic()
        for _ in range(20):
            tick("idle")
        while time.monotonic()-arm < 5:
            tick("idle")
        for _ in range(5):
            end = tick("idle")
        free, total = (x-y for x, y in zip(end, baseline, strict=True))
        require(0 < free <= total and free/total > .60 and owns_gate(ACTIVE), "CPU admission")
        before = time.monotonic()
        with sp.Popen(cmd, cwd=root, env=env, stdin=sp.DEVNULL) as child:
            try:
                while True:
                    code = child.poll()
                    tick("source", exit=code)
                    require(time.monotonic()-before < 119, "timeout")
                    if code is not None:
                        require(code == 0, "device failure")
                        break
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)
            for _ in range(2):
                require(child.poll() == 0 and owns_gate(ACTIVE), "child still active")
                tick("drain", exit=0)
        print(dump(dict(complete=True, idle_cpu=1-free/total)), file=out)


def capture_cpu(build, root, icd):
    require(owns_gate(ACTIVE) and clear_of_known_jobs(), "gate")
    root.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("VK_", "SPK_", "SPEKTRAFILM_"))}
    env.update(VK_DRIVER_FILES=str(icd), VK_ICD_FILENAMES=str(icd), VK_LOADER_LAYERS_DISABLE="~implicit~",
               SPEKTRAFILM_VULKAN_DEVICE="0", SPEKTRAFILM_VULKAN_API="1.2",
               SPEKTRAFILM_VULKAN_STRICT_LIMITS="1", SPEKTRAFILM_VULKAN_PIPELINE_CACHE="off")
    hashes = binding(icd)
    info = sp.check_output(["vulkaninfo"], cwd=root, env=env, text=True, timeout=20)
    name, version = identify(info)
    env["R13_CPU_DEVICE"] = name
    device = dict(backend="software", api=version, binding=hashes)

    def arm(key, nonce):
        require(binding(icd) == hashes, "ICD drift")
        launch(build, root, key, nonce, env)
        require(binding(icd) == hashes, "ICD drift")
    run_series(build, root, name, device, arm)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("batch", type=Path)
    parser.add_argument("icd", type=Path, help="installed, trusted software driver manifest")
    args = parser.parse_args()
    capture_cpu(args.build.resolve(strict=True), args.batch.resolve(), args.icd.resolve(strict=True))
