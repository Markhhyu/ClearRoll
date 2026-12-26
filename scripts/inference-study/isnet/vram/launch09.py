"""Separate first-use failure from an independently gated deployment check."""
from ladder import check, number
import quiet_cont1
import replay07
import replay_host_cont1 as history


def failed_start(g, label):
    check(set(g) == {"batch", "state", "done", "clean", "raw", "opens", "timing",
                     "points", "dense", "checks", "pre", "low", "reason", "diagnostic"}
          and g["batch"] == label and label in ("coldO", "coldC")
          and g["state"] == "stopped" and g["reason"] == "registration"
          and g["clean"] is True and g["raw"] is False, "cold")
    for key in ("done", "opens"):
        number(g[key], 0, 0, True)
    check(quiet_cont1.dense(g["dense"]) == "eligible", "dense")
    replay07.preselection(g)
    replay07.oracle.validate_prechecks(g["checks"], 4096, g["pre"])
    number(g["low"], 1536, g["pre"], True)
    d = g["diagnostic"]
    replay07.diagnostic(d, False)
    check(d["samplerError"] is None and d["observedOpenMiB"] is None
          and d["calibration"] is None and d["preOpenMinFree"] is None
          and all(d["segments"][k]["missingCause"] == "unreached"
                  for k in replay07.m.STAGES), "scope")
    first, n, span, peak = d["registration"]
    check(first > 1000 and n >= 5 and span >= 550 and 0 < d["gapMs"] <= 250, "window")
    time = g["timing"]
    check(set(time) == {"calls", "marks", "points", "polls"}, "timing")
    m = time["marks"]
    sequence = ("start", "create", "created", "constructed", "init", "check", "checked",
                "thread", "hello", "helloEnd", "registered")
    check(set(m) == {*sequence, "loop"} and m["start"] == 0, "marks")
    last = 0
    for k in sequence:
        number(m[k], last, 240000)
        last = m[k]
    number(m["loop"], m["thread"], m["registered"])
    check(m["created"] > 750 and m["loop"] > 750 and
          m["registered"]-m["helloEnd"] >= 2000, "startup")
    pts, polls = time["points"], time["polls"]
    number(time["calls"], len(polls)+2, 2*len(polls)+1, True)
    j, last = 0, m["loop"]
    for t, positive in polls:
        number(t, last, 240000)
        check(type(positive) is bool, "poll")
        last = t
        if positive:
            check(j < len(pts), "points")
            number(pts[j], t, 240000)
            last = pts[j]
            j += 1
    number(d["preOpenSec"], max(m["registered"], last)/1000, 240)
    win = [p for p in pts if 0 <= m["registered"]-p <= 1000]
    reg = d["segments"]["registration"]
    check(j == len(pts) == reg["samples"] and len(polls)-j == sum(reg["invalid"].values())
          and len(win) == n and abs(win[-1]-win[0]-span) < .00001 and pts[0] == first
          and abs(max(b-a for a, b in zip(pts, pts[1:]))-d["gapMs"]) < .00001, "coverage")
    return dict(accepted=0, spawn=m["created"]-m["create"], first=first, loop=m["loop"])


def deployment(g, label):
    copy = dict(g)
    creation, = copy.pop("creation")
    wall, cpu = creation
    result = history.diagnosis(copy, label)
    number(wall, 1, result["spawn"]*1e6+1, True)
    number(cpu, 0, wall+32000000, True)  # Windows thread accounting ticks
    return dict(result, creationNs=wall, cpuNs=cpu)
