"""Independent M-Q1 receipt validator. Read only the 27 named synthetic receipts."""

import json
import stat
import sys
from collections import Counter
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

ARMS = ("M", "D", "R")
CASES = ("normal", "rejected", "newer", "away-control", "away", "back", "first", "drop", "restart")
A, B = "A.NEF", "B.NEF"
BASE = {A: [Decimal("0.4"), Decimal("-0.3")], B: [Decimal("0.65"), Decimal("-0.35")]}
ZERO = [0, 0]
NEW = [Decimal("0.25"), Decimal("-0.15")]
ONE = [Decimal("0.5"), Decimal("-0.2")]
TWO = [Decimal("0.75"), Decimal("-0.1")]


class Rejected(ValueError):
    pass


def require(condition, label):
    if not condition:
        raise Rejected(label)


def identical(actual, required):
    # In Python True == 1. Here they encode different protocol fields.
    if type(actual) is not type(required):
        return False
    if type(required) is dict:
        return actual.keys() == required.keys() and all(
            identical(actual[k], v) for k, v in required.items()
        )
    if type(required) is list:
        return len(actual) == len(required) and all(identical(x, y) for x, y in zip(actual, required))
    return actual == required


def distinct(pairs):
    d = {}
    for k, v in pairs:
        require(k not in d, "duplicate JSON field")
        d[k] = v
    return d


def nonfinite(_):
    raise Rejected("non-finite JSON number")


def plain(path, directory):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    require(kind(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400, "indirect receipt")
    if not directory:
        require(info.st_nlink == 1 and 0 < info.st_size <= 65536, "receipt size or link")


def read_case(root, arm, case):
    path = root / arm / (case + ".json")
    plain(path.parent, True)
    plain(path, False)
    with path.open("rb") as f:
        raw = f.read(65537)
    require(len(raw) <= 65536, "overlong receipt")
    return json.loads(
        raw.decode("utf-8"), object_pairs_hook=distinct, parse_float=Decimal, parse_constant=nonfinite
    )


class Trace:
    def __init__(self, envelope, arm, case):
        require(
            type(envelope) is dict
            and set(envelope) == {"mode", "arm", "logs"}
            and envelope["arm"] == arm
            and envelope["mode"] == case,
            "wrong receipt identity",
        )
        self.rows = envelope["logs"]
        require(type(self.rows) is list and 1 <= len(self.rows) <= 96, "event count")
        self.pos = self.calls = self.sends = 0
        self.arm = arm
        self.case = case
        self.first = case in ("first", "drop")
        self.conflict = self.first and case == "drop" and arm == "R"
        self.loaded = []
        self.disk = {A: None if self.first else BASE[A], B: BASE[B]}
        self.engine = None
        self.current = None
        self.edit = None

    def at(self, name):
        if self.pos == len(self.rows):
            return False
        row = self.rows[self.pos]
        return type(row) is list and bool(row) and row[0] == name

    def take(self, *parts):
        require(
            self.pos < len(self.rows) and identical(self.rows[self.pos], list(parts)),
            f"event {self.pos + 1} expected {parts[0]}",
        )
        self.pos += 1

    def marker(self, reader):
        return {"number": None if self.arm == "M" else reader, "instance": self.arm == "R"}

    def matches(self):
        if self.first:
            # A new file has no read token. Its minted token matches no load.
            return []
        if self.arm == "M":
            return [i for i, name in enumerate(self.loaded, 1) if name == self.current]
        return [len(self.loaded)]

    def state(self):
        return [self.current, self.edit, self.matches(), self.engine]

    def select(self, image):
        n = len(self.loaded) + 1
        exists = self.disk[image] is not None
        self.calls += 1 + int(exists)  # load, plus a non-issuing disk comparison
        self.take("load", n, image, self.disk[image], self.marker(n) if exists else None)
        if self.engine is not None:
            self.take("close-start", self.engine)
            if self.case == "away-control":
                self.take("close-finish", self.engine)
            self.engine = None
        self.current = image
        self.edit = self.disk[image] if exists else ZERO
        self.loaded.append(image)
        self.take("adopt", n, *self.state())

    def change(self, value):
        self.edit = value
        self.take("edit", *self.state())

    def drain(self, tag):
        self.take("drain", tag, True, *self.state())

    def write(self):
        self.sends += 1
        n = self.sends
        obj = self.arm == "R"
        minted = obj and self.first and n == 1
        echoed = obj and self.first and n == 2 and not self.conflict
        self.take(
            "send",
            {
                "i": n,
                "image": self.current,
                "doc": len(self.loaded),
                "shifts": self.edit,
                "matches": self.matches(),
                "has": not self.first or echoed,
                "echoed": echoed,
                "withToken": obj,
            },
        )
        self.calls += 3  # pre-read, save, disk result including on conflict
        if self.conflict and n == 2:
            self.take("refuse", n, "conflict", ONE)
            return
        self.disk[self.current] = self.edit
        kind = "object" if obj else "string"
        receipt = self.marker(1) if minted else None
        self.take("written", n, self.current, self.disk[self.current], kind, receipt)
        if self.first and n == 1:
            self.calls += 1  # first write independently visible before reply
            self.change(TWO)
            self.take("joined", True, 1, 1)
            if self.conflict:
                kind, receipt = "string", None
        self.take("deliver", n, kind, receipt)

    def opening(self):
        self.select(A)
        self.engine = "id1"
        self.calls += 2  # both disks at readiness
        self.take("ready", *self.state())

    def chain(self):
        self.change(ONE)
        self.write()
        self.write()
        self.calls += 1  # disk at acknowledgement
        self.take("ack", not self.conflict, self.conflict, *self.state())
        return "second-refused" if self.conflict else "second-saved"

    def solve(self):
        case = self.case
        switched = case in ("away", "back")
        self.take("solve", "id1", "both")
        if case == "newer":
            self.change(NEW)
            self.write()
            self.drain("newer")
            self.calls += 1
        if switched:
            self.select(B)
            if case == "back":
                self.select(A)
        self.calls += 2  # precondition and before-return disk witnesses
        self.take("before-return", *self.state(), False, self.disk[self.current])
        self.take("return", "reject" if case == "rejected" else "success")
        # Infer from a real send, never from the reported outcome alone.
        reset = self.at("send")
        require(case != "normal" or reset, "positive control missing")
        require(case != "rejected" or not reset, "write after rejection")
        if reset:
            self.edit = ZERO
            self.write()
        self.drain("solve")
        self.calls += 1
        self.take("outcome", self.current, reset, self.disk[self.current], False)
        if switched:
            self.take("close-finish", "id1")
            self.engine = "id2"
            self.drain("settle")
        if case in ("normal", "rejected"):
            return "reset-control" if reset else "rejected-control"
        return "late-reset" if reset else "preserved"

    def restart(self):
        self.calls += 6  # old load, reopen, new load, direct save, both disks
        require(self.at("direct") and len(self.rows[self.pos]) == 7, "direct control")
        answer = self.rows[self.pos][4]
        require(answer in ("saved", "invalid"), "storage reply")
        if answer == "saved":
            self.disk[A] = ZERO
        self.take("direct", self.marker(1), self.marker(1), self.arm == "R", answer, self.disk[A], BASE[B])
        return "direct-" + answer

    def verify(self):
        # Seed and inspect existing records, reopen, inspect both disk images.
        self.calls = 2 * (1 if self.first else 2) + 1 + 2
        self.take("init", self.disk[A], self.disk[B])
        if self.case == "restart":
            label = self.restart()
        else:
            self.opening()
            if self.first:
                label = self.chain()
            elif self.case == "away-control":
                self.select(B)
                self.engine = "id2"
                self.drain("leave")
                label = "switch-control"
            else:
                label = self.solve()
            self.calls += 2
            self.take(
                "final",
                self.disk[A],
                self.disk[B],
                self.sends,
                int(self.sends > 0),
                len(self.loaded),
                self.conflict,
            )
        self.take("finish", self.calls + 1)
        require(self.pos == len(self.rows), "event after finish")
        return label


def check_mutations(data, arm, case, tally):
    rows = data["logs"]

    def must_fail(changed, group):
        try:
            Trace(changed, arm, case).verify()
        except Rejected:
            tally[group] += 1
            return
        raise Rejected("mutation escaped " + group)

    def changed(i, group, mutate):
        sample = deepcopy(data)
        mutate(sample["logs"][i])
        must_fail(sample, group)

    def put(index, value):
        return lambda row: row.__setitem__(index, value)

    must_fail({**data, "arm": "R" if arm == "M" else "M"}, "arm")
    must_fail({**data, "logs": rows + [rows[-1]]}, "after-finish")
    for i, row in enumerate(rows):
        tag = row[0]
        must_fail({**data, "logs": rows[:i] + rows[i + 1 :]}, "missing-" + tag)
        if i:
            swapped = rows[: i - 1] + [row, rows[i - 1]] + rows[i + 1 :]
            must_fail({**data, "logs": swapped}, "adjacent-order")
        if tag == "send":
            payload = row[1]
            for key in ("has", "echoed", "withToken"):
                changed(i, key, put(1, {**payload, key: not payload[key]}))
            changed(i, "wrong-target", put(1, {**payload, "image": B if payload["image"] == A else A}))
            changed(
                i, "wrong-reader", put(1, {**payload, "matches": [1] if payload["matches"] != [1] else []})
            )
            changed(i, "wrong-load", put(1, {**payload, "doc": 1 if payload["doc"] != 1 else 2}))
            changed(
                i, "one-channel", put(1, {**payload, "shifts": [payload["shifts"][0], Decimal("0.01")]})
            )
        elif tag == "adopt":
            changed(i, "wrong-adoption", put(1, 0))
        elif tag == "return":
            changed(i, "solve-reply", put(1, "success" if row[1] == "reject" else "reject"))
        elif tag == "before-return":
            changed(i, "close-released", put(-2, True))
            changed(i, "prior-disk", put(-1, ZERO))
        elif tag == "written":
            changed(i, "stored-m", put(3, [row[3][0], Decimal("0.01")]))
            changed(i, "mint", put(5, None if row[5] else {"number": 1, "instance": True}))
        elif tag == "deliver":
            changed(i, "adapter-response", put(2, "object" if row[2] == "string" else "string"))
        elif tag == "joined":
            changed(i, "promise", put(1, False))
            changed(i, "parallel", put(2, 2))
        elif tag == "refuse":
            changed(i, "conflict-reason", put(2, "invalid"))
        elif tag == "ack":
            changed(i, "flush-code", put(1, not row[1]))
            changed(i, "memory", put(4, ONE))
        elif tag == "direct":
            changed(i, "direct-answer", put(4, "invalid" if row[4] == "saved" else "saved"))
            changed(i, "instance", put(3, not row[3]))
        elif tag == "final":
            changed(i, "disk-a", put(1, None))
            changed(i, "disk-b", put(2, None))
            changed(i, "boolean-as-int", put(6, int(row[6])))
            changed(i, "peak", put(4, 2))
        elif tag == "finish":
            changed(i, "operation-count", put(1, row[1] + 1))


def main(root):
    plain(root, True)
    require(root.absolute() == root.resolve(strict=True), "indirect root")
    results = {}
    total = Counter()
    for arm in ARMS:
        labels = {}
        for case in CASES:
            try:
                data = read_case(root, arm, case)
                labels[case] = Trace(data, arm, case).verify()
                check_mutations(data, arm, case, total)
            except Rejected as e:
                raise Rejected(arm + " " + case + " " + str(e)) from None
            except (OSError, ValueError, TypeError, RecursionError, OverflowError):
                raise Rejected(arm + " " + case + " unreadable receipt") from None
        results[arm] = labels
    print(
        json.dumps(
            {
                "cases": len(CASES) * len(ARMS),
                "results": results,
                "mutations_rejected": sum(total.values()),
                "mutation_counts": dict(total),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


if __name__ == "__main__":
    try:
        require(len(sys.argv) == 2, "one receipt directory required")
        main(Path(sys.argv[1]))
    except Rejected as e:
        print("REJECT", e, file=sys.stderr)
        raise SystemExit(1)
    except (OSError, RuntimeError, ValueError):
        print("REJECT input directory", file=sys.stderr)
        raise SystemExit(1)
