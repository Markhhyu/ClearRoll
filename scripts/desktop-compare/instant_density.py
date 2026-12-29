"""Off-clock quality falsification only. Never choose or change the timed grid."""
import json
from time import perf_counter as now

from instant_host import Photo, guarded, config, INPUT, check, digest, elapsed, FRAME
from exact_host import acceptable


def read(h, ev):
    h.update(ev, 2400, False)
    f = h.frame()
    result = h.snapshot(f["slot"])
    h.release(f["slot"])
    return result


def main(path, out, oracle):
    cfg = config(path)
    test = dict(cfg)
    del cfg["host"]
    marks = json.loads(oracle.read_text())
    out.mkdir()
    result = {}
    for p in "ABC":
        folder = out/p
        folder.mkdir()
        # Establish all exact frames and anchors on the optimized host too,
        # including B and C, before comparing grid densities on the oracle.
        alt = out/(p+"-check")
        alt.mkdir()
        with Photo(test, alt, "P") as h:
            h.acquire(p)
            for i,ev in enumerate(INPUT):
                check(digest(read(h, ev)) == marks[p][f"H{i}"]["whole"], "native replay")
            for i in range(-4,5):
                check(digest(read(h, i/4)) == marks[p][f"G{i}"]["whole"], "grid replay")
            h.finish()
        check(h.host.stderr.count("P527 print constants") == 99, "exact reuse")
        with Photo(cfg, folder, "O") as h:
            h.acquire(p)
            exact = [read(h, ev) for ev in INPUT]
            check(all(digest(data)==marks[p][f"H{i}"]["whole"] for i,data in enumerate(exact)),
                  "reference replay")
            for n in (4,8,16,32):
                h.acquire(p)
                t = now()
                planes = {i: read(h, i/n) for i in range(-n,n+1)}
                cost = elapsed(t)
                errors = []
                for i,ev in enumerate(INPUT):
                    actual = h.blend(planes, ev, n)
                    data = h.snapshot(actual["slot"])
                    h.release(actual["slot"])
                    if n==4:
                        check(digest(data)==marks[p][f"K{i}"]["whole"], "blend mismatch")
                    errors.append(h.errors(exact[i], data))
                stats = {k:max(e[k] for e in errors) for k in errors[0]}
                stats.update(over=sum(not acceptable(e) for e in errors),
                             prep=cost, mib=len(planes)*FRAME/2**20)
                result[p+str(n)] = stats
                print(p,n,stats["over"],stats["peak"],flush=True)
                del planes
            del exact
            h.finish()
    (out/"density.json").write_text(json.dumps(result))


if __name__ == "__main__":
    guarded(main)
