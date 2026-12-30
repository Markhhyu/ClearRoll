"""P527 host-only, synchronous frame replay. No desktop or presentation timing."""
import json
from collections import OrderedDict
from statistics import median
from time import perf_counter as now

from instant_host import (Photo, CAP, FRAME, INPUT, END, START, POST, DECODE,
                          check, config, digest, guarded)

# Fixed input generator, never consulted by the cache. The first return to
# 68 after 76 is a capacity miss. The last release (90) must bypass a hot entry.
BACK = (68, 72, 68, 72, 68, 72, 76, 72, 76, 72, 68, 80, 68, 80, 90, 80)
SWEEP = tuple(range(68, 84))


class Replay:
    """Two owned RGBA8 payloads for one immutable, single-layer gesture."""
    def __init__(self, enabled):
        self.enabled = enabled
        self.scope = None
        self.frames = OrderedDict()
        self.peak = self.evicted = 0

    def clear(self):
        self.scope = None
        self.frames.clear()

    def key(self, h, geometry, post):
        # This fixture does not redecode in place or mutate masks or retouch.
        # Such a change would require another revision or an explicit clear.
        p = h.params.copy()
        ev = p.pop("exposure_baseline_ev")
        if (p["auto_exposure"] or p["grain_active"] or p["glare_active"]
                or p["preview_long_edge"] != 2400):
            self.clear()
            return None
        scope = json.dumps([h.session, h.counts["opens"], h.photo, h.shapes[h.photo],
                            DECODE, p, 2, "live", "rgba8", "srgb", 1920, 1280,
                            geometry, dict(enabled=True, exposure=post)],
                           sort_keys=True, allow_nan=False)
        if scope != self.scope:
            self.clear()
            self.scope = scope
        return float(ev).hex()

    def store(self, key, h, slot):
        if len(self.frames) == 2:
            self.frames.popitem(last=False)  # Release before copying the next plane.
            self.evicted += 1
        self.frames[key] = h.snapshot(slot)
        check(len(self.frames[key]) == FRAME, "slot length")
        self.peak = max(self.peak, len(self.frames)*FRAME)

    def replay(self, key, h):
        # Producer is idle. No host render or fake generation for this copy.
        self.frames.move_to_end(key)
        slot = 0
        h.state(slot, 0, 2)
        offset = 64 + slot*CAP
        h.mem[offset:offset+FRAME] = self.frames[key]
        h.state(slot, 2, 3)
        h.held.add(slot)
        return slot


def draw(h, cache, index=None, *, tier="live", post=POST, geom=None, commit=False):
    check(not h.held, "busy slot")
    start = now()
    if index is not None:
        # Even a pixel replay commits the parameter to the real host.
        h.update(INPUT[index], 2400, True)
    if commit:
        h.verify(END)
    updated = now()
    geom = h.geom[h.photo] if geom is None else geom
    key = cache.key(h, geom, post) if cache.enabled and tier == "live" else None
    hot = key is not None and key in cache.frames
    hit = hot and not commit
    copy_in = copy_out = native = engine = 0.
    print_cached = False
    if hit:
        begin = now()
        slot = cache.replay(key, h)
        copy_out = now()-begin
    else:
        begin = now()
        f = h.view(post, geom, tier)
        native = now()-begin
        slot, engine, print_cached = f["slot"], f["engine"], f["cached"]
    try:
        if key is not None and not hit and not commit:
            begin = now()
            cache.store(key, h, slot)
            copy_in = now()-begin
        if commit:
            cache.clear()
        # Hash the actual received slot on both paths, outside service time.
        begin = now()
        offset = 64 + slot*CAP
        with memoryview(h.mem)[offset:offset+FRAME] as pixels:
            mark = digest(pixels)
        hashing = now()-begin
    finally:
        h.release(slot)
    total = now()-start
    return mark, dict(replay=hit, hot=hot, print_cached=print_cached,
                      service_ms=(total-hashing)*1000, set_ms=(updated-start)*1000,
                      render_ms=native*1000, engine_ms=engine, store_ms=copy_in*1000,
                      replay_ms=copy_out*1000, hash_ms=hashing*1000, total_ms=total*1000)


def gesture(h, ref, enabled, path):
    h.acquire("A")
    check(draw(h, Replay(False))[0] == ref["start"]["whole"], "initial live")
    cache = Replay(enabled)
    rows = []
    clock = now()
    for i in path:
        mark, row = draw(h, cache, i)
        check(mark == ref[f"H{i}"]["whole"] and not row["print_cached"], "motion pixels")
        rows.append(row)
    move_wall = (now()-clock)*1000
    mark, release = draw(h, cache, 90, commit=True)
    check(mark == ref["H90"]["whole"] and not release["replay"] and
          not release["print_cached"] and not cache.frames, "exact release")
    mark, full = draw(h, cache, tier="full")
    check(mark == ref["end"]["whole"] and not full["print_cached"], "exact full")
    hits = [i for i, r in enumerate(rows) if r["replay"]]
    returning = enabled and path == BACK
    check(hits == ([2, 3, 4, 5, 7, 8, 9, 12, 13, 15] if returning else []), "LRU sequence")
    check(release["hot"] == returning and cache.peak == (2*FRAME if enabled else 0), "limit")
    check(cache.evicted == (len(rows)-len(hits)-2 if enabled else 0), "evictions")
    sums = {k: sum(r[k] for r in rows) for k in rows[0] if k.endswith("_ms")}
    return dict(moves=len(rows), native_moves=len(rows)-len(hits), replays=len(hits),
                peak_payload_bytes=cache.peak, evicted=cache.evicted,
                move_sums=sums, move_median_ms=median(r["service_ms"] for r in rows),
                move_wall_with_checks_ms=move_wall, release=release, full=full)


def boundaries(h, enabled, ref):
    # Same EV throughout. Change one dependency at a time. All calls must
    # reach render_view, including native post-cache hits on an unchanged print.
    cache = Replay(enabled)
    h.acquire("A")
    normal = h.geom["A"]
    flip = dict(normal, flipH=True)
    marks, cached = [], []

    def probe(post=-.25, geom=flip):
        mark, r = draw(h, cache, post=post, geom=geom)
        check(not r["replay"], "unsafe replay")
        marks.append(mark)
        cached.append(r["print_cached"])

    probe(POST, normal)
    probe(-.25, normal)
    probe()
    h.change(dict(print_exposure=1.5))
    probe()
    h.acquire("A", dict(START, print_exposure=1.5))
    probe()
    h.change(dict(grain_active=True, grain_seed=0))
    probe()
    probe()
    check(not cache.frames, "stochastic entry retained")
    h.change(dict(grain_active=False, auto_exposure=True, auto_exposure_method="balanced"))
    probe()
    probe()
    check(not cache.frames and marks[0] == ref["start"]["whole"] and
          len(set(marks[:4])) == 4 and marks[3] == marks[4] and
          marks[5] == marks[6] and marks[7] == marks[8], "boundary pixels")
    check(cached == [False, True, True, False, False, False, True, False, True], "host post reuse")
    return marks, dict(native=len(marks), host_print_hits=sum(cached), replays=0)


def main(path, out, marks):
    cfg = config(path)
    ref = json.loads(marks.read_text())["A"]
    check(len(INPUT) == 91 and all(INPUT[i] < INPUT[i+1] for i in SWEEP[:-1])
          and INPUT[SWEEP[-1]] < INPUT[90], "sweep")
    out.mkdir()
    results = []
    controls = None
    for n, (policy, enabled) in enumerate((("H", False), ("P", True), ("H", True), ("P", False))):
        folder = out/str(n)
        folder.mkdir()
        row = dict(policy=policy, replay_enabled=enabled)
        with Photo(cfg, folder, policy) as h:
            plans = [("return", BACK), ("sweep", SWEEP)]
            if n in (1, 2):
                plans.reverse()
            for name, indices in plans:
                row[name] = gesture(h, ref, enabled, indices)
            native = sum(row[k]["native_moves"] for k in ("return", "sweep"))
            check(h.frames == native+6 and h.n == h.frames and not h.blends, "receipt count")
            # Compare altered recipes to ordinary H in memory only.
            if n in (0, 1):
                probe, row["guards"] = boundaries(h, enabled, ref)
                if controls is None:
                    controls = probe
                check(probe == controls, "guard oracle")
            idle = h.finish()
            check(not idle["hits"] and not idle["joins"] and not h.held, "drain")
        reuse = h.host.stderr.count("P527 print constants")
        mini = h.host.stderr.count("P527 minilab constants")
        check(reuse == (native+2 if policy == "P" else 0) and mini in (0, reuse), "node counters")
        check(h.host.stderr.count("A610 live EV") == 34, "parameter coverage")
        row.update(real_constant_hits=reuse, real_minilab_hits=mini)
        results.append(row)
        print(policy, int(enabled), native, reuse, flush=True)
    check(config(path) == cfg, "input drift")
    (out/"return.json").write_text(json.dumps(dict(rows=results), indent=2, allow_nan=False))
    print("PASS host-only exact replay", flush=True)


if __name__ == "__main__":
    guarded(main)
