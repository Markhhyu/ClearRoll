"""Independently check the two trusted, local desktop runs. No image reads or writes."""
import json
import sqlite3
import sys
from copy import deepcopy
from pathlib import Path

COMMON = "complete cancel before dispatch lost same manual undo race".split()
EXTRA = "complete lost undo".split()
STOPS = dict(before=("confirmed", 1), dispatch=("intent", 1), lost=("sidecar", 2),
             undo=("sidecar", 4), transaction=("uncommitted", 1),
             lag=("database", 1), lagrace=("database", 1))
UNCHANGED_C = {"cancel", "before", "dispatch", "transaction", "lag", "lagrace"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def compare_store(folder, arm, case, initial, projected, final):
    if arm == "readonly":
        assert not list(folder.glob("study.*"))
        return
    if arm == "json":
        state = read(folder / "study.json")
    else:
        db = sqlite3.connect((folder / "study.sqlite").as_uri() + "?mode=ro", uri=True)
        try:
            assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            state = json.loads(db.execute("SELECT value FROM operation").fetchone()[0])
            current = {k: (g, json.loads(v)) for k, g, v in db.execute(
                "SELECT photo, generation, value FROM current")}
        finally:
            db.close()
        # A competing writer can leave different contents even with no pending publication.
        wanted = {k: final[k] for k in "BC"}
        if case == "same":
            wanted["C"] = initial["C"]
        if case == "lagrace":
            wanted["C"] = projected["C"]
        if case == "race":
            wanted["B"] = projected["B"]
        assert current == {k: (k + "-" + str(state["rows"][k]["seq"]), v) for k, v in wanted.items()}
    assert state["request"]["batchId"] == case
    for k in "BC":
        row = state["rows"][k]
        assert row["pre"] == initial[k]
        assert row["pending"] == (arm == "sqlite" and k == "C" and case in ("lost", "undo", "lagrace"))
    b = {"manual": 4, "complete": 2, "undo": 2}.get(case, 1)
    c = 0 if case in ("before", "dispatch", "transaction", "cancel", "same") else 1
    if case == "complete" or (case == "undo" and arm == "sqlite"):
        c = 2
    if case == "lost" and arm == "json":
        c = 0
    assert [state["rows"][k]["seq"] for k in "BC"] == [b, c]


def changed(first, last):
    return "".join(k for k in "ABC" if first[k]["receipt"] != last[k]["receipt"])


def audit(folder, seed, arm, case, extra):
    def record(key):
        return read(folder / (key + ".json"))

    frames = []

    def frame(label, expected):
        data = record(label)
        assert set(data) == set("ABC")
        for k in "ABC":
            assert data[k]["photo"] == seed[k]["photo"] and data[k]["raw"] == expected[k], (arm, case, label, k)
        frames.append(data)
        return data

    initial = {k: seed[k]["raw"] for k in "ABC"}
    projected = deepcopy(initial)
    for k in "BC":
        projected[k]["params"].update(printStock="kodak_2393", printBrightnessStops=.75)
    start = frame("stage-start", initial)
    stage = deepcopy(initial if case in ("base", "undo") else projected)
    if case in UNCHANGED_C:
        stage["C"] = initial["C"]
    if case == "race":
        stage["B"]["adjustments"]["exposure"] = .625
    if case in STOPS:
        assert not (folder / "stage-end.json").exists()
        point, writes = STOPS[case]
        if extra:
            point, writes = "unobserved", writes - 1
            assert record("dropped") == dict(id="C", priorAcknowledgments=writes, seenOnDisk=True)
        assert record("interrupt") == dict(point=point, writes=writes)
    else:
        assert not (folder / "interrupt.json").exists()
        frame("stage-end", stage)
        assert record("stage-result")["writes"] == dict(base=0, complete=2, cancel=1, same=2, manual=4, race=3)[case]
    after = frame("recover-start", stage)
    if case not in STOPS:
        assert not changed(frames[-2], after)
    assert changed(start, after) == ("" if case == "base" else "B" if case in UNCHANGED_C else "BC")
    if case in ("race", "same"):
        k = "B" if case == "race" else "C"
        competitor = record("compete")
        assert competitor["id"] == k
        for field in ("raw", "receipt"):
            assert competitor["other"][field] == after[k][field]

    expected = deepcopy(stage)
    if case == "manual":
        for k in "AB":
            expected[k]["params"]["printBrightnessStops"] = .25
    if case == "lag":
        expected["C"] = projected["C"]
    if case == "lagrace":
        expected["C"]["adjustments"]["exposure"] = -.375
    if case == "complete":
        expected = initial
    final = frame("recover-end", expected)
    assert changed(after, final) == dict(complete="BC", manual="AB", lag="C", lagrace="C").get(case, "")
    result = record("recover-result")
    if arm == "readonly":
        assert result["writes"] == 0
    else:
        assert result["duplicateWrites"] == 0
    if case == "complete":
        for label in ("verify-start", "verify-end"):
            assert not changed(final, frame(label, initial))
        assert record("verify-result")["duplicateWrites"] == 0

    # Only enumerate original isolated sidecars. Never open a path supplied by a receipt.
    directory = (folder / "app/data/Sidecars").resolve(strict=True)
    assert directory.is_relative_to(folder.resolve())
    files = {path.resolve(strict=True) for path in directory.glob("*.json")}
    assert len(files) == 3 and all(p.parent == directory for p in files)
    for k in "ABC":
        file = Path(final[k]["token"]["key"])
        assert file in files and read(next(p for p in files if p == file)) == expected[k]
        files.remove(file)
    compare_store(folder, arm, case, initial, projected, expected)
    return len(frames), 3, int(case in STOPS)


def check(root):
    seed = read(root / "seed.json")
    assert len({seed[k]["photo"] for k in "ABC"}) == 3
    assert [seed[k]["raw"]["params"]["printBrightnessStops"] for k in "ABC"] == [.75, 1.25, -.5]
    for extra, name, counts in [(False, "batch1", (81, 66, 11)), (True, "extra1", (24, 18, 4))]:
        cases = [(m, c) for m in ("json", "sqlite") for c in (EXTRA if extra else COMMON)]
        if not extra:
            cases += [("readonly", "base")] + [("sqlite", c) for c in ("transaction", "lag", "lagrace")]
        batch = root / name
        assert {p.name for p in batch.iterdir()} == {m + "-" + c for m, c in cases}
        rows = [audit(batch / (m + "-" + c), seed, m, c, extra) for m, c in cases]
        assert tuple(map(sum, zip(*rows))) == counts
        print(name, len(rows), "scenarios, verified snapshots, files and interruptions", counts)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 2 or not Path(sys.argv[1]).is_absolute():
        raise SystemExit("Run without -O and supply the absolute, trusted local study directory")
    check(Path(sys.argv[1]).resolve(strict=True))
