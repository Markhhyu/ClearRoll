"""DIR-06 numeric events. Byte counters are separate snapshots, not additive peaks."""

import math

from ladder import check, number

SITES = ("outside", "apply1", "same1", "inter1", "apply2", "same2", "inter2",
         "apply3", "negative", "print", "retain", "output")
FIELDS = ("site", "part", "seq", "loan", "request", "capacity", "idle", "pending",
          "persistent", "registered", "heap", "heapHigh", "block", "batch", "completed")
ACTIONS = ("unused", "create", "borrow", "read", "release", "write")
KEYS = ("req", "cap", "reg", "heap")
MIB = 1 << 20


def parse(log, enabled):
    data = {key: [] for key in (*KEYS, "edge", "frame")}
    for line in log.splitlines():
        if line.startswith(b"dir06 "):
            _, name, *numbers = line.split()
            check(enabled and name.decode("ascii") in data, "trace")
            data[name.decode("ascii")].append(list(map(int, numbers)))
    return data if enabled else None


def records(data, dims, stage):
    check(type(data) is dict and set(data) == {*KEYS, "edge", "frame"}, "nodes")
    check(len(data["frame"]) == 1 and len(data["frame"][0]) == 4, "frame")
    for value in data["frame"][0]:
        number(value, 0, 1 << 32, True)
    plane, count, submits, flushes = data["frame"][0]
    check(plane == 12 * math.prod(dims) and 0 < count == len(data["edge"]) <= 512, "frame")
    index = {}
    for k in KEYS:
        rows = {}
        for a in data[k]:
            check(type(a) is list and len(a) == len(FIELDS), "node")
            for v in a:
                number(v, 0, 8192 * MIB, True)
            point = dict(zip(FIELDS, a))
            pos = point["site"]
            check(pos < len(SITES) and pos not in rows and a[1] <= 16 and a[2] > 0, "site")
            check(a[4] <= a[5] and sum(a[5:9]) <= a[9] and a[10] <= a[11]
                  and a[12] <= a[9] and a[14] <= submits, "scope")
            rows[pos] = point
        check(set(range(1, 8)) <= rows.keys(), "incomplete")
        index[k] = rows
    # Exact stage observation and node maxima use the same update_high_water callbacks.
    for i, sites in enumerate((range(8), (9,), (11,))):
        for key, name, column in (("req", "request", 1), ("cap", "capacity", 2), ("reg", "registered", 3)):
            values = [index[key][j][name] for j in sites if j in index[key]]
            check(values and max(values) == stage[i]["peaks"][column], "stage mismatch")
    last = 0
    for e in data["edge"]:
        check(type(e) is list and len(e) == 11, "event")
        for v in e:
            number(v, 0, 1 << 32, True)
        check(e[0] > last and e[1] < len(SITES) and 1 <= e[3] < len(ACTIONS)
              and 0 < e[4] <= e[5] and e[7] <= 1 and e[9] <= submits and e[10] <= e[0], "event")
        if e[3] in (3, 5):
            check(e[7] == 1, "access before queue mark")
        last = e[0]
    return index


def attribution(index, dims):
    plane = 12 * math.prod(dims)
    sigma = 16 * max(dims) / 35000
    fir = sigma < 3
    coeff = 24 * (int(3 * sigma + 0.5) + 1) if fir else 0
    values = {k: row["request"] for k, row in index["req"].items()}
    maximum = max(values.values())
    tied = sorted(k for k, v in values.items() if v == maximum)
    allow = fir and tied == [2, 5] and abs(maximum - 8 * plane - coeff) <= 4096
    return dict(peak=maximum, tied=tied, sameFIR=fir, eligible=allow)


def lifetime(data, site):
    """Raw input is the pre-existing plane read during same; ignore new zero/tmp loans."""
    check(site in (2, 5), "site")
    edges = [e for e in data["edge"] if e[1] == site]
    new = {e[5] for e in edges if e[3] in (1, 2)}
    prior = {e[5] for e in edges if e[3] == 3 and e[5] not in new}
    check(len(prior) == 1, "reader")
    loan, = prior
    reads = [e for e in edges if e[3] == 3 and e[5] == loan]
    releases = [e for e in data["edge"] if e[3] == 4 and e[5] == loan]
    check(len(releases) == 1 and releases[0][6] == 1 and reads[-1][0] == releases[0][10], "refs")
    release = releases[0]
    check(reads[-1][0] < release[0] and
          not any(e[5] == loan and e[0] > release[0] for e in data["edge"]), "later reader")
    next_alloc = [e for e in edges if e[3] in (1, 2) and e[0] > release[0]]
    return dict(lastRead=reads[-1][0], release=release[0], queued=release[7],
                nextAlloc=next_alloc[0][0] if next_alloc else None,
                reused=bool(next_alloc and next_alloc[0][4] == release[4]))
