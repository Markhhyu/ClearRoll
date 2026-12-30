"""Reject incomplete or inconsistent A610 receipts before computing paired medians."""
import csv
import json
from math import ceil, isfinite
from pathlib import Path
from statistics import median
import sys

from motion_run import schedule
from stream_host import check
from summarize import sensor_identity

ARMS = "TQR"
POLICIES = "CHL"


def q95(values):
    return sorted(values)[ceil(.95*len(values))-1]


def near(x,y):
    return abs(x-y)<.012


def gesture(row):
    g = row["gesture"]
    ready = g["arrivals"]
    f = g["frames"]
    low = row["policy"]=="L"
    check(len(ready)==91 and ready==sorted(ready) and
          all(isfinite(t) and t>=i*1000/60-.002 for i,t in enumerate(ready)),"invalid input")
    check(1<len(f)<=91 and f[-1]["i"]==90 and f[-1]["width"]==1920,"missing normal release")
    ages,gaps,waits=[],[],[]
    trace=[]
    prev=-1
    end=ready[0]
    for j,z in enumerate(f):
        i=z["i"]
        check(type(i) is int and prev<i<=90 and z["seq"]==z["generation"]==j+2,"gesture sequence")
        check(z["width"]==(960 if low and i!=90 else 1920) and
              (z["expand"]>0)==(z["width"]==960),"wrong resolution")
        check(not z["cached"] and z["begin"]>=ready[i] and z["end"]>end and
              z["host"]>=z["engine"]>0 and z["display"]>0 and
              z["end"]+.012>=z["begin"]+z["host"]+z["display"],"gesture timing")
        age=z["end"]-ready[i]
        ages.append(age)
        gaps.append(z["end"]-end)
        for k in range(prev+1,i+1):
            duration=z["end"]-ready[k]
            waits.append(duration)
            trace.append([k,ready[k],i,z["end"],duration,z["width"]]+
                         ([z["begin"],z["set"],z["get"],z["engine"],z["expand"],z["host"],z["display"]]
                          if i==k else [""]*7))
        prev,end=i,z["end"]
    check(near(g["release"],end-ready[-1]) and near(g["span"],ready[-1]+g["full"]) and
          0<g["release"]<g["full"]<row["release_export"]<=row["edit"]<row["total"],"missing tail")
    check(near(row["release_export"],g["full"]+g["readback"]+row["export"]) or
          0<=row["release_export"]-g["full"]-g["readback"]-row["export"]<20,"export tail")
    count=len(f)
    check(count>2,"too few drag frames")
    exp=0 if row["policy"]=="C" else count-(2 if low else 0)
    check(row["hits"]==exp and row["counts"]["changed"]==count and
          row["counts"]["expanded"]==(count-1 if low else 0),"unverified native branch")
    m=dict(rendered=count,held=sum(z["end"]<ready[-1] for z in f),first=f[0]["end"]-ready[0],
           age50=median(ages),age95=q95(ages),wait50=median(waits),wait95=q95(waits),
           worst=max(waits),gap=max(gaps),last_gap=gaps[-1],held_gap=max(gaps[:-1]),
           last_worst=int(gaps[-1]>max(gaps[:-1])),gaps50=sum(v>50 for v in gaps),
           release=g["release"],full=g["full"],readback=g["readback"],
           jitter=q95([v-i*1000/60 for i,v in enumerate(ready)]),hits=exp)
    for k in ("set","get","engine","expand","host","display"):
        m[k]=median(z[k] for z in f)
    for k in ("film","print","view","pack","readback"):
        m["stage_"+k]=median(z["stages"][k] for z in f)
    return m,trace


def empty(p):
    check(not p["in_flight"] and not p["pending"] and not p["cache_entries"] and
          not p["cache_bytes"] and not p["estimated_in_flight_bytes"], "undrained prefetch")


def navigation(row,m):
    policy=row["policy"]
    steps=row["sw"]["steps"]
    check([v["photo"] for v in steps]==list("BCA") and len(row["bursts"])==2,"switch sequence")
    for step,guess in zip(steps,["C","B",None],strict=True):
        name=step["photo"]
        check(step["open"]>0 and step["view"]>0 and step["display"]>0 and
              step["live"]+.01>=step["open"]+step["view"]+step["display"] and
              step["full"]>step["live"],"switch timing")
        check(not step["reuse"] and (not step["hit"] or policy!="C" and name=="C")
              and step["prediction"]==(None if policy=="C" else guess),"prediction state")
        check(step["queued"] in (0,1) and (not step["queued"] or step["prediction"]) and
              (not step["hit"] or steps[0]["queued"]==1),"unaccounted prefetch")
        for k in ("open","view","live","full","display","lookup","decode","hit","queued"):
            m[name+"_"+k]=float(step[k])
    empty(row["sw"]["state"])
    m["switch"]=row["sw"]["total"]
    m["drain"]=row["sw"]["drain"]
    check(m["switch"]+.01>=sum(v["full"] for v in steps)+m["drain"],"hidden prefetch time")
    m["prefetch_wait"]=row["sw"]["state"]["wait_ms"]
    m["prefetch_mib"]=max(z["pressure"]["cache_bytes"] for z in steps)/2**20
    late=0
    for target,b in zip(("BCA","CAB"),row["bursts"],strict=True):
        stamps=b["arrivals"]
        seen=b["seen"]
        check(b["order"]==target and len(stamps)==3 and
              all(abs(v-80*i)<10 for i,v in enumerate(stamps)) and
              [z["i"] for z in seen]==[0,2],"burst coverage")
        first,last=seen
        check(first["photo"]==target[0] and last["photo"]==target[2] and first["abandoned"]
              and first["end"] is None and first["ready"]>=stamps[1] and not last["abandoned"]
              and last["render"] and last["end"]>last["ready"],"stale handoff")
        check(all(not z["hit"] and z["ready"]>=z["opened"]>=z["start"]>=stamps[z["i"]]
                  for z in seen) and last["start"]>=first["ready"],"burst ordering or warm decode")
        check(not first["reuse"] and last["reuse"]==(target=="BCA" and policy=="L"),"session reuse")
        check(near(last["end"]-stamps[2],b["latency"]) and near(last["end"]-stamps[0],b["total"])
              and b["debt"]>=b["readback"]>0,"burst completion")
        empty(b["state"])
        late+=int(first["render"])
        m[target]=b["latency"]
        m[target+"_span"]=b["total"]
        m[target+"_stale_render"]=int(first["render"])
        m[target+"_cached"]=int(last["cached"])
        m[target+"_until_start"]=last["start"]-stamps[-1]
        m[target+"_open"]=last["opened"]-last["start"]
        m[target+"_view"]=last["ready"]-last["opened"]
        m[target+"_ack"]=last["end"]-last["ready"]
        m[target+"_cleanup"]=b["debt"]-b["readback"]
        m[target+"_check"]=b["readback"]
    empty(row["idle"])
    check(row["counts"]["opens"]==row["counts"]["closes"] and
          row["counts"]["reused"]==int(policy=="L") and
          row["sent"]==m["rendered"]+10 and row["frames"]==row["sent"]+late,"missing work")


def metrics(row):
    labels=row["checks"]
    check(set(labels)=={"start","Afull","Blive","return"} and
          all(v in (0,1) for v in labels.values()),"GPU checks")
    m,trace=gesture(row)
    navigation(row,m)
    for k in ("ready","edit","release_export","export","close","total","frames","peak","private"):
        m[k]=row[k]
    check(m["total"]>m["ready"]+m["edit"]+m["switch"]+m["BCA_span"]+m["CAB_span"]+m["close"]
          and all(isfinite(v) and v>=0 for v in m.values()), "run accounting")
    return m,trace

def summarize(raw,pilot):
    expected=list(schedule())
    check(raw["pilot"] is False and pilot["pilot"] is True and raw["binary"]==pilot["binary"] and
          raw["hz"]==pilot["hz"]>1 and 0<raw["seconds"]<1500,"batch")
    check([(r["block"],r["arm"],r["policy"]) for r in raw["rows"]]==expected and
          [(r["block"],r["arm"],r["policy"]) for r in pilot["rows"]]==expected[:9],"order")
    device=sensor_identity(raw["before"])
    for study in [pilot,raw]:
        check(device==sensor_identity(study["before"])==sensor_identity(study["after"]),"adapter")
        check(len(study["loads"])==(1 if study["pilot"] else 6),"load count")
        for i,(k,gpu,cpu) in enumerate(study["loads"]):
            check(i==k and sensor_identity(gpu,gated=True)==device and 0<=cpu<=100,"load telemetry")
    backends={}
    for r in pilot["rows"]+raw["rows"]:
        check(bool(r["backend"]) and backends.setdefault(r["arm"],r["backend"])==r["backend"],"backend")
        if r["arm"]!="T":
            check(device[0] in r["backend"][0],"GPU mismatch")
    for r in pilot["rows"]:
        checks=r["checks"]
        check(len(checks)==13 and all(v in (0,1) for v in checks.values()) and
              {"start","Afull","return","Blive","2400-90"}.issubset(checks),"pilot GPU")
        edge="1200-" if r["policy"]=="L" else "2400-"
        check(sum(k.startswith(edge) and k!="2400-90" for k in checks)==2,"pilot gesture")
    groups={a+p:[] for a in ARMS for p in POLICIES}
    rows,traces=[],[]
    for r in raw["rows"]:
        m,trace=metrics(r)
        groups[r["arm"]+r["policy"]].append(m)
        code=[r["block"],r["arm"],r["policy"]]
        rows.append(code+list(m.values()))
        traces.extend(code+z for z in trace)
    def med(xs):
        return round(median(xs),4)
    keys=list(groups["TC"][0])
    mid={code:{k:med([r[k] for r in g]) for k in keys} for code,g in groups.items()}
    counts={code:{k:sum(r[k] for r in g) for k in ("held","rendered","last_worst","C_hit","B_queued","C_queued","hits",
                "BCA_stale_render","CAB_stale_render","BCA_cached","CAB_cached")} for code,g in groups.items()}
    pairs={}
    for arm in ARMS:
        for base,candidate in [("C","H"),("C","L"),("H","L")]:
            x,y=groups[arm+base],groups[arm+candidate]
            pair={}
            for k in keys:
                if not all(r[k]>0 for r in x):
                    continue
                d=[j[k]-i[k] for i,j in zip(x,y,strict=True)]
                pct=[100*(j[k]/i[k]-1) for i,j in zip(x,y,strict=True)]
                pair[k]=dict(delta=med(d),pct=med(pct),lower=sum(v<0 for v in d),higher=sum(v>0 for v in d),
                             lo=round(min(pct),4),hi=round(max(pct),4))
            pair["joint"]=sum(j["wait95"]<i["wait95"] and j["held"]>i["held"]
                              for i,j in zip(x,y,strict=True))
            pairs[arm+base+candidate]=pair
    all_checks=[v for r in pilot["rows"]+raw["rows"] for v in r["checks"].values()]
    stats=dict(summary=mid,counts=counts,pairs=pairs,checks=len(all_checks),maximum=max(all_checks),
               seconds=raw["seconds"],hz=raw["hz"])
    return stats,keys,rows,traces


def save(raw,pilot,dest):
    stats,keys,rows,traces=summarize(raw,pilot)
    dest.mkdir()
    (dest/"metrics.json").write_text(json.dumps(stats,indent=2))
    for name,fields,records in [("runs",keys,rows),("traces",[
            "input","arrival","cover","end","wait","width","begin","set","get","engine","expand","host","display"],traces)]:
        with (dest/(name+".csv")).open("x",newline="") as f:
            writer=csv.writer(f,lineterminator="\n")
            writer.writerow(["block","arm","policy"]+fields)
            for row in records:
                writer.writerow([round(z,4) if isinstance(z,float) else z for z in row])
    print("PASS",len(rows),len(traces),stats["checks"],stats["maximum"])


if __name__=="__main__":
    save(json.loads(Path(sys.argv[1]).read_text()),json.loads(Path(sys.argv[2]).read_text()),Path(sys.argv[3]))
