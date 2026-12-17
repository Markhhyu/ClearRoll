"""Descriptive paired measurements. Each row comes from one fresh desktop."""
import json
import math
from pathlib import Path
import statistics
import sys


def stats(values):
    return [round(v, 4) for v in (statistics.median(values),
            sorted(values)[math.ceil(.95 * len(values))-1],
            statistics.variance(values) if len(values) > 1 else math.nan,
            max(values))]


def read(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if data["device"]["api"] != "vulkan" or data["shm"] != "true" or data["retain"] not in ("true","false"):
        raise ValueError("not the expected native path")
    if not data["renderer"] or data["frame"]["tier"] != "full":
        raise ValueError("missing full renderer")
    frame = data["frame"]
    if (not 0 < frame["width"] <= 16384 or not 0 < frame["height"] <= 16384
            or frame["width"]*frame["height"]*{"rgba8": 4, "rgba16": 8}[frame["format"]] != frame["bytes"]
            or len(bytes.fromhex(data["digest"])) != 32):
        raise ValueError("invalid frame")
    if not math.isclose(data["total"], data["schedule"]+data["request"]+data["present"], abs_tol=1e-6):
        raise ValueError("wrong timing boundary")
    if data["client"] >= data["request"] + .5 or data["engine"] > data["client"]:
        raise ValueError("inconsistent clocks")
    return data


def routes(data):
    inserts = {}
    stores = []
    for entry in data["events"]:
        if entry[0] == "insert":
            _, fid, size, shm, retain, trace, edge = entry
            if fid in inserts:
                raise ValueError("duplicate frame")
            inserts[fid] = (size, shm, retain, trace != "0", edge)
        if entry[0] == "store":
            if entry[4] != "true" or entry[1] not in inserts or entry[1] in stores:
                raise ValueError("unmatched cache store")
            stores.append(entry[1])
        if entry[0] == "fallback":
            raise ValueError("unexpected cache resend")
    if not inserts or (data["id"] in stores) != (data["retain"] == "true"):
        raise ValueError("missing frame or store")
    return sorted(inserts.values()), sorted(inserts[i] for i in stores)


def summarize(paths):
    rows = []
    if len(paths) % 2 or not paths:
        raise ValueError("supply successive AB then BA pairs")
    for i in range(0, len(paths), 2):
        group = paths[i:i+2]
        if i % 4:
            group = group[::-1]
        a, b = map(read, group)
        if any(not p.name.startswith(label) for p,label in zip(group,"AB")):
            raise ValueError("expected AB then BA")
        if routes(a) != routes(b):
            raise ValueError("different frame traffic or cache stores")
        for obj in (a,b):
            if obj["retain"] == "true":
                if obj["invalidations"] != 5 or len(obj["reads"]) != 2:
                    raise ValueError("cache path incomplete")
                obj["read1"], obj["read2"] = obj["reads"]
        if a.get("lease") != ("false" if a["retain"] == "true" else None) or \
           b.get("lease") != ("true" if b["retain"] == "true" else None):
            raise ValueError("unexpected retention path")
        for obj in (a,b):
            ref = rows[0][0] if rows else a
            if (any(obj[k] != ref[k] for k in ("renderer","device","longEdge","digest","retain"))
                    or any(obj["frame"][k] != ref["frame"][k] for k in
                           ("format","colorSpace","width","height","bytes","reprinted"))):
                raise ValueError("different frame or conditions")
        rows.append((a,b))
    print("n", len(rows), "A / B / paired B-A: median, nearest-rank p95, sample variance, maximum")
    keys = ["takeMs","engine","client","request","schedule","present","total"]
    if rows[0][0]["retain"] == "true":
        keys += ["storeMs","read1","read2"]
    for k in keys:
        a, b = zip(*[(x[k],y[k]) for x,y in rows])
        if not all(math.isfinite(v) and v >= 0 for v in (*a,*b)):
            raise ValueError(k)
        print(k, stats(a), stats(b), stats([y-x for x,y in zip(a,b)]))


if __name__ == "__main__":
    summarize(list(map(Path, sys.argv[1:])))
