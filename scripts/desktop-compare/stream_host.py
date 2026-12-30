"""Only generated Bayer source IDs and isolated local outputs reach the native host."""
import ctypes
import hashlib
import json
import mmap
from pathlib import Path
import struct
import sys
import threading
from time import perf_counter as clock
from uuid import uuid4

from PIL import Image
import numpy as np

from fixture import BASE, Host, isolated
from stream_source import SIZES, files, fingerprint
from wp3i_verify import tiff16_layout

CAP = 144 * 1024**2
FRAME = 1920 * 1280 * 4
DECODE = dict(raw_mode="headroom", half_size=False, white_balance={"mode": "as_shot"})
LOOK = dict(BASE, preview_long_edge=1920, exposure_compensation_ev=0., exposure_baseline_ev=0.)
CROP = {"crop": dict(x=.0625, y=.125, width=.8, height=.8), "flipH": True}


def check(condition, why):
    if not condition:
        raise ValueError(why)


def elapsed(start):
    return (clock()-start)*1000


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def tiff(path):
    with Image.open(path) as image:
        profile = image.info.get("icc_profile", b"")
        check(len(profile) > 128 and profile[36:40] == b"acsp", "missing ICC")
    with path.open("rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
        width, height, _, _, offsets, counts = tiff16_layout(data)
        check((width, height) == (4800, 3200), ("export size", width, height))
        checksum = hashlib.sha256(profile)
        for offset, count in zip(offsets, counts, strict=True):
            checksum.update(data[offset:offset+count])
        return checksum.hexdigest()


class Engine:
    def __init__(self, config, folder):
        self.src = files(Path(config["source"]))
        self.install = Path(config["install"])
        self.out = folder
        self.mapping = "Local\\ClearRoll-shm-" + uuid4().hex
        self.mem = mmap.mmap(-1, 64+3*CAP, tagname=self.mapping)
        struct.pack_into("<4I", self.mem, 0, 0x53504B53, 1, 3, CAP)
        self.cas = ctypes.CDLL(str(Path(config["atomic"]).resolve())).change
        self.cas.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32]
        self.cas.restype = ctypes.c_bool
        self.held = set()
        self.n, self.frames, self.fallback = 0, 0, 0
        self.session, self.photo = None, None

    def launch(self, resources, env):
        return Host([str(self.install/"clearroll-host.exe"), "--resources", str(resources)], env=env)

    def __enter__(self):
        resources = self.install/"host/engine"
        env = isolated(self.out/"host-profile")
        env["CLEARROLL_SHM_NAME"] = self.mapping
        self.host = self.launch(resources, env)
        self.guard = threading.Timer(235, self.host.p.kill)
        self.guard.start()
        try:
            self.hello = self.call("hello")
            h = self.hello
            b = h["backend"]
            check(b["available"] and b["api"] == "vulkan" and b["render_core"] == "native-vulkan"
                  and "NVIDIA" in b["device_name"] and h["host_version"] == "0.1.0+v4.1.0"
                  and Path(h["resources_dir"]).resolve() == resources.resolve()
                  and 2 in h["process_versions"] and h["capabilities"]
                  and {"render_view", "export_frame", "set_params"} <= set(h["methods"]), "host mismatch")
            return self
        except BaseException:
            self.stop()
            raise

    def stop(self):
        self.guard.cancel()
        if self.host.p.poll() is None:
            self.host.p.kill()
            self.host.p.wait(timeout=8)
        self.mem.close()

    def __exit__(self, kind, exc, tb):
        try:
            if kind is None:
                self.close()
                check(not self.held and self.mem[16:28] == bytes(12), "leaked slot")
                self.host.call("shutdown")
                check(self.host.p.wait(timeout=8)==0, "host exit")
        finally:
            self.stop()

    def call(self, method, **args):
        h, data = self.host.call(method, args)
        check(h.get("ok") and not data and "_shm" not in h, (method,h.get("error")))
        return h["result"]

    def open(self, photo, look):
        self.close()
        a = self.call("open", path=str(self.src[photo]), params=look, process_version=2, decode=DECODE)
        check(a["kind"]=="raw" and a["process_version"]==2 and
              (a["width"],a["height"])==SIZES[photo], ("source", a["width"],a["height"]))
        self.session, self.photo = a["session"], photo
        self.verify(look)

    def close(self):
        if self.session is not None:
            self.call("close", session=self.session)
            self.session, self.photo = None, None

    def verify(self, look):
        params = self.call("get_params", session=self.session)["params"]
        check(all(params.get(k)==v for k,v in look.items()), ("parameter mismatch",look))
        self.params = params

    def change(self, delta):
        self.call("set_params", session=self.session, delta=delta)
        self.verify(delta)

    def state(self, slot, before, after):
        check(type(slot) is int and 0<=slot<3, "slot range")
        word = ctypes.c_uint32.from_buffer(self.mem, 16+4*slot)
        check(self.cas(ctypes.addressof(word), before, after), ("bad slot",slot,before,word.value))

    def release(self, slot):
        check(slot in self.held, "double release")
        self.state(slot, 3, 0)
        self.held.remove(slot)

    def snapshot(self, slot):
        check(slot in self.held, "unleased read")
        off = 64 + slot*CAP
        return self.mem[off:off+FRAME]

    def render(self, ev, geometry, tier="live", allow_pipe=False):
        self.n += 1
        trace = f"img-{self.photo}-{self.n}"
        req = dict(session=self.session, format="rgba8", tier=tier, process_version=2,
                   long_edge=1920,
                   generation=self.n, trace_id=trace, display="srgb", geometry=geometry,
                   adjustments=dict(enabled=True, exposure=ev))
        h, data = self.host.call("render_view", req)
        check(h.get("ok"), h.get("error"))
        r = h["result"]
        im = r["image"]
        check((r["generation"],r["trace_id"],r["tier"],r["process_version"])==(self.n,trace,tier,2),
              "stale or wrong render")
        check((im["width"],im["height"],im["format"],im["row_bytes"],im["color_space"])
              ==(1920,1280,"rgba8",7680,"sRGB"), ("frame format",im))
        if "_shm" not in h:
            check(allow_pipe and len(data)==FRAME, ("unexpected inline payload",len(data)))
            self.fallback += 1
            return dict(inline=digest(data))
        slot = h["_shm"]["slot"]
        check(not data and h["_shm"]["len"]==FRAME, "wrong payload")
        self.state(slot,1,3)
        self.held.add(slot)
        self.frames += 1
        return dict(slot=slot, generation=self.n, photo=self.photo, ev=ev, tier=tier,
                    engine=r["timings_ms"]["total"], cached=r["print_cached"])

    def export(self, dest, ev, detached=False):
        check(self.photo=="A" and not dest.exists(), "export target")
        src = dict(source_path=str(self.src["A"])) if detached else dict(session=self.session)
        self.call("export_frame", **src, path=str(dest), params=self.params, process_version=2,
                  decode=DECODE, adjustments=dict(enabled=True, exposure=ev), geometry=CROP,
                  format="tiff16", color_space="sRGB", long_edge=0, overwrite=False)
        check(dest.is_file(), "missing export")


def preflight(cfg, folder):
    folder.mkdir(parents=True)
    inputs = Path(cfg["source"])
    check(fingerprint(inputs)==json.loads((inputs/"source.json").read_text()), "source")
    with Engine(cfg,folder) as h:
        print(h.hello["host_version"],h.hello["backend"], flush=True)
        start = clock()
        h.open("A", LOOK)
        print("open", elapsed(start), flush=True)
        h.change(dict(exposure_baseline_ev=.25, print_exposure=1.12, preview_long_edge=2400))
        slots = [h.render(v, CROP)["slot"] for v in [-.5,0,.5]]
        original = [digest(h.snapshot(slot)) for slot in slots]
        check(len(set(original))==3,"no exposure response")
        check(h.render(0,CROP,allow_pipe=True)["inline"]==original[1],"missing pipe fallback")
        check(original==[digest(h.snapshot(s)) for s in slots],"lease overwritten")
        h.release(slots[1])
        again = h.render(0,CROP)["slot"]
        check(again==slots[1] and digest(h.snapshot(again))==original[1], "reuse mismatch")
        for slot in slots:
            h.release(slot)
        print("3 leases, inline fallback and recovery OK",flush=True)
        r = h.render(.5,CROP,"full")
        print("full",r,flush=True)
        h.release(r["slot"])
        dest = folder/"A.tif"
        h.export(dest,.5)
        locked = tiff(dest)
        print("full TIFF verified",flush=True)
        h.export(folder/"detached.tif",.5,True)
        check(tiff(folder/"detached.tif")==locked, "detached mismatch")
        for name in "BCA":
            start = clock()
            h.open(name,LOOK)
            r = h.render(.5,{})
            h.release(r["slot"])
            print(name, elapsed(start),r,flush=True)
    check(fingerprint(inputs)==json.loads((inputs/"source.json").read_text()), "source changed")
    print("PASS")


if __name__=="__main__":
    preflight(json.loads(Path(sys.argv[1]).read_text()), Path(sys.argv[2]).resolve())
