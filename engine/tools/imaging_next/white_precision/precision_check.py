"""Cross-check the archived #421 controls and the independently acquired arrays."""
from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path
import sys

from precision_cases import I, LATE, extend, verify_compression

HERE = Path(__file__).resolve().parent
PREVIOUS = HERE.parent / "white_key"
# Use the sibling's pinned helpers without claiming the unrelated catalog_native.study name.
original = sys.path[:]
try:
    sys.path.insert(0, str(PREVIOUS))
    import histories
    import key_check
    from route import digest, load, local, need, parse, regular, save
    spec = importlib.util.spec_from_file_location("white_key_study", PREVIOUS / "study.py")
    prior = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prior)
finally:
    sys.path[:] = original

ARCHIVE = "c65224e66853d8ce8bdc386b252159411685067ca1bb43eca465c4729a8747b2"
BUILD = "c2bae3b97a4457dea47d8e1c3e4d741835dabc042ae2d31fe2ee1e7d882713ed"
WARM = "3bde569ba1a1f27636586eaa3bf550085e3e9fc6fb8d7bad512f505d51e6e489"
TABLES = {
    "I": "76e18be66c493fa457938aa90b270160ed0585532576dd16a09a23c6495c2e69",
    "J": "2d67d91281705faafe985439cf65b8070412116277f3cac7b9d9ff85c5302941",
}
DYNAMIC = {"alive", "owners", "hits", "misses", "slots", "actual_error", "actual_ok"}
PROBE = {"knee_bits", "algorithm_hex", "algorithm_size"}
SPEC = {"knee", "knee_key", "knee_text", "compress", "algorithm", "token"}


def audit(key):
    files = ["build.json", "plan.json", "summary.json", "fields/setup_cache.cpp", "fields/summary.json"]
    for case in histories.schedule():
        files.extend("fields/" + case["id"] + "/" + name for name in
                     ("case.json", "receipt.json", "stdout.jsonl", "result.json", "stderr.log"))
    store = local(key / "store")
    files.extend("store/" + path.name for path in store.iterdir())
    total = hashlib.sha256()
    for name in sorted(files):
        path = local(key / name)
        if name.endswith("/stderr.log"):
            need(path.is_file() and path.stat().st_size == 0, "old stderr")
        else:
            regular(path)
        sha = digest(path)
        if name.startswith("store/"):
            need(path.name == sha, "archived raw bytes")
        total.update(name.encode() + b"\0" + bytes.fromhex(sha))
    need(len(files) == 188 and total.hexdigest() == ARCHIVE and
         digest(key / "build.json") == BUILD, "archive identity")
    need(histories.schedule() == load(key / "plan.json")["cases"], "old order")
    return load(key / "build.json")


def matrix(plan):
    cases = extend(plan["cases"])
    need(len(cases) == 42 and sum(len(c["steps"]) for c in cases) == 153, "case count")
    return {"baseline": ARCHIVE, "mainline": plan["mainline"], "cases": cases}


def expected_spec(spec, reference):
    if "probe" in spec:
        return spec["probe"]
    if spec["mode"].startswith("knee"):
        return {"active": True, "algorithm": "xy", "knee": [*I[:2], LATE[spec["token"][1]]]}
    return {"active": reference["compress"], "algorithm": "xy", "knee": [0, 1, 6]}


def archive_rows(key, case, extended):
    old = key / "fields" / ("knee" if extended else case["id"])
    refs = [parse(line) for line in (old / "stdout.jsonl").read_bytes().splitlines()]
    files = [r["files"] for r in load(old / "result.json")]
    if extended:
        return [(refs[0], files[0])] * len(case["steps"])
    need(load(old / "case.json") == case, "archived inputs")
    return list(zip(refs, files, strict=True))


def cross_check(row, spec, old, arm, case):
    extended = case["group"] == "compression"
    omitted = DYNAMIC | SPEC if extended else (DYNAMIC if arm == "precise" and case["id"] == "knee" else set())
    need(set(row) == set(old) | PROBE and row["token"] == spec["token"] and
         row["root"] == spec["root"] and all(row[k] == v for k, v in old.items() if k not in omitted),
         "non-intervention drift")
    verify_compression(row, expected_spec(spec, old))
    if not extended:
        return
    need(row["actual_ok"] is True and row["target_ok"] is True and not row["actual_error"],
         "injected case failed")


def model_row(arm, row, files):
    # The fields model groups by the driver's 63-byte C string. Replace just
    # that component by an independent tuple for the new model.
    observed = dict(row)
    if arm == "precise":
        observed["knee_key"] = (bytes.fromhex(row["algorithm_hex"]), tuple(row["knee_bits"]))
    return key_check.model_key("fields", observed, files)


def record_verdict(record, hit, arm, case):
    if record["actual"] is None:
        need(record["target"] is None and not hit, "unexpected failure")
        return "error"
    if record["actual"] == record["target"]:
        return "reuse" if hit else "build"
    need(arm == "fields" and hit and case["id"] in ("knee", "JIJ", "IRI", "RIR", "IJKLIMIJ"),
         "unexpected stale table")
    return "wrong_table"


def trajectory(name, arm, rows, records):
    outcomes = [r["verdict"] for r in records]
    if name in ("knee", "JIJ"):
        expected = (["build", "wrong_table", "reuse"] if arm == "fields" else
                    ["build", "build", "reuse"])
        need(outcomes == expected, "I/J reversal")
        if arm == "fields":
            d = records[1]["to_target"]
            need((d["elements"], d["points"], d["first"], d["peak_index"]) ==
                 (81406, 29061, 576, 6318), "wrong old difference")
    if name == "IJKLIMIJ":
        need(len({r["knee_key"] for r in rows}) == 1, "LRU collision")
        indices = [next((j for j, same in enumerate(r["owners"]) if same), i)
                   for i, r in enumerate(rows)]
        need(indices == ([0, 1, 2, 3, 0, 5, 0, 7] if arm == "precise" else [0]*8), "LRU ownership")
    elif name in ("IPI", "PIP", "IQI", "QIQ", "IRI", "RIR", "nullbyte", "prefix", "zero", "offknee"):
        shared = name == "offknee" or arm == "fields" and name in ("IRI", "RIR", "nullbyte", "prefix")
        need(rows[1]["owners"] == [shared] and rows[2]["owners"][0], "second or return identity")
        if name in ("nullbyte", "prefix", "zero", "offknee"):
            need(len({r["files"]["target"] for r in records}) == 1, "expected identical tables")
    return outcomes


def check(folder, key, arm, case, stable):
    root = folder / arm / case["id"]
    store = folder / "store"
    extended = case["group"] == "compression"
    old = archive_rows(key, case, extended)
    rows = [parse(line) for line in regular(root / "stdout.jsonl").read_bytes().splitlines()]
    need(load(root / "case.json") == case, "changed case")
    model = key_check.Model()
    records = []
    steps = zip(case["steps"], rows, old, strict=True)
    for i, (spec, row, (reference, archive)) in enumerate(steps):
        cross_check(row, spec, reference, arm, case)
        if not extended:
            key_check.controls(folder, spec, row)
        files = {}
        for kind, count in key_check.SIZES.items():
            path = root / f"{i}.{kind}"
            if row.get(kind + "_ok", True):
                files[kind] = key_check.retain(store, path, count)
            else:
                need(not path.exists(), "unexpected raw array")
                files[kind] = None
            if kind in ("sensitivity", "light") or not extended and (
                    kind == "target" or arm == "fields" or case["id"] != "knee"):
                need(files[kind] == archive[kind], "raw archive mismatch")
        if extended or case["id"] == "knee":
            if spec["token"] in ("OI", "OJ"):
                need(files["target"] == TABLES[spec["token"][1]], "anchored cold table")
            identity = (row["compress"], row["algorithm_hex"], tuple(row["knee_bits"]))
            need(stable.setdefault(identity, files["target"]) == files["target"], "cold drift")

        observed, returned = model.advance(model_row(arm, row, files), files["target"])
        for field, expected in observed.items():
            actual = row[field]
            need(type(actual) is type(expected) and actual == expected, field + " drift")
            if isinstance(expected, list):
                need(all(type(v) is bool for v in actual), "invalid owner flag")
        need(files["actual"] == returned, "wrong owner bytes")
        verdict = record_verdict(files, any(row["owners"]), arm, case)
        delta = None
        if files["actual"] is not None and files["target"] is not None:
            delta = key_check.difference((store / files["actual"]).read_bytes(),
                                         (store / files["target"]).read_bytes())
        record = {"token": spec["token"], "files": files, "uses_light": key_check.dependency(row),
                  "verdict": verdict, "to_target": delta}
        records.append(record)
        save(root / f"{i}.json", record)
    if not extended:
        key_check.verify_group(case, "fields", records, rows)
    outcomes = trajectory(case["id"], arm, rows, records)
    save(root / "result.json", records)
    return outcomes
