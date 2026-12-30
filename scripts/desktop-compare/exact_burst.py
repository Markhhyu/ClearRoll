"""Separate 80 ms key-repeat counterexample. The final source is new to the process."""
import ctypes
import json
import sys
from pathlib import Path
from time import perf_counter as now, sleep

from exact_host import Exact, START, POST, CROP, check, elapsed
from exact_nav import switch
from exact_run import binaries
from motion_probe import cfg_from, recipe
from motion_run import emit
from stream_canvas import Canvas
from stream_run import ms


class Timed(Canvas):
    def show(self, frame, label):
        done, display = super().show(frame, label)
        if label.endswith("live"):
            self.receipt = done
        return done, display


def repeat(cfg, folder, arm, policy, order, ref):
    folder.mkdir()
    with Exact(cfg, folder, policy) as h, Timed(cfg, arm, folder, h) as c:
        h.acquire("A", START)
        c.show(h.view(POST, CROP), "start")
        check(c.checks["start"]["expected"] == ref["auto"][0]["whole"], "start")
        h.drain()
        stamps = []
        timer = emit(now()+.025, order, .080, stamps)
        try:
            while not stamps:
                sleep(.0005)
            first, old = stamps[0]
            opening = h.acquire(old, recipe(old)[0])
            stale = now()
            # This diagnostic specifically requires an obsolete in-flight open.
            check(not opening["hit"] and len(stamps) > 1, "counterexample not exercised")
            h.close()
            while now() - stamps[-1][0] < .086:
                sleep(.0005)
            last, photo = stamps[-1]
            begin = now()
            switch(h, c, photo, False, ref, diagnostic=True)
        finally:
            timer.join(timeout=1)
        arrivals = [ms(first, t) for t, _ in stamps]
        check(len(stamps) == 3 and all(abs(t-i*80) < 10 for i,t in enumerate(arrivals))
              and old != photo and photo == order[-1], "input train")
        idle = h.finish()
        check(not idle["hits"] and not idle["joins"] and c.seq == h.frames == 3 and
              h.counts["opens"] == 3 and not h.fallback, "stale display or reuse")
        # switch() begins just after its empty-cache probe. The outer interval
        # below includes quiet time, teardown and the actual empty-cache probe.
        row = dict(arm=arm, policy=policy, order=order, arrivals=arrivals,
                   stale=ms(first, stale), quiet=ms(last, begin), drained=elapsed(first),
                   first=ms(last, c.receipt),
                   span=ms(first, c.receipt))
    return row


def main(config, path, oracle):
    cfg = cfg_from(config)
    path.mkdir()
    ref = json.loads(oracle.read_text())
    rows = []
    meta = binaries(cfg)
    for order in ("BAC", "CAB"):
        for arm in ("TQR" if order == "BAC" else "RQT"):
            for policy in ("ED" if order == "BAC" else "DE"):
                r = repeat(cfg, path/(order+arm+policy), arm, policy, order, ref)
                rows.append(r)
                print(order, arm, policy, round(r["first"]), flush=True)
    check(binaries(cfg) == meta and cfg_from(config) == cfg, "changed setup")
    (path/"repeat.json").write_text(json.dumps(rows))


if __name__ == "__main__":
    ctypes.windll.winmm.timeBeginPeriod(1)
    try:
        main(*(Path(s).resolve() for s in sys.argv[1:]))
    finally:
        ctypes.windll.winmm.timeEndPeriod(1)
