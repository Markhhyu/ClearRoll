"""Windows only. The owner supplies a private, already locked synthetic group."""
import hashlib
import os
from unittest.mock import patch

import ladder_capture as cap
import phase as p

c, tm, m = cap.c, cap.tm, cap.m
FLAG = "SPEKTRAFILM_MEMORY_ESTIMATE"


def one(context, guard, image, dims, mode):
    base_env, rpc, export = tm.env, m.host.Host.rpc, c.export
    shared, free, signature, reports = [], [], {}, []
    extra = {}
    c.require(FLAG not in os.environ and mode in ("D", "T"), "identity")

    def env(root):
        child = base_env(root)
        c.require(FLAG not in child and m.KEEP not in child, "identity")
        if mode == "T":
            child[FLAG] = "1"
        return child

    def record(host, method, **kwargs):
        reply = rpc(host, method, **kwargs)
        if method in ("mask_preview", "render_view"):
            signature[method] = hashlib.sha256(reply[1]).digest()
        if method == "memory_report":
            report = reply[0]
            pool = report["pool"]
            reports.append([pool[k + "_bytes"] for k in ("total", "live", "free", "pending")]
                           + [report["persistent"]["bytes"]])
        return reply

    def compare(*args):
        result = export(*args)
        signature["rgbIcc"] = result[0]
        return result

    class Samples(cap.Samples):
        def peak(self, start):
            if start:
                shared.append(max(r[2] for r in self.rows if r[0] >= start))
                free.append(min(r[1] for r in self.device_rows if r[0] >= start))
            return super().peak(start)

        def summary(self):
            row = super().summary()
            extra.update(trace=p.trace(bytes(self.h.log), dims, mode), aiMs=self.h.segment_times("auto"))
            return row

    with (patch.object(tm, "env", env), patch.object(m.host.Host, "rpc", record),
          patch.object(c, "export", compare), patch.object(cap, "Samples", Samples)):
        row = cap.one(*context, guard, image, dims, False)
    c.require(len(reports) == 1 and len(signature) == 3, "telemetry")
    sample = dict(mode=mode, row=row, shared=shared, free=free, after=reports[0], **extra)
    p.validate(sample, mode, dims, guard.floor)
    return sample, signature
