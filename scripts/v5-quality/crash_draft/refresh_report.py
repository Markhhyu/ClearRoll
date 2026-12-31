"""W14. Validate gated desktop receipts. Never emit file names or pixel data."""
import base64
import json
from pathlib import Path
import sqlite3
import struct
import sys

if __package__:
    from .decision_report import distribution, gated, near, recovered, sequenced, signals, trace
else:
    from decision_report import distribution, gated, near, recovered, sequenced, signals, trace


def references(draws, samples):
    ref = [d for d in draws if d["reference"]]
    live = [d for d in draws if not d["reference"]]
    assert live and ref and draws == live+ref and live[-1]["t"] < ref[0]["t"]
    assert len(ref) == len(samples)+1 and ref[0]["exposure"] == .6875
    assert [d["exposure"] for d in ref[1:]] == [v for _,v in samples]
    assert len({tuple(d["view"]) for d in draws}) == 1
    for d in draws:
        assert len(base64.b64decode(d["pixels"],validate=True)) == 2048
    values = {d["exposure"]:d["pixels"] for d in ref}
    assert len(set(values.values())) == len(values) == len(ref)
    return live, values, ref[0]["view"][2]


def pixels(draws, samples, start, end, *, software=False):
    """Exact check against a second render of the same unrounded sequence."""
    live, values, fmt = references(draws,samples)
    linear = [d for d in live if start <= d["t"] <= end and d["exposure"] is not None]
    assert linear and linear[-1]["exposure"] == samples[-1][1]
    assert all(d["pixels"] == values[d["exposure"]] for d in linear)
    # Also report non-slider draws between first and last local submissions.
    # The settled host output may differ from the interactive approximation.
    # The clock can tie. The encoder's order disambiguates a host draw
    # between two pointer updates, or a stale local draw after settlement.
    first = next(i for i,d in enumerate(live) if d is linear[0])
    assert live[first:first+len(linear)] == linear
    settled = live[first+len(linear):]
    assert all(d["t"] >= end and d["exposure"] is None for d in settled)
    if software:
        assert not settled
        return dict(exact=len(linear),format=fmt)
    return dict(exact=len(linear),other=0,settled=len(settled),format=fmt,
                **terminal(settled,values,fmt,samples[-1][1]))


def terminal(settled, values, fmt, last):
    assert settled
    def rgb(blob):
        b = base64.b64decode(blob)
        if fmt == "rgba16float":
            return [x for p in struct.iter_unpack("<4e",b) for x in p[:3]]
        if fmt == "rgb10a2unorm":
            return [(int.from_bytes(b[i:i+4],"little") >> shift) & 1023
                    for i in range(0,len(b),4) for shift in (0,10,20)]
        return [n for i,n in enumerate(b) if i%4 != 3]
    target = rgb(settled[-1]["pixels"])
    errors = {ev:sum(abs(x-y) for x,y in zip(rgb(blob),target))/len(target) for ev,blob in values.items()}
    assert all(errors[last] < e for v,e in errors.items() if v != last)
    return dict(closest=min(errors,key=errors.get),finalMae=round(errors[last],3),
                undoMae=round(errors[.6875],3))


def no_linear(draws, samples, start, end):
    """Separate negative control. This must never pass pixels()."""
    live, values, fmt = references(draws,samples)
    assert all(d["exposure"] is None for d in live)
    settled = [d for d in live if d["t"] >= end]
    during = [d for d in live if start <= d["t"] < end]
    return dict(failure="no linear draws",other=len(during),settled=len(settled),format=fmt,
                **terminal(settled,values,fmt,samples[-1][1]))


def screen(web, info, test, eager, *, software=False, negative=False, missed_release=False, received=25):
    move = web["moves"][1]
    start,end = move["start"],move["end"]
    samples = move["samples"]
    assert 2 <= received <= 25 and len(samples) == len({v for _,v in samples}) == received
    undo = info["undo"]
    assert web["edits"][1]["input"] <= undo <= web["edits"][1]["t"]
    assert 240 <= start-undo <= 350
    delays = [ms for event,t,*ms in info["timing"] if event == "delay" and undo <= t <= start]
    assert delays and all(d == [0 if eager else 450] for d in delays)
    ready = [t for event,t,*_ in info["timing"] if event == "ready" and undo < t < end]
    draws = info["draws"]
    assert all(a["t"] <= b["t"] for a,b in zip(draws,draws[1:]))
    seen = [d for d in draws if start <= d["t"] <= end and d["exposure"] is not None]
    kept = [(i,sample) for i,sample in enumerate(samples) if i+1 not in move["missing"]]
    assert len(seen) == len(kept) and (software or len(kept) == move["draws"])
    assert not seen or (ready and min(ready) <= seen[0]["t"])
    pointer = web["pointer"][26:26+received]
    lags = []
    for draw, (i,(t,v)) in zip(seen,kept):
        assert not draw["reference"] and near(draw["exposure"],v)
        assert pointer[i][3] <= draw["t"] <= t
        lags.append(draw["t"]-pointer[i][2])
    stamps = [start,*[d["t"] for d in seen],end]
    if missed_release:
        # W17 negative control. No gesture was armed. Require exactly one
        # same-photo fallback between release and capture of the final edit.
        assert not software and eager and test in ("time","pixels")
        assert not seen and move["draws"] == 0 and move["missing"] == list(range(1,received+1))
        repaired, = info["repairs"]
        assert end <= repaired <= web["edits"][2]["t"]
    else:
        assert len(info["repairs"]) == int(eager and test == "zoom")
    # Keep the actual second gesture separate from the warm-up and any retry.
    gaps = [b[2]-a[2] for a,b in zip(pointer,pointer[1:])]
    assert len(gaps) == received-1 and min(gaps) >= 0
    ret = dict(interval=round(start-undo,2), ready=[round(t-undo,2) for t in ready],
               duration=round(end-start,2), inputs=distribution(gaps),
               first=round(stamps[1]-start,2) if seen else None,
               longest=round(max(b-a for a,b in zip(stamps,stamps[1:])),2),
               missing=move["missing"], lag=distribution(lags))
    if test == "time" and not software:
        knobs = [(t,v) for t,v in web["knob"] if start <= t <= end]
        assert len(knobs) == len(samples)
        assert all(near(v,s) for (_,v),(_,s) in zip(knobs,samples))
        ret["knob"] = distribution([t-p[2] for (t,_),p in zip(knobs,pointer)])
        drain, = [t for name,n,t,_ in web["events"] if name == "drain" and n == 3]
        ret["firstDownToDrain"] = round(drain-web["pointer"][0][2],2)
    if negative:
        assert test == "pixels" and not software and move["missing"] == list(range(1,26))
        ret["canvas"] = no_linear(draws,samples,start,end)
    elif test == "pixels":
        ret["canvas"] = pixels(draws,samples,start,end,software=software)
    else:
        assert all("pixels" not in d and not d["reference"] for d in draws)
    return ret


def preview_receipt(web,tick):
    assert 0 < tick <= 25
    events = [name for name,n,_,v in web["events"]
              if n == 3 and v == tick and name in ("sent","preview","replace","dropped")]
    assert events == ["sent","preview"]


def lost_decision(home,data,tick):
    """A failed release is not a third edit. Check the partial preview separately."""
    w = data["web"]
    g = w["moves"][1]
    assert [e["kind"] for e in w["edits"]] == ["up","undo"]
    assert w["visible"] == {"state":"moving","n":3} and not w["failed"]
    assert not any(n >= 3 and event in ("submit","receipt") for event,n,*_ in w["events"])
    assert g["sameHistory"] and g["outcome"] == "up" and w["history"] == [3,0,.6875]
    assert g["history"] == [2,1,.6875] and len(w["changes"]) == 2
    preview_receipt(w,tick)
    assert 0 < tick <= len(g["samples"]) and data["disk"] == dict(n=2,seq=6,kind="undo",ev=.6875,tick=tick)
    assert len(w["pointer"]) == 52 and all(e[-1] for e in w["pointer"])
    rect = data["rect"]
    for e,(_,v) in zip(w["pointer"][26:51],g["samples"],strict=True):
        assert abs(e[1]-(rect["x"]+(v+3)*rect["width"]/6)) < .001
    assert w["pointer"][-1][0] == "pointerup" and w["pointer"][-1][1] == w["pointer"][-2][1]
    con = sqlite3.connect((home/"app/draft.sqlite").resolve().as_uri()+"?mode=ro",uri=True)
    try:
        assert con.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert con.execute("SELECT n,kind FROM decision").fetchall() == [(2,"undo")]
        assert con.execute("SELECT seq,body,closed FROM slot").fetchall() == [(6,None,1)]
    finally:
        con.close()
    return dict(lost=True,tick=tick,requested=g["samples"][-1][1])


def zoom_release(z, g, info, eager):
    assert z["before"] == [True,20,sum(i <= 20 for i in g["missing"])]
    assert z["before"][2] < 20 and z["after"] == info["releaseView"] == [False,2]
    assert len(g["samples"]) == 25 and g["samples"][19][0] <= z["t"] <= g["samples"][20][0]
    assert g["missing"][-5:] == list(range(21,26))
    linear = [d["t"] for d in info["draws"] if d["exposure"] is not None and d["t"] >= g["start"]]
    assert linear and max(linear) <= z["t"]
    if eager:
        repaired, = info["repairs"]
        assert repaired >= g["end"]
    else:
        assert not info["repairs"]


def replay(d, *, negative=False, missed_release=False, window_points=None):
    home, steps, mode = d["home"],d["steps"],d["mode"]
    _,arm,test = mode.split("_")
    assert arm in ("base","eager") and test in ("pixels","time","cancel","zoom")
    assert (home/"app.log").read_text(encoding="utf8",errors="replace").count('"core":"native-vulkan"') >= 3
    data = json.loads((home/"metrics.json").read_text(encoding="utf8"))
    web, info = data["web"],data["refresh"]
    assert mode == data["mode"] and (arm,test) == (info["arm"],info["test"])
    assert web == json.loads((home/"trace.json").read_text(encoding="utf8"))
    assert [x["n"] for x in steps] == ["host-ready","open","held","decision","killed","offer","pass"]
    dec,killed,offer,applied = steps[-4:]
    row = killed["draft"]
    assert web["saving"] and killed["saved"] == .25 and killed["live"] == dec["live"] == web["history"][2]
    assert dec["status"] == web["visible"] and dec["durable"] == data["disk"]
    assert row["q"] == 2 and row["seq"] == data["disk"]["seq"] and row["ev"] == dec["candidate"]["ev"]
    if test == "zoom":
        zoom_release(data["zoom"],web["moves"][1],info,arm=="eager")
    if test == "zoom" and arm == "base":
        result = lost_decision(home,data,row["tick"])
        assert near(row["ev"],web["moves"][1]["samples"][row["tick"]-1][1])
        state = "preview"
    else:
        result = trace(home,data,"run_live" if test == "cancel" else "repeat_live",False,None,
                       window_points=window_points)
        assert not row.get("tick") and row["seq"] == 7
        assert near(row["ev"],web["moves"][-1]["samples"][-1][1]) and near(row["ev"],killed["live"])
        state = "available"
    assert offer == dict(n="offer",ev=row["ev"],q=2,state=state)
    assert applied == dict(n="pass",state="empty",saved=row["ev"],q=2)
    recovered(home,d["source"],row["seq"],row["ev"],process_version=2)
    if test == "pixels":
        assert data["settleMs"] == (4000 if d["source"] == "raw" else 1350)
        first_ref = next(row for row in info["draws"] if row["reference"])
        assert first_ref["t"] >= web["moves"][1]["end"] + data["settleMs"] - 1
    result["adapter"] = info["adapter"]
    result.update(mode=mode,state=state,ev=row["ev"],
                  screen=screen(web,info,test,arm=="eager",negative=negative,missed_release=missed_release,
                                received=25 if window_points is None else len(window_points)))
    return result


def software_batch(batch):
    hold = batch.name.startswith("delayed-")
    assert json.loads((batch/"complete.json").read_text()) == (["base","eager"] if hold else [1,2,3,4])
    summaries = []
    order = (("base",True),("eager",True)) if hold else (("base",False),("eager",False),("eager",True),("base",True))
    for arm,cut in order:
        home, = batch.glob(arm+("-cut-*" if cut else "-fit-*"))
        data = json.loads((home/"trace.json").read_text())
        w,info = data["web"],data["info"]
        verified = json.loads((home/"verified.json").read_text())
        assert verified.get("hold",False) == hold
        assert (info["arm"],info["test"]) == (arm,"zoom" if cut else "pixels")
        assert (verified["arm"],verified["interrupt"]) == (arm,cut)
        m = w["moves"][1]
        lost = cut and arm == "base"
        if hold:
            preview_receipt(w,20)
            assert not any(k=="sent" and n==3 and v>20 for k,n,t,v in w["events"])
            assert any(k=="dropped" and n==3 and v==25 for k,n,t,v in w["events"])
            assert any(k=="preview" and n==3 and v==20 and t>=m["end"] for k,n,t,v in w["events"])
            assert not lost or verified["tick"] == 20
        assert len(w["moves"]) == 2 and m["history"] == [0,1,.6875] and m["sameHistory"]
        assert w["history"] == [1,0,.6875 if lost else -2.0625]
        assert not w["failed"] and m["outcome"] == "up"
        assert w["edits"][1]["kind"] == "undo" and w["edits"][1]["seq"] == 6
        assert len(w["pointer"]) == 52 and all(e[-1] for e in w["pointer"])
        assert w["pointer"][-1][0] == "pointerup" and w["pointer"][-1][1] == w["pointer"][-2][1]
        assert all(m["missing"].count(i) == int(cut) for i in range(21,26))
        assert len(m["missing"]) == verified["missed"] and verified["draws"] == 25-verified["missed"] > 0
        if not lost:
            sequenced(w,"repeat","live",data["r"],True)
            signals(w,"live",1)
            assert verified["state"] == "available" and verified["seq"] == 7
            assert verified["ev"] == -2.0625
        else:
            assert len(w["edits"]) == 2 and w["visible"] == {"state":"moving","n":3}
            assert not any(n>=3 and name in ("submit","receipt") for name,n,*_ in w["events"])
            assert verified["seq"] == 6 and verified["state"] == "preview"
            tick = verified["tick"]
            preview_receipt(w,tick)
            assert verified["ev"] == m["samples"][tick-1][1]
            positions = [8+int(45*i/22+.5) for i in range(23)]+[56,54]
            for row,(_,v),x in zip(w["pointer"][26:51],m["samples"],positions,strict=True):
                assert row[1] == data["r"]["x"]+64-x and v == (64-x)*6/64-3
        con = sqlite3.connect((home/"app/draft.sqlite").resolve().as_uri()+"?mode=ro",uri=True)
        try:
            assert con.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            assert con.execute("SELECT n,kind FROM decision").fetchall() == ([(2,"undo")] if lost else [(3,"up")])
            assert con.execute("SELECT seq,body,closed FROM slot").fetchall() == [(verified["seq"],None,1)]
        finally:
            con.close()
        sidecar, = (home/"app").rglob("*.spektra.json")
        assert json.loads(sidecar.read_text(encoding="utf8"))["adjustments"]["exposure"] == verified["ev"]
        verified["screen"] = screen(w,info,info["test"],arm=="eager",software=True)
        summaries.append(verified)
    return summaries


def batch(logs):
    trials = [gated(log,r"(win|raw)-refresh_\w+-\w+",("decision.cjs","refresh.cjs")) for log in logs]
    modes = [d["mode"] for d in trials]
    if any(m.endswith("_time") for m in modes):
        assert modes == ["refresh_"+a+"_time" for a in ("base","eager","eager","base")]
        assert all(a["end"] < b["start"] for a,b in zip(trials,trials[1:]))
        assert all(d["inputs"] == trials[0]["inputs"] and d["source"] == trials[0]["source"] for d in trials)
    return [replay(d) for d in trials]


if __name__ == "__main__":
    if not __debug__ or len(sys.argv)<2:
        raise SystemExit("pass complete gate logs with assertions enabled")
    if sys.argv[1] == "--no-linear":
        log, = map(Path,sys.argv[2:])
        d = gated(log,r"(win|raw)-refresh_\w+-\w+",("decision.cjs","refresh.cjs"))
        print(json.dumps(replay(d,negative=True)))
        raise SystemExit(0)
    paths = list(map(Path,sys.argv[1:]))
    for summary in software_batch(paths[0]) if len(paths)==1 and paths[0].is_dir() else batch(paths):
        print(json.dumps(summary))
