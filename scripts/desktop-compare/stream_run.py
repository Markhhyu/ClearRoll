"""D724. Paced input, real host, one render and one display task at most."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes
import hashlib
import json
import math
from pathlib import Path
import shutil
import threading
from time import perf_counter as clock, sleep

import psutil
from drive import desktop_hz, sensor, ORDERS
from stream_canvas import Canvas
from stream_host import Engine, CROP, LOOK, check, digest, elapsed, tiff
from stream_source import fingerprint

POST, FILM = .375, -.3125
PRINT = 1.12


def ms(a,b):
    return round((b-a)*1000,3)


def when(target):
    while (delay:=target-clock()) > 0:
        sleep(delay)


def ramp(kind):
    # 60 intervals/s including the press and a unique release value.
    length = 120 if kind=="post" else 90
    amounts = [round(.78*math.sin(i*2*math.pi/length),4) for i in range(length)]
    return amounts+[POST if kind=="post" else FILM]


def drag(h,c,kind):
    values = ramp(kind)
    last = len(values)-1
    check(values[-1] not in values[:-1],"release must be unique")
    arrivals, frames = [], []
    active = None
    issued = -1
    began = clock()+.025

    def produce():
        for i in range(last+1):
            when(began+i/60)
            arrivals.append(clock())

    def request(i):
        start = clock()
        if kind=="film":
            h.change({"exposure_baseline_ev":values[i]})
        result = h.render(values[i] if kind=="post" else POST,CROP)
        return result,start,clock()

    # A second thread generates arrivals even while set_params or rendering blocks.
    sender = threading.Thread(target=produce)
    sender.start()
    try:
        with ThreadPoolExecutor(max_workers=1) as worker:
            pending = None
            while True:
                check(clock()-began < 30,"drag deadline")
                if active:
                    output = c.poll()
                    if output:
                        done, display = output
                        i, r, start, rendered = active
                        frames.append(dict(i=i, seq=c.seq, gen=r["generation"], cached=r["cached"],
                                           engine=r["engine"], dispatched=ms(began,start),
                                           host=ms(start,rendered), end=ms(began,done),
                                           age=ms(arrivals[i],done), display=round(display,3)))
                        active = None
                        if i==last:
                            break
                if not active and pending and pending.done():
                    frame, start, rendered = pending.result()
                    active = issued,frame,start,rendered
                    c.submit(frame,kind+"-release" if issued==last else "")
                    pending = None
                if pending is None and issued<len(arrivals)-1:
                    issued=len(arrivals)-1
                    pending=worker.submit(request,issued)
                sleep(.0005)
    finally:
        sender.join(timeout=4)
    check(not sender.is_alive() and len(arrivals)==last+1 and frames[-1]["i"]==last
          and not h.held and c.active is None, "drag didn't drain")
    return dict(arrivals=[ms(began,v) for v in arrivals], frames=frames,
                drain=ms(arrivals[-1],done), duration=ms(arrivals[0],done))


def frame(h,c,label,ev,geometry,tier="live",before=None):
    t = clock()
    if before:
        before()
    start = clock()
    f = h.render(ev,geometry,tier)
    rendered = clock()
    done, display = c.show(f,label)
    return dict(setup=ms(t,start), host=ms(start,rendered), engine=f["engine"],
                display=round(display,3), total=ms(t,done), seq=c.seq, cached=f["cached"])


def recipe(photo, folder):
    # The model saves A's edits apart from transient host sessions. Re-load on return.
    if photo=="A":
        look = json.loads((folder/"sidecar.json").read_text())
        check(look==dict(params=dict(LOOK,print_exposure=PRINT,exposure_baseline_ev=FILM,preview_long_edge=2400),
                         exposure=POST,geometry=CROP), "changed A sidecar")
        return look["params"],look["exposure"],look["geometry"]
    return LOOK, (.2 if photo=="B" else -.2), {}


def switch(h,c,folder,photo):
    t = clock()
    p,ev,geometry = recipe(photo,folder)
    h.open(photo,p)
    opened = clock()
    f=h.render(ev,geometry)
    rendered=clock()
    done, display=c.show(f,"switch-"+photo)
    # Exclude only the forced correctness readback and its analysis from time to full.
    precise=frame(h,c,"precise-"+photo,ev,geometry,"full")
    return dict(photo=photo, open=ms(t,opened), view=ms(opened,rendered),
                display=round(display,3), live=ms(t,done), full=ms(t,done)+precise["total"],
                precise=precise)


def rapid(h,c,folder):
    targets="BCA"
    start=clock()+.025
    arrivals=[]
    seen=[]

    def send():
        for i,target in enumerate(targets):
            when(start+.080*i)
            arrivals.append((clock(),target))

    sender=threading.Thread(target=send)
    sender.start()
    previous=-1
    try:
        while previous<2:
            if len(arrivals)<=previous+1:
                check(clock()-start<8, "timed selection missing")
                sleep(.0005)
                continue
            i=len(arrivals)-1
            _,photo=arrivals[i]
            params,ev,geometry=recipe(photo,folder)
            if photo=="A":
                ev=.125  # invalidate the A shown before this burst
            h.open(photo,params)
            f=h.render(ev,geometry)
            now=clock()
            obsolete=len(arrivals)>i+1
            if obsolete:
                h.release(f["slot"])
                end=now
            else:
                end,_=c.show(f,"rapid-"+photo)
                check(len(arrivals)==i+1 or end<arrivals[i+1][0], "stale handoff")
            seen.append(dict(i=i,photo=photo,generation=f["generation"],obsolete=obsolete,
                             ready=ms(start,now), end=ms(start,end)))
            previous=i
    finally:
        sender.join(timeout=2)
    stamps=[ms(start,t) for t,_ in arrivals]
    check(len(stamps)==3 and all(abs(stamp-80*i)<10 for i,stamp in enumerate(stamps)), "selection clock")
    check(not h.held and seen[-1]["photo"]=="A" and not seen[-1]["obsolete"], "rapid tail")
    return dict(seen=seen, arrivals=stamps, final=ms(arrivals[-1][0],end), whole=ms(arrivals[0][0],end))


def scenario(cfg,folder,arm,block):
    folder.mkdir()
    begin=clock()
    with Engine(cfg,folder) as h:
        host_start=elapsed(begin)
        with Canvas(cfg,arm,folder,h) as c:
            ready=elapsed(begin)
            # Every measured step actually delivers its result to the chosen renderer.
            steps={}
            flow_start=clock()
            steps["open"]=frame(h,c,"open",0,{},before=lambda:h.open("A",LOOK))
            steps["film"]=frame(h,c,"film",0,{},before=lambda:h.change(
                dict(exposure_baseline_ev=.25, print_exposure=PRINT)))
            steps["geometry"]=frame(h,c,"geometry",0,CROP,before=lambda:h.change({"preview_long_edge":2400}))
            steps["grade"]=frame(h,c,"grade",-.2,CROP)
            post=drag(h,c,"post")
            film=drag(h,c,"film")
            steps["finish"]=frame(h,c,"finish",POST,CROP,"full")
            frozen=dict(params=dict(LOOK,print_exposure=PRINT,exposure_baseline_ev=FILM,preview_long_edge=2400),
                        exposure=POST,geometry=CROP)
            h.verify(frozen["params"])
            dest=folder/"A.tif"
            export_begin=clock()
            (folder/"sidecar.json").write_text(json.dumps(frozen))
            h.export(dest,POST)
            export_end=clock()
            export=ms(export_begin,export_end)
            wall=ms(flow_start,export_end)
            # Sum of individually timed tasks removes forced checkpoint readbacks,
            # not startup, controls, pacing, pending work or export.
            edit=sum(z["total"] for z in steps.values())+post["duration"]+film["duration"]+export
            output=tiff(dest)
            print(folder.name, "edited", round(wall),"drag",len(post["frames"]),len(film["frames"]),flush=True)
            switches=[switch(h,c,folder,photo) for photo in "BCA"]
            quick=rapid(h,c,folder)
            images={k:v["expected"] for k,v in c.checks.items()}
            check(len({images[k] for k in ("open","film","geometry","grade","post-release","film-release")})==6,
                  "unchanged edit")
            check(images["switch-A"]==images["film-release"]!=images["rapid-A"] and
                  images["precise-A"]==images["finish"], "restored A changed")
            check(len({images["switch-"+p] for p in "ABC"})==3,"wrong source")
            check(not h.fallback and h.frames==c.seq+sum(s["obsolete"] for s in quick["seen"]),
                  "missing frame accounting")
            close_start=clock()
    return dict(arm=arm, block=block, host_start=host_start, ready=ready, steps=steps, post=post, film=film,
                export=export, wall=wall, edit=edit, output=output, switches=switches, rapid=quick,
                close=elapsed(close_start), total=elapsed(begin), backend=c.backend, checks=c.checks, usage=c.usage,
                frames=h.frames, sent=c.seq, fallback=h.fallback)

def run():
    parser=argparse.ArgumentParser()
    parser.add_argument("config",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--pilot",choices=["T","Q","R","all"])
    args=parser.parse_args()
    cfg=json.loads(args.config.read_text(encoding="utf-8-sig"))
    inputs=Path(cfg["source"])
    saved=json.loads((inputs/"source.json").read_text())
    check(fingerprint(inputs)==saved,"input changed")
    check(shutil.disk_usage(args.output.parent).free>8*2**30,"free space")
    paths=[Path(cfg["install"])/"clearroll-host.exe",*(Path(cfg[k]) for k in "TQR"),Path(cfg["atomic"])]
    def binaries():
        with_hashes=[]
        for path in paths:
            with path.open("rb") as f:
                with_hashes.append(hashlib.file_digest(f,"sha256").hexdigest())
        return with_hashes
    out=args.output.resolve()
    out.mkdir()
    hz=desktop_hz()
    check(hz>1,"no refresh")
    orders=ORDERS if not args.pilot else ("TQR" if args.pilot=="all" else args.pilot,)
    report=dict(control="exposure_baseline_ev",pilot=args.pilot, before=sensor(), binary=binaries(), hz=hz, rows=[], loads=[])
    start=clock()
    reference=None
    for block,order in enumerate(orders):
        gpu=sensor()
        cpu=psutil.cpu_percent(interval=.25)
        readings=gpu.split(", ")
        check(float(readings[3])<80 and float(readings[4])<.84*float(readings[5]),"device budget")
        report["loads"].append([block,gpu,cpu])
        for arm in order:
            check(clock()-start<1500 and desktop_hz()==hz,"deadline or mode change")
            row=scenario(cfg,out/f"{block}-{arm}",arm,block)
            actual={k:v["expected"] for k,v in row["checks"].items() if not k.startswith("rapid-")}
            actual.update(export=row["output"])
            if reference is None:
                reference=actual
            check(actual==reference,("cross-run pixel mismatch",[k for k in actual if actual[k]!=reference.get(k)]))
            report["rows"].append(row)
            (out/"partial.json").write_text(json.dumps(report))
            print("completed",block,arm,round(row["edit"]),round(row["total"]),flush=True)
    check(fingerprint(inputs)==saved and binaries()==report["binary"],"changed binaries or input")
    check(desktop_hz()==hz and clock()-start<1500,"final deadline or mode change")
    report.update(seconds=clock()-start,after=sensor())
    (out/"complete.json").write_text(json.dumps(report))
    print("PASS",len(report["rows"]),report["seconds"])


if __name__=="__main__":
    ctypes.windll.winmm.timeBeginPeriod(1)
    try:
        run()
    finally:
        ctypes.windll.winmm.timeEndPeriod(1)
