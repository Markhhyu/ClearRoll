"""DIR-12 offline replay. Admit only terminal, independently gated batches."""
from statistics import median
from unittest.mock import patch

import component12
from ladder import HERE, check, number, read, prechecks
import quiet_cont1
import replay07
import replay10
import results11
import screen12
import test_oracle12 as independent


MODES = dict(budget24="budget", budget12="budget", same24="sync",
             cross24="sync", repeat24="sync")
NS = 10**9


def disturbance():
    original = read(HERE/"cost12.json")
    revised = read(HERE/"cost12c.json")
    for blocks, expected in ((original, False), (revised, True)):
        arms = [dict(row, sameClock=True, sameInputs=True, sameQueries=True,
                     protected=True, noLiveIO=True, sameWait=True, complete=True,
                     allPrefixes=True, changed=["record"] if row["role"] == "B" else [],
                     includesPublishReadback=row["role"] == "B") for row in blocks]
        check(independent.disturbance(arms) is expected, "changed verdict")
        try:
            screen12.cost(blocks)
        except ValueError as err:
            check(not expected and str(err) == "perturbation", "failed control")
        else:
            check(expected, "unrevised cost")
    parts = read(HERE/"parts12.json")
    check(len(parts) == 16 and all(len(r) == 7 for r in parts), "parts")
    for r in parts:
        for t in r:
            number(t, 0, NS, True)
    return dict(**screen12.cost(revised), fsyncNs=median(r[2] for r in parts),
                share=median(r[2]/sum(r) for r in parts))


def clocks(row):
    rpc = row["rpcMs"]["export_frame"]
    return [rpc, row["printMs"], row["encodeMs"], rpc-row["printMs"]-row["encodeMs"]]


def order(g, name, demand, repeats):
    dims, _, floor = replay10.settings(name, demand)
    same = name in ("same24", "repeat24")
    sequence = ("D"*4 if repeats is not None else "D"*8) if same else replay10.PLAIN
    check((repeats is not None) == (name == "repeat24"), "repeat group")
    if same:
        check(set(g) == {"batch","state","floor","raw","hosts","done","clean","dense",
                         "points","entries","elapsed","match","float"} and
              g["match"] is True and g["float"] is None, "outputs")
        for n in (g["done"], g["hosts"], len(g["entries"])):
            number(n, len(sequence), len(sequence), True)
        for rec in g["entries"]:
            replay10.source.arm(rec, "D", dims, "sync", floor)
        result = dict(accepted=len(sequence))
    else:
        with patch.dict(replay10.MODES, MODES):
            result = replay10.plain(g, name, demand)
    rows = [rec["entry"]["sample"]["row"] for rec in g["entries"]]
    # Locked prechecks precede Host.start. Add only disjoint intervals,
    # allowing 1 ms for the rounded process clock and truncated admission ms.
    covered = sum(r["elapsedSec"] + r["checks"][-1][0]/1000 for r in rows)
    number(g["elapsed"], covered-.001*len(rows), 900)
    check(g["elapsed"] < 900, "elapsed")
    if repeats is None:
        times = [clocks(r)+[r["elapsedSec"]] for r in rows]
    else:
        times = []
        for row, extra in zip(rows, repeats, strict=True):
            check(set(extra) == {"rpc","print","encode","exact","uncached"} and
                  extra["uncached"] is True and extra["exact"] is True, "second export")
            first = clocks(row)
            rpc, render, encode = [extra[k] for k in ("rpc", "print", "encode")]
            number(rpc, .001, row["elapsedSec"]*1000-first[0])
            number(render, 0, rpc)
            number(encode, 0, rpc)
            times.extend((first, [rpc, render, encode, rpc-render-encode]))
    result["secondMinusFirst"] = [[b-a for a,b in zip(x,y,strict=True)]
                                  for x,y in zip(times[::2], times[1::2], strict=True)]
    if name == "cross24":
        result["diagnosticOnly"] = True
    return result


def verify_screen(packet, high):
    g = packet["data"]
    dense = g["dense"]
    state = quiet_cont1.dense(dense)
    check(state == independent.dense(dense) != "pending" and
          packet["lead"] == dict(rows=dense, state=state), "dense")
    duration = dense[-1][0]
    if state == "unadmitted":
        check("points" not in g and "handoff" not in packet, "extra points")
        return duration, state
    raw = packet["handoff"]["rows"]
    state, count = screen12.transition(raw, high)
    check(state != "pending" and packet["handoff"] == dict(rows=raw, state=state), "transition")
    check(g["points"] == [[t//10**6, *x] for t, *x in raw[:count]], "triplet")
    if state == "eligible":
        independent.handoff(raw[-5:], high)
    return duration + raw[-1][0], state


def cached(packet):
    g, err = packet["data"], packet["fault"]
    check(set(packet) == {"data","fault","failureSite","receipt","lead","handoff"}
          and packet["failureSite"] == [["repeat",25],["export",36],["separate",21],["check",12]],
          "cache check")
    check(set(g) == {"batch","state","floor","raw","hosts","done","clean","dense","points",
                     "checks","pre","low","diagnostic","reason"} and g["batch"] == "repeat24-1"
          and g["reason"] == "repeat-cache" and g["state"] == "stopped", "cache stop")
    number(g["hosts"], 1, 1, True)
    number(g["done"], 0, 0, True)
    prechecks(g["checks"], g["floor"])
    check(independent.stable([p[1] for p in g["checks"]], g["pre"], g["floor"]), "jitter")
    number(g["pre"], g["floor"], g["checks"][-1][1], True)
    number(g["low"], 1536, g["pre"], True)
    d = g["diagnostic"]
    replay07.diagnostic(d, False)
    check(d["samplerError"] is None and d["failedCycle"] is None, "sampler")
    number(d["gapMs"], .001, 1000)
    number(d["preOpenSec"], 2, 240)
    number(d["preOpenMinFree"], g["low"], g["pre"], True)
    first = d["registration"][0]
    number(first, .001, 1000)
    check(err == dict(primary="ValueError", secondary=[], quarantine=False,
                      first=dict(firstMs=first, matched=True, state="on-time",
                                 before={"no-instance":0, "no-positive-local":1})), "fault")
    for k in ("registration","open","mask","beforeView","render","export","released","closed"):
        reached = k not in ("export","released","closed")
        check(d["segments"][k]["missingCause"] == ("none" if reached else "unreached"), "site")


def evaluate(packet, name, demand):
    g = packet["data"]
    fusion = name == "fusion"
    key = "edge12" if fusion else name
    count = 4 if fusion or name == "repeat24" else 8
    _, high, floor = replay10.settings(key, demand)
    number(g["floor"], floor, floor, True)
    launch = {k:v for k,v in packet.items() if k not in ("lead", "handoff", "repeat", "entrance")}
    cache_stop = g.get("reason") == "repeat-cache"
    if cache_stop:
        cached(packet)
    else:
        results11.evidence(launch, name)
    duration, stage = verify_screen(packet, high)
    check(("repeat" in packet) == (name == "repeat24" and g["state"] == "passed"),
          "extra repeat")
    early = replay10.screen(g, key, demand)
    if stage == "unadmitted":
        check(early is not None, "resource")
        out = early
    elif stage == "transition":
        check(early is None and g["state"] == "stopped" and
              set(g) == {"batch","state","floor","done","hosts","raw","clean","dense",
                         "points","checks","reason","pre","low","diagnostic"} and
              g["checks"] == [] and g["pre"] is g["low"] is g["diagnostic"] is None and
              g["reason"] == "transition", "handoff stop")
        for n in (g["done"],g["hosts"]):
            number(n, 0, 0, True)
        out = dict(accepted=0, reason=stage)
    elif g["state"] == "stopped":
        check(early is None, "no lock")
        if cache_stop:
            duration += round(g["diagnostic"]["preOpenSec"]*NS)
            out = dict(accepted=0, hosts=1, reason="repeat-cache")
        else:
            out = results11.rejected(g, "vkSym" if fusion else name, demand, count)
        duration += g["checks"][-1][0]*10**6
    else:
        check(early is None and g["state"] == "passed", "no admission")
        out = (component12.replay(g) if fusion else
               order(g, name, demand, packet.get("repeat")))
        duration += round(g["elapsed"]*NS)
    check(("entrance" in packet) == (g["state"] == "stopped" and g["hosts"] > 0 and not cache_stop),
          "missing admission checks")
    if stage == "eligible":
        first = packet["handoff"]["rows"][-1]
        locked = g.get("checks")
        if "entrance" in packet:
            locked = packet["entrance"]
            prechecks(locked, floor)
            levels = [p[1] for p in locked]
            check(max(levels)-min(levels) <= 256, "entrance jitter")
            duration += locked[-1][0]*10**6
        if out["accepted"]:
            rec = g["entries"][0]
            locked = rec["checks"] if fusion else rec["entry"]["sample"]["row"]["checks"]
        if locked:
            out["transitionDelta"] = [locked[0][i]-first[i] for i in (1,7)]
    return out, duration


def replay(bundle):
    demand = replay10.baseline()
    check(results11.campaign(read(HERE/"dir11.json"))["sync24-1"]["accepted"] == 8, "prior")
    last = 0
    results = {}
    for label, packet in bundle.items():
        name, attempt = label.split("-")
        check(name in (*MODES, "fusion") and attempt in ("1","2") and
              packet["data"]["batch"] == label, "identity")
        request, start, end, rc = packet["receipt"]
        number(request, last, 10**16, True)
        number(start, request, 10**16, True)
        number(end, start+1, 10**16, True)
        number(rc, 0, 1, True)
        check(rc == int(packet["data"]["state"] != "passed"), "exit")
        if attempt == "2":
            first = name+"-1"
            check(results[first].get("retry") and
                  request-bundle[first]["receipt"][2] >= 60*NS, "offset")
        report, duration = evaluate(packet, name, demand)
        check(duration <= end-start, "coverage")
        last = end
        results[label] = report
    return results


def campaign(bundle):
    check(tuple(bundle) == ("budget24-1", "budget12-1", "fusion-1", "same24-1",
                            "cross24-1", "repeat24-1", "fusion-2"), "sequence")
    return replay(bundle)


if __name__ == "__main__":
    print("lead-in", disturbance())
    for label, report in campaign(read(HERE/"dir12.json")).items():
        print(label, report)
