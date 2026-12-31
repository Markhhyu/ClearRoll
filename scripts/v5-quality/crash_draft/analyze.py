"""Replay four W10 gate logs in acquisition order. Never emit source paths or document data."""
import csv
from datetime import datetime
import json
from math import ceil
from pathlib import Path
import re
import sqlite3
from statistics import median
import sys


def check_queue(q, policy, first, count, rows=None, *, at_release=False):
    assert not q["failed"]
    if not at_release:
        assert q["depth"] == 0 and q["ack"] == first + count - 1
    events = q["events"]
    assert all(a[2] <= b[2] for a, b in zip(events, events[1:]))
    pending, sent, peak, next_seq = [], None, 0, first
    pos, ack = 0, first - 1

    def require(kind, seq):
        nonlocal pos
        assert pos < len(events) and events[pos][:2] == [kind, seq]
        pos += 1

    while pos < len(events):
        kind, seq, _ = events[pos]
        if kind == "input":
            require("input", next_seq)
            next_seq += 1
            if policy == "merge" and pending:
                require("replaced", pending.pop(0))
            pending.append(seq)
        else:
            assert sent is not None
            require("ack", sent)
            ack, sent = sent, None
        if sent is None and pending:
            sent = pending.pop(0)
            require("sent", sent)
        peak = max(peak, len(pending) + int(sent is not None))
        if rows and kind == "input":
            row = rows[seq-first]
            assert (row["seq"], row["sent"], row["ack"]) == (seq, sent, ack)
    assert next_seq == first + count and peak == q["peak"] and ack == q["ack"]
    if not at_release:
        assert not pending and sent is None


def check_plan(m, stop):
    on, off, kill = m["on"], m["off"], m["kill"]
    parts = [off, on, kill] if stop == "0" else [on, off, kill]
    assert [p["base"] for p in parts] == [m["turned"]["ack"] + 1 + 25*i for i in range(3)]
    assert all(not {"ack", "sent", "seq", "failed"}.intersection(row) for row in off["rows"])
    lo, hi = kill["stopMs"]
    assert 0 <= lo <= hi and (hi < 50 if stop == "0" else 90 <= lo and hi < 150)


def recovered(home, source, seq, ev, *, process_version=None):
    # Rebuild the expected full document independently of the WebView and its controller.
    db = home / "app" / "draft.sqlite"
    con = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        assert con.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert con.execute("SELECT seq,body,closed FROM slot").fetchall() == [(seq, None, 1)]
    finally:
        con.close()
    record, = (home / "app").rglob("*.spektra.json")
    doc = json.loads(record.read_text(encoding="utf8"))
    seed = json.loads((home / "seed.json").read_text(encoding="utf-8-sig"))
    want = seed["A" if source == "win" else "B"]["raw"]
    want.pop("source", None)
    if process_version is not None:
        want["processVersion"] = process_version
    doc.pop("source")
    assert "_spkRevision" not in doc
    want["adjustments"]["exposure"] = ev
    want["geometry"]["quarterTurns"] = 2
    for edge in ("filmEdge", "dateBack"):
        want["params"][edge]["framing"] = "0.000000,0.000000,1.000000,1.000000,0.0000,2,0,0"
    assert doc == want


def read(log):
    lines = log.read_text(encoding="utf8").splitlines()
    start, end = json.loads(lines[0]), json.loads(lines[-1])
    assert start["event"] == "acquired" and start["kind"] == "measure"
    assert end["event"] == "released" and start["run"] == end["run"] and end["exit"] == 0
    assert any(x.startswith("exit 0 active 0 ") for x in lines)
    name, = [x for x in lines if re.fullmatch(r"(win|raw)-\w+-\w+", x)]
    home = log.parent / name
    source, mode, _ = name.split("-")
    policy, speed, stop = mode.split("_")
    assert policy in ("each", "merge") and speed in ("normal", "slow") and stop in ("0", "100")
    for script in ("controller.cjs", "stream.cjs"):
        assert (home / script).read_bytes() == Path(__file__).with_name(script).read_bytes()
    with next(home.glob("activity-*.csv")).open(newline="") as file:
        activity = list(csv.DictReader(file))
    idle = [r for r in activity if r["phase"] == "start"]
    assert len(idle) == 24 and len([r for r in activity if r["phase"] == "exit"]) == 20
    free = [int(r["free"]) for r in idle]
    assert min(free) >= (5400 if source == "raw" else 4096) and max(free)-min(free) <= 128
    assert all(0 <= float(r["cpu"]) < 40 and int(r["gpu"]) < 40 for r in idle)
    assert all(int(r["free"]) >= 512 and int(r["temp"]) < 85 for r in activity)
    m = json.loads((home / "metrics.json").read_text(encoding="utf8"))
    assert m["mode"] == mode
    steps = [json.loads(line) for line in (home / "steps.jsonl").read_text(encoding="utf8").splitlines()]
    assert [v["n"] for v in steps] == ["host-ready", "open", "held", "killed", "offer", "pass"]
    killed, offer, applied = steps[-3:]
    assert killed["saved"] == .25 and killed["live"] == 1 and applied["state"] == "empty"
    assert offer["state"] == "available" and applied["saved"] == offer["ev"] == killed["draft"]["ev"]
    assert applied["q"] == offer["q"] == killed["draft"]["q"] == 2
    check_queue(m["turned"], policy, m["turned"]["events"][0][1], 2)
    on, kill = m["on"], m["kill"]
    check_plan(m, stop)
    check_queue(on["queue"], policy, on["base"] + 1, 24, on["rows"])
    for part in (on, m["off"], kill):
        rows = part["rows"]
        assert len(rows) == 24
        for i, r in enumerate(rows, 1):
            assert r["live"] == ([1 if i in (6, 24) else .75 + (i-1)/64, 2, True])
            if part is not m["off"]:
                assert part["base"] + i == r["seq"] and not r["failed"]
                assert part["base"] <= r["ack"] < r["sent"] <= r["seq"]
                if i > 1:
                    prev = rows[i-2]
                    assert r["ack"] >= prev["ack"] and r["sent"] >= prev["sent"]
        assert all(a["t"] < b["t"] and a["reply"] <= b["start"] for a, b in zip(rows, rows[1:]))
        if part is not kill:
            frames = part["frames"]
            assert frames[0] <= rows[0]["t"] and frames[-1] >= rows[-1]["t"] + rows[-1]["cost"]
    seq = killed["draft"]["seq"]
    last = kill["rows"][-1]
    assert last["ack"] <= seq <= last["seq"] and last["seq"] - seq == kill["lost"]
    assert 0 <= kill["lost"] <= 24
    assert offer["ev"] == (.6875 if kill["lost"] == 24 else kill["rows"][23-kill["lost"]]["live"][0])
    recovered(home, source, seq, offer["ev"])
    lo, hi = on["visibleMs"]
    assert 0 <= lo <= hi <= on["drainedMs"]
    return dict(source=source, policy=policy, speed=speed, stop=stop, data=m,
                start=datetime.fromisoformat(start["time"]), end=datetime.fromisoformat(end["time"]),
                cpu=max(float(r["cpu"]) for r in idle), gpu=max(int(r["gpu"]) for r in idle),
                free=min(int(r["free"]) for r in activity))


def distribution(values):
    return [round(v, 2) for v in (median(values), sorted(values)[ceil(.95*len(values))-1], max(values))]


def inputs(parts):
    cost, gaps, frames, drift = [], [], [], []
    for p in parts:
        rows, ticks = p["rows"], p["frames"]
        cost.extend(r["cost"] for r in rows)
        gaps.extend(b["t"]-a["t"] for a, b in zip(rows, rows[1:]))
        drift.append(rows[-1]["t"]-rows[0]["t"]-23*16)
        frames.extend(b-a for a, b in zip(ticks, ticks[1:])
                      if b > rows[0]["t"] and a < rows[-1]["t"] + rows[-1]["cost"])
    def tails(values):
        return [len(values), sum(v >= 33 for v in values), sum(v >= 50 for v in values)]
    return dict(call=distribution(cost), gap=distribution(gaps), gaps=tails(gaps),
                frame=distribution(frames), frames=tails(frames), drift=distribution(drift))


def report(logs):
    if not __debug__ or len(logs) not in (4, 8):
        raise ValueError("provide one or two complete ordered four-run blocks with assertions enabled")
    trials = list(map(read, logs))
    assert len({(r["source"], r["speed"]) for r in trials}) == 1
    assert len({x["start"] for x in trials}) == len(trials)
    assert len({r["stop"] for r in trials}) == len(logs)//4
    assert all(a["start"] < a["end"] <= b["start"] < b["end"] for a, b in zip(trials, trials[1:]))
    for i in range(0, len(logs), 4):
        block = trials[i:i+4]
        assert len({r["stop"] for r in block}) == 1
        assert [r["policy"] for r in block] in (["each", "merge", "merge", "each"],
                                                ["merge", "each", "each", "merge"])
    print("idle CPU/GPU max, free minimum", max(x["cpu"] for x in trials),
          max(x["gpu"] for x in trials), min(x["free"] for x in trials))
    for r in trials:
        m = r["data"]
        on, kill = m["on"], m["kill"]
        print(m["mode"], "visible, total, drained, sent, peak, busy, stop, lost",
              [round(x, 2) for x in on["visibleMs"]], round(on["totalMs"], 2), round(on["drainedMs"], 2),
              sum(e[0] == "sent" for e in on["queue"]["events"]), on["queue"]["peak"], on["busy"],
              [round(x, 2) for x in kill["stopMs"]], kill["lost"])
    for left, right in zip(trials[::2], trials[1::2]):
        a, b = sorted((left, right), key=lambda r: r["policy"])
        x, y = (v["data"]["on"]["visibleMs"] for v in (a, b))
        print("first", left["policy"], "each minus merge", round(x[0]-y[1], 2), round(x[1]-y[0], 2))
    for policy in ("each", "merge"):
        selected = [r["data"] for r in trials if r["policy"] == policy]
        for key in ("visibleMs", "totalMs", "drainedMs"):
            print(policy, key, distribution([r["on"][key][1] if key == "visibleMs" else r["on"][key]
                                              for r in selected]))
        for group in ("off", "on"):
            print(policy, group, inputs([r[group] for r in selected]))


if __name__ == "__main__":
    report([Path(p) for p in sys.argv[1:]])
