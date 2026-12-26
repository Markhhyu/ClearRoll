"""Replay anonymous same-adapter observations with separate attribution flags."""
from statistics import median
from unittest.mock import patch

from ladder import HERE, read, check
from test_dir09_oracle import number
import probe19 as probe
import results18 as prior
import test_oracle19 as qa


def diagnostics(log,sealed=False):
    check(sealed is False,"no legacy exemption")
    report = probe.review(log)
    number(log["retries"],0,4*report["n"]+1,True)
    for key in ("warmMs","closeMs"):
        number(log[key],0,2000)
    for s in log["samples"]:
        number(s["threadMs"],0,s["wallMs"]+32)
        check(set(s)==set("stage stamp interval skew free gpu temp mhz mw source wallMs threadMs memory engines missing".split()),"schema")
    return log["samples"]


def baseline(panel):
    for s in diagnostics(panel):
        check(s["stage"]=="baseline","stage")
        free,busy,temp,ac,disk,clear,cpu = s["source"]
        check(ac is disk is clear is True,"safety")
        number(temp,1,84,True)
        number(free,1536,8192,True)
        number(busy,0,100,True)
        number(cpu,0,100)


def controls(packets):
    rows = []
    labels = []
    for x in packets:
        check(x["passed"] is True,"control")
        number(x["hosts"],0,0,True)
        p = x["panel"]
        baseline(p)
        rows.append(probe.review(p,True))
        labels.append(x["label"])
    check(labels==["control1","control2"],"controls")
    return rows


def full(records):
    check([r["label"] for r in records]==["full1","full2"],"trial")
    check(all(r["owned"] is r["sameVersion"] is True for r in records),"identity")
    with patch.object(prior,"diagnose",diagnostics):
        return [prior.trial(dict(r,label="new")) for r in records]


def node_limits(samples):
    """Count winning nodes once per sample. The all-node count is separate."""
    from fractions import Fraction
    tally = {}
    for s in samples:
        for k,row in zip(qa.TYPES,s["engines"],strict=True):
            if row is None:
                continue
            rate = sum(Fraction(str(x)) for x in row[:5])
            ticks = Fraction(str(row[5]))
            if max(rate,ticks)<=100:
                continue
            item = tally.setdefault(k,dict(rateOnly=0,ticksOnly=0,both=0,maxRate=0,maxTicks=0))
            key = "both" if min(rate,ticks)>100 else ("rateOnly" if rate>100 else "ticksOnly")
            item[key] += 1
            item["maxRate"] = max(item["maxRate"],float(rate))
            item["maxTicks"] = max(item["maxTicks"],float(ticks))
    return tally


def profile(panel):
    samples = diagnostics(panel)
    data = panel["side"]
    snap = probe.review(panel)
    offsets = [[round(median(s["detail"][j][k] for s in data)/2**20,2)
                for k in (0,1)] for j in range(len(probe.NAMES))]
    changes = []
    for item in snap["jumps"]:
        i = item["index"]-1
        a,b = data[i-1]["detail"],data[i]["detail"]
        same = all(x[2]==y[2] for x,y in zip(a,b,strict=True))
        delta = [(probe.NAMES[j],round((y[0]-x[0])/2**20,3),
                  round((y[1]-x[1])/2**20,3)) for j,(x,y) in enumerate(zip(a,b,strict=True))
                 if x[:2]!=y[:2]]
        changes.append([i+1,item["free"],item["low"],same and not item["incomplete"],delta])
    return dict(n=snap["n"],high=snap["high"],missing=len(snap["incomplete"]),
                bad=snap["invalidNodes"],winners=node_limits(samples),engine=snap["engine"],retries=panel["retries"],
                cost=prior.spread(s["wallMs"] for s in samples),
                skew=prior.spread(1000*s["skew"] for s in samples),
                free=prior.spread(s["free"] for s in samples),memory=offsets,changes=changes)


def campaign(packets, references=None):
    with patch.object(prior,"diagnose",diagnostics):
        return replay(packets,references)


def replay(packets, references=None):
    import results17
    from results18 import idle,interval,durations,life,locked,scan
    import screen12
    last = 0
    out, seen = {},set()
    calibration = None
    for label,p in packets.items():
        if label=="idle":
            out[label] = idle(p,last)
            last = p["receipt"][2]
            continue
        stage,serial = label.split("-")
        gpu = stage in ("vk37","vk512","stream37","stream512")
        check(gpu or stage in ("ar12","ar24","aa24"),"scope")
        d = p["data"]
        request,start,end,exit_code = p["receipt"]
        number(request,last,10**16,True)
        number(start,request,10**16,True)
        number(end,start+1,10**16,True)
        number(exit_code,int(d["state"]!="passed"),int(d["state"]!="passed"),True)
        last = end
        trace = p["trace"]
        check(trace["label"]==d["batch"]==label and d["raw"] is False and d["clean"] is True,"identity")
        check(p["binding"]==dict(physical=True,logical=True,stable=True,thermal="ceil") and
              all(p["binding"][k] is True for k in ("physical","logical","stable")),"binding")
        high,low = (4608,4096) if gpu else (4507,4507)
        number(d["floor"],low,low,True)
        check(serial in (("1","2","3","4") if stage=="aa24" else ("1","2")),"sequence")
        if serial in ("2","4"):
            first = stage+"-"+str(int(serial)-1)
            check(first in out and "retry" in out[first],"sealed")
            source = packets[first]
            qa.retry(out[first]["retry"],state=source["data"]["state"],
                     launches=source["data"]["hosts"],done=source["data"]["done"],
                     released=True,resource=True,attempt=2,cooldown_ns=request-source["receipt"][2])
        if stage=="ar24":
            check(any(k.startswith("ar12-") and val["accepted"]==4 for k,val in out.items()),"12MP")
        if stage=="vk512":
            check(any(k.startswith("vk37-") and val["accepted"]==6 for k,val in out.items()),"promotion")
        if stage=="aa24" and serial in ("3","4"):
            qa.spacer(**p["spacer"]["check"])
            interval(p["spacer"],calibration,out,packets,request)
        if stage=="stream512":
            check(any(k.startswith("stream37-") and val["accepted"]==6 for k,val in out.items()),"stream")
        state = scan(trace,high)
        minimum = sum(seq[-1][0] for seq in trace["scan"].values())
        check(minimum<=end-start,"scan")
        if "dense" in trace["scan"]:
            check(trace["scan"]["dense"]==p["lead"]["rows"]==d["dense"],"lead")
        if "handoff" in trace["scan"]:
            raw = trace["scan"]["handoff"]
            n = screen12.transition(raw,high)[1]
            check(raw==p["handoff"]["rows"] and d["points"]==[[t//10**6,*x] for t,*x in raw[:n]],"handoff")
        if exit_code:
            number(d["done"],0,0,True)
            check("entries" not in d and "match" not in d,"excluded")
            if state=="unadmitted":
                number(d["hosts"],0,0,True)
                check(d["state"]==state and p["checks"]==[] and len(trace["panels"])==1,"no launches")
                record = dict(accepted=0,retry={"handoff":"triplet"}.get(trace["stage"],trace["stage"]))
            else:
                record = stopped(p,state)
        else:
            check(state=="eligible" and len(trace["panels"])==1+len(p["checks"])==1+d["hosts"],"panels")
            number(d["done"],d["hosts"],d["hosts"],True)
            check(minimum+number(d["elapsed"],.001,900)*10**9<=end-start,"clock")
            for panel,log in zip(trace["panels"][1:],p["checks"],strict=True):
                locked(panel,log,low)
            clean = {k:v for k,v in p.items() if k not in ("trace","spacer")}
            if gpu:
                record = tile(clean,stage,references)
            else:
                details = durations(d["entries"],trace["timings"],stage=="aa24")
                if stage=="aa24":
                    record = results17.aa(clean,seen)
                    if serial in ("1","2"):
                        check(calibration is None,"twice")
                        calibration = label
                    else:
                        record["holdout"] = qa.holdout(out[calibration]["clocks"],record["clocks"])
                else:
                    record = life(clean)
                record["details"] = details
                for row,clock in zip(d["entries"],trace["startup"],strict=True):
                    limit = 1000*(row["entry"]["sample"]["row"] if stage=="aa24" else row)["elapsedSec"]
                    number(clock["helloMs"],number(clock["constructorMs"],.001,limit),limit)
                    if stage!="aa24":
                        qa.budget(row)
        out[label] = dict(record,gate=(end-start)*1e-9)
    return out



def stopped(p,state):
    d = p["data"]
    check(d["state"]=="stopped" and p["site"] and not d["done"],"stop")
    reason = d["reason"]
    logs = p["checks"]
    panels = p["trace"]["panels"][1:]
    check(len(logs)==len(panels) and len(p.get("excluded",[]))<=d["hosts"],"logs")
    if state=="transition":
        return prior.stopped(p,state)
    check(state=="eligible" and logs and logs[-1]["regular"]==d["checks"],"last")
    for panel,log in zip(panels[:-1],logs[:-1],strict=True):
        prior.locked(panel,log,d["floor"])
    panel,log = panels[-1],logs[-1]
    if reason=="jitter":
        prior.panel_alignment(panel,log)
        import test_oracle13
        test_oracle13.sensors(log["sensors"])
        test_oracle13.interim(log["interim"],d["floor"],stop=None,launches=0,done=0,
                              retry=False,complete=True,drained=True)
        levels=[r[1] for r in d["checks"]]+[d["low"]]
        check(len(log["interim"])==40 and len(levels)==5 and d["hosts"]==len(logs)-1 and
              max(levels)-min(levels)>256,"jitter")
        return dict(accepted=0,stop=reason,spread=max(levels)-min(levels))
    if d["batch"]=="ar12-1":
        prior.locked(panel,log,4507)
        check(reason=="other" and len(logs)==d["hosts"]==len(p["trace"]["startup"])==1
              and p["trace"]["timings"]==[] and not p.get("excluded")
              and p["site"][-3:]==[["record",35],["observe",21],["check",12]]
              and ["open",107] in p["site"],"handshake")
        clock = p["trace"]["startup"][0]
        number(clock["helloMs"],number(clock["constructorMs"],.001,240000),240000)
        number(d["low"],1536,8192,True)
        return dict(accepted=0,stop="repeated hello")
    if reason=="registration":
        prior.locked(panel,log,d["floor"])
        check(d["hosts"]==len(logs),"launched")
        return dict(accepted=0,stop=reason)
    check(reason in ("load","gpu-load","preflight-free","interim-free"),"fault")
    diagnostics(panel)
    return dict(accepted=0,stop=reason)


def tile(packet,stage,references):
    import results15
    import vulkan19
    import test_tile_oracle19 as oracle
    stream = stage.startswith("stream")
    w,h = oracle.TIERS[int(stage.endswith("512"))]
    expected = (oracle if stream else oracle.first).geometry(w,h)
    d = packet["data"]
    check(len(d["entries"])==d["hosts"]==d["done"]==6,"six processes")
    check(d["caps"]["max_storage_buffer_range"]>=max(expected["requested"]),"caps")
    rows,summary = [],[]
    for entry,mode in zip(d["entries"],oracle.ORDER,strict=True):
        row,stats = entry["row"],entry["stats"]
        vulkan19.validate(row,stats,w,h,mode,stream)
        check(entry["proof"]==references[str(w)][mode] and row not in rows,"proof")
        sample = row["sample"]
        warnings = qa.coverage(row["first"],sample["gapMs"])
        check(stats["startup_ms"][-1]+7450+row["wallMs"] <= 1000*sample["elapsedSec"]+1,
              "startup and drain")
        rows.append(row)
        t = stats["timing"]
        summary.append(dict(mode=mode,first=row["first"],gap=sample["gapMs"],warnings=warnings,
                            allocated=row["total"],local=row["local"],peak=sample["peak"],
                            shared=sample["shared"],working=sample["working"],free=sample["free"],
                            submitWait=t["elapsed_ms"],wait=t.get("fence_wait_ms_total"),
                            stream=t.get("stream_wall_ms"),toDrained=row["wallMs"],
                            seconds=sample["elapsedSec"],initialization=stats["startup_ms"]))
    results15.monitors(packet,rows)
    return dict(accepted=6,rows=summary,warnings=sum(any(x["warnings"]) for x in summary),
                processes=sum(x["seconds"] for x in summary),elapsed=d["elapsed"])


def budget(packets):
    import phase, target_screen
    prior_limit = prior.demand()
    current = [x["entry"]["sample"]["row"] for k,p in packets.items()
               if k.startswith("aa24-") and p["data"]["state"]=="passed"
               for x in p["data"]["entries"]]
    demand = max([prior_limit]+[max(x["peak"],x["preflightFree"]-x["free"]) for x in current])
    high = max(qa.high_floor(demand),target_screen.floor(),phase.target_floor(2715,demand))
    return demand,high


def target(d,packets):
    import target_screen
    demand,high = budget(packets)
    check(d["d24"]==demand and high==d["required"] and d["hosts"]==d["done"]==0,"floor")
    samples = diagnostics(d["panel"])
    check([s["source"] for s in samples]==[r[1:-1] for r in d["points"]]
          and all(s["stage"]=="target" for s in samples),"alignment")
    qa.prev.events(d["points"])
    stats = target_screen.evaluate(d["points"],high)
    check(stats["state"]==d["state"]!="pending","outcome")
    return stats


def auxiliary(records, ranked):
    import detail19
    import ranks19
    stem = "rank" if ranked else "detail"
    check([x["label"] for x in records]==[stem+"1",stem+"2"],"order")
    for x in records:
        check(x["passed"] is True,"complete")
        number(x["hosts"],0,0,True)
        p = x["panel"]
        baseline(p)
        if ranked:
            ranks19.verify(p,x["parts"],x["annotations"])
        else:
            detail19.verify(p,x["parts"])


def additional(records):
    import ranks19
    import test_attribution19
    check([x["label"] for x in records]==["node1","node2"],"order")
    reports = []
    for record in records:
        check(record["passed"] is True,"observation")
        number(record["hosts"],0,0,True)
        p = record["panel"]
        baseline(p)
        parts = record["parts"]
        ranks = record["annotations"]
        ranks19.verify(p,parts,ranks)
        reports.append(test_attribution19.audit(p,parts,ranks,record["extra"]))
    return reports


def main():
    control = read(HERE/"controls19.json")
    trial = read(HERE/"full19.json")
    stamps = read(HERE/"receipts19.json")
    for records,receipts in zip((control,trial),stamps,strict=True):
        qa.pair(receipts)
        check([x["label"] for x in records]==[x["label"] for x in receipts],"labels")
    check(stamps[0][-1]["receipt"][2]<=stamps[1][0]["receipt"][0],"order")
    print("controls",controls(control))
    print("full",full(trial))
    for c in control:
        print(c["label"],profile(c["panel"]))
    for label in ("detail","ranks"):
        records = read(HERE/(label+"19.json"))
        auxiliary(records,label=="ranks")
        for record in records:
            print(record["label"],profile(record["panel"]))
    print("diagnostic only",additional(read(HERE/"nodes19.json")))
    refs = prior.references(read(HERE/"refs18.json"))
    packets = read(HERE/"dir19.json")
    for label,report in campaign(packets,refs).items():
        print(label,report)
        for panel in packets[label]["trace"]["panels"]:
            summary = profile(panel)
            if summary["changes"] or summary["high"]:
                print(label,summary)
    screen = read(HERE/"target19.json")
    print("demand and floor",budget(packets))
    print("target",target(screen,packets),profile(screen["panel"]))


if __name__=="__main__":
    main()
