"""P527 synthetic Vulkan parity. No monitor, input library or pre-existing DNGs."""
import json
from pathlib import Path
import sys

import numpy as np

from instant_nav import _parse
from motion_host import Motion, START, POST, CAP, check
from stream_source import SIZES, create, fingerprint


class EdgeHost(Motion):
    def launch(self, resources, env):
        for name in list(env):
            if name.startswith(("CLEARROLL_P527_", "CLEARROLL_K916_", "SPK_", "SPEKTRAFILM_")):
                env.pop(name)
        env["CLEARROLL_K916_LAZY_METER"] = "1"
        env["CLEARROLL_P527_TRACE"] = "1"
        if self.policy == "N":
            env["CLEARROLL_P527_BATCH"] = "1"
            env["CLEARROLL_P527_TIER"] = "1"
        return super().launch(resources, env)

    def pixels(self, tier, plain):
        # No viewport resampling. Use every native row, including a two-row tail.
        w, h = SIZES[self.photo]
        if tier == "live" and w > 2400:
            w, h = 2400, int(h*(2400/w))
        self.n += 1
        request = dict(session=self.session, process_version=2, generation=self.n,
                       tier=tier, format="rgba16", display="srgb", long_edge=0,
                       no_film=plain, adjustments=dict(enabled=True, exposure=POST))
        reply, data = self.host.call("render_view", request)
        check(reply.get("ok") and not data and "_shm" in reply, "missing shared frame")
        result, lease = reply["result"], reply["_shm"]
        im = result["image"]
        check((result["tier"], result["generation"], result["process_version"]) ==
              (tier, self.n, 2) and not result["print_cached"], "unexpected frame")
        check((im["width"], im["height"], im["format"], im["row_bytes"], im["color_space"]) ==
              (w, h, "rgba16", 8*w, "sRGB") and lease["len"] == w*h*8 <= CAP, "image layout")
        slot = lease["slot"]
        self.state(slot, 1, 3)
        self.held.add(slot)
        try:
            start = 64 + slot*CAP
            pixels = self.mem[start:start+lease["len"]]
            rgba = np.frombuffer(pixels, dtype="<u2").reshape(h, w, 4)
            check(np.ptp(rgba[:, :, 1]) > 0 and np.all(rgba[:, :, 3] == 65535), "blank frame")
            return pixels
        finally:
            self.release(slot)


def run(cfg, out, policy, expected):
    out.mkdir()
    host = EdgeHost(cfg, out, fast=True)
    host.policy = policy
    with host as h:
        for key in SIZES:
            info = h.acquire(key, START)
            check(not info["hit"] and not info["reuse"] and info["decode"] > 0, "warm source")
            # Reuse the tier after a full render as well as on first creation.
            for plain in (False, True):
                for tier in ("live", "full"):
                    pixels = h.pixels(tier, plain)
                    token = key, tier, plain
                    if policy == "D":
                        expected[token] = pixels
                    else:
                        check(pixels == expected.pop(token), ("different RGBA16", token))
            h.verify(START)
        idle = h.finish()
        check(not idle["hits"] and not idle["joins"] and not h.held, "not drained")
    markers = [s for s in host.host.stderr if s.startswith(("P527 rcd ", "P527 open ", "P527 view "))]
    check(len(markers) == 4*len(SIZES) and host.host.stderr.count("K916 lazy meter") == 2*len(SIZES),
          "marker count")
    rows = []
    for i, (w, height) in enumerate(SIZES.values()):
        rcd, opened, live, full = (_parse(markers[4*i+j], name)
                                   for j, name in enumerate(("rcd", "open", "view", "view")))
        group = 4 if policy == "N" else 1
        strips = (height+255)//256
        path = 0 if w <= 2400 else (2 if policy == "N" else 1)
        check(opened["bayer"] == 1 and rcd["group"] == group and rcd["strips"] == strips
              and rcd["flushes"] == (strips+group-1)//group, "RCD strip schedule")
        check((live["live"], live["path"], full["live"], full["path"]) == (1, path, 0, 0),
              "tier path")
        rows.append(dict(policy=policy, width=w, height=height, strips=strips,
                         group=group, flushes=rcd["flushes"], live_path=path))
    return rows


def main(config, out):
    # Never resolve, fingerprint or open any source from the supplied config.
    raw = json.loads(config.read_text(encoding="utf-8-sig"))
    cfg = {k: raw[k] for k in ("atomic", "expand", "install", "host")}
    out.mkdir()
    original, rows = SIZES.copy(), []
    try:
        for width in (2400, 3200):
            for boundary in (256, 1024):
                # Both Motion and stream_source import this same shape map.
                SIZES.update({key: (width, boundary+d) for key, d in zip("ABC", (-2, 0, 2))})
                folder = out/f"w{width}-h{boundary}"
                source = folder/"synthetic"
                create(source)
                cfg["source"] = str(source)
                before = fingerprint(source)
                expected = {}
                for policy in ("D", "N"):
                    rows.extend(run(cfg, folder/policy, policy, expected))
                    check(fingerprint(source) == before, "changed synthetic source")
                check(not expected, "missing comparisons")
    finally:
        SIZES.update(original)
    report = dict(sources=len(rows)//2, equal_rgba16_frames=len(rows)*2, rows=rows)
    (out/"edges.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print("PASS", report["sources"], "DNGs,", report["equal_rgba16_frames"], "equal RGBA16 pairs")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("instant_edges.py SYN_CONFIG FRESH_FOLDER")
    main(*(Path(p).resolve() for p in sys.argv[1:]))
