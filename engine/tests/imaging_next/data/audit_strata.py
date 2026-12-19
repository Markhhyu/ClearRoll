"""Count S3 validation groups by preregistered stratum. Metadata diagnostics only."""

import hashlib
import json
import os
import re
import stat
import sys
from collections import Counter, deque
from pathlib import Path

if __name__ == "__main__":
    sys.dont_write_bytecode = True

from audit_routes import Invalid, Parser, audit_with_groups, fields
from check_splits import SHA256, unique_keys
from route_policy import MAX_REQUIRED

CODE = re.compile(r"[LTP][0-9]{4}")
EXIT = {"diagnostic": 0, "blocked": 1, "error": 2, "insufficient": 3}


def read_strata(data, pin, plan_pin, rows):
    if hashlib.sha256(data).hexdigest() != pin:
        raise Invalid("strata digest mismatch")
    spec = json.loads(data.decode("utf-8"), object_pairs_hook=unique_keys)
    fields(spec, {"format", "plan_sha256", "mode", "required", "assignments"}, "strata")
    if spec["format"] != "b3-s3-strata-v1" or spec["plan_sha256"] != plan_pin:
        raise Invalid("wrong format or plan")
    if spec["mode"] not in ("overlap", "distinct"):
        raise Invalid("invalid mode")
    required = spec["required"]
    if not isinstance(required, dict) or not required:
        raise Invalid("missing requirements")
    for code, quota in required.items():
        if not CODE.fullmatch(code):
            raise Invalid("invalid code")
        if quota is not None and (
            type(quota) is not int or not 1 <= quota <= MAX_REQUIRED
        ):
            raise Invalid("invalid quota")

    # Bind before policy exclusions. Even a rejected S3 sample needs its own entry.
    pending = {
        row["sample"]: row["sha256"]
        for row in rows
        if row["split"] == "validation" and row["route"] == "S3"
    }
    assignments = spec["assignments"]
    if not isinstance(assignments, list):
        raise Invalid("invalid assignments")
    labels = {}
    for entry in assignments:
        fields(entry, {"sample", "sha256", "strata"}, "assignment")
        sample = entry["sample"]
        if (
            not isinstance(sample, str)
            or sample not in pending
            or pending.pop(sample) != entry["sha256"]
        ):
            raise Invalid("invalid sample binding")
        codes = entry["strata"]
        if not isinstance(codes, list) or not codes:
            raise Invalid("missing strata")
        if not all(isinstance(code, str) and code in required for code in codes):
            raise Invalid("unknown stratum")
        if len(set(codes)) != len(codes):
            raise Invalid("duplicate stratum")
        labels[sample] = codes
    if pending:
        raise Invalid("missing assignments")
    return spec["mode"], required, labels


def maximum_coverage(choices, required):
    """Maximum bipartite matching with capacity on strata, one seat per group."""
    owners = {code: set() for code in required}
    selected = {}
    closed = set()

    def augment(start):
        # Look for an alternating path from the new group to any free capacity.
        # Each occupied group has only one incoming matched edge.
        queue = deque([start])
        parent = {}
        while queue:
            group = queue.popleft()
            for code in choices[group]:
                if code in parent or code in closed:
                    continue
                parent[code] = group
                if len(owners[code]) == required[code]:
                    queue.extend(owners[code])
                    continue
                # Reverse the path iteratively. No quota-sized arrays or recursion.
                while True:
                    group = parent[code]
                    owners[code].add(group)
                    previous = selected.get(group)
                    selected[group] = code
                    if previous is None:
                        return
                    owners[previous].remove(group)
                    code = previous
        # Every reached stratum is full and its occupants have no escape.
        # Later groups cannot unlock capacity in this set.
        closed.update(parent)

    for start in range(len(choices)):
        augment(start)
    return len(selected)


def summarize(base, rows, groups, problems, mode, required, labels):
    choices = []
    available = Counter()
    excluded = Counter()
    reasons = Counter()
    excluded_groups = 0
    for group in groups:
        codes = set()
        for index in group:
            row = rows[index]
            if row["split"] == "validation" and row["route"] == "S3":
                codes.update(labels[row["sample"]])
        if not codes:
            continue
        if group[0] in problems:
            excluded_groups += 1
            reasons.update(problems[group[0]])
            excluded.update(codes)
        else:
            available.update(codes)
            choices.append(sorted(codes))

    layers = {
        code: {
            "required": quota,
            "independent": available[code],
            "shortfall": None if quota is None else max(0, quota - available[code]),
            "excluded": excluded[code],
        }
        for code, quota in required.items()
    }
    joint = None
    if mode == "distinct":
        if None in required.values():
            joint = {"required": None, "maximum": None, "shortfall": None}
        else:
            total = sum(required.values())
            maximum = maximum_coverage(choices, required)
            joint = {
                "required": total,
                "maximum": maximum,
                "shortfall": total - maximum,
            }

    status = base["status"]
    if status == "clear":
        # Only an explicit zero closes a gap. Null means unconfirmed demand.
        gaps = any(item["shortfall"] != 0 for item in layers.values())
        joint_gap = joint is not None and joint["shortfall"] != 0
        status = "insufficient" if gaps or joint_gap else "diagnostic"
    # Whitelist aggregates. In particular, the original findings contain positions.
    return {
        "scope": "metadata_only",
        "status": status,
        "b3": {
            "status": base["status"],
            "routes": base["routes"],
            "excluded_by_reason": Counter(
                reason for codes in problems.values() for reason in codes
            ),
        },
        "s3": {
            "independent": len(choices),
            "excluded": excluded_groups,
            "excluded_by_reason": reasons,
            "mode": mode,
            "strata": layers,
            "joint": joint,
        },
    }


def audit(manifest, plan, plan_pin, strata, strata_pin):
    try:
        base, rows, groups, problems = audit_with_groups(manifest, plan, plan_pin)
        mode, required, labels = read_strata(strata, strata_pin, plan_pin, rows)
    except (ValueError, RecursionError):
        # Suppress both JSON decoder details and legacy file/line diagnostics.
        raise Invalid("invalid metadata or digest") from None
    return summarize(base, rows, groups, problems, mode, required, labels)


def read_local(name):
    """Reject explicit network/device names, links and non-regular files before reading."""
    if name.replace("\\", "/").startswith("//"):
        raise OSError
    path = Path(name).absolute()
    if os.name == "nt":
        import ctypes

        if os.path.isreserved(name) or ctypes.windll.kernel32.GetDriveTypeW(
            path.anchor
        ) not in (2, 3, 5, 6):
            raise OSError
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if stat.S_ISLNK(info.st_mode) or (
            os.name == "nt"
            and info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise OSError
    if not stat.S_ISREG(info.st_mode):
        raise OSError
    return path.read_bytes()


def main():
    parser = Parser(prog="audit_strata.py", description=__doc__, allow_abbrev=False)
    for name in ("manifest", "plan", "strata"):
        parser.add_argument(name)
    for name in ("plan", "strata"):
        parser.add_argument(f"--{name}-sha256", action="append", required=True)
    args = parser.parse_args()
    for pins in (args.plan_sha256, args.strata_sha256):
        if len(pins) != 1 or not SHA256.fullmatch(pins[0]):
            parser.error("invalid digest argument")
    try:
        report = audit(
            read_local(args.manifest),
            read_local(args.plan),
            args.plan_sha256[0],
            read_local(args.strata),
            args.strata_sha256[0],
        )
    except Invalid:
        report = {"status": "blocked", "reason": "invalid metadata or digest"}
    except OSError:
        report = {"status": "error", "reason": "cannot read local metadata"}
    print(json.dumps(report, sort_keys=True))
    return EXIT[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
