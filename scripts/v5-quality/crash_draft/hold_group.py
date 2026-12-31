"""Use one experiment_gate.py --kind measure per full group. Windows only."""
import ctypes as c
import json
import os
from pathlib import Path
import subprocess
import sys

from drag_report import complete


def idle():
    # LASTINPUTINFO, unsigned tick difference including wraparound.
    info = (c.c_uint32*2)(8,0)
    assert c.windll.user32.GetLastInputInfo(c.byref(info))
    return (c.windll.kernel32.GetTickCount()-info[1]) % 2**32


def group(name, lab, seed, image):
    assert os.name=="nt" and os.environ.get("ORCA_EXPERIMENT_ACTIVE")
    assert (name=="raw")== (image.suffix.lower()==".arw")
    if name!="raw":
        assert image.suffix.lower()==".png"
    policies = {"timing":"ABBA","pixels":"AB","raw":"ABBA"}[name]
    test = "pixels" if name=="pixels" else "time"
    label = ("raw" if name=="raw" else "win")+"-refresh_eager_"+test+"-"
    for i,arm in enumerate(policies,1):
        policy = "plain" if arm=="A" else "hold"
        before = set(lab.glob(label+"*"))
        quiet = idle()
        if quiet<20000:
            raise RuntimeError("desktop input detected before launch")
        print("start",i,policy,quiet,flush=True)
        args = [sys.executable,"-B",str(Path(__file__).with_name("run.py")),str(lab),
                "refresh_eager_"+test,str(seed),str(image),"--profile","release",
                "--gap","full","--drag",policy]
        if name!="raw":
            args.extend(["--race","late"])
        if subprocess.run(args).returncode:
            raise RuntimeError("launch failed")
        home, = set(lab.glob(label+"*"))-before
        data = json.loads((home/"metrics.json").read_text(encoding="utf8"))
        complete(data)
        print("complete",i,policy,flush=True)


if __name__=="__main__":
    if not __debug__ or len(sys.argv)!=5:
        raise SystemExit("hold_group.py timing|pixels|raw LAB SEED IMAGE")
    group(sys.argv[1],*(Path(p).resolve(strict=True) for p in sys.argv[2:]))
