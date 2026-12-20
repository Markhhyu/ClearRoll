"""Join research events to requests. Caller owns the guarded local work directory."""
import hashlib
import sys
from pathlib import Path
import time
import numpy as np
from PIL import Image

from capture import clock, generated, ms, ORDERS, require, stages, status, SUBJECT, tm, trial
from reduce_series import stats
import identity
import parity
from sources import write_slots

sys.path.insert(0,str(Path(__file__).resolve().parent/"native"))
import driver


def select(events, name):
    return [e for e in events if e["name"]==name]


def one(events, name):
    e, = select(events,name)
    return e


def session(events, ep):
    begin = one(events,"run_begin")
    end = one(events,"run_end")
    require(end["success"] and end["provider"]==ep and end["isnet"]
            and begin["gen"]==end["gen"]>0 and end["t"]>begin["t"]
            and not one(events,"mask_cache")["hit"]
            and not select(events,"prediction_cache_hit")
            and not select(events,"run_fallback") and not select(events,"ellipse_fallback"),
            "unexpected-run")
    return end["gen"],end["durMs"]


def read_quality(h, events, image):
    e = one(events,"quality_export")
    require(e["success"] and not e["ellipseSubstituted"] and e["srcEncoded"]==1
            and e["maskW"]==e["sdfW"] and e["maskH"]==e["sdfH"], "capture")
    folder = h.quality_dir(e["req"])
    source = np.fromfile(folder/"0.f32",dtype="<f4").reshape(e["srcH"],e["srcW"],3)
    require(np.array_equal(source,image.astype(np.float32)/np.float32(255)), "input-mismatch")
    return parity.quality.read(folder,0,(e["maskH"],e["maskW"]))


def host(s, folder, arm, *, ep="auto", quality=False, cache=False):
    s.obs.guard()
    return driver.Host(s.build,folder,s.ort,trial.MODEL,s.stop,arm,ep=ep,
                       mem=True,quality=quality,cache_dir=cache or None)


def validate_device(h, table, obs):
    luid=identity.adapter(table,h.gpu)
    identity.confirm(h.events)
    require(obs.devices=={luid} and h.open_count==1, "pdh-identity")
    h.verify_events()


def run(s,table,folder,path,images,arm,quality=False,cpu=False):
    folder.mkdir()
    write_slots(folder,images)
    ep="CPU" if cpu else "DirectML"
    keep=cpu or arm=="B"
    h=host(s,folder,arm,ep="cpu" if cpu else "auto",quality=quality)
    ids, tokens, latencies, generations, runs, outputs = [], [], [], [], [], []
    with h, s.obs.watch(h,gpu=True):
        h.open(path)
        for i in range(len(images)):
            elapsed,mask,_=h.subject(slot=i,return_payload=True)
            ids.append(h.seq)
            tokens.append(hashlib.sha256(mask).digest())
            latencies.append(elapsed)
            ttl,live,provider=status(h)
            require(ttl==90 and live==keep and (not live or provider==ep),"session-state")
        s.identity(h,not cpu)
    outer=ms(h.start)
    validate_device(h,table,s.obs)
    phases=stages(h,len(ids),ep.encode())
    for i,req in enumerate(ids):
        events=h.events_for(req)
        loaded=one(events,"slot_loaded")
        require(loaded["slot"]==i,"wrong-slot")
        gen,duration=session(events,ep)
        generations.append(gen)
        runs.append(duration)
        creates=select(events,"session_create")
        require(len(creates)==int(i==0 or not keep) and
                all(c["success"] and c["gen"]==gen and c["provider"]==ep for c in creates),
                "creation")
        releases=select(events,"session_release")
        require(len(releases)==int(not keep) and all(e["gen"]==gen for e in releases),"release")
        if quality:
            outputs.append(read_quality(h,events,images[i]))
    require(len(set(generations))==(1 if keep else len(ids)) and len(set(tokens))==len(ids),
            "stale-session")
    ends=[one(h.events_for(req),"request_end") for req in ids]
    resident=[e["memUsage"]/tm.MiB for e in ends]
    ws=[]
    for e in ends:
        delta,peak=min((abs(row[0]-e["t"]/e["qpf"]),row[4]) for row in s.obs.gpu)
        ws.append(peak if delta<=.25 else None)
    milestones={str(k):dict(call=latencies[k-1],active=sum(latencies[:k]))
                for k in (1,2,4,8) if len(ids)>=k}
    data=dict(runs=stats(runs),creates=len(set(generations)),reuse=len(ids)-len(set(generations)),
              milestones=milestones, state=tm.group.classify(s.obs.samples),
              localPeak=max(x[1] for x in s.obs.gpu), wsPeak=h.peak/tm.MiB,
              releases=0 if keep else len(ids),first=latencies[0],hot=stats(latencies[1:]),
              requests=stats(latencies),outer=outer,loaded=len(ids) if keep else 0,
              phases=[stats(col) for col in zip(*phases)],
              warmDrift=resident[-1]-resident[2] if len(ids)>=4 else None,
              wsDrift=ws[-1]-ws[2] if len(ids)>=4 and ws[-1] and ws[2] else None,
              atEnd=stats(resident), samplers=len(s.obs.gpu),
              peak=max(e["memUsage"] for e in h.events if e.get("memOk"))/tm.MiB,
              minBudgetHeadroom=min(e["memBudget"]-e["memUsage"] for e in h.events if e.get("memOk"))/tm.MiB)
    return data,outputs,tokens


def check_quality(s,table,path,images,real):
    report={}
    outputs=[]
    for label,arm,cpu in (("cpu","A",True),("release","A",False),("resident","B",False)):
        report[label],triple,tokens=run(s,table,s.work/label,path,images,arm,quality=True,cpu=cpu)
        outputs.append(triple)
        if label=="release":
            ref=tokens
        if label=="resident":
            require(tokens==ref,"coverage-parity")
    report["quality"]=parity.compare(images,*outputs,real)
    return report


def burst(s,table,path,images):
    """Timing on the instrumented build is solely for diagnosis, outside stock results."""
    rows=[]
    for i,order in enumerate(ORDERS):
        row={}
        for arm in order:
            row[arm],_,tokens=run(s,table,s.work/f"burst{i}{arm}",path,
                                  images[::-1] if i%2 else images,arm)
            if arm==order[0]:
                ref=tokens
            else:
                require(tokens==ref,"coverage-parity")
        rows.append(row)
    return rows


def baseline(folder,scenes):
    inputs=generated(scenes)
    path=folder/"control.png"
    Image.fromarray(inputs[0]).save(path)
    return path,inputs


def footprint(s,table,path,crops,arm):
    """Non-timed, three explicit cycles on the stock render_view source/trim branch."""
    folder=s.work/("footprint"+arm)
    folder.mkdir()
    h=host(s,folder,arm)
    rows=[]
    def settled():
        start=clock()
        time.sleep(1.6)
        samples=[x[1] for x in s.obs.gpu if start+.6<x[0]]
        require(len(samples)>=2,"memory-window")
        return stats(samples)
    def local(e):
        require(e["memOk"],"missing-memory")
        return e["memUsage"]/tm.MiB
    with h, s.obs.watch(h,gpu=True):
        h.open(path)
        for i in range(3):
            view,body,_=h.rpc("render_view",session=h.sid,tier="preview",long_edge=1024,
                              format="rgba8",display="srgb",generation=i+1,
                              adjustments=SUBJECT,geometry=crops[i])
            req=h.seq
            require(view["generation"]==i+1 and len(body)>0,"render")
            s.identity(h)
            require(status(h)[1]==(arm=="B"),"loaded")
            events=h.events_for(req)
            session(events,"DirectML")
            def stage(label):
                item,=[e for e in select(events,"mem_stage") if e["stage"]==label]
                return local(item)
            now=settled()
            during=[x[1] for x in s.obs.gpu if one(events,"request_begin")["t"] /
                    one(events,"request_begin")["qpf"] <= x[0]]
            result=h.rpc("ai_unload",task="subject-segmentation")[0]
            require(result["unloaded"]==int(arm=="B") and not status(h)[1],"unload")
            after=settled()
            recent=[x for x in s.obs.gpu if x[0]>clock()-1]
            require(recent,"ws-window")
            rows.append(dict(source=stage("post_source_pre_trim"),trim=stage("S1"),
                             pre=stage("pre_session"),created=local(one(events,"session_create")),
                             run=local(one(events,"run_end")),mask=stage("post_mask"),
                             end=local(one(events,"request_end")),quiet=now,after=after,
                             localPeak=max(during,default=None),
                             eventPeak=max(local(e) for e in events if e.get("memOk")),
                             ws=stats(x[4] for x in recent)))
    validate_device(h,table,s.obs)
    return dict(rounds=rows, ws=h.peak/tm.MiB,
                postOpen=local(one(h.events_for(one(h.events,"open_session")["req"]),"request_end")),
                peak=max(x[1] for x in s.obs.gpu),shared=max(x[2] for x in s.obs.gpu if x[2] is not None))


def full_memory(s,table,images):
    """Dedicated instrumented S4. Never merge with the unmodified-host timing layer."""
    import render
    canvas=np.empty((4096,6144,3),dtype=np.uint8)
    for i in range(24):
        x,y=1024*(i%6),1024*(i//6)
        canvas[y:y+1024,x:x+1024]=images[i%8]
    path=s.work/"full.png"
    Image.fromarray(canvas).save(path,compress_level=1)
    result=[]
    for i,order in enumerate(("AB","BA")):
        pair={}
        for arm in order:
            folder=s.work/f"full{i}{arm}"
            folder.mkdir()
            write_slots(folder,images[::-1] if i else images)
            h=host(s,folder,arm)
            def segment(h,j):
                t,mask,_=h.subject(slot=j,return_payload=True)
                return hashlib.sha256(mask).digest(),t
            tokens,data=render.interleave(s,h,folder,path,(6144,4096),arm,segment)
            validate_device(h,table,s.obs)
            visible=[]
            for ev in h.events:
                if ev["name"] in ("render_view_done","export_done"):
                    require(ev["width"]==6144 and ev["height"]==4096 and
                            ev["printCached"] is False,"diagnostic-render")
                    visible.append(ev["gen"])
            require(len(visible)==6 and all((x>0)==(arm=="B") for x in visible),"residency")
            require(len(select(h.events,"run_end"))==3,"run-count")
            require(not pair or tokens==ref,"full-parity")
            ref=tokens
            data.update(eventPeak=max(e["memUsage"] for e in h.events if e.get("memOk"))/tm.MiB,
                        headroom=min(e["memBudget"]-e["memUsage"] for e in h.events
                                     if e.get("memOk"))/tm.MiB,
                        wsPeak=h.peak/tm.MiB,localPeak=max(row[1] for row in s.obs.gpu))
            pair[arm]=data
        result.append(pair)
    return dict(pairs=result,summary=render.comparison(result))
