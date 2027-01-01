"""R-49 transfer. Only runs synthetic requests from plan.py. Replay never launches C++."""
from collections import Counter
from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
from extract import ENGINE, sources
from plan import cases, M, R

HERE = Path(__file__).resolve().parent
REF = HERE.parent/"r49/evidence.json"
PARENT = "a525abc97968137d71922b5718848dad6c28654e08357d86b440911105cf0d4f"


def need(ok,label):
    if not ok:
        raise ValueError(label)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def reference():
    b = REF.read_bytes()
    need(sha(b) == PARENT,"baseline")
    return json.loads(b)


def canon(obj):
    return json.dumps(obj,sort_keys=True,allow_nan=False,separators=(",",":")).encode("ascii")


def packets():
    return b"".join(canon(wire)+b"\n" for wire,_,_ in cases())


def expected(x,ref):
    result = asdict(x)
    result.pop("ev")
    result.pop("short")
    key = x.id+("_short" if x.short else "") if x.id else "off"
    active = int(bool(x.id))
    status = ("off" if x.mode == "off" else "unmatched" if not x.id else
              "short-identity" if x.short else "applied")
    result.update(status=status,calls=active,multiplies=active,length=242 if x.short else 243)
    for name in ("combined","adapt","samples"):
        result[name] = ref[key][name]
    return result


def observation(row,x,handle,ref):
    target = expected(x,ref)
    target["handle"] = handle
    need(set(row) == set(target)|{"readback"},"shape")
    for k,v in target.items():
        if k in ("adapt","combined","samples"):
            a = np.array(row[k])
            need(a.shape == (len(v),) and np.max(abs(a-v)) <= 1e-10,k)
        else:
            need(row[k] == v,k)
    params = row["readback"]
    need(params["film_stock"] == "kodak_vision3_50d" and params["print_stock"] == "kodak_2393"
         and params["camera_ssf_profile"] == x.mode and params["exposure_compensation_ev"] == x.ev
         and params["auto_exposure"] is False,"recipe")
    need(not ({"camera_model_hint","make","model","policy"} & set(params)),"leak")


def verify(rows):
    ref = reference()["result"]["response"]
    plan = cases()
    need(len(rows) == len(plan),"count")
    active = serial = 0
    saved = {}
    pending = {}
    counts = Counter()
    for i,((wire,state,x),row) in enumerate(zip(plan,rows,strict=True),1):
        op = wire["op"]
        need(row["state"] == state, f"{i} {op}: expected {state}, got {row.get('state')}")
        counts[state] += 1
        if op == "queue":
            pending[wire["job"]] = wire["request"]
            need(row["queued"] == wire["request"],"enqueue")
        if op in ("open","export","renew"):
            req = pending.pop(wire["job"]) if op == "export" else wire["request"]
            need(row["request"] == req,"request readback")
            if state == "invalid-params":
                need(row["invalid"] == "camera_ssf_profile","illegal profile")
            if x:
                delta = deepcopy(saved if op == "renew" else req["params"])
                if op == "open" and x.policy == "legacy" and x.hint:
                    delta["camera_model_hint"] = x.hint
                need(row["delta"] == delta,"boundary parameters")
        if x:
            if state != "same-handle":
                serial += 1
            h = active if state == "same-handle" else serial
            obs = row["observed"]
            observation(obs,x,h,ref)
            if state == "installed":
                active = h
            if op in ("upgrade","renew"):
                need(obs["readback"] == saved,"recipe drift")
            if state == "installed":
                saved = obs["readback"]
            counts[obs["status"]] += 1
        else:
            need("observed" not in row,"unexpected computation")
        need(row["foreground"] == active,"lost foreground")
    need(not pending,"drain")
    return dict(sorted(counts.items()))


def identity(build):
    sources()
    baseline = reference()["identity"]
    for name,pin in baseline.items():
        if name.startswith(("profiles/","neutral_","spektrafilm_")):
            need(sha((ENGINE/"resources"/name).read_bytes()) == pin,name)
    paths = [build/"r49t.exe",build/"r49t.map",build/"engine/libspektralab_core.a",
             build/"original.inc",ENGINE/"src/core/camera_ssf.cpp",ENGINE/"src/core/params.cpp",
             ENGINE/"host/session_handlers.hpp",HERE/"transfer.cpp",HERE/"plan.py"]
    hashes = {p.name:sha(p.read_bytes()) for p in paths}
    need(hashes["camera_ssf.cpp"] == baseline["camera_ssf.cpp"],"matcher changed")
    link = (build/"r49t.map").read_bytes()
    for token in (b"match_camera_ssf_from_exif",b"compute_camera_ssf_adaptation",
                  b"read_params",b"apply_delta",b"validate_delta"):
        need(token in link,"binding")
    return hashes


def controls():
    ref = reference()["result"]["response"]
    x = cases()[0][2]
    row = expected(x,ref)
    row.update(handle=1,readback=dict(film_stock="kodak_vision3_50d",print_stock="kodak_2393",
               camera_ssf_profile="auto",exposure_compensation_ev=.25,auto_exposure=False))
    observation(row,x,1,ref)
    a,b = [np.asarray(t).reshape(3,3) for t in (ref[M]["adapt"],ref["base"])]
    bad = [{"combined":v.ravel().tolist()} for v in (a@b,b@a@a,b)]
    bad += [dict(id=R),dict(calls=0),dict(multiplies=2),dict(model=""),dict(hint="old"),
            dict(handle=2),dict(revision="r:1"),dict(policy="legacy"),
            dict(readback={**row["readback"],"camera_model_hint":"stale"})]
    for patch in bad:
        try:
            observation({**row,**patch},x,1,ref)
        except ValueError:
            continue
        raise ValueError("accepted "+str(patch))
    for k,j in ((M,R),(M,"off"),(R,"off")):
        d = abs(np.array(ref[k]["samples"])-ref[j]["samples"]).reshape(-1,3)
        need(d[0].max() < 1e-10 and d[1:].max(1).min() > 1e-8,"vector coverage")
    print("controls",len(bad),"cases",len(cases()),"input",sha(packets()))


def capture(build,root):
    root.mkdir()
    raw = packets()
    before = identity(build)
    (root/"requests.jsonl").write_bytes(raw)
    with (root/"responses.jsonl").open("xb") as f,(root/"stderr").open("xb") as e:
        proc = subprocess.run([build/"r49t.exe",ENGINE/"resources"],cwd=root,input=raw,
                              stdout=f,stderr=e,timeout=10)
    need(proc.returncode == 0 and not (root/"stderr").read_bytes(),"process")
    need(before == identity(build),"build drift")
    output = (root/"responses.jsonl").read_bytes()
    rows = [json.loads(line) for line in output.splitlines()]
    totals = verify(rows)
    # Intern repeated full recipe objects without dropping any readback fields.
    bank = {}
    for row in rows:
        for obj,key in ((row,"delta"),(row.get("observed",{}),"readback")):
            if key in obj:
                h = sha(canon(obj[key]))
                bank[h] = obj[key]
                obj[key] = h
    data = dict(build=before,input=sha(raw),output=sha(output),totals=totals,bank=bank,rows=rows)
    with (root/"evidence.json").open("xb") as f:
        f.write(canon(data)+b"\n")
    print(totals)


def compare(rows):
    """Can a saved parameter map alone select the right identity semantics?"""
    same = []
    switched = []
    # Open, same-handle upgrade, full replacement, export. Source packet
    # numbering is one-based. An expected difference is not a missing sample.
    pairs = [
        ((1,2,3,26),(42,43,44,46)),       # A7 IV
        ((5,6,7,24),(52,53,54,56)),       # A7R II
        ((9,10,11,23),(57,58,59,61)),     # neither field
        ((13,14,15,28),(47,48,49,51)),    # different split of Sony A7 IV
        ((67,68,69,71),(77,78,79,81)),    # off
        ((72,73,74,76),(82,83,84,86)),    # explicit R II
    ]
    for left,right in pairs:
        for i,j in zip(left,right,strict=True):
            x,y = [rows[k-1]["observed"] for k in (i,j)]
            need((x["policy"],y["policy"]) == ("pair-v1","legacy"),"no policy contrast")
            need(all(x[k] == y[k] for k in ("photo","mode","revision","half")),"pair mismatch")
            need(len(x["readback"]) == 150 and x["readback"] == y["readback"],"public parameters")
            changed = x["id"] != y["id"]
            need(changed == (x["combined"] != y["combined"]),"matrix selection")
            (switched if changed else same).append(i)
    print("same public recipe",len(same)+len(switched),"different response",switched)
    need(switched == [3,26,7,24,13,14],"unexpected policy effects")


def negative_replay(rows):
    # Mutate the genuine replies. No rerender and no use of the native selector.
    def corrupt(index,path,value):
        altered = list(rows)
        target = altered[index-1] = deepcopy(rows[index-1])
        for k in path[:-1]:
            target = target[k]
        target[path[-1]] = value
        try:
            verify(altered)
        except ValueError:
            return
        raise ValueError(f"missed mutation {index} {path}")

    for i,k,v in [
        (2,"handle",2), (3,"hint","Sony A7 IV"), (9,"id",R), (13,"id",M),
        (24,"photo","a"), (37,"half",True), (39,"model","A7 IV"), (40,"make","Sony"),
        (44,"id",M), (62,"hint",""), (66,"id",M), (67,"multiplies",1),
        (71,"calls",1), (76,"id",M), (89,"status","applied"), (92,"length",243)]:
        corrupt(i,["observed",k],v)
    corrupt(25,["foreground"],-1)
    corrupt(26,["request","revision"],"r:1")
    corrupt(33,["foreground"],-1)
    corrupt(34,["observed"],rows[0]["observed"])
    corrupt(41,["observed","readback","camera_model_hint"],"leaked")
    corrupt(94,["state"],"exported")
    print("22 altered replies rejected")


def delayed(rows):
    """Counterfactual only. Reuse finished renewals, never execute a new call."""
    def binding(number):
        r = rows[number-1]["observed"]
        return r["photo"],r["revision"],r["handle"]
    # Issuing handle, original completion, slot at hypothetical delivery; a
    # successful retry on the original slot, different photo, older revision,
    # and a reopened copy with the same photo and revision.
    trials = [(2,3,2),(37,39,37),(40,41,40),(2,3,5),(37,39,41),(2,3,37)]
    accepted = []
    for issued,result,live in trials:
        source = binding(issued)
        active = binding(live)
        row = rows[result-1]
        need(row["state"] == "installed" and row["observed"]["photo"] == source[0] and
             row["request"]["revision"] == row["observed"]["revision"],"completion")
        # Only compare the prior binding, not the incoming decode revision:
        # a valid completion is allowed to replace its source revision.
        accepted.append(tuple(source[:n] == active[:n] for n in (1,2,3)))
    need(accepted == [(True,True,True)]*3+[(False,False,False),(True,False,False),
                                            (True,True,False)],"stale admission")
    print("counterfactual photo / prior revision / prior handle",accepted)


def replay(path):
    data = json.loads(path.read_bytes())
    need(data["input"] == sha(packets()),"input")
    for h,v in data["bank"].items():
        need(sha(canon(v)) == h,"corrupt recipe")
    for row in data["rows"]:
        for obj,key in ((row,"delta"),(row.get("observed",{}),"readback")):
            if key in obj:
                obj[key] = data["bank"][obj[key]]
    totals = verify(data["rows"])
    need(totals == data["totals"],"counts")
    compare(data["rows"])
    delayed(data["rows"])
    negative_replay(data["rows"])
    print(totals)


if __name__ == "__main__":
    if sys.argv[1:] == ["controls"]:
        controls()
    elif sys.argv[1:] == ["replay"]:
        replay(HERE/"evidence.json")
    elif len(sys.argv) == 4 and sys.argv[1] == "capture":
        capture(Path(sys.argv[2]).resolve(),Path(sys.argv[3]).resolve())
    else:
        raise SystemExit("controls | replay | capture BUILD NEW_ROOT")
