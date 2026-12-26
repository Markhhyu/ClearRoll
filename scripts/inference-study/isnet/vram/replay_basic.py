"""Use the same gate and arithmetic for the fresh-list path. No system calls."""
import json
from quiet_cont1 import dense
import ladder as L
from ladder import check, number
from quiet_cont1 import quiet
from replay_cont1 import describe, old, oracle


def replay(bundle):
    check(set(bundle) == {"C1-basic01", "C1-basic02"}, "batch ids")
    first = bundle["C1-basic01"]
    check(set(first) == {"batch", "raw", "hosts", "done", "state", "lead", "points",
                         "checks", "pre", "low", "failure", "reason"}, "no survivors")
    check(first["batch"] == "C1-basic01" and first["raw"] is False
          and first["state"] == "stopped" and first["reason"] == "load"
          and first["failure"] == {"stage": "admission"} and first["low"] is None
          and quiet(first["lead"]) == "eligible"
          and old.replay_phase.screen(first["points"], 4096), "startup stop")
    for key in ("done", "hosts"):
        number(first[key], 0, 0, True)
    [(ms, free, gpu, temp, ac, disk, clear, cpu)] = first["checks"]
    number(ms, 0, 900000, True)
    number(free, 4096, 8192, True)
    number(first["pre"], free, free, True)
    number(gpu, 30, 30, True)
    number(temp, 1, 84, True)
    number(cpu, 0, 40)
    check(cpu < 40 and ac is disk is clear is True, "other cause")
    return dict(first=dict(state="stopped", pairs=0, gpu=gpu),
                second=second(bundle["C1-basic02"]))


def second(data):
    check(data["batch"] == "C1-basic02" and data["raw"] is False, "scope")
    number(data["hosts"], 0, 0, True)
    keys = {"batch", "raw", "hosts", "done", "state", "lead"}
    status = quiet(data["lead"])
    if status == "eligible":
        keys.add("dense")
        status = dense(data["dense"])
    if data["state"] == "unadmitted":
        number(data["done"], 0, 0, True)
        if status == "eligible":
            keys.add("points")
            check(not old.replay_phase.screen(data["points"], 4096), "preselection")
        else:
            check(status == "unadmitted", "lead")
        check(set(data) == keys, "scope")
        return dict(pairs=0, renderAllowed=False)
    check(set(data) == keys | {"checks", "pre", "low", "blocks", "cpu", "elapsed",
                               "overhead", "hz", "points", "parity"}, "schema")
    number(data["done"], 16, 16, True)
    check(data["state"] == "complete" and status == "eligible", "incomplete")
    admitted = old.replay_phase.screen(data["points"], 4096)
    oracle.admission(*(data[k] for k in ("points", "checks", "pre", "low", "cpu", "elapsed")))
    check(type(data["overhead"]) is list and len(data["overhead"]) == 16, "timing")
    before, after = data["parity"]
    verdict = oracle.basic_batch(data["blocks"], data["hz"], quiet=status == "eligible",
                                 admitted=admitted, parity_before=before, parity_after=after,
                                 complete=data["state"] == "complete")
    reports = {}
    elapsed = 0
    for i, tag in enumerate(("NB", "BH")):
        blocks = data["blocks"][tag]
        extra = data["overhead"][8*i:8*i+8]
        reports[tag] = describe(tag, dict(data, blocks=blocks, overhead=extra), verdict[tag])
        elapsed += sum(b["rows"][-1][7]+sum(c) for b, c in zip(blocks, extra, strict=True))
    check(elapsed < data["elapsed"], "total duration")
    return dict(verdict, reports=reports)


if __name__ == "__main__":
    print(json.dumps(replay(L.read(L.HERE/"basic_cont1.json")), default=float, indent=2))
