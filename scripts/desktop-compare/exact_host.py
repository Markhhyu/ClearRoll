"""K916. The grid is built from the current live session, never from reference pixels."""
import ctypes as ct
import json
import math
from time import perf_counter as now

from motion_host import Motion, START, POST, CROP, CAP, check, elapsed
from motion_probe import VALUES, sample
from stream_host import FRAME

INPUT = VALUES[:-1] + [-.3127]
END = dict(START, exposure_baseline_ev=INPUT[-1])
SIZE = FRAME // 4


class Exact(Motion):
    def __init__(self, cfg, folder, policy):
        super().__init__(cfg, folder, True)
        self.policy = policy
        dll = ct.CDLL(cfg["mix"])
        self.mix = dll.mix
        self.mix.argtypes = [ct.c_char_p, ct.c_char_p, ct.c_void_p, ct.c_uint32]
        self.mix.restype = None
        self.compare = dll.compare
        self.compare.argtypes = [ct.c_char_p, ct.c_char_p, ct.POINTER(ct.c_uint32)]
        self.compare.restype = ct.c_uint64
        self.blends = 0

    def launch(self, resources, env):
        if self.policy in ("D", "B"):
            env["CLEARROLL_K916_LAZY_METER"] = "1"
        if self.policy == "X":
            env["CLEARROLL_K916_TRANSIENT"] = "1"
        return super().launch(resources, env)

    def errors(self, a, b):
        check(len(a) == len(b) == FRAME, "frame size")
        hist = (ct.c_uint32 * 256)()
        mae = self.compare(a, b, hist) / (SIZE * 3)
        check(sum(hist) == SIZE, "alpha / histogram")
        return dict(mae=mae, above4=sum(hist[5:]) / SIZE,
                    p99=next(i for i in range(256) if sum(hist[:i+1])*100 >= SIZE*99),
                    peak=max(i for i, count in enumerate(hist) if count))


def acceptable(e):
    return e["mae"] <= .5 and e["above4"] <= .001 and e["p99"] <= 2 and e["peak"] <= 8


def signature(h, post, crop):
    params = h.params.copy()
    params.pop("exposure_baseline_ev")
    return json.dumps([h.counts["opens"], h.session, h.photo, params, post, crop], sort_keys=True)


class Grid:
    def __init__(self, h, n, ref=None):
        check(n in (4, 8, 16) and h.photo == "A" and not h.held, "grid contract")
        h.verify(START)
        self.n = n
        self.source = signature(h, POST, CROP)
        self.knots = []
        for i in range(-n, n+1):
            h.update(i/n, 2400, True)
            f = h.view(POST, CROP)
            if ref:
                check(sample(h, f["slot"]) == ref[f"anchor{i}"]["sample"], "stale grid")
            self.knots.append(h.snapshot(f["slot"]))
            h.release(f["slot"])
        h.update(START["exposure_baseline_ev"], 2400, True)
        h.verify(START)

    def request(self, h, ev, post=POST, crop=CROP):
        if not -1 <= ev <= 1 or self.source != signature(h, post, crop):
            return None
        x = (ev+1)*self.n
        i = min(math.floor(x), 2*self.n-1)
        w = round(256*(x-i))
        target = next(s for s in range(3) if s not in h.held)
        h.state(target, 0, 2)
        base = ct.addressof(ct.c_char.from_buffer(h.mem)) + 64
        h.mix(self.knots[i], self.knots[i+1], base + target*CAP, w)
        h.state(target, 2, 3)
        h.held.add(target)
        h.n += 1
        h.blends += 1
        return dict(slot=target, generation=h.n, photo=h.photo, width=1920)
