"""Whitelist numeric evidence for the ancillary checks. No user paths, logs or image IDs."""
import json
from pathlib import Path
from statistics import median
import sys
from stream_host import check


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def reduce_extras(parity, quality, pointer, noise):
    check([(r["block"],r["fast"]) for r in parity]==
          [(i,f) for i in range(6) for f in (bool(i%2),not bool(i%2))],"parity pairs")
    medians=[]
    for p in parity:
        check(len(p["values"])==10 and p["hit"]==(18 if p["fast"] else 0),"native count")
        medians.append([p["block"],int(p["fast"]),*[round(median(v),5)
                         for v in zip(*p["values"],strict=True)]])
    check(len(noise)==10 and all(v["changed"]==v["maximum"]==0 for v in noise),"stochastic parity")
    check(len(quality)==10,"proxy images")
    q=[[r[k] for k in ("index","ev","mae","p99","over8","worst")] for r in quality]
    check([(r["block"],r["mode"]) for r in pointer["drags"]]==
          [(b,m) for b,seq in enumerate(("PDS","DSP","SPD")) for m in seq],"pointer cases")
    drags=[]
    for row in pointer["drags"]:
        after=row["after"]
        endpoint=row["atRelease"]
        mode=row["mode"]
        check(row["moves"]==90 and after["tier"]=="full" and after["last"]["status"]=="presented"
              and after["errors"]==0 and abs(row["target"]-after["exposure"])<.005 and
              after["compensation"]==0 and 0<row["toLive"]<row["toFull"],"bad terminal UI state")
        drags.append([row["block"],mode,row["moves"],round(row["span"],2),
                      len(row["raw"]["submitted"]) if mode!="P" else None,endpoint["requests"],
                      endpoint["version"],endpoint["stale"],round(row["toLive"],2),
                      round(row["toFull"],2),row["target"],round(after["exposure"],6)])
    check([s["index"] for s in pointer["switches"]]==[1,2,0],"navigation")
    switches=[]
    for v in pointer["switches"]:
        e=v["entry"]
        check(v["kind"] in ("filmstrip","bridge") and e["drawSource"] in
              ("engine","film-cache","embedded","draft"),"unknown source")
        switches.append(["ABC"[v["index"]],v["kind"],e["drawSource"],e["queuedMs"],e["drawMs"],
                         e["engineDrawMs"],e["prefetchHit"],e["staged"]])
    return dict(
        native_header="block fast set get whole engine", native=medians,
        quality_header="index EV rgb_MAE peak_P99 fraction_over_8 max", quality=q,
        pointer_header="block mode moves span submitted requests versions stale live full target actual",
        pointer=drags, navigation_header="photo via source queue draw engineDraw prefetchHit staged",
        navigation=switches, noise_header="fast grain seed glare changed maximum",
        noise=[[r[k] for k in ("fast","grain","seed","glare","changed","maximum")] for r in noise])


if __name__=="__main__":
    result=reduce_extras(*(read(Path(arg)) for arg in sys.argv[1:5]))
    with Path(sys.argv[5]).open("x") as f:
        for key,value in result.items():
            print(key if isinstance(value,str) else len(value),end=" ")
        json.dump(result,f,indent=2)
        f.write("\n")
