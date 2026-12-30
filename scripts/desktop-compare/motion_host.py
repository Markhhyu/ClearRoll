"""A610 native host adapter. No pixel reuse across different recipes."""
import ctypes
from pathlib import Path
from time import perf_counter as now, sleep

from fixture import Host
from stream_host import Engine, SIZES, LOOK, DECODE, CROP, CAP, check, elapsed
from stream_run import POST, FILM, PRINT

END = dict(LOOK, preview_long_edge=2400, print_exposure=PRINT, exposure_baseline_ev=FILM)
START = dict(END, exposure_baseline_ev=.25)


class Motion(Engine):
    def __init__(self, cfg, folder, fast=False):
        super().__init__(cfg, folder)
        self.program = Path(cfg.get("host", self.install/"clearroll-host.exe"))
        self.fast = fast
        self.expand = ctypes.CDLL(str(Path(cfg["expand"]).resolve())).expand
        self.expand.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self.expand.restype = None
        self.parked = None
        self.counts = dict(opens=0, closes=0, expanded=0, changed=0, reused=0)

    def launch(self, resources, env):
        env.pop("CLEARROLL_A610_LIVE_EV", None)
        if self.fast:
            env["CLEARROLL_A610_LIVE_EV"] = "1"
        return Host([str(self.program), "--resources", str(resources)], env=env)

    def close(self):
        if self.session is not None:
            self.counts["closes"] += 1
        super().close()

    def forget(self):
        if self.parked:
            self.call("close", session=self.parked[0])
            self.counts["closes"] += 1
            self.parked = None

    def park(self):
        check(self.session and not self.parked and not self.held, "unavailable editor")
        self.parked = self.session, self.photo, self.params
        self.session, self.photo = None, None

    def acquire(self, photo, look, reuse=False):
        self.close()
        # The three immutable sources have fixed decode options and version.
        # A parked session is never a cached display image. Reapply view params.
        if reuse and self.parked and self.parked[1] == photo and all(
                self.parked[2].get(k) == v for k, v in look.items()):
            self.session, self.photo, self.params = self.parked
            self.parked = None
            self.verify(look)
            self.counts["reused"] += 1
            return dict(reuse=True, hit=False, lookup=0, decode=0)
        r = self.call("open", path=str(self.src[photo]), params=look,
                      process_version=2, decode=DECODE)
        check(r["kind"]=="raw" and r["process_version"]==2 and r["full_resolution"]
              and (r["width"],r["height"])==SIZES[photo], "wrong source")
        self.session, self.photo = r["session"], photo
        self.counts["opens"] += 1
        self.verify(look)
        t = r["timings_ms"]
        return dict(reuse=False, hit=t["prefetch_hit"], lookup=r.get("prefetch_ms",0),
                    decode=t["decode"])

    def prefetch(self, photo=None):
        items = [dict(path=str(self.src[photo]),decode=DECODE)] if photo else []
        return self.call("prefetch", items=items)["queued"]

    def pressure(self):
        return self.call("memory_report")["prefetch"]

    def drain(self):
        self.prefetch()
        t = now()
        while True:
            p = self.pressure()
            if not p["in_flight"] and p["pending"]==0:
                check(not p["cache_entries"] and not p["cache_bytes"], "prefetch cache")
                return p
            check(now()-t<5,"prefetch drain")
            sleep(.002)

    def update(self, ev, edge, echo):
        start = now()
        delta = dict(exposure_baseline_ev=ev)
        if self.params["preview_long_edge"] != edge:
            delta.update(preview_long_edge=edge)
        result = self.call("set_params", session=self.session, delta=delta)
        check(result["invalidated"]=="shoot", "lost shoot invalidation")
        p = result["params"]
        check(all(p.get(k)==v for k,v in delta.items()) and p["exposure_compensation_ev"]==0,
              "exposure not applied")
        self.params = p
        changed = elapsed(start)
        if not echo:
            self.verify(delta)
        self.counts["changed"] += 1
        return changed, elapsed(start)-changed

    def upscale(self, slot):
        # There is only one host producer. While it is quiescent, reserve a
        # different free slot; never overwrite the source or an in-flight view.
        target = next(i for i in range(3) if i not in self.held)
        self.state(target,0,2)
        base = ctypes.addressof(ctypes.c_char.from_buffer(self.mem)) + 64
        self.expand(base + slot*CAP, base + target*CAP)
        self.state(target,2,3)
        self.held.add(target)
        self.release(slot)
        self.counts["expanded"] += 1
        return target

    def view(self, ev, geometry, tier="live", small=False):
        self.n += 1
        seq = self.n
        trace = f"motion-{seq}-{self.photo}"
        width, height = (960,640) if small else (1920,1280)
        check(not small or tier=="live" and self.params["preview_long_edge"]==1200, "tier")
        req = dict(session=self.session, format="rgba8", tier=tier, process_version=2,
                   long_edge=width, generation=seq, trace_id=trace, display="srgb",
                   geometry=geometry, adjustments=dict(enabled=True,exposure=ev))
        header,data = self.host.call("render_view", req)
        check(header.get("ok") and not data and "_shm" in header, header.get("error","pipe fallback"))
        r = header["result"]
        im = r["image"]
        check((r["generation"],r["trace_id"],r["tier"],r["process_version"])==
              (seq,trace,tier,2), "reply generation")
        check((im["width"],im["height"],im["format"],im["row_bytes"],im["color_space"])==
              (width,height,"rgba8",width*4,"sRGB") and
              header["_shm"]["len"]==width*height*4, ("wrong image", im))
        slot = header["_shm"]["slot"]
        self.state(slot,1,3)
        self.held.add(slot)
        self.frames += 1
        start = now()
        if small:
            slot = self.upscale(slot)
        return dict(slot=slot, generation=seq, photo=self.photo, tier=tier, width=width,
                    cached=r["print_cached"], engine=r["timings_ms"]["total"],
                    stages=r["trace_stages_ms"], expand=elapsed(start) if small else 0)

    def finish(self):
        check(not self.parked and not self.held and not self.host.early, "pending work")
        self.close()
        check(self.counts["opens"]==self.counts["closes"], "unclosed sessions")
        return self.drain()
