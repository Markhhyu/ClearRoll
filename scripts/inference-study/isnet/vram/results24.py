"""Offline DIR-24 replay of anonymous observations. Never enables a launch."""
from math import prod

import budget24 as budget
import ladder as L
import phase
import quiet_cont1
import screen12
import target_screen
import test_oracle18 as checks
from ladder import check


def prefix(scan, floor, result="eligible"):
    check(set(scan) == {"quiet", "dense", "handoff"}, "prefix")
    check(checks.quiet(scan["quiet"], floor) == "eligible", "quiet")
    check(quiet_cont1.dense(scan["dense"]) == "eligible", "dense")
    check(screen12.transition(scan["handoff"], floor)[0] == result, "handoff")
    for rows in scan.values():
        for point in rows:
            check(point[1] >= 1536 and 0 < point[3] < 85 and
                  all(x is True for x in (*point[4:7], point[8])), "safety")


def controls(records):
    check(len(records) == 2 and records[0]["scan"] != records[1]["scan"], "fresh controls")
    for x in records:
        check(x["hosts"] == 0 and x["passed"] is True and x["high"] == 4507, "idle")
        prefix(x["scan"], 4507)
        checks.locked(x["checks"], 4507)
        levels = [p[1] for p in x["checks"]["regular"]] + [x["low"]]
        check(x["owned"] is x["sameVersion"] is True and min(levels) >= 4507
              and max(levels)-min(levels) <= 256, "locked low")


def exclusion(record):
    floor, bounds = budget.predict([], 0)
    prefix(record["scan"], floor)
    check(record["match"] is True and record["passed"] is False and record["hosts"] == 2
          and record["index"] == 0 and record["floor"] == floor, "excluded group")
    samples = record["samples"]
    for mode, s, m in zip("DT", samples, record["meters"], strict=True):
        phase.validate(s, mode, budget.SIZES[0], floor)
        checks.locked(m["locked"], floor)
        r = s["row"]
        check(r["checks"] == m["locked"]["regular"], "launch")
        check(0 < m["firstMs"] <= 1000 and 0 < m["tailMs"] <= 1000 and
              1536 <= m["postExit"] <= 8192 and
              r["samples"] <= m["ticks"] and
              m["ticks"]+2 <= m["ownerChecks"] <= 2*m["ticks"]+1, "coverage")
        check(0 < m["times"][0]["shutdownMs"] < r["elapsedSec"]*1000, "drain")
    phase.paired(*samples)
    obs = budget.envelope(samples)
    delta = budget.errors(obs, bounds)
    check(record["delta"] == delta and max(delta.values()) > 0, "failed forecast")
    # Excluded observations may only increase the safety line. Never train on them.
    demand = max(budget.BASE, obs["drop"], obs["peak"])
    required = max(5630, 1792 + budget.up(demand * prod(L.TARGET), budget.N * budget.M))
    return required, {k: v for k, v in delta.items() if v > 0}


def replay(packet):
    controls(packet["idle"])
    rejected = packet["transition"]
    check(rejected["hosts"] == 0 and rejected["passed"] is False and
          rejected["samples"] == rejected["meters"] == [] and rejected["floor"] == 4605,
          "pre-launch")
    first = rejected["scan"]["handoff"]
    levels = [row[1] for row in first]
    check(len(first) == 3 and max(levels)-min(levels) > 256 and
          all(r[1] >= 4605 and r[2] < 30 and r[7] < 30 for r in first), "jitter")
    prefix(rejected["scan"], 4605, "transition")
    required, over = exclusion(packet["calibration"])
    screen = packet["screen"]
    check(screen["required"] == required and screen["hosts"] == screen["done"] == 0, "screen")
    result = target_screen.evaluate(screen["points"], required)
    check(result["state"] == screen["state"] != "pending", "stopping point")
    old = 0
    longest = 0
    for _, free, gpu, temp, ac, disk, clear, cpu, locks in screen["points"]:
        check(0 < temp < 85 and ac and disk and clear and locks and free >= 1536, "screen safety")
        old = old + 1 if free >= 5630 and gpu < 30 and cpu < 40 else 0
        longest = max(longest, old)
    return dict(excessBytes=over, screen=result, oldStreak=longest,
                oldBelow=sum(x[1] < 5630 for x in screen["points"]), promoted=False)


if __name__ == "__main__":
    print(replay(L.read(L.HERE / "budget24.json")))
