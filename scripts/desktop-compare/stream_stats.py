"""Strict reducer for the complete six-block run, plus compact shareable traces."""
import csv
import itertools
import json
from math import ceil, isfinite
from pathlib import Path
from statistics import median
import sys

from summarize import check, sensor_identity, ORDERS

KEYS = ("open","film","geometry","grade","post-release","film-release","finish",
        "switch-B","precise-B","switch-C","precise-C","switch-A","precise-A")


def q95(xs):
    return sorted(xs)[ceil(.95*len(xs))-1]


def near(x,y):
    return isfinite(x) and abs(x-y)<.01


def validate_drag(d, n, first):
    arrivals=d["arrivals"]
    check(len(arrivals)==n and all(isfinite(x) and x>=i*1000/60-.01 for i,x in enumerate(arrivals))
          and arrivals==sorted(arrivals), "input cadence")
    frames=d["frames"]
    check(1<len(frames)<=n and frames[-1]["i"]==n-1,"missing release")
    prev, end=-1,0.
    for j,f in enumerate(frames):
        i=f["i"]
        check(type(i) is int and prev<i<n and f["seq"]==f["gen"]==first+j,"frame ordering")
        check(f["dispatched"]>=arrivals[i] and f["end"]>end and f["display"]>0 and f["host"]>0
              and f["engine"]>=0 and f["end"]+.01>=f["dispatched"]+f["host"]+f["display"]
              and near(f["end"]-arrivals[i],f["age"]), "frame timing")
        prev,end=i,f["end"]
    check(near(d["duration"],end-arrivals[0]) and near(d["drain"],end-arrivals[-1]),"drain")
    ages=[f["age"] for f in frames]
    ends=[arrivals[0]]+[f["end"] for f in frames]
    gaps=[b-a for a,b in zip(ends,ends[1:])]
    return dict(count=len(frames), coalesced=n-len(frames), first=frames[0]["age"], p50=median(ages),
                p95=q95(ages), max=max(ages), gap=max(gaps), over50=sum(t>50 for t in gaps),
                host=median(f["host"] for f in frames), engine=median(f["engine"] for f in frames),
                display=median(f["display"] for f in frames), drain=d["drain"],
                over_period=sum(t>1000/60 for t in ages),
                cache=sum(f["cached"] for f in frames),
                jitter=q95([t-i*1000/60 for i,t in enumerate(arrivals)]))


def measure(row,ref):
    post=validate_drag(row["post"],121,5)
    film=validate_drag(row["film"],91,5+post["count"])
    seen=row["rapid"]["seen"]
    stamps=row["rapid"]["arrivals"]
    check(len(stamps)==3 and all(abs(v-80*i)<10 for i,v in enumerate(stamps)),"selection cadence")
    check(seen and seen[0]["i"]==0 and seen[-1]["i"]==2 and not seen[-1]["obsolete"]
          and near(seen[-1]["end"]-stamps[-1],row["rapid"]["final"]),"rapid tail")
    check([s["i"] for s in seen]==sorted(set(s["i"] for s in seen)),"rapid order")
    for j,s in enumerate(seen):
        i=s["i"]
        check(s["generation"]==row["frames"]-len(seen)+j+1 and
              s["end"]>=s["ready"] and (j==0 or s["ready"]>seen[j-1]["end"]) and
              (s["obsolete"] or i==2 or s["end"]<=stamps[i+1]), "rapid generation or handoff")
        check(s["photo"]=="BCA"[i] and s["ready"]>=stamps[i] and
              s["obsolete"]==(i<2 and s["ready"]>=stamps[i+1]), "rapid deadlines")
    labels=list(KEYS)+["rapid-"+s["photo"] for s in seen if not s["obsolete"]]
    expected=[1,2,3,4,4+post["count"]]
    last=expected[-1]+film["count"]
    expected+=list(range(last,last+len(labels)-5))
    count=expected[-1]
    check(row["sent"]==count and row["frames"]==count+sum(s["obsolete"] for s in seen)
          and not row["fallback"],"unaccounted frame")
    check(set(labels)==set(row["checks"]) and row["output"]==ref["output"],"TIFF/checkpoint")
    for name,seq in zip(labels,expected,strict=True):
        r=row["checks"][name]
        source_gen = next((s["generation"] for s in seen if name=="rapid-"+s["photo"]),seq)
        check(r["generation"]==source_gen,"checkpoint generation "+name)
        check(r["expected"]==ref["checks"][name] and r["maximum"] in (0,1) and r["seq"]==seq
              and r["photo"]==(name[-1] if name[-1] in "ABC" else "A"),"pixel oracle "+name)
    steps=row["steps"]
    check(list(steps)==["open","film","geometry","grade","finish"],"steps")
    for label,s in steps.items():
        check(s["seq"]==row["checks"][label]["seq"] and
              0 < s["setup"]+s["host"]+s["display"] <= s["total"]+.002,"step timing")
    subtotal=sum(s["total"] for s in steps.values())+row["export"]+sum(row[k]["duration"] for k in ("post","film"))
    check(near(row["edit"],subtotal) and 0<row["edit"]<=row["wall"]<row["total"]<240000,"edit duration")
    check([s["photo"] for s in row["switches"]]==list("BCA"),"switch ordering")
    fields=("host_start","ready","export","wall","edit","total","close","frames","sent")
    m={k:row[k] for k in fields}
    m["private"]=row["usage"]["private_mib"]
    m["start_export_wall"]=row["ready"]+row["wall"]
    m["submit_gap"]=sum(s["total"]-s["setup"]-s["host"]-s["display"] for s in steps.values())
    m["startup_edit"]=row["ready"]+row["edit"]
    m["all_tasks"]=row["ready"]+row["edit"]+row["close"]+row["rapid"]["whole"]
    m["late"]=sum(s["obsolete"] for s in seen)
    m["rapid"]=row["rapid"]["final"]
    # Split at host-return timestamps, not at a presumed GPU start time.
    available=max(stamps[-1],seen[-2]["end"])
    m["rapid_wait"]=available-stamps[-1]
    m["rapid_ready"]=seen[-1]["ready"]-available
    m["rapid_display"]=seen[-1]["end"]-seen[-1]["ready"]
    check(near(m["rapid"],m["rapid_wait"]+m["rapid_ready"]+m["rapid_display"]),"rapid segments")
    m["live"]=median(s["live"] for s in row["switches"])
    m["full"]=median(s["full"] for s in row["switches"])
    for s in row["switches"]:
        check(0 < s["open"]+s["view"]+s["display"] <= s["live"]+.002 and
              near(s["full"],s["live"]+s["precise"]["total"]), "switch timing")
        m["all_tasks"]+=s["full"]
        for k in ("live","full","open","view","display"):
            m[s["photo"]+"_"+k]=s[k]
    for k,s in steps.items():
        m["step_"+k]=s["total"]
    for k,d in [("post",post),("film",film)]:
        m.update({k+"_"+key:value for key,value in d.items()})
    check(all(isfinite(v) and v>=0 for v in m.values()),"invalid metrics")
    return m

def analyze(raw, ref):
    check(raw["control"]=="exposure_baseline_ev","wrong film control")
    check(raw["pilot"] is None and 0<raw["seconds"]<1500 and len(raw["loads"])==6,"incomplete batch")
    device=sensor_identity(raw["before"])
    check(device==sensor_identity(raw["after"]) and raw["hz"]>1,"display")
    for i,(block,gpu,cpu) in enumerate(raw["loads"]):
        check(i==block and sensor_identity(gpu,gated=True)==device and 0<=cpu<=100,"load")
    expected=[(i,arm) for i,arms in enumerate(ORDERS) for arm in arms]
    check([(r["block"],r["arm"]) for r in raw["rows"]]==expected,"order")
    by_arm={arm:[] for arm in "TQR"}
    devices={}
    for row in raw["rows"]:
        a=row["arm"]
        backend=row["backend"]
        check(devices.setdefault(a,backend)==backend,"backend change")
        check(bool(backend) and (a=="T" or device[0] in backend[0]), "wrong device")
        by_arm[a].append(measure(row,ref))
    keys=list(by_arm["T"][0])
    summary={a:{k:round(median(r[k] for r in group),3) for k in keys} for a,group in by_arm.items()}
    counts={a:{k:sum(r[k] for r in group) for k in
               ("post_count","film_count","post_cache","film_cache","post_over50","film_over50",
                "frames","sent","late")} for a,group in by_arm.items()}
    pairs={}
    for a in "QR":
        pairs[a]={}
        for k in ("edit","wall","startup_edit","start_export_wall","total","post_p95","film_p95","post_drain","film_drain",
                  "live","full","B_live","C_live","A_live","rapid","rapid_wait","rapid_ready","rapid_display"):
            diffs=[x[k]-t[k] for x,t in zip(by_arm[a],by_arm["T"],strict=True)]
            ratio=[x[k]/t[k]-1 for x,t in zip(by_arm[a],by_arm["T"],strict=True)]
            boot=sorted(map(median,itertools.product(diffs,repeat=6)))
            pairs[a][k]=dict(faster=sum(v<0 for v in diffs),delta=round(median(diffs),3),
                             pct=round(100*median(ratio),2),
                             interval=[round(boot[ceil(len(boot)*p)-1],3) for p in (.025,.975)])
    return dict(hz=raw["hz"],seconds=raw["seconds"],summary=summary,counts=counts,pairs=pairs,
                maximum=max(check["maximum"] for r in raw["rows"] for check in r["checks"].values()),
                checks=sum(len(r["checks"]) for r in raw["rows"]),rows=by_arm)


def write(raw, result, out):
    out.mkdir()
    (out/"analysis.json").write_text(json.dumps(result,indent=2))
    with (out/"runs.csv").open("x",newline="") as f:
        rows=csv.writer(f,lineterminator="\n")
        keys=list(result["summary"]["T"])
        rows.writerow(["block","arm",*keys])
        for row in raw["rows"]:
            a,i=row["arm"],row["block"]
            r=result["rows"][a][i]
            rows.writerow([i,a,*[round(r[k],4) for k in keys]])
    with (out/"drag.csv").open("x",newline="") as f:
        rows=csv.writer(f,lineterminator="\n")
        keys=("seq","dispatched","engine","host","display","end","age","cached")
        rows.writerow(["block","arm","kind","input","arrival",*keys])
        for row in raw["rows"]:
            for kind in ("post","film"):
                d=row[kind]
                completed={f["i"]:f for f in d["frames"]}
                for i,t in enumerate(d["arrivals"]):
                    rows.writerow([row["block"],row["arm"],kind,i,t,
                                   *[completed.get(i,{}).get(k,"") for k in keys]])


if __name__=="__main__":
    raw=json.loads(Path(sys.argv[1]).read_text())
    ref=json.loads(Path(sys.argv[2]).read_text())
    result=analyze(raw,ref)
    write(raw,result,Path(sys.argv[3]))
    print("PASS",result["checks"],result["maximum"],result["counts"])
