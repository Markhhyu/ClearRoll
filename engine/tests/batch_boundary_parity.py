#!/usr/bin/env python3
"""Batch-boundary parity for the Vulkan backend.

A submission is the unit the Windows TDR watchdog measures, so the engine
learns how large a batch this adapter can finish and splits its dispatches to
fit. That split must never change a pixel: the same frame has to come out
byte-identical whether it was submitted as a handful of large batches or as
dozens of small ones.

The render fixture already renders twice and demands bit-exact repeatability.
This driver runs it four times and requires one identical output hash from the
three full-size runs:

  fast card      no overrides: the adapter-wins tier decides the start, which
                 is today's 96 M batches on a modern discrete GPU;
  pinned 250k    a submit per dispatch, the bottom of the batching range;
  adaptive 1ms   a 1 ms target squeezes the budget to its floor mid-frame;
  growth 256x256 a small frame whose submits are always quick must grow the
                 budget back to 96 M, which is what keeps fast adapters on
                 today's batching after the first frame.

It also requires the traced runs to show the split actually changed, so a
pass cannot come from the budget being ignored. Exits 77 when the engine
cannot create a Vulkan instance or find a device (a builder without a GPU),
so CTest reports a skip instead of a failure there; any other failure stays
red.

The frame uses the fixture params that disable grain and glare: with those on,
two renders of the same frame differ (AGENTS.md Trap 1) and a byte comparison
would be testing the RNG, not the batch boundaries.
"""

import array
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile

FULL_WIDTH = 640
FULL_HEIGHT = 960
GROWTH_SIZE = 256
MAX_PIXELS = 96000000

# A builder without a Vulkan loader or driver is a skip, not a failure: the
# fixture reports the create-stage error and the test has nothing to render
# on. Deliberately narrow -- a real rejection (device lost, bad params) must
# stay red.
DEVICE_MISSING = re.compile(
    r"vkCreateInstance|vkEnumeratePhysicalDevices|no Vulkan loader|"
    r"engine did not start|VK_ERROR_INCOMPATIBLE_DRIVER",
    re.IGNORECASE,
)


def write_input(path, width, height):
    """A deterministic, non-symmetric test frame in linear ProPhoto floats."""
    pixels = array.array("f")
    state = 0x12345678
    for y in range(height):
        fy = y / max(1, height - 1)
        for x in range(width):
            fx = x / max(1, width - 1)
            state = (state * 1664525 + 1013904223) & 0xFFFFFFFF
            noise = ((state >> 8) & 0xFFFF) / 65535.0
            pixels.append(0.02 + 0.75 * fx + 0.08 * noise)
            pixels.append(0.03 + 0.55 * fy + 0.06 * noise)
            pixels.append(0.04 + 0.25 * (1.0 - fx) + 0.05 * noise)
    with open(path, "wb") as handle:
        pixels.tofile(handle)


def digest(path):
    sha = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            sha.update(chunk)
    return sha.hexdigest()


def budget_history(stderr):
    """Every batch budget the trace reported, in order."""
    pattern = '"vulkan_batch":"budget","pixels":([0-9]+)'
    return [int(match.group(1)) for match in re.finditer(pattern, stderr)]


def run_fixture(fixture, resources, image, width, height, params, out, report, env):
    child_env = dict(os.environ)
    child_env.update(env)
    command = [fixture, resources, image, str(width), str(height), params, out, report]
    completed = subprocess.run(command, env=child_env, capture_output=True, text=True)
    stderr = completed.stderr or ""
    if completed.returncode != 0:
        sys.stderr.write(stderr)
        detail = ""
        try:
            with open(report, "r", encoding="utf-8") as handle:
                detail = json.load(handle).get("error", "")
        except (OSError, ValueError):
            pass
        raise SystemExit("render fixture failed ({}): {}".format(completed.returncode, detail or stderr[-400:]))
    with open(report, "r", encoding="utf-8") as handle:
        parsed = json.load(handle)
    if not parsed.get("success"):
        raise SystemExit("render fixture reported failure: " + str(parsed.get("error")))
    if not parsed.get("repeatability", {}).get("bit_exact"):
        raise SystemExit("the two renders inside one run were not bit-exact")
    return {
        "hash": digest(out),
        "submits": stderr.count('"vulkan_batch":"submit"'),
        "budgets": budget_history(stderr),
        "width": parsed.get("output", {}).get("width"),
        "height": parsed.get("output", {}).get("height"),
    }


def main():
    if len(sys.argv) != 4:
        print("usage: batch_boundary_parity.py <render_fixture> <resources> <params.json>", file=sys.stderr)
        return 2
    fixture, resources, params = sys.argv[1:4]
    traced = {
        "SPEKTRAFILM_TRANSFER_TIMINGS": "1",
        "SPEKTRAFILM_VULKAN_BATCH_TRACE": "1",
    }
    runs = [
        ("fast card", FULL_WIDTH, FULL_HEIGHT, dict(traced)),
        ("pinned 250k", FULL_WIDTH, FULL_HEIGHT, dict(traced, SPEKTRAFILM_VULKAN_BATCH_BUDGET_PX="250000")),
        ("adaptive 1ms", FULL_WIDTH, FULL_HEIGHT, dict(traced, SPEKTRAFILM_VULKAN_SUBMIT_BUDGET_MS="1")),
        # A long target makes "quick enough to grow" true on any adapter,
        # so the growth path is exercised deterministically instead of
        # depending on how fast this machine happens to be.
        ("growth", GROWTH_SIZE, GROWTH_SIZE,
         dict(traced, SPEKTRAFILM_VULKAN_BATCH_START_PX="8000000",
              SPEKTRAFILM_VULKAN_SUBMIT_BUDGET_MS="60000")),
    ]
    with tempfile.TemporaryDirectory(prefix="spk-batch-parity-") as work:
        results = {}
        for index, (label, width, height, env) in enumerate(runs):
            image = os.path.join(work, "input-{}.f32".format(index))
            write_input(image, width, height)
            out = os.path.join(work, "out-{}.rgba16".format(index))
            report = os.path.join(work, "report-{}.json".format(index))
            try:
                results[label] = run_fixture(
                    fixture, resources, image, width, height, params, out, report, env
                )
            except SystemExit as failure:
                message = str(failure)
                if DEVICE_MISSING.search(message):
                    print("batch-boundary parity skipped: " + message)
                    return 77
                raise
        fast = results["fast card"]
        pinned = results["pinned 250k"]
        squeezed = results["adaptive 1ms"]
        growth = results["growth"]
        hashes = set([fast["hash"], pinned["hash"], squeezed["hash"]])
        if len(hashes) != 1:
            print("batch boundaries changed the output:", file=sys.stderr)
            for label in ("fast card", "pinned 250k", "adaptive 1ms"):
                print("  {}: {}".format(label, results[label]["hash"]), file=sys.stderr)
            return 1
        if pinned["submits"] <= fast["submits"]:
            print("the pinned budget did not split the batches: {} -> {} submits".format(
                fast["submits"], pinned["submits"]), file=sys.stderr)
            return 1
        if not growth["budgets"] or growth["budgets"][-1] != MAX_PIXELS:
            print("a small quick frame did not grow the budget back to {}: {}".format(
                MAX_PIXELS, growth["budgets"]), file=sys.stderr)
            return 1
        if not squeezed["budgets"]:
            print("the adaptive budget never changed under a 1 ms target", file=sys.stderr)
            return 1
        if squeezed["budgets"][-1] >= MAX_PIXELS:
            print("a 1 ms target left the budget at {} threads".format(
                squeezed["budgets"][-1]), file=sys.stderr)
            return 1
        print("batch-boundary parity: {}x{} identical across 3 runs (submits fast {}, pinned {}; "
              "budgets growth {} -> {}, squeezed -> {})".format(
                  fast["width"], fast["height"], fast["submits"], pinned["submits"],
                  growth["budgets"][0], growth["budgets"][-1], squeezed["budgets"][-1]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
