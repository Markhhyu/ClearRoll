"""As Shot then manual re-entry. Compare full RGBA16 with, without and across rebuilds."""
from pathlib import Path
import json
import sys
import numpy as np
from motion_probe import cfg_from, Motion, check, count_path
from host_smoke import write_png


def test(cfg, out):
    out.mkdir()
    src=out/"owned.png"
    write_png(str(src),96,64)
    results=[]
    baseline={}
    for fast in [False,True]:
        folder=out/str(int(fast))
        folder.mkdir()
        with Motion(cfg,folder,fast) as h:
            for grain,seed,glare in [(False,0,False),(True,1234,False),(True,0,False),
                                     (False,0,True),(True,0,True)]:
                params=dict(grain_active=grain,grain_seed=seed,glare_active=glare,glare_amount=5.,
                            auto_exposure=True,auto_exposure_method="balanced",scene_latitude_active=False,
                            exposure_compensation_ev=0,overscan_active=False,date_imprint_active=False)
                r=h.call("open",path=str(src),params=params)
                sid=r["session"]
                ev=h.call("solve",session=sid,target="exposure")["solved_params"]["exposure_compensation_ev"]
                check(ev!=0 and all(r["params"][k]==v for k,v in params.items()),"untested case")
                def draw():
                    head,data=h.host.call("render",dict(session=sid,tier="full",format="rgba16",display="srgb"))
                    check(head.get("ok") and len(data)==96*64*8,"wrong RGBA16 result")
                    return np.frombuffer(data,dtype="<u2").astype(np.int32)
                auto=draw()
                h.call("set_params",session=sid,delta=dict(auto_exposure=False,
                       exposure_compensation_ev=0,exposure_baseline_ev=0))
                shot=draw()
                h.call("set_params",session=sid,delta=dict(exposure_baseline_ev=ev))
                manual=draw()
                h.call("close",session=sid)
                key=grain,seed,glare
                expected=baseline.setdefault(key,auto)
                check(not np.array_equal(shot,auto) and np.array_equal(auto,expected),"inactive fixture")
                diff=np.abs(expected-manual)
                results.append(dict(fast=fast,grain=grain,seed=seed,glare=glare,
                                    changed=int(np.count_nonzero(diff)),maximum=int(diff.max())))
                print(results[-1],flush=True)
        check(count_path(h)==(5 if fast else 0),"inactive path")
    (out/"noise.json").write_text(json.dumps(results))
    check(all(x["maximum"]==0 for x in results),"As Shot re-entry mismatch")


if __name__=="__main__":
    test(cfg_from(Path(sys.argv[1])),Path(sys.argv[2]).resolve())
