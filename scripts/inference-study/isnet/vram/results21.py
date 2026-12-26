"""Anonymous DIR-21 replay. No device, application or launcher access."""
from statistics import median
from unittest.mock import patch

from ladder import HERE, read, check
from test_dir09_oracle import number
import results18
import results19
import results20
import rates21
import test_oracle21 as qa


def timing(trace):
    rows = trace["scan"]["quiet"]
    samples = trace["panels"][0]["samples"][:len(rows)]
    periods = qa.timeline(rows,samples,trace["clocks"])
    return {k:[round(fn(p[k] for p in periods[i:])/1e6,4) for fn in (median,max)]
            for k,i in (("gap",1),("sleep",1),("late",1),("lock",0),("system",0),
                        ("thread",0),("diagnostic",0),("other",0)) if len(periods)>i}


def controls(data):
    pair,records = data["receipts"],data["records"]
    qa.controls.pair(pair)
    checks = results19.full(records)
    for receipt,record in zip(pair,records,strict=True):
        check(receipt["label"]==record["label"],"identity")
        _,start,end,_ = receipt["receipt"]
        check(list(record["scan"])==["quiet","dense","handoff"] and
              receipt["hosts"]==record["hosts"]==0,"complete scan")
        lower = (record["checks"]["regular"][-1][0]-.5)*1e6
        check(sum(x[-1][0] for x in record["scan"].values())+lower<end-start,"duration")
    return [dict(c,timing=timing(r)) for c,r in zip(checks,records,strict=True)]


STAGES = ("vk512","stream512","batch512")


def stopped_stream(p,scan_ns):
    """Check every item for exclusion. Never return arm measurements."""
    from ladder import prechecks
    import test_tile_oracle21 as tile
    import vulkan19
    d = p["data"]
    logs = p["checks"]
    check(d["state"]=="stopped" and d["reason"]=="jitter" and d["done"]==0
          and d["hosts"]==len(p.get("excluded",[]))==1 and len(logs)==2,"excluded process")
    check([k[0] for k in p["site"]][-4:]==["run_one","admit","admit","require"],"admit site")
    prechecks(d["checks"],4096)
    number(d["low"],4096,d["checks"][-1][1],True)
    e = p["excluded"][0]
    row,stats = e["row"],e["stats"]
    check(row["checks"]==logs[0]["regular"] and
          e["proof"]==read(HERE/"refs18.json")["512"]["exact"],"excluded identity")
    vulkan19.validate(row,stats,512,512,"exact",True)
    tile.stats(stats,512,512,"exact",row["wallMs"],row["sample"]["elapsedSec"])
    qa.coverage(row["first"],row["sample"]["gapMs"])
    minimum = sum(log["regular"][-1][0]-.5 for log in logs)
    minimum += 1000*row["sample"]["elapsedSec"]-.5
    check(scan_ns+minimum*1e6<=p["receipt"][2]-p["receipt"][1],"stopped duration")


def evaluate(p,stage,high,low):
    import hello21
    import screen12
    d,trace = p["data"],p["trace"]
    _,start,end,code = p["receipt"]
    check(d["raw"] is False and d["clean"] is True and d["floor"]==low,"scope")
    check(p["binding"]==dict(physical=True,logical=True,stable=True,thermal="ceil")
          and all(p["binding"][k] is True for k in ("physical","logical","stable")),"binding")
    check(trace["label"]==d["batch"],"trace label")
    scan = trace["scan"]
    total = sum(rows[-1][0] for rows in scan.values())
    check(total<=end-start,"duration")
    check(list(scan)==["quiet","dense","handoff"][:len(scan)] and
          all(row[1]>=1536 for rows in scan.values() for row in rows),"safe prefix")
    if set(scan)=={"quiet"} and trace.get("clocks") and not trace.get("verdict"):
        # A failed measurement can be diagnosed, never passed. Separate
        # complete requalification evidence is required before a new request.
        check(code==1 and d["state"]=="stopped" and d["reason"]=="other"
              and d["hosts"]==d["done"]==0 and p["checks"]==[]
              and d["checks"]==[] and d["low"] is None and len(trace["panels"])==1
              and not {"fault","excluded","registered","lead","handoff"}.intersection(p)
              and not {"entries","match","dense","points"}.intersection(d)
              and not any(trace.get(k) for k in ("startup","timings","hellos")),"meter stop")
        check([f[0] for f in p["site"]][-5:]==
              ["inspect18","screen","window","number","check"],"meter site")
        samples = rates21.diagnostics(trace["panels"][0])
        parts = qa.timeline(scan["quiet"],samples,trace["clocks"])
        if len(parts)>1:
            check(qa.quiet(scan["quiet"][:-1],high)=="pending","prefix")
        check(parts[-1]["gapFault"],"terminal gap")
        return dict(kind="meter",accepted=0,gap=parts[-1])
    state = results18.scan(trace,high)
    if "dense" in scan:
        check(scan["dense"]==p["lead"]["rows"]==d["dense"] and
              p["lead"]["state"]==screen12.quiet_cont1.dense(scan["dense"]),"dense")
    if "handoff" in scan:
        rows = scan["handoff"]
        verdict,n = screen12.transition(rows,high)
        check(p["handoff"]["state"]==verdict,"handoff")
        check(rows==p["handoff"]["rows"] and
              d["points"]==[[t//10**6,*r] for t,*r in rows[:n]],"transition")
    if code:
        check(d["state"]!="passed" and d["done"]==0 and
              "entries" not in d and "match" not in d,"exclude")
        if state in ("transition","unadmitted"):
            check(not d["hosts"] and p["checks"]==[] and len(trace["panels"])==1
                  and not p.get("excluded"),"prelaunch")
            check(not any(trace.get(k) for k in ("startup","hellos","timings")) and
                  not {"fault","registered","excluded"}.intersection(p),"prelaunch evidence")
            check(("handoff" in p)==("handoff" in scan) and
                  ("lead" in p)==("dense" in scan),"screen labels")
            if state=="transition":
                result = results19.stopped(p,state)
                site = state
            else:
                check(d["state"]==state and not {"reason","checks","low"}.intersection(d)
                      and "site" not in p,"resource")
                result = dict(accepted=0,stop=state)
                site = {"handoff":"triplet"}.get(trace["stage"],trace["stage"])
            return dict(result,kind="resource",site=site)
        if stage=="stream512" and d.get("reason")=="jitter":
            check(state=="eligible","preflight")
            stopped_stream(p,total)
        return dict(results19.stopped(p,state),kind="hard")
    check(not {"fault","site","excluded"}.intersection(p) and "reason" not in d,"fault")
    check(state=="eligible" and d["state"]=="passed" and d["done"]==d["hosts"]
          and len(trace["panels"])==len(p["checks"])+1==d["hosts"]+1,"complete")
    check(total+number(d["elapsed"],.001,900)*1e9<=end-start,"run clock")
    for panel,log in zip(trace["panels"][1:],p["checks"],strict=True):
        results18.locked(panel,log,low)
    if stage in STAGES:
        import test_tile_oracle21 as tile
        if stage=="batch512":
            refs = results20.references(read(HERE/"refs20.json"))
            r = results20.tile(p,stage,refs)
        else:
            refs = read(HERE/"refs18.json")
            r = results19.tile(p,stage,refs)
        r["comparison"] = tile.batch(stage,d["entries"],refs["512"])
    else:
        for row,times,clock,t in zip(d["entries"],trace["hellos"],trace["startup"],
                                     trace["timings"],strict=True):
            hello21.verify(times,clock["helloMs"],row["elapsedSec"]*1000,row,t["shutdownMs"])
        r = results20.lifecycle(p,stage,low)
    return dict(r,kind="passed")


def replay(db):
    with patch.object(results18,"diagnose",rates21.diagnostics):
        return campaign(db)


def campaign(db):
    reports,groups = {},{}
    floor = None
    passed = set()
    last = 0
    for label,p in db.items():
        stage,attempt = label.split("-")
        group = groups.setdefault(stage,[])
        check(stage in STAGES+("ar12","ar24") and attempt==str(len(group)+1)
              and p["data"]["batch"]==label,"stage")
        if stage in STAGES:
            check(set(STAGES[:STAGES.index(stage)])<=passed,"comparison order")
            high,low = 4608,4096
        else:
            check(stage=="ar12" or floor is not None,"prior 12 MP")
            high = low = 4507 if stage=="ar12" else floor
        check(p["receipt"][0]>=last,"overlap")
        last = p["receipt"][2]
        r = evaluate(p,stage,high,low)
        d = p["data"]
        # Conditional replay. Independent human review and release attestations
        # remain separate from machine-checkable receipt and workload facts.
        meta = dict(stage=stage,kind=r["kind"],receipt=p["receipt"],hosts=d["hosts"],
                    done=d["done"],released=True,clean=d["clean"],protected=True,
                    reviewed=True,fresh=True,complete=True)
        if "site" in r:
            meta["site"] = r["site"]
        if group and group[-1]["kind"]=="meter":
            proof = p.get("requalification")
            check(proof is not None,"requalification")
            controls(proof)
            group[-1]["recovery"] = {k:proof[k] for k in ("diagnosed","reviewNs","receipts")}
        else:
            check("requalification" not in p,"unexpected requalification")
        group.append(meta)
        result = qa.attempts(group)
        check(result["accepted"]==r["accepted"],"admitted")
        if result["promote"]:
            passed.add(stage)
            if stage=="ar12":
                floor = r["floorNext"]
        reports[label] = dict(r,timing=timing(p["trace"]),gate=(last-p["receipt"][1])/1e9,
                              counters=[rates21.report(x) for x in p["trace"]["panels"]])
    return reports


def budget(db):
    import phase
    verified = replay({k:p for k,p in db.items() if k.startswith(("ar12-","ar24-"))})
    prior,prior_high = results19.budget(read(HERE/"dir19.json"))
    demand = max([prior]+[max(r["peak"],r["preflightFree"]-r["free"])
                         for k,p in db.items() if k.startswith("ar24-") and verified[k]["accepted"]==4
                         for r in p["data"].get("entries",[])])
    return demand,max(prior_high,qa.high_floor(demand),phase.target_floor(2715,demand))


def target(record,db):
    import target_screen
    demand,high = budget(db)
    check(record["d24"]==demand and record["required"]==high and
          record["hosts"]==record["done"]==0,"target high water")
    for k in ("hosts","done"):
        number(record[k],0,0,True)
    rows = record["points"]
    check(all(r[1]>=1536 for r in rows),"target reserve")
    panel = rates21.diagnostics(record["panel"])
    check([s["source"] for s in panel]==[r[1:-1] for r in rows] and
          all(s["stage"]=="target" for s in panel),"target alignment")
    qa.admission.events(rows)
    out = target_screen.evaluate(rows,high)
    check(out["state"]==record["state"]!="pending","target decision")
    number(record["gateMs"],out["elapsedMs"],10**7)
    return out


def performance(entries):
    """Descriptive paired changes. A pass cannot establish equivalence."""
    from paired20 import distribution
    check([r["arm"] for r in entries]==list("ARRA"),"order")
    costs = {k:distribution([fn(r) for r in entries],"ARRA")
             for k,fn in {
                 "secondMask":lambda r:r["rounds"][1]["maskMs"],
                 "unloads":lambda r:sum(item[1] for item in r["unload"]),
                 "preview":lambda r:r["viewMs"],
                 "export":lambda r:r["exportMs"][0],
                 "total":lambda r:r["elapsedSec"]*1000,
             }.items()}
    ratio = max(r["exportMs"][0] for r in entries[1:3])/max(
        r["exportMs"][0] for r in entries[::3])
    return dict(worstExportRatio=ratio,exportScreen=ratio<=1.05,
                changes=costs,conclusive=False)


def main():
    print("controls",controls(read(HERE/"full21.json")))
    db = read(HERE/"dir21.json")
    reports = replay(db)
    for key,r in reports.items():
        print(key,r)
        if r["accepted"] and key.startswith("ar"):
            print(key,"descriptive",performance(db[key]["data"]["entries"]))
    screen = read(HERE/"target21.json")
    verdict = target(screen,db)
    print("target",verdict)


if __name__=="__main__":
    main()
