"""Independent W13 trace replay. No photo, machine identifiers or paths in output."""
import json
from math import ceil, floor
from pathlib import Path
import sqlite3
from statistics import median
import sys

if __package__:
    from .analyze import recovered
    from .slide_report import gated, near
else:
    from analyze import recovered
    from slide_report import gated, near


def signals(web, point, target, cut=None):
    events = web["events"]
    assert all(a[2] <= b[2] for a,b in zip(events,events[1:]))

    def when(kind, n, value=None):
        return [t for key, number, t, detail in events
                if key == kind and number == n and (value is None or value == detail)]

    lag, frames = [], []
    for i, edit in enumerate(web["edits"],1):
        kind = edit["kind"]
        assert edit["n"] == i and edit["input"] <= edit["t"]+1
        arm = point if target == i else "ack"
        submitted = when("submit",i)
        ack = when("receipt",i)
        done = "canceled" if kind == "cancel" else "saved"
        shown = when("label",i,"saved") + when("label",i,"canceled")
        if point == "plain":
            assert not ack and not submitted and not shown and when("label",i,"plain")
            continue
        pending, = when("label",i,"pending")
        assert pending >= edit["t"]
        if arm == "send":
            assert when("paused",i) and not submitted
        else:
            assert len(submitted) == 1 and submitted[0] >= pending
        if arm in ("send","commit","reply","fail"):
            assert not ack and not shown
            assert bool(when("error",i)) == (arm == "fail")
            continue
        if arm == "late":
            dropped, = when("superseded-error",i)
            assert not ack and not shown and when("frame",i+1,"saved")[0] <= cut <= dropped
            continue
        assert len(ack) == 1 and submitted[0] <= ack[0]
        assert ack == when("receipt",i,[i,kind,edit["seq"]])
        if arm in ("next","locked"):
            assert not shown and when("ignored",i)
            assert web["moves"][-1]["end"] <= web["edits"][-1]["t"] <= cut <= ack[0]
            if arm == "next":
                assert when("frame",i+1,"saved")[0] <= cut
            continue
        label, = when("label",i,done)
        assert shown == [label] and label >= ack[0]
        lag.append(ack[0]-edit["input"])
        frame = when("frame",i,done)
        if frame:
            assert frame[0] >= label
            frames.append(frame[0]-edit["input"])
    n = web["edits"][-1]["n"]
    state = {"plain":"plain","send":"pending","commit":"pending","reply":"pending",
             "fail":"failed"}.get(point,"canceled" if web["edits"][-1]["kind"] == "cancel" else "saved")
    assert web["visible"] == {"state":state,"n":n} and when("frame",n,state)
    text = {"plain":"未登记","failed":"未确认，请勿退出","pending":"登记中",
            "saved":"可恢复","canceled":"取消已登记"}
    assert web["label"] == f"{text[state]} · {n}"
    assert web["failed"] == (point == "fail")
    assert not when("error",n) or state == "failed"
    drained = when("drain",n)
    if point in ("plain","live","locked","next","late"):
        assert len(drained) == 1 and drained[0] >= max([e[2] for e in events if e[0] in
            ("receipt","preview","obsolete","submit","sent")] or [0])
    return lag, frames, drained[0]-web["edits"][-1]["input"] if drained else None


def sequenced(web, verb, point, rect, isolated, *, window_points=None):
    left, width = rect["x"], rect["width"]
    span = min(48, floor(width)-6)
    x = floor(left+(width-span)/2+.5)
    path = [x+floor(i*(span-3)/22+.5) for i in range(23)] + [x+span,x+span-2]
    pattern = ["up","undo","cancel","up"] if verb == "run" else (
        ["up","undo"] if verb == "undo" else [verb])
    if verb == "repeat":
        pattern = ["up","undo","up"]
    if verb == "same":
        pattern = ["cancel"]
    if point in ("next","locked","late"):
        pattern.append("up")
    assert [e["kind"] for e in web["edits"]] == pattern
    u,r,ev = web["moves"][0]["history"]
    assert (u,r,ev) == (0 if isolated else 2,0,.75 if verb == "same" else .6875)
    ptr, k, seq, changed = 0, 0, 4, []
    gaps, response, count = [], [], []
    for n, (kind,edit) in enumerate(zip(pattern,web["edits"]),1):
        assert edit["parent"] == seq and edit["n"] == n
        if kind == "undo":
            assert n == 2
            u, r, ev = u-1, r+1, .6875
        else:
            g = web["moves"][k]
            assert g["n"] == n and g["outcome"] == kind and g["sameHistory"]
            assert g["history"][:2] == [u,r] and near(g["history"][2],ev) and near(g["value"],ev)
            if isolated:
                assert g["fit"] is g["ready"] is g["draws"] is None
            else:
                assert g["fit"] and g["pv"] == 2
                misses = g.get("missing", [])
                assert misses == sorted(set(misses)) and all(1 <= t <= len(g["samples"]) for t in misses)
                assert g["draws"] + len(misses) == len(g["samples"])
                if not misses:
                    assert g["ready"] and g["draws"] > 0
            same = verb == "same" and k == 0
            reverse = k > 0 and kind == "up"
            expected = [2*x+span-v for v in path] if reverse else path
            if window_points is not None and reverse:
                assert not isolated and verb == "repeat" and point == "live" and k == 1
                expected = window_points
            count_in = len(expected)
            end = ptr+count_in+(kind == "up" or same)
            rows = web["pointer"][ptr:end]
            assert len(rows) == end-ptr
            for j,(name,pos,stamp,t,pid,buttons,valid) in enumerate(rows):
                assert valid and name == ("pointerdown" if j == 0 else "pointerup" if j == count_in else "pointermove")
                want = left+40 if same and j >= 24 else expected[min(j,count_in-1)]
                assert abs(pos-want) < .001 and left < pos < left+width
                assert pid == rows[0][4] and buttons == int(j != count_in) and stamp <= t+1
            assert rows[0][3] <= g["start"] <= g["end"] <= edit["t"]
            # CDP gives the difference of rounded endpoints. Project the
            # unrounded EV onto the rail at the existing 0.001 CSS px tolerance.
            # Document/knob comparisons below still use the actual preview EV.
            def index(value, start=-1):
                pos = left+(value+3)*width/6
                found = [j for j,e in enumerate(rows[:count_in]) if j > start and abs(e[1]-pos) < .001]
                assert len(found) == 1
                return found[0]
            i = -1
            for t,v in g["samples"]:
                i = index(v,i)
                assert rows[i][3] <= t <= g["end"]
            assert i >= 0
            if same:
                assert i == 24 and g["samples"][-1][1] == .75
            count.append(len(g["samples"]))
            gaps.extend(b[2]-a[2] for a,b in zip(rows,rows[1:count_in]))
            for t,v in web["knob"]:
                if g["start"] <= t <= g["end"]:
                    j = index(v)
                    assert any(near(w,v) for _,w in g['samples'])
                    assert t >= rows[j][2]-1
                    response.append(t-rows[j][2])
            if kind == "up":
                assert i == count_in-1 and rows[-1][3] <= g["end"] and near(rows[-1][2],edit["input"])
                u,r,ev = u+1,0,g['samples'][-1][1]
            ptr, k = end, k+1
        if kind != "cancel":
            seq += 1
            changed.append(ev)
        assert edit["seq"] == seq and edit["history"][:2] == [u,r] and near(edit["history"][2],ev)
    assert ptr == len(web["pointer"]) and k == len(web["moves"])
    assert web["history"] == web["edits"][-1]["history"]
    assert len(changed) == len(web["changes"]) and all(near(x,y) for x,(_,y) in zip(changed,web["changes"]))
    assert response and min(gaps) >= 0
    return gaps,response,count

def distribution(items):
    if not items:
        return []
    return [len(items), round(median(items),2), round(sorted(items)[ceil(.95*len(items))-1],2),
            round(max(items),2), sum(x>=33 for x in items), sum(x>=50 for x in items)]


def trace(home, data, name, isolated, cut, *, window_points=None):
    web = data["web"]
    verb,point = name.split("_")
    target = 2 if verb == "undo" else 1
    lag,shown,drain = signals(web,point,target,cut)
    gaps,knob,draws = sequenced(web,verb,point,data["r" if isolated else "rect"],isolated,
                                window_points=window_points)
    last = web["edits"][-1]["n"]
    n = 0 if point == "plain" else target-1 if point in ("commit","send","fail") else last
    item = web["edits"][n-1] if n else dict(kind="setup",seq=4,history=[0,0,.6875])
    seq,kind,ev = item["seq"],item["kind"],item["history"][2]
    con = sqlite3.connect((home/"app/draft.sqlite").resolve().as_uri()+"?mode=ro",uri=True)
    try:
        assert con.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert con.execute("SELECT * FROM gesture").fetchall() == []
        assert con.execute("SELECT n,kind FROM decision").fetchall() == [(n,kind)]
        assert con.execute("SELECT seq,body,closed FROM slot").fetchall() == [(seq,None,1)]
    finally:
        con.close()
    if isolated:
        verified = json.loads((home/"verified.json").read_text(encoding="utf8"))
        assert verified["name"] == name and verified["seq"] == seq
        file, = (home/"app").rglob("*.spektra.json")
        actual = json.loads(file.read_text(encoding="utf8"))["adjustments"]["exposure"]
        assert verified["ev"] == actual
        if verified["state"] == "preview":
            assert not n and point == "fail" and any(near(v,actual) for _,v in web["moves"][0]["samples"])
        else:
            assert near(actual,ev)
    else:
        assert web["saving"]
        disk = data["disk"]
        assert (disk["n"],disk["seq"],disk["kind"]) == (n,seq,kind) and near(ev,disk["ev"])
        assert bool(disk["tick"]) == (point in ("send","commit","fail") and verb != "undo")
        if point == "next" and verb == "cancel":
            a,b = data["shared"]
            assert 0 < a <= b <= len(web["moves"][1]["samples"])
    result = dict(arm=name,seq=seq,samples=draws,draws=[m["draws"] for m in web["moves"]],knob=distribution(knob),input=distribution(gaps),
                  receipt=[round(t,2) for t in lag],frames=[round(t,2) for t in shown],
                  drain=None if drain is None else round(drain,2))
    if cut:
        result["lead"] = round(cut-web["edits"][-1]["t"],2)
        result["interval"] = round(web["moves"][-1]["start"]-web["edits"][-2]["t"],2)
    return result


def desktop(log):
    d = gated(log,r"(win|raw)-decision_\w+-\w+",("decision.cjs",))
    home,steps,mode = d["home"],d["steps"],d["mode"]
    assert (home/"app.log").read_text(encoding="utf8",errors="replace").count('"core":"native-vulkan"') >= 3
    data = json.loads((home/"metrics.json").read_text(encoding="utf8"))
    assert data["mode"] == mode and data["web"] == json.loads((home/"trace.json").read_text(encoding="utf8"))
    name = mode.removeprefix("decision_")
    verb,point = name.split("_")
    overlap = ["overlap"] if point in ("next","locked") else []
    assert [s["n"] for s in steps] == ["host-ready","open","held",*overlap,"decision","killed","offer","pass"]
    dec,killed,offer,applied = steps[-4:]
    web = data["web"]
    assert (verb,point,web["visible"],data["disk"]) == (dec["action"],dec["point"],dec["status"],dec["durable"])
    assert killed["saved"] == .25 and killed["live"] == web["history"][2] == dec["live"]
    row = killed["draft"]
    tick = data["disk"]["tick"]
    assert row.get("tick",0) == tick and row["seq"] == data["disk"]["seq"]
    assert row["q"] == 2 and dec["candidate"]["ev"] == row["ev"]
    assert offer == dict(n="offer",ev=row["ev"],q=2,state="preview" if tick else "available")
    assert applied == dict(n="pass",state="empty",saved=row["ev"],q=2)
    if tick:
        assert 0 < tick < 6 and near(row["ev"],web["moves"][0]["samples"][tick-1][1])
    else:
        assert near(row["ev"],data["disk"]["ev"])
    if point in ("commit","locked","reply","next"):
        marker = "deciding" if point in ("commit","locked") else "decided"
        assert (home/"app"/marker).exists() and (home/"app"/("release-"+marker)).exists() == bool(overlap)
    recovered(home,d["source"],row["seq"],row["ev"],process_version=2)
    result = trace(home,data,name,False,data.get("cut"))
    result["state"] = offer["state"]
    return result


def rail(batch):
    expected = ["same_next","up_late","up_next","cancel_next","undo_next","up_locked","up_fail","cancel_fail","undo_fail",
                "run_plain","run_live","run_live","run_plain"]
    assert json.loads((batch/"complete.json").read_text(encoding="utf8")) == expected
    homes = sorted(batch.glob("*/trace.json"),key=lambda f:f.stat().st_mtime_ns)
    assert len(homes) == len(expected)
    results = []
    for path,name in zip(homes,expected):
        d = json.loads(path.read_text(encoding="utf8"))
        assert d["name"] == name
        results.append(trace(path.parent,d,name,True,d["cut"].get("t")))
    return results


if __name__ == "__main__":
    if not __debug__ or len(sys.argv)<2:
        raise SystemExit("pass a rail directory or complete desktop gate log(s), with assertions enabled")
    for arg in map(Path,sys.argv[1:]):
        for result in rail(arg) if arg.is_dir() else [desktop(arg)]:
            print(json.dumps(result))
