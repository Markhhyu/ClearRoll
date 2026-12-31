"""W21. One complete two-process comparison per measurement gate."""
import os
from pathlib import Path
import subprocess
import sys
import time


def order(route, action):
    assert route in ("back","fail","readback") and action in ("watch","edit")
    arms = (action,"remaining-"+action)
    return arms if (route=="fail")==(action=="watch") else arms[::-1]


def pair(route, action, lab, seed, image):
    from hold_group import idle
    assert os.name=="nt" and os.environ.get("ORCA_EXPERIMENT_ACTIVE")
    assert image.suffix.lower()==".arw" and __debug__
    for arm in order(route,action):
        quiet = idle()
        stop = time.monotonic()+90
        while quiet<20000 and time.monotonic()<stop:
            time.sleep(1)
            quiet = idle()
        if quiet<20000:
            raise RuntimeError("desktop active")
        print("start",route,arm,quiet,flush=True)
        args = [sys.executable,"-B",str(Path(__file__).with_name("run.py")),str(lab),
                "temp_switch",str(seed),str(image),"--profile","release",
                "--switch","fence-"+route,"--raw-return",arm]
        if subprocess.run(args).returncode:
            raise RuntimeError("invalid trial, stop pair")
        print("complete",route,arm,flush=True)


if __name__=="__main__":
    if not __debug__ or len(sys.argv)!=6:
        raise SystemExit("return_pair.py fail|back|readback watch|edit LAB SEED RAW")
    pair(sys.argv[1],sys.argv[2],*(Path(x).resolve(strict=True) for x in sys.argv[3:]))
