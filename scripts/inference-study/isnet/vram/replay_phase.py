"""Recompute low-tier D/T contrasts and the separate high-tier decision offline."""
import hashlib
import json
import statistics as stats

import allocation_model
import ladder as L
import phase as p
import target_screen as target
from ladder import check, number

BASE = "55f526f767e3eb68ed7be0aa7062404d6fe83b1c"
PRIOR_SCREEN = "c7df98116ee786b6f8396033ab9e0a3778b671a8b9ca3a19cfc35c21f26c7ab1"
COMMON = {"batch", "required", "points", "state", "hosts", "done", "rawAccess", "clean"}
MIB = 1 << 20


def identity(group, name, floor):
    check(group["batch"] == name and group["rawAccess"] is False and group["clean"] is True, "identity")
    number(group["required"], floor, floor, True)
    number(group["hosts"], 0, 8, True)
    number(group["done"], 0, 4, True)


def screen(points, floor):
    last, streak = 0, 0
    check(type(points) is list and 0 < len(points) <= 37, "screen")
    for i, row in enumerate(points):
        check(last < 180000 and streak < 3 and type(row) is list and len(row) == 9, "window")
        ms, free, gpu, temp, ac, disk, clear, cpu, locks = row
        number(ms, last + (5000 if i else 0), last + 7000, True)
        number(free, 0, 8192, True)
        number(gpu, 0, 100, True)
        number(temp, 0, 150, True)
        number(cpu, 0, 100)
        check(all(type(v) is bool for v in (ac, disk, clear, locks)), "flag")
        ok = free >= floor and gpu < 30 and 0 < temp < 85 and ac and disk and clear and cpu < 40 and locks
        streak = streak + 1 if ok else 0
        last = ms
    check(streak == 3 or last >= 180000, "incomplete")
    return streak == 3


def span(values):
    data = list(values)
    return [round(x, 4) for x in (min(data), stats.median(data), max(data))]


def metrics(sample):
    row = sample["row"]
    return dict(peak=row["peak"], shared=row["shared"], heap=row["heapPeak"],
                export=row["rpcMs"]["export_frame"], render=row["rpcMs"]["render_view"],
                print=row["printMs"], encode=row["encodeMs"], wall=row["elapsedSec"] * 1000)


def windows(samples):
    names = ("inferPeak", "renderPeak", "exportPeak")
    return {key: dict(dedicated=span(s["row"][key] for s in samples),
                      shared=span(s["shared"][i] for s in samples),
                      freeMin=min(s["free"][i] for s in samples))
            for i, key in enumerate(names)}


def fir_coefficients(model):
    """A conditional prediction, never a criterion for retaining a run."""
    if model["sameKernel"] != "FIR":
        return None
    radius = int(3 * model["sameSigma"] + 0.5)
    return 3 * 4 * (2 * radius + 1) + 3 * 4


def summary(samples, dims):
    default = [s for s in samples if s["mode"] == "D"]
    traced = [s for s in samples if s["mode"] == "T"]
    pairs = [sorted(samples[i:i+2], key=lambda s: s["mode"]) for i in range(0, 8, 2)]
    delta = {k: [round(metrics(t)[k] - metrics(d)[k], 4) for d, t in pairs] for k in metrics(default[0])}
    model = allocation_model.frame(*dims)
    stages = {}
    for i, name in enumerate(p.STAGES):
        values = [s["trace"][i] for s in traced]
        stages[name] = {field: [span(v[field][j] / MIB for v in values) for j in range(4)]
                        for field in ("peaks", "begin", "end")}
    rpc_medians = {mode: {k: round(stats.median(s["row"]["rpcMs"][k] for s in arm), 2)
                          for k in arm[0]["row"]["rpcMs"]}
                   for mode, arm in (("D", default), ("T", traced))}
    return dict(pairs=4, delta=delta, rpcMedianMs=rpc_medians,
                default={k: span(metrics(s)[k] for s in default) for k in metrics(default[0])},
                freeMin=min(s["row"]["free"] for s in samples),
                gap=span(s["row"]["gapMs"] for s in samples),
                warnings=sum(s["row"]["gapMs"] > 250 for s in samples),
                windowsD=windows(default), windowsT=windows(traced),
                kernelModel=model["sameKernel"], coefficientBytes=fir_coefficients(model),
                filmMinusModelBytes=[
                    s["trace"][0]["peaks"][1] - model["dirPool"] for s in traced],
                residentPrintMinusFilmBytes=[
                    s["trace"][1]["peaks"][3] - s["trace"][0]["peaks"][3] for s in traced],
                stages=stages)


def group(g, i, floor):
    identity(g, ("phase12", "phase24")[i], floor)
    ready = screen(g["points"], floor)
    if not ready:
        check(set(g) == COMMON and g["state"] == "unadmitted" and g["hosts"] == g["done"] == 0, "stop")
        return 0, dict(state=g["state"], pairs=0)
    if g["state"] == "stopped":
        # Only the pre-launch jitter stop has an evidence schema in this batch.
        # A capture exception label alone cannot substantiate a different stop.
        check(set(g) == COMMON | {"reason", "pre", "checks"} and g["reason"] == "jitter"
              and g["done"] == 0 and g["hosts"] < 8, "stop")
        L.prechecks(g["checks"], floor)
        number(g["pre"], floor, g["checks"][-1][1], True)
        values = [row[1] for row in g["checks"]] + [g["pre"]]
        jitter = max(values) - min(values)
        check(jitter > 256, "jitter")
        return 0, dict(state="stopped", reason="jitter", jitter=jitter, pairs=0, hosts=g["hosts"])
    check(set(g) == COMMON | {"match", "elapsed", "samples"} and g["state"] == "passed"
          and g["hosts"] == 8 and g["done"] == 4 and g["match"] is True, "group")
    samples = g["samples"]
    check(type(samples) is list and len(samples) == len(p.ORDER), "count")
    dims = L.DIMS[i]
    demands = [p.validate(s, mode, dims, floor) for s, mode in zip(samples, p.ORDER)]
    number(g["elapsed"], sum(s["row"]["elapsedSec"] for s in samples), 900)
    check(g["elapsed"] < 900, "deadline")
    for a, b in zip(samples[::2], samples[1::2]):
        p.paired(a, b)
    return max(demands), summary(samples, dims)


def replay(data):
    previous = L.read(L.HERE / "target.json")
    raw = json.dumps(previous, sort_keys=True, separators=(",", ":")).encode()
    check(hashlib.sha256(raw).hexdigest() == PRIOR_SCREEN, "previous screen changed")
    target.replay(previous)
    check(set(data) == {"baseline", "low", "screen"} and data["baseline"] == BASE, "baseline")
    low = data["low"]
    check(type(low) is list and 1 <= len(low) <= 2, "groups")
    d12, first = group(low[0], 0, p.floor12())
    check(len(low) == 1 + int(d12 > 0), "sequence")
    d24, second = group(low[1], 1, p.floor24(d12)) if d12 else (0, dict(state="not-run"))
    high = data["screen"]
    required = max(target.floor(), p.target_floor(d12, d24))
    identity(high, "png-a-03", required)
    check(set(high) == COMMON and high["hosts"] == high["done"] == 0, "screen")
    result = target.evaluate(high["points"], required)
    check(result["state"] == high["state"] != "pending", "decision")
    return dict(phase12=first, phase24=second, screen=result)


if __name__ == "__main__":
    print(json.dumps(replay(L.read(L.HERE / "phase.json")), indent=2))
