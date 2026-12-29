"""Separate host-only open dissection. Actual sessions, zero prefetch, no bitmap."""
import json
from time import perf_counter as now
from math import isfinite

from instant_host import Photo, config, guarded, elapsed, check


class Probe(Photo):
    def call(self, method, **kwargs):
        reply = super().call(method, **kwargs)
        if method == "open":
            self.latest = reply["timings_ms"]
        return reply


def main(path, out):
    cfg = config(path)
    out.mkdir()
    rows = []
    for block,order in enumerate(("ABC","BCA","CAB","CBA","ACB","BAC")):
        directory = out/str(block)
        directory.mkdir()
        with Probe(cfg, directory, "D") as h:
            for position,p in enumerate(order):
                t = now()
                h.acquire(p)
                ready = elapsed(t)
                d = h.latest
                raw = d["raw"]
                values = {k:raw[k] for k in ("open","unpack","process","convert","total")}
                check(all(isinstance(v,(int,float)) and isfinite(v) and v>=0 for v in values.values())
                      and 0 < raw["unpack"] <= raw["total"] <= d["decode"]+.1
                      and not d["prefetch_hit"], "unpack")
                rows.append(dict(photo=p, block=block, position=position, acquire=ready,
                                 decode=d["decode"], **values))
            idle = h.finish()
            check(not idle["hits"] and not idle["joins"], "cache")
    check(config(path)==cfg, "source")
    (out/"decode.json").write_text(json.dumps(rows))
    print("PASS", len(rows), "fresh detailed opens")


if __name__ == "__main__":
    guarded(main)
