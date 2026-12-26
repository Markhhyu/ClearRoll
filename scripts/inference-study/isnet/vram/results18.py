"""Replay of anonymous DIR-18 telemetry. No device imports on the offline path."""
from statistics import median
from ladder import HERE, check, read
from test_dir09_oracle import number
import admit18
import test_oracle18 as qa


def spread(values):
    seq = list(values)
    return [round(v,4) for v in (min(seq),median(seq),max(seq))]


def diagnose(log, sealed=False):
    check(log["closed"] is True and log["samples"],"closed")
    for field in ("warmMs","closeMs"):
        number(log[field],0,2000)
    prev = 0
    paired = None
    for i,rec in enumerate(log["samples"]):
        current = rec["stamp"]+rec["skew"]
        if paired is not None:
            check(abs(current-paired-rec["interval"])<1e-6,"paired")
        paired = current
        check(set(rec)==set("stage stamp interval skew free gpu temp mhz mw source wallMs threadMs "
                            "memory engines missing".split()),"schema")
        prev = number(rec["stamp"], prev+.001,prev+10)
        number(rec["skew"],0,.1)
        number(rec["interval"],.01,10)
        number(rec["free"],1536,8192,True)
        number(rec["temp"],1,84,True)
        number(rec["gpu"],0,100,True)
        number(rec["mhz"],1,6000,True)
        number(rec["mw"],1,500000,True)
        number(rec["threadMs"],0,number(rec["wallMs"],.0001,250)+32)
        check(rec["wallMs"]<250 and len(rec["memory"])==5 and len(rec["engines"])==7,"groups")
        number(rec["missing"],0,100000,True)
        for row in rec["memory"]:
            check(len(row)==3,"memory")
            for x in row:
                number(x,0,2**50,True)
        for j,row in enumerate(rec["engines"]):
            if sealed and (i,j)==(100,0):
                # Keep the impossible 3D reading verbatim on this excluded
                # capture. No engine votes or promotion for this panel.
                check(rec["stage"]=="dense" and rec["gpu"]==2 and
                      row==[.0452,0.,.0035,0.,2945.4024,2948.3254,1],"sealed overflow")
                continue
            if row is not None:
                check(len(row)==7,"engine")
                for x in row[:-1]:
                    number(x,0,1000)
                number(row[-1],1,256,True)
    return log["samples"]


def cost(blocks):
    added, order, raw = [],[],[]
    for block,role in zip(blocks,"ABBABAAB",strict=True):
        check(block["role"]==role and len(block["rows"])==6,"schedule")
        samples = diagnose(block) if role=="B" else []
        check(len(samples)==(6 if role=="B" else 0),"coverage")
        if not samples:
            check(set(block)=={"rows","role"},"A")
        for i,r in enumerate(block["rows"]):
            check(len(r)==11 and r[3] is r[4] is r[5] is True,"limits")
            number(r[0],4507,8192,True)
            number(r[1],0,100,True)
            number(r[2],1,84,True)
            number(r[6],0,100)
            number(r[7],500,number(r[9],500,2000))
            number(r[8],0,number(r[10],0,r[9]+32))
            if samples:
                check(samples[i]["stage"]=="baseline" and r[:7]==samples[i]["source"]
                      and r[9]-r[7]>=samples[i]["wallMs"],"point")
        added.extend(samples)
        order.append(median(r[9] for r in block["rows"]))
        raw.extend(block["rows"])
    check(len(added)==24 and median(x["wallMs"] for x in added)<100,"overhead")
    return dict(total=len(raw),paired=[round((order[i+1]-order[i])*(1 if i in (0,6) else -1),3)
                                      for i in range(0,8,2)],
                warm=spread(x["warmMs"] for x in blocks if x["role"]=="B"),
                close=spread(x["closeMs"] for x in blocks if x["role"]=="B"),
                cli=spread(r[7] for r in raw),incomplete=sum(x["missing"]>0 for x in added),
                **{k:spread(x[k] for x in added) for k in
                   ("wallMs","threadMs","skew","gpu","free","mhz","mw")})


def overhead(batches):
    first,second = batches
    a,b = first
    check(a["role"]=="A" and len(a["rows"])==6 and b["role"]=="B" and b["rows"]==[]
          and b["closed"] is True and len(b["samples"])==1,"stopped")
    return dict(excluded=number(b["samples"][0]["wallMs"],250,1000),included=cost(second))


def scan(trace, floor, prefix=True, sealed=False):
    import results12
    import screen12
    block = trace["scan"]
    logs = trace["panels"]
    samples = diagnose(logs[0],sealed)
    rows = []
    for name in ("quiet","dense","handoff"):
        rows.extend((name,r[1:-1]) for r in block.get(name,()))
    for records in block.values():
        qa.events(records)
    check([(s["stage"],s["source"]) for s in samples]==rows,"alignment")
    if prefix:
        status = qa.quiet(block["quiet"],floor)
        check(status==admit18.window(block["quiet"],floor),"prefix")
        if status!="eligible":
            check(list(block)==["quiet"] and trace["stage"]=="quiet"
                  and trace["verdict"]==status,"window")
            return status
    else:
        check("quiet" not in block,"old")
    dense = block["dense"]
    lead = screen12.quiet_cont1.dense(dense)
    pkt = dict(data=dict(dense=dense),lead=dict(rows=dense,state=lead))
    if lead=="eligible":
        hand = block["handoff"]
        state,n = screen12.transition(hand,floor)
        pkt["data"]["points"] = [[ts//10**6,*r] for ts,*r in hand[:n]]
        pkt["handoff"] = dict(rows=hand,state=state)
    _,state = results12.verify_screen(pkt,floor)
    check(trace["verdict"]==state and trace["stage"]==("handoff" if lead=="eligible" else "dense"),"stage")
    return state


def panel_alignment(panel,log):
    samples = diagnose(panel)
    check([r["source"] for r in samples if r["stage"]=="regular"] ==
          [r[1:] for r in log["regular"]],"regular")
    expected = []
    for i,row in enumerate(log["regular"]):
        expected.append(("regular",row[1:]))
        if i<2:
            for p,n,t,free,flag in log["interim"][20*i:20*(i+1)]:
                if n%4==0 or (i+n>1 and abs(free-previous)>128):
                    expected.append(("interim",[free]))
                previous = free
    actual = [(r["stage"],r["source"]) for r in samples]
    # The extra reference free() immediately preceding stable() is unrecorded.
    if actual!=expected and len(actual)==len(expected)+1:
        check(actual[1]==("interim",[log["interim"][0][3]]),"first interim")
        actual.pop(1)
    check(actual==expected,"interim sequence")
    for i,(pair,seq,stamp,free,flag) in enumerate(log["interim"]):
        check((pair,seq)==(1+i//20,1+i%20),"interval order")
        check(log["regular"][pair-1][0]-.5<=stamp/10**6<=log["regular"][pair][0]+.5,
              "interval clock")
    return samples


def locked(panel,log,floor):
    panel_alignment(panel,log)
    return qa.locked(log,floor)


def trial(trace):
    key = trace["label"]
    check(key in ("old","new","idle") and trace["passed"] is True,"trial")
    number(trace["hosts"],0,0,True)
    number(trace["high"],4507,4507,True)
    check(scan(trace,4507,key!="old")=="eligible" and len(trace["panels"])==2,"admit")
    checks = trace["checks"]
    delta = locked(trace["panels"][1],checks,4507)
    values = [r[1] for r in checks["regular"]]+[number(trace["low"],4507,8192,True)]
    check(max(values)-min(values)<=256,"jitter")
    return dict(delta=delta,counts={k:len(v) for k,v in trace["scan"].items()},
                intervals=[spread(x["wallMs"] for x in log["samples"]) for log in trace["panels"]])


def demand():
    rows = [x["entry"]["sample"]["row"] for stage in (16,17)
            for label,p in read(HERE/f"dir{stage}.json").items() if label.startswith("aa24")
            for x in p["data"]["entries"]]
    check(len(rows)==24,"history")
    return max(max(row["peak"],row["preflightFree"]-row["free"]) for row in rows)


def target(d):
    import target_screen
    import phase
    prior = demand()
    high = max(qa.high_floor(prior),target_screen.floor(),phase.target_floor(2715,prior))
    for field in ("hosts","done"):
        number(d[field],0,0,True)
    qa.events(d["points"])
    check(prior==d["d24"] and high==d["required"] and d["hosts"]==d["done"]==0,"budget")
    stats = target_screen.evaluate(d["points"],high)
    check(stats["state"]=="pending" and d["state"]=="stopped" and
          d["fault"]=={"step":"use","type":"array","index":len(d["points"]),"exit":1}
          and len(d["points"])==99 and stats["eligible"]==0,"sealed incomplete poll")
    stats.update(state="stopped",stop="counter array")
    rows = diagnose(d["panel"])
    check([r["source"] for r in rows]==[r[1:-1] for r in d["points"]]
          and all(r["stage"]=="target" for r in rows),"target points")
    return stats


def life(p):
    import results13
    import results17
    from ladder import prechecks
    from test_oracle15 import LOADED
    g = p["data"]
    rows = g["entries"]
    check(g["hosts"] == g["done"] == len(rows) == 4 and g["match"] is True,"processes")
    check(len({tuple(x["maskMs"] for x in r["rounds"]) for r in rows})==4, "duplicate host")
    total = 0
    for r,role in zip(rows,qa.LABELS,strict=True):
        check(r["arm"]==role and r["raw"] is False and r["acPower"] is True,"arm")
        prechecks(r["checks"],4507)
        for k in ("exitCode","cacheHits","restarts","cpuFallbacks"):
            number(r[k],0,0,True)
        number(r["directmlInferences"],3,3,True)
        check(len(r["states"]) == 9 and all(x is (y=="1") for x,y in
              zip(r["states"],LOADED[role],strict=True)),"resident")
        number(r["first"],.001,1000)
        number(r["gapMs"],.001,1000)
        number(r["peak"],.001,6144)
        number(r["working"],.001,6144)
        number(r["free"],1536,8192,True)
        number(r["adapters"],1,1,True)
        check(number(r["extCpuBusyPct"],0,40)<40,"cpu")
        number(r["preflightFree"],4507,r["checks"][-1][1],True)
        number(r["samples"],30,10000,True)
        number(r["heap"],.001,r["peak"]+512)
        check(abs(r["preflightFree"]-r["free"]-r["peak"])<=512,"residency")
        check(len(r["segments"])==5,"segments")
        number(r["shared"],0,2**16)
        for shared,free in r["segments"]:
            number(shared,0,r["shared"]+.005)
            number(free,r["free"],8192,True)
        for k in ("before","render","renderPeak","export","exportPeak","released"):
            number(r[k],.001,r["peak"])
        check(r["render"]<=r["renderPeak"] and r["export"]<=r["exportPeak"], "render window")
        levels = [x[1] for x in r["checks"]]+[r["preflightFree"]]
        check(min(levels)>=4507 and max(levels)-min(levels)<=256,"admission")
        ticks,calls = r["coverage"]
        number(ticks,r["samples"],10000,True)
        number(calls,ticks+2,2*ticks+1,True)
        check(len(r["windows"])==14 and len(r["unload"])==2,"windows")
        for count,span in r["windows"]:
            number(count,5,r["samples"],True)
            number(span,550,min(1000,(count-1)*(r["gapMs"]+.0005)))
        check(sum(n for n,_ in r["windows"]) <= r["samples"],"coverage")
        elapsed = number(r["elapsedSec"],.001,240)
        total += elapsed+r["checks"][-1][0]/1000
        ms = number(r["viewMs"],.000001,240000)
        export,render,encode = r["exportMs"]
        number(export,.001,240000)
        number(render,.000001,export)
        number(encode,.000001,export-render+.1)
        ms += export
        for n,duration in r["unload"]:
            number(n,int(role!="A"),int(role!="A"),True)
            ms += number(duration,.000001,240000)
        check(len(r["rounds"])==3,"runs")
        for trial,stages in zip(r["rounds"],r["stages"],strict=True):
            results13.oracle.segment_ms(stages,trial["maskMs"])
            check(stages[1]>0,"execute")
            ms += trial["maskMs"]+number(trial["openMs"],.000001,240000)
            for k in ("open","live","closed","peak"):
                number(trial[k],.000001,r["peak"])
            check(trial["live"]<=trial["peak"], "live window")
        check(ms+13*1450+2000<=elapsed*1000+1,"cost")
    check(total-.006<=g["elapsed"]<900,"drain")
    results13.monitors(dict(p,data=dict(g,entries=[dict(entry=dict(sample=dict(row=r))) for r in rows])),False)
    summaries = []
    for r in p["data"]["entries"]:
        arm = r["arm"]
        number(r["shared"], 0, 2048)
        # The local driver sets match only after comparing the full signatures
        # and requiring all four clean exits. No image identifiers are retained.
        summary = {k:r[k] for k in ("peak","shared","working","free","preflightFree",
                                     "heap","gapMs","elapsedSec")}
        summary.update(role=arm, keep=arm!="A", loaded=r["states"],
                       when="before" if arm=="R" else "after",
                       unloads=[x[0] for x in r["unload"]], freshDml=r["directmlInferences"],
                       stagesMs=r["stages"], maskMs=[x["maskMs"] for x in r["rounds"]],
                       otherMs=dict(preview=r["viewMs"], export=r["exportMs"][0],
                                    unload=r["unload"][0][1], cleanup=r["unload"][1][1]))
        proof = r["verified"]
        check(set(proof)==results17.PROOF_FIELDS and all(v is True for v in proof.values())
              and r["timeoutSec"] == 90, "capture")
        summary.update(proof, sameDeploy=p["binding"]["stable"], sameRecipe=p["data"]["match"],
                       freshProcess=r["restarts"] == 0, sameOutputs=p["data"]["match"],
                       noIdleEviction="idle" not in r, residencyWindows=len(r["windows"]) == 14,
                       drained=r["exitCode"] == 0, clean=p["data"]["clean"],
                       sameMasks=p["data"]["match"])
        summaries.append(summary)
    totals = qa.life(summaries)
    def values(r):
        t = r["rounds"][1]
        return [r["stages"][1][0],r["stages"][1][1],t["maskMs"],r["before"],
                r["unload"][0][1],r["viewMs"],r["exportMs"][0],r["peak"],
                r["shared"],r["free"],r["elapsedSec"]]
    pairs = [[round(x-y,4) for x,y in zip(values(rows[r]),values(rows[a]),strict=True)]
             for r,a in ((1,0),(2,3))]
    return dict(accepted=4,pairs=pairs,totals=totals)


def durations(entries, times, aa):
    check(len(entries)==len(times)>0,"clock count")
    for entry,record in zip(entries,times,strict=True):
        row = entry["entry"]["sample"]["row"] if aa else entry
        check(set(record)=={"render_view","export_frame","shutdownMs"},"time keys")
        for phase,key in (("render_view","render"),("export_frame","encode_write")):
            stage = record[phase]
            check(set(stage)=={"print","post","readback","total",key},"time keys")
            for value in stage.values():
                number(value,0,1000*row["elapsedSec"])
            number(stage["total"],.000001,1000*row["elapsedSec"])
        number(record["shutdownMs"],.000001,1000*row["elapsedSec"])
        source = record["export_frame"]
        if not aa:
            preview = record["render_view"]
            check(preview["render"]<=preview["total"]+.001<=row["viewMs"]+.01
                  and source["total"]<=row["exportMs"][0]+.01,"overrun")
            cost = sum(t["openMs"]+t["maskMs"] for t in row["rounds"])
            cost += sum(u[1] for u in row["unload"])+row["viewMs"]+row["exportMs"][0]
            check(cost+record["shutdownMs"]<=row["elapsedSec"]*1000+1,"overlap")
            if row["arm"]=="I":
                check(1000*(row["idle"][0]-row["idle"][1])>=row["rounds"][0]["maskMs"],"idle span")
            elif row["arm"]=="Q":
                check(not {"idle","idleRpcs","eventCount"}.intersection(row),"unexpected idle")
        check([source["print"],source["encode_write"]]==
              ([row["printMs"],row["encodeMs"]] if aa else row["exportMs"][1:]),"export clocks")
    return {phase:{k:spread(r[phase][k] for r in times) for k in times[0][phase]}
            for phase in ("render_view","export_frame")} | {"shutdownMs":spread(r["shutdownMs"] for r in times)}


def tile(packet, size, references):
    import vulkan18
    import test_tile_oracle18 as oracle
    import results15
    g = packet["data"]
    check(g["hosts"]==g["done"]==len(g["entries"])==6,"processes")
    w,h = size
    check(g["caps"]["max_storage_buffer_range"]>=max(oracle.geometry(w,h)["requested"]),"range")
    rows,summary = [],[]
    for item,mode in zip(g["entries"],oracle.ORDER,strict=True):
        row,stats = item["row"], item["stats"]
        vulkan18.validate(row,stats,w,h,mode)
        check(row not in rows and item["proof"]==references[str(w)][mode],"independent")
        rows.append(row)
        s = row["sample"]
        summary.append([mode,row["local"],row["total"],s["peak"],s["shared"],s["free"],
                        row["submitMs"],row["wallMs"],s["elapsedSec"],row["first"],s["gapMs"]])
    results15.monitors(packet,rows)
    return dict(accepted=6,rows=summary,warnings=sum(x[-1]>250 for x in summary),
                elapsed=g["elapsed"],sumProcesses=sum(r[8] for r in summary))


def interval(selection, calibration, out, packets, request):
    check(calibration is not None and selection["after"]==calibration,"freeze")
    key = selection["label"]
    check(key in out and key.split("-")[0]==selection["check"]["kind"],"spacer")
    qa.spacer(**selection["check"])
    check(out[key]["accepted"]==selection["check"]["accepted"],"accepted")
    before = packets[calibration]["receipt"][2]
    start,_,end,code = packets[key]["receipt"]
    check(code==0 and before<=number(selection["frozenNs"],before,start,True)
          and end<=number(selection["reviewNs"],end,request,True),"order")


def idle(p,last):
    request,start,end,code = p["receipt"]
    number(request,last,10**16,True)
    number(start,request,10**16,True)
    number(end,start+1,10**16,True)
    number(code,0,0,True)
    trace = p["trace"]
    check(trace["label"]=="idle" and trace["sameVersion"] is trace["owned"] is True,"independent")
    report = trial(trace)
    minimum = sum(seq[-1][0] for seq in trace["scan"].values())
    check(minimum+trace["checks"]["regular"][-1][0]*10**6<=end-start,"clock")
    return dict(report,accepted=0,gate=(end-start)*1e-9)


def campaign(packets, references=None):
    import results17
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
        gpu = stage in ("vk37","vk512")
        check(gpu or stage in ("ar12","ar24","aa24","iq12"),"scope")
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
            interval(p["spacer"],calibration,out,packets,request)
        sealed = label=="vk37-1"
        if sealed:
            check(exit_code==1 and d["state"]=="stopped" and d["reason"]=="jitter"
                  and d["hosts"]==0 and len(trace["panels"][0]["samples"])==131,"sealed")
        state = scan(trace,high,sealed=sealed)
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
                record = tile(clean,(37,341) if stage=="vk37" else (512,512),references)
            else:
                details = durations(d["entries"],trace["timings"],stage=="aa24")
                if stage=="aa24":
                    record = results17.aa(clean,seen)
                    if serial in ("1","2"):
                        check(calibration is None,"twice")
                        calibration = label
                    else:
                        record["holdout"] = qa.holdout(out[calibration]["clocks"],record["clocks"])
                elif stage=="iq12":
                    record = results17.controls(clean)
                else:
                    record = life(clean)
                record["details"] = details
        out[label] = dict(record,gate=(end-start)*1e-9)
    return out


def stopped(p, state):
    """Do not credit output produced by any participant in a stopped group."""
    d = p["data"]
    logs = p["checks"]
    number(d["hosts"],0,8,True)
    check(d["state"]=="stopped" and p["site"] and d["done"]==0,"stop")
    check(len(p.get("excluded",[]))<=d["hosts"],"excluded")
    if state=="transition":
        check(d["reason"]=="transition" and d["hosts"]==0 and not logs and
              not d["checks"] and d["low"] is None and len(p["trace"]["panels"])==1,"handoff")
        levels = [r[1] for r in p["handoff"]["rows"][-5:]]
        return dict(accepted=0,stop=state,spread=max(levels)-min(levels))
    if d["batch"]=="ar12-1":
        check(state=="eligible" and d["reason"]=="other" and d["hosts"]==1
              and len(logs)==len(p["trace"]["panels"])==1 and not p.get("excluded")
              and p["trace"]["timings"]==[] and logs[0]["regular"]==d["checks"]
              and p["site"]==[["<module>",54],["__exit__",210],["timings",50],["check",12]],"unrecorded")
        qa.locked(logs[0],4507)
        return dict(accepted=0,stop="RPC accounting",missingLockedPanel=True)
    check(state=="eligible" and len(logs)>0 and len(p["trace"]["panels"])==1+len(logs),"evidence")
    panels = p["trace"]["panels"][1:]
    for panel,log in zip(panels[:-1],logs[:-1],strict=True):
        locked(panel,log,d["floor"])
    log = logs[-1]
    check(log["regular"]==d["checks"],"last")
    if d["reason"]=="registration" and d["batch"]=="aa24-1":
        locked(panels[-1],log,d["floor"])
        diag, fault = d["diagnostic"],p["fault"]
        first = fault["first"]
        reg = diag["segments"]["registration"]
        check(d["hosts"]==len(logs)==1 and not p.get("excluded") and not p["trace"]["timings"]
              and fault["primary"]=="RuntimeError" and not fault["secondary"]
              and fault["quarantine"] is False and first["matched"] is True and first["state"]=="late"
              and first["before"]=={"no-instance":13,"no-positive-local":0}
              and reg["invalid"]=={"no-instance":13}
              and diag["registration"][0]==first["firstMs"]>1000
              and diag["registration"][1:3]==[reg["count"],reg["spanMs"]]
              and diag["segments"]["open"]["missingCause"]=="unreached"
              and ["readiness_snapshot",179] in p["site"],"late first")
        check(0 < number(diag["gapMs"],0,1000)==reg["gapMs"] and
              diag["samplerError"] is diag["failedCycle"] is diag["calibration"] is None,"sampling")
        check(all(diag["segments"][key]["missingCause"]=="unreached" for key in
                  ("open","mask","beforeView","render","export","released","closed"))
              and diag["segments"]["tail"]["missingCause"]=="no-window","timing")
        free = [r[1] for r in log["regular"]]
        free.append(number(d["pre"],4507,free[-1],True))
        check(max(free)-min(free)<=256,"admission")
        number(d["low"],1536,d["pre"],True)
        return dict(accepted=0,stop="registration",firstMs=first["firstMs"],
                    misses=reg["invalid"],gap=diag["gapMs"])
    if d["reason"]=="jitter":
        check(d["hosts"]==len(logs)-1 and len(log["regular"])==4
              and len(log["interim"])==40 and all(x[-1] is None for x in log["interim"]),"locked")
        samples = panel_alignment(panels[-1],log)
        if d["batch"]=="vk37-1":
            import test_oracle13
            test_oracle13.sensors(log["sensors"])
            test_oracle13.interim(log["interim"],4096,stop=None,launches=0,done=0,
                                  retry=False,complete=True,drained=True)
            check([r[1] for r in log["regular"]]==[4932,4700,4976,5000]
                  and d["low"]==5000 and ["admit",120] in p["site"],"locked stop")
        regular = [r for r in samples if r["stage"]=="regular"]
        check(all(0<r[3]<85 and r[2]<30 and r[-1]<40 and all(r[4:7])
                  for r in log["regular"]),"safety")
        free = [x[1] for x in log["regular"]]+[number(d["low"],d["floor"],8192,True)]
        check(max(free)-min(free)>256,"range")
        return dict(accepted=0,stop=d["reason"],spread=max(free)-min(free),
                    interimMin=min(x[3] for x in log["interim"]),
                    regularMiB=[[[x/2**20,y/2**20,n] for x,y,n in r["memory"]] for r in regular])
    check(d["reason"] in ("load","preflight-free","gpu-load","interim-free"),"unknown stop")
    diagnose(panels[-1])
    if d["reason"]=="load":
        check(log["regular"][-1][2]>=30 or log["regular"][-1][-1]>=40,"load")
    if d["reason"]=="interim-free":
        check(log["interim"][-1][-1]=="interim-free" and log["interim"][-1][3]<d["floor"],"free")
    return dict(accepted=0,stop=d["reason"])


def changes(panel, sealed=False):
    """Report simultaneous changes, with no causal claims or cross-query joins."""
    from collections import Counter
    from load16 import GROUPS, TYPES
    samples = diagnose(panel,sealed)
    votes, peaks, jumps = Counter(),[],[]
    high = 0
    previous = None
    for item in samples:
        if item["gpu"]>=15:
            high += 1
            ranked = sorted(((sum(r[:5]),kind,r) for r,kind in
                             zip(item["engines"],TYPES,strict=True) if r is not None),reverse=True)
            busy,kind,row = ranked[0]
            if (not sealed and not item["missing"] and row[6]==1 and min(busy,row[5])>=15 and
                    abs(busy-row[5])<=2 and (len(ranked)==1 or busy>ranked[1][0]) and
                    .5 <= item["interval"] <= 2):
                votes[kind] += 1
                maxima = row[:5]
                if 2*max(maxima)>busy:
                    peaks.append(GROUPS[maxima.index(max(maxima))])
        if previous is not None:
            change = item["free"]-previous["free"]
            if abs(change)>128:
                paired = list(zip(item["memory"],previous["memory"],strict=True))
                deltas = [[round((x-y)/2**20,3) for x,y in zip(a[:2],b[:2],strict=True)]
                          for a,b in paired]
                jumps.append(dict(free=change, busy=[previous["gpu"],item["gpu"]],
                                  seconds=round(item["interval"],3),
                                  incomplete=bool(item["missing"] or previous["missing"]),
                                  countChanged=any(a[2]!=b[2] for a,b in paired),delta=deltas))
        previous = item
    return dict(n=len(samples), high=high,votes=dict(votes),peaks=dict(Counter(peaks)),
                engine=next((k for k,v in votes.items() if high>=6 and v*2>high),None),
                free=spread(s["free"] for s in samples),gpu=spread(s["gpu"] for s in samples),
                mhz=spread(s["mhz"] for s in samples),mw=spread(s["mw"] for s in samples),
                skewMs=spread(1000*s["skew"] for s in samples),
                missing=sum(bool(s["missing"]) for s in samples),jumps=jumps,
                typical=[[round(median(s["memory"][i][k]/2**20 for s in samples),3)
                          for k in (0,1)] for i in range(5)])


def observations(packets):
    """Never concatenate endpoints across gaps. Emit one summary per query."""
    for key,trace in read(HERE/"trial18.json").items():
        for i,panel in enumerate(trace["panels"]):
            yield f"{key}/{i}", changes(panel)
    yield "target", changes(read(HERE/"target18.json")["panel"])
    for key,p in packets.items():
        for i,panel in enumerate(p["trace"]["panels"]):
            yield f"{key}/{i}",changes(panel,sealed=key=="vk37-1" and i==0)


def references(tables):
    """Recompute region bounds and consistency from the CPU proof tables."""
    import test_tile_oracle18 as oracle
    check(set(tables)=={str(w) for w,h in oracle.TIERS},"tiers")
    for w,h in oracle.TIERS:
        g = oracle.geometry(w,h)
        arms = tables[str(w)]
        check(set(arms)==set(oracle.MODES),"modes")
        for mode,r in arms.items():
            n = number(r["words"],g["words"],g["words"],True)
            d = number(r["different"],int(mode!="exact"),n if mode!="exact" else 0,True)
            for axis,size,step in (("x",w,h*3),("y",h,w*3)):
                edges = g[axis+"_seams"]
                ranges = oracle._regions([0]*size,edges,step)
                for actual,region in zip(r[axis],ranges,strict=True):
                    check(actual[:3]==region[:3] and len(actual)==4,"region")
                    count = region[2]
                    number(actual[3],max(0,d+count-n),min(count,d),True)
                if mode=="reset-"+axis:
                    check(all(a[-1]+b[-1]>0 for a,b in
                              zip(r[axis][3::2],r[axis][4::2],strict=True)),"seam")
    return tables


def main():
    import test_admit18
    import allocation_model
    print("history",test_admit18.history())
    print("cost",overhead(read(HERE/"cost18.json")))
    for key,t in read(HERE/"trial18.json").items():
        check(t["label"]==key,"trial")
        print(key,trial(t))
    print("target",target(read(HERE/"target18.json")))
    print("payload MiB",allocation_model.scenarios())
    packets = read(HERE/"dir18.json")
    for key,report in campaign(packets,references(read(HERE/"refs18.json"))).items():
        print(key,report)
    for key,summary in observations(packets):
        print(key,summary)


if __name__=="__main__":
    main()
