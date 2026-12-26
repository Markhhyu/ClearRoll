"""Single-owner synthetic Windows capture. Supply already locked and verified builds."""
import json
import os
from unittest.mock import patch

import dir_nodes as nodes
import phase_capture as pc

TIMING = "SPEKTRAFILM_TRANSFER_TIMINGS"
SYNC = "SPEKTRAFILM_VULKAN_SYNC_DISPATCH"
BUDGET = "SPEKTRAFILM_VULKAN_BATCH_BUDGET_PX"
MODES = {"default": {}, "sync": {SYNC: "1"}, "budget": {BUDGET: "24000000"}}


def one(context, guard, image, dims, variant, execution="default", timing=True):
    """D=stock, T=traced, O=traced candidate, C=plain candidate."""
    c, tm, host = pc.c, pc.tm, pc.m.host.Host
    c.require(variant in ("D", "T", "O", "C"), "arm")
    enabled = variant in ("T", "O")
    original, env = host.segment_times, tm.env
    telemetry = {}
    c.require(not any(k in os.environ for k in (TIMING, SYNC, BUDGET, pc.FLAG, pc.m.KEEP)), "parent-env")

    def prepared(root):
        child = env(root)
        child.update(MODES[execution])
        if timing:
            child[TIMING] = "1"
        return child

    def observe(h, ep):
        log = bytes(h.log)
        lines = log.splitlines()
        sync = execution == "sync"
        c.require((b"vulkan dispatch: sync" if sync else b"vulkan dispatch: batched") in lines, "dispatch")
        batches = [json.loads(line)["dispatches"] for line in lines
                   if line.startswith(b'{"vulkan_batch":"submit"')]
        c.require(bool(batches) == timing and (not batches or max(batches) >= 1), "batch")
        telemetry.update(nodes=nodes.parse(log, enabled), batches=batches)
        return original(h, ep)

    with patch.object(tm, "env", prepared), patch.object(host, "segment_times", observe):
        sample, signature = pc.one(context, guard, image, dims, "T" if enabled else "D")
    if enabled:
        nodes.records(telemetry["nodes"], dims, sample["trace"])
    return dict(variant=variant, execution=execution, sample=sample, **telemetry), signature
