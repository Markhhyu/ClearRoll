"""A610. Interleave three real host policies on each of the three D724 windows."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes
import hashlib
import json
from pathlib import Path
import shutil
import threading
from time import perf_counter as now, sleep

import psutil
from drive import ORDERS, sensor, desktop_hz
from stream_canvas import Canvas
from stream_host import check, tiff, elapsed
from stream_run import ms, when
from motion_host import Motion, START, END, POST, CROP
from motion_probe import VALUES, cfg_from, count_path, sample, recipe

POLICIES = ("CHL","HLC","LCH","LHC","HCL","CLH")


def schedule():
    for block, arms in enumerate(ORDERS):
        for arm in arms:
            for policy in POLICIES[(block+2*"TQR".index(arm))%6]:
                yield block, arm, policy


def emit(clock0, labels, interval, arrived):
    def producer():
        for i, item in enumerate(labels):
            when(clock0+i*interval)
            arrived.append((now(), item))
    task = threading.Thread(target=producer)
    task.start()
    return task


def verify(h, ref, f, key):
    check(sample(h,f["slot"])==ref[key]["sample"],("wrong host frame",key))


def drag(h,c,policy,ref,diagnostic):
    stamps, frames = [], []
    t0 = now()+.025
    timer = emit(t0,VALUES,1/60,stamps)
    def work(i):
        start = now()
        low = policy=="L" and i<len(VALUES)-1
        edge=1200 if low else 2400
        change,read=h.update(VALUES[i],edge,policy!="C")
        f=h.view(POST,CROP,small=low)
        rendered=now()
        key=f"{edge}-{i}"
        verify(h,ref,f,key)
        return i,start,rendered,change,read,f,key

    sent=-1
    active=pending=None
    try:
        with ThreadPoolExecutor(max_workers=1) as thread:
            while True:
                check(now()-t0<20,"drag timeout")
                if active:
                    result=c.poll()
                    if result:
                        end,display=result
                        i,start,rendered,change,read,f,key=active
                        frames.append(dict(i=i,begin=ms(t0,start),end=ms(t0,end),host=ms(start,rendered),
                                           set=change,get=read,display=display,expand=f["expand"],
                                           engine=f["engine"],stages=f["stages"],generation=f["generation"],
                                           seq=c.seq,width=f["width"],cached=f["cached"]))
                        active=None
                        if i==len(VALUES)-1:
                            break
                if not active and pending and pending.done():
                    active=pending.result()
                    i,_,_,_,_,f,key=active
                    # Timing runs rely on the host-row oracle during the gesture.
                    # The dedicated GPU pass also checks first, middle and release.
                    label=key if diagnostic and (not frames or i==90 or frames[-1]["i"]<45<=i) else ""
                    c.submit(f,label)
                    pending=None
                if pending is None and sent<len(stamps)-1:
                    sent=len(stamps)-1
                    pending=thread.submit(work,sent)
                sleep(.0005)
    finally:
        timer.join(timeout=3)
    check(not timer.is_alive() and len(stamps)==91 and not h.held and c.active is None,"drag drain")
    release=stamps[-1][0]
    h.verify(END)
    f=h.view(POST,CROP,"full")
    verify(h,ref,f,"Afull")
    full,_=c.show(f,"Afull")
    check_ms=elapsed(full)
    return dict(readback=check_ms,arrivals=[ms(t0,t) for t,_ in stamps],frames=frames,
                release=ms(release,end),full=ms(release,full),span=ms(t0,full)),release


def sequential(h,c,policy,ref,diagnostic):
    # B is unpredicted. Predict the next neighbour after live but BEFORE full.
    # Complete the full-frame receipt without a readback pause in this window.
    begin=now()
    steps=[]
    for photo,forecast in zip("BCA",["C","B",None],strict=True):
        t=now()
        look,ev,crop=recipe(photo)
        opened=h.acquire(photo,look)
        ready=now()
        f=h.view(ev,crop)
        rendered=now()
        verify(h,ref,f,photo+"live")
        done,display=c.show(f,"switch-"+photo+"live" if diagnostic else "")
        reserve=now()
        predicted=forecast if policy!="C" else None
        queued=h.prefetch(predicted) if predicted else 0
        f=h.view(ev,crop,"full")
        verify(h,ref,f,photo+"full")
        end,_=c.show(f,"switch-"+photo+"full" if diagnostic else "")
        state=h.pressure()
        steps.append(dict(photo=photo,**opened,open=ms(t,ready),view=ms(ready,rendered),
                          display=display,live=ms(t,done),full=ms(t,done)+ms(reserve,end),
                          prediction=predicted,queued=queued,pressure=state))
    tail=now()
    state=h.drain()
    return dict(steps=steps,drain=elapsed(tail),state=state,total=elapsed(begin))


def burst(h,c,policy,ref,order):
    # Start from an empty unpack cache and a real A session. There is no
    # dwell on the first selection. Only *observed* repeated inputs arm it.
    stamps,seen=[],[]
    t0=now()+.025
    timer=emit(t0,order,.080,stamps)
    current=-1
    repeated=False
    try:
        while current<len(order)-1:
            check(now()-t0<10,"navigation timeout")
            if current+1>=len(stamps):
                sleep(.0005)
                continue
            if repeated and now()<stamps[-1][0]+.086:
                sleep(.0005)
                continue
            i=current=len(stamps)-1
            start=now()
            photo=stamps[i][1]
            look,ev,crop=recipe(photo)
            if photo=="A":
                ev=.125
            if policy=="L" and not h.parked and h.session:
                h.park()
            opened=h.acquire(photo,look,policy=="L")
            acquired=now()
            abandoned=policy!="C" and i+1<len(stamps)
            if not abandoned:
                f=h.view(ev,crop)
                ready=now()
                abandoned=i+1<len(stamps)
                if abandoned:
                    h.release(f["slot"])
                else:
                    key="return" if photo=="A" else photo+"live"
                    verify(h,ref,f,key)
                    end,_=c.show(f,key)
                    check_ms=elapsed(end)
                    check(i+1==len(stamps) or end<stamps[i+1][0],"obsolete handoff")
            else:
                f=None
                ready=acquired
            seen.append(dict(i=i,photo=photo,start=ms(t0,start),opened=ms(t0,acquired),ready=ms(t0,ready),
                             end=None if abandoned else ms(t0,end),abandoned=abandoned,
                             render=f is not None,cached=f["cached"] if f else False,**opened))
            repeated=policy!="C" and abandoned
            if abandoned:
                h.close()
            else:
                h.forget()
    finally:
        timer.join(timeout=2)
    times=[ms(t0,t) for t,_ in stamps]
    check(len(times)==3 and all(abs(t-i*80)<10 for i,t in enumerate(times)),"burst input")
    check(not h.held and not h.parked and current==2 and not seen[-1]["abandoned"],"burst drain")
    state=h.drain()
    return dict(order=order,arrivals=times,seen=seen,latency=ms(stamps[-1][0],end),
                total=ms(stamps[0][0],end),readback=check_ms,debt=elapsed(end),state=state)

def execute(cfg,folder,block,arm,policy,ref,diagnostic):
    folder.mkdir()
    start=now()
    with Motion(cfg,folder,policy!="C") as h, Canvas(cfg,arm,folder,h) as c:
        ready=elapsed(start)
        h.acquire("A",START)
        first=h.view(POST,CROP)
        verify(h,ref,first,"start")
        c.show(first,"start")
        task=now()
        gesture,released=drag(h,c,policy,ref,diagnostic)
        dest=folder/"A.tif"
        exported=now()
        h.export(dest,POST)
        export=elapsed(exported)
        end=now()
        check(tiff(dest)==ref["export"],"TIFF16/ICC mismatch")
        sw=sequential(h,c,policy,ref,diagnostic)
        bursts=[burst(h,c,policy,ref,target) for target in ("BCA","CAB")]
        before_exit=now()
        idle=h.finish()
        check(all(checkpoint["expected"]==ref[key.removeprefix("switch-")]["whole"] for key,checkpoint in c.checks.items()),
              "GPU sample source differs from reference")
        check(len(c.checks)==(13 if diagnostic else 4) and not h.fallback,"checkpoint coverage")
        check(c.seq+sum(v["render"] and v["abandoned"] for b in bursts for v in b["seen"])==
              h.frames,"extra deliveries")
        # Peak private commit of the host process. Excludes dedicated VRAM.
        peak=psutil.Process(h.host.p.pid).memory_info().peak_pagefile/2**20
    hits=count_path(h)
    expected=0 if policy=="C" else len(gesture["frames"])-(2 if policy=="L" else 0)
    check(expected==hits,("native path",expected,hits))
    return dict(block=block,arm=arm,policy=policy,ready=ready,total=elapsed(start),close=elapsed(before_exit),
                edit=ms(task,end),release_export=ms(released,end),export=export,gesture=gesture,
                sw=sw,bursts=bursts,peak=peak,private=c.usage["private_mib"],idle=idle,counts=h.counts,
                sent=c.seq,frames=h.frames,hits=hits,backend=c.backend,
                checks={k:v["maximum"] for k,v in c.checks.items()})


def binary_ids(cfg):
    def sha(path):
        with Path(path).open("rb") as f:
            return hashlib.file_digest(f,"sha256").hexdigest()
    return {k:sha(cfg[k]) for k in ("T","Q","R","host","atomic","expand")}


def main():
    p=argparse.ArgumentParser()
    p.add_argument("config",type=Path)
    p.add_argument("destination",type=Path)
    p.add_argument("oracle",type=Path)
    p.add_argument("--pilot",action="store_true")
    args=p.parse_args()
    out=args.destination.resolve()
    out.mkdir()
    check(shutil.disk_usage(out).free>12*2**30,"space budget")
    cfg=cfg_from(args.config)
    ref=json.loads(args.oracle.read_text())
    ids=binary_ids(cfg)
    hz=desktop_hz()
    report=dict(pilot=args.pilot,binary=ids,hz=hz,rows=[],loads=[],before=sensor())
    check(hz>1,"no display")
    series=[v for v in schedule() if not args.pilot or v[0]==0]
    start=now()
    for block,arm,policy in series:
        if block==len(report["loads"]):
            gpu=sensor()
            readings=gpu.split(", ")
            check(float(readings[3])<80 and float(readings[4])<.84*float(readings[5]),"GPU budget")
            report["loads"].append([block,gpu,psutil.cpu_percent(.25)])
        check(now()-start<1500 and desktop_hz()==hz,"mode or deadline")
        tag=f"{block}-{arm}{policy}"
        row=execute(cfg,out/tag,block,arm,policy,ref,args.pilot)
        print(tag,len(row["gesture"]["frames"]),round(row["gesture"]["release"]),
              [round(x["live"]) for x in row["sw"]["steps"]],
              [round(b["latency"]) for b in row["bursts"]],round(row["total"]),flush=True)
        report["rows"].append(row)
        (out/"partial.json").write_text(json.dumps(report))
    check(cfg_from(args.config)==cfg and ids==binary_ids(cfg) and desktop_hz()==hz and
          now()-start<1500,"end verification")
    report.update(after=sensor(),seconds=now()-start)
    (out/"complete.json").write_text(json.dumps(report))
    print("PASS",len(report["rows"]),report["seconds"])


if __name__=="__main__":
    ctypes.windll.winmm.timeBeginPeriod(1)
    try:
        main()
    finally:
        ctypes.windll.winmm.timeEndPeriod(1)
