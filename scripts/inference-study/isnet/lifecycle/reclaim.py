"""Synthetic mask_preview, measuring both sides of reclamation in one DXGI domain."""
import time

from capture import coverage, require, stages, status, tm
from diagnose import host, one, select, session, validate_device


def sample(s, table, path, crops):
    folder = s.work / "reclaim"
    folder.mkdir()
    h = host(s, folder, "B")
    records, outputs = [], set()
    with h, s.obs.watch(h, gpu=True):
        h.open(path)
        for i in range(4):
            token, _ = coverage(h, crops[i])
            require(token not in outputs, "stale")
            outputs.add(token)
            req = h.seq
            s.identity(h)
            require(status(h) == (90, True, "DirectML"), "resident")
            if not i:
                time.sleep(94)
                require(b"idle AI unload:" in h.log, "idle")
            else:
                reply = h.rpc("ai_unload", task="subject-segmentation")[0]
                require(reply["unloaded"] == 1, "explicit")
                time.sleep(1.6)
            require(not status(h)[1], "still-live")
            records.append((req, h.seq))
    validate_device(h, table, s.obs)
    stages(h, 4)

    def mib(event):
        require(event["memOk"], "memory")
        return event["memUsage"] / tm.MiB

    result = []
    for i, (req, after) in enumerate(records):
        events = h.events_for(req)
        generation, _ = session(events, "DirectML")
        baseline, = [e for e in select(events, "mem_stage") if e["stage"] == "S1"]
        release, = [e for e in select(h.events, "session_release") if e["gen"] == generation]
        require(one(events, "session_create")["gen"] == generation and
                ((release["reason"] == "idle") == (i == 0)), "release-reason")
        end = one(events, "request_end")
        post = one(h.events_for(after), "request_begin")
        require(end["t"] < release["t"] < post["t"], "order")
        result.append(dict(base=mib(baseline), created=mib(one(events, "session_create")),
                           run=mib(one(events, "run_end")), end=mib(end), after=mib(post),
                           delay=1000*(release["t"]-end["t"])/end["qpf"]))
    return result
