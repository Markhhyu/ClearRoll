"""P527 private endpoint. Only isolated aliases are passed to the local host."""
import ctypes as ct
import hashlib
import json
import math
import mmap
from pathlib import Path
import sys

from exact_host import Exact, CAP, FRAME, START, POST, END, INPUT, check
from motion_probe import ident, sample
from stream_host import DECODE, Image, tiff16_layout, digest, elapsed

SLOTS = tuple(range(-4, 5))


def config(path):
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    src = Path(cfg["source"])
    before = json.loads((src.parent/"copies.json").read_text())
    check(set(before) == set("ABC") and len(set(before.values())) == 3, "distinct")
    for key in "ABC":
        file = src/(key+".arw")
        check(file.resolve().parent == src.resolve() and not file.is_symlink(), "copy")
        with file.open("rb") as stream:
            check(hashlib.file_digest(stream, "sha256").hexdigest() == before[key], "changed")
    return cfg


def guarded(main):
    try:
        main(*(Path(s).resolve() for s in sys.argv[1:]))
    except Exception as exc:
        # Avoid echoing native stderr, paths, source metadata or pixel values.
        tb = exc.__traceback__
        frames = []
        while tb:
            frames.append((tb.tb_frame.f_code.co_name, tb.tb_lineno))
            tb = tb.tb_next
        print("STOP", type(exc).__name__, frames[-6:], flush=True)
        sys.exit(2)


def geometry(w, h):
    # Same crop at both resolutions. Account for truncation, then lround.
    check(w >= h and w > 2400, "landscape only")
    def iround(v):
        return math.floor(v+.5)
    for j in range(1000):
        a = min(.98, 1.47*h/w) - j*.0001
        b = a*w/(1.5*h)
        def valid(x, y):
            u, v = iround(x*a), iround(y*b)
            return u >= 1920 and iround(1920*v/u) == 1280
        if valid(w, h) and valid(2400, int(h*(2400/w))):
            return dict(crop=dict(x=(1-a)/2, y=(1-b)/2, width=a, height=b))
    raise ValueError("crop")


def bracket(ev, scale=4):
    if not -1 <= ev <= 1:
        return None
    x = ev*scale
    return math.floor(x), math.ceil(x), round(256*(x-math.floor(x)))


class Photo(Exact):
    def __init__(self, cfg, out, policy):
        super().__init__(cfg, out, policy)
        self.src = {p: Path(cfg["source"])/(p+".arw") for p in "ABC"}
        self.geom = {}
        self.shapes = {}
        self.fast = policy != "O"

    def launch(self, resources, env):
        for k in list(env):
            if k.startswith(("SPEKTRAFILM_", "SPK_", "CLEARROLL_P527_", "CLEARROLL_K916_")):
                env.pop(k)
        if self.policy in "PKI":
            env["CLEARROLL_P527_PRINT"] = "1"
        if self.policy in "DBTN":
            env["CLEARROLL_K916_LAZY_METER"] = "1"
            env["CLEARROLL_P527_TRACE"] = "1"
        if self.policy in "BN":
            env["CLEARROLL_P527_BATCH"] = "1"
        if self.policy in "TN":
            env["CLEARROLL_P527_TIER"] = "1"
        return super().launch(resources, env)

    def acquire(self, photo, look=START):
        self.close()
        r = self.call("open", path=str(self.src[photo]), params=look, process_version=2, decode=DECODE)
        check(r["kind"] == "raw" and r["process_version"] == 2 and r["full_resolution"],
              "not full RAW")
        w, h = r["width"], r["height"]
        check(self.shapes.setdefault(photo, (w, h)) == (w, h), "dimensions")
        self.geom[photo] = geometry(w, h)
        self.session, self.photo = r["session"], photo
        self.counts["opens"] += 1
        self.verify(look)
        t = r["timings_ms"]
        check(not t["prefetch_hit"], "unexpected hit")
        return dict(reuse=False, hit=False, lookup=r.get("prefetch_ms", 0), decode=t["decode"])

    def frame(self, tier="live"):
        return self.view(POST, self.geom[self.photo], tier)

    def save(self, dest, detached=False):
        src = dict(source_path=str(self.src[self.photo])) if detached else dict(session=self.session)
        self.call("export_frame", **src, path=str(dest), params=self.params, process_version=2,
                  decode=DECODE, adjustments=dict(enabled=True, exposure=POST),
                  geometry=self.geom[self.photo], format="tiff16", color_space="sRGB",
                  long_edge=0, overwrite=False)

    def blend(self, knots, ev, scale=4):
        lo, hi, weight = bracket(ev, scale)
        a, b = knots[lo], knots[hi]
        check(len(a) == len(b) == FRAME, "plane")
        slot = next(i for i in range(3) if i not in self.held)
        self.state(slot, 0, 2)
        offset = ct.addressof(ct.c_char.from_buffer(self.mem)) + 64 + slot*CAP
        self.mix(a, b, offset, weight)
        self.state(slot, 2, 3)
        self.held.add(slot)
        self.n += 1
        self.blends += 1
        return dict(slot=slot, photo=self.photo, generation=self.n)


def tiff_id(path):
    with Image.open(path) as image:
        profile = image.info["icc_profile"]
        check(len(profile) > 128 and profile[36:40] == b"acsp", "ICC")
    with path.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        w,h,_,_,offsets,counts = tiff16_layout(data)
        check(w > 4000 and h > 2500, "export resolution")
        result = hashlib.sha256(profile)
        for offset,count in zip(offsets, counts, strict=True):
            result.update(data[offset:offset+count])
        return [w,h,result.hexdigest()]
