"""Rejoin the old system signal with the already published #356 crossover."""
from pathlib import Path
from statistics import median
import json
import sys

HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_bytes())


def sources():
    data = read(HERE.parent / "decay/contrasts.json")
    for block in [*data["r2"], data["r3"]]:
        for i, run in enumerate(block["runs"]):
            yield Path(block["owner"], block["name"], str(i), "arm/env.json"), run
    for block in data["controls"]:
        for name, run in zip(("cpu", "low", "repeat"), block["runs"], strict=True):
            yield Path(block["owner"], name, "cpu_control.json"), run


def export(root):
    # Only relative timestamps and OS performance percentages. Include the terminal
    # read for checking the old medians, then exclude it from workload classification.
    for path, run in sources():
        if run.get("observed", True):
            raw = read(root / path)
            yield [r[:2] for r in raw["effectiveFrequency"]["samples"]["rows"]]
        else:
            yield []


def history(traces, classify):
    for trace, (path, run) in zip(traces, sources(), strict=True):
        is_cpu = "workers" in run
        if run.get("observed", True):
            expected = run["pdh"] if is_cpu else run["env"]["pdh"]
            points = [(t, v) for t, v in trace if v is not None]
            early = [v for t, v in points if t < 2000]
            late = [v for t, v in points if 5000 <= t < trace[-1][0] - 1000]
            assert [len(points), median(early), median(late)] == expected
        else:
            assert trace == []
        if is_cpu:
            # Old workers have no common QPC origin. Restrict to the interior.
            low, high = run["elapsedMs"] - 15000, 15000
        else:
            high = run["calls"][-1][10]
            low = run["outerWallMs"] - high
        window = [[t, v] for t, v in trace if low <= t <= high]
        yield path.parts[1], run, window, classify(window)


if __name__ == "__main__":
    rows = list(export(Path(sys.argv[1])))
    list(history(rows, lambda _: None))
    with Path(sys.argv[2]).open("x", encoding="utf8") as f:
        f.write(json.dumps(rows, separators=(",", ":")).replace("]],[[", "]],\n[[") + "\n")
