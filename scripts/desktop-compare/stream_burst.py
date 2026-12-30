"""Additional correctness probe. Explicitly submit all three timed photo selections."""
import json
from pathlib import Path
import sys
import threading
from time import sleep

from stream_run import Canvas, Engine, clock, when, ms, LOOK, CROP, FILM, PRINT, POST, check


def trial(cfg,path,arm):
    path.mkdir()
    shots=[]
    with Engine(cfg,path) as h, Canvas(cfg,arm,path,h) as c:
        h.open("A",LOOK)
        c.show(h.render(0,{}),"initial")
        # Deliberately alter the returning A. The previous A cannot satisfy this request.
        for target in ("BCA","ACB"):
            t0=clock()+.03
            sent=[]
            frames=[]
            def send():
                for i,name in enumerate(target):
                    when(t0+.080*i)
                    sent.append((clock(),name))
            source=threading.Thread(target=send)
            source.start()
            try:
                when(t0)
                prev=-1
                while prev<2:
                    if len(sent)<=prev+1:
                        sleep(.0005)
                        continue
                    current=len(sent)-1
                    _,name=sent[current]
                    ev={"A":POST, "B":.2, "C":-.2}[name]
                    p=LOOK if name!="A" else dict(LOOK,preview_long_edge=2400,print_exposure=PRINT,
                                                     exposure_baseline_ev=FILM)
                    h.open(name,p)
                    req=h.render(ev,CROP if name=="A" else {})
                    rejected=len(sent)>current+1
                    if rejected:
                        h.release(req["slot"])
                        end=clock()
                    else:
                        end,_=c.show(req,target+name)
                        check(len(sent)==current+1 or end < sent[current+1][0],"stale during handoff")
                    frames.append(dict(index=current,photo=name,end=ms(t0,end),rejected=rejected))
                    prev=current
            finally:
                source.join(timeout=2)
            check(len(sent)==3 and all(abs(ms(t0,t)-80*i)<10 for i,(t,_) in enumerate(sent)),
                  "injection cadence")
            check(len(frames)==2 and frames[0]["index"]==0 and frames[0]["rejected"]
                  and frames[-1]["index"]==2 and not frames[-1]["rejected"],"late-frame case not exercised")
            check(not h.held and c.checks[target+target[-1]]["expected"]!=c.checks["initial"]["expected"],
                  "old frame was retained")
            shots.append(dict(path=target,sent=[ms(t0,t) for t,_ in sent],frames=frames,
                              final=ms(sent[-1][0],end)))
        check(h.frames==5 and c.seq==3 and h.fallback==0, "burst accounting")
    return dict(arm=arm,checks=c.checks,bursts=shots)


if __name__=="__main__":
    cfg=json.loads(Path(sys.argv[1]).read_text())
    out=Path(sys.argv[2]).resolve()
    out.mkdir()
    rows=[trial(cfg,out/arm,arm) for arm in "RTQ"]
    for label in ("initial","BCAA","ACBB"):
        check(len({r["checks"][label]["expected"] for r in rows})==1,"cross-arm mismatch")
    (out/"complete.json").write_text(json.dumps(rows))
    print("PASS",[[r["arm"],[s["final"] for s in r["bursts"]]] for r in rows])
