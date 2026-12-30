"""Mutate copies of two completed K916 batches. No host, GPU or output files."""
from copy import deepcopy
import json
from pathlib import Path
import sys

from exact_stats import analyze


def other_driver(batch):
    def replace(line):
        fields = line.split(", ")
        fields[1] += ".1"
        return ", ".join(fields)

    for key in ("before", "after"):
        batch[key] = replace(batch[key])
    for load in batch["loads"]:
        load[1] = replace(load[1])


def drop_correction(row):
    row["gesture"]["frames"].pop()
    row["sent"] -= 1  # Preserve receipt count consistency.


def main(drag, nav):
    analyze(drag, nav)  # The unaltered receipts must pass first.
    count = 0

    def reject(batch, policy, reason, change):
        nonlocal count
        altered = deepcopy(batch)
        target = altered
        if policy:
            target = next(r for r in altered["rows"] if r["policy"] == policy)
        change(target)
        try:
            if batch is drag:
                analyze(altered, nav)
            else:
                analyze(drag, altered)
        except ValueError as exc:
            if str(exc) != reason:
                raise AssertionError(f"expected {reason}, got {exc}") from exc
            count += 1
        else:
            raise AssertionError(f"accepted corruption {policy} {reason}")

    reject(drag, None, "missing cell or changed order", lambda b: b["rows"].pop())
    reject(nav, None, "wrong batch or pilot", lambda b: b.update(pilot=True))
    reject(nav, None, "device changed", other_driver)
    reject(drag, None, "setup changed", lambda b: b["binary"].update(host="0" * 64))
    reject(drag, "H", "frame time", lambda r: r["gesture"]["frames"][1].update(end=0))
    reject(drag, "H", "arrival clock", lambda r: r["gesture"]["arrivals"].reverse())
    reject(drag, "K", "missing release", drop_correction)
    reject(drag, "K", "incorrect generation or frame",
           lambda r: r["gesture"]["frames"][-1].update(key="K90"))
    reject(drag, "X", "native path count", lambda r: r["trace"].update(transient=1))
    reject(drag, "H", "native path count", lambda r: r["trace"].update(fast=0))
    reject(drag, "L", "GPU evidence", lambda r: r["checks"].update(Afull=2))
    reject(nav, "D", "native path count", lambda r: r["trace"].update(lazy=1))
    reject(nav, "E", "prefetch", lambda r: r["idle"].update(hits=1))
    reject(nav, "D", "navigation reuse", lambda r: r["steps"][1].update(hit=True))
    reject(nav, "B", "navigation reuse", lambda r: r["steps"][0].update(bayer_reused=False))
    reject(nav, "B", "source upgrade", lambda r: r["steps"][1].update(upgrade=0))
    reject(nav, "E", "navigation timing", lambda r: r["steps"][0].update(diagnostic_ms=1))
    print(f"K916 original accepted, {count} corruptions rejected")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("test_exact.py DRAG_COMPLETE NAV_COMPLETE")
    main(*(json.loads(Path(p).read_text(encoding="utf-8-sig")) for p in sys.argv[1:]))
