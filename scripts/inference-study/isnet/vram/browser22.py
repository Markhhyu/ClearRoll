"""Same-snapshot memory splits. No process identity survives the callback."""
from contextlib import contextmanager
from unittest.mock import patch

import probe19
from ladder import check
from test_dir09_oracle import number

NAMES = ("chrome", "msedge", "firefox", "msedgewebview2")
BASE_GROUP = probe19.group
BASE_PANEL = probe19.panel


class Slot(int):
    """Keep the original index when computing all legacy engine totals."""


def classify(name, own=False):
    index = BASE_GROUP(name, own)
    if index not in (1, 2):
        return index
    value = Slot(index)
    value.browser = NAMES.index(name.removesuffix(".exe"))
    return value


def split(dedicated, shared, identify):
    counts = [[0, 0, 0] for _ in NAMES]
    for key in dedicated.keys() & shared.keys():
        group = identify(key)
        if group not in (1, 2):
            continue
        a, b = dedicated[key], shared[key]
        if a is None or b is None:
            continue
        if a or b:
            row = counts[group.browser]
            row[0] += int(a)
            row[1] += int(b)
            row[2] += 1
    return counts


@contextmanager
def monitor(device, adapter, meter, sensors, log):
    check("browser" not in log, "fresh")
    records = log["browser"] = []

    def panel(a, b, use, ticks, old, seconds, identify):
        result = BASE_PANEL(a, b, use, ticks, old, seconds, identify)
        records.append(split(a, b, identify))
        return result

    with patch.object(probe19, "group", classify), patch.object(probe19, "panel", panel):
        with probe19.monitor(device, adapter, meter, sensors, log) as sample:
            yield sample


def review(log):
    """Changes are adjacent only inside one query. Missing coverage is explicit."""
    changes = []
    previous = None
    missing = 0
    for sample, side, counts in zip(log["samples"], log["side"], log["browser"], strict=True):
        check(len(counts)==4, "slot count")
        for row in counts:
            check(len(row)==3, "memory tuple")
            for value in row:
                number(value, 0, 2**48, True)
            check(bool(row[2])==bool(row[0] or row[1]), "active count")
        check([sum(col) for col in zip(*counts[:3])]==side["detail"][1] and
              counts[3]==side["detail"][2], "split reconciliation")
        missing += int(sample["missing"]>0)
        if previous:
            before, free, partial = previous
            delta = [[(x-y)/2**20 for x,y in zip(a[:2],b[:2])]
                     for a,b in zip(counts,before)]
            changes.append((delta,sample["free"]-free,bool(partial or sample["missing"])))
        previous = counts,sample["free"],sample["missing"]
    check(previous is not None, "empty panel")
    return changes, missing


def summary(log):
    """Report same-window deltas, never infer which bytes could be reclaimed."""
    from statistics import median
    import rates21
    import test_oracle19

    samples = rates21.diagnostics(log)
    changes, missing = review(log)
    bad = sum(row["invalidNodes"] for row in log["side"])
    engine = test_oracle19.summarize(samples,bad)
    groups = {}
    for i,name in enumerate(NAMES):
        levels = [[row[i][j]/2**20 for row in log["browser"]] for j in (0,1)]
        steps = [(values[i],free,partial) for values,free,partial in changes]
        # Preserve the first occurrence even if counters are incomplete.
        peak = max(range(len(steps)),key=lambda k:abs(steps[k][0][0]),default=None)
        point = None
        if peak is not None:
            delta,free,partial = steps[peak]
            point = dict(index=peak+2,dedicated=round(delta[0],2),shared=round(delta[1],2),
                         free=free,partial=partial,seconds=round(samples[peak+1]["interval"],4))
        groups[name] = dict(
            largestDedicatedStep=point,
            dedicated=[round(f(levels[0]),2) for f in (min,median,max)],
            shared=[round(f(levels[1]),2) for f in (min,median,max)],
            maxDelta=[round(max((abs(row[j]) for row,_,_ in steps),default=0),2)
                      for j in (0,1)],
            large=sum(max(map(abs,row))>=256 for row,_,partial in steps if not partial))
    events = [(j+2,free,[[round(x,2) for x in row] for row in values],partial)
              for j,(values,free,partial) in enumerate(changes)
              if abs(free)>=256 or any(abs(x)>=256 for row in values for x in row)]
    rates = [sum(row[:5]) for s in samples for row in s["engines"] if row is not None]
    return dict(n=len(samples),missing=missing,invalidNodes=bad,
                maxNodeRate=round(max(rates),4) if rates and not bad and not engine["overflow"] else None,
                maxCardStep=max((abs(free) for _,free,_ in changes), default=None),
                high=engine["high"],winner=engine["engine"],votes=engine["votes"],
                groupVotes=engine["peaks"],groups=groups,events=events,
                skewMaxMs=round(max(s["skew"] for s in samples)*1000,2),
                costMs=round(median(s["wallMs"] for s in samples),2),
                mhz=median(s["mhz"] for s in samples),watts=median(s["mw"] for s in samples)/1000)
