"""Extra readiness check before open. The measurement and original settled gates stay active."""
import time
from unittest.mock import patch

import dir_capture as capture


def one(context, guard, image, dims, variant, execution="default", timing=True):
    pc = capture.pc
    host = pc.m.host.Host
    original = host.rpc
    watched = []
    readiness = []

    class Observed(pc.cap.Samples):
        def __init__(self, *args):
            super().__init__(*args)
            watched.append(self)

    def measured(h, method, **kwargs):
        result = original(h, method, **kwargs)
        if method == "hello":
            pc.c.require(len(watched) == 1 and not readiness, "telemetry")
            obs = watched[0]
            time.sleep(2)
            now = pc.c.clock()
            rows = obs.rows.copy()
            window = [s for s in rows if now - 1 <= s[0] <= now]
            first = (rows[0][0] - h.start) * 1000 if rows else None
            span = (window[-1][0] - window[0][0]) * 1000 if window else 0
            readiness.extend([first, len(window), span, max((s[1] for s in rows), default=0)])
            guard.registration = readiness
            pc.c.require(first is not None and 0 < first <= 1000 and len(window) >= 5
                         and span >= 550 and readiness[3] > 0 and obs.min_free >= 1536
                         and obs.adapters == {guard.adapter}, "registration")
        return result

    with patch.object(pc.cap, "Samples", Observed), patch.object(host, "rpc", measured):
        entry, signature = capture.one(context, guard, image, dims, variant, execution, timing)
    pc.c.require(len(readiness) == 4, "telemetry")
    row = entry["sample"]["row"]
    if dims == (2400, 1668):
        pc.c.require(row["gapMs"] <= 250 and readiness[3] < row["open"], "calibration")
    entry["ready"] = readiness
    return entry, signature
