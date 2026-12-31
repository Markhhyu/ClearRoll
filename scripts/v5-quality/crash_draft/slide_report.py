"""W11. Read four gated trials in order. Never print a photo, document or local path."""
import csv
from datetime import datetime
from hashlib import file_digest
import json
from math import floor
from pathlib import Path
from statistics import median
import re
import sys

if __package__:
    from .analyze import check_queue, distribution, recovered
else:
    from analyze import check_queue, distribution, recovered


def near(x, y):
    return abs(x-y) < 1e-9


def gesture(m, view, phase):
    """Independently map each physical coordinate to its unrounded exposure."""
    fit, enabled, kill = view == "fit", phase != "a", phase == "kill"
    assert m["enabled"] == enabled and m["pv"] == 2 and m["start"] == .6875
    assert m["fit"] == fit and (fit or m["zoom"] == 2)
    left, width, _, height = m["rect"]
    assert width >= 32 and height > 0
    span = min(48, floor(width)-6)
    start = floor(left+(width-span)/2+.5)
    path = [start + floor(i*(span-3)/22+.5) for i in range(23)] + [start+span, start+span-2]
    events, calls = m["events"], m["calls"]
    assert len(events) == 26 and len(calls) == len(set(path)) == 25
    assert all(a <= b <= c <= d for (a, b), (c, d) in zip(calls, calls[1:]))
    for i, (kind, stamp, t, x, pid, buttons, valid) in enumerate(events):
        assert kind == ("pointerdown" if not i else "pointerup" if i == 25 else "pointermove")
        assert pid == events[0][4] and valid and buttons == int(i != 25)
        assert abs(x-path[min(i, 24)]) < .001 and left < x < left+width
        assert stamp <= t+1 and (i == 0 or (events[i-1][1] <= stamp and events[i-1][2] <= t))
    # Check actual controller pacing and observed WebView cadence, not only labels.
    # A single late event is retained. Overlapping median bands invalidate attribution.
    for clock in ([x[0] for x in calls], [e[1] for e in events[:-1]]):
        tick = median(b-a for a, b in zip(clock, clock[1:]))
        assert tick >= 70 if view == "paced" else 0 < tick < 50
    values = [(e[3]-left)*6/width-3 for e in events[:-1]]
    up, changes, caps = m["up"], m["changes"], m["captures"]
    assert up["held"] and not up["failed"] and near(up["ev"], values[-1])
    assert events[-1][2] <= up["t"] and near(changes[-1][1], up["ev"])
    ids = [next(i for i, ev in enumerate(values) if near(v, ev)) for _, v in changes]
    assert ids == sorted(set(ids)) and ids[-1] == 24
    assert all(events[i][2] <= t <= up["t"] for i, (t, _) in zip(ids, changes))
    if fit:
        assert m["ready"] and ids == [24] and changes[0][0] >= events[-1][2]
    else:
        assert len(changes) > 1 and changes[0][0] < events[-1][2]
    assert len(caps) == (len(changes) if enabled else 0)
    assert up["last"] == m["base"] + len(caps)
    for i, (seq, ev, t) in enumerate(caps):
        assert seq == m["base"]+i+1 and near(ev, changes[i][1]) and changes[i][0] <= t <= up["t"]
    queue = {**up, "events": m["queue"]} if kill else m["queue"]
    check_queue(queue, "merge", m["base"]+1, len(caps), at_release=kill)
    assert queue["peak"] <= 2 and m["base"] <= up["ack"] <= up["last"]
    if kill:
        assert 0 <= m["stop"][0] <= m["invoke"] <= m["stop"][1] < 50
        assert 0 <= m["motion"][0] < 5 and events[-1][1]-events[-2][1] < 50
        return
    assert m["frames"][0] <= events[0][2] and m["frames"][-1] >= up["t"]
    knob = m["knob"]
    indices = [next(i for i, ev in enumerate(values) if near(v, ev)) for _, v in knob]
    assert indices == sorted(set(indices)) and indices[-1] == 24
    m["response"] = [t-events[i][1] for i, (t, _) in zip(indices, knob)]
    assert min(m["response"]) >= 0
    if fit:
        matched = [next(i for i, e in enumerate(events[:-1])
                        if abs(d["submitAt"]-d["inputMs"]-e[1]) < .01) for d in m["linear"]]
        assert matched and matched == sorted(set(matched)) and matched[-1] == 24
    else:
        assert not m["linear"]


def check_loss(m, row):
    seq = row["seq"]
    assert m["up"]["ack"] <= seq <= m["up"]["last"]
    assert seq not in {s for event, s, _ in m["queue"] if event == "replaced"}
    expected = m["start"] if seq == m["base"] else m["captures"][seq-m["base"]-1][1]
    assert row["q"] == 2 and near(expected, row["ev"])
    assert m["lost"] == m["up"]["last"]-seq
    assert (m["lost"] == 0) == near(row["ev"], m["up"]["ev"])


def gated(log, pattern, extra=(), *, member=None):
    lines = log.read_text(encoding="utf8").splitlines()
    gate, end = json.loads(lines[0]), json.loads(lines[-1])
    assert gate["event"] == "acquired" and gate["kind"] == "measure"
    assert end["event"] == "released" and gate["run"] == end["run"] and end["exit"] == 0
    if member is not None:
        # One whole paired experiment under a single device acquisition.
        # Never manufacture per-case lock receipts or accept a partial batch.
        index,count = member
        assert 0 <= index < count
        starts = [i for i,s in enumerate(lines) if re.fullmatch(pattern,s)]
        assert len(starts)==count and len({lines[i] for i in starts})==count
        assert sum(s.startswith("exit ") for s in lines)==count
        assert all(s.startswith("exit 0 active 0 ") for s in lines if s.startswith("exit "))
        lines = lines[starts[index]:(starts+[len(lines)-1])[index+1]]
        assert sum(s.startswith("exit ") for s in lines)==1
    assert any(s.startswith("exit 0 active 0 ") for s in lines)
    name, = [s for s in lines if re.fullmatch(pattern, s)]
    source, mode, _ = name.split("-")
    home = log.parent / name
    for script in ("controller.cjs", "stream.cjs", "slide.cjs", *extra):
        assert (home/script).read_bytes() == Path(__file__).with_name(script).read_bytes()
    assert not (home/"app/slow").exists()
    with next(home.glob("activity-*.csv")).open(newline="") as f:
        activity = list(csv.DictReader(f))
    idle = [v for v in activity if v["phase"] == "start"]
    assert len(idle) == 24 and sum(v["phase"] == "exit" for v in activity) == 20
    free = [int(v["free"]) for v in idle]
    assert min(free) >= (5400 if source == "raw" else 4096) and max(free)-min(free) <= 128
    assert all(0 <= float(v["cpu"]) < 40 and int(v["gpu"]) < 40 for v in idle)
    assert all(int(v["free"]) >= 512 and int(v["temp"]) < 85 for v in activity)
    steps = [json.loads(line) for line in (home/"steps.jsonl").read_text(encoding="utf8").splitlines()]
    inputs = []
    for p in ("seed.json", "target.arw" if source == "raw" else "reference.png"):
        with (home/p).open("rb") as f:
            inputs.append(file_digest(f, "sha256").digest())
    return dict(home=home, source=source, mode=mode, steps=steps, inputs=inputs,
                start=datetime.fromisoformat(gate["time"]), end=datetime.fromisoformat(end["time"]),
                cpu=max(float(r["cpu"]) for r in idle), gpu=max(int(r["gpu"]) for r in idle),
                entry=min(free), low=min(int(r["free"]) for r in activity),
                temp=max(int(r["temp"]) for r in activity))


def read(log):
    data = gated(log, r"(win|raw)-slide_(fit|zoom|paced)_(ab|ba)-\w+")
    mode, home, source, steps = (data[k] for k in ("mode", "home", "source", "steps"))
    _, view, order = mode.split("_")
    assert [s["n"] for s in steps] == ["host-ready", "open", "held", *order, "release", "killed", "offer", "pass"]
    m = json.loads((home/"metrics.json").read_text(encoding="utf8"))
    assert m["mode"] == mode and m["interval"] == (80 if view == "paced" else 16)
    base = 4  # held write, rotation, linked framing, first reset
    for phase in (*order, "kill"):
        part = m[phase]
        assert part["rect"] == m["a"]["rect"] and part["base"] == base
        gesture(part, view, phase)
        base += len(part["changes"])+1
    release, killed, offer, applied = steps[-4:]
    row = killed["draft"]
    assert release["commit"] == m["kill"]["up"]["last"] and release["stop"] == m["kill"]["stop"]
    assert killed["saved"] == .25 and near(killed["live"], m["kill"]["up"]["ev"])
    assert offer["state"] == "available" and applied["state"] == "empty"
    assert offer["q"] == applied["q"] == 2 and offer["ev"] == applied["saved"] == row["ev"]
    check_loss(m["kill"], row)
    recovered(home, source, row["seq"], row["ev"], process_version=2)
    return dict(**data, view=view, order=order, metrics=m)


def first_host(m):
    up = m["events"][-1][2]
    return min((t-up for t in m["host"] if 0 <= t-up <= 700), default=None)


def summary(parts):
    latency, gaps, frames, linear, host, trailing, versions = [], [], [], [], [], [], []
    for m in parts:
        latency.extend(m["response"])
        events = m["events"]
        times = [x[1] for x in events[:-1]]
        gaps.extend(b-a for a,b in zip(times, times[1:]))
        lo, hi = events[0][2], events[-1][2]
        frames.extend(b-a for a,b in zip(m["frames"], m["frames"][1:]) if a < hi and b > lo)
        linear.extend(d["inputMs"] for d in m["linear"])
        host.append(sum(lo <= x < hi for x in m["host"]))
        versions.append(sum(lo <= x < hi for x in m["images"]))
        assert m["end"]-hi >= 700
        after = first_host(m)
        if after is not None:
            trailing.append(after)

    def timing(v):
        return (len(v), *distribution(v), sum(x >= 33 for x in v), sum(x >= 50 for x in v)) if v else ()
    return dict(knob=timing(latency), gap=timing(gaps), frames=timing(frames),
                linear=timing(linear), published=versions, presented=host, after=timing(trailing))


def report(logs):
    if not __debug__ or len(logs) not in (4, 8):
        raise ValueError("give four or eight complete gate logs in acquisition order with assertions enabled")
    trials = list(map(read, logs))
    assert all(a["start"] < a["end"] <= b["start"] < b["end"] for a,b in zip(trials, trials[1:]))
    assert all(t["inputs"] == trials[0]["inputs"] for t in trials)
    assert all(t["metrics"]["a"]["rect"] == trials[0]["metrics"]["a"]["rect"] for t in trials)
    print("max CPU/GPU, entry, minimum free, temperature", max(t["cpu"] for t in trials),
          max(t["gpu"] for t in trials), min(t["entry"] for t in trials),
          min(t["low"] for t in trials), max(t["temp"] for t in trials))
    for view in sorted({t["view"] for t in trials}):
        data = [t["metrics"] for t in trials if t["view"] == view]
        orders = [m["mode"].split("_")[-1] for m in data]
        assert orders in (["ab","ba","ba","ab"], ["ba","ab","ab","ba"])
        for m in data:
            kill = m["kill"]
            up, events = kill["up"], kill["events"]
            def replacements(q):
                return sum(x[0] == "replaced" for x in q)
            print(m["mode"], "edits, replaced, kill edits, replaced, lost", len(m["b"]["changes"]),
                  replacements(m["b"]["queue"]["events"]), len(kill["changes"]),
                  replacements(kill["queue"]), kill["lost"], "move to up, last edit to up handler end, kill upper",
                  round(events[-1][1]-events[-2][1], 2), round(up["t"]-kill["changes"][-1][0], 2),
                  round(kill["stop"][1], 2))
        for key in ("a", "b"):
            print(view, key, summary([m[key] for m in data]))
        print("first host after up, A/B", [
            [round(t, 2) if (t := first_host(m[k])) is not None else None for k in ("a", "b")] for m in data])
        print("per gesture p95, A/B", [[distribution(m[k]["response"])[1] for k in ("a", "b")] for m in data])


if __name__ == "__main__":
    report([Path(p) for p in sys.argv[1:]])
