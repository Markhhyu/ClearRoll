"""Offline B5 record preflight. Evidence identifiers are opaque strings."""

import json
import os
import re
import sys


MAX_BYTES = 1_048_576
GATES = ("B1", "B2", "B3", "B4")
ALLOW_NA = {
    "A1": (),
    "P1": ("B3", "B4"),
    "S1": ("B4",),
    "C1": ("B4",),
    "G1": ("B3", "B4"),
    "L1": (),
    "D1": ("B4",),
    "D2": ("B4",),
}
ROUTE_TEXT = ("author", "reviewer", "scope")
CHECK_TEXT = ("evidence", "reason", "unlock")


def _gates(task: str) -> tuple[str, ...]:
    return ("B0", *GATES) if task == "A1" else GATES


def _unique_object(pairs: list[tuple]) -> dict:
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError
    return record


def _reject_number(token: str) -> None:
    # The only numeric field in the schema is an integer.
    raise ValueError


def _fields(record: dict, required: set[str], optional: tuple[str, ...] = ()) -> None:
    """Validate exact keys and normalize only the optional text fields in place."""
    if not isinstance(record, dict) or not (required <= record.keys() <= required.union(optional)):
        raise ValueError
    for key in optional:
        value = record.get(key, "")
        if not isinstance(value, str):
            raise ValueError
        value.encode("utf-8")  # JSON escapes can introduce unpaired surrogates.
        record[key] = value.strip()


def _parse(raw: bytes) -> dict[str, dict]:
    if len(raw) > MAX_BYTES:
        raise ValueError
    document = json.loads(
        raw.decode("utf-8"),
        object_pairs_hook=_unique_object,
        parse_constant=_reject_number,
        parse_float=_reject_number,
    )
    _fields(document, {"schema", "routes"})
    if type(document["schema"]) is not int or document["schema"] != 1:
        raise ValueError
    if not isinstance(document["routes"], list) or not document["routes"]:
        raise ValueError

    routes = {}
    for route in document["routes"]:
        _fields(route, {"task", "checks"}, ROUTE_TEXT)
        task = route["task"]
        if not isinstance(task, str) or task not in ALLOW_NA or task in routes:
            raise ValueError
        if not isinstance(route["checks"], list):
            raise ValueError
        checks = {}
        for check in route["checks"]:
            _fields(check, {"gate", "state"}, CHECK_TEXT)
            gate = check["gate"]
            if gate not in _gates(task) or gate in checks:
                raise ValueError
            if check["state"] not in ("verified", "blocked", "na"):
                raise ValueError
            checks[gate] = check
        route["checks"] = checks
        routes[task] = route
    return routes


def _issues(route: dict) -> list[dict[str, str]]:
    task = route["task"]
    issues = [("route", f"{key}_missing") for key in ROUTE_TEXT if not route[key]]
    author, reviewer = route["author"], route["reviewer"]
    if author and reviewer and author.casefold() == reviewer.casefold():
        issues.append(("route", "self_review"))

    for gate in _gates(task):
        check = route["checks"].get(gate)
        if check is None:
            issues.append((gate, "missing"))
            continue
        if not check["evidence"]:
            issues.append((gate, "evidence_missing"))
        state = check["state"]
        if state == "blocked":
            issues.append((gate, "blocked"))
            if not check["unlock"]:
                issues.append((gate, "unlock_missing"))
        if state == "na" and gate not in ALLOW_NA[task]:
            issues.append((gate, "required_na"))
        if state in ("blocked", "na") and not check["reason"]:
            issues.append((gate, "reason_missing"))

    return [{"gate": gate, "code": code} for gate, code in sorted(issues)]


def preflight(raw: bytes) -> dict:
    routes = _parse(raw)
    results = []
    for task, route in sorted(routes.items()):
        issues = _issues(route)
        status = "blocked" if issues else "ready_for_review"
        results.append({"task": task, "status": status, "issues": issues})
    blocked = any(result["issues"] for result in results)
    return {
        "status": "blocked" if blocked else "ready_for_review",
        "product_eligible": False,
        "routes": results,
    }


def _read(path: str) -> bytes:
    if os.name == "nt":
        # Reject network paths before stat, keeping extended local drive paths.
        windows_path = path.replace("/", "\\")
        if windows_path.startswith("\\\\") and not re.match(r"^\\\\\?\\[A-Za-z]:\\", windows_path):
            raise ValueError
    if not os.path.isfile(path):
        raise ValueError
    with open(path, "rb") as source:
        return source.read(MAX_BYTES + 1)


def main() -> int:
    try:
        if len(sys.argv) != 2:
            raise ValueError
        report = preflight(_read(sys.argv[1]))
    except (OSError, ValueError, RecursionError):
        report = {"status": "invalid", "product_eligible": False, "routes": []}
    sys.stdout.buffer.write((json.dumps(report) + "\n").encode("utf-8"))
    return {"ready_for_review": 0, "blocked": 1, "invalid": 2}[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
