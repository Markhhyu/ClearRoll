"""Compute descriptive timing contrasts without admitting partial groups."""
from statistics import median
import ladder as L
import factors10 as f
from results09c1 import diagnostic_summary


def timing(record, again=False):
    row = record["extra"]["row"] if again else record["entry"]["sample"]["row"]
    data = record["extra"] if again else record["entry"]["sample"]
    rpc = (data if again else row)["rpcMs"]
    return [*data["aiMs"], *(rpc[k] for k in ("open","mask_preview","render_view","export_frame"))]


def pairs(arms):
    # A and B within each consecutive pair, no averaging across different factors.
    return [(arms[a],arms[b]) for a,b in ((0,1),(3,2),(5,4),(6,7))]


def delta(a, b):
    return [y-x for x,y in zip(a,b,strict=True)]


def describe(g):
    name = g["batch"].split("-")[0]
    result = f.replay(g, name)
    L.check(result["accepted"], "incomplete")
    records = iter(g["entries"])
    arms, slow, cycles, gaps = [], [], [], []
    for role in f.ORDER:
        cur = next(records)
        block = [cur]
        stats = timing(cur)
        if name == "process12":
            # One block comprises two complete sessions.
            if role == "A":
                block.append(next(records))
            stats = delta(stats,timing(block[-1],role == "B"))
        samples = [r["entry"]["sample"]["row"] for r in block]
        elapsed = 1000*sum(s["elapsedSec"] for s in samples)
        wait = cur.get("extra",{}).get("idleNs",0)/1e6
        arms.append([*stats,elapsed,elapsed-wait])
        times = [row["rpcMs"]["export_frame"] for row in samples]
        if name == "process12" and role == "B":
            times.append(cur["extra"]["rpcMs"]["export_frame"])
        slow.append(max(times))
        cycles.append([c for rec in block for c in rec["detail"]["cycles"]])
        gaps.append(max(row["gapMs"] for row in samples))
    changes = [delta(a,b) for a,b in pairs(arms)]
    sides = [[i for i,r in enumerate(f.ORDER) if r==side] for side in "AB"]
    def rounded(row):
        return [round(x,4) for x in row]
    out = dict(stable=result["stable"], causal=False,
               medians=[rounded(median(arms[i][j] for i in side) for j in range(9)) for side in sides],
               changes=list(map(rounded,changes)),
               gapMaxMs=[max(gaps[i] for i in side) for side in sides],
               warnings=[sum(gaps[i]>250 for i in side) for side in sides],
               cycleMedianDeltaMs=rounded((median(b)-median(a))/1e6 for a,b in pairs(cycles)),
               cycleMaxMs=[max(max(cycles[i]) for i in side)/1e6 for side in sides])
    out["maxExport"] = [max(slow[i] for i in side) for side in sides]
    if name == "diag12" and result["stable"]:
        out["detail"] = diagnostic_summary(g)
    return out
