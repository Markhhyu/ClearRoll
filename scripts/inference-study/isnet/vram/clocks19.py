"""Record boundaries without changing launch origin or visibility cutoff."""
from contextlib import contextmanager
from time import perf_counter
from unittest.mock import patch
from ladder import check


@contextmanager
def startup(host, log):
    original, rpc = host.__init__, host.rpc
    item = {}

    def start(h,*args,**kwargs):
        original(h,*args,**kwargs)
        item["constructorMs"] = 1000*(perf_counter()-h.start)
        log.append(item)

    def observe(h,method,**kw):
        reply = rpc(h,method,**kw)
        if method=="hello":
            # open() repeats the handshake on every new image. The first
            # reply is the startup boundary. Keep all original calls intact.
            item.setdefault("helloMs",1000*(perf_counter()-h.start))
        return reply

    with patch.object(host,"__init__",start), patch.object(host,"rpc",observe):
        yield
    check(0 < item["constructorMs"] <= item["helloMs"] < 240000,"startup")
