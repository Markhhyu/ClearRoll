"""Verify a complete W19 pair under its original exclusive gate."""
from collections import Counter
from hashlib import file_digest
import json
from pathlib import Path
import sys

if __package__:
    from .drag_report import complete, read_trial
    from .register_report import inspect, chart, replay
else:
    from drag_report import complete, read_trial
    from register_report import inspect, chart, replay


def terminal(events, generation, up):
    # Require publication, not just a scheduled or started timer.
    select = lambda tag: [i for i,r in enumerate(events) if r[0]==tag]
    live, = select("requestOn")
    cleared, = select("requestOff")
    queued, = select("queued")
    start, = select("fullOn")
    thumb, = select("thumbOn")
    done, = select("thumbOff")
    finish, = select("fullOff")
    draft, full = select("replacePrint")
    assert live < draft < cleared < queued < start < full < thumb < done < finish
    current = events[live][2]
    assert current>generation
    assert all(events[k][2]==current for k in (cleared,queued,start,thumb,done,finish))
    assert not select("rearm")
    assert events[queued][1]>=up
    return [round(events[k][1]-up,2) for k in (draft,queued,full,finish)]


def check(data, policy, raw):
    rows,reasons,phases = inspect(data)
    web = data["web"]
    m = web["moves"][1]
    is_hold = policy=="hold"
    down, = [e for e in rows if e[0]=="downHold"]
    assert down[2]==int(is_hold) and m["start"]<=down[1]<=m["samples"][0][0]
    gen, = [e[2] for e in rows if e[0]=="requestOn"]
    events = data["gap"]["events"]
    release, = [i for i,e in enumerate(events) if e[0]=="releaseOwner" and e[1]>=m["end"]]
    tail = events[release+1:]
    held = [e for e in rows if e[0]=="held"]
    assert down[3]==len(held) and len(held)<=int(is_hold)
    if held:
        job, = [e for e in rows if e[0]=="queued"]
        assert job[2]==gen and job[2:]==held[0][2:]
        assert job[1]<=m["start"]<=held[0][1]<=down[1]
        retired, = [e for e in tail if e[0]=="retired"]
        assert retired[2:]==job[2:]
        assert not any(e[0]=="fullOn" for e in rows)
    if raw:
        assert not any(e[0].endswith("Gate") for e in events)
        assert bool(held)==is_hold, "RAW comparison missed pending timer"
        if not is_hold:
            queued, = [e for e in rows if e[0]=="queued"]
            started, = [e for e in rows if e[0]=="fullOn"]
            assert queued[2]==gen==started[2] and queued[1]<=down[1]<started[1]
    elif not is_hold:
        queued, = [e for e in rows if e[0]=="queued"]
        started, = [e for e in rows if e[0]=="fullOn"]
        assert queued[2]==gen==started[2] and queued[1]<=down[1]<started[1]
        chart(rows,reasons,phases,"late")
    else:
        assert held and [e[2:] for e in rows if e[0]=="linearGate"]==[[1,440]]
        assert not any(e[0] in ("fullGate","fullOn","fullOff") for e in rows)
        active, = [i for i,e in enumerate(rows) if e[0]=="active"]
        attempts = [i for i,e in enumerate(rows) if e[0].startswith("attempt.")]
        assert reasons==["absent" if i<active else "ok" for i in attempts]
        assert reasons[-1]=="ok" and reasons[0]=="absent"
    up = web["edits"][-1]["input"]
    costs = terminal(tail,gen,up)
    registered = [round(e[1]-m["start"],2) for e in rows if e[0]=="active"]
    return dict(counts=Counter(reasons), held=bool(held), registered=registered, post=costs,
                total=round(up-web["pointer"][0][2]+costs[-1],2))


def compare(group,log):
    raw = group=="raw"
    test = "pixels" if group=="pixels" else "time"
    arm = {"timing":"ABBA","raw":"ABBA","pixels":"AB"}[group]
    with (log.parent/"rust/release/clearroll.exe").open("rb") as f:
        digest = file_digest(f,"sha256").hexdigest()
    lines = log.read_text(encoding="utf8").splitlines()
    marks = [s.split() for s in lines if s.startswith(("start ","complete "))]
    assert len(marks)==len(arm)*2
    baseline, reports = None,[]
    for i,key in enumerate(arm):
        policy = "plain" if key=="A" else "hold"
        first,last = marks[2*i:2*i+2]
        assert first[:3]==["start",str(i+1),policy] and int(first[3])>=20000
        assert last==["complete",str(i+1),policy]
        trial,data = read_trial(log,policy,digest,test,(i,len(arm)),raw)
        complete(data)
        move = data["web"]["moves"][1]
        missed = move["draws"]==0
        main = replay(trial,missed_release=missed,negative=missed and test=="pixels")
        report = check(data,policy,raw)
        ref = [(d["view"],d["exposure"],d["pixels"]) for d in data["refresh"]["draws"] if d["reference"]]
        same = trial["inputs"],data["rect"],[v for _,v in move["samples"]],ref
        if baseline is None:
            baseline = same
        assert same==baseline
        screen = main["screen"]
        reports.append(dict(arm=policy,**report,receipt=main["receipt"][-1],drain=main["drain"],
                            screen=screen,knob=main["knob"],entry=trial["entry"],low=trial["low"],
                            temp=trial["temp"]))
    return reports


if __name__=="__main__":
    if not __debug__ or len(sys.argv)!=3:
        raise SystemExit("hold_report.py timing|pixels|raw GROUP.log")
    for row in compare(sys.argv[1],Path(sys.argv[2])):
        print(json.dumps(row))
