"""Replay anonymous DIR-17 gate receipts, controls and timing intervals."""
from statistics import median
import math

from ladder import HERE, check, prechecks, read
import results12
import results13
import results15
import results16
import target_screen
import test_oracle15 as contract
import test_oracle17 as qa
from test_dir09_oracle import number


def target(data, history):
    prior = [e["entry"]["sample"]["row"] for k in ("aa24-1", "aa24-3")
             for e in history[k]["data"]["entries"]]
    demand = max(max(r["peak"], r["preflightFree"]-r["free"]) for r in prior)
    high = qa.high_floor(demand)
    check(data["d24"] == demand and data["high"] == high, "old floor")
    rows = data["points"]
    report = target_screen.evaluate(rows, high)
    check(report["state"] == data["state"] != "pending", "preflight")
    check(all(all(x[4:7]) and x[8] and 0 < x[3] < 85 for x in rows), "safety")
    first = next((i for i, x in enumerate(rows[:-1]) if x[2] >= 15 and x[1] >= 4507), None)
    check(qa.screen(rows, high) == dict(state=report["state"], longest=report["longest"],
                                       trigger=first), "target oracle")
    trigger = data["burst"]
    check((first is None) == (trigger is None), "missed trigger")
    if trigger is not None:
        check(trigger["index"] == first, "late trigger")
        report["burst"] = burst(trigger, 3)
        check(qa.burst(trigger) == dict(high=report["burst"]["high"], winner=None), "burst oracle")
    return dict(report, highPoints=sum(p[2] >= 15 for p in rows),
                gpu=results16.spread(p[2] for p in rows))


def burst(record, count):
    import sampler16
    import load16
    from collections import Counter
    rows = record["rows"]
    elapsed = number(record["elapsed"], .001, count+1.7)
    check(len(rows) == count and elapsed < count+1.7, "timer")
    votes = Counter()
    high = 0
    for row in rows:
        check(set(row) == set("gpu free temp panel mhz mw wall cpu".split()), "anonymous")
        number(row["free"], 4507, 8192, True)
        number(row["temp"], 1, 84, True)
        number(row["cpu"], 0, number(row["wall"], .00001, 2000)+32)
        p = row["panel"]
        check(set(p) == set("kind busy delta largest unique group unmatched byType interval skew".split())
              and p["kind"] in load16.TYPES and p["group"] in load16.GROUPS, "anonymous panel")
        sampler16.validate_read(p, row["mhz"], row["mw"])
        number(p["unmatched"], 0, 2**32-1, True)
        number(p["largest"], 0, p["busy"])
        levels = [number(x, 0, 100) for x in p["byType"]]
        check(type(p["unique"]) is bool and len(levels) == len(load16.TYPES)
              and max(levels) == p["busy"] == levels[load16.TYPES.index(p["kind"])], "nodes")
        if number(row["gpu"], 0, 100, True) >= 15:
            high += 1
            if (p["unique"] and not p["unmatched"] and min(p["busy"], p["delta"]) >= 15
                    and abs(p["busy"]-p["delta"]) <= 2 and p["skew"] <= .1):
                votes[p["kind"]] += 1
    check(sum(x["panel"]["interval"] for x in rows) <= elapsed+.000001, "interval")
    winner = next((k for k,n in votes.items() if high >= 6 and 2*n > high), None)
    return dict(high=high, winner=winner, votes=dict(votes),
                wall=results16.spread(x["wall"] for x in rows),
                thread=results16.spread(x["cpu"] for x in rows))


def clocks(group):
    values = []
    for rec in group["entries"]:
        sample = rec["entry"]["sample"]
        r = sample["row"]
        rpc = r["rpcMs"]
        values.append((*sample["aiMs"][:2], rpc["render_view"], rpc["export_frame"],
                       round(1000*r["elapsedSec"], 6), r["gapMs"]))
    return values


def breakdown(group):
    """Attribute the two middle ranked exports exactly, plus all component medians."""
    rows = []
    for rec in group["entries"]:
        r = rec["entry"]["sample"]["row"]
        export = r["rpcMs"]["export_frame"]
        residual = number(export-r["printMs"]-r["encodeMs"], -.1, export)
        rows.append((export, r["printMs"], r["encodeMs"], residual))
    indices = sorted(range(8), key=lambda i: rows[i][0])
    left, right = indices[3:5]
    middle = [(x+y)/2 for x,y in zip(rows[left], rows[right], strict=True)]
    check(abs(sum(middle[1:])-middle[0]) < 1e-6, "decomposition")
    return dict(order=[i+1 for i in indices], middle=middle, rows=rows,
                components=[results16.spread(col) for col in zip(*rows, strict=True)])


def aa(packet, seen):
    result = results16.aa(packet, seen)
    group = packet["data"]
    values = clocks(group)
    return dict(accepted=8, env=result["env"], phases=qa.calibration(values),
                clocks=values, exports=breakdown(group))


PROOF_FIELDS = set("distinctInputs continuous defaultTimeout pressureClear preview tiff16 "
                   "orientation icc isnet syncVulkan noCache noFallback".split())


def life(packet):
    result = results16.life(packet)
    summaries = []
    for r in packet["data"]["entries"]:
        arm = r["arm"]
        number(r["shared"], 0, 2048)
        # The local driver sets match only after comparing the full signatures
        # and requiring all six clean exits. No image identifiers are retained.
        summary = {k:r[k] for k in ("peak","shared","working","free","preflightFree",
                                     "heap","gapMs","elapsedSec")}
        summary.update(role=arm, keep=arm!="A", loaded=r["states"],
                       when="before" if arm=="R" else "after",
                       unloads=[x[0] for x in r["unload"]], freshDml=r["directmlInferences"],
                       stagesMs=r["stages"], maskMs=[x["maskMs"] for x in r["rounds"]],
                       otherMs=dict(preview=r["viewMs"], export=r["exportMs"][0],
                                    unload=r["unload"][0][1], cleanup=r["unload"][1][1]))
        proof = r["verified"]
        check(set(proof)==PROOF_FIELDS and all(v is True for v in proof.values())
              and r["timeoutSec"] == 90, "capture")
        summary.update(proof, sameDeploy=packet["binding"]["stable"], sameRecipe=packet["data"]["match"],
                       freshProcess=r["restarts"] == 0, sameOutputs=packet["data"]["match"],
                       noIdleEviction="idle" not in r, residencyWindows=len(r["windows"]) == 14,
                       drained=r["exitCode"] == 0, clean=packet["data"]["clean"],
                       sameMasks=packet["data"]["match"])
        summaries.append(summary)
    result["totals"] = qa.life(summaries)
    return result


def controls(packet):
    group = packet["data"]
    rows = group["entries"]
    check(group["hosts"] == group["done"] == len(rows) == 2 and group["match"] is True, "IQ")
    decisions = qa.controls(rows)
    cost = 0
    for r in rows:
        prechecks(r["checks"], 4507)
        levels = [p[1] for p in r["checks"]]+[r["preflightFree"]]
        check(max(levels)-min(levels) <= 256 and levels[-1] <= levels[-2], "admission")
        check(r["raw"] is False and r["acPower"] is True and r["timeoutSec"] == 90, "stock")
        check(number(r["extCpuBusyPct"],0,40)<40, "cpu")
        number(r["first"], .001, 1000)
        number(r["adapters"], 1, 1, True)
        ticks, calls = r["coverage"]
        number(ticks, number(r["samples"],30,4000,True), 4000, True)
        number(calls, ticks+2, 2*ticks+1, True)
        for n,span in r["windows"]:
            number(n, 5, ticks, True)
            number(span, 550, min(1000,(n-1)*(r["gapMs"]+.0005)))
        check(len(r["segments"]) == 4 and sum(n for n,_ in r["windows"]) <= r["samples"], "coverage")
        for shared,free in r["segments"]:
            number(shared, 0, r["shared"]+.005)
            number(free, r["free"], 8192, True)
        for key in ("render","export"):
            number(r[key], .001, number(r[key+"Peak"],.001,r["peak"]))
        for trial in r["rounds"]:
            number(trial["live"], .001, number(trial["peak"],.001,r["peak"]))
            for k in ("open", "closed"):
                number(trial[k], .001, r["peak"])
        for k in ("before", "released"):
            number(r[k], .001, r["peak"])
        export,render,encode = r["exportMs"]
        number(render,.001,export)
        number(encode,.001,export-render+.1)
        check(r["free"] <= min(r["restored"],r["decision"][1]), "headroom")
        flags = r["verified"]
        check(set(flags) == PROOF_FIELDS and
              all(x is True for x in flags.values()), "verification")
        cost += r["checks"][-1][0]/1000 + r["elapsedSec"]
    check(cost-.002 <= group["elapsed"] < 900, "elapsed")
    results13.monitors(dict(packet,data=dict(group,entries=[dict(entry=dict(sample=dict(row=r)))
                                                           for r in rows])),False)
    first = rows[0]
    idle = qa.idle(dict(first["verified"], clean=group["clean"],drained=first["exitCode"] == 0,
                        timeoutSec=first["timeoutSec"],idleRpcs=first["idleRpcs"],
                        events=first["eventCount"],released=first["eventCount"],
                        freshDml=first["directmlInferences"],unloadedBeforePreview=first["unload"][0][0],
                        loaded=first["states"][:5],sinceFirstMaskStartSec=first["idle"][0],
                        sinceFirstMaskEndSec=first["idle"][1],elapsedSec=first["elapsedSec"],
                        systemPressureSeen=None))
    return dict(accepted=2,decisions=decisions,idle=idle,seconds=group["elapsed"],
                warnings=sum(r["gapMs"]>250 for r in rows))


def tier(packet, width, height):
    import component10
    from vulkan14 import metrics
    from iir17 import iir17_gpu as gpu
    group = packet["data"]
    check(group["state"]=="passed" and group["hosts"]==group["done"]==len(group["entries"])==8,"tier")
    caps = group["caps"]
    number(caps["max_storage_buffer_range"], 12*width*height, 2**32-1, True)
    check(caps["max_compute_shared_memory_size"]==group["limit"]>=32768,"shared")
    records = []
    rows = []
    for i,(item,role) in enumerate(zip(group["entries"],qa.ORDER,strict=True)):
        check(item["role"] == role and item["exact"] is True, "arm")
        arm = gpu.arm_definition(role,width,height)
        b = int(role[1:])
        geometry = qa.shape(width,height,role)
        check(item["edges"] == [3*width,3*width,3*height,3*height,3*width*geometry["tail"]]
              and item["seams"] == [[y,6*width,3*width,3*width] for y in range(b,height,b)],
              "edge coverage")
        check(item["boundaries"] == dict(words=geometry["output_count"],tail=geometry["tail"],
                                         seams=list(range(b,height,b))), "readback")
        mode = arm["mode"]
        storage = arm["storage"] if mode=="fused" else "stream"
        check(item["storage"] == storage, "storage")
        if mode == "fused":
            check([b,storage,*item["proof"]] in read(HERE/"compiled13.json"),"SPIR-V")
        else:
            check(item["proof"] is None, "stream")
        raw, row = item["stats"],item["row"]
        check(gpu.validate_arm_stats(arm,raw,caps)["ok"], "stats")
        check(all(row[k]==v for k,v in metrics(raw).items()), "derived")
        component10.validate(row,mode,b)
        sample = row["sample"]
        qa.stats(raw,width,height,role,row["wallMs"],sample["elapsedSec"])
        check(all(row!=x["row"] for x in group["entries"][:i]), "duplicate")
        records.append(dict(width=width,height=height,arm=role,
                            order="forward" if i<4 else "reverse",stats=raw,**row))
        rows.append([role, raw["commands"], raw["barriers"], row["local"], row["total"],
                     sample["peak"], sample["shared"], sample["free"], row["submitMs"],
                     row["wallMs"], sample["elapsedSec"]])
    results15.monitors(packet,records)
    check(gpu.recompute_tier_summary(records)["ok"], "recomputation")
    return dict(accepted=8, words=24*width*height, rows=rows, seconds=group["elapsed"],
                free=min(r[7] for r in rows), warnings=sum(r["sample"]["gapMs"]>250 for r in records),
                first=max(r["first"] for r in records), gap=max(r["sample"]["gapMs"] for r in records),
                totals=[[sum(r[k] for r in order) for k in (1,2,8,9,10)] for order in (rows[:4],rows[4:])])


def stopped_life(packet, state):
    group = packet["data"]
    number(group["done"],0,0,True)
    number(group["hosts"],2,2,True)
    check(state == "eligible" and group["state"] == "stopped" and
          group["reason"] == "jitter" and group["hosts"] == 2 and group["done"] == 0 and
          "entries" not in group and "match" not in group and len(packet["checks"]) == 3 and
          len(packet["excluded"]) == 2, "sealed stop")
    check(set(packet)=={"data","receipt","lead","handoff","binding","checks","site","excluded"}
          and set(group)=={"batch","state","floor","done","hosts","raw","dense","points",
                           "reason","checks","low","clean"} and
          packet["site"]==[["<module>",41],["capture",144],["__enter__",203],
                           ["process",111],["admit",120],["require",31]], "site")
    rows = packet["excluded"]
    duration = 0
    for row,arm in zip(rows,"AB",strict=True):
        number(row["exitCode"], 0, 0, True)
        check(row["arm"] == arm and row["raw"] is False, "excluded")
        number(row["free"],1536,8192,True)
        number(row["gapMs"], .001, 1000)
        duration += number(row["elapsedSec"],.001,240)
    points = group["checks"]
    levels = [x[1] for x in points]
    check(levels == [5292,5001,5061,5015] and group["low"] == 5015 and
          max(levels)-min(levels) > 256, "locked jitter")
    records = rows + [dict(checks=points)]
    result = dict(group,entries=[dict(entry=dict(sample=dict(row=r))) for r in records],hosts=3)
    results13.monitors(dict(packet,data=result),False)
    seconds = duration+sum(r["checks"][-1][0]/1000 for r in records)
    return dict(accepted=0, stop="locked jitter", spread=max(levels)-min(levels)), seconds


def campaign(bundle):
    out = {}
    seen = set()
    last = 0
    tiers = 0
    for label,p in bundle.items():
        g = p["data"]
        key,serial = label.split("-")
        check(serial in (("1","2","3","4") if key=="aa24" else ("1","2")), "serial")
        if serial=="1":
            check(not any(k.split("-")[0]==key for k in out), "duplicate")
        check(g["batch"]==label and g["clean"] is True and g["raw"] is False, "identity")
        check(p["binding"] == dict(physical=True,logical=True,stable=True,thermal="ceil")
              and all(p["binding"][k] is True for k in ("physical","logical","stable")), "binding")
        request,start,end,code = p["receipt"]
        number(request,last,10**16,True)
        check(out or request==0, "origin")
        number(start,request,10**16,True)
        number(end,start+1,10**16,True)
        number(code,int(g["state"]!="passed"),int(g["state"]!="passed"),True)
        if serial in ("3","4"):
            source = [k for k,r in out.items() if k.startswith("aa24-") and r["accepted"]==8]
            check(len(source)==1 and source[0] in ("aa24-1","aa24-2") and
                  any((k.startswith("iq12-") and out[k]["accepted"]==2) or
                      (k.startswith("life12-") and out[k]["accepted"]==6)
                      for k in list(out)[list(out).index(source[0])+1:]), "independent")
        if serial in ("2","4"):
            previous = key+"-"+str(int(serial)-1)
            check(out[previous].get("resource") is True and
                  request-bundle[previous]["receipt"][2]>=60*10**9,"retry")
        vk = key.startswith("vk")
        if vk:
            dims = tuple(map(int,key[2:].split("x")))
            check(dims==qa.TIERS[tiers],"tier order")
        host = key in ("life12","iq12","aa24")
        check(vk or host,"scope")
        floor = 4507 if host else 4096
        number(g["floor"],floor,floor,True)
        minimum,state = results12.verify_screen(p,4507 if host else 4608)
        if code and label=="life12-1" and g["state"]=="stopped":
            record,duration = stopped_life(p,state)
            minimum += round((duration-.003)*10**9)
        elif code and label in ("iq12-1","vk1024x1024-1"):
            iq = label=="iq12-1"
            for key0 in ("done","hosts"):
                number(g[key0],0,0,True)
            check(set(p)=={"data","receipt","lead","handoff","binding","checks","site"}
                  and set(g)=={"batch","state","floor","done","hosts","raw","dense","points",
                               "reason","checks","low","clean"}
                  and state==g["reason"]=="transition" and g["state"]=="stopped"
                  and p["site"]==[["<module>",27 if iq else 47],["screen",146]] and g["low"] is None
                  and g["checks"]==p["checks"]==[], "stopped handoff")
            levels = [x[1] for x in g["points"]]
            expected = [5368,5370,5064] if iq else [4996,5091,4977,5222,5246]
            check(levels==expected[:3] and [x[1] for x in p["handoff"]["rows"]]==expected
                  and max(expected)-min(expected)>256,"handoff jitter")
            levels = expected
            record = dict(accepted=0,stop="handoff",spread=max(levels)-min(levels))
        elif code:
            record = results15.blocked(p,state)
        else:
            fields = {"data","receipt","checks","binding","lead","handoff"}
            if key=="aa24":
                fields.update(("notes","registered"))
            check(set(p)==fields and state=="eligible" and g["state"]=="passed", "admission")
            minimum += round(number(g["elapsed"], .001,900)*10**9)
            if key=="aa24":
                record = aa(p,seen)
                if serial in ("3","4"):
                    record["holdout"] = qa.holdout(out[source[0]]["clocks"],record["clocks"])
            elif key=="life12":
                record = life(p)
            elif key=="iq12":
                record = controls(p)
            else:
                record = tier(p,*dims)
                tiers += 1
        check(end-start>=minimum,"gate duration")
        out[label] = dict(record, gate=(end-start)/10**9)
        last = end
    return out


def budgets():
    from iir17 import iir17_budget as model
    report = {}
    for w,h in model.CANDIDATES:
        key = f"{w}x{h}"
        item = model.optimize_chunked_budget(w,h,arm="P167")
        if w*h > 4194304 or max(w,h) > 4096:
            check(item["ok"] is False,"unsafe tile admission")
            report[key] = None
            continue
        check(item["ok"] is True and item["offline_planning_only"] is True,"tile")
        tw,th = item["tile_width"],item["tile_height"]
        independent = qa.tile_bytes(w,h,tw,th,item["strip_rows"],64<<20)
        check((independent["count"], independent["carry"], independent["requested"]) ==
              (item["tile_count"],item["carry_state_bytes"],item["total_requested_bytes"]), "tile model")
        report[key] = dict(independent, full=item["full_frame_total_requested_bytes"],
                           width=tw,height=th,strip=item["strip_rows"])
    return report


def live(packet):
    rows = packet["points"]
    check(1 <= len(rows) <= 24 and 0 < packet["elapsed"] < 45, "duration")
    last = 0
    for i,(stamp, free, gpu, temp, ac, disk, clear, cpu, wall, thread) in enumerate(rows):
        number(stamp, last+(.5 if not i else .99), 31)
        number(free, 4507, 8192, True)
        number(gpu, 0, 100, True)
        number(temp, 1, 84, True)
        number(cpu, 0, 100)
        number(thread, 0, number(wall, 500, 2000)+32)
        check(ac is disk is clear is True and (gpu<15 or i==len(rows)-1), "trigger")
        last = stamp
    triggered = rows[-1][2] >= 15
    event = packet["burst"]
    check((event is not None) == triggered and (triggered or len(rows)==24), "coverage")
    check(packet["elapsed"] >= last+(event["elapsed"] if triggered else 0), "clock")
    return dict(count=len(rows), elapsed=packet["elapsed"], gpu=results16.spread(x[2] for x in rows),
                wall=results16.spread(x[-2] for x in rows), thread=results16.spread(x[-1] for x in rows),
                triggered=burst(event,12) if triggered else None)


SEALED = ("aa24-1","life12-1","iq12-1","vk1024x1024-1")


def replay(bundle):
    check(tuple(bundle)==SEALED, "sealed order")
    result = campaign(bundle)
    for label, expected in zip(SEALED,(8,0,0,0),strict=True):
        check(result[label]["accepted"]==expected, "sealed count")
    for label, delta in zip(SEALED[1:],(291,306,269),strict=True):
        check(result[label].get("spread")==delta and "resource" not in result[label],"sealed stop")
    bounds = result["aa24-1"]["phases"]
    limits = ((212.3,76.1),(5.7,3.2),(249.823,18.3147),(54.8989,43.8682),(620,98))
    for name,pair in zip(qa.PHASES,limits,strict=True):
        phase = bounds[name]
        check(phase["warned"]==(0,0) and not phase["within_fixed"]
              and tuple(round(n,4) for n in phase["limits"])==(*pair,0), "sealed calibration")
    return result


if __name__ == "__main__":
    history = read(HERE/"dir16.json")
    results16.replay(history)
    print("target",target(read(HERE/"admission17.json"),history))
    print("live",live(read(HERE/"live17.json")))
    for key in ("aa24-1","aa24-3"):
        print("DIR16",key,breakdown(history[key]["data"])["middle"])
    print("budget",budgets())
    for key, row in replay(read(HERE/"dir17.json")).items():
        print(key,{k:v for k,v in row.items() if k not in ("clocks","exports")})
        if "exports" in row:
            print(key,"middle",row["exports"]["middle"])
    import test_cpu_oracle17 as cpu
    reports = read(HERE/"cpu17.json")
    print("CPU tiles",cpu.campaign(reports))
    for r in reports:
        if r["case"][-1]:
            print(*r["case"],r["different"])
