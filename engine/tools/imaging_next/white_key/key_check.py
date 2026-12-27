"""An independent small LRU model, effective controls and exact byte comparisons."""
from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
import hashlib

import numpy as np

from histories import SURFACE, WINDOW
from route import digest, load, need, parse, regular, save
from frame_wire import require_params

SIZES = {"actual": 110592, "target": 110592, "sensitivity": 243, "light": 81}


def difference(actual, target):
    a, b = (np.frombuffer(data, dtype="<f8") for data in (actual, target))
    need(a.size == b.size and a.size and a.size % 3 == 0 and
         np.isfinite(a).all() and np.isfinite(b).all(), "comparison")
    changed = a.view("<u8") != b.view("<u8")
    delta = np.abs(a-b)
    return {"elements": int(changed.sum()), "points": int(changed.reshape(-1, 3).any(axis=1).sum()),
            "first": int(changed.argmax()) if changed.any() else None,
            "peak_index": int(delta.argmax()) if changed.any() else None,
            "mean": float(delta.mean()), "p95": float(np.percentile(delta, 95)),
            "peak": float(delta.max())}


def retain(store: Path, src: Path, count: int):
    data = regular(src).read_bytes()
    need(len(data) == count*8 and np.isfinite(np.frombuffer(data, dtype="<f8")).all(), "raw array")
    name = hashlib.sha256(data).hexdigest()
    path = store / name
    if not path.exists():
        with path.open("xb") as blob:
            blob.write(data)
    need(regular(path).read_bytes() == data, "content store")
    # Only the redundant scratch file created by this case. Never a source or archive input.
    need(src.resolve().is_relative_to(store.parent.resolve()) and src != path, "scratch path")
    src.unlink()
    return name


def dependency(row):
    return (row["compress"] or row["f4"][0] > 0 or
            row["window"] and bool(row["window_values"]) or row["surface"] and row["rows"] == 3)


def model_key(arm, row, files):
    # Model equality classes for the bounded inputs, never compute the engine's hash.
    window, surface = tuple(row["window_values"]), tuple(row["surface_values"])
    shapes = tuple(v for v in (window, surface) if v)
    if arm == "fields":
        shapes = (window, surface, row["rows"], row["cols"])
    light = None
    if arm == "name":
        light = row["white"]
    elif arm != "base" and dependency(row):
        light = files["light"] or "unresolved"
    f4 = tuple(row["f4"])
    return (row["stock"], files["sensitivity"], row["window"], row["surface"], row["blur"],
            row["knee_key"] if row["compress"] else None, shapes,
            (f4[0], f4[1], f4[3], f4[4]) if f4[0] else (), light)


class Model:
    def __init__(self):
        self.cache = OrderedDict()
        self.owners = []
        self.hits = 0
        self.misses = 0

    def advance(self, key, correct):
        alive = [owner is not None and owner in self.cache.values() for owner in self.owners]
        if key in self.cache:
            self.hits += 1
            obj = self.cache.pop(key)
        else:
            self.misses += 1
            obj = (len(self.owners), correct) if correct is not None else None
        if obj is not None:
            self.cache[key] = obj
            if len(self.cache) > 4:
                self.cache.popitem(last=False)
        owners = [obj is not None and owner == obj for owner in self.owners]
        self.owners.append(obj)
        return {"hits": self.hits, "misses": self.misses, "slots": len(self.cache),
                "owners": owners, "alive": alive}, obj[1] if obj else None


def controls(folder, spec, row):
    need(all(row[k] == spec[k] for k in ("token", "stock", "white", "root")), "effective route")
    params = row["params"]
    need(params["film_stock"] == spec["stock"] and params["print_stock"] == "kodak_2383",
         "stock pair")
    if spec["role"] == "O":
        require_params(params, spec["stock"])
    source = load(folder / spec["root"] / (spec["stock"] + ".json"))
    data = source["data"]
    shape = data.get(SURFACE, [])
    need(row["window_values"] == data.get(WINDOW, []) and
         row["surface_values"] == [x for r in shape for x in r] and
         (row["rows"], row["cols"]) == (len(shape), len(shape[0]) if shape else 0), "shape")
    mode = spec["mode"]
    ordinary = mode in ("normal", "knee1", "knee2")
    flags = (ordinary or mode in ("window", "empty"), mode in ("surface", "inactive", "shape"),
             ordinary or mode in ("compression", "shape"), mode == "fourth")
    need((row["window"], row["surface"], row["compress"], row["f4"][0] > 0) == flags and
         row["blur"] == 0 and row["algorithm"] == "xy", "intended activation")
    fourth = "auto" if ordinary or mode == "automatic" else ("on" if mode == "fourth" else "off")
    knee = ([0.00012345678901234567, 0.98765432101234567,
             6.12345678901211 if mode == "knee1" else 6.12345678901219]
            if mode in ("knee1", "knee2") else [0, 1, 6])
    need(row["fourth"] == fourth and row["knee"] == knee and
         row["knee_text"] == "|cxy," + ",".join(format(x, ".17g") for x in knee) and
         row["knee_key"] == row["knee_text"][:63], "key inputs")
    valid = spec["white"] != "D99"
    need(row["light_ok"] is valid and row["target_ok"] is (valid or not dependency(row)), "status")
    for label in ("light", "actual", "target"):
        ok, error = row[label + "_ok"], row[label + "_error"]
        need(type(ok) is bool and (error == "" if ok else
             error == row["light_error"] and "no baked illuminant 'D99'" in error), "error path")


def verdict(case, arm, index, refs, hit):
    if refs["actual"] == refs["target"]:
        if refs["actual"] is None:
            need(not hit, "failure cannot hit")
            return "error"
        return "reuse" if hit else "build"
    group = case["group"]
    allowed = (arm == "base" and group in ("main", "active", "pairs", "unknown", "lru")
               or group == "fields" and arm != "fields" and index == 1
               or group == "precision" and index == 1)
    need(allowed and hit and refs["actual"] is not None, "unexpected wrong table")
    return "masked_error" if refs["target"] is None else "wrong_table"


def verify_group(case, arm, records, rows):
    group, name = case["group"], case["id"]
    files = [x["files"] for x in records]
    if group in ("active", "independent"):
        need(all(dependency(row) == (group == "active") for row in rows), "dependency")
        if group == "independent":
            need(len({r["target"] for r in files}) == 1, "independent tables changed")
    if group == "pairs":
        equivalent = name != "pair4"
        need((files[0]["light"] == files[1]["light"]) == equivalent and
             (files[0]["target"] == files[1]["target"]) == equivalent, "pair")
    if group == "fields":
        need(files[0]["target"] != files[1]["target"] and files[0]["light"] == files[1]["light"]
             and files[0]["sensitivity"] == files[1]["sensitivity"] and
             records[1]["verdict"] == ("build" if arm == "fields" else "wrong_table") and
             records[2]["verdict"] == "reuse", "field attribution")
    if group == "lru" and name != "full_unknown":
        need(len({x["light"] for x in files}) == 5, "LRU lights")
        if name != "lru_lights" or arm != "base":
            need([x["verdict"] for x in records] == ["build"]*4 + ["reuse", "build"]*2, "LRU")
    if name == "full_unknown":
        need([x["verdict"] for x in records] == ["build"]*4 + ["error", "reuse"], "failed eviction")
    if group == "precision":
        need(rows[0]["knee_text"] != rows[1]["knee_text"] and
             rows[0]["knee_key"] == rows[1]["knee_key"], "truncation")


def check(folder, plan, arm, case, stable):
    root = folder / arm / case["id"]
    store = folder / "store"
    rows = [parse(raw) for raw in regular(root / "stdout.jsonl").read_bytes().splitlines()]
    need(len(rows) == len(case["steps"]) and load(root / "case.json") == case, "step count")
    model = Model()
    records = []
    for i, (spec, row) in enumerate(zip(case["steps"], rows)):
        controls(folder, spec, row)
        files = {}
        for kind, length in SIZES.items():
            path = root / f"{i}.{kind}"
            if not row.get(kind + "_ok", True):
                need(not path.exists(), "unexpected array")
                files[kind] = None
            else:
                files[kind] = retain(store, path, length)
        key = model_key(arm, row, files)
        observation, expected = model.advance(key, files["target"])
        for field, value in observation.items():
            got = row[field]
            if isinstance(value, list):
                need(isinstance(got, list) and all(type(x) is bool for x in got), "owner types")
            need(type(got) is type(value) and got == value, field + " drift")
        need(files["actual"] == expected, "returned bytes disagree with owner and LRU")
        outcome = verdict(case, arm, i, files, any(row["owners"]))
        anchor = (spec["root"], spec["mode"], spec["role"])
        current = (row["params"], files["light"], files["target"], files["sensitivity"],
                   row["target_error"], row["f4"], row["knee"])
        need(stable.setdefault(anchor, current) == current, "cross-arm or repeated control drift")
        if case["group"] == "main":
            old = plan["anchors"][case["id"]]
            reference = old[i] if i < len(old) else old[0]
            need(all(files[k] == reference[k] for k in ("target", "sensitivity")), "old control")
            need(files["actual"] == (reference["actual"] if arm == "base" else reference["target"]),
                 "old history")
        delta = None
        if files["actual"] and files["target"]:
            delta = difference((store / files["actual"]).read_bytes(), (store / files["target"]).read_bytes())
        records.append({"token": row["token"], "files": files, "uses_light": dependency(row),
                        "verdict": outcome, "to_target": delta})
        save(root / f"{i}.json", records[-1])
    verify_group(case, arm, records, rows)
    save(root / "result.json", records)
    return [r["verdict"] for r in records]
