"""J641 reproducible summary. Protocol labels and validated numbers only."""
import csv
import json
from pathlib import Path
from statistics import median
import sys

from instant_stats import check, number, gesture, navigation, aggregate, BLOCKS
from linear_audit import validate, self_check


def export(path, rows):
    labels = {"arm":"TQR","policy":"PEGXNFSCW","photo":"ABC"}
    with path.open("x", newline="",encoding="utf-8") as f:
        out = csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator="\n")
        out.writeheader()
        for row in rows:
            check(row.keys()==rows[0].keys(), "inconsistent columns")
            for k,v in row.items():
                check((type(v) is str and len(v)==1 and v in labels[k]) if k in labels else
                      number(v), "invalid export")
            out.writerow({k:round(v,6) if type(v)==float else v for k,v in row.items()})


def compare(rows, policies):
    result = {}
    for a in "TQR":
        for p in policies:
            arm = result.setdefault(a,{})
            samples = [r for r in rows if r["arm"]==a and r["policy"]==p]
            check([r["block"] for r in samples]==list(BLOCKS),"pair mismatch")
            data = [{k:v for k,v in r.items() if k not in ("arm","photo","block","policy")} for r in samples]
            arm[p]=aggregate(data,arm[policies[0]]["runs"] if arm else data)
    return result


def main(lab, out):
    def read(stem):
        return json.loads((lab/(stem+".json")).read_text())
    folders = ("drag","nav","dragPilot","navPilot")
    local=[read(k+"/local") for k in folders]
    check(all(k==local[0] for k in local) and
          local[0][1]==read("inspect/ids")==read("exact/ids"), "binary or device")
    batches=[read(k+"/complete") for k in folders]
    check(sum(v["seconds"] for v in batches[:2]) < 1500, "budget")
    print("audit",validate(*batches),"negative checks",self_check(*batches))
    dr,nav = [],[]
    for r in batches[0]["rows"]:
        d=gesture(r)
        tags=r["marks"]
        dr.append(dict(arm=r["arm"],policy=r["policy"],photo=r["photo"],block=r["block"],
                       **d,ev=tags["ev"],gpu=tags["gpu"],reuse=tags["print"],peak_commit_mib=r["peak"]))
    for r in batches[1]["rows"]:
        visits=navigation(r)
        for j,(s,t) in enumerate(zip(r["steps"],r["trace"],strict=True)):
            raw=r["raw"][j+1] if r["raw"] else {}
            nav.append(dict(arm=r["arm"],policy=r["policy"],photo=s["photo"],block=r["block"],
                       **visits[s["photo"]],drain=s["drain"],after_decode=s["live"]-s["decode"],
                       both_visits_process=r["total"],peak_commit_mib=r["peak"],
                       tier_ms=t["live_tier_ms"],film_ms=t["live_film_ms"],rcd_ms=t["work_ms"],
                       # A zero route tag means no custom decoder. Never a zero decode.
                       custom=int(bool(raw)),custom_ms=raw.get("ms",0),hash_ms=raw.get("source",0),
                       custom_rows=raw.get("rows",0),custom_threads=raw.get("workers",0)))
    res=dict(drag=compare(dr,"PEGX"),
             nav={p:compare([r for r in nav if r["photo"]==p],"NFSC") for p in "BC"})
    hit=[]
    for a in read("exact/records"):
        m=a["marks"]
        if a["policy"] in "EX":
            check(len(m["counts"])==273 and all(0<h<=n for h,n in m["counts"]), "empty lookups")
            for i,k in enumerate("ABC"):
                ratios = [100*h/n for h,n in m["counts"][91*i:91*(i+1)]]
                hit.append(dict(policy=a["policy"],photo=k,frames=len(ratios),
                                low=min(ratios),median=median(ratios),high=max(ratios)))
    bank=[]
    for a in read("inspect/records"):
        if a["policy"]=="W":
            for s,t in zip(a["times"],a["tags"],strict=True):
                check(t["event"]=="store" and t["code"]==0,"no import")
                bank.append(dict(photo=s["photo"],acquire=s["acquire"],decode=s["decode"],
                                 unpack_and_store=t["ms"],source_ms=t["source"],bytes=t["size"]+32))
    check(len(hit)==6 and len(bank)==3,"incomplete checks")
    out.mkdir()
    for name,rows in (("DRAG",dr),("NAV",nav),("HIT",hit),("BANK",bank)):
        export(out/("LINEAR-"+name+".csv"),rows)
    (out/"stats.json").write_text(json.dumps(res,allow_nan=False))
    print("PASS",len(dr),len(nav),len(hit),len(bank))


if __name__=="__main__":
    main(*(Path(s).resolve() for s in sys.argv[1:]))
