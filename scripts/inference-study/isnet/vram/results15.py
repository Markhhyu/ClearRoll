"""Offline DIR-15 admission and crossover replay. No device or provider imports."""
from statistics import median

import api14
import api15
import component10
from iir14 import test_oracle14 as previous
from iir15 import iir15_gpu as gpu
from ladder import HERE, check, read
import replay07
import replay10
import results12
import results13
from test_dir09_oracle import number
import test_oracle15 as independent
from vulkan14 import metrics
import wait15

NS = 10**9
SEALED = (
    ("aa24-1", "unadmitted"), ("aa24-2", "unadmitted"),
    ("life24-1", "stopped"), ("aa24-3", "unadmitted"),
    ("vk512-1", "unadmitted"), ("run15-1", "stopped"),
    ("vk512-2", "passed"), ("api15-1", "stopped"), ("vk1024-1", "stopped"),
)


def references(rows):
    """CPU repetition only. The strip field changes, the algorithm does not."""
    expected = [(side,b) for side in independent.SIDES for b in (96,128,167)]
    check(len(rows) == len(expected), "references")
    count = 0
    for (side,b), (info,words,errors,tail,seams) in zip(expected,rows,strict=True):
        check(info["result"] == "ok" and info["mode"] == "ref", "CPU")
        for value, target in ((info["width"],side), (info["height"],side), (info["strip_rows"],b),
                              (info["words"],3*side*side), (words,3*side*side), (errors,0),
                              (tail,(side-1)%b+1), (seams,(side-1)//b)):
            number(value,target,target,True)
        number(info["reference_ms"], .000001, number(info["total_ms"],.000001,60000))
        count += words
    return count


def integrity(cycles, missing, samples, first, gap_ms, elapsed):
    """Count short periods separately from continuity and the first positive sample.

    New intervals only, in ns. A scheduled wait isn't a lower bound on the
    observed clock. This does not override any archived batch decision.
    """
    number(first, .000001, 1000)
    number(gap_ms, .000001, 1000)
    number(elapsed, .001, 240)
    number(samples, 30, 100000, True)
    check(len(cycles) == samples+len(missing) and missing == sorted(set(missing)), "missing")
    for i in missing:
        number(i, 0, len(cycles)-1, True)
    stamp = 0
    rejected = set(missing)
    points = []
    for i, delta in enumerate(cycles):
        stamp += number(delta, 1, NS, True)
        if i not in rejected:
            points.append(stamp)
    longest = max(b-a for a, b in zip(points, points[1:]))
    check(stamp <= elapsed*NS and points[0] <= first*1e6+len(cycles)
          and longest <= NS and stamp-points[-1] <= NS
          and abs(longest-gap_ms*1e6) <= len(cycles), "continuity")
    return dict(short=sum(t < 79_000_000 for t in cycles), warning=longest > NS//4)


def clocks(p):
    rows = [r["entry"]["sample"] for r in p["data"]["entries"]]
    return [s["aiMs"][0] for s in rows], [s["row"]["gapMs"] for s in rows]


def historical():
    packet = read(HERE/"dir14.json")["aa24-1"]
    results13.evaluate(packet, "aa24", replay10.baseline())
    previous.aa(packet)
    limits = independent.calibration(*clocks(packet))
    check(limits["limits"] == (5937, 4165, 0) and not limits["within_fixed"], "historical seal")
    return packet


def environment(p):
    records = p["data"]["entries"]
    rows = [e["entry"]["sample"]["row"] for e in records]
    sensors = [x for arm in p["checks"] for x in arm["sensors"]]
    def span(values):
        vals = [v for v in values if v is not None]
        return [min(vals), median(vals), max(vals)] if vals else None
    return dict(mhz=span(x[1] for x in sensors), mw=span(x[2] for x in sensors),
                temp=span(x[3] for arm in p["checks"] for x in arm["regular"]),
                first=span(e["entry"]["ready"][0] for e in records),
                external=span(row["extCpuBusyPct"] for row in rows),
                shortest=span(e["diagnostic"]["costs"]["cycle"][0] for e in records),
                longest=span(row["gapMs"] for row in rows),
                seconds=sum(row["elapsedSec"] for row in rows), drained=p["data"]["elapsed"])


def monitors(packet, rows):
    group = packet["data"]
    entries = [dict(entry=dict(sample=dict(row=r))) for r in rows]
    results13.monitors(dict(packet, data=dict(group, entries=entries)), False)
    total = sum(row["checks"][-1][0]/1000+row["sample"]["elapsedSec"] for row in rows)
    check(total-.001*len(rows) <= group["elapsed"] < 900, "drain")


def differences(records):
    """Recompute changes in both directions without averaging away the order."""
    pairs = (("P128","S128"), ("H128","S128"), ("P128","H128"), ("P96","H96"),
             ("P167","P128"))
    def values(r):
        s = r["sample"]
        return (s["peak"], r["local"]/(1<<20), r["submitMs"], r["wallMs"], s["elapsedSec"])
    def one(group):
        by_arm = {r["arm"]: values(r) for r in group}
        return {a+"-"+b: [round(x-y, 6) for x,y in zip(by_arm[a], by_arm[b], strict=True)]
                for a,b in pairs}
    return [one(records[:6]), one(records[6:])]


def tier(packet, side):
    g = packet["data"]
    check(len(packet["boundaries"]) == 12, "readbacks")
    check(g["state"] == "passed" and len(g["entries"]) == g["hosts"] == g["done"] == 12, "complete tier")
    check(set(packet) == {"data","checks","lead","handoff","receipt","binding","boundaries"},
          "tier evidence")
    caps = g["caps"]
    check(g["limit"] == caps["max_compute_shared_memory_size"] >= 32768, "capability")
    records = []
    for i, (item, role) in enumerate(zip(g["entries"], independent.ORDER, strict=True)):
        check(set(item) == {"role","stats","proof","row","storage","exact"} and
              item["role"] == role and item["exact"] is True, "role")
        raw, row = item["stats"], item["row"]
        arm = gpu.arm_definition(role, side, side)
        mode, b = arm["mode"], arm["strip_rows"]
        number(caps["max_storage_buffer_range"], 12*side*side, 2**32-1, True)
        words = 3*side
        tail = (side-1) % b + 1
        seams = [[y, 2*words, words, words] for y in range(b, side, b)]
        check(packet["boundaries"][i] == [words*side, tail, [words]*4+[words*tail], seams],
              "endpoints, tail and seams")
        storage = arm["storage"] if mode == "fused" else "stream"
        check(item["storage"] == storage and gpu._validate_arm_caps(arm, caps)["valid"], "storage")
        if mode == "fused":
            check([b, storage, *item["proof"]] in read(HERE/"compiled13.json"), "storage proof")
        else:
            check(item["proof"] is None, "stream")
        check(gpu.validate_arm_stats(arm, raw, caps)["ok"] and
              all(row[k] == v for k, v in metrics(raw).items()), "metrics")
        component10.validate(row, mode, b)
        independent.stats(raw, side, role, row["wallMs"], row["sample"]["elapsedSec"])
        check(all(row != other["row"] for other in g["entries"][:i]), "duplicate")
        records.append(dict(width=side, arm=role, order="forward" if i < 6 else "reverse", stats=raw, **row))
    monitors(packet, records)
    peaks = gpu.recompute_peak_deltas(records)
    costs = gpu.recompute_fence_drain_cost(records)
    check(peaks["ok"] and costs["ok"], "independent totals")
    return dict(accepted=12, warnings=sum(r["sample"]["gapMs"] > 250 for r in records),
                differences=differences(records),
                gap=max(r["sample"]["gapMs"] for r in records),
                first=max(r["first"] for r in records),
                fence=sum(r["submitMs"] for r in records),
                drain=sum(r["wallMs"] for r in records),
                free=min(r["sample"]["free"] for r in records), seconds=g["elapsed"],
                total=sum(r["sample"]["elapsedSec"] for r in records),
                times=[[r["arm"],r["submitMs"],r["wallMs"],r["sample"]["elapsedSec"],
                        r["sample"]["peak"],r["sample"]["shared"]] for r in records])


def sessions(entry, role, real):
    import infer15
    check(entry["role"] == role and len(entry["arms"]) == 3, "process")
    first = number(entry["first"], .000001, 1000)
    sample = entry["sample"]
    duration = number(sample["elapsedSec"], 14.7, 100)
    number(sample["free"], 1536, sample["preflightFree"], True)
    number(sample["preflightFree"], 4096, entry["checks"][-1][1], True)
    levels = [point[1] for point in entry["checks"]]+[sample["preflightFree"]]
    check(max(levels)-min(levels) <= 256, "admission jitter")
    for key in ("peak", "working"):
        number(sample[key], .001, 6144)
    number(sample["shared"], 0, 2048)
    number(sample["adapters"], 1, 1, True)
    check(sample["acPower"] is True
          and number(sample["extCpuBusyPct"], 0, 40) < 40, "load")
    gap = number(sample["gapMs"], .000001, 1000)
    ticks, calls, extra = entry["coverage"]
    number(ticks, number(sample["samples"], 30, 3000, True), 3000, True)
    number(extra, 8, 8, True)
    number(calls, ticks+10, 2*ticks+9, True)
    spawn, thread = entry["spawn"]
    number(spawn, 1, first*1e6, True)
    number(thread, 0, spawn+32_000_000, True)
    startup = api14.durations(entry["startup"], 6, "L")
    windows = [entry["before"]]
    used = spawn + sum(startup[0])
    rows, threads, seen = [], [], set()
    for i, item in enumerate(entry["arms"]):
        number(item["step"], i, i, True)
        check(item["role"] == role, "order")
        clocks = item["clocks"]
        wall, cpu = (infer15.intervals if real else api15.split)(clocks, role, i)
        check(tuple(clocks) not in seen, "duplicate")
        seen.add(tuple(clocks))
        windows.extend([item["live"], item["after"]])
        if real:
            if role == "S" and i == 0:
                check(item["events"] is None, "premature release")
            else:
                times = [wall[3]]
                create = wall[1]
                if role == "S" and i == 1:
                    base = infer15.intervals(entry["arms"][0]["clocks"], role, 0)[0]
                    times.insert(0, base[3])
                    create = base[1]
                infer15.validate_profile(item["events"], create, times)
        else:
            api14.validate_profile(item["events"], wall[4])
        threads.append([t/1e6 for t in cpu])
        check(wall[-2] >= 1_400_000_000, "live interval")
        used += sum(wall)
        rows.append([x/1e6 for x in (*wall, sum(wall)-wall[-2], sum(cpu))])
    for n, span, local in windows:
        number(n, 5, sample["samples"], True)
        number(span, 550, min(1000,(n-1)*gap+.00001))
        number(local, .000001, sample["peak"])
    check(sum(x[0] for x in windows) <= sample["samples"] and
          used/NS+6+3*1.45 <= duration+.001, "coverage")
    return dict(role=role, rows=rows, threadMs=threads, startup=startup,
                windows=[w[2] for w in windows], first=first, gap=gap, elapsed=duration,
                peak=sample["peak"], shared=sample["shared"], free=sample["free"])


def lead_summary(dense):
    streak = longest = 0
    for _, free, busy, temp, ac, disk, clear, cpu, unlocked in dense:
        if free >= 4096 and busy < 15 and 0 < temp < 85 and ac and disk and clear and cpu < 30 and unlocked:
            streak += 1
            longest = max(streak, longest)
        else:
            streak = 0
    return dict(count=len(dense), seconds=dense[-1][0]/NS,
                minFree=min(p[1] for p in dense),
                gpuMedian=median(p[2] for p in dense), gpuPeak=max(p[2] for p in dense),
                gpuAtLeast15=sum(p[2] >= 15 for p in dense),
                cpuMedian=median(p[7] for p in dense), cpuPeak=max(p[7] for p in dense),
                maxTemp=max(p[3] for p in dense), longest=longest)


def stopped_api(p, state, fields, basic):
    g = p["data"]
    check(state == "eligible" and g["state"] == "stopped" and g["reason"] == "load"
          and g["low"] is None and set(p) == fields|{"site","excluded"}
          and set(g) == basic|{"reason","checks","low"}, "failure")
    check(p["site"] == [["<module>",44],["run",55],["stable",92],["check",77],
                        ["check",54],["check",97],["require",31]], "load site")
    number(g["hosts"], 1, 1, True)
    check(len(p["checks"]) == 2 and len(p["excluded"]) == 1, "excluded process")
    entry, = p["excluded"]
    record = sessions(entry,"F",False)
    results13.monitors(dict(p, checks=p["checks"][:1],
                           data=dict(g, entries=[dict(entry=dict(sample=dict(row=entry)))])), False)
    log = p["checks"][1]
    check(len(g["checks"]) == 2 and log["regular"] == g["checks"]
          and len(log["sensors"]) == 1 and len(log["interim"]) == 20, "prefix")
    first, last = g["checks"]
    check(first[:4] == [570,6136,0,50] and last[:4] == [6154,6171,64,51]
          and 5000 <= last[0]-first[0] <= 7000 and last[2] >= 30, "locked load")
    for point in (first,last):
        check(all(flag is True for flag in point[4:7]) and number(point[7],0,40) < 40,
              "other protection")
    seq, mhz, mw, disk = log["sensors"][0]
    number(seq,1,1,True)
    for n in (mhz,mw,disk):
        number(n,1,2**63,True)
    t = first[0]*10**6-500_000
    for i, (pair,index,stamp,free,fault) in enumerate(log["interim"],1):
        number(pair,1,1,True)
        number(index,i,i,True)
        t = number(stamp,t+1,last[0]*10**6+500_000,True)
        number(free,4096,8192,True)
        check(fault is None, "interim stop")
    return dict(accepted=0, stop="locked load", point=last, excluded=record)


def blocked(p, state):
    g = p["data"]
    basic = {"batch","floor","state","done","hosts","clean","raw","dense"}
    fields = {"data","lead","checks","binding","receipt"}
    if "handoff" in p:
        fields.add("handoff")
        basic.add("points")
    number(g["done"], 0, 0, True)
    if g["batch"] == "api15-1":
        return stopped_api(p, state, fields, basic)
    number(g["hosts"], 0, 0, True)
    if state == "unadmitted":
        check(g["state"] == state and p["checks"] == [], "unadmitted")
        check(set(p) == fields and set(g) == basic, "failed scope")
        dense = "handoff" not in p
        ready, resource = replay10.prior.oracle.screen(g["dense" if dense else "points"], dense,
                                                      4507 if g["floor"] == 4507 else 4608)
        check(not ready, "screen mismatch")
        if not dense:
            resource &= all(x[4] and x[5] and x[6] and x[8] and 0 < x[3] < 85 for x in g["dense"])
        return dict(accepted=0, stop="admission", resource=resource)
    check(set(p) == fields|{"site"} and set(g) == basic|{"reason","checks","low"}
          and g["state"] == "stopped" and p["site"], "stop")
    if g["batch"] == "run15-1":
        check(state == "eligible" and g["reason"] == "jitter"
              and p["site"] == [["<module>",46],["run",56],["admit",120],["require",31]],
              "jitter site")
        points = g["checks"]
        results13.prechecks(points, 4096)
        check(len(p["checks"]) == 1, "single admission")
        log = p["checks"][0]
        check(set(log) == {"regular","interim","sensors"} and points == log["regular"], "checks")
        results13.oracle.sensors(log["sensors"])
        results13.oracle.interim(log["interim"], 4096, stop=None, launches=0, done=0,
                                 retry=False, complete=True, drained=True)
        for pair, _, stamp, _, _ in log["interim"]:
            check(points[pair-1][0]-.5 <= stamp/1e6 <= points[pair][0]+.5, "clock")
        levels = [x[1] for x in points]
        delta = max(levels)-min(levels)
        check(levels == [6045,6109,6003,5808] and g["low"] == min(levels)
              and delta > 256, "jitter")
        return dict(accepted=0, stop="locked jitter", spread=delta)
    check(g["low"] is None, "low")
    if state == "transition":
        check(g["batch"] == "vk1024-1" and p["site"] == [["<module>",39],["screen",146]]
              and g["reason"] == "transition" and g["checks"] == p["checks"] == []
              and len(p["handoff"]["rows"]) == 5 and p["handoff"]["rows"][-1][2] == 60,
              "handoff")
        return dict(accepted=0, stop="handoff", point=p["handoff"]["rows"][-1])
    check(state == "eligible" and g["reason"] == "load" and len(g["checks"]) == 1, "locked admission")
    check(g["batch"] == "life24-1" and g["checks"][0][:4] == [556,6213,34,53] and
          p["site"] == [["<module>",38],["capture",120],["stable",92],["check",77],
                        ["check",54],["check",97],["require",31]], "failure site")
    check(p["checks"] == [dict(regular=g["checks"], interim=[], sensors=[])], "first check")
    ts, free, gpu_load, temp, ac, disk, clear, cpu = g["checks"][0]
    number(ts, 1, 7000, True)
    number(free, g["floor"], 8192, True)
    number(gpu_load, 0, 100, True)
    number(temp, 1, 84, True)
    number(cpu, 0, 100)
    check(ac is disk is clear is True and (gpu_load >= 30 or cpu >= 40), "resource")
    return dict(accepted=0, stop="locked load", point=g["checks"][0])


def accepted(p, key):
    import infer15
    g = p["data"]
    if key.startswith("vk"):
        return tier(p, int(key[2:]))
    real = key == "run15"
    check(real or key == "api15", "scope")
    order = infer15.ORDER if real else api15.ORDER
    check(g["done"] == g["hosts"] == len(g["entries"]) == len(order) and
          (g.get("match") is True if real else "match" not in g), "completion")
    records = [sessions(x, role, real) for x,role in zip(g["entries"], order, strict=True)]
    monitors(p, g["entries"])
    check(len({tuple(a["clocks"]) for e in g["entries"] for a in e["arms"]}) == 3*len(order),
          "duplicate process")
    return dict(accepted=len(records), records=records, elapsed=g["elapsed"],
                warnings=sum(r["gap"] > 250 for r in records))


def replay(bundle):
    check(tuple((k,p["data"]["state"]) for k,p in bundle.items()) == SEALED, "campaign")
    last = 0
    out = {}
    for label, p in bundle.items():
        key, attempt = label.split("-")
        g = p["data"]
        check(g["batch"] == label and g["clean"] is True and g["raw"] is False, "ownership")
        check(p["binding"] == dict(physical=True, logical=True, stable=True, thermal="ceil")
              and all(p["binding"][k] is True for k in ("physical","logical","stable")), "identity")
        request, start, end, code = p["receipt"]
        check(out or request == 0, "origin")
        number(request, last, 10**16, True)
        number(start, request, 10**16, True)
        number(end, start+1, 10**16, True)
        failed = int(g["state"] != "passed")
        number(code, failed, failed, True)
        check(attempt in ("1","2") or label == "aa24-3", "serial")
        if attempt == "2":
            original = key+"-1"
            check(out[original].get("resource") is True
                  and request-bundle[original]["receipt"][2] >= 60*NS, "retry")
        if key.startswith("vk"):
            side = int(key[2:])
            check(side in independent.SIDES, "side")
            if side != 512:
                check(any(k.startswith(f"vk{side//2}-") and v["accepted"] == 12
                          for k,v in out.items()), "promotion")
        host = key in ("life24","aa24")
        number(g["floor"], 4507 if host else 4096, 4507 if host else 4096, True)
        minimum, state = results12.verify_screen(p, 4507 if host else 4608)
        if failed:
            result = blocked(p, state)
            if result["stop"] in ("locked load", "locked jitter"):
                minimum += g["checks"][-1][0]*10**6-500_000
            for excluded in p.get("excluded", []):
                minimum += (excluded["checks"][-1][0]*10**6+
                            round(excluded["sample"]["elapsedSec"]*NS)-10**6)
        else:
            check(state == "eligible", "admission")
            result = accepted(p,key)
            minimum += round(g["elapsed"]*NS)
        check(end-start >= minimum, "receipt duration")
        out[label] = dict(result, lead=lead_summary(g["dense"]), gateSec=(end-start)/NS)
        last = end
    return out


if __name__ == "__main__":
    print("CPU reference words", references(read(HERE/"reference15.json")))
    print("Wait control", wait15.validate(read(HERE/"wait15.json")))
    print("Historical A/A", environment(historical()))
    for label, evaluation in replay(read(HERE/"dir15.json")).items():
        print(label, evaluation)
