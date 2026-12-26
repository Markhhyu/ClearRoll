"""Observe the original quiet-window policy with a second timing trace."""
from time import monotonic_ns, sleep, thread_time_ns

import admit18
from ladder import check


def screen(floor, trace, safety, system, diagnostic, ownership):
    scan = trace["scan"]
    rows = scan["quiet"] = []
    clocks = trace["clocks"] = []
    origin = monotonic_ns()

    def now():
        return monotonic_ns()-origin

    while True:
        t = dict(plan=0, sleepStart=0, wake=0)
        if rows:
            t.update(plan=550000000, sleepStart=now())
            sleep(.55)
            t["wake"] = now()
        t["lockStart"] = now()
        safety()
        t["lockEnd"] = now()
        t["readStart"] = now()
        cpu = thread_time_ns()
        val = system()
        t["readThread"] = thread_time_ns()-cpu
        t["readEnd"] = now()
        check(0<val[2]<85 and all(val[3:6]) and val[0]>=1536,"hardware")
        t["diagStart"] = now()
        diagnostic("quiet",val)
        t["diagEnd"] = now()
        held = ownership()
        rows.append([now(),*val,held])
        clocks.append(t)
        state = admit18.window(rows,floor)
        if state!="pending":
            return state
