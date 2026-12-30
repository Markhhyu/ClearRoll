"""Post-hoc falsification. Reopen the worst target; no coordinates or pixels leave this process."""
import json
import numpy as np

from instant_density import read
from instant_host import Photo, guarded, config, check, INPUT, digest, bracket


def main(path, out, oracle):
    cfg = config(path)
    del cfg["host"]
    ref = json.loads((oracle/"marks.json").read_text())
    quality = json.loads((oracle/"quality.json").read_text())
    out.mkdir()
    rows = []
    for p in "ABC":
        idx = max(range(91), key=lambda i:quality[p][i]["peak"])
        ev = INPUT[idx]
        folder = out/p
        folder.mkdir()
        with Photo(cfg, folder, "O") as h:
            def sample(value):
                return np.frombuffer(read(h,value),np.uint8).astype(np.int32)
            h.acquire(p)
            target = sample(ev)
            check(digest(target.astype(np.uint8)) == ref[p][f"H{idx}"]["whole"], "exact")
            for n in (4,32):
                lo,hi,w = bracket(ev,n)
                a,b = sample(lo/n),sample(hi/n)
                interp = (a*(256-w)+b*w+128)//256
                if n==4:
                    check(digest(interp.astype(np.uint8)) == ref[p][f"K{idx}"]["whole"], "NumPy")
                error = np.abs(interp-target)
                outside = np.maximum(np.minimum(a,b)-target, target-np.maximum(a,b))
                rows.append(dict(photo=p, division=n, peak=int(error.max()),
                                 outside=int(max(0,outside.max())),
                                 above8=int((error.reshape(-1,4).max(1)>8).sum())))
            h.acquire(p)
            check(np.array_equal(sample(ev), target), "reopen")
            h.finish()
    (out/"extrema.json").write_text(json.dumps(rows))
    print("PASS independent peak replay", rows)


if __name__ == "__main__":
    guarded(main)
