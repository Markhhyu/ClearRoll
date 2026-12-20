"""Offline preflight for a preregistered blind panel. Never grants product approval."""

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from collections import defaultdict
from pathlib import Path

LIMIT = 2 * 1024 * 1024
BP = 10_000
QUOTAS = ("min_observers", "min_scenes")
THRESHOLDS = ("aa_max_bp", "swap_min_bp", "control_min_bp")
LABELS = ("id", "observer", "scene", "group")
KINDS = ("primary", "swap", "aa", "control")
DIMENSIONS = ("cast", "skin", "highlights", "grain", "artifacts", "overall")
CHOICES = ("left", "right", "same", "unsure")
OTHER = {"A": "B", "B": "A"}


def require(condition):
    if not condition:
        raise ValueError


def checked_stat(path):
    info = path.lstat()
    if os.name == "nt":
        require(not info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    return info


def read_local(name):
    """Check each prefix before looking below it, preserving even link/../file."""
    require(not name.replace("\\", "/").startswith("//"))
    require(os.path.basename(name) not in ("", ".", ".."))
    path = Path(name).absolute()
    if os.name == "nt":
        import ctypes

        require(not os.path.isreserved(name) and re.fullmatch(r"[A-Za-z]:", path.drive))
        # Removable, fixed, optical and RAM disks only. Exclude mapped network drives.
        require(ctypes.windll.kernel32.GetDriveTypeW(path.anchor) in (2, 3, 5, 6))

    # lstat reports the link itself, which is neither a directory nor a regular file.
    for parent in reversed(path.parents):
        require(stat.S_ISDIR(checked_stat(parent).st_mode))
    info = checked_stat(path)
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= LIMIT)

    def open_checked(filename, flags):
        return os.open(filename, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))

    with open(path, "rb", opener=open_checked) as stream:
        opened = os.fstat(stream.fileno())
        require(os.path.samestat(info, opened) and stat.S_ISREG(opened.st_mode) and opened.st_nlink == 1)
        data = stream.read(LIMIT + 1)
    require(len(data) <= LIMIT)
    return data


def unique_keys(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


def reject_number(_):
    raise ValueError


def decode(data):
    # Decode explicitly: json.loads(bytes) also accepts UTF-16/32 and strips a BOM.
    return json.loads(
        data.decode("utf-8"),
        object_pairs_hook=unique_keys,
        parse_float=reject_number,
        parse_constant=reject_number,
    )


def fields(obj, expected):
    require(isinstance(obj, dict) and obj.keys() == set(expected))


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", value))


def validate_plan(plan):
    fields(plan, ("schema", *QUOTAS, *THRESHOLDS, "required_groups", "blocks"))
    require(type(plan["schema"]) is int and plan["schema"] == 1)
    for key in QUOTAS:
        require(type(plan[key]) is int and 1 <= plan[key] <= 1_000_000)
    for key in THRESHOLDS:
        require(type(plan[key]) is int and 0 <= plan[key] <= BP)

    groups = set()
    require(isinstance(plan["required_groups"], list) and plan["required_groups"])
    for group in plan["required_groups"]:
        identifier(group)
        require(group not in groups)
        groups.add(group)

    ids = set()
    scenes = {}
    require(isinstance(plan["blocks"], list) and plan["blocks"])
    for block in plan["blocks"]:
        fields(block, (*LABELS, "primary_left", "control_left"))
        for key in LABELS:
            identifier(block[key])
        require(block["id"] not in ids)
        ids.add(block["id"])
        group = block["group"]
        require(group in groups and scenes.setdefault(block["scene"], group) == group)
        require(block["primary_left"] in ("A", "B"))
        require(block["control_left"] in ("good", "bad"))


def index_answers(plan, responses, pin):
    fields(responses, ("schema", "plan_sha256", "answers"))
    require(type(responses["schema"]) is int and responses["schema"] == 1)
    require(responses["plan_sha256"] == pin and isinstance(responses["answers"], list))
    by_block = {block["id"]: {} for block in plan["blocks"]}
    for answer in responses["answers"]:
        fields(answer, ("id", "kind", "scores"))
        key, kind, scores = answer["id"], answer["kind"], answer["scores"]
        identifier(key)
        require(key in by_block and kind in KINDS and kind not in by_block[key])
        fields(scores, DIMENSIONS)
        require(all(choice in CHOICES for choice in scores.values()))
        by_block[key][kind] = scores
    return by_block


def coverage(plan, by_block):
    blocks = plan["blocks"]
    complete = [b for b in blocks if len(by_block[b["id"]]) == len(KINDS)]
    observers = defaultdict(set)
    scenes = defaultdict(set)
    for block in complete:
        observers[block["group"]].add(block["observer"])
        scenes[block["group"]].add(block["scene"])
    return {
        "planned": len(blocks),
        "complete": len(complete),
        "observers": len({b["observer"] for b in complete}),
        "scenes": len({b["scene"] for b in complete}),
        "pairs": len({(b["observer"], b["scene"]) for b in complete}),
        "missing": sum(len(KINDS) - len(rows) for rows in by_block.values()),
        "groups_short": sum(
            len(observers.get(group, ())) < plan["min_observers"]
            or len(scenes.get(group, ())) < plan["min_scenes"]
            for group in plan["required_groups"]
        ),
    }


def tally(blocks, by_block):
    dimensions = {key: dict.fromkeys(("A", "B", "same", "unsure"), 0) for key in DIMENSIONS}
    aa = dict.fromkeys(CHOICES, 0)
    swap = {"consistent": 0, "total": 0}
    degraded = {"detected": 0, "total": 0}
    # Reversing the sides preserves the chosen identity only for these pairs.
    consistent = (("left", "right"), ("right", "left"), ("same", "same"))
    for block in blocks:
        rows = by_block[block["id"]]
        if "primary" in rows:
            left = block["primary_left"]
            sides = {"left": left, "right": OTHER[left]}
            for key, choice in rows["primary"].items():
                dimensions[key][sides.get(choice, choice)] += 1
            if "swap" in rows:
                pair = rows["primary"]["overall"], rows["swap"]["overall"]
                swap["total"] += 1
                swap["consistent"] += pair in consistent
        if "aa" in rows:
            aa[rows["aa"]["overall"]] += 1
        if "control" in rows:
            good = "left" if block["control_left"] == "good" else "right"
            degraded["total"] += 1
            degraded["detected"] += rows["control"]["overall"] == good
    return dimensions, {"aa": aa, "swap": swap, "degraded": degraded}


def issues(plan, counts, controls):
    problems = []
    if counts["missing"]:
        problems.append("missing_answers")
    if counts["observers"] < plan["min_observers"]:
        problems.append("observers_short")
    if counts["scenes"] < plan["min_scenes"]:
        problems.append("scenes_short")
    if counts["groups_short"]:
        problems.append("groups_short")

    aa, swap, degraded = controls["aa"], controls["swap"], controls["degraded"]
    total = sum(aa.values())
    if not total:
        problems.append("aa_absent")
    elif abs(aa["left"] - aa["right"]) * BP > plan["aa_max_bp"] * total:
        problems.append("aa_bias")
    if not swap["total"]:
        problems.append("swap_absent")
    elif swap["consistent"] * BP < plan["swap_min_bp"] * swap["total"]:
        problems.append("swap_inconsistent")
    if not degraded["total"]:
        problems.append("control_absent")
    elif degraded["detected"] * BP < plan["control_min_bp"] * degraded["total"]:
        problems.append("control_weak")
    return sorted(problems)


def audit(plan_bytes, response_bytes, pin):
    require(hashlib.sha256(plan_bytes).hexdigest() == pin)
    plan = decode(plan_bytes)
    validate_plan(plan)
    by_block = index_answers(plan, decode(response_bytes), pin)
    counts = coverage(plan, by_block)
    dimensions, controls = tally(plan["blocks"], by_block)
    problems = issues(plan, counts, controls)
    return {
        "status": "blocked" if problems else "reviewable",
        "product_eligible": False,
        "coverage": counts,
        "controls": controls,
        "dimensions": dimensions,
        "issues": problems,
    }


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # The default diagnostic echoes arguments and paths on stderr.
        raise ValueError


def run(argv):
    parser = Parser(add_help=False, allow_abbrev=False)
    parser.add_argument("plan")
    parser.add_argument("responses")
    parser.add_argument("--plan-sha256", action="append", required=True)
    try:
        args = parser.parse_args(argv)
        require(len(args.plan_sha256) == 1)
        pin = args.plan_sha256[0]
        require(re.fullmatch(r"[0-9a-f]{64}", pin))
        return audit(read_local(args.plan), read_local(args.responses), pin)
    except (OSError, ValueError, RecursionError, OverflowError):
        return {"status": "invalid", "product_eligible": False}


if __name__ == "__main__":
    report = run(sys.argv[1:])
    sys.stdout.buffer.write((json.dumps(report) + "\n").encode("utf-8"))
    sys.exit({"reviewable": 0, "blocked": 1, "invalid": 2}[report["status"]])
