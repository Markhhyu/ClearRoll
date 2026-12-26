"""Blind input / prediction / reveal protocol. The scorer never needs an answer key."""

import argparse
import hashlib
import io
import json
import sys
from fractions import Fraction
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import highlight_gate as gate

LOCKS = {
    "questions.npz": "ed9a6448987d71f4030e67024a9ff77f430129042a9060a93b834601ad864280",
    "answers.json": "8fd0f1d7b5bdc7b086f06448c700350dc5cc07e0a1bfc6d2c2a72066a9b26310",
    "reasons.json": "6e4fc411cba5883e3260c119da68918a31ffcd8bd255db179b7bc408fa6b7f15",
    "generate.py": "d43979fb9624e0eeceb9c4bd7d333f077e14469c15576e5cc100417443e56cca",
}
N = 24
COLUMNS = {
    "short": ((N, 96, 112, 3), "<u2"),
    "long": ((N, 96, 112, 3), "<u2"),
    "declared": ((N, 2), "<i2"),
    "domain": ((N,), "|u1"),
    "direction": ((N,), "|u1"),
}


def _expect(ok, message):
    if not ok:
        raise ValueError(message)


def canonical(data):
    return json.dumps(
        data, ensure_ascii=True, sort_keys=True, allow_nan=False, separators=(",", ":")
    ).encode("ascii")


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _read(p, signature):
    p = Path(p)
    _expect(not p.is_symlink() and p.is_file() and 0 < p.stat().st_size <= 4 * 1024**2, "file")
    content = p.read_bytes()
    _expect(_digest(content) == signature, "file drift")
    return content


def sources():
    paths = [
        Path(__file__).resolve(),
        Path(gate.__file__).resolve(),
        Path(gate.registration.__file__).resolve(),
        Path(gate.metric.__file__).resolve(),
        Path(__file__).with_name("PLAN.md"),
        Path(__file__).with_name("BLIND.md"),
    ]
    checks = {p.name: _digest(p.read_bytes()) for p in paths}
    _expect(
        checks["raw03e_reference.py"] == "a3f626305024ebced7099a57e24836b1b70f40a8ac3573e5588c7689570e8a56",
        "legacy metric",
    )
    return checks


def load_questions(data):
    with np.load(io.BytesIO(data), allow_pickle=False) as q:
        _expect(sorted(q.files) == sorted(COLUMNS), "columns")
        arrays = {k: q[k] for k in q.files}
    for name, (dims, dtype) in COLUMNS.items():
        _expect(arrays[name].shape == dims and arrays[name].dtype.str == dtype, name)
    return arrays


def flat(clipped):
    patch = [1.0, 1.0, 0.75] if clipped else [1.5, 1.25, 0.75]
    grid = np.asarray([[0.25] * 3] * 36 + [patch] * 144, np.float64)
    return gate.metric.Reading(gate.GRID, grid)


def case(q, i):
    settings = (
        *gate.SCENE[:6],
        gate.PROFILE if q["domain"][i] == 0 else "other",
        int(q["direction"][i]),
        *gate.SCENE[-2:],
    )
    pair = (
        gate.Exposure(q["short"][i], Fraction(1, 200), settings),
        gate.Exposure(q["long"][i], Fraction(1, 100), settings),
        tuple(map(int, q["declared"][i])),
    )
    try:
        verified = gate.receive(*pair)
    except (gate.Rejected, gate.registration.RegistrationRejected):
        return None
    h, k = flat(False), flat(True)
    a = gate.score(*pair, verified.lock, h, k)
    b = gate.score(*pair, verified.lock, k, h)
    _expect(
        (a["control"], a["trial"], b["control"], b["trial"]) == (0, 3 / 14, 3 / 14, 0), "control metric"
    )
    counts = [a[key] for key in ("valid_pixels", "excluded_short", "artifact_only")]
    _expect(sum(counts) == 144 and counts[0] > 0, "coverage")
    return counts


def predict(folder, external, output):
    identities = sources()
    _expect(_digest(canonical(identities)) == external, "code mismatch")
    name = "questions.npz"
    questions = load_questions(_read(Path(folder) / name, LOCKS[name]))
    items = [case(questions, i) for i in range(N)]
    _expect(sources() == identities, "source change")
    content = canonical({"code": external, "data": LOCKS[name], "items": items})
    with Path(output).open("xb") as writer:
        _expect(writer.write(content) == len(content), "write")
    return _digest(content)


def reveal(folder, output, signature):
    expected = _digest(canonical(sources()))
    prediction = json.loads(_read(output, signature))
    _expect(
        type(prediction) is dict
        and set(prediction) == {"code", "data", "items"}
        and prediction["code"] == expected
        and prediction["data"] == LOCKS["questions.npz"],
        "identity",
    )
    for f, lock in LOCKS.items():
        _read(Path(folder) / f, lock)
    truth = json.loads(_read(Path(folder) / "answers.json", LOCKS["answers.json"]))
    items = prediction["items"]
    for records in (items, truth):
        _expect(type(records) is list and len(records) == N, "record count")
        for row in records:
            _expect(
                row is None
                or (
                    type(row) is list
                    and len(row) == 3
                    and all(type(x) is int and x >= 0 for x in row)
                    and row[0] > 0
                    and sum(row) == 144
                ),
                "answer",
            )
    wrong = [i for i in range(N) if items[i] != truth[i]]
    return {
        "total": N,
        "correct": N - len(wrong),
        "errors": wrong,
        "accepted": sum(x is not None for x in items),
        "expected_accept": sum(x is not None for x in truth),
        "first": wrong[0] if wrong else None,
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="command", required=True)
    sub.add_parser("identity")
    for v in ("predict", "reveal"):
        arg = sub.add_parser(v)
        arg.add_argument("folder")
        arg.add_argument("external")
        arg.add_argument("output")
    a = cli.parse_args()
    if a.command == "identity":
        print(_digest(canonical(sources())))
    elif a.command == "predict":
        print(predict(a.folder, a.external, a.output))
    else:
        result = reveal(a.folder, a.output, a.external)
        print(canonical(result).decode())
        return int(bool(result["errors"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
