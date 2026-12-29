"""A610. Installed host oracle, negative controls and isolated EV-only switch."""
import hashlib
import json
import sys
from pathlib import Path
from statistics import median
from time import perf_counter as now

from motion_host import Motion, START, END, POST, FILM, CROP, LOOK, elapsed, check
from stream_host import CAP, digest, tiff
from stream_run import ramp
from stream_source import fingerprint

VALUES = ramp("film")
# Exact-endpoint comparisons also cover transitions through zero.
PROBES = [0., .625, -.5, .25, 0., .125, -.875, .3125, 0., FILM]
SITES = [0, 12, 138, 194, 306, 374, 480, 516, 618, 744, 850, 920,
         1038, 1126, 1190, 1262, 1278]


def sample(h, slot):
    # Cheap host-side check of 17 entire rows on every timed frame.
    s = hashlib.sha256()
    base = 64 + CAP*slot
    for y in SITES:
        start = base + y*7680
        s.update(h.mem[start:start+7680])
    return s.hexdigest()


def ident(h, f):
    return dict(sample=sample(h,f["slot"]), whole=digest(h.snapshot(f["slot"])))


def count_path(h):
    return sum("A610 live EV" in line for line in h.host.stderr)


def cfg_from(cfg):
    x = json.loads(cfg.read_text(encoding="utf-8-sig"))
    source = Path(x["source"])
    check(fingerprint(source)==json.loads((source/"source.json").read_text()), "new source")
    return x


def view_id(h, ev, geometry, tier="live", small=False):
    f = h.view(ev,geometry,tier,small)
    outcome = ident(h,f)
    h.release(f["slot"])
    return outcome


def oracle(cfg,out):
    # Keep references local. Use independent source sessions, even when the
    # binary under test also has the experimental branch disabled.
    cfg = dict(cfg)
    cfg.pop("host",None)
    marks = {}
    with Motion(cfg,out) as h:
        h.acquire("A",START)
        marks["start"] = view_id(h,POST,CROP)
        for edge in (2400,1200):
            h.acquire("A",dict(START,preview_long_edge=edge))
            for i,ev in enumerate(VALUES):
                h.update(ev,edge,False)
                marks[f"{edge}-{i}"] = view_id(h,POST,CROP,small=edge==1200)
        h.acquire("A",START)
        for i,ev in enumerate(PROBES):
            h.update(ev,2400,False)
            marks[f"probe-{i}"] = view_id(h,POST,CROP)
        for name in "BCA":
            look,ev,crop = recipe(name)
            h.acquire(name,look)
            for tier in ["live","full"]:
                marks[name+tier] = view_id(h,ev,crop,tier)
        check(marks["Alive"]==marks["2400-90"]==marks["probe-9"],"independent restore")
        marks["return"] = view_id(h,.125,CROP)
        check(marks["return"] != marks["Alive"], "old A")
        marks["export"] = export_id(h,out,True)
        h.export(out/"control.tif",-.25,True)
        check(tiff(out/"control.tif")!=marks["export"],"grade control")
        # Deliberately change both the material and view on a parked editor.
        h.park()
        alt = dict(END,exposure_baseline_ev=.5)
        info = h.acquire("A",alt,True)
        check(not info["reuse"],"stale parked recipe")
        h.forget()
        marks["altered"] = view_id(h,POST,dict(CROP,flipH=False))
        check(marks["altered"]!=marks["Alive"],"geometry control")
        h.finish()
    (out/"oracle.json").write_text(json.dumps(marks))
    print("installed reference",len(marks),flush=True)


def recipe(photo):
    if photo=="A":
        return END,POST,CROP
    return LOOK,(.2 if photo=="B" else -.2),{}


def export_id(h,out,detached=False):
    path = out/"test.tif"
    h.export(path,POST,detached)
    return tiff(path)


def smoke(cfg,out):
    with Motion(cfg,out) as h:
        print("native",h.hello["host_version"],flush=True)
        print(h.acquire("A",START),h.pressure(),flush=True)
        for edge,ev in [(2400,0.),(1200,.25),(1200,.5),(2400,FILM)]:
            print("delta",h.update(ev,edge,True))
            f = h.view(POST,CROP,small=edge==1200)
            print(f,flush=True)
            h.release(f["slot"])
        print("queued",h.prefetch("B"))
        print(h.acquire("B",LOOK),h.pressure())
        h.finish()


def parity(cfg,out,marks):
    # Same resolution, same calls, change only the native switch. No GPU window.
    rows = []
    for block in range(6):
        for flag in ([False, True] if block%2==0 else [True,False]):
            folder=out/f"{block}-{int(flag)}"
            folder.mkdir()
            with Motion(cfg,folder,flag) as h:
                h.acquire("A",START)
                check(view_id(h,POST,CROP)==marks["start"],"starting oracle")
                vals=[]
                for i,ev in enumerate(PROBES):
                    t=now()
                    change,extra=h.update(ev,2400,False)
                    f=h.view(POST,CROP)
                    cost=elapsed(t)
                    check(ident(h,f)==marks[f"probe-{i}"],("EV only",flag,i))
                    h.release(f["slot"])
                    vals.append([change,extra,cost,f["engine"]])
                check(view_id(h,POST,CROP,"full")==marks["Afull"],"full")
                check(export_id(h,folder)==marks["export"],"export")
                h.acquire("A",START)
                for i in (0,7,19,26,46,62,79,89,90):
                    h.update(VALUES[i],1200,True)
                    check(view_id(h,POST,CROP,small=True)==marks[f"1200-{i}"],"small")
                h.update(FILM,2400,True)
                check(view_id(h,POST,CROP)==marks["Alive"],"restoration")
                # Mixed delta, changed material, changed geometry, no false hits.
                h.park()
                alt = dict(END,exposure_baseline_ev=.5)
                check(not h.acquire("A",alt,True)["reuse"],"stale editor")
                h.forget()
                check(view_id(h,POST,dict(CROP,flipH=False))==marks["altered"],"changed recipe")
                h.finish()
            hit=count_path(h)
            check(hit==(len(PROBES)+8 if flag else 0),("wrong native branch",hit))
            row=dict(block=block,fast=flag,hit=hit,values=vals)
            rows.append(row)
            print(block,flag,hit,[round(median(v),3) for v in zip(*vals)],flush=True)
    (out/"parity.json").write_text(json.dumps(rows))


if __name__=="__main__":
    cfg=cfg_from(Path(sys.argv[1]))
    folder=Path(sys.argv[2]).resolve()
    folder.mkdir()
    if sys.argv[3]=="parity":
        parity(cfg,folder,json.loads(Path(sys.argv[4]).read_text()))
    else:
        {"smoke":smoke,"oracle":oracle}[sys.argv[3]](cfg,folder)
