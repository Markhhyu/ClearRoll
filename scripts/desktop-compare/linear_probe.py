"""Full-image equivalence and explicit cache costs before the window comparison."""
import json
from time import perf_counter as now
from linear_host import (Linear, check, config, raw_marks, check_path, solve, capture, elapsed,
                         guarded, tiff_id, EDIT, INPUT)
from exact_run import binaries


def timed(path, out, a, bank, refs, photos, key=""):
    folder = out/(a+key)
    folder.mkdir()
    cfg = config(path)
    times = []
    with Linear(cfg, folder, a, bank, True) as h:
        for k in photos:
            start = now()
            opened = h.acquire(k)
            times.append(dict(photo=k, acquire=elapsed(start), decode=opened["decode"]))
            r = refs[k]
            check(capture(h) == r["start"]["whole"], "live")
            if a in EDIT:
                for i,ev in enumerate(INPUT):
                    h.update(ev, 2400, True)
                    if capture(h) != r[f"H{i}"]["whole"]:
                        print("MISMATCH",a,k,i,flush=True)
                        raise ValueError()
                check(capture(h,"full") == r["end"]["whole"], "end")
                dest = folder/(k+".tif")
                h.save(dest)
                check(tiff_id(dest) == r["export"], "export")
            else:
                check(capture(h,"full") == r["full"]["whole"], "full")
                check(solve(h) == r["solve"], "meter")
            print(a, k,"OK",flush=True)
        idle = h.finish()
        check(not idle["hits"] and not idle["joins"] and not h.held, "not drained")
    marks = check_path(h,a)
    if a in EDIT:
        expected = 91*len(photos)
        hits = expected if a in "EX" else 0
        gpu = 92*len(photos) if a in "GX" else 0
        check(marks["ev"] == len(marks["counts"]) == hits and
              marks["seed"] == (len(photos) if hits else 0) and
              marks["mini"] == marks["gpu"] == marks["scan"] == gpu and
              marks["print"] == expected, "kernel markers")
    return dict(policy=a, tags=raw_marks(h.host.stderr), times=times, marks=marks)


def main(path,out,mode):
    cfg = config(path)
    ids = binaries(cfg)
    refs = json.loads((path.parent/"oracle/marks.json").read_text())
    out.mkdir()
    bank = out/"bank"
    bank.mkdir()
    data = []
    if mode.name == "raw":
        for a in "WFSCN":
            r = timed(path,out,a,bank,refs,"ABC")
            check(len(r["tags"]) == (0 if a=="N" else 3), "tag count")
            for t in r["tags"]:
                check(t["code"]==0 and (t["rows"]==dict(F=5120,S=4688).get(a,0)), "raw route")
                if a in "WC":
                    check(t["event"]==("hit" if a=="C" else "store"), "bank event")
            data.append(r)
        entries = list(bank.glob("*.j641bayer"))
        check(len(entries)==3 and all(e.stat().st_size==73400352 for e in entries), "bank")
        # Write altered copies only, to a different, previously empty folder.
        broken = out/"broken"
        broken.mkdir()
        for state in (1,2,3):
            if state > 1:
                target = broken/entries[0].name
                with entries[0].open("rb") as src, target.open("wb") as dst:
                    b = bytearray(src.read() if state==3 else src.read(512))
                    b[-1] ^= 1
                    dst.write(b)
            r = timed(path,out,"C",broken,refs,"ABC",str(state))
            check(len(r["tags"])==3 and sorted(t["code"] for t in r["tags"]) == [1,1,state],
                  "must fall back")
            data.append(r)
    else:
        check(mode.name=="edit", "mode")
        for a in EDIT:
            data.append(timed(path,out,a,None,refs,"ABC"))
    check(config(path)==cfg and binaries(cfg)==ids,"drift")
    (out/"records.json").write_text(json.dumps(data,allow_nan=False))
    (out/"ids.json").write_text(json.dumps(ids))
    print("PASS",mode.name)


if __name__=="__main__":
    guarded(main)
