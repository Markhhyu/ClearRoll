"""W12. Replay one balanced quartet or an independent protection case."""
import json
from math import floor
from pathlib import Path
import sqlite3
from statistics import median
import sys

if __package__:
    from .analyze import check_queue, recovered
    from .slide_report import gated, near
else:
    from analyze import check_queue, recovered
    from slide_report import gated, near


def motion(m, action):
    drag = m["drag"]
    a = drag["photo"]
    assert drag["ready"] and drag["fit"] and drag["pv"] == 2 and drag["enabled"]
    assert drag["base"] == m["parent"] and not a["fault"] and a["draws"] > 0
    assert drag["start"] == m["initial"] == (.75 if action == "same" else .6875)
    left, width, _, h = drag["rect"]
    assert width >= 32 and h > 0
    span = min(48, floor(width)-6)
    x = floor(left+(width-span)/2+.5)
    path = [x + floor(i*(span-3)/22+.5) for i in range(23)] + [x+span, x+span-2]
    if action == "same":
        path[-1] = floor(left+.625*width+.5)
    assert path == m["path"]
    events, calls = drag["events"], m["calls"]
    assert len(calls) == 25 and len(events) == 25 + (action == "up")
    assert all(a <= b <= c <= d for (a, b), (c, d) in zip(calls, calls[1:]))
    for i, (kind, stamp, t, pos, pid, buttons, valid) in enumerate(events):
        assert kind == ("pointerdown" if not i else "pointerup" if i == 25 else "pointermove")
        assert pid == events[0][4] and buttons == int(i != 25)
        # W11 valid includes the absence of modifiers. The only deliberate Shift
        # is at the end of the return-to-start gesture, checked below by value.
        assert valid or (action == "same" and i == 24)
        assert abs(pos-path[min(i, 24)]) < .001 and left < pos < left+width
        assert stamp <= t+1 and (i == 0 or (events[i-1][1] <= stamp and events[i-1][2] <= t))
    for clock in ([c[0] for c in calls], [e[1] for e in events[:25]]):
        assert 0 < median(b-a for a, b in zip(clock, clock[1:])) < 50
    values = [(e[3]-left)*6/width-3 for e in events[:25]]
    if action == "same":
        values[-1] = floor(values[-1]*4+.5)/4
        assert not events[24][-1] and values[-1] == m["initial"]
    if action == "up":
        up = drag["up"]
        assert up["held"] and near(up["ev"], values[-1]) and up["last"] == m["parent"]+1
        assert len(drag["changes"]) == len(drag["captures"]) == 1
        t, v = drag["changes"][0]
        seq, ev, recorded = drag["captures"][0]
        assert seq == up["last"] and near(v, values[-1]) and ev == v
        assert events[-1][2] <= t <= recorded <= up["t"]
        assert 0 <= events[-1][1] - events[-2][1] < 50
        check_queue({**up, "events": drag["queue"]}, "merge", seq, 1, at_release=True)
    else:
        assert not drag["changes"] and not drag["captures"]
    index = -1
    for t, ev in a["samples"]:
        i = next(i for i, v in enumerate(values) if i > index and near(v, ev))
        assert events[i][2] <= t
        index = i
    return values


def receipts(photo):
    sent, ack, replaced = set(), 0, set()
    prior = last = 0
    for kind, tick, t in photo["events"]:
        assert last <= t
        last = t
        if kind == "sent":
            assert prior == ack and prior < tick <= len(photo["samples"])
            assert tick not in replaced and t >= photo["samples"][tick-1][0]
            sent.add(tick)
            prior = tick
        elif kind == "ack":
            assert tick == prior and tick > ack
            ack = tick
        elif kind in ("replaced", "dropped"):
            assert tick not in sent and tick not in replaced and 0 < tick <= len(photo["samples"])
            replaced.add(tick)
        else:
            assert kind == "commit"
    n = len(photo["samples"])
    unseen = set(range(1, n+1)) - sent - replaced
    if n:
        assert min(sent) == 1
        assert not unseen or (photo.get("active") and unseen == {n} and prior > ack)
    return sent, ack


def classify(m, row, values, up):
    """Never infer that a release was committed from a matching exposure alone."""
    drag, parent = m["drag"], m["parent"]
    photo = drag["photo"]
    sent, ack = receipts(photo)
    seq, tick, ev = row["seq"], row.get("tick"), row["ev"]
    if up:
        assert drag["up"]["ack"] <= seq <= drag["up"]["last"]
    if seq != parent:
        assert up and seq == parent+1 and tick is None and near(ev, values[-1])
        return "confirmed", 0
    if tick is None:
        assert not ack and ev == m["initial"]
        return "start", None
    assert tick in sent and tick >= ack and near(ev, photo["samples"][tick-1][1])
    i = next(i for i, v in enumerate(values) if near(ev, v))
    return "preview", 24-i


def boundary(m, action, steps, values):
    d, parent = m["drag"]["photo"], m["parent"]
    sent, ack = receipts(d)
    assert steps[3]["n"] == "delayed" and steps[3]["tick"] == ack > 0
    assert d["active"] and d["prior"] == d["history"] == steps[3]["history"]
    u, r, initial = d["prior"]
    assert r > 0 and parent == 6 and initial == m["initial"] and max(sent) >= 6 > ack
    if action in ("gap", "rival"):
        assert steps[4] == dict(n="interrupted", action=action, tick=ack)
        if action == "gap":
            end = m["ended"]["photo"]
            assert [e[0] for e in end["events"][-2:]] == ["escape", "paused"]
            assert not end["active"] and end["history"] == d["prior"]
        assert steps[5]["draft"]["tick"] == ack
        return
    z = m["ended"]
    photo = z["photo"]
    events = photo["events"]
    assert not photo["fault"] and not photo["active"]
    assert events[:len(d["events"])] == d["events"]
    assert events[-1][:2] == ["stale", max(sent)]
    assert steps[4]["rejected"] == max(sent) and steps[4]["action"] == action
    assert steps[4]["history"] == m["history"] and steps[4]["parent"] == parent
    pointer = [e[0] for e in z["events"]]
    if action == "lost":
        pos = pointer.index("lostpointercapture")
        assert z["events"][pos][6] and pos < pointer.index("pointerup")
    if action == "cancel":
        assert not z["events"][pointer.index("pointercancel")][6]
    if action in ("escape", "cancel", "same", "switch"):
        reason = "pointercancel" if action == "cancel" else action
        assert [e[0] for e in events[-3:]] == [reason, "discarded", "stale"]
        assert m["sameHistory"] and m["history"] == [d["prior"]]
        assert not z["captures"] and steps[4]["seq"] == parent
        if action == "same":
            assert photo["samples"][-1][1] == initial and "pointerup" in pointer
        if action == "switch":
            assert steps[5] == dict(n="revisit", a=initial, b=.125, state="review")
            assert pointer[-2:] == ["pointermove", "pointerup"]
            assert steps[-1] == dict(n="pass", state="switched", saved=initial)
            return
        assert not z["changes"]
    else:
        assert action in ("full", "lost", "undo") and events[-2][0] == "commit"
        pattern = [True, False, True, False] if action == "undo" else [True]
        assert len(z["changes"]) == len(z["captures"]) == len(m["history"]) == len(pattern)
        for i, changed in enumerate(pattern):
            exp = values[-1] if changed else initial
            a, b, v = m["history"][i]
            assert (a,b) == (u+changed, int(not changed)) and near(v, exp)
            assert near(z["changes"][i][1], exp)
            assert z["captures"][i][:2] == [parent+i+1, v]
        assert steps[4]["seq"] == parent+len(pattern)
    row = steps[5]["draft"]
    assert "tick" not in row and row["seq"] == steps[4]["seq"] and near(row["ev"], m["history"][-1][-1])

def switch_files(home):
    files = list((home/"app").rglob("*.spektra.json"))
    assert len(files) == 2
    seed = json.loads((home/"seed.json").read_text(encoding="utf-8-sig"))
    ids = set()
    names = set()
    for file in files:
        doc = json.loads(file.read_text(encoding="utf8"))
        source = doc.pop("source")
        photo = Path(source["path"])
        names.add(photo.name)
        ids.add(source["windowsFileID"])
        assert photo.parent == home.resolve() and photo.stat().st_size == source["size"]
        a = photo.name == "reference.png"
        want = json.loads(json.dumps(seed["A"]["raw"]))
        want.pop("source", None)
        want["processVersion"] = 2
        want["adjustments"]["exposure"] = .6875 if a else .125
        want["geometry"]["quarterTurns"] = 2 if a else 0
        if a:
            for edge in ("filmEdge", "dateBack"):
                want["params"][edge]["framing"] = "0.000000,0.000000,1.000000,1.000000,0.0000,2,0,0"
        assert doc == want
    assert len(ids) == 2 and names == {"reference.png", "other.png"}


def read(log):
    data = gated(log, r"(win|raw)-(base|temp)_\w+-\w+", ("gesture.cjs",))
    home, mode, steps = (data[k] for k in ("home", "mode", "steps"))
    arm, action = mode.split("_")
    app_log = (home/"app.log").read_text(encoding="utf8", errors="replace")
    assert app_log.count('"core":"native-vulkan"') >= (2 if action == "rival" else 3)
    m = json.loads((home/"metrics.json").read_text(encoding="utf8"))
    assert m["mode"] == mode and (home/"app/release-held").exists() == (action == "switch")
    values = motion(m, action)
    seq = [s["n"] for s in steps]
    assert seq[:3] == ["host-ready", "open", "held"]
    photo = m["drag"]["photo"]
    assert bool(photo["samples"]) == (arm == "temp")
    if arm == "temp":
        assert photo["draws"] == len(photo["samples"])
        assert sum(e[0] == "commit" for e in photo["events"]) == int(action == "up")
    if action in ("up", "move"):
        assert not (home/"app/hold-preview").exists()
        assert seq[3:] == ["motion", "killed", "offer", "pass"]
        assert 0 <= m["stop"][0] <= m["stop"][1] < 50 and steps[3]["stop"] == m["stop"]
        assert m["parent"] == 4 and near(values[-1], steps[3]["wanted"])
        assert photo["active"] == (arm == "temp" and action == "move")
        if arm == "base":
            assert not photo["events"]
        if action == "move":
            assert photo["history"][-1] == m["initial"]
        assert json.loads((home/"motion.json").read_text(encoding="utf8")) == m
    else:
        assert arm == "temp" and (home/"app/old-preview").exists()
        pause = action in ("gap", "rival")
        assert seq[3:5] == ["delayed", "interrupted" if pause else "fenced"]
        assert (home/"app/release-old-preview").exists() != pause
        assert seq[5:] == (["revisit", "pass"] if action == "switch" else ["killed", "offer", "pass"])
        boundary(m, action, steps, values)
    con = sqlite3.connect((home/"app/draft.sqlite").resolve().as_uri()+"?mode=ro", uri=True)
    try:
        assert con.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        temp = con.execute("SELECT parent,tick,body FROM gesture").fetchall()
        if action == "switch":
            assert temp == [(6, -1, None)]
            switch_files(home)
        elif action == "rival":
            assert len(temp) == 1 and temp[0][:2] == (6, steps[3]["tick"])
            assert json.loads(temp[0][2])["adjustments"]["exposure"] == steps[5]["draft"]["ev"]
        else:
            assert not temp
    finally:
        con.close()
    result = {}
    if action != "switch":
        killed, offer, applied = steps[-3:]
        row = killed["draft"]
        assert killed["saved"] == .25 and offer["q"] == row["q"] == 2 and row["ev"] == offer["ev"]
        assert offer["state"] == ("preview" if "tick" in row else "available")
        if action in ("up", "move", "rival", "gap"):
            status, lag = classify(m, row, values, action == "up")
            result.update(status=status, lag=lag, ev=round(row["ev"], 6), tick=row.get("tick"))
        if action == "rival":
            assert applied == dict(n="pass", state="review", saved=.25)
            record, = (home/"app").rglob("*.spektra.json")
            assert json.loads(record.read_text(encoding="utf8"))["adjustments"]["exposure"] == .25
        else:
            assert applied == dict(n="pass", state="empty", q=2, saved=row["ev"])
            recovered(home, data["source"], row["seq"], row["ev"], process_version=2)
    gaps = [b[1]-a[1] for a,b in zip(m["drag"]["events"], m["drag"]["events"][1:25])]
    result.update(draws=photo["draws"], samples=len(photo["samples"]), stop=m.get("stop"),
                  median=round(median(gaps), 2), maximum=round(max(gaps), 2))
    return dict(**data, result=result, rect=m["drag"]["rect"])


def order(parts):
    modes = [p["mode"] for p in parts]
    if modes[0].endswith(("_up", "_move")):
        assert modes in (["base_move", "temp_move", "temp_move", "base_move"],
                         ["temp_up", "base_up", "base_up", "temp_up"])
        assert all(p["rect"] == parts[0]["rect"] for p in parts)
    else:
        assert len(parts) == 1
    assert all(p["inputs"] == parts[0]["inputs"] and p["start"] < p["end"] for p in parts)
    assert all(a["end"] <= b["start"] for a,b in zip(parts, parts[1:]))


if __name__ == "__main__":
    if __debug__ and len(sys.argv) == 3 and sys.argv[1] == "--diagnostic":
        p = read(Path(sys.argv[2]))
        assert p["mode"].endswith(("_move", "_up"))
        print("INDIVIDUAL TRACE ONLY - INCOMPLETE BLOCK", p["mode"], json.dumps(p["result"]))
        raise SystemExit(0)
    if not __debug__ or len(sys.argv) not in (2, 5):
        raise SystemExit("provide a protection case or a quartet with assertions on")
    parts = [read(Path(p)) for p in sys.argv[1:]]
    order(parts)
    for p in parts:
        print(p["mode"], json.dumps(p["result"]))
    print("entry, low, cpu, gpu, temperature", min(p["entry"] for p in parts),
          min(p["low"] for p in parts), *(max(p[k] for p in parts) for k in ("cpu", "gpu", "temp")))
