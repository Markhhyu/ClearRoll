"""Count successful replies in the isolated host without issuing extra RPCs."""
from contextlib import contextmanager
from time import perf_counter
from unittest.mock import patch

from ladder import check
from test_dir09_oracle import number


def verify(stamps, first, end, row=None, shutdown=0):
    check(len(stamps)==3,"handshake count")
    last = .001
    for ms in stamps:
        last = number(ms,last,end)
    check(first<=stamps[0] and stamps[0]-first<=1000,"first reply")
    check(stamps[0]<stamps[1]<stamps[2],"distinct replies")
    minimum = [2000+3*1450,7*1450,3*1450+shutdown]
    if row is not None:
        for i,trial in enumerate(row["rounds"]):
            minimum[i] += trial["maskMs"]
        minimum[1] += row["viewMs"]+row["exportMs"][0]+row["unload"][0][1]
        minimum[2] += row["unload"][1][1]
    for start,stop,cost in zip(stamps,[*stamps[1:],end],minimum,strict=True):
        check(stop-start+1>=cost,"short interval")


@contextmanager
def replies(host, trace):
    rpc = host.rpc
    times = []
    trace.append(times)

    def record(h,method,**kwargs):
        reply = rpc(h,method,**kwargs)
        if method=="hello":
            times.append((perf_counter()-h.start)*1000)
        return reply

    with patch.object(host,"rpc",record):
        yield
