"""K916. First visit without prediction. Separate half-source and full-source receipts."""
from math import isfinite
from time import perf_counter as now

from motion_probe import recipe, sample
from stream_host import DECODE, SIZES, check


def solve(h):
    """Read the session meter, without applying the suggested compensation."""
    r = h.call("solve", session=h.session, target="exposure")
    ev = r["solved_params"]["exposure_compensation_ev"]
    check(type(ev) in (int, float) and isfinite(ev), "invalid solved EV")
    return ev


def acquire_half(h, photo):
    """Mirror Motion.acquire for a fresh, non-prefetched half-size RAW."""
    check(photo in ("B", "C") and not h.parked and not h.held, "half open state")
    h.close()
    look, _, _ = recipe(photo)
    r = h.call("open", path=str(h.src[photo]), params=look, process_version=2,
               decode=dict(DECODE, half_size=True))
    t = r["timings_ms"]
    check(r["kind"] == "raw" and r["process_version"] == 2 and not r["full_resolution"]
          and not t["prefetch_hit"] and (r["width"], r["height"]) ==
          tuple(v // 2 for v in SIZES[photo]), "expected cold half-size Bayer open")
    h.session, h.photo = r["session"], photo
    h.counts["opens"] += 1
    h.verify(look)
    return dict(reuse=False, hit=t["prefetch_hit"], lookup=r.get("prefetch_ms", 0),
                decode=t["decode"])


def upgrade(h, photo):
    """Keep the exact session and immutable sensor upload. No second file decode."""
    check(photo == h.photo and photo in ("B", "C") and not h.held, "upgrade state")
    r = h.call("redecode", session=h.session, process_version=2, decode=DECODE)
    t = r["timings_ms"]
    check(r["session"] == h.session and r["process_version"] == 2 and r["kind"] == "raw"
          and r["full_resolution"] and (r["width"], r["height"]) == SIZES[photo]
          and r.get("bayer_reused") is True and not t["prefetch_hit"] and t["decode"] == 0,
          "missed in-session Bayer promotion")
    h.verify(h.params)
    return r


def _empty(h):
    state = h.pressure()
    check(not state["in_flight"] and not state["pending"] and not state["cache_entries"]
          and not state["cache_bytes"], "prefetch activity")
    return state["hits"], state["joins"]


def switch(h, c, photo, half, ref, diagnostic=False):
    """Cumulative ms include close, open, rendering and presentation acknowledgments.

    A half-source frame is only a provisional image. Both arms must render the
    same normal live and full frames before timing the explicit exposure solve.
    """
    check(photo in ("B", "C") and h.photo != photo and not h.parked and not h.held
          and c.active is None, "navigation state")
    counters = _empty(h)
    started = now()
    look, ev, crop = recipe(photo)
    info = acquire_half(h, photo) if half else h.acquire(photo, look)
    opened = now()
    check(not info["hit"] and not info["reuse"], "unexpected warm open")
    params = h.params
    stages = {}
    overhead = 0.

    def show(label):
        nonlocal overhead
        tier = "full" if label == "full" else "live"
        key = photo + label
        begin = now()
        f = h.view(ev, crop, tier)
        rendered = now()
        check(f["photo"] == photo and f["tier"] == tier and not f["cached"]
              and sample(h, f["slot"]) == ref[key]["sample"], "navigation frame " + key)
        done, display = c.show(f, key if diagnostic else "")
        if diagnostic:
            entry = c.checks[key]
            check(entry["expected"] == ref[key]["whole"] and entry["photo"] == photo
                  and entry["generation"] == f["generation"], "whole frame " + key)
        receipt = (done - started) * 1000 - overhead
        stages[label] = dict(view=(rendered - begin) * 1000, display=display,
                             engine=f["engine"], seq=c.seq, generation=f["generation"])
        if diagnostic:
            overhead += (now() - done) * 1000
        return receipt

    upgrade_ms = 0.
    if half:
        first = show("half")
        begin = now()
        upgrade(h, photo)
        upgrade_ms = (now() - begin) * 1000
    live = show("live")
    if not half:
        first = live
    full = show("full")
    begin = now()
    measured = solve(h)
    end = now()
    check(measured == ref[photo + "solve"], "deferred meter " + photo)
    h.verify(params)
    check(not h.held and c.active is None and counters == _empty(h), "navigation not drained")
    return dict(photo=photo, half=half, **info, open=(opened - started) * 1000,
                first=first, live=live, full=full, upgrade=upgrade_ms,
                solve=(end - begin) * 1000, total=(end - started) * 1000 - overhead,
                bayer_reused=half, stages=stages, diagnostic_ms=overhead)
