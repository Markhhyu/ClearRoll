"""Export strictly numeric evidence with fixed labels, never host logs or frame identities."""
import csv
import json
from pathlib import Path
from statistics import median
import sys

from instant_stats import analyze, number, check, self_check
from instant_validate import validate, self_check as corrupt


def select(item, names):
    values = {k:item[k] for k in names.split()}
    check(all(number(x) for x in values.values()), "not numeric")
    return values


def csv_file(target, rows):
    with target.open("x", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            labels = {"arm":"TQR", "photo":"ABC", "policy":"HPKIDBTN"}
            for k,v in row.items():
                check((type(v) is str and len(v)==1 and v in labels[k]) if k in labels else
                      number(v), "export field")
            writer.writerow({k:round(v,7) if type(v) is float else v for k,v in row.items()})


def audit(lab):
    def load(path):
        return json.loads((lab/path).read_text())
    folders = ("drag","nav","pixels","navPilot")
    ids = [load(x+"/local.json") for x in folders]
    check(all(i==ids[0] for i in ids), "binary or hardware drift")
    batches = [load(x+"/complete.json") for x in folders]
    d,n = batches[:2]
    check(d["seconds"]+n["seconds"]<1500, "budget")
    stats = analyze(d,n)
    self_check(d,n)
    audit_counts = validate(*batches)
    negative = corrupt(*batches)
    print("verified", audit_counts, "additional negative controls", negative)
    return d,n,stats,audit_counts


def main(lab, out):
    d,n,stats,counts = audit(lab)

    def load(path):
        return json.loads((lab/path).read_text())
    q = load("oracle/quality.json")
    density = load("density/density.json")
    quality, drag, nav, exact = [], [], [], []
    for p in "ABC":
        check([v["i"] for v in q[p]] == list(range(91)), "quality coverage")
        for scale in (4,8,16,32):
            rec = select(density[p+str(scale)], "mae p99 peak above4 over prep mib")
            if scale==4:
                check(rec["over"] == sum(not v["passed"] for v in q[p])
                      and rec["peak"] == max(v["peak"] for v in q[p]), "grid parity")
            quality.append(dict(photo=p, stops_denominator=scale, **rec))
    for r in d["rows"]:
        a,p,k,b = r["arm"],r["policy"],r["photo"],r["block"]
        g = r["gesture"]
        frames = g["frames"]
        near = [q[k][f["i"]] for f in frames if f["kind"] == "blend"]
        stats_row = stats["drag"][a][p]["runs"][b]
        native = [f["host"] for f in frames if f["kind"]=="native"]
        drag.append(dict(arm=a,policy=p,photo=k,block=b,**stats_row,
                         **select(r,"seed_ms minilab manual reuse peak"),
                         native_ms=median(native), over=sum(not e["passed"] for e in near),
                         worst_pixel=max((e["peak"] for e in near),default=0)))
    for r in n["rows"]:
        for step,t in zip(r["steps"], r["trace"], strict=True):
            nav.append(dict(arm=r["arm"], policy=r["policy"], block=r["block"], photo=step["photo"],
                            **select(step,"open decode live full solve total display drain full_display"),
                            **select(t, "group flushes setup_ms work_ms trim_ms params_ms upload_ms "
                                     "demosaic_ms build_ms reply_ms live_tier_ms live_process_ms "
                                     "live_output_ms live_film_ms live_read_ms"),
                            process=r["total"], peak=r["peak"]))
    for r in load("back/return.json")["rows"]:
        check(type(r["replay_enabled"]) is bool and r["policy"] in ("H","P"), "replay key")
        for key in ("sweep","return"):
            t = r[key]
            exact.append(dict(policy=r["policy"], replay=int(r["replay_enabled"]),
                              returning=int(key=="return"), **select(t, "moves native_moves replays "
                              "peak_payload_bytes move_wall_with_checks_ms"),
                              **select(t["move_sums"],"service_ms store_ms replay_ms hash_ms"),
                              release=t["release"]["service_ms"], full=t["full"]["service_ms"]))
    decoded = [dict(photo=r["photo"], **select(r,"block position acquire decode open unpack process "
                                               "convert total")) for r in load("unpack/decode.json")]
    check(len(decoded)==18 and len(nav)==144 and len(exact)==8, "batch coverage")
    out.mkdir()
    for name,rows in (("NAV",nav),("DRAG",drag),("DENSITY",quality),("RETURN",exact),("OPEN",decoded)):
        csv_file(out/f"INSTANT-{name}.csv", rows)
    print("PASS five numeric tables")


if __name__ == "__main__":
    if len(sys.argv)==2:
        audit(Path(sys.argv[1]))
    else:
        main(*(Path(p) for p in sys.argv[1:]))
