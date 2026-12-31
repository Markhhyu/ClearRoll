"""W21. Match the actual selected frame, input, publication and cold state."""
from datetime import datetime, timezone
from hashlib import file_digest
import json
from math import ceil
from pathlib import Path
import re
import sqlite3
from statistics import median
import sys

if __package__:
    from .raw_return import scripts
    from .return_pair import order
    from .slide_report import gated
else:
    from raw_return import scripts
    from return_pair import order
    from slide_report import gated


def check(m, route, arm, app_log=""):
    d,sw = m["follow"],m["switch"]
    assert sw["policy"]=="fence" and sw["route"]==route and d["mode"]==arm
    assert d["owners"] and d["error"]==(route=="fail")
    assert sw["end"]["hasEngine"] and sw["end"]["full"] and not sw["end"]["conflict"]
    e = sw["events"]
    assert all(x[1]<=y[1] for x,y in zip(e,e[1:]))
    assert all(x[4:]==["A","initial"] for x in e)
    indices = lambda tag: [i for i,x in enumerate(e) if x[0]==tag]
    def one(tag):
        i, = indices(tag)
        return i
    start,held,go,cancel,transfer,park,ack,outcome,resume = (
        indices("queued")[0],one("held"),one("go"),one("cancel"),one("transfer"),one("park"),
        one("receipt"),one("outcome"),one("resume"))
    assert start<held<go<cancel<transfer<park<ack<outcome<resume<one("done")
    assert not any(indices(k) for k in ("select","retired","drop","rearm"))
    assert e[held][2:4]==e[start][2:4]==e[transfer][2:4] and e[one("downHold")][2:4]==[1,1]
    assert e[resume][2:4]==e[park][2:4] and e[park][2]==e[held][2]
    assert e[outcome][2:4]==[1 if route=="fail" else 2,1]
    if route=="back":
        assert cancel<one("back")<ack and not indices("read")
    elif route=="readback":
        assert ack<one("read")<one("back")<outcome
    else:
        assert ack<one("read")<outcome and not indices("back")
    begin = e[outcome][1]
    assert abs(begin-d["outcome"])<5
    mode = arm.startswith("remaining")
    delay = max(0,e[start][1]+400-e[resume][1]) if mode else 400
    stamp,gen,requested = d["delay"]
    assert gen==e[held][2] and abs(requested-delay)<2 and abs(stamp-begin)<5
    starts,pubs,ends = map(indices,("fullOn","published","fullOff"))
    assert len(starts)==len(ends) and 1<=len(starts)<=2
    assert resume<indices("queued")[1]<starts[0] and e[starts[0]][2]==gen
    assert e[starts[0]][1]>=stamp+requested-2
    for i,j in zip(starts,ends):
        assert i<j and e[i][2]==e[j][2]
        assert any(resume<q<i and e[q][2]==e[i][2] for q in indices("queued"))
    assert all(a<b for a,b in zip(ends,starts[1:]))
    assert all(any(i<p<j and e[p][2]==e[i][2] and e[p][3]==1
                   for i,j in zip(starts,ends)) for p in pubs)
    assert starts[-1]<pubs[-1]<ends[-1]
    assert e[ends[-1]][1]<d["settled"]
    frames = d["frames"]
    full = [f for f in frames if f[0]=="full"]
    assert all(f[3] in ("presented","stale") for f in full)
    pairs = list(zip(starts,ends))
    superseded = len(full)!=len(starts)
    if superseded:
        # A superseded request can throw before recordRender receives any image.
        # Require independent evidence for this exact attempt. Never synthesize
        # a stale image, or accept an absent final frame.
        assert arm.endswith("edit") and len(full)==1 and len(starts)==2 and len(pubs)==1
        i,j = pairs.pop(0)
        on,off = e[i][1],e[j][1]
        press = d["moves"][0][2]
        assert on<press<off and any(press<=t<=off and k=="busy" for t,k in d["attempts"])
        pattern = (r"^\[([0-9-]+)\]\[([0-9:]+)\].*?\[INFO\] "
                   r"session: full render superseded after (\d+) ms\s*$")
        hits = []
        for date,clock,elapsed in re.findall(pattern,app_log,re.M):
            stamp = datetime.fromisoformat(date+"T"+clock).replace(tzinfo=timezone.utc)
            if -10 <= d["epoch"]+off-stamp.timestamp()*1000 < 1010:
                hits.append(int(elapsed))
        assert len(hits)==1 and abs(hits[0]-(off-on))<=5
    assert sum(f[3]=="presented" for f in full)==len(pubs)
    assert d["before"][0]=="live" and d["print"]==full[-1][:3]
    assert all(x<y for x,y in zip(d["before"][1:],d["print"][1:]))
    assert full[-1][3]=="presented"
    for f,(i,j) in zip(full,pairs,strict=True):
        assert e[i][1]-4<=f[4]<=e[j][1]+4
        if f[3]=="presented":
            assert f[5] is not None and f[5]>=0
            assert any(i<p<j for p in pubs)
    ms = lambda x:round(x,1)
    result = dict(route=route,arm=arm,return_ms=ms(begin-e[go][1]),
                  remaining_ms=ms(requested),start_ms=ms(e[starts[0]][1]-begin),
                  full_ms=ms(full[-1][4]+full[-1][5]-begin),
                  drain_ms=ms(e[ends[-1]][1]-begin),initial="superseded" if superseded else full[0][3],
                  source=d["before"][1:],display=d["print"][1:])
    assert d["history"]==m["history"][0][:2] and m["initial"]==.6875
    if arm.endswith("watch"):
        assert len(starts)==1 and d["endHistory"]==d["history"] and not d["moves"]
        assert d["final"]==.6875 and sw["end"]["same"]
        return result

    # Never count a cancelled drag's reset draw as the next gesture.
    moves = d["moves"]
    down,up = moves[0][2],moves[-1][2]
    assert len(moves)==26 and down>=begin+440 and not d["held"]
    for i,(name,stamp,t,x,pointer,buttons,valid) in enumerate(moves):
        assert valid and pointer==moves[0][4] and buttons==int(i<25) and t>=stamp-1
        assert name==("pointerdown" if i==0 else "pointerup" if i==25 else "pointermove")
        assert abs(x-m["path"][::-1][min(24,i)])<.001
    left,width = m["drag"]["rect"][:2]
    assert abs(d["final"]-(6*(moves[-1][3]-left)/width-3))<1e-9
    assert len(starts)==2 and e[starts[1]][1]>up and e[starts[1]][2]!=gen
    assert all(e[p][1]<down or e[p][2]!=gen for p in pubs)
    assert d["extra"] and d["extra"][0]==.6875 and d["endHistory"]==[d["history"][0]+len(d["extra"]),0]
    assert not sw["end"]["same"]
    all_attempts = [kind for t,kind in d["attempts"] if down<=t]
    all_draws = [t for t,_ in d["linear"] if down<=t]
    assert all_attempts and all_attempts.count("ok")==len(all_draws)
    # Deduct the recorded input latency to recover the originating event.
    # A reset, a duplicate draw, or an update for the cancelled gesture
    # cannot stand in for an input in the new gesture.
    matched = []
    for t,latency in d["linear"]:
        if t>=down:
            ids = [i for i,v in enumerate(moves[:-1]) if abs(t-latency-v[1])<.01]
            assert latency>=0 and len(ids)==1
            matched.append(ids[0])
    assert matched==sorted(set(matched))
    positions = []
    for t,ev in d["knobs"]:
        ids = [i for i,v in enumerate(moves[:-1]) if abs(6*(v[3]-left)/width-3-ev)<1e-9]
        assert len(ids)==1 and t>=moves[ids[0]][1]
        positions.append(ids[0])
    assert positions and positions==sorted(set(positions)) and positions[-1]==24
    attempts = [kind for t,kind in d["attempts"] if down<=t<=up]
    draws = [t for t in all_draws if t<=up]
    ordinary = [t+cost for tier,_,_,status,t,cost in frames
                if tier!="full" and status=="presented" and t>=down]
    changes = sorted(t for t in draws+ordinary if t<=up)
    knobs = [t for t,_ in d["knobs"] if down<=t<=up]
    gaps = [b[2]-a[2] for a,b in zip(moves[:24],moves[1:25])]
    points = [down,*changes,up]
    result.update(press_ms=ms(down-begin),drag_ms=ms(up-down),
                  first_ms=ms(changes[0]-down) if changes else None,
                  longest_ms=ms(max(y-x for x,y in zip(points,points[1:]))),
                  knobs=len(knobs),linear=len(draws),ordinary=len(changes)-len(draws),
                  initialOff_ms=ms(e[ends[0]][1]-begin),
                  overlap=e[starts[0]][1]<down<e[ends[0]][1] and any(
                      down<=t<=up and t<e[ends[0]][1] and k=="busy" for t,k in d["attempts"]),
                  firstLinear_ms=ms(draws[0]-down) if draws else None,
                  firstKnob_ms=ms(knobs[0]-down) if knobs else None,
                  rejected={k:attempts.count(k) for k in sorted(set(attempts)-{"ok"})},
                  undoSteps=len(d["extra"]),historyPass=len(d["extra"])==1,
                  cadence=[ms(median(gaps)),ms(sorted(gaps)[ceil(.95*len(gaps))-1]),ms(max(gaps))],
                  upToFull_ms=ms(full[-1][4]+full[-1][5]-up))
    return result


def replay(route, action, log):
    with (log.parent/"rust/release/clearroll.exe").open("rb") as f:
        digest = file_digest(f,"sha256").hexdigest()
    marks = [s.split() for s in log.read_text(encoding="utf8").splitlines()
             if s.startswith(("start ","complete "))]
    assert len(marks)==4
    baseline = None
    for i,arm in enumerate(order(route,action)):
        first,last = marks[2*i:2*i+2]
        assert first[:3]==["start",route,arm] and int(first[3])>=20000 and last==["complete",route,arm]
        row = gated(log,r"raw-temp_switch-[\w-]+",("hold.cjs","follow.cjs"),member=(i,2))
        home = row["home"]
        for name,script in scripts():
            assert (home/name).read_text(encoding="utf8")==script
        assert (home/"profile").read_text()=="release" and (home/"return-mode").read_text()==arm
        assert (home/"switch-mode").read_text()=="fence-"+route
        with (home/"other.arw").open("rb") as f:
            assert file_digest(f,"sha256").digest()==row["inputs"][1]
        assert not (home/"other.arw").samefile(home/"target.arw")
        launches = [json.loads(s) for s in (home/"launches").read_text().splitlines()]
        assert len(launches)==2 and all(x["identity"]==digest and x["profile"]=="release" for x in launches)
        app_log = (home/"app.log").read_text(encoding="utf8",errors="replace")
        assert app_log.count('"core":"native-vulkan"')>=3
        m = json.loads((home/"metrics.json").read_text(encoding="utf8"))
        assert m["mode"]=="temp_switch" and m["switch"]==json.loads((home/"navigation.json").read_text())
        assert dict(follow=m["follow"],events=m["switch"]["events"])==json.loads((home/"follow.json").read_text())
        assert len(m["drag"]["events"])==len(m["path"])==25 and m["drag"]["photo"]["draws"]>0
        assert m["drag"]["photo"]["active"] and not m["drag"]["captures"] and not m["drag"]["changes"]
        assert m["history"]==[m["drag"]["photo"]["prior"]] and m["history"][0][-1]==.6875
        g = m["ended"]["photo"]
        kinds = [e[0] for e in g["events"]]
        assert not g["active"] and not g["fault"] and kinds.count("discarded")==1 and kinds[-1]=="stale"
        result = check(m,route,arm,app_log)
        steps = row["steps"]
        names = ["host-ready","open","held","delayed","drained","cold","pass"]
        if not result.get("historyPass",True):
            names.insert(4,"split")
            assert steps[4]["count"]==result["undoSteps"]
        assert [s["n"] for s in steps]==names
        assert steps[3]["tick"]<6<=steps[-3]["stale"] and steps[-3]["parent"]==m["parent"]
        assert steps[-2]==dict(n="cold",a=m["follow"]["final"],q=2,b=.125,review=True)
        assert steps[-1]==dict(n="pass",state="switched",saved=m["follow"]["final"])
        db = sqlite3.connect((home/"app/draft.sqlite").as_uri()+"?mode=ro&immutable=1",uri=True)
        try:
            assert db.execute("PRAGMA quick_check").fetchone()==("ok",)
            assert db.execute("SELECT parent,tick,body FROM gesture").fetchall()==[(m["parent"],-1,None)]
        finally:
            db.close()
        same = row["inputs"],m["path"],m["drag"]["rect"],m["history"],result["source"],result["display"]
        if baseline is None:
            baseline = same
        assert same==baseline
        result.update({k:row[k] for k in ("entry","low","temp","cpu","gpu")})
        print(json.dumps(result))


if __name__=="__main__":
    if not __debug__ or len(sys.argv)!=4:
        raise SystemExit("return_report.py fail|back|readback watch|edit MEASURE.log")
    replay(*sys.argv[1:3],Path(sys.argv[3]).resolve(strict=True))
