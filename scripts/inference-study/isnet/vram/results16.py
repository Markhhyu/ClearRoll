"""Replay only sanitized DIR-16 summaries. No device or private file access."""
from collections import Counter
from statistics import median

from ladder import HERE, read, check, prechecks
import load16
import replay10
import results12
import results13
import results15 as prior
import test_oracle15 as control
import test_oracle16 as oracle
from test_dir09_oracle import number

NS = 10**9


def spread(values):
    data = list(values)
    return [round(f(data),5) for f in (min,median,max)]


def panel(rows):
    votes = oracle.votes(rows)
    last = 0
    for r in rows:
        check(set(r) == set("block index role free gpu cpu temp mhz mw stamp panel warm wall thread".split()),
              "anonymous record")
        t = number(r["stamp"], .001,120)
        check(t > last, "time")
        if r["index"]:
            check(r["warm"] == rows[r["block"]*6]["warm"], "warmup")
            if r["panel"] is not None:
                check(abs(t+r["panel"]["skew"]-last-r["panel"]["interval"])<.000001,"interval")
        last = t if r["panel"] is None else t+r["panel"]["skew"]
        number(r["free"],4507,8192,True)
        number(r["cpu"],0,100)
        number(r["temp"],1,84,True)
        for k in ("mhz","mw"):
            number(r[k],1,10**6,True)
        number(r["warm"],0,2)
        number(r["thread"],0,number(r["wall"],500,2000)+32)
        p = r["panel"]
        if p is not None:
            check(set(p) == set("kind busy delta largest unique group unmatched byType interval skew".split())
                  and p["group"] in load16.GROUPS,"panel")
    result = dict(association=votes)
    for role in "AB":
        group = [r for r in rows if r["role"]==role]
        fields = ("cpu","gpu","free","temp","mhz","mw","wall","thread","warm")
        result[role] = {k:spread(r[k] for r in group) for k in fields}
    b = [r["panel"] for r in rows if r["role"]=="B"]
    result["sources"] = dict(Counter((p["kind"],p["group"]) for p in b if p["busy"]>0))
    result["engines"] = {k:spread(p[k] for p in b) for k in ("busy","delta","interval","skew","unmatched")}
    result["error"] = max(abs(p["busy"]-p["delta"]) for p in b)
    for key in ("wall","thread","gpu","cpu"):
        blocks = [[r[key] for r in rows if r["block"]==i] for i in range(8)]
        result[key] = [[round(f(blocks[y])-f(blocks[x]),5) for x,y in ((0,1),(3,2),(5,4),(6,7))]
                       for f in (median,max)]
    return result


def aa(p, seen):
    g = p["data"]
    _, minimum = results13.evaluate(p,"aa24",replay10.baseline())
    check(g["hosts"] == g["done"] == len(g["entries"]) == 8 and g["match"] is True,"AA")
    check(p["receipt"][2]-p["receipt"][1] >= minimum,"clock")
    for entry in g["entries"]:
        sample = entry["entry"]["sample"]
        row = sample["row"]
        identity = (tuple(sample["aiMs"]), tuple(sorted(row["rpcMs"].items())), row["elapsedSec"])
        check(identity not in seen, "duplicate A/A host")
        seen.add(identity)
    clocks = prior.clocks(p)
    return dict(accepted=8, bounds=control.calibration(*clocks), env=prior.environment(p))


def life(p):
    g = p["data"]
    rows = g["entries"]
    check(g["hosts"] == g["done"] == len(rows) == 6 and g["match"] is True,"processes")
    check(len({tuple(x["maskMs"] for x in r["rounds"]) for r in rows})==6, "duplicate host")
    total = 0
    for r,role in zip(rows,control.HOSTS,strict=True):
        check(r["arm"]==role and r["raw"] is False and r["acPower"] is True,"arm")
        prechecks(r["checks"],4507)
        for k in ("exitCode","cacheHits","restarts","cpuFallbacks"):
            number(r[k],0,0,True)
        number(r["directmlInferences"],3,3,True)
        check(len(r["states"]) == 9 and all(x is (y=="1") for x,y in
              zip(r["states"],control.LOADED[role],strict=True)),"resident")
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
    def values(row):
        second = row["rounds"][1]
        return [row["stages"][1][0],second["maskMs"],row["before"],row["viewMs"],
                row["exportMs"][0],row["exportPeak"],row["free"],row["elapsedSec"]]
    deltas = {}
    for plus,minus in ((1,0),(4,5),(2,1),(3,4),(2,0),(3,5)):
        key = rows[plus]["arm"]+"-"+rows[minus]["arm"]
        deltas.setdefault(key,[]).append([round(x-y,4) for x,y in
            zip(values(rows[plus]),values(rows[minus]),strict=True)])
    return dict(accepted=6,seconds=g["elapsed"],warnings=sum(r["gapMs"]>250 for r in rows),
                changes=deltas)


def tier(p, side):
    import component10
    from iir16 import iir16_gpu as gpu
    from vulkan14 import metrics
    g = p["data"]
    check(g["state"]=="passed" and g["hosts"]==g["done"]==len(g["entries"])==len(p["boundaries"])==12,"tier")
    caps = g["caps"]
    number(caps["max_storage_buffer_range"],12*side*side,2**32-1,True)
    check(caps["max_compute_shared_memory_size"]==g["limit"]>=32768,"shared")
    records = []
    for i,(item,role) in enumerate(zip(g["entries"],oracle.ORDER,strict=True)):
        arm = gpu.arm_definition(role,side,side)
        check(item["role"]==role and item["exact"] is True,"arm")
        b = arm["strip_rows"]
        width = 3*side
        tail = (side-1)%b+1
        check(p["boundaries"][i] == [width*side,tail,[width]*4+[width*tail],
              [[y,2*width,width,width] for y in range(b,side,b)]],"readback")
        mode = arm["mode"]
        storage = arm["storage"] if mode=="fused" else "stream"
        check(storage==item["storage"],"array")
        if mode=="fused":
            check([b,storage,*item["proof"]] in read(HERE/"compiled13.json"),"SPIR-V")
        else:
            check(item["proof"] is None,"stream")
        raw,row = item["stats"],item["row"]
        check(gpu.validate_arm_stats(arm,raw,caps)["ok"],"stats")
        check(all(row[k]==v for k,v in metrics(raw).items()),"derived")
        component10.validate(row,mode,b)
        oracle.stats(raw,side,role,row["wallMs"],row["sample"]["elapsedSec"])
        check(all(item["row"]!=x["row"] for x in g["entries"][:i]),"duplicate")
        records.append(dict(width=side,arm=role,order="forward" if i<6 else "reverse",stats=raw,**row))
    prior.monitors(p,records)
    check(gpu.recompute_peak_deltas(records)["ok"] and gpu.recompute_memory_samples(records)["ok"] and
          gpu.recompute_fence_drain_cost(records)["ok"],"cost")
    return dict(accepted=12, changes=prior.differences(records), seconds=g["elapsed"],
                words=sum(r[0] for r in p["boundaries"]),
                commands=sum(r["stats"]["commands"] for r in records),
                barriers=sum(r["stats"]["barriers"] for r in records),
                shared=spread(r["sample"]["shared"] for r in records),
                free=min(r["sample"]["free"] for r in records),
                warnings=sum(r["sample"]["gapMs"]>250 for r in records),
                gap=max(r["sample"]["gapMs"] for r in records),
                first=max(r["first"] for r in records),
                costs=[[sum(r["submitMs"] for r in order),sum(r["wallMs"] for r in order),
                        sum(r["sample"]["elapsedSec"] for r in order)]
                       for order in (records[:6],records[6:])])


def native(p,key):
    result = prior.accepted(p,key)
    rows = result["records"]
    real = key == "run15"
    pairs = (("S-F",1,0),("S-F",2,3)) if real else (
        ("E-F",1,0),("E-F",6,7),("K-N",3,2),("K-N",4,5))
    # The two profiles have different clock layouts. Index -2 is the
    # row sum excluding the release permission wait in either layout.
    def measures(row):
        values = row["rows"]
        return [v[-2] for v in values]+[sum(v[-2] for v in values[:2]),
                values[1][1 if real else 4],values[1][3],row["peak"],row["elapsed"]]
    differences = {}
    for label,i,j in pairs:
        check(label==rows[i]["role"]+"-"+rows[j]["role"],"order")
        differences.setdefault(label,[]).append([round(x-y,4) for x,y in
            zip(measures(rows[i]),measures(rows[j]),strict=True)])
    for item in rows:
        for k in ("rows","threadMs"):
            item[k] = [[round(x,4) for x in row] for row in item[k]]
    return dict(result,changes=differences,first=max(r["first"] for r in rows),
                gap=max(r["gap"] for r in rows),free=min(r["free"] for r in rows),
                total=sum(r["elapsed"] for r in rows))


def campaign(bundle):
    last = 0
    result = {}
    seen = set()
    for label,p in bundle.items():
        g = p["data"]
        key,attempt = label.split("-")
        check(g["batch"]==label and g["clean"] is True and g["raw"] is False,"identity")
        check(p["binding"]==dict(physical=True,logical=True,stable=True,thermal="ceil")
              and all(p["binding"][k] is True for k in ("physical","logical","stable")),"binding")
        req,start,end,rc = p["receipt"]
        number(req,last,10**16,True)
        check(result or req==0,"origin")
        number(start,req,10**16,True)
        number(end,start+1,10**16,True)
        number(rc,0,0,True)
        if key.startswith("vk"):
            side = int(key[2:])
            idx = oracle.SIDES.index(side)
            check(idx>0 and (idx==1 or any(k.startswith(f"vk{oracle.SIDES[idx-1]}-")
                  and v["accepted"]==12 for k,v in result.items())),"promotion")
        host = key in ("life24","aa24")
        floor = 4507 if host else 4096
        number(g["floor"],floor,floor,True)
        minimum,state = results12.verify_screen(p,4507 if host else 4608)
        check(state=="eligible","screen")
        minimum += round(g["elapsed"]*NS)
        if key=="aa24":
            record = aa(p,seen)
            if attempt=="3":
                early = prior.clocks(bundle["aa24-1"])
                check(result["aa24-1"]["bounds"]["limits"]==(2373,1240,0) and
                      any(row["accepted"] and not name.startswith("aa24-")
                          for name,row in result.items()), "independent group")
                record["holdout"] = control.holdout(early,prior.clocks(p))
        elif key=="life24":
            record = life(p)
        elif key.startswith("vk"):
            record = tier(p,side)
        else:
            record = native(p,key)
        check(end-start>=minimum,"duration")
        result[label] = dict(record, gate=(end-start)/NS)
        last = end
    return result


SEALED = ("aa24-1","life24-1","aa24-3","run15-1","api15-1","vk1024-1","vk2048-1","vk1031-1")


def replay(bundle):
    check(tuple(bundle)==SEALED, "sealed order")
    for label,p in bundle.items():
        fields = {"data","receipt","lead","handoff","checks","binding"}
        if label.startswith("aa"):
            fields.update(("registered","notes"))
        if label.startswith("vk"):
            fields.add("boundaries")
        check(set(p)==fields and p["data"]["state"]=="passed","sealed packet")
    check(prior.replay(read(HERE/"dir15.json"))["vk512-2"]["accepted"]==12,"512 qualification")
    result = campaign(bundle)
    trigger = prior.lead_summary(bundle["life24-1"]["data"]["dense"])
    check((trigger["count"],trigger["gpuAtLeast15"])==(97,69),"conditional panel")
    result["life24-1"]["trigger"] = trigger
    for side in oracle.SIDES[1:]:
        row = result[f"vk{side}-1"]
        check(row["warnings"]==0 and row["accepted"]==12,"unreviewed tier")
    return result


if __name__ == "__main__":
    import sampler16
    print("before",panel(read(HERE/"load16.json")))
    print("after",panel(read(HERE/"adjacent16.json")))
    print("sampler",sampler16.replay(read(HERE/"sampler16.json")))
    for label,report in replay(read(HERE/"dir16.json")).items():
        print(label,{k:v for k,v in report.items() if k!="records"})
