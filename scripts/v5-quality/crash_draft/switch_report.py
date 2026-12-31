"""Replay a complete direction-balanced switch pair from its exclusive gate."""
from hashlib import file_digest
import json
from pathlib import Path
import sqlite3
import sys

if __package__:
    from .slide_report import gated
    from .switch_group import ORDER
else:
    from slide_report import gated
    from switch_group import ORDER


def check(data, arm, route):
    assert data["policy"]==arm and data["route"]==route
    events,end = data["events"],data["end"]
    assert all(x[1]<=y[1] for x,y in zip(events,events[1:]))
    where = lambda tag: [i for i,e in enumerate(events) if e[0]==tag]
    def one(tag):
        i, = where(tag)
        return i
    held,go,cancel,receipt,done = map(one,("held","go","cancel","receipt","done"))
    assert held < one("downHold") < go < cancel < receipt < done
    assert events[one("downHold")][2:4]==[1,1]
    assert events[receipt][1]-events[cancel][1]>=549
    assert all(e[4:]==["A","initial"] for e in events[held:receipt+1])
    if route=="back":
        assert cancel < one("back") < receipt
    elif route=="readback":
        assert receipt < one("read") < one("back") < done
    else:
        assert not where("back")
    if route=="back" and arm=="fence":
        assert not where("read")
    else:
        assert receipt < one("read") < done
    target = route=="next" or (route=="back" and arm=="prior")
    if target:
        assert one("read") < one("select") < done
    else:
        assert not where("select") and end["same"]
    assert end["hasEngine"] and end["full"] and not end["conflict"]
    assert end["error"] == (route=="fail")
    if arm=="fence":
        assert not where("rearm")
        assert receipt < one("outcome") < done
        assert events[one("outcome")][2:4]==[2 if where("back") else 1,int(not target)]
        assert events[one("outcome")][4]==("B" if target else "A")
        assert cancel < one("transfer") < one("park") < receipt
        assert events[one("transfer")][2:4]==events[held][2:4]
        assert events[one("park")][2]==events[held][2]
        if target:
            assert not where("resume")
            assert all(i>one("select") for i in where("queued") if i>held)
        else:
            assert one("outcome") < one("resume") < done
            assert events[one("resume")][2:4]==events[one("park")][2:4]
            assert all(i>one("resume") for i in where("queued") if i>held)
    else:
        assert cancel < one("rearm") < receipt and not where("park")
        assert events[one("rearm")][2:4]==events[held][2:4]
        assert one("rearm") < where("fullOn")[0] < receipt
    # Match each render and publication to the scheduler generation, photo and engine.
    expected = (["A"] if arm=="prior" or not target else []) + (["B"] if target else [])
    starts,pubs,ends = map(where,("fullOn","published","fullOff"))
    assert len(starts)==len(pubs)==len(ends)==len(expected)
    for name,i,j,k in zip(expected,starts,pubs,ends):
        assert i<j<k and events[i][2]==events[j][2]==events[k][2]
        assert events[j][3]==1
        if name=="A":
            assert events[i][2]==events[held][2]
            assert arm=="prior" or i>one("resume")
            assert not target or j<one("select")
        else:
            assert one("select")<i and events[i][2]!=events[held][2]
        owner = [name,"initial" if name=="A" else "other"]
        assert all(events[t][4:]==owner for t in (i,j))
        assert any(held<q<i and events[q][2]==events[i][2] and events[q][4:]==owner
                   for q in where("queued"))
    assert events[done][4:]==owner
    offsets = {tag:[round(events[i][1]-events[go][1],1) for i in where(tag)]
               for tag in ("back","receipt","read","select","resume","fullOn","published")}
    return dict(outcome=expected[-1],early=sum(i<receipt for i in starts),
                published=expected,wait=round(events[receipt][1]-events[cancel][1],1),
                msFromGo=offsets)


def replay(route, log):
    with (log.parent/"rust/release/clearroll.exe").open("rb") as f:
        binary = file_digest(f,"sha256").hexdigest()
    marks = [s.split() for s in log.read_text(encoding="utf8").splitlines()
             if s.startswith(("start ","complete "))]
    assert len(marks)==4
    baseline = None
    for i,arm in enumerate(ORDER[route]):
        mode = arm+"-"+route
        start,end = marks[i*2:i*2+2]
        assert start[:2]==["start",mode] and int(start[2])>=20000 and end==["complete",mode]
        r = gated(log,r"win-temp_switch-[\w-]+",("gesture.cjs","hold.cjs","switch.cjs"),member=(i,2))
        home = r["home"]
        assert (home/"switch-mode").read_text()==mode
        assert (home/"profile").read_text()=="release"
        launches = [json.loads(s) for s in (home/"launches").read_text().splitlines()]
        assert len(launches)==2 and all(x["profile"]=="release" and x["identity"]==binary for x in launches)
        assert (home/"app.log").read_text(encoding="utf8",errors="replace").count('"core":"native-vulkan"')>=3
        steps = r["steps"]
        assert [s["n"] for s in steps]==["host-ready","open","held","delayed","drained","cold","pass"]
        assert steps[-2]==dict(n="cold",a=.6875,q=2,b=.125,review=True)
        assert steps[-1]==dict(n="pass",state="switched",saved=.6875)
        m = json.loads((home/"metrics.json").read_text(encoding="utf8"))
        assert m["switch"]==json.loads((home/"navigation.json").read_text(encoding="utf8"))
        assert m["mode"]=="temp_switch" and m["initial"]==.6875
        drag = m["drag"]
        assert len(drag["events"])==len(m["path"])==25
        assert drag["photo"]["active"] and drag["photo"]["draws"]>0
        assert not drag["changes"] and not drag["captures"]
        assert m["history"]==[drag["photo"]["prior"]] and m["history"][0][-1]==.6875
        final = m["ended"]["photo"]
        assert not final["active"] and not final["fault"]
        kinds = [e[0] for e in final["events"]]
        assert kinds.count("discarded")==1 and kinds[-1]=="stale" and "commit" not in kinds
        assert steps[3]["tick"]<6<=steps[4]["stale"] and m["parent"]==steps[4]["parent"]
        db = sqlite3.connect((home/"app/draft.sqlite").as_uri()+"?mode=ro&immutable=1",uri=True)
        try:
            assert db.execute("PRAGMA quick_check").fetchone()==("ok",)
            assert db.execute("SELECT parent,tick,body FROM gesture").fetchall()==[(m["parent"],-1,None)]
            seq,body,closed = db.execute("SELECT seq,body,closed FROM slot WHERE id=1").fetchone()
            assert seq==m["parent"] and not closed
            doc = json.loads(body)
            assert doc["adjustments"]["exposure"]==.6875 and doc["geometry"]["quarterTurns"]==2
        finally:
            db.close()
        same = r["inputs"],m["path"],drag["rect"],m["history"]
        if baseline is None:
            baseline = same
        assert same==baseline
        print(mode,check(m["switch"],arm,route),{k:r[k] for k in ("entry","low","temp","cpu","gpu")},
              dict(draws=drag["photo"]["draws"],stored=steps[3]["tick"],late=steps[4]["stale"]))


if __name__=="__main__":
    if not __debug__ or len(sys.argv)!=3:
        raise SystemExit("switch_report.py next|fail|back|readback MEASURE.log")
    replay(sys.argv[1],Path(sys.argv[2]).resolve(strict=True))
