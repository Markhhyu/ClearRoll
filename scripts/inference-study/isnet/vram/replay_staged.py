"""Audit the screened PNG ladder, including the original stopping tier."""

import hashlib
import json

import ladder as L
from budget_a import FULL01
from ladder import check, number

SURVEY = "7b0975cb1c5a85b255a874eb2eecc6e8343b38f8aa418b8fa59023516103dda5"


def screen(window, floor):
    check(type(window) is list and 1 <= len(window) <= 40, "window")
    streak = 0
    last = 0
    for i, point in enumerate(window):
        check(streak < 3 and last < 180000, "past decision")
        check(type(point) is list and len(point) == 8, "sensor")
        ms, free, gpu, temp, ac, disk, clear, cpu = point
        number(ms, last + (5000 if i else 0), last + 7000, True)
        number(free, 0, 8192, True)
        number(gpu, 0, 100, True)
        number(temp, 0, 150, True)
        number(cpu, 0, 100)
        check(all(type(x) is bool for x in (ac, disk, clear)), "flags")
        good = free >= floor and gpu < 30 and 0 < temp < 85 and ac and disk and clear and cpu < 40
        streak = streak + 1 if good else 0
        last = ms
    check(streak == 3 or last >= 180000, "early stop")
    return streak == 3


def replay(bundle):
    for name, expected in (("evidence3.json", FULL01), ("survey-a.json", SURVEY)):
        prior = L.read(L.HERE / name)
        raw = json.dumps(prior, sort_keys=True, separators=(",", ":")).encode()
        check(hashlib.sha256(raw).hexdigest() == expected, "history changed")
    keys = {"batch", "baseline", "tiers", "state", "done"}
    check(type(bundle) is dict and set(bundle) == keys and bundle["batch"] == "png-a-01"
          and bundle["baseline"] == "ce6890832dbf1bdc96f3c52fd4a179d84ebc9e3b", "identity")
    tiers = bundle["tiers"]
    check(type(tiers) is list and 1 <= len(tiers) <= 3, "length")
    number(bundle["done"], 0, 1, True)
    rows = []
    audit = []
    start = {"label", "floor", "state", "window", "clean"}
    for i, tier in enumerate(tiers):
        check(type(tier) is dict and start <= tier.keys() and tier["label"] == L.LABELS[i]
              and tier["clean"] is True, "order or cleanup")
        floor = L.required(rows)
        number(tier["floor"], floor, floor, True)
        ready = screen(tier["window"], floor)
        if tier["state"] != "passed":
            check(i == len(tiers) - 1 and bundle["done"] == 0 and bundle["state"] == "stopped",
                  "no backfill")
            if ready:
                check(tier["state"] == "stopped" and set(tier) == start | {"reason", "pre", "low"}
                      and tier["reason"] in L.STOPS, "reason")
                pre, low = tier["pre"], tier["low"]
                if pre is not None:
                    number(pre, 0, 8192, True)
                if low is not None:
                    number(pre, floor, 8192, True)
                    number(low, 0, pre, True)
                if tier["reason"] in ("free-memory", "ladder-reserve"):
                    number(low, 0, 1023 if tier["reason"] == "free-memory" else 1535, True)
            else:
                check(tier["state"] == "unadmitted" and set(tier) == start, "screen failed")
            return dict(state="stopped", done=0, stoppedAt=tier["label"], required=floor,
                        bestFree=max(p[1] for p in tier["window"]), tierAudit=audit,
                        dngEligible=False, rawPairs=0)
        check(ready and set(tier) == start | {"row"}, "screen or fields")
        row = tier["row"]
        demand = L.validate(row, L.DIMS[i], floor, False, 1536)
        audit.append(dict(tier=tier["label"], demand=demand, warning=row["gapMs"] > 250))
        rows.append(row)
    check(len(rows) == 3 and bundle["done"] == 1 and bundle["state"] == "passed", "incomplete")
    return dict(state="passed", done=1, tierAudit=audit, dngFloor=L.required(rows),
                dngEligible=True, rawPairs=0)


if __name__ == "__main__":
    print(json.dumps(replay(L.read(L.HERE / "staged.json")), indent=2))
