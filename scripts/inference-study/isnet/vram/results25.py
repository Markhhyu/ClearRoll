"""Offline replay of anonymous full-frame observations. No device entry."""
from math import prod

import budget25 as budget
import instant25
import ladder as L
import results24
import target_screen
import test_oracle18 as checks
from ladder import check, number


def instant_time(locked, point):
    check(all(type(point[key]) is int for key in ("smiNs", "nvmlNs")) and
          (locked["regular"][-1][0] - .5) * 1e6 <= point["smiNs"] <= point["nvmlNs"],
          "instant clock")


def arm(sample, meter, instant, floor):
    row = sample["row"]
    locked = meter["locked"]
    checks.locked(locked, floor)
    check(locked["regular"] == row["checks"], "launch")
    instant_time(locked, instant)
    spread = instant25.validate(locked, instant, row["preflightFree"], floor)
    times = meter["firstMs"], row["gapMs"], meter["tailMs"]
    for ms in times:
        number(ms, .000001, 1000)
    check(1536 <= meter["postExit"] <= 8192 and row["samples"] <= meter["ticks"]
          and meter["ticks"] + 2 <= meter["ownerChecks"] <= 2 * meter["ticks"] + 1,
          "coverage")
    check(len(meter["times"]) == 1 and 0 < meter["times"][0]["shutdownMs"]
          < row["elapsedSec"] * 1000, "shutdown")
    return spread, max(times) > 250


def groups(packet):
    results24.controls(packet["idle"])
    for record in packet["idle"]:
        check(len(record["instant"]) == 1, "instant")
        instant_time(record["checks"], record["instant"][0])
        instant25.validate(record["checks"], record["instant"][0], record["low"], 4507)
    rows = packet["groups"]
    observations = budget.replay(rows)
    for i, row in enumerate(rows):
        floor, limit = budget.predict(observations[:i], i)
        results24.prefix(row["scan"], floor)
        for sample, meter, instant, delta in zip(row["samples"], row["meters"], row["instant"],
                                                 row["armErrors"], strict=True):
            arm(sample, meter, instant, floor)
            check(delta == budget.arm_errors(sample, limit) and max(delta.values()) <= 0, "per arm")
    return observations


def target_floor(observations):
    # A partial ladder can only tighten a read-only preselection, never permit a launch.
    size = budget.SIZES[4]
    pressure = [5709]
    for i, row in enumerate(observations):
        high = budget.old.scaled(max(row["peak"], row["drop"]), size, budget.SIZES[i])
        pressure.append(1792 + budget.up(high, budget.M))
    for key, (planes, fixed) in budget.model(size).items():
        cap = planes * prod(size) * 12 + fixed * budget.M
        if len(observations) >= 2:
            margin = (64 if key in budget.old.ENGINE else 128) * budget.M
            for i, row in enumerate(observations[:2]):
                increment = planes * (prod(size) - prod(budget.SIZES[i])) * 12
                cap = max(cap, row[key] + increment + margin)
        pressure.append(1792 + budget.up(cap, budget.M))
    return max(pressure)

def replay(packet):
    observations = groups(packet)
    required = target_floor(observations)
    screen = packet["screen"]
    check(screen["required"] == required and screen["hosts"] == screen["done"] == 0,
          "screen")
    result = target_screen.evaluate(screen["points"], required)
    check(result["state"] == screen["state"] != "pending", "decision")
    check(all(free >= 1536 and 0 < temp < 85 and ac and disk and clear and held
              for _, free, _, temp, ac, disk, clear, _, held in screen["points"]), "safety")
    return dict(tiers=len(observations), floors=[g["floor"] for g in packet["groups"]],
                screen=result, old=[sum(r[1] >= floor for r in screen["points"])
                                    for floor in (5630, 5709)])


if __name__ == "__main__":
    print(replay(L.read(L.HERE / "budget25.json")))
