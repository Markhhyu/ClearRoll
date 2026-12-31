"""W19. Diagnose first-drag termination independently of the draft recorder."""
from collections import Counter
from hashlib import file_digest
import json
from pathlib import Path
import sys

if __package__:
    from .register_report import gated, launches, check_knobs, require_complete
else:
    from register_report import gated, launches, check_knobs, require_complete


def signature(data, index):
    web = data["web"]
    move = web["moves"][index]
    rows = [e for e in data["capture"] if e[2]==index+1]
    names = [e[0] for e in rows]
    down, = [r for r in rows if r[0]=="pointerdown"]
    up, = [r for r in rows if r[0]=="pointerup"]
    finish, = [r for r in rows if r[0]=="finish"]
    kind = finish[4]
    assert kind in ("pointerup","lostpointercapture") and finish[5]
    assert down[3]==up[3] and down[4:7]==[1,True,True] and up[4:6]==[0,True]
    assert rows.index(down)<names.index("begin")<rows.index(finish)
    assert names.count("begin")==1 and "abandon" not in names and "pointercancel" not in names
    assert finish[1]<=move["end"] and move["outcome"]=="up"
    assert len(move["samples"])>=finish[3]
    edit = web["edits"][2*index]
    assert edit["kind"]=="up" and edit["t"]>=move["end"]
    if kind=="pointerup":
        assert rows.index(up)<rows.index(finish) and up[8] and edit["input"]==up[-1]
    else:
        loss, = [r for r in rows if r[0]=="lostpointercapture"]
        assert names.index("gotpointercapture")<rows.index(loss)<rows.index(finish)<rows.index(up)
        assert loss[3]==down[3] and loss[5:8]==[True,True,False] and "input" not in edit
        assert len(move["samples"])<25 and edit["t"]<=up[1]
    return dict(kind=kind, count=len(move["samples"]), interval=round(up[1]-finish[1],2),
                events=Counter(names), focus=[e[0] for e in rows if e[0] in ("blur","focus","visible")])


def read_trial(log, policy, digest, test="time", member=None, raw=False):
    extra = ("decision.cjs","refresh.cjs","gap.cjs","drag.cjs")
    if not raw:
        extra += ("register.cjs",)
    if member is not None:
        extra += ("hold.cjs",)
    source = "raw" if raw else "win"
    trial = gated(log,rf"{source}-refresh_eager_{test}-\w+",extra,member=member)
    home = trial["home"]
    launches([json.loads(s) for s in (home/"launches").read_text().splitlines()],"release",digest)
    for name,value in (("profile","release"),("gap-mode","full"),("drag",policy)):
        assert (home/name).read_text()==value
    assert not (home/"window-mode").exists()
    if raw:
        assert not (home/"race").exists()
    else:
        assert (home/"race").read_text()=="late"
    data = json.loads((home/"metrics.json").read_text(encoding="utf8"))
    assert data["web"]==json.loads((home/"trace.json").read_text(encoding="utf8"))
    assert all(a[1]<=b[1] for a,b in zip(data["capture"],data["capture"][1:]))
    return trial,data


def complete(data):
    require_complete(data["web"])
    check_knobs(data["web"])
    assert not any(r[0] in ("blur","visible","drop") for r in data["capture"])
    for i in (0,1):
        result = signature(data,i)
        assert result["kind"]=="pointerup" and result["count"]==25
        rows = [e for e in data["capture"] if e[2]==i+1]
        names = [e[0] for e in rows]
        assert names.index("gotpointercapture") < names.index("pointerup") < names.index("finish")
        assert names.index("finish") < names.index("lostpointercapture")
        assert names.count("lostpointercapture")==names.count("gotpointercapture")==1
        assert names.count("pointermove")==24
        assert all(e[8] for e in rows if e[0].startswith("pointer"))


def compare(logs):
    assert len(logs)==2 and logs[0].parent==logs[1].parent
    with (logs[0].parent/"baseline.exe").open("rb") as f:
        digest = file_digest(f,"sha256").hexdigest()
    bad,loss = read_trial(logs[0],"loss",digest)
    good,natural = read_trial(logs[1],"watch",digest)
    assert bad["inputs"]==good["inputs"] and bad["end"]<good["start"]
    assert natural["rect"]==loss["rect"]
    complete(natural)
    first = signature(loss,0)
    assert first["kind"]=="lostpointercapture" and first["count"]==9 and not first["focus"]
    assert signature(loss,1)["kind"]=="pointerup"
    rows = [e for e in loss["capture"] if e[2]==1]
    names = [e[0] for e in rows]
    assert names.count("pointermove")==24 and names.count("drop")==1
    assert names.index("drop")<names.index("lostpointercapture") and rows[names.index("lostpointercapture")][4]==1
    assert len(loss["web"]["pointer"])==51
    for data in (natural,loss):
        edits = data["web"]["edits"]
        assert edits[0]["history"][2]==data["web"]["moves"][0]["samples"][-1][1]
        assert edits[1]["kind"]=="undo" and edits[1]["history"][2]==.6875
    return first,signature(natural,0)


if __name__=="__main__":
    if not __debug__:
        raise SystemExit("assertions required")
    print(json.dumps(compare([Path(name) for name in sys.argv[1:]])))
