"""Synthetic only. Exercise unchanged host plumbing; keep errors and output bytes local."""
import json
from pathlib import Path
import struct
import time

from capture import (clock, coverage, host, ms, require, stages, status,
                     SUBJECT, TIMES, tm, trial)

TASK = "subject-segmentation"


def stock_cache(s, path, crops):
    """Populate and reopen the same isolated cache with an explicit model spec."""
    from unittest.mock import patch

    cache = s.work / "stock-predictions"
    cache.mkdir()
    result = []
    refs = []
    for i in range(2):
        folder = s.work / f"cache{i}"
        folder.mkdir()
        s.obs.guard()
        env = tm.env(folder)
        env["CLEARROLL_RETOUCH_CACHE_DIR"] = str(cache)
        with patch.object(tm, "env", return_value=env):
            h = host.Host(s.build, folder, s.ort, trial.MODEL, s.stop)
        with h, s.obs.watch(h):
            h.open(path)
            h.rpc("configure_ai_models", models={TASK: dict(path=str(trial.MODEL),
                  backend="onnx")}, runtime_dir=str(s.ort))
            first, cold = coverage(h, crops[0])
            repeated, hot = coverage(h, crops[0])
            require(first == repeated, "cache-coverage")
            if not i:
                s.identity(h)
            refs.append(first)
        counts = [len(TIMES.findall(h.log)), h.log.count(b"subject prediction cache hit"),
                  h.log.count(b"subject prediction cache stored")]
        require(counts == ([1, 0, 1] if not i else [0, 1, 0]), "cache-events")
        require(not i and TIMES.findall(h.log)[0][0] == b"DirectML" or i == 1, "provider")
        result.append(dict(first=cold, repeated=hot, runs=counts[0], hits=counts[1], stores=counts[2]))
    require(refs[0] == refs[1], "disk-coverage")
    return result


def idle(s, path, crops, ttl):
    folder = s.work / f"idle{ttl}"
    folder.mkdir()
    with s.start(folder, "B") as h, s.obs.watch(h, gpu=True):
        h.open(path)
        if ttl != 90:
            h.rpc("configure_ai_runtime", idle_timeout_secs=ttl)
        ref, _ = coverage(h, crops[0])
        s.identity(h)
        require(status(h) == (ttl, True, "DirectML"), "warm")
        anchor = clock()
        # No interactive RPC until the entire grace interval elapses. The reader
        # consumes stderr concurrently, without poking the host request queue.
        seen = trim = None
        while clock()-anchor < ttl+4:
            require(h.proc.poll() is None, "idle-exit")
            if trim is None and b"idle memory trim:" in h.log:
                trim = ms(anchor)
            if seen is None and b"idle AI unload:" in h.log:
                seen = ms(anchor)
            time.sleep(.1)
        after = status(h)
        rebuilt, rebuild = coverage(h, crops[1])
        require(status(h) == (ttl, True, "DirectML") and rebuilt != ref, "idle-next")
        unload, _, unload_ms = h.rpc("ai_unload", task=TASK)
        unloaded = status(h)
        third, cold = coverage(h, crops[2])
        require(status(h) == (ttl, True, "DirectML") and third not in (ref, rebuilt), "unload-next")
    times = stages(h, 3)
    require(len(s.obs.devices)==1, "device")
    return dict(ttl=ttl, trim=trim, idle=seen, expired=not after[1], explicit=unload["unloaded"],
                explicitMs=unload_ms, released=not unloaded[1], rebuild=rebuild, cold=cold,
                phases=times, memory=snapshots(s.obs.gpu, anchor, ttl)), [ref,rebuilt,third]


def snapshots(records, anchor, ttl):
    def window(lo, hi):
        rows=[x[1] for x in records if lo <= x[0]-anchor < hi]
        return dict(low=min(rows),high=max(rows),count=len(rows)) if rows else None
    return dict(start=window(0,3), settled=window(7,10),
                before=window(ttl-4,ttl-1), after=window(ttl+2,ttl+4))


def switch(s, path, crops, spec):
    folder = s.work / "switch"
    folder.mkdir()
    with s.start(folder, "B") as h, s.obs.watch(h, gpu=True):
        h.open(path)
        responses = []
        for i, model in enumerate((None, spec, dict(path=str(trial.MODEL)))):
            start = clock()
            if model:
                h.rpc("configure_ai_models", models={TASK:model}, runtime_dir=str(s.ort))
                require(not status(h)[1], "switch-live")
            change = ms(start)
            before = clock()
            time.sleep(.65)
            free = [row[1] for row in s.obs.gpu if before+.25 < row[0]]
            token, latency = coverage(h,crops[0])
            if i==0:
                first=token
            if i==2:
                require(first==token, "roundtrip")
            s.identity(h)
            require(status(h)==(90,True,"DirectML"), "switch-provider")
            responses.append(dict(config=change, latency=latency, same=first==token,
                                  before=min(free,default=None)))
    return dict(switch=responses, phases=stages(h,3),
                peak=max(x[1] for x in s.obs.gpu), ws=h.peak/tm.MiB)


def send(h, method, **params):
    h.seq += 1
    header = json.dumps(dict(id=h.seq, method=method, params=params)).encode()
    h.proc.stdin.write(struct.pack("<II",len(header),0)+header)
    h.proc.stdin.flush()
    return h.seq


def drain(h, pending):
    results = {}
    for _ in range(128):
        size, count = struct.unpack("<II",h.proc.stdout.read(8))
        require(0<size<=4<<20 and 0<=count<=65536,"frame")
        header=h.proc.stdout.read(size)
        require(len(header)==size,"short")
        reply=json.loads(header,object_pairs_hook=host.unique)
        if "event" in reply:
            require(count==0 and not {"id","result","error","ok"}.intersection(reply),"event")
            continue
        key=reply.get("id")
        require(type(key) is int and key in pending and key not in results,"id")
        ok=reply.get("ok")
        require(type(ok) is bool and ("error" in reply)==(not ok)
                and ("result" in reply)==ok,"response")
        require(count==(65536 if ok and pending[key]=="mask" else 0),"length")
        if count:
            require(len(h.proc.stdout.read(count))==count,"payload")
        results[key]=reply
        if len(results)==len(pending):
            return results
    raise ValueError("events")


def request(h, crop, width=256):
    return send(h,"mask_preview",session=h.sid,progress_id="study",width=width,height=256,
                no_film=True,geometry=crop,adjustments=SUBJECT)


def recovery(s,path,crops,refs):
    folder=s.work/"recovery"
    folder.mkdir()
    with s.start(folder,"B") as h:
        h.open(path)
        key=request(h,crops[3])
        time.sleep(.35)
        start=clock()
        cancel=send(h,"cancel",session=h.sid,progress_id="study")
        replies=drain(h,{key:"mask",cancel:"cancel"})
        elapsed=ms(start)
        running=replies[cancel]["result"]["was_running"]
        cancelled=replies[key].get("error",{}).get("code")=="cancelled"
        token,_=coverage(h,crops[0])
        require(token==refs[0] and status(h)[1:]==(True,"DirectML"), "cancel-next")
        invalid=request(h,crops[0],0)
        refused=not drain(h,{invalid:"mask"})[invalid]["ok"]
        token,_=coverage(h,crops[1])
        require(token==refs[1], "invalid-next")
        h.rpc("set_segmentation_model",path=str(folder/"absent.onnx"))
        missing=request(h,crops[4])
        rejected=not drain(h,{missing:"mask"})[missing]["ok"]
        live=status(h)[1]
        h.rpc("set_segmentation_model",path=str(trial.MODEL))
        token,_=coverage(h,crops[2])
        require(token==refs[2] and status(h)[1:]==(True,"DirectML"), "model-next")
        s.identity(h)
    require(len(TIMES.findall(h.log))>=3, "missing-runs")
    return dict(running=running,cancelled=cancelled,elapsed=elapsed,badInput=refused,
                missingRejected=rejected,missingLoaded=live,validAfter=3)


def terminate(s,path,crops,ref):
    folder=s.work/"interrupt"
    folder.mkdir()
    h=s.start(folder,"B")
    try:
        h.open(path)
        request(h,crops[0])
        time.sleep(.35)
        require(h.proc.poll() is None, "early-exit")
        start=clock()
        h.proc.kill()
        code=h.proc.wait(timeout=5)
        elapsed=ms(start)
    finally:
        h.__exit__(RuntimeError,None,None)
    require(code!=0 and h.proc.poll() is not None,"terminate")
    row,outputs=s.stock(path,crops,[0],"B")
    require(outputs==[ref] and row["loaded"]==1,"restart")
    return dict(reaped=True,elapsed=elapsed,newHostOk=True)


def configuration_faults(s, path, crops, refs):
    """Malformed synthetic file only. Never alter an installed model or a DLL."""
    folder = s.work / "configuration"
    folder.mkdir()
    with (folder / "invalid.onnx").open("xb") as f:
        f.write(b"not an ONNX protobuf")
    with s.start(folder, "B") as h, s.obs.watch(h, gpu=True):
        h.open(path)
        before = h.rpc("ai_runtime_status")[0]["device_id"]
        cfg = send(h, "configure_ai_runtime", device_id=65535)
        result = drain(h, {cfg:"configure"})[cfg]
        after = h.rpc("ai_runtime_status")[0]["device_id"]
        require(before == after, "device-change")
        token, _ = coverage(h, crops[0])
        require(token == refs[0] and status(h)[1:] == (True,"DirectML"), "config-next")
        h.rpc("set_segmentation_model", path=str(folder / "invalid.onnx"))
        require(not status(h)[1], "switch-live")
        seq = request(h, crops[4])
        refused = not drain(h, {seq:"mask"})[seq]["ok"]
        live = status(h)[1]
        h.rpc("set_segmentation_model", path=str(trial.MODEL))
        token, _ = coverage(h, crops[1])
        require(token == refs[1] and status(h)[1:] == (True,"DirectML"), "corrupt-next")
        s.identity(h)
    return dict(invalidDeviceRejected=not result["ok"], deviceUnchanged=before==after,
                corruptRejected=refused, corruptLoaded=live, validAfter=2)
