"""Export only batch timing summaries, never inputs, digests, events or session identifiers."""
from math import ceil, isfinite
from statistics import median


def stats(xs):
    seq = sorted(xs)
    if not seq or any(not isfinite(x) or x < 0 for x in seq):
        raise ValueError("summary")
    return dict(n=len(seq), p50=median(seq), p95=seq[ceil(.95*len(seq))-1], maximum=seq[-1])


def state(row):
    times = [t for t, v in row["samples"] if v is not None and isfinite(v)]
    return dict(label=row["state"], points=len(times), samples=row["samples"],
                span=times[-1]-times[0] if times else 0, busy=row["busy"])


def arm(row):
    calls = row["calls"]
    phases = row["phases"]
    if len(calls) != len(phases) or row["cache"] is not None:
        raise ValueError("run-count")
    prepare, infer, release = zip(*phases)
    out = dict(request=stats(calls), first=calls[0], active=sum(calls),
               loaded=row["loaded"], runs=len(phases), prepare=sum(prepare),
               cold=prepare[0], release=sum(release), inference=sum(infer),
               releaseMin=min(release), inferenceMax=max(infer),
               warmPrepare=max(prepare[1:], default=None),
               warm=stats(calls[1:]) if len(calls)>1 else None)
    for key in ("startup", "open", "teardown", "outer", "other", "cpu", "peak"):
        out[key] = row[key]
    if "obsCpu" in row:
        out.update(load=state(row), sampler=row["obsCpu"])
    if "pre" in row:
        out.update(before=state(row["pre"]), after=state(row["post"]), overlap=row["overlap"],
                   external=row["pre"]["elapsed"]+row["post"]["elapsed"], total=row["envelope"])
    return out


def reduce(rows):
    return [dict(order=row["order"], reverse=row["reverse"], A=arm(row["A"]), B=arm(row["B"]))
            for row in rows]


def controls(rows):
    return [{a:{m:arm(row[a][m]) for m in ("clean","observed")} for a in "AB"} for row in rows]


def synthetic(rows):
    """Keep synthetic timing series for independent order and tail checks."""
    result = reduce(rows)
    for target, original in zip(result, rows):
        for a in "AB":
            target[a]["timing"] = [[t, *p] for t, p in zip(original[a]["calls"],
                                                         original[a]["phases"])]
    return result
