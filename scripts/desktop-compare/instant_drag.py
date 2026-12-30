"""One producer and one outstanding GPU receipt. Preparation starts after input."""
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter as now, sleep
from exact_host import signature
from instant_host import INPUT, SLOTS, END, POST, check, bracket, elapsed, sample, digest, tiff_id
from motion_run import emit
from stream_run import ms


class Anchors:
    def __init__(self, h, seed, ref, stamps, origin, pilot):
        self.h, self.ref, self.stamps = h, ref, stamps
        self.origin, self.pilot = origin, pilot
        self.key = signature(h, POST, h.geom[h.photo])
        self.planes = {1:seed}
        self.jobs = []

    def ready(self, i):
        a,b,_ = bracket(INPUT[i])
        return a in self.planes and b in self.planes

    def add(self, k, i):
        if k in self.planes:
            return
        h = self.h
        begin = now()
        observed = i if self.pilot else len(self.stamps)-1
        if observed == 90:
            return
        check(0 <= i <= observed and k in SLOTS, "future observation")
        check(self.key == signature(h, POST, h.geom[h.photo]), "stale anchors")
        h.update(k/4, 2400, True)
        f = h.frame()
        check(sample(h, f["slot"]) == self.ref[f"G{k}"]["sample"], "wrong anchor")
        self.planes[k] = h.snapshot(f["slot"])
        h.release(f["slot"])
        self.jobs.append(dict(i=i, observed=observed, k=k, begin=ms(self.origin,begin),
                              end=elapsed(self.origin), generation=f["generation"]))

    def feedback(self, i):
        if bracket(INPUT[i]) is None or self.key != signature(self.h, POST, self.h.geom[self.h.photo]):
            return None, None
        a,b,_ = bracket(INPUT[i])
        if i < 90 and self.h.policy == "I":
            self.add(a, i)
            self.add(b, i)
        if self.ready(i):
            return self.h.blend(self.planes, INPUT[i]), "knot" if a == b else "blend"
        return None, None


def gesture(h, c, ref, folder, seed, pilot):
    frames, stamps = [], []
    clock = now()+.025
    timer = None if pilot else emit(clock, INPUT, 1/60, stamps)
    if pilot:
        stamps = [(clock, v) for v in INPUT]
    grid = Anchors(h, seed, ref, stamps, clock, pilot) if seed is not None else None

    def draw(i, exact):
        start = now()
        f, route = (grid.feedback(i) if grid and not exact else (None,None))
        if f is None and i < 90 and not pilot and len(stamps) == 91 and grid:
            # A release intervened while acquiring the first of two anchors.
            # Discard the intermediate request before doing any more rendering.
            return None
        if f is None:
            # This includes a release outside the ready interval. Never
            # synthesize missing knots after observing the release.
            h.update(INPUT[i], 2400, True)
            f, route = h.frame(), "native"
        ready = now()
        key = ("H" if route == "native" else "K")+str(i)
        check(sample(h, f["slot"]) == ref[key]["sample"], "input identity")
        return f, key, dict(i=i, begin=ms(clock,start), host=ms(start,ready),
                            kind=route, generation=f["generation"], engine=f.get("engine"))

    active = pending = None
    sent = -1
    corrected = False
    try:
        while not stamps:
            sleep(.0003)
        if h.policy == "K":
            for k in SLOTS:
                grid.add(k, 0)
        with ThreadPoolExecutor(max_workers=1) as worker:
            while True:
                check(now()-clock < (100 if pilot else 16), "duration")
                if active and (ack := c.poll()):
                    f,key,z = active
                    active = None
                    end,display = ack
                    z.update(seq=c.seq, end=ms(clock,end), display=display)
                    frames.append(z)
                    if pilot:
                        check(c.checks[key]["expected"] == ref[key]["whole"], "GPU input")
                    if key == "H90":
                        check(not pending and not h.held, "release queue")
                        # Quiescent producer. Preserve the just-released output
                        # across the full receipt, then verify it off that clock.
                        slot = f["slot"]
                        h.state(slot, 0, 3)
                        h.held.add(slot)
                        break
                if not active and pending and pending.done():
                    active = pending.result()
                    pending = None
                    if active:
                        c.submit(active[0], active[1] if pilot else "")
                if pending is None:
                    if sent < len(stamps)-1:
                        sent = sent+1 if pilot else len(stamps)-1
                        pending = worker.submit(draw, sent, False)
                    elif sent == 90 and active and active[1] == "K90" and not corrected:
                        corrected = True
                        pending = worker.submit(draw, 90, True)
                sleep(.0005)
    finally:
        if timer:
            timer.join(timeout=2)
    check(len(stamps)==91 and (not timer or not timer.is_alive()), "clock drain")
    full,_ = c.show(h.frame("full"), "end")
    check(c.checks["end"]["expected"] == ref["end"]["whole"] and
          digest(h.snapshot(slot)) == ref["H90"]["whole"], "terminal")
    h.release(slot)
    h.verify(END)
    export_start = now()
    dest = folder/"final.tif"
    h.save(dest)
    exported = now()
    check(tiff_id(dest) == ref["export"], "export")
    jobs = grid.jobs if grid else []
    arrivals = [ms(clock,t) for t,_ in stamps]
    if not pilot:
        check(all(i*1000/60-.001 <= t < i*1000/60+12 for i,t in enumerate(arrivals)), "jitter")
        check(all(j["begin"] <= arrivals[-1]+.01 for j in jobs), "post-release prep")
    else:
        check(len(frames) == 91+int(corrected), "diagnostic coverage")
    feedback = next(f["end"] for f in frames if f["i"] == 90)
    return dict(frames=frames, arrivals=arrivals, jobs=jobs, internal=len(jobs),
                prep=sum(j["end"]-j["begin"] for j in jobs),
                anchors=len(grid.planes) if grid else 0, feedback=feedback-arrivals[-1],
                release=ms(stamps[-1][0], end), full=ms(stamps[-1][0], full),
                export=ms(export_start, exported), edit=ms(stamps[0][0], exported))
