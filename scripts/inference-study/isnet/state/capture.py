"""Export only relative, numeric series. Raw per-core and zone records stay local."""
import json
from pathlib import Path
import sys

from history import read
from replay import replay, window


def meter_summary(item, ticks):
    """Publish interval medians only. Keep class and thermal-zone members private."""
    from statistics import median

    def mid(values):
        valid = [v for v in values if v is not None]
        return round(median(valid), 3) if valid else None

    inside = dict(window(item))
    def summarize(m):
        classes = m["processor"]["classes"]
        values = [m["energy"]["powerMilliwatts"],
                  mid(z["temperatureCelsius"] for z in m["thermal"]["zones"])]
        for key in ("0", "1"):
            group = classes.get(key)
            for metric in ("actualFrequencyMhz", "percentProcessorTime"):
                values.append(group["summary"][metric]["mean"] if group else None)
        return values

    points = [(t, summarize(m)) for t, *_, m in ticks if t in inside and m]
    return [[mid(col) for col in zip(*part)] if part else None for part in (
        [v for t, v in points if t <= 2200], [v for t, v in points if t >= 5000])]


def arm(folder, row, epoch):
    cpu = bool(row["workers"])
    doc = read(folder / ("cpu_control.json" if cpu else "env.json"))
    assert doc["status"] == "ok"
    track = read(folder / "track.json")
    begin = track["begin"]
    assert begin == row["begin"] and track["enabled"] == row["meter"]
    item = {k: row[k] for k in ("role", "seconds", "workers", "meter", "gap", "total",
                                "wall", "wait", "probe")}
    item.update(start=round((begin - epoch) * 1000, 3),
                init=track["initMs"], samplerCpu=track["launcherCpuMs"])
    # Keep missing counters explicit. Workload samples, not PDH availability,
    # define the timeline and denominator.
    perf = {t: v for t, v, *_ in doc["effectiveFrequency"]["samples"]["rows"]}
    ticks = {t: (cpu_ms, end, cost) for t, cpu_ms, end, cost, _ in track["ticks"]}
    assert len(ticks) == len(track["ticks"])
    item["signal"] = [[t, perf.get(t), busy, own, ac, *ticks[t]]
                      for t, busy, own, _, _, ac in doc["backgroundLoad"]["samples"]]
    if cpu:
        results = [w["result"] for w in doc["workers"]]
        item["offsets"] = [round((r["startPerfNs"] / 1e9 - begin) * 1000, 3) for r in results]
        item["buckets"] = [[b[2:5] for b in r["buckets"]] for r in results]
    item["extraTicks"] = len(ticks) - len(item["signal"])
    item["bands"] = meter_summary(item, track["ticks"])
    return item


def interrupted(root, epoch):
    # Keep the prefix entirely separate. No meter or throughput imputation for a killed arm.
    assert not (root / "complete.json").exists()
    runs = []
    while (f := root / str(len(runs)) / "checked.json").exists():
        runs.append(arm(f.parent / "arm", read(f), epoch))
    error = read(root / str(len(runs)) / "arm/cpu_control.json")
    assert error["status"] == "error" and "sustained background load" in error["error"]
    return dict(runs=runs, status="INVALID_INTERFERENCE_DIAGNOSTIC",
                residual=[round(b - o, 2) for _, b, o, *_ in error["backgroundLoad"]["samples"]])


def capture(dirs, stopped=None):
    blocks = []
    for i, root in enumerate(dirs):
        doc = read(root / "complete.json")
        if not i:
            epoch = doc["runs"][0]["begin"]
        assert doc["direction"] == ("reverse" if i % 2 else "forward")
        rows = []
        for j, row in enumerate(doc["runs"]):
            folder = root / str(j)
            assert row == read(folder / "checked.json")
            rows.append(arm(folder / "arm", row, epoch))
        blocks.append(dict(owner="lead" if i in (0, 3) else "independent",
                           elapsed=doc["elapsed"], runs=rows))
    return {"probe": read(Path(__file__).resolve().parents[1] / "paired.json")["rows"]["probe"],
            "blocks": blocks, "excluded": interrupted(stopped, epoch) if stopped else None}


if __name__ == "__main__":
    output, *dirs = map(Path, sys.argv[1:])
    assert len(dirs) in (4, 5) and __debug__
    data = capture(dirs[:4], dirs[4] if len(dirs) == 5 else None)
    replay(data)
    with output.open("x", encoding="utf8") as file:
        encoded = json.dumps(data, allow_nan=False, separators=(",", ":"))
        file.write(encoded.replace("],[", "],\n[").replace("},{", "},\n{") + "\n")
