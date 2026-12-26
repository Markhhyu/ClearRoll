"""Read-only target preselection. No rendering, source discovery or launch API."""

import hashlib
import json
import math
import statistics
import time

import ladder as L
import replay_staged
from ladder import check, number

SEALED = "fa5046bc10727614f181319aa539f89b62178870594d7d0c478020d2dfddb9d1"
LIMIT_MS = 600_000


def floor():
    data = L.read(L.HERE / "staged.json")
    raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    check(hashlib.sha256(raw).hexdigest() == SEALED, "history")
    replay_staged.replay(data)
    row = data["tiers"][1]["row"]
    d = max(row["peak"], row["preflightFree"] - row["free"])
    return max(5384, math.ceil(d * math.prod(L.TARGET) / math.prod(row["dims"]) + 1024 + 512 + 256))


def evaluate(points, required):
    number(required, floor(), 8192, True)
    check(type(points) is list and 1 <= len(points) <= 125, "window")
    last = streak = longest = eligible = 0
    for i, p in enumerate(points):
        check(last < LIMIT_MS and streak < 3, "past decision")
        check(type(p) is list and len(p) == 9, "sensor")
        ms, free, gpu, temp, ac, disk, clear, cpu, locks = p
        number(ms, last + (5000 if i else 0), last + 7000, True)
        number(free, 0, 8192, True)
        number(gpu, 0, 100, True)
        number(temp, 0, 150, True)
        number(cpu, 0, 100)
        check(all(type(x) is bool for x in (ac, disk, clear, locks)), "flags")
        ok = free >= required and gpu < 30 and 0 < temp < 85 and ac and disk and clear and cpu < 40 and locks
        streak = streak + 1 if ok else 0
        eligible += int(ok)
        longest = max(longest, streak)
        last = ms
    state = "eligible" if streak == 3 else ("unadmitted" if last >= LIMIT_MS else "pending")
    values = [p[1] for p in points]
    return dict(state=state, count=len(points), elapsedMs=last, required=required,
                freeMiB=[min(values), statistics.median(values), max(values)],
                eligible=eligible, longest=longest, below=sum(f < required for f in values),
                locked=sum(not p[8] for p in points), occupied=sum(not p[6] for p in points))


def replay(data):
    check(type(data) is dict and set(data) == {"batch", "baseline", "required", "points", "state",
                                               "hosts", "rawAccess", "done"}, "fields")
    check(data["batch"] == "png-a-02" and data["baseline"] == "c5aa873" and
          data["rawAccess"] is False, "identity")
    number(data["hosts"], 0, 0, True)
    number(data["done"], 0, 0, True)
    result = evaluate(data["points"], data["required"])
    check(data["state"] == result["state"] != "pending", "decision")
    return result


def collect(read, log, required=None):
    minimum = floor()
    if required is None:
        required = minimum
    number(required, minimum, 8192, True)
    points = []
    with log.open("x", encoding="ascii") as stream:
        start = time.monotonic_ns()
        while True:
            values = read()
            now = time.monotonic_ns()
            elapsed = (now - start) // 1_000_000
            point = [elapsed, *values]
            print(json.dumps(point, allow_nan=False), file=stream, flush=True)
            points.append(point)
            result = evaluate(points, required)
            if result["state"] != "pending":
                return dict(batch="png-a-02", baseline="c5aa873", required=required, points=points,
                            state=result["state"], hosts=0, rawAccess=False, done=0)
            deadline = now + 5_000_000_000
            while (remaining := deadline - time.monotonic_ns()) > 0:
                time.sleep(remaining / 1e9)


if __name__ == "__main__":
    print(json.dumps(replay(L.read(L.HERE / "target.json")), indent=2))
