"""One matched pair per exclusive measurement, no reuse of failed members."""
import os
from pathlib import Path
import subprocess
import sys
import time

ORDER = {"next":("prior","fence"),"fail":("fence","prior"),
         "back":("prior","fence"),"readback":("fence","prior")}


def group(route, lab, seed, image):
    from hold_group import idle

    assert os.name=="nt" and os.environ.get("ORCA_EXPERIMENT_ACTIVE")
    assert image.suffix.lower()==".png"
    for arm in ORDER[route]:
        quiet = idle()
        if arm!=ORDER[route][0] and quiet<20000:
            # Stay inside the same exclusive budget. No second preflight or
            # application launch until the full idle period is available.
            stop = time.monotonic()+60
            while quiet<20000 and time.monotonic()<stop:
                time.sleep(1)
                quiet = idle()
        if quiet < 20000:
            raise RuntimeError("desktop not idle")
        name = arm+"-"+route
        print("start",name,quiet,flush=True)
        args = [sys.executable,"-B",str(Path(__file__).with_name("run.py")),str(lab),
                "temp_switch",str(seed),str(image),"--profile","release","--switch",name]
        subprocess.run(args,check=True)
        print("complete",name,flush=True)


if __name__=="__main__":
    if not __debug__ or len(sys.argv)!=5:
        raise SystemExit("switch_group.py next|fail|back|readback LAB SEED IMAGE")
    group(sys.argv[1],*(Path(p).resolve(strict=True) for p in sys.argv[2:]))
