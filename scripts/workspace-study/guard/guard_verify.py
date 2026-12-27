"""Offline verifier for the signed M-Q2 comparison. Only read named synthetic receipts."""

import hashlib
import json
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(Path.cwd() / "scripts/workspace-study/queue"))

import queue_verify as v

ORDER = {"base": "MDR", "disk": "MDR", "sentinel": "MR", "edge": "MR"}
A, B = v.A, v.B
SENDS = ("newer", "away", "back")


def file(path):
    v.plain(path, False)
    data = path.read_bytes()
    return hashlib.sha256(data).hexdigest(), json.loads(
        data.decode(),
        object_pairs_hook=v.distinct,
        parse_constant=v.nonfinite,
        parse_float=Decimal,
    )


def roster(kind):
    if kind in ("base", "disk"):
        return list(v.CASES)
    if kind == "sentinel":
        return ["sentinel"]
    tests = file(HERE / "edge_cases.json")[1]
    v.require(len(set(tests)) == len(tests) == 55, "case count")
    v.require(all(n.isascii() and n.replace("-", "").isalnum() for n in tests), "case names")
    return tests


def expected_edge(arm, name):
    rows = [["start", name]]
    schedules = prints = submits = writes = 0

    def launch(image=A):
        nonlocal submits
        submits += 1
        rows.append(["submit", submits, image])

    def stored(image, values, label="previous"):
        nonlocal writes
        writes += 1
        rows.append(["store", image, *values, label])

    def apply(index, error=False, image=A, tag="previous"):
        nonlocal schedules, prints
        if not error:
            schedules += 1
            prints += 2
            stored(image, [0, 0], tag)
        rows.append(["accepted", index, error, image, *([0, 0, 0, 0, 0] if error else [1, 1, 2, 1, 0])])

    def expired(error, own=False, listeners=0):
        mutations = []
        if own:
            mutations = [["developing", "status"] if name.startswith("pending-") else ["developing"]]
        rows.append(["stale", 1, error, own, mutations, listeners])

    if name.startswith("pre-"):
        prints += 2 if name in ("pre-early", "pre-late", "pre-inflight") else 1
        if name in ("pre-valid", "pre-early", "pre-late", "pre-inflight"):
            launch()
            apply(1)
        else:
            if name == "pre-edit":
                prints += 1
                schedules += 1
                stored(A, v.NEW)
            rows.append(["not-sent", name == "pre-reject"])
    elif name == "receipt":
        schedules += 1
        prints += 1
        stored(A, v.ONE, "none")
        launch()
        apply(1, tag="issued" if arm == "R" else "none")
    else:
        launch()
        if name == "sentinel":
            rows.append(["detected", "busy-and-error"])
        elif name in ("valid", "current-error"):
            apply(1, name == "current-error")
            if name == "current-error":
                launch()
                apply(2)
        elif name.startswith(("other-", "same-")):
            old, new = (value == "err" for value in name.split("-")[-2:])
            if name.startswith("other-"):
                launch(B)
                expired(old, listeners=1)
                apply(2, new, B)
            else:
                rows.append(["lost", "reopen", False])
                launch()
                apply(2, new)
                expired(old)
        else:
            case, state = name.rsplit("-", 1)
            error = state == "err"
            manual = case in ("pending", "drained", "undo", "exposure", "edit-failed", "edit-away")
            if manual:
                count = 2 if case == "undo" else 1
                schedules += count
                prints += count
            if case in ("drained", "edit-failed", "edit-away"):
                stored(A, v.NEW)
            if case in ("failed", "restart", "no-backend", "reopen", "edit-failed"):
                rows.append(["lost", case, case == "no-backend"])
            owns = case in (
                "pending",
                "drained",
                "undo",
                "exposure",
                "batch",
                "conflict",
                "decode",
                "unconfigured",
                "refresh",
            )
            expired(error, owns)
            if case == "pending":
                stored(A, v.NEW)
            if case in ("undo", "exposure"):
                stored(A, v.BASE[A])
            if case == "exposure":
                rows.append(["brightness", Decimal("0.4")])
            if (owns and case not in ("unconfigured", "refresh")) or case == "reopen":
                launch()
                apply(2)
    rows.append(["finish", submits, writes, schedules, prints, 0])
    return {"mode": name, "arm": arm, "logs": rows}


def validate_arm(root, kind, arm, signatures, tally=None):
    location = root / kind
    v.plain(location, True)
    v.plain(location / arm, True)
    names = roster(kind)
    v.require(type(signatures) is dict and set(signatures) == set(names), "roster")
    allowed = {n + ".json" for n in names} | {"generated.json", "report.json"}
    v.require({p.name for p in (location / arm).glob("*.json")} == allowed, "unexpected receipt")
    totals = Counter()
    for name in names:
        path = location / arm / (name + ".json")
        fingerprint, data = file(path)
        v.require(fingerprint == signatures[name], "signature")
        if kind in ("base", "disk"):
            label = v.Trace(data, arm, name).verify()
            if name in SENDS:
                v.require(label == ("late-reset" if kind == "base" else "preserved"), "wrong write")
            elif kind == "disk":
                v.require(v.identical(data, v.read_case(root / "base", arm, name)), "control changed")
            if name == "restart":
                v.require(label == ("direct-invalid" if arm == "R" else "direct-saved"), "old token")
            if tally is not None:
                v.check_mutations(data, arm, name, tally)
            totals["requests"] += data["logs"][-1][1]
            totals["late_reset"] += int(label == "late-reset")
            totals["preserved"] += int(label == "preserved")
        else:
            target = expected_edge(arm, name)
            v.require(v.identical(data, target), "unexpected sequence " + name)
            if tally is not None:
                for i in range(len(data["logs"])):
                    shorter = data["logs"][:i] + data["logs"][i + 1 :]
                    v.require(not v.identical({**data, "logs": shorter}, target), "missing event")
                    tally["edge-omitted"] += 1
                    event = data["logs"][i]
                    substitutions = {
                        "submit": [(2, B if event[-1] == A else A)],
                        "store": [(1, "other"), (4, "missing")],
                        "brightness": [(1, 0)],
                        "stale": [(2, not event[2] if len(event) > 2 else None), (-1, 99)],
                        "accepted": [(1, 99), (2, not event[2] if len(event) > 2 else None)],
                        "lost": [(1, "other")],
                    }
                    for index, value in substitutions.get(event[0], ()):
                        changed = data["logs"].copy()
                        changed[i] = event.copy()
                        changed[i][index] = value
                        v.require(not v.identical({**data, "logs": changed}, target), "changed event")
                        tally["edge-altered"] += 1
                finished = [*data["logs"][:-1], [*data["logs"][-1][:-1], False]]
                v.require(not v.identical({**data, "logs": finished}, target), "listener type")
                tally["edge-finish"] += 1
        totals["cases"] += 1
    return totals


def verify(root, registered, complete):
    v.plain(root, True)
    v.require(root.resolve(strict=True) == root.absolute(), "indirect root")
    seal, registration = file(root / "pinned.json")
    digest, summary = file(root / "complete.json")
    v.require(seal == registered and digest == complete and summary["pin"] == seal, "wrong batch")
    v.require(set(summary) == {"pin", "signatures"} and set(summary["signatures"]) == set(ORDER), "index")
    v.require(registration["order"] == ORDER, "order")
    v.require(registration["tools"]["edge_cases.json"] == file(HERE / "edge_cases.json")[0], "roster drift")
    v.require(
        registration["tools"]["guard_verify.py"] == hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "verifier drift",
    )
    v.require(
        registration["q1_validator"] == hashlib.sha256(Path(v.__file__).read_bytes()).hexdigest(),
        "Q1 verifier drift",
    )
    report = {}
    for kind, arms in ORDER.items():
        bucket = summary["signatures"][kind]
        v.require(set(bucket) == set(arms), "arms")
        tally, total = Counter(), Counter()
        for arm in arms:
            total.update(validate_arm(root, kind, arm, bucket[arm], tally))
        report[kind] = {**total, "mutations": sum(tally.values())}
    print(json.dumps(report, sort_keys=True))
    return report


if __name__ == "__main__":
    v.require(len(sys.argv) == 4, "directory, registration and index digests")
    verify(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
