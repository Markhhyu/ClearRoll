"""R-48. Admission, direct cold-process capture and byte identity checks."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
TEST = ROOT/"engine/tests/imaging_next"
sys.path[:0] = [str(TEST/"raw01_monitor"), str(TEST/"raw01d_probe"),
                str(HERE.parent), str(HERE.parent/"r46")]
from print_study import SHA, catalog
from print_head import BLOB, require
from guard import clear_of_known_jobs
from memory_guard import with_memory
from quality_watch import QualityWatch
from resource_watch import owns_gate
from cpu_sensor import sensor

Monitor = with_memory(QualityWatch)

# F: three flat fields, E: slanted edge, D: luminous disk. H=back-reflection, V=veil.
W, H = 2600, 256
SEEDS = (41, 317, 2027)
ORDER = ("F0","F1","F2","F3","F1","Foff","Fplain",
         "E00","E10","E11","E01","E00","Eplain",
         "D01","D11","D10","D00")
PLANES = ("negative","linear")
E = json.loads((HERE.parent/"r46/capture.json").read_bytes())["refs"]["E"]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def identity(build):
    catalog()
    root = build/"engine/resources"
    for key, pin in {**SHA, "spektrafilm_constants.bin": BLOB}.items():
        require(sha((root/key).read_bytes()) == pin, key)
    files = sorted((root/"vulkan").glob("*.spv"))
    require(files, "shader manifest")
    return dict(exe=sha((build/"r48.exe").read_bytes()),
                shaders=sha("".join(f"{p.name}:{sha(p.read_bytes())}" for p in files).encode()),
                scenes={k:sha(chart(k).tobytes()) for k in 'FED'})


def settings(arm):
    if arm.startswith("F"):
        j = 1 if arm == "Fplain" else int(arm[1]) if arm[1].isdigit() else 0
        return SEEDS[j-1 if j else int(arm == "Foff")], int(j > 0), 1, 0, int(arm != "Fplain")
    if arm == "Eplain":
        return SEEDS[0], 0, 1, 1, 0
    return SEEDS[0], 0, int(arm[1]), int(arm[2]), 1


def chart(kind):
    x = np.arange(W)[None,:] - W//2
    y = np.arange(H)[:,None] - H//2
    if kind == "F":
        z = np.broadcast_to(np.where(x < -450,.045,np.where(x < 450,.18,.72)),(H,W))
    elif kind == "E":
        z = np.where(8*x >= y, .72, .045)
    else:
        require(kind == "D", "chart")
        z = np.where(x*x + y*y <= 16, 4., .045)
    return np.repeat(z[:,:,None],3,axis=2).astype("<f4")


def folder(root, i):
    return root/f"{i:02d}-{ORDER[i]}"


def plane(d, k):
    a = np.fromfile(d/k, "<f4").reshape(H,W,3)
    require(np.isfinite(a).all(), k)
    return a


def inspect(d, arm):
    rec = json.loads((d/"record").read_bytes())
    require((d/"scene").read_bytes() == chart(arm[0]).tobytes(), "input")
    rec["hashes"] = {k:sha(plane(d,k).tobytes()) for k in PLANES}
    rec["arm"] = arm
    return rec


def verify(rows, complete=True):
    require(0 < len(rows) <= len(ORDER) and (not complete or len(rows) == len(ORDER)), "count")
    seen = {}
    for row,arm in zip(rows,ORDER):
        seed, grain, back, veil, watch = settings(arm)
        require(row["arm"] == arm and (row["grain"],row["back"],row["veil"]) ==
                (grain,back,veil), "recipe")
        require(row["film"] == "kodak_vision3_50d" and row["paper"] == E["paper"] and
                [0,row["m"],row["y"]] == E["cc"] and row["clump"] == [7.8,6.7,5.7], "stock")
        require(all(row[k] == rows[0][k] for k in ("api","gpu")), "device")
        nodes, hashes = row["nodes"], row["hashes"]
        require(set(hashes) == set(PLANES), "planes")
        require(row["seeds"] == ([seed]*3 if grain and watch else []), "grain seed")
        if watch:
            require("spk_print_expose_develop" in nodes and
                    not any("minilab" in n or n in ("spk_glare_add","spk_print_grain") for n in nodes),
                    "print path")
        else:
            require(not nodes, "proxy")
        if arm in seen:
            require(seen[arm] == row, "repeat")
        if arm in ("Foff","Fplain","Eplain"):
            ref = {"Foff":"F0","Fplain":"F1","Eplain":"E11"}[arm]
            require(hashes == seen[ref]["hashes"], "bypass or proxy")
        if arm in ("F1","F2","F3"):
            for name in ("F0","F1","F2","F3"):
                if name in seen and arm != name:
                    require(all(hashes[k] != seen[name]["hashes"][k] for k in PLANES), "no grain")
        if arm[0] in "ED" and watch:
            for name,other in seen.items():
                if name[0] == arm[0] and name != arm:
                    before = other["hashes"]
                    require((hashes["negative"] == before["negative"]) == (name[1] == arm[1]) and
                            hashes["linear"] != before["linear"], "H/V attribution")
                    require(nodes != other["nodes"], "dispatch unchanged")
        seen[arm] = row


def measure(build, root, gate):
    require(owns_gate(gate) and clear_of_known_jobs(), "ownership")
    root.mkdir()
    start = time.monotonic()
    build_id = identity(build)
    rows = []
    env = {k:v for k,v in os.environ.items() if not k.startswith(("SPK_", "SPEKTRAFILM_"))}
    env["SPEKTRAFILM_VULKAN_PIPELINE_CACHE"] = "off"
    for i, arm in enumerate(ORDER):
        require(time.monotonic()-start < 145 and owns_gate(gate), "budget")
        d = folder(root,i)
        d.mkdir()
        (d/"scene").write_bytes(chart(arm[0]).tobytes())
        cmd = [build/"r48.exe",build/"engine/resources",*map(str, settings(arm))]
        clear = clear_of_known_jobs()
        with sensor() as read, Monitor(d/"monitor", "host", read=read) as mon:
            mon.admit(1024, exclusive=owns_gate(gate), clear=clear)
            with (d/"record").open("xb") as f, subprocess.Popen(
                    cmd, cwd=d, env=env, stdout=f, stdin=subprocess.DEVNULL) as child:
                try:
                    mon.follow(child, lambda: "export", 30)
                finally:
                    if child.poll() is None:
                        child.kill()
                    child.wait(timeout=5)
                empty = lambda: child.poll() is not None and owns_gate(gate)
                mon.drain(empty)
                mon.finish(empty)
        rows.append(inspect(d,arm))
        verify(rows, complete=False)
    verify(rows)
    require(identity(build) == build_id and owns_gate(gate) and time.monotonic()-start < 180,
            "identity or duration")
    (root/"capture.json").write_text(json.dumps(dict(build=build_id,frames=rows),
                                               allow_nan=False), encoding="ascii")


if __name__ == "__main__":
    measure(*(Path(a).resolve() for a in sys.argv[1:]))
