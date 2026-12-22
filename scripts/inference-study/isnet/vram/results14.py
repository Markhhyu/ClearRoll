"""Offline replay of the synthetic DIR-14 batches. No device imports on the hot path."""
from statistics import median

import api14
import component10
from iir14 import iir14_gpu, test_oracle14 as witness
from ladder import HERE, check, read
from test_dir09_oracle import number
import launch09
import replay07
import replay10
import results12
import results13
import vulkan14

NS = 10**9
ORDER = "ABBABAAB"


def disturbance(packet):
    rows, hz = packet["rows"], number(packet["hz"], 1, 10**10, True)
    costs, detailed = [], []
    for role, row in zip(ORDER, rows, strict=True):
        check(row["role"] == role, "control order")
        times = row["ns"]
        costs.append(times)
        if role == "A":
            check(not row["detail"], "control")
            continue
        for total, (parts, counts) in zip(times, row["detail"], strict=True):
            check(len(parts) == len(counts) == 3, "parts")
            for wall, cpu in parts:
                number(wall, 0, total, True)
                number(cpu, 0, wall+32_000_000, True)
            for tick in counts:
                number(tick, 0, hz, True)
            check(sum(x for x, _ in parts) <= total and
                  NS*sum(counts) <= (parts[0][0]+2000)*hz, "bracket")
            detailed.append([n/1e6 for part in parts for n in part] +
                            [tick*1000/hz for tick in counts])
    result = witness.disturbance(ORDER, costs, [max(r) for r in costs], samples=16)
    check(result["stable"], "no-render prerequisite")
    fields = ("enumerate", "enumerateThread", "free", "freeThread", "pdh", "pdhThread",
              "query", "inspect", "clear")
    result["detailMs"] = {key: (median(column), max(column))
                          for key, column in zip(fields, zip(*detailed), strict=True)}
    return result


def first(packet):
    data = packet["data"]
    check(data["hosts"] == 1 and data["floor"] == 4096 and data["batch"] == "bind14-1", "first")
    record = {k: v for k, v in data.items() if k not in ("floor", "hosts")}
    result = launch09.failed_start(dict(record, batch="coldO"), "coldO")
    fault = packet["fault"]
    check(fault == dict(primary="RuntimeError", secondary=[], quarantine=False,
                        first=dict(firstMs=result["first"], matched=True, state="late",
                                   before={"no-instance": 0, "no-positive-local": 1})), "fault")
    results13.monitors(packet, True)
    return result


def transition(packet):
    data = packet["data"]
    check(set(data) == {"batch", "state", "floor", "done", "hosts", "raw", "opens", "timing",
                        "dense", "points", "reason", "checks", "pre", "low", "diagnostic", "clean"},
          "unstarted")
    check(data["state"] == "stopped" and data["reason"] == "transition" and
          data["done"] == data["hosts"] == 0 and packet["checks"] == data["checks"] == []
          and data["diagnostic"] is data["low"] is data["pre"] is None, "transition")
    check(packet["fault"] == dict(primary="RuntimeError", secondary=[], quarantine=False,
                                  first=None), "fault")
    if data["batch"] == "reg14-1":
        check(data["opens"] == 0 and data["timing"] == {}, "no launch")
    return dict(accepted=0, reason="transition", last=packet["handoff"]["rows"][-1])


def small(packet):
    data = packet["data"]
    check(set(packet) == {"data", "receipt", "handoff", "lead", "checks", "binding"}
          and set(data) == {"batch", "state", "floor", "done", "hosts", "raw", "dense",
                            "points", "elapsed", "entries", "limit", "clean"}, "shape")
    check(data["state"] == "passed" and data["hosts"] == data["done"] == 12, "Vulkan")
    limit = number(data["limit"], 32768, 2**32-1, True)
    arms = iir14_gpu.arm_definitions()
    rows, times = [], []
    for item, arm in zip(data["entries"], arms + arms[::-1], strict=True):
        check(set(item) == {"row", "stats", "exact", "storage", "proof"}, "fields")
        row, raw = item["row"], item["stats"]
        b, mode = arm["strip_rows"], arm["mode"]
        storage = arm["storage"] if mode == "fused" else "stream"
        check(item["exact"] is True and item["storage"] == storage, "order")
        proof = item["proof"]
        if mode == "fused":
            check([b, storage, *proof] in read(HERE/"compiled13.json"), "declaration")
        else:
            check(proof is None, "baseline")
        witness.declaration(b, storage, limit=limit, stride=b if storage == "shared" else None,
                            spirv=tuple(proof[:2]) if proof else None)
        check(iir14_gpu.validate_arm_stats(arm, raw)["ok"], "stats")
        check(all(row[k] == v for k, v in vulkan14.metrics(raw).items()), "metrics")
        component10.validate(row, mode, b)
        times.append(witness.stats(raw, b, storage, row["wallMs"], row["sample"]["elapsedSec"]))
        check(all(row != prev["entry"]["sample"]["row"] for prev in rows), "duplicate")
        rows.append(dict(entry=dict(sample=dict(row=row))))
    results13.monitors(dict(packet, data=dict(data, entries=rows)), False)
    total = sum(t[2]+e["row"]["checks"][-1][0]/1000
                for t, e in zip(times, data["entries"], strict=True))
    number(data["elapsed"], total-.012, 900)
    check(data["elapsed"] < 900, "deadline")
    return dict(accepted=len(rows), times=times, elapsed=data["elapsed"])


def cycle_stop(packet):
    data = packet["data"]
    check(set(data) == {"batch", "state", "floor", "done", "hosts", "raw", "dense", "points",
                        "reason", "checks", "pre", "low", "diagnostic", "clean"}, "failed observation")
    check(packet["site"] == [["<module>",108],["validate_observation",86],
                             ["trace",36],["number",17],["check",12]], "site")
    check(data["reason"] == "other" and data["hosts"] == 1 and data["done"] == 0
          and "entries" not in data and "observe" not in packet, "scope")
    d = data["diagnostic"]
    replay07.diagnostic(d, True)
    check(d["costs"]["cycle"][0] < 79 and d["samplerError"] is None, "short cycle")
    check(packet["fault"] == dict(primary="ValueError", secondary=[], quarantine=False,
          first=dict(matched=True, firstMs=d["registration"][0], state="on-time",
                     before={"no-instance": 0, "no-positive-local": 1})), "snapshot")
    replay07.oracle.validate_prechecks(data["checks"], data["floor"], data["pre"])
    number(data["low"], 1536, data["pre"], True)
    results13.monitors(packet, True)
    return dict(accepted=0, cycle=d["costs"]["cycle"], gap=d["gapMs"])


def late(packet):
    data = packet["data"]
    check(set(packet) == {"binding", "data", "fault", "lead", "handoff", "receipt", "checks"}
          and set(data) == {"batch", "state", "floor", "done", "hosts", "raw", "dense",
                            "points", "reason", "checks", "pre", "low", "diagnostic", "clean"}
          and data["reason"] == "registration" and data["hosts"] == 1 and data["done"] == 0,
          "failed registration")
    diag = data["diagnostic"]
    replay07.diagnostic(diag, False)
    first, count, span, _ = diag["registration"]
    check(first > 1000 and count >= 5 and span >= 550 and diag["gapMs"] <= 250
          and diag["samplerError"] is None and diag["observedOpenMiB"] is None
          and all(diag["segments"][k]["missingCause"] == "unreached" for k in replay07.m.STAGES),
          "pre-open")
    check(packet["fault"] == dict(primary="RuntimeError", secondary=[], quarantine=False,
          first=dict(matched=True, firstMs=first, state="late",
                     before={"no-instance": 0, "no-positive-local": 1})), "first")
    replay07.oracle.validate_prechecks(data["checks"], data["floor"], data["pre"])
    number(data["low"], 1536, data["pre"], True)
    results13.monitors(packet, True)
    return dict(accepted=0, firstMs=first, gapMs=diag["gapMs"])

def direct(packet):
    data = packet["data"]
    check(set(data) == {"batch", "state", "floor", "done", "hosts", "raw", "timing", "dense",
                        "points", "elapsed", "clean", "checks", "low", "pre"}
          and data["done"] == data["hosts"] == 1, "single process")
    results13.monitors(packet, True)
    replay07.oracle.validate_prechecks(data["checks"], 4096, data["pre"])
    t = data["timing"]
    check(set(t) == {"spawn", "startup", "first", "before", "arms", "after", "sample",
                     "coverage"}, "timeline")
    s = t["sample"]
    check(s["preflightFree"] == data["pre"] and s["free"] == data["low"]
          and s["adapters"] == 1 and s["acPower"] is True, "protection")
    number(s["free"], 1536, s["preflightFree"], True)
    for k in ("peak", "working"):
        number(s[k], .001, 6144)
    number(s["shared"], 0, 2048)
    number(s["extCpuBusyPct"], 0, 40)
    check(s["extCpuBusyPct"] < 40, "load")
    count = number(s["samples"], 30, 3000, True)
    gap = number(s["gapMs"], .001, 1000)
    duration = number(s["elapsedSec"], 7.45, 100)
    ticks, calls, extra = t["coverage"]
    number(ticks, count, 3000, True)
    number(extra, 18, 18, True)
    number(calls, ticks+2+extra, 2*ticks+1+extra, True)
    for n, span in (t["before"], t["after"]):
        number(n, 5, count, True)
        number(span, 550, min(1000, (n-1)*gap+.0001))
    check(t["before"][0]+t["after"][0] <= count, "windows")
    first_ms = number(t["first"], .001, 1000)
    spawn, cpu = t["spawn"]
    number(spawn, 1, first_ms*1e6, True)
    number(cpu, 0, spawn+32_000_000, True)
    initial = api14.durations(t["startup"], 5, "L")
    lower = spawn + sum(initial[0])
    records = []
    seen = set()
    for role, item in zip(api14.ORDER, t["arms"], strict=True):
        check(set(item) == {"role", "clocks", "events"} and item["role"] == role, "arm")
        wall, thread = api14.durations(item["clocks"], 8, role)
        signature = tuple(item["clocks"])
        check(signature not in seen, "duplicate session")
        seen.add(signature)
        api14.validate_profile(item["events"], wall[3])
        lower += sum(wall)
        # The parent holds the release permit between marks 5 and 6.
        records.append([v/1e6 for v in [*wall, wall[2]+wall[3], sum(wall), sum(wall)-wall[5],
                                        thread[3], sum(thread)]] +
                       [event[1]/1000 for event in item["events"]])
    check(lower/NS+7.45 <= duration+.001 and
          duration+data["checks"][-1][0]/1000-.001 <= data["elapsed"] < 900, "drain")
    fields = ("options", "append", "input", "create", "endProfile", "permit", "release",
              "inputCreate", "all", "withoutPermit", "createThread", "allThread",
              "loading", "initialization")
    deltas = results13.differences(records, results13.PAIRS)
    return dict(startup=initial, first=first_ms, wall=duration, warning=gap > 250, causal=False,
                ms={k: dict(values=r, laterMedian=median(r[1:]), memoryMinusFile=delta,
                            medianDelta=median(delta))
                    for k, r, delta in zip(fields, zip(*records), zip(*deltas), strict=True)})


def evaluate(packet, key, demand):
    data = packet["data"]
    fields = {"binding", "data", "receipt", "handoff", "lead", "checks"}
    if data["state"] == "stopped":
        fields.add("fault")
    if key == "observe24":
        fields.add("site")
    if key == "aa24":
        fields.update(("registered", "notes"))
    check(set(packet) == fields, "packet")
    check(packet["binding"] == dict(physical=True, logical=True, stable=True, thermal="ceil")
          and all(packet["binding"][k] is True for k in ("physical", "logical", "stable")), "identity")
    floor = 4096 if key in ("bind14", "reg14", "vk14", "api14") else 4507
    number(data["floor"], floor, floor, True)
    check(data["raw"] is False and data["clean"] is True, "scope")
    duration, state = results12.verify_screen(packet, 4608 if key in ("vk14", "api14") else floor)
    check((key == "reg14") == (state == "transition"), "handoff")
    if state == "transition":
        return transition(packet), duration
    check(state == "eligible", "admission")
    if key == "bind14":
        result = first(packet)
        duration += round((data["checks"][-1][0]+data["timing"]["marks"]["registered"])*1e6)
    elif key in ("vk14", "api14"):
        result = small(packet) if key == "vk14" else direct(packet)
        duration += round(data["elapsed"]*NS)
    elif key == "graph24":
        result = late(packet)
        duration += round((data["checks"][-1][0]/1000+data["diagnostic"]["preOpenSec"])*NS)
    elif key == "aa24":
        results13.evaluate(packet, key, demand)
        result = witness.aa(packet)
        duration += round(data["elapsed"]*NS)
    else:
        check(key == "observe24", "scope")
        result = cycle_stop(packet)
        duration += round((data["checks"][-1][0]/1000+data["diagnostic"]["preOpenSec"])*NS)
    return result, duration


def replay(bundle):
    expected = {"aa24-1": "passed", "bind14-1": "stopped", "reg14-1": "stopped",
                "vk14-1": "passed", "graph24-1": "stopped", "observe24-1": "stopped",
                "api14-1": "passed"}
    check(tuple(bundle) == tuple(expected), "campaign labels")
    output = {}
    last = 0
    demand = replay10.baseline()
    for label, packet in bundle.items():
        g = packet["data"]
        check(g["state"] == expected[label], "terminal state")
        request, start, end, code = packet["receipt"]
        number(request, last, 10**16, True)
        number(start, request, 10**16, True)
        number(end, start+1, 10**16, True)
        number(code, 0, 1, True)
        check(code == int(g["state"] != "passed") and label == g["batch"], "receipt")
        result, minimum = evaluate(packet, label.split("-")[0], demand)
        check(end-start >= minimum, "elapsed")
        output[label] = result
        last = end
    return output


if __name__ == "__main__":
    print("No-render observation cost", disturbance(read(HERE/"dry14.json")))
    for name, result in replay(read(HERE/"dir14.json")).items():
        print(name, result)
