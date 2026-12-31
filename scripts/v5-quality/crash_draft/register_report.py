"""W18. Validate real slider dispositions before counting any missed frames."""
from collections import Counter
from hashlib import file_digest
import json
from pathlib import Path
import sys

if __package__:
    from .release_report import launches, gated, replay
else:
    from release_report import launches, gated, replay

ARMS = ("early","late","retry")
REASONS = ("absent","stale","busy","original","decode","owner","draw","ok")


def verify_point(reason, slot, owner, flight, previous, painted):
    assert reason in REASONS and flight in (0,1)
    assert slot >= 0 and owner == previous and (reason == "absent") == (slot == 0)
    assert painted == int(reason == "ok")
    if reason not in ("absent","stale"):
        assert flight == int(reason == "busy")
    if reason in ("owner","draw","ok"):
        assert (owner != 0 and owner != slot) == (reason == "owner")
    return slot if painted else owner


def require_complete(web):
    assert [len(m["samples"]) for m in web["moves"]] == [25,25], "incomplete drag"
    assert len(web["pointer"]) == 52 and all(web["pointer"][i][0]=="pointerup" for i in (25,51)), "missing release"
    assert len(web["edits"]) == 3 and all("input" in e for e in web["edits"]), "missing input clock"


def check_knobs(web):
    for move in web["moves"]:
        values = [v for t,v in web["knob"] if move["start"] <= t <= move["end"]]
        assert values == [v for _,v in move["samples"]], "missing or reordered control response"


def inspect(data):
    web, gap = data["web"],data["gap"]
    assert gap["policy"] == "full" and data["refresh"]["adapter"] == "nvidia"
    pointer = web["pointer"][26:-1]
    move = web["moves"][1]
    assert len(pointer) == len(move["samples"]) == 25
    undo = data["refresh"]["undo"]
    events = gap["events"]
    assert all(a[1] <= b[1] for a,b in zip(events,events[1:]))
    release, = [i for i,e in enumerate(events) if e[0]=="releaseOwner" and e[1]>=move["end"]]
    assert events[release][1] <= web["edits"][2]["t"]
    rows = [e for e in events[:release] if e[1]>=undo]
    ready = [t for name,t,*_ in data["refresh"]["timing"] if name=="ready" and undo<t<move["end"]]
    active_times = [e[1] for e in rows if e[0]=="active"]
    assert len(ready)==len(active_times) and all(a<=r<a+2 for a,r in zip(active_times,ready))
    assert len(ready)==sum(e[0]=="register" for e in rows)
    gen, = [e[2] for e in rows if e[0]=="requestOn"]
    reasons, periods = [], []
    active,owner = None,0
    old = [e for e in events if e[0] in ("active","dispose","releaseOwner") and e[1]<undo]
    if old:
        last = old[-1]
        active = last[2] if last[0]!="dispose" else (0 if last[2]==last[3] else last[3])
    highest = max([0]+[e[2] for e in old])
    flight = pending = None
    painted = 0
    for j,(name,t,a,b) in enumerate(rows):
        if name == "active":
            assert j>0 and a > highest and b == gen and rows[j-1][0]=="register" and rows[j-1][2] == gen
            highest = active = a
        elif name == "dispose":
            assert active is None or b == active
            if b == a:
                active = 0
        elif name in ("requestOn","fullOn"):
            assert a == gen and flight is None
            flight = name[:-2]
        elif name in ("requestOff","fullOff"):
            assert a == gen and flight == name[:-3]
            flight = None
        elif name == "flight":
            assert pending is None and b == gen and a == int(flight is not None)
            pending = (t,a)
        elif name == "linear":
            assert pending and a == gen
            painted += 1
        elif name.startswith("attempt."):
            i = len(reasons)
            assert pending and pointer[i][3] <= pending[0] <= t <= move["samples"][i][0]
            reason = name.split(".")[1]
            assert a == active and (reason != "ok") == (i+1 in move["missing"])
            owner = verify_point(reason,a,b,pending[1],owner,painted)
            reasons.append(reason)
            periods.append(flight)
            pending,painted = None,0
    assert not pending and len(reasons) == 25 and events[release][2:] == [active,owner]
    assert reasons.count("ok") == move["draws"]
    return rows,reasons,periods


def chart(rows, reasons, periods, arm):
    # Use event order when timestamps tie. Treat a failed control as a
    # failed run, never silently bucket a different race with it.
    where = lambda key: [i for i,e in enumerate(rows) if e[0] == key]
    active = where("active")
    starts = where("fullOn")
    gates = [e[2:] for e in rows if e[0]=="linearGate"]
    early, retry = arm == "early", arm == "retry"
    assert gates[0] == [1,300 if early else 440]
    assert all(p=="full" for r,p in zip(reasons,periods) if r=="busy")
    steps = [i for i,e in enumerate(rows) if e[0].startswith("attempt.")]
    assert all(r=="absent" for i,r in zip(steps,reasons) if i < active[0])
    if early:
        assert len(active) == len(gates) == 1 and not starts and not where("fullGate")
        assert reasons[-1] == "ok"
    else:
        start, = starts
        finish, = where("fullOff")
        hold, = where("fullGate")
        assert rows[hold][2:] == [1,180] and start < hold < finish
        initial,replace = where("replacePrint")
        assert initial < start < active[0] < replace < finish
        assert len(active) == 1+int(retry) and len(gates) <= 2
        assert gates[1:] == [[2,0 if retry else 420]]
        assert all(r=="busy" for i,r in zip(steps,reasons) if active[0] < i < replace)
        assert "busy" in reasons
        # Distinguish an entry that is still present but invalid from one
        # actually unregistered by the canvas cleanup after a replacement.
        key = rows[active[0]][2]
        disposed, = [i for i in where("dispose") if rows[i][2:] == [key,key]]
        assert replace < disposed and (not retry or disposed < active[1])
        assert any(i>disposed and r=="absent" for i,r in zip(steps,reasons))
        assert all(r in ("stale","absent") for i,r in zip(steps,reasons)
                   if i > replace and (not retry or i < active[1]))
        if retry:
            assert finish < active[1] and reasons[-1]=="ok"
        else:
            assert "ok" not in reasons


def batch(group, logs):
    arms = {"timing":ARMS+ARMS[::-1],"pixels":ARMS,"raw":("raw",)}[group]
    assert len(arms)==len(logs) and len({p.parent for p in logs})==1
    mode = "pixels" if group=="pixels" else "time"
    extra = ("decision.cjs","refresh.cjs","gap.cjs")
    if group != "raw":
        extra += ("register.cjs",)
    prefix = "raw" if group=="raw" else "win"
    trials = [gated(f,rf"{prefix}-refresh_eager_{mode}-\w+",extra) for f in logs]
    assert all(a["end"] < b["start"] for a,b in zip(trials,trials[1:]))
    with (logs[0].parent/"rust"/"release"/"clearroll.exe").open("rb") as f:
        digest = file_digest(f,"sha256").hexdigest()
    baseline, reports = None,[]
    for trial,arm in zip(trials,arms):
        home = trial["home"]
        launches([json.loads(s) for s in (home/"launches").read_text().splitlines()],"release",digest)
        assert (home/"profile").read_text()=="release" and (home/"gap-mode").read_text()=="full"
        assert not (home/"window-mode").exists()
        data = json.loads((home/"metrics.json").read_text(encoding="utf8"))
        require_complete(data["web"])
        check_knobs(data["web"])
        move = data["web"]["moves"][1]
        missed = move["draws"] == 0
        main = replay(trial,missed_release=missed,negative=missed and mode=="pixels")
        rows,reasons,periods = inspect(data)
        if arm != "raw":
            assert (home/"race").read_text()==arm
            chart(rows,reasons,periods,arm)
        else:
            assert not (home/"race").exists() and not any(e[0].endswith("Gate") for e in rows)
        ref = [(d["view"],d["exposure"],d["pixels"]) for d in data["refresh"]["draws"] if d["reference"]]
        same = trial["inputs"],data["rect"],[v for _,v in move["samples"]],ref
        if baseline is None:
            baseline = same
        assert same == baseline
        offsets = {key:[round(t-data["refresh"]["undo"],2) for tag,t,*_ in rows if tag==key]
                   for key in ("active","replacePrint","dispose","fullOn","fullOff","thumbOn","thumbOff")}
        first_active = next((i for i,e in enumerate(rows) if e[0]=="active"),len(rows))
        before = sum(e[0]=="attempt.absent" for e in rows[:first_active])
        mismatch = sum(slot>0 and owner>0 and owner!=slot
                       for tag,_,slot,owner in rows if tag.startswith("attempt."))
        web = data["web"]
        drained, = [t for name,n,t,_ in web["events"] if name=="drain" and n==3]
        total = drained - web["pointer"][0][2]
        reports.append(dict(arm=arm,counts=Counter(reasons),points=reasons,offsets=offsets,
                            before=before,after=reasons.count("absent")-before,mismatch=mismatch,
                            overlap=sum(r=="stale" and p=="full" for r,p in zip(reasons,periods)),
                            first=reasons.index("ok")+1 if not missed else None,
                            fallback=missed,receipt=main["receipt"][-1],drain=main["drain"],
                            firstDownToDrain=round(total,2),knob=main["knob"],screen=main["screen"],
                            entry=trial["entry"],low=trial["low"],temp=trial["temp"]))
    return reports


if __name__ == "__main__":
    if not __debug__ or len(sys.argv)<3:
        raise SystemExit("timing | pixels | raw, then all gate logs in order")
    for result in batch(sys.argv[1],[Path(p) for p in sys.argv[2:]]):
        print(json.dumps(result))
