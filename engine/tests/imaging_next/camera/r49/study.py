"""R-49, one synthetic CPU batch. No raw decoder, GPU or user input."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[3]
sys.path[:0] = [str(HERE.parent),str(ENGINE.parent/"scripts/v5-quality")]
from c1_cases import HINTS, LEGACY, WANTED, M4, R2
from print_head import BLOB, require
from print_study import SHA, catalog

# Exact assertions, not inferred from the selector being evaluated.
EXTRA = (
    ("sOnY","ilce-7m4",M4,M4),
    ("SONY","ilce-7rm2",R2,R2),
    ("Other","ILCE-7RM2","",R2),
    ("","ILCE-7M4","",M4),
    ("Sony","ILCE-7M4 ","",M4),
    ("Sony"," A7 IV","",M4),
    (" Sony","A7 IV","",M4),
    ("Sony","ILCE-7RM2X","",R2),
    ("Sony","ILCE-7M4 ILCE-7RM2","",R2),
    ("Sony","A7  IV","",M4),
)
SAMPLES = np.array([[.18]*3,[1,0,0],[0,1,0],[0,0,1],[.52,.23,.09]])
ARMS = ("legacy","flat","pair")


def table():
    # Input bytes, intended response and three independent predictions.
    cases = []
    def add(m,d,h,want,old,flat):
        data = dict(make=m,model=d,hint=h,legacy=old,flat=flat,pair=want)
        cases.append((data,want))
    for h,want,old in zip(HINTS,WANTED,LEGACY,strict=True):
        m,_,d = h.partition(" ")
        add(m,d,h,want,old,want)
    for i in (4,6):
        h = HINTS[i]
        for j,c in enumerate(h):
            if c == " " and j != h.index(" "):
                add(h[:j],h[j+1:],h,"",M4,M4)
    for m,d,want,old in EXTRA:
        add(m,d,m+" "+d,want,old,want)
    require(len(cases) == 35,"registration")
    return cases


def inputs():
    return json.dumps([dict(make=r["make"],model=r["model"]) for r,_ in table()],
                      separators=(",",":")).encode("ascii")


def evaluate(rows):
    cases = table()
    require(len(rows) == len(cases),"row count")
    for i,(row,(expected,_)) in enumerate(zip(rows,cases,strict=True)):
        require(row == expected,f"identity row {i+1}")
    require(rows[1] == rows[20], "repeat")
    results = {}
    for name,span in (("original",range(20)),("collision",range(21,25)),("extra",range(25,35))):
        results[name] = {k:[i+1 for i in span if rows[i][k] != cases[i][1]] for k in ARMS}
    for i in range(21,25):
        j = 4 if i == 21 else 6
        require(rows[i]["hint"] == rows[j]["hint"] and rows[i]["pair"] != rows[j]["pair"],
                "same text, different identity")
    return results


def response(r):
    require((r["film"],r["light"],r["space"]) == ("kodak_vision3_50d","D55","ProPhoto RGB"),
            "setup")
    s = np.asarray(r["sensitivity"],dtype=float)
    require(s.shape == (243,) and np.isfinite(s).all() and s.max() > 0,"sensitivity")
    require("unknown" in r["unknown"],"invalid id")
    b = np.array(r["base"]).reshape(3,3)
    samples, controls = {}, {}
    for key in ("off",M4,R2,M4+"_short",R2+"_short"):
        a = np.array(r[key]["adapt"]).reshape(3,3)
        m = np.array(r[key]["combined"]).reshape(3,3)
        v = np.array(r[key]["samples"]).reshape(-1,3)
        require(v.shape == SAMPLES.shape and np.max(abs(m-b@a)) < 1e-10 and
                np.max(abs(v-SAMPLES@m.T)) < 1e-10,"orientation")
        require(np.max(abs(a.sum(1)-1)) <= 1e-10 and
                np.max(abs(v[0]-b@SAMPLES[0])) <= 1e-10,"grey")
        if key == "off" or key.endswith("_short"):
            require(np.array_equal(a,np.eye(3)) and np.array_equal(m,b),"expected identity")
        else:
            controls[key] = [float(np.max(abs(m-other))) for other in (a@b,m@a)]
        samples[key] = v
    return dict(wrong_order_and_double=controls,
                differences={f"{k}-{j}":np.max(abs(samples[k]-samples[j]),axis=1).tolist()
                             for k,j in ((M4,"off"),(R2,"off"),(M4,R2))})


def sha(data):
    return hashlib.sha256(data).hexdigest()


def identity(build):
    catalog()
    pins = {ENGINE/"src/core/camera_ssf.cpp":
            "c63d4c97fcfb4cafbcc3c3526e31526277d5ba1575faa07f6c3d3cc67245a4a6",
            HERE.parent/"c1_cases.py":
            "d073eab8303d669d9de6fcc1962b39f30456bc3698344539583df0e738cbe242",
            ENGINE/"resources/spektrafilm_constants.bin": BLOB}
    for path,pin in pins.items():
        require(sha(path.read_bytes()) == pin,path.name)
    files = [HERE/"identity.cpp",build/"r49.exe",build/"engine/libspektralab_core.a",
             build/"r49.map",ENGINE/"src/core/camera_ssf.hpp", *pins]
    link = (build/"r49.map").read_bytes()
    for token in (b"libspektralab_core.a(camera_ssf.cpp.obj)",b"match_camera_ssf_from_exif",
                  b"compute_camera_ssf_adaptation"):
        require(token in link,"link")
    return {**{p.name:sha(p.read_bytes()) for p in files},**SHA,"input":sha(inputs())}


def run(build,root):
    root.mkdir()
    before = identity(build)
    raw = inputs()
    (root/"input.json").write_bytes(raw)
    with (root/"result.json").open("xb") as out,(root/"stderr").open("xb") as err:
        child = subprocess.run([build/"r49.exe",ENGINE/"resources"],input=raw,stdout=out,
                               stderr=err,cwd=root,timeout=5)
    require(child.returncode == 0 and not (root/"stderr").read_bytes(),"process")
    raw_output = (root/"result.json").read_bytes()
    result = json.loads(raw_output)
    require(before == identity(build),"build changed")
    data = dict(identity=before,output=sha(raw_output),result=result)
    review(data)
    with (root/"evidence.json").open("x",encoding="ascii",newline="\n") as f:
        json.dump(data,f,indent=2,allow_nan=False)
        f.write("\n")


def review(data):
    require(data["identity"]["input"] == sha(inputs()),"fixture")
    print(evaluate(data["result"]["rows"]))
    metrics = response(data["result"]["response"])
    for k,v in metrics.items():
        print(k,v)
    require(all(min(v[1:]) > 1e-8 for v in metrics["differences"].values()) and
            all(min(v) > 1e-8 for v in metrics["wrong_order_and_double"].values()),
            "full responses or order not distinguishable")


if __name__ == "__main__":
    if len(sys.argv) == 3:
        run(*(Path(x).resolve() for x in sys.argv[1:]))
    else:
        review(json.loads(Path(sys.argv[1]).read_bytes()))
