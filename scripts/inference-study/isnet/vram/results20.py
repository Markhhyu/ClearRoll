"""Anonymous DIR-20 evidence replay. No device or launch entry point."""
from unittest.mock import patch
from ladder import HERE,read,check
from test_dir09_oracle import number
import results18
import results19 as prior
import test_oracle20 as qa
import paired20

GPU = ("batch37","vk512","stream512","batch512")


def controls(a,b):
    import ranks19
    reports = qa.owners(a["records"],a["receipts"])
    for doc in a["records"]:
        prior.baseline(doc["panel"])
        ranks19.verify(doc["panel"],doc["parts"],doc["annotations"])
    qa.prior.pair(b["receipts"])
    check([r["label"] for r in b["receipts"]]==["full1","full2"],"full labels")
    return reports,prior.full(b["records"])


def lifecycle(packet,stage,floor):
    data,trace = packet["data"],packet["trace"]
    dims = qa.SMALL if stage=="ar12" else qa.LARGE
    labs = qa.batch(data["entries"],trace["startup"],trace["timings"],dims,floor)
    report = results18.life(packet)
    report["floorNext"] = qa.next_floor(labs)
    report["observer"] = labs
    report["details"] = results18.durations(data["entries"],trace["timings"],False)
    rows = data["entries"]
    fields = dict(mask=lambda x:x["rounds"][1]["maskMs"],
                  masks=lambda x:sum(y["maskMs"] for y in x["rounds"]),
                  preview=lambda x:x["viewMs"],export=lambda x:x["exportMs"][0],
                  unload=lambda x:sum(y[1] for y in x["unload"]),
                  chain=lambda x:1000*x["elapsedSec"])
    report["paired"] = {k:paired20.distribution([fn(x) for x in rows],"ARRA")
                        for k,fn in fields.items()}
    return report


def replay(records,refs=None):
    with patch.object(results18,"diagnose",prior.diagnostics):
        return campaign(records,refs)


def broken_window(packet,high):
    """Prove the recorded timing failure only. Never authorize a retry."""
    import admit18
    import test_oracle18
    d,trace = packet["data"],packet["trace"]
    check(d["batch"]=="stream512-1" and d["state"]=="stopped" and d["reason"]=="other"
          and set(d)==set("batch state floor done hosts raw reason checks low clean".split())
          and d["checks"]==packet["checks"]==[] and d["low"] is None,"sealed")
    for key in ("hosts","done"):
        number(d[key],0,0,True)
    check(set(trace)=={"label","scan","panels"} and list(trace["scan"])==["quiet"]
          and len(trace["panels"])==1 and "excluded" not in packet,"prelaunch only")
    check([s[0] for s in packet["site"]]==
          ["<module>","screen18","inspect18","screen","window","number","check"],"failure site")
    rows = trace["scan"]["quiet"]
    samples = prior.diagnostics(trace["panels"][0])
    check(len(rows)==len(samples)==9 and all(test_oracle18._point(r) for r in rows),"nine points")
    for s,row in zip(samples,rows,strict=True):
        check(s["stage"]=="quiet" and s["source"]==row[1:-1],"alignment")
    gap = rows[-1][0]-rows[-2][0]
    clocks = [s["stamp"]+s["skew"] for s in samples[-2:]]
    check(gap>2*admit18.NS and samples[-1]["interval"]>2 and
          abs(clocks[1]-clocks[0]-samples[-1]["interval"])<1e-6,"late observation")
    for evaluate in (admit18.window,test_oracle18.quiet):
        check(evaluate(rows[:-1],high)=="pending","prefix")
        try:
            evaluate(rows,high)
        except ValueError as e:
            check(str(e)=="range","fault")
        else:
            raise ValueError("missed timing fault")
    return dict(accepted=0,reason="quiet interval",gapNs=gap)


def campaign(records,refs):
    import screen12
    last = 0
    out = {}
    wide = None
    qualified = set()
    for label,p in records.items():
        stage,serial = label.split("-")
        check(serial in ("1","2") and stage in GPU+("ar12","ar24"),"plan")
        d = p["data"]
        request,start,end,exit_code = p["receipt"]
        number(request,last,10**16,True)
        number(start,request,10**16,True)
        last = number(end,start+1,10**16,True)
        number(exit_code,int(d["state"]!="passed"),int(d["state"]!="passed"),True)
        if serial=="2":
            first = stage+"-1"
            check(first in out and "retry" in out[first],"no restart")
            source = records[first]
            qa.retry(out[first]["retry"],state=source["data"]["state"],
                     launches=source["data"]["hosts"],done=source["data"]["done"],
                     released=True,resource=True,attempt=2,cooldown_ns=request-source["receipt"][2])
        if stage=="ar24":
            check(wide is not None,"prior 12 MP")
        if stage=="batch512":
            check("batch37" in qualified,"new tier")
        if stage in GPU and stage!="batch37":
            check(set(GPU[1:GPU.index(stage)])<=qualified,"comparison order")
        trace = p["trace"]
        check(trace["label"]==d["batch"]==label and d["raw"] is False and d["clean"] is True,"identity")
        check(p["binding"]==dict(physical=True,logical=True,stable=True,thermal="ceil") and
              all(p["binding"][k] is True for k in ("physical","logical","stable")),"binding")
        high,low = (4608,4096) if stage in GPU else (wide,wide) if stage=="ar24" else (4507,4507)
        number(d["floor"],low,low,True)
        if exit_code and d.get("reason")=="other":
            result = broken_window(p,high)
            check(trace["scan"]["quiet"][-1][0]<=end-start,"scan duration")
            out[label] = dict(result,gate=(end-start)*1e-9)
            continue
        state = results18.scan(trace,high)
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
                record = prior.stopped(p,state)
        else:
            check(state=="eligible" and len(trace["panels"])==1+len(p["checks"])==1+d["hosts"],"panels")
            number(d["done"],d["hosts"],d["hosts"],True)
            check(minimum+number(d["elapsed"],.001,900)*10**9<=end-start,"clock")
            for panel,log in zip(trace["panels"][1:],p["checks"],strict=True):
                results18.locked(panel,log,low)
            if stage in GPU:
                record = tile(p,stage,refs) if stage.startswith("batch") else prior.tile(p,stage,read(HERE/"refs18.json"))
            else:
                record = lifecycle(p,stage,low)
                if stage=="ar12":
                    wide = record["floorNext"]
            qualified.add(stage)
        out[label] = dict(record,gate=(end-start)*1e-9)
    return out


def tile(packet,stage,refs):
    import test_tile_oracle20 as oracle
    import results15
    import vulkan20
    w,h = oracle.TIERS[int(stage=="batch512")]
    g = oracle.geometry(w,h)
    data = packet["data"]
    check(len(data["entries"])==data["hosts"]==data["done"]==6,"six processes")
    number(data["caps"]["max_storage_buffer_range"],max(g["requested"]),2**32-1,True)
    rows,summary = [],[]
    for entry,mode in zip(data["entries"],oracle.ORDER,strict=True):
        row,stats = entry["row"],entry["stats"]
        vulkan20.validate(row,stats,w,h,mode)
        check(entry["proof"]==refs[str(w)][mode] and row not in rows,"proof")
        sample = row["sample"]
        warnings = qa.coverage(row["first"],sample["gapMs"])
        check(stats["startup_ms"][-1]+7450+row["wallMs"]<=1000*sample["elapsedSec"]+1,
              "startup and drain")
        rows.append(row)
        t = stats["timing"]
        components = [number(t[k+"_ms_total"],.000001,t["stream_wall_ms"])
                      for k in ("map","unmap","host_pack","host_unpack")]
        check(sum(components)+t["elapsed_ms"]<=t["stream_wall_ms"]+.000001,"components")
        check(t["host_pack_includes_first_coeff_load"] is True,"coefficients")
        summary.append(dict(mode=mode,first=row["first"],gap=sample["gapMs"],warnings=warnings,
                            allocated=row["total"],local=row["local"],peak=sample["peak"],
                            shared=sample["shared"],working=sample["working"],free=sample["free"],
                            submitWait=t["elapsed_ms"],wait=t["fence_wait_ms_total"],
                            stream=t["stream_wall_ms"],toDrained=row["wallMs"],
                            seconds=sample["elapsedSec"],initialization=stats["startup_ms"],
                            mappingAndPacking=components))
    results15.monitors(packet,rows)
    return dict(accepted=6,rows=summary,warnings=sum(any(x["warnings"]) for x in summary),
                processes=sum(x["seconds"] for x in summary),elapsed=data["elapsed"])


def references(tables):
    import test_tile_oracle20 as oracle
    check(set(tables)=={"37","512"} and
          tables["37"]==read(HERE/"refs18.json")["37"],"qualification")
    w = 512
    geometry = oracle.geometry(w,w)
    arms = tables[str(w)]
    check(set(arms)==set(oracle.MODES),"modes")
    for mode,r in arms.items():
        n = number(r["words"],geometry["words"],geometry["words"],True)
        d = number(r["different"],int(mode!="exact"),n if mode!="exact" else 0,True)
        for axis in ("x","y"):
            expected = oracle.first._regions([0]*w,geometry[axis+"_seams"],3*w)
            for actual,region in zip(r[axis],expected,strict=True):
                check(actual[:3]==region[:3] and len(actual)==4,"region")
                count = region[2]
                number(actual[3],max(0,d+count-n),min(count,d),True)
            if mode=="reset-"+axis:
                check(all(a[-1]+b[-1]>0 for a,b in
                          zip(r[axis][3::2],r[axis][4::2],strict=True)),"seam")
    return tables


def main():
    print("controls",controls(read(HERE/"owner20.json"),read(HERE/"full20.json")))
    history = read(HERE/"dir19.json")
    print("AA",paired20.history(history,read(HERE/"refs18.json")))
    target = read(HERE/"target20.json")
    print("target",prior.target(target,history),prior.profile(target["panel"]))
    packets = read(HERE/"dir20.json")
    for label,report in replay(packets,references(read(HERE/"refs20.json"))).items():
        print(label,report)
        for panel in packets[label]["trace"]["panels"]:
            summary = prior.profile(panel)
            if summary["changes"] or summary["high"]:
                print(label,summary)


if __name__=="__main__":
    main()
