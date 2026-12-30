"""Fresh snapshot oracles. Never substitute playback for an in-run host response."""
import json
from pathlib import Path
import sys

from stream_host import Engine, check, CROP, LOOK, digest, tiff
from stream_run import POST, FILM, PRINT

def reference(cfg, out):
    out.mkdir()
    initial = dict(LOOK, exposure_baseline_ev=.25,print_exposure=PRINT)
    crop = dict(initial, preview_long_edge=2400)
    end = dict(crop, exposure_baseline_ev=FILM)
    checks = {}
    with Engine(cfg,out) as h:
        for name,photo,params,ev,geometry in [
                ("open","A",LOOK,0,{}), ("film","A",initial,0,{}),
                ("geometry","A",crop,0,CROP), ("grade","A",crop,-.2,CROP),
                ("post-release","A",crop,POST,CROP), ("film-release","A",end,POST,CROP),
                ("switch-B","B",LOOK,.2,{}), ("switch-C","C",LOOK,-.2,{}),
                ("switch-A","A",end,POST,CROP)]:
            h.open(photo,params)
            for label,tier in [(name,"live")] + ([("precise-"+photo,"full")] if name.startswith("switch") else []):
                slot=h.render(ev,geometry,tier)["slot"]
                checks[label]=digest(h.snapshot(slot))
                h.release(slot)
        checks["finish"]=checks["precise-A"]
        for photo in "ABC":
            checks["rapid-"+photo]=checks["switch-"+photo]
        h.open("A",end)
        slot=h.render(.125,CROP)["slot"]
        checks["rapid-A"]=digest(h.snapshot(slot))
        h.release(slot)
        dest=out/"reference.tif"
        h.export(dest,POST,True)
        writer=tiff(dest)
        # Check that a different post EV actually reaches the full-size output.
        alt=out/"other-grade.tif"
        h.export(alt,-.5,True)
        check(tiff(alt)!=writer,"export did not respond to grade")
    (out/"reference.json").write_text(json.dumps(dict(checks=checks,output=writer)))
    print("Fresh sessions, independent TIFF16 and grade sensitivity OK")


if __name__=="__main__":
    reference(json.loads(Path(sys.argv[1]).read_text()),Path(sys.argv[2]).resolve())
