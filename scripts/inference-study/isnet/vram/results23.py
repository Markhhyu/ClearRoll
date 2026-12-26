"""DIR-23. Offline replay of anonymous, separate acquisitions. Never a launch gate."""
from collections import Counter
from statistics import mean, median
import browser22
import rates21
import results22 as prior
import test_oracle19 as nodes
import test_oracle22 as qa
from ladder import HERE, check, read
from test_dir09_oracle import number


def span(xs):
    values = list(xs)
    return [round(float(f(values)), 5) for f in (min, median, max)] if values else None


def utilization(panel):
    """The two reads are distinct. PDH winners cannot reconstruct a device union."""
    samples = rates21.diagnostics(panel)
    counts = Counter()
    complete = []
    for s, side in zip(samples, panel["side"], strict=True):
        source, gpu = s["source"][1], s["gpu"]
        ranked, bad = nodes._engines(s["engines"])
        if bad or side["invalidNodes"]:
            counts["invalid"] += 1
        elif s["missing"] or not ranked:
            counts["missing"] += 1
        elif not .5 <= s["interval"] <= 2:
            counts["offWindow"] += 1
        elif (source < 15) != (gpu < 15):
            counts["discordant"] += 1
        elif gpu < 15:
            counts["low"] += 1
        elif s["mhz"] > 300:
            counts["other"] += 1
        else:
            counts["lowClockBusy"] += 1
            rate, _, ticks, *_ = ranked[0]
            complete.append((gpu, rate, ticks, s["mhz"], s["mw"]/1000))
    return dict(n=len(samples), oldBusy=sum(s["source"][1]>=15 for s in samples),
                secondBusy=sum(s["gpu"]>=15 for s in samples), strata=dict(counts),
                whole=span(s["gpu"] for s in samples),
                interval=span(s["interval"] for s in samples),
                skewMs=span(s["skew"]*1000 for s in samples),
                wallMs=span(s["wallMs"] for s in samples),
                lowClockBusy={k:span(row[i] for row in complete)
                              for i,k in enumerate(("whole","node","ticks","MHz","W"))})


def passive(packet):
    """One ABBABAAB. End times include the optional diagnostic read."""
    check(packet["complete"] is True and packet["hosts"]==0, "observer only")
    previous = close = 0
    summaries, gaps = [], []
    for arm, block in zip("ABBABAAB",packet["blocks"],strict=True):
        rows = block["points"]
        check(block["arm"]==arm and len(rows)==3, "switch order")
        if arm=="B":
            panel = block["panel"]
            samples = rates21.diagnostics(panel)
            browser22.review(panel)
            check(len(samples)==3 and median(s["wallMs"] for s in samples)<100, "cost")
            check([s["source"] for s in samples]==[row["source"] for row in rows], "pairing")
        else:
            check(block["panel"] is None, "baseline")
        opened = number(block["open"],0,2*10**9,True)
        switch = previous+close+opened
        close = number(block["close"],0,2*10**9,True)
        lower,upper = -10**16,10**16
        for i,row in enumerate(rows):
            free, gpu, temp, ac, disk, clear, cpu = row["source"]
            number(free,1536,8192,True)
            number(gpu,0,100,True)
            number(temp,1,84,True)
            number(cpu,0,100)
            check(ac is disk is clear is row["owned"] is True, "safety")
            number(row["begin"],switch if i==0 else previous,row["end"],True)
            end = number(row["end"],previous+(10**9 if previous else 1),previous+2*10**9,True)
            if previous:
                gaps.append((end-previous)/1e6)
            previous = end
            system, thread, total, combined = row["cost"]
            number(system,0,total)
            number(combined,0,2032)
            number(thread,0,combined)
            number(total,0,(end-row["begin"])/1e6)
            if arm=="B":
                s = samples[i]
                check(s["stage"]=="quiet" and 0<s["wallMs"]<250 and
                      system+s["wallMs"]<=total+.001, "probe nesting")
                stamp = round(s["stamp"]*1e9)
                lower = max(lower,row["begin"]+round(system*1e6)-stamp-1000)
                upper = min(upper,end-stamp-round(s["skew"]*1e9)+1000)
                check(lower<=upper,"paired stamps")
        tail = rows[1:]
        summaries.append(dict(gpu=mean(r["source"][1] for r in tail),
                              cpu=mean(r["source"][-1] for r in tail),
                              systemMs=mean(r["cost"][0] for r in tail),
                              totalMs=mean(r["cost"][2] for r in tail)))
    delta = {k:[round(summaries[b][k]-summaries[a][k],4)
                for a,b in ((0,1),(3,2),(5,4),(6,7))] for k in summaries[0]}
    return dict(delta=delta, first=[b["points"][0]["source"][1] for b in packet["blocks"]],
                gapsMs=span(gaps), panels=[utilization(b["panel"]) for b in packet["blocks"] if b["panel"]],
                switchMs=span((b["open"]+b["close"])/1e6 for b in packet["blocks"] if b["panel"]))


def observer(packets):
    check(len(packets)==2 and packets[0]["blocks"]!=packets[1]["blocks"], "independent runs")
    last = 0
    reports = []
    for packet in packets:
        request,start,end,status = packet["receipt"]
        for n in (request,start,end,status):
            number(n,0,10**16,True)
        check(last<=request<=start<end and status==0, "released")
        check(packet["blocks"][-1]["points"][-1]["end"]+packet["blocks"][-1]["close"]<end-start, "coverage")
        last = end
        reports.append(passive(packet))
    diff = [x for r in reports for x in r["delta"]["gpu"]]
    return reports, min(diff)>5 or max(diff)<-5


def lifecycle(db, reports, size):
    keys = [k for k in db if k.startswith(size) and reports[k]["accepted"]]
    check([k.split("-")[0] for k in keys]==[size+c for c in "abcd"[:len(keys)]], "order")
    groups = prior.series(db,reports,size)
    packets = [prior.pairs(db[k]) for k in keys]
    changes = []
    for packet in packets:
        rows = packet["ordered"]
        for a,b in ((0,1),(3,2)):
            changes.append({k:rows[b][k]-rows[a][k] for k in rows[a]})
    medians = {k:median(x[k] for x in changes) for k in changes[0]} if len(groups)==4 else None
    return dict(batches=packets, medians=medians, summary=qa.paired(groups) if len(groups)==4 else None)


def groups(db):
    reports = prior.replay(db)
    completed, identities = set(), set()
    tiles = {}
    for key,p in db.items():
        stage = key.split("-")[0]
        check(stage not in completed, "no repeat after success")
        if stage in prior.previous.STAGES:
            index = prior.previous.STAGES.index(stage)
            check(set(prior.previous.STAGES[:index])<=completed, "previous tile group")
        if not reports[key]["accepted"]:
            continue
        completed.add(stage)
        if stage in prior.previous.STAGES:
            tiles[stage] = p["data"]["entries"]
        elif stage in prior.LIFE:
            for entry in p["data"]["entries"]:
                identity = tuple(x["maskMs"] for x in entry["rounds"])
                check(identity not in identities, "reused process")
                identities.add(identity)
    return reports, prior.compare_tiles(tiles) if len(tiles)==3 else None


def check_probe(entry, arm):
    """Reconcile the auxiliary record with the original, independently checked arm."""
    import test_tile_oracle21
    import vulkan19
    from diag23 import device_replay as device
    check(entry["arm"]==arm and entry["stratum"]=="I", "idle precursor only")
    check(entry["closedAt"]<6<=entry["readyWait"]<=6.1, "probe closure")
    points = entry["pre"]
    check(entry["closedAt"]>=points[-1]["end"], "observation span")
    for p,t in zip(points,(.55,2.05,3.55),strict=True):
        check(t<=p["begin"]<=t+.1 and p["begin"]<p["end"]<=t+1, "observation")
        free,gpu,temp,ac,disk,clear,cpu = p["source"]
        number(free,1536,8192,True)
        number(gpu,0,14,True)
        number(temp,1,84,True)
        check(ac is disk is clear is True and number(cpu,0,100)<30, "healthy idle")
    check(all(1<=b["end"]-a["end"]<=2 for a,b in zip(points,points[1:])), "spacing")
    panel = entry["panel"]
    if arm=="A":
        check(panel is None, "baseline")
    else:
        samples = rates21.diagnostics(panel)
        check(median(s["wallMs"] for s in samples)<100, "probe cost")
        browser22.review(panel)
        lower,upper = -10.,10.
        for p,s,side in zip(points,samples,panel["side"],strict=True):
            # Each collection must fit the end of its own synchronous read.
            lower = max(lower,p["end"]-s["wallMs"]/1000-s["stamp"]-.001)
            upper = min(upper,p["end"]-s["stamp"]-s["skew"]+.001)
            check(lower<=upper, "diagnostic clock origin")
            ranked,bad = nodes._engines(s["engines"])
            check(s["stage"]=="quiet" and p["source"]==s["source"] and s["gpu"]<15
                  and .5<=s["interval"]<=2 and ranked and not bad and not s["missing"]
                  and not side["invalidNodes"], "same valid window")
    actual = entry["actual"]
    row,stats = actual["row"],actual["stats"]
    check(actual["proof"]==read(HERE/"refs18.json")["512"]["exact"], "FP32")
    vulkan19.validate(row,stats,512,512,"exact",False)
    test_tile_oracle21.stats(stats,512,512,"exact",row["wallMs"],row["sample"]["elapsedSec"])
    record = entry["diagnostic"]
    check("tag" not in record, "no identifiers")
    values = device.validate_run_record(record,arm=="C")
    parts = stats["dir21_breakdown"]
    check(values["launch_ms"]==parts["submit_to_wait_ms"] and
          parts["pure_wait_ms"]==record["fences"]["fg_wait_ms"] and
          values["foreground_peak_bytes"]==parts["device_peak_bytes"], "same workload")
    return dict(ms=values["launch_ms"],gpu=values["gpu_time_ms"],
                wordsPerMs=values["words_per_ms"],wait=parts["pure_wait_ms"],
                overlap=record["timestamps"]["overlap"]["command_window_overlap_ns"],
                wall=row["wallMs"],process=1000*row["sample"]["elapsedSec"],
                first=row["first"]>250,gap=row["sample"]["gapMs"]>250)


def probes(data):
    """Report only the frozen sample and independent sensitivity counterexamples."""
    from fractions import Fraction
    import json
    from diag23 import device_replay as device
    keys = ["sample","sensitivity1","sensitivity2"]
    check(list(data)==keys[:len(data)] and data, "diagnostic order")
    previous = 0
    seen, reports = set(), {}
    for label,p in data.items():
        start,acquired,end,code = p["receipt"]
        for t in (start,acquired,end,code):
            number(t,0,10**16,True)
        check(previous<=start<=acquired<end and code==0 and
              end-start<=2400*10**9 and 0<p["elapsed"]<min(900,(end-acquired)/1e9), "gate")
        previous = end
        seq = list("ABBABAAB") if label=="sample" else [
            arm for order in device.SENSITIVITY_ORDERS for arm in (*order,"return")]
        rows = []
        for e,arm in zip(p["entries"],seq,strict=True):
            row = check_probe(e,arm)
            identity = json.dumps(e["diagnostic"],sort_keys=True,allow_nan=False)
            check(identity not in seen, "reused arm")
            seen.add(identity)
            rows.append(row)
        check(sum(r["process"] for r in rows)<1000*p["elapsed"], "group time")
        if label=="sample":
            pairs = ((0,1),(3,2),(5,4),(6,7))
            ms = [Fraction(str(r["ms"])) for r in rows]
            diff = [ms[b]-ms[a] for a,b in pairs]
            pct = [100*(ms[b]-ms[a])/ms[a] for a,b in pairs]
            peak = abs(max(ms[b] for a,b in pairs)-max(ms[a] for a,b in pairs))
            warning = [[sum(rows[p[i]][k] for p in pairs) for k in ("first","gap")] for i in (0,1)]
            legacy = max(map(abs,diff))<=5 and peak<=25 and warning[0]==warning[1]
            reports[label] = dict(deltaMs=list(map(float,diff)),pct=list(map(float,pct)),
                                  peak=float(peak),warning=warning,legacy=legacy,
                                  screen=legacy and max(map(abs,pct))<5)
        else:
            blocks = [{e["arm"]:e["diagnostic"] for e in p["entries"][i:i+3]}
                      for i in range(0,18,3)]
            result = device.recompute_sensitivity(blocks)
            reports[label] = {k:result[k] for k in ("changesPct","recoveryChangesPct","verdict")}
        reports[label]["rows"] = rows
    return reports


def main():
    history = read(HERE/"controlStops22.json")
    prior.stopped_controls(history)
    for item in history:
        print("historical quiet",utilization(item["record"]["panels"][0]))
    controls = read(HERE/"full23.json")
    print("fresh controls",prior.controls(controls))
    for record in controls["records"]:
        print("new panel",utilization(record["panels"][0]))
    checks,flag = observer(read(HERE/"passive23.json"))
    for result in checks:
        panels = result.pop("panels")
        print("observer",result,"missing",[p["strata"].get("missing",0) for p in panels])
    print("observer difference screen",flag)
    print("prerequisites",prior.history(),prior.prior_tiles())
    db = read(HERE/"dir23.json")
    reports,tiles = groups(db)
    for key,r in reports.items():
        print(key,r["kind"],r["accepted"],round((db[key]["receipt"][2]-db[key]["receipt"][1])/1e9,3))
    for size in prior.SIZES:
        data = lifecycle(db,reports,size)
        for batch in data["batches"]:
            print(size,"R-A",batch["delta"],batch["worst"])
        check(len(data["batches"])==4, "four batches")
        print(size,"medians",data["medians"])
        print(size,"complete groups",len(data["batches"]),data["summary"])
    check(tiles is not None, "three complete groups")
    print("512 exact",tiles)
    experiment = probes(read(HERE/"probe23.json"))
    check(len(experiment)==3, "fresh confirmation")
    for label,group in experiment.items():
        print(label,group)
    screen = prior.target(read(HERE/"target23.json"),db)
    check(screen["state"]=="unadmitted" and screen["required"]>=5630, "sealed target")
    print("target",screen)

if __name__=="__main__":
    main()
