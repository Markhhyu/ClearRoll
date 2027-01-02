"""G2. Quality-only physical Vulkan capture, one named NVIDIA device. Never a benchmark."""
import argparse
import os
from pathlib import Path
import re
import subprocess as sp

from capture import ACTIVE, clear_of_known_jobs, launch, owns_gate, require, run_series


def select(summary, gpu):
    devices = re.split(r"(?m)^GPU(\d+):\s*$", summary)
    matches = []
    for i in range(1, len(devices), 2):
        fields = dict(re.findall(r"(?m)^\s*(\w+)[ \t]*=[ \t]*(.+)$", devices[i+1]))
        if fields.get("deviceName") == gpu and fields.get("deviceType") == "PHYSICAL_DEVICE_TYPE_DISCRETE_GPU":
            require(tuple(map(int, fields["apiVersion"].split(".")[:2])) >= (1, 2), "Vulkan 1.2")
            matches.append(devices[i])
    require(len(matches) == 1, "no unique matching physical device")
    return matches[0]


def prepare():
    require(owns_gate(ACTIVE) and clear_of_known_jobs(), "gate or occupancy")
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("SPK_", "SPEKTRAFILM_", "VK_", "R13_CPU_DEVICE"))}
    env["VK_LOADER_LAYERS_DISABLE"] = "~implicit~"
    result = sp.check_output(["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"],
                             env=env, text=True, timeout=5).strip()
    require(len(result.splitlines()) == 1, "one NVIDIA adapter")
    name, driver = result.rsplit(", ", 1)
    inventory = sp.check_output(["vulkaninfo", "--summary"], text=True, env=env, timeout=20)
    index = select(inventory, name)
    # The original probe variable names the expected adapter (checked before any chart dispatch).
    env.update(R13_CPU_DEVICE=name, SPEKTRAFILM_VULKAN_DEVICE=index, SPEKTRAFILM_VULKAN_API="1.2",
               SPEKTRAFILM_VULKAN_STRICT_LIMITS="1", SPEKTRAFILM_VULKAN_PIPELINE_CACHE="off")
    return name, dict(backend="physical", profile="quality-only", index=index, driver=driver), env


def capture_gpu(build, root):
    name, device, env = prepare()
    root.mkdir()
    run_series(build, root, name, device,
               lambda key, nonce: launch(build, root, key, nonce, env, quality_only=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("batch", type=Path)
    args = parser.parse_args()
    capture_gpu(args.build.resolve(strict=True), args.batch.resolve())
