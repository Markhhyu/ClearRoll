"""Keep one host task and one display receipt in flight. Always drain the final value."""
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter as now, sleep

from exact_host import Grid, INPUT, POST, CROP, END, check, elapsed
from motion_probe import sample
from motion_run import emit
from stream_host import FRAME, digest, tiff
from stream_run import ms


def draw(h, grid, i, exact, ref):
    start = now()
    ev = INPUT[i]
    low = h.policy == "L" and not exact
    f = grid.request(h, ev) if grid and not exact else None
    key = f"K{i}"
    if f is None:
        h.update(ev, 1200 if low else 2400, True)
        f = h.view(POST, CROP, small=low)
        key = ("L" if low else "H") + str(i)
    ready = now()
    check(sample(h, f["slot"]) == ref[key]["sample"], ("frame", key))
    return i, start, ready, f, key


def send(h, c, ref, grid, diagnostic):
    frames, stamps = [], []
    t0 = now()+.025
    if diagnostic:
        # Unpaced, no coalescing. Every single input gets GPU readback.
        stamps = [(t0, ev) for ev in INPUT]
    timer = None if diagnostic else emit(t0, INPUT, 1/60, stamps)
    sent = -1
    active = pending = None
    correcting = False
    try:
        with ThreadPoolExecutor(max_workers=1) as thread:
            while True:
                check(now()-t0 < (90 if diagnostic else 15), "drag timeout")
                if active and (result := c.poll()):
                    i, start, ready, f, key = active
                    end, display = result
                    frames.append(dict(i=i, key=key, begin=ms(t0, start), end=ms(t0, end),
                                       host=ms(start, ready), display=display, seq=c.seq,
                                       generation=f["generation"], engine=f.get("engine")))
                    active = None
                    if key == "H90":
                        check(pending is None and not h.held, "undrained terminal")
                        # No writer remains. Retain these bytes until the next
                        # full-tier receipt so hashing cannot perturb its latency.
                        kept = f["slot"]
                        h.state(kept, 0, 3)
                        h.held.add(kept)
                        break
                if not active and pending and pending.done():
                    active = pending.result()
                    c.submit(active[3], active[4] if diagnostic else "")
                    pending = None
                if pending is None:
                    if sent < len(stamps)-1:
                        sent = sent+1 if diagnostic else len(stamps)-1
                        pending = thread.submit(draw, h, grid, sent, sent == 90 and not grid, ref)
                    elif sent == 90 and grid and not correcting and active and active[4] == "K90":
                        # The terminal EV is authoritative, even at a sampled knot.
                        correcting = True
                        pending = thread.submit(draw, h, None, 90, True, ref)
                sleep(.0005)
    finally:
        if timer:
            timer.join(timeout=3)
    check(len(stamps) == 91 and not c.active and (not timer or not timer.is_alive()), "input drain")
    release = stamps[-1][0]
    f = h.view(POST, CROP, "full")
    check(sample(h, f["slot"]) == ref["Afull"]["sample"], "full")
    full, _ = c.show(f, "Afull")
    check(digest(h.snapshot(kept)) == ref["H90"]["whole"], "whole normal endpoint")
    h.release(kept)
    h.verify(END)
    feedback = next(r["end"] for r in frames if r["i"] == 90)
    check(not h.held and (not diagnostic or len(frames) == 91+int(correcting)), "audit scope")
    return dict(arrivals=[ms(t0, a) for a, _ in stamps], frames=frames,
                feedback=round(feedback-ms(t0, release), 3), release=ms(release, end),
                full=ms(release, full), check_ms=elapsed(full))


def gesture(h, c, ref, folder, diagnostic):
    start = now()
    grid = Grid(h, ref["n"], ref) if h.policy == "K" else None
    prep = elapsed(start) if grid else 0.
    anchors = len(grid.knots) if grid else 0
    data = send(h, c, ref, grid, diagnostic)
    del grid
    dest = folder/"A.tif"
    export_start = now()
    h.export(dest, POST)
    data.update(edit=elapsed(start), prep=prep, anchors=anchors,
                anchor_bytes=anchors*FRAME, export=elapsed(export_start))
    check(tiff(dest) == ref["export"], "TIFF16/ICC")
    return data
