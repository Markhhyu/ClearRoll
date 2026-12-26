"""Replay offset-only timings. Descriptive arithmetic cannot enable a device."""
import hashlib
import json
from statistics import mean

from quiet_cont1 import quiet
import ladder as L
from ladder import check, number
import replay08 as old
import test_cont1_oracle as oracle

DESIGN = {"C1-low01": "NL", "C1-split01": "NS", "C1-split02": "NS"}
PRIOR = "a9e9b43e9a3bac0d9eb83d0d1d9919d03c0dbed8"


def group(label, data):
    contrast = DESIGN[label]
    check(data["batch"] == label and data["raw"] is False, "identity")
    common = {"batch", "state", "raw", "hosts", "done", "points"}
    number(data["hosts"], 0, 0, True)
    result = dict(state=data["state"], pairs=0, renderAllowed=False)
    if label == "C1-split02":
        common.add("lead")
        if quiet(data["lead"]) == "unadmitted":
            old.replay07.no_entry(dict(data, points=data["lead"]), common-{"points"})
            check("points" not in data, "advanced")
            return result
        check(quiet(data["lead"]) == "eligible", "incomplete lead")
    if label == "C1-split01":
        check(data["state"] == "stopped" and set(data) == common | {
            "failure", "reason", "checks", "pre", "low"}, "sealed admission stop")
        number(data["done"], 0, 0, True)
        check(data["failure"] == {"stage": "admission"} and data["reason"] == "load"
              and old.replay_phase.screen(data["points"], 4096) and data["low"] is None,
              "admission")
        checks = data["checks"]
        check(len(checks) == 3 and data["pre"] == checks[-1][1], "stop point")
        for i, row in enumerate(checks):
            ms, free, gpu, temp, ac, disk, clear, cpu = row
            number(ms, 0, 900000, True)
            if i:
                number(ms-checks[i-1][0], 5000, 7000, True)
            number(free, 4096, 8192, True)
            number(gpu, 0 if i < 2 else 30, 29 if i < 2 else 100, True)
            number(temp, 1, 84, True)
            number(cpu, 0, 40)
            check(ac is disk is clear is True and cpu < 40, "another stop")
        return dict(result, gpu=checks[-1][2], reason=data["reason"])
    if data["state"] == "unadmitted":
        old.replay07.no_entry(data, common-{"points"})
        check(not old.replay_phase.screen(data["points"], 4096), "admitted")
        return result
    if data["state"] == "stopped":
        # A new stop cannot be promoted or silently converted into an empty success.
        raise ValueError("audit the exact failed stage before adding a stopped record")
    check(set(data) == common | {"checks", "pre", "low", "blocks", "cpu", "elapsed",
                                  "overhead", "hz"} and data["state"] == "complete", "scope")
    number(data["done"], 8, 8, True)
    check(old.replay_phase.screen(data["points"], 4096), "screen")
    oracle.admission(*(data[k] for k in ("points", "checks", "pre", "low", "cpu", "elapsed")))
    hz = old.integer(data["hz"], 1, 10**10)
    blocks = data["blocks"]
    decision = oracle.review(contrast, blocks, hz)
    return describe(contrast, data, decision)


def describe(contrast, data, decision):
    hz, blocks = data["hz"], data["blocks"]
    total = 0
    check(type(data["overhead"]) is list and len(data["overhead"]) == 8, "overhead")
    schema = "NI" if contrast in ("NL", "BH") else "PN"
    normalized, latency = [], []
    for block, cost in zip(blocks, data["overhead"], strict=True):
        check(type(cost) is list and len(cost) == 2, "overhead")
        total += sum(old.integer(x) for x in cost) + block["rows"][-1][7]
        # Map schemas only, never pool these arms with the legacy measurements.
        arm = schema[contrast.index(block["arm"])]
        ticks, _ = old.normalized(block["rows"], arm, hz)
        normalized.append(dict(arm=arm, ticks=ticks))
        if block["arm"] == "S":
            calls = [call for row in block["rows"] for call in row[2:4] if call is not None]
            for call, ack in zip(calls, block["acks"], strict=True):
                latency.append((call[1]-call[0]-(ack[2]-ack[1]))/1e6)
    check(total < data["elapsed"], "group time")
    analysis = old.tail08.analyze(normalized, schema)
    for index, key in enumerate("AB"):
        a = analysis["perArm"][key]
        check(a["over250"] == decision["over"][index]
              and a["shortWindows"] == decision["short"][index]
              and a["metrics"]["cycle"]["max"] == float(decision["maxMs"][index]), "mismatch")
        a["arm"] = contrast[index]
    analysis["arms"] = dict(zip("AB", contrast))
    if contrast == "BH":
        for a in analysis["perArm"].values():
            for record in (a["metrics"], a["slowest"]):
                record["queryMs"] = record.pop("createMs")
                record["clearMs"] = record.pop("closeMs")
    load = max(mean(data["cpu"][i-10:i]) for i in range(10, len(data["cpu"])+1))
    return dict(state="complete", pairs=4, renderAllowed=False, decision=decision,
                analysis=analysis, peakCpu=load,
                outsideWorkerMs=old.replay_phase.span(latency) if latency else None)


def replay(bundle):
    content = (L.HERE/"dir08.json").read_text(encoding="utf8").encode()
    check(hashlib.sha1(b"blob %d\0" % len(content) + content).hexdigest() == PRIOR, "old batch")
    old.replay(L.read(L.HERE/"dir08.json"))
    check(type(bundle) is dict and set(bundle) == set(DESIGN), "batches")
    return {label: group(label, bundle[label]) for label in DESIGN}


if __name__ == "__main__":
    print(json.dumps(replay(L.read(L.HERE/"cont1.json")), default=float, allow_nan=False, indent=2))
