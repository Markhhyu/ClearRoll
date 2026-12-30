"""J641. Six rotated blocks, independent host, no approximate presentation."""
import ctypes
import json
import shutil
from time import perf_counter as now
import psutil

from linear_host import Linear, EDIT, VISIT, check, config, guarded, elapsed, check_path, raw_marks
from instant_drag import gesture
from instant_nav import visit, traces
from stream_canvas import Canvas
from exact_run import binaries
from drive import ORDERS, sensor, desktop_hz
from summarize import sensor_identity


def schedule(drag,pilot):
    policies = EDIT if drag else VISIT
    for b, arms in enumerate(ORDERS):
        if pilot and b:
            break
        for a in arms:
            for j in ("0132","1203","2310","3021","0213","3120")[(b+2*"TQR".index(a))%6]:
                yield b,a,policies[int(j)]


def run(cfg, folder, bank, ref, b, a, p, pilot):
    folder.mkdir()
    start = now()
    row = dict(block=b,arm=a,policy=p)
    drag = p in EDIT
    key = "ABCCBA"[b] if drag else "A"
    with Linear(cfg,folder,p,bank,pilot) as h, Canvas(cfg,a,folder,h) as c:
        h.acquire(key)
        c.show(h.frame(),"start")
        check(c.checks["start"]["expected"]==ref[key]["start"]["whole"],"initial")
        if drag:
            g = gesture(h,c,ref[key],folder,None,pilot)
            check(not g["jobs"] and all(f["kind"]=="native" for f in g["frames"]), "approx")
            row.update(photo=key,gesture=g,seed_ms=0.)
        else:
            row["steps"]=[visit(h,c,k,ref,pilot) for k in ("BC" if b%2==0 else "CB")]
        begin=now()
        idle=h.finish()
        check(not idle["hits"] and not idle["joins"] and not h.fallback and not h.held, "not idle")
        row["settle"]=elapsed(begin)
        row["peak"]=psutil.Process(h.host.p.pid).memory_info().peak_pagefile/2**20
        check(c.seq==h.n==h.frames and not h.blends, "extra work")
    row.update(total=elapsed(start),drain=elapsed(begin),count=c.seq,checks=len(c.checks),
               maximum=max(v["maximum"] for v in c.checks.values()))
    check(not row["maximum"] and row["checks"]==(c.seq if pilot else 2 if drag else 1),"GPU")
    if drag:
        m = check_path(h,p)
        n = len(g["frames"])
        ev = n if p in "EX" else 0
        gpu = n+1 if p in "GX" else 0
        row.update(manual=h.host.stderr.count("A610 live EV"),reuse=m["print"],
                   minilab=h.host.stderr.count("P527 minilab constants"),marks=m)
        check(row["manual"] == row["reuse"] == row["minilab"] == n and m["gpu"]==gpu
              and m["seed"]==int(ev>0) and m["ev"]==ev and len(m["counts"])==(ev if pilot else 0)
              and m["mini"]==m["scan"]==(gpu if pilot else 0), "switches")
    else:
        row["trace"]=traces(h,row["steps"])
        tags=raw_marks(h.host.stderr)
        check(len(tags)==(0 if p=="N" else 3),"raw count")
        for t in tags:
            check(t["code"]==0 and t["rows"]==dict(F=5120,S=4688,C=0)[p] and
                  (t["event"]=="hit" and t["size"]==73400320 if p=="C" else t["workers"]==8),
                  "wrong decoder")
        row["raw"]=tags
    return row


def batch(path,out,mode):
    kind,_,sub=mode.name.partition("-")
    check(kind in ("drag","nav") and sub in ("","pilot"),"mode")
    cfg=config(path)
    home=path.parent
    ref=json.loads((home/"oracle/marks.json").read_text())
    bank=home/"inspect/bank"
    drag=kind=="drag"
    ids=binaries(cfg)
    diag=home/("exact" if drag else "inspect")
    check(json.loads((diag/"ids.json").read_text())==ids, "quality first")
    pilot=bool(sub)
    if not pilot:
        check((home/(kind+"Pilot")/"complete.json").is_file(),"pilot first")
    out.mkdir()
    base=sensor_identity(sensor(),gated=True)
    check(shutil.disk_usage(out).free>16*2**30 and desktop_hz()==165,"environment")
    rows,loads=[],[]
    rec=dict(kind=kind,pilot=pilot,hz=165,rows=rows,loads=loads)
    start=now()
    for b,a,p in schedule(drag,pilot):
        if b==len(loads):
            check(sensor_identity(sensor(),gated=True)==base,"device")
            loads.append(psutil.cpu_percent(.25))
        check(now()-start<1500 and desktop_hz()==165,"budget")
        tag=f"{b}-{a}{p}"
        print(tag,flush=True)
        rows.append(run(cfg,out/tag,bank,ref,b,a,p,pilot))
        (out/"partial.json").write_text(json.dumps(rec))
    check(desktop_hz()==165 and sensor_identity(sensor(),gated=True)==base and
          ids==binaries(cfg) and config(path)==cfg,"drift")
    rec.update(seconds=now()-start)
    (out/"local.json").write_text(json.dumps([base,ids]))
    (out/"complete.json").write_text(json.dumps(rec,allow_nan=False))
    print("PASS",kind,len(rows),round(rec["seconds"]),flush=True)


if __name__=="__main__":
    ctypes.windll.winmm.timeBeginPeriod(1)
    try:
        guarded(batch)
    finally:
        ctypes.windll.winmm.timeEndPeriod(1)
