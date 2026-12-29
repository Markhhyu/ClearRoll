"""Cancel one queued open and one busy open, then verify session recovery."""
import argparse
from pathlib import Path
import sys
from time import perf_counter, sleep

from real import LOOK, call, check, create_private, develop, host, request, route


def run(a):
    create_private(a.out, a.raw, a.study.parent, a.resources)
    ref = None
    for mode in ("N","F"):
        with host(a.study, a.resources, a.out/mode, mode, 8) as h:
            # Send both requests on the same pipe. Killing the process is not cancellation.
            one = h.send("open",dict(request(a.raw/"E.arw",LOOK),progress_id="active"))
            two = h.send("open",dict(request(a.raw/"D.arw",LOOK),progress_id="queue"))
            sleep(.030)
            times = []
            for job in ("queue","active"):
                began = perf_counter()
                cancel = call(h,"cancel",session="",progress_id=job)[0]
                times.append((job,cancel["was_running"],round((perf_counter()-began)*1000,2)))
            for rid in (one,two):
                msg, payload = h.wait(rid)
                check(not payload and msg.get("ok") is False and
                      msg["error"]["code"] == "cancelled" and "session" not in msg.get("result",{}),
                      "cancellation result")
            settled = round((perf_counter()-began)*1000,2)
            check(not times[0][1] and times[1][1], "timing")
            _, frames = develop(h,a.raw/"F.arw","2383",mode)
            if ref is None:
                ref = frames
            check(ref == frames, "next frame")
        print(mode,times,"both cancelled, drain since active (ms)",settled,"markers",route(h),"next matched")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for k in ("study","resources","raw","out"):
        p.add_argument("--"+k,type=lambda s:Path(s).resolve(),required=True)
    try:
        run(p.parse_args())
    except Exception as exc:
        tb = exc.__traceback__
        lines = []
        while tb:
            lines.append(tb.tb_lineno)
            tb = tb.tb_next
        print("STOP",type(exc).__name__,lines)
        sys.exit(2)
