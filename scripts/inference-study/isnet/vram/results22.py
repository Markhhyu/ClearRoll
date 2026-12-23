"""Replay complete, fresh gates only. Admission panels end before timing."""
from functools import lru_cache
from unittest.mock import patch

import browser22
import hello21
import phase
import rates21
import results17
import results18
import results20
import results21 as previous
import test_oracle22 as qa
import test_tile_oracle22 as tile
from ladder import HERE, read, check
from test_dir09_oracle import number

SIZES = ("ar24", "ar12")
LIFE = tuple(size+letter for size in SIZES for letter in "abcd")


@lru_cache(maxsize=1)
def history():
    db = read(HERE/"dir21.json")
    verified = previous.replay(db)
    floor = qa.qualification(verified, db)
    check(floor==4507, "frozen 24 MP floor")
    return floor, previous.budget(db)


def controls(data):
    for record in data["records"]:
        window(record)
    return previous.controls(data)


def window(trace):
    check(all(row[1]>=1536 for rows in trace["scan"].values() for row in rows),"reserve")
    for panel in trace["panels"]:
        rates21.diagnostics(panel)
        browser22.review(panel)
    return previous.timing(trace)


def excluded(trace):
    check(trace["passed"] is False and trace["hosts"]==0 and trace["owned"] is True
          and trace["sameVersion"] is True and trace["high"]==4507
          and len(trace["panels"])==1 and "checks" not in trace,"zero hosts")
    check(all(row[1]>=1536 for rows in trace["scan"].values() for row in rows),"reserve")
    with patch.object(results18,"diagnose",rates21.diagnostics):
        check(results18.scan(trace,4507) in ("transition","unadmitted"), "resource")
    return window(trace)


def idle_hello(times, first, elapsed):
    check(len(times)==2, "IQ handshake")
    a,b = times
    number(a,first,first+1000)
    number(b,a+1,elapsed)
    check(a<b<elapsed, "IQ clock order")


def idle(packet, stage, floor):
    check(stage=="iq12" and floor==4507, "idle tier")
    trace = packet["trace"]
    rows = packet["data"]["entries"]
    result = results17.controls(packet)
    result["details"] = results18.durations(rows,trace["timings"],False)
    for row,times,start,d in zip(rows,trace["hellos"],trace["startup"],trace["timings"],strict=True):
        number(start["constructorMs"],.001,start["helloMs"])
        idle_hello(times,start["helloMs"],row["elapsedSec"]*1000)
        first,second = row["rounds"]
        span = 2000+first["maskMs"]+3*1450
        if row["arm"]=="I":
            span = max(span,2000+1450+row["idle"][0]*1000)
        check(times[1]-times[0]+1>=span and
              times[1]+7*1450+second["maskMs"]+row["viewMs"]+row["exportMs"][0]+
              sum(u[1] for u in row["unload"])+d["shutdownMs"]<=row["elapsedSec"]*1000+1,
              "IQ RPC boundaries")
    return result


def verify_hello(times,first,end,row,shutdown):
    idle_hello(times,first,end)


def evidence(packet,stage):
    window(packet["trace"])
    with patch.object(results18,"diagnose",rates21.diagnostics):
        if stage=="iq12":
            with patch.object(hello21,"verify",verify_hello), patch.object(results20,"lifecycle",idle):
                return previous.evaluate(packet,stage,4507,4507)
        if stage in previous.STAGES:
            result = previous.evaluate(packet,stage,4608,4096)
            if result["accepted"]:
                result["comparison"] = tile.batch(stage,packet["data"]["entries"],reference(stage))
            return result
        floor = history()[0] if stage.startswith("ar24") else 4507
        return previous.evaluate(packet,stage[:4],floor,floor)


def reference(stage):
    return read(HERE/("refs20.json" if stage=="batch512" else "refs18.json"))["512"]


def replay(db):
    reports, groups = {}, {}
    complete = set()
    end = 0
    for label,p in db.items():
        stage,serial = label.split("-")
        check(stage in LIFE+previous.STAGES+("iq12",), "registered stage")
        group = groups.setdefault(stage,[])
        check(serial==str(len(group)+1) and p["data"]["batch"]==label, "attempt")
        if stage in LIFE and stage[-1]!="a":
            check(LIFE[LIFE.index(stage)-1] in complete, "stopped series")
        check(p["receipt"][0]>=end, "overlap")
        end = p["receipt"][2]
        r = evidence(p,stage)
        d = p["data"]
        meta = dict(stage=stage,kind=r["kind"],receipt=p["receipt"],hosts=d["hosts"],
                    done=d["done"],released=True,clean=d["clean"],protected=True,
                    reviewed=True,fresh=True,complete=True)
        if "site" in r:
            meta["site"] = r["site"]
        if group and group[-1]["kind"]=="meter":
            proof = p["requalification"]
            controls(proof)
            group[-1]["recovery"] = {k:proof[k] for k in ("diagnosed","reviewNs","receipts")}
        else:
            check("requalification" not in p, "unexpected controls")
        group.append(meta)
        admission = qa.attempts(group,6 if stage in previous.STAGES else 2 if stage=="iq12" else 4)
        check(admission["accepted"]==r["accepted"],"admitted")
        if admission["promote"]:
            complete.add(stage)
        reports[label] = r
    return reports


def series(db, reports, size):
    return [p["data"]["entries"] for k,p in db.items()
            if k.startswith(size) and reports[k]["accepted"]==4]


def budget(db):
    demand, high = qa.budget(history()[1],series(db,replay(db),"ar24"))
    return demand,max(high,phase.target_floor(2715,demand))


def target(record,db):
    browser22.review(record["panel"])
    fixed = budget(db)
    with patch.object(previous,"budget",return_value=fixed):
        return previous.target(record,db)


def stopped_controls(items):
    """Requests share one zero origin. No control point is admitted here."""
    check(type(items) is list and 1<=len(items)<=3,"bounded controls")
    attempts = {}
    seen = []
    reports = []
    last = 0
    for item in items:
        trace = item["record"]
        stage = trace["label"]
        check(stage=="full1","control stage")
        group = attempts.setdefault(stage,[])
        key = stage if not group else stage+"-"+str(len(group)+1)
        check(item["key"]==key and item["receipt"][0]>=last,"request order")
        _,start,last,_ = item["receipt"]
        check(trace["scan"] not in seen,"repeated control")
        seen.append(trace["scan"])
        clocks = excluded(trace)
        scan = trace["scan"]
        rows = scan["quiet"]
        check(sum(block[-1][0] for block in scan.values())<last-start,"gate length")
        group.append(dict(stage=stage,kind="resource",
                          site={"handoff":"triplet"}.get(trace["stage"],trace["stage"]),
                          receipt=item["receipt"],hosts=0,done=0,released=True,clean=True,
                          protected=True,reviewed=True,fresh=True,complete=True))
        check(not qa.attempts(group,0)["promote"],"sealed")
        reports.append(dict(key=key,n=len(rows),low=sum(x[1]<4507 for x in rows),
                            high=sum(x[2]>=15 for x in rows),cpu=sum(x[7]>=30 for x in rows),
                            free=[min(x[1] for x in rows),max(x[1] for x in rows)],
                            gapMs=clocks["gap"],panel=browser22.summary(trace["panels"][0])))
    return reports


def prior_tiles():
    import results19
    small = results18.references(read(HERE/"refs18.json"))
    dynamic = results20.references(read(HERE/"refs20.json"))
    first = results19.campaign(read(HERE/"dir19.json"),small)
    second = results20.replay(read(HERE/"dir20.json"),dynamic)
    return tile.qualification(first,second)



def pairs(packet):
    """Keep the original acquisition order. The preflight sensors are not export counters."""
    rows = packet["data"]["entries"]
    times = packet["trace"]["timings"]
    checks = packet["checks"]
    check([r["arm"] for r in rows]==list("ARRA"),"paired arms")
    columns = []
    for row,t,log in zip(rows,times,checks,strict=True):
        out = t["export_frame"]
        masks = [x["maskMs"] for x in row["rounds"]]
        unload = sum(x[1] for x in row["unload"])
        columns.append(dict(first=masks[0],reuse=masks[1],rebuild=masks[2],
                            unload=unload,preview=row["viewMs"],export=row["exportMs"][0],
                            print=out["print"],post=out["post"],read=out["readback"],
                            write=out["encode_write"],drain=t["shutdownMs"],
                            elapsed=1000*row["elapsedSec"],dedicated=row["peak"],
                            shared=row["shared"],free=row["free"],
                            preMHz=log["sensors"][-1][1],preW=log["sensors"][-1][2]/1000))
    return dict(ordered=columns,delta=[{k:round(columns[r][k]-columns[a][k],3)
                                      for k in columns[a]} for a,r in ((0,1),(3,2))],
                worst=previous.performance(rows)["worstExportRatio"])



def baseline():
    """Qualified resident observations from the previous round, no pooling."""
    from iir22 import iir22
    history()
    rows = read(HERE/"dir21.json")["vk512-1"]["data"]["entries"]
    clocks = tile.batch("vk512",rows,reference("vk512"))["exact"]
    for row,clock in zip(rows[::5],clocks,strict=True):
        breakdown = iir22.validate_breakdown("18",row["stats"])["breakdown"]
        check(breakdown["host_unpack_ms"]==clock["unpackMs"],"baseline unpack")
    return clocks


def compare_tiles(groups):
    from iir22 import iir22
    references = {stage:reference(stage) for stage in tile.STAGES}
    oracle = tile.compare(groups,references)
    for i,slot in ((0,"first"),(5,"last")):
        raw = {version:groups[k][i]["stats"]
               for k,version in zip(tile.STAGES,tile.VERSIONS,strict=True)}
        measured = iir22.fair_compare_512(raw)["sync_transfer_total_cost"]
        for clock in oracle[slot]:
            row = measured[clock["version"]]
            check(row["host_unpack_ms"]==clock["unpackMs"] and
                  row["read_transfer_bytes"]==clock["unpackBytes"] and
                  row["total_cost_ms"]==clock["subtotal"] and
                  row["device_peak_bytes"]==clock["allocated"],"independent costs")
    return oracle


def plans():
    from iir22 import iir22
    iir22.source_evidence()
    fields = ("submissions","commands","barriers","copies","host_unpack_calls",
              "host_unpack_bytes","write_transfer_bytes","read_transfer_bytes","total_transfer_bytes")
    return {k:[row[name] for name in fields]
            for k,row in iir22.model_512()["iir21_model"]["versions"].items()}


def main():
    stops = read(HERE/"controlStops22.json")
    check([r["key"] for r in stops]==["full1","full1-2","full1-3"],"full campaign")
    check(stops[0]["receipt"][0]==0,"origin")
    for report in stopped_controls(stops):
        print("excluded",report)
    check(not (HERE/"dir22.json").exists() and not (HERE/"full22.json").exists(),
          "no admitted hosts or controls")
    screen = read(HERE/"target22.json")
    print("independent screen",target(screen,{}))
    print("same-window memory",browser22.summary(screen["panel"]))
    print("prior qualification",history(),prior_tiles())
    prior = read(HERE/"dir21.json")
    for key in ("ar12-1","ar24-1"):
        print("historical",key,pairs(prior[key]))
    print("resident historical",baseline())
    print("models",plans())


if __name__=="__main__":
    main()
