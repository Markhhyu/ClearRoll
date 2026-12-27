"""Controlled two-slot selection study. No renderer, index repair or material writes."""

from __future__ import annotations

import json
import math
import re
from copy import deepcopy
from dataclasses import dataclass

S, W, D = SPACES = ("sRGB", "ProPhoto RGB", "Display P3")
PAIR = "F0|P"
INIT = "minilab/index.json: missing or invalid v2 print catalog"
BAD = "minilab: invalid catalog entry for F0 / P"


@dataclass(frozen=True)
class Scenario:
    name: str
    native: str
    shape: str = "ok"
    audit: str = ""
    film: str = "F0"


CASES = (
    Scenario("baseline", "122"),
    Scenario("rename_w", "1LL", "slots"),
    Scenario("rename_s", "L22", "slots"),
    Scenario("extra_d3", "122", "slots"),
    Scenario("active_w3", "133"),
    Scenario("unlisted", "EEE", film="X"),
    Scenario("pair_null", "EEE", "slots", "space-map-invalid"),
    Scenario("slot_null", "L22", "entry", "entry-invalid"),
    Scenario("pair_last_null", "EEE", "duplicate", "duplicate-key"),
    Scenario("pair_first_null", "122", "duplicate", "duplicate-key"),
    Scenario("side_low", "122", "side", "entry-side"),
    Scenario("side_mid", "122", "side", "entry-side"),
    Scenario("side_high", "L22", "side", "entry-side"),
    Scenario("version_low", "122", "version", "index-schema"),
    Scenario("version_mid", "122", "version", "index-schema"),
    Scenario("version_high", "III", "version", "index-schema"),
)


def require(ok, why):
    if not ok:
        raise ValueError(why)


def unique(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "duplicate")
    return data


def strict(raw: bytes):
    def reject(_):
        raise ValueError("nonfinite")

    def number(token):
        value = float(token)
        require(math.isfinite(value), "nonfinite")
        return value

    return json.loads(
        raw.decode("utf-8"), object_pairs_hook=unique, parse_float=number, parse_constant=reject
    )


def shape(raw: bytes) -> str:
    """Supplement R4, not a standalone validator for paths, roles, bytes or provenance."""
    try:
        doc = strict(raw)
    except (ValueError, RecursionError) as exc:
        return "duplicate" if str(exc) == "duplicate" else "parse"
    if not isinstance(doc, dict) or type(doc.get("version")) is not int or doc["version"] != 1:
        return "version"
    pairs = doc.get("pairs")
    if not isinstance(pairs, dict) or not pairs:
        return "pairs"
    for key, slots in pairs.items():
        if not re.fullmatch(r"[A-Za-z0-9_-]+\|[A-Za-z0-9_-]+", key):
            return "key"
        if not isinstance(slots, dict) or set(slots) != {S, W}:
            return "slots"
        for space in (S, W):
            entry = slots[space]
            if not isinstance(entry, dict):
                return "entry"
            if type(entry.get("side")) is not int or entry["side"] != 65:
                return "side"
    return "ok"


def compact(doc):
    return json.dumps(doc, separators=(",", ":"), allow_nan=False, sort_keys=True)


def index(raw: bytes, name: str) -> bytes:
    require(shape(raw) == "ok" and name in {case.name for case in CASES}, "seed or name")
    if name in {"baseline", "unlisted"}:
        return raw
    doc = strict(raw)
    pairs = doc["pairs"]
    slots = pairs[PAIR]
    if name == "rename_w":
        slots[D] = slots.pop(W)
    elif name == "rename_s":
        slots["srgb"] = slots.pop(S)
    elif name in ("extra_d3", "active_w3"):
        target = deepcopy(slots[W])
        for k in ("file", "hash"):
            target[k] = pairs["F1|P"][W][k]
        slots[D if name == "extra_d3" else W] = target
    elif name == "slot_null":
        slots[S] = None
    elif name == "pair_null":
        pairs[PAIR] = None
    elif name in ("pair_last_null", "pair_first_null"):
        text = compact(doc)
        prefix = compact(PAIR) + ":"
        member = prefix + compact(slots)
        require(text.count(member) == 1, "pair encoding")
        parts = [member, prefix + "null"]
        if name == "pair_first_null":
            parts.reverse()
        return text.replace(member, ",".join(parts)).encode()
    elif name.startswith("side_"):
        slots[S]["side"] = {"side_low": 64.5, "side_mid": 65.25, "side_high": 65.5}[name]
    else:
        doc["version"] = {"version_low": 0.5, "version_mid": 1.25, "version_high": 1.5}[name]
    return compact(doc).encode()


def exact_json(got, want):
    if isinstance(want, dict):
        return (
            isinstance(got, dict)
            and got.keys() == want.keys()
            and all(exact_json(got[k], v) for k, v in want.items())
        )
    if type(want) in (int, float):
        return type(got) in (int, float) and got == want
    return type(got) is type(want) and got == want


def expectation(film, space, code):
    key = film + "|P"
    row = {"request": key, "output": space, "side": 0, "marker": None, "error": ""}
    if code == "I":
        return dict(row, stage="init", error=INIT)
    row.update(base="", lookup=key, film_density=0.11, film_density40=0.15, paper_density=0.15)
    if code == "E":
        return dict(row, stage="empty")
    if code == "L":
        return dict(row, stage="load", error=BAD)
    require(code in ("1", "2", "3"), "marker")
    return dict(row, stage="selected", side=65, marker=int(code))


def policy_check(report, problems, checked=True):
    require(report["catalog"]["checked"] is checked, "catalog")
    require(report["policy"] == "both" and set(report["policies"]) == {"strict", "newline"}, "policy")
    for key, policy in report["policies"].items():
        got = sorted(p["code"] for p in policy["problems"])
        require(
            got == sorted(problems)
            and policy["problem_count"] == len(got)
            and policy["passed"] is (not got),
            ("audit", key, got),
        )
    require(report["exit_code"] == int(bool(problems)), "audit result")


def check_index(case, raw, report):
    require(shape(raw) == case.shape, (case.name, "shape"))
    issue = case.audit
    policy_check(report, [issue] if issue else [], issue not in {"duplicate-key", "index-schema"})


def check_observation(case, i, row):
    want = expectation(case.film, SPACES[i], case.native[i])
    require(exact_json(row, want), (case.name, i, row, want))
    # Always compare to the original F0 and unsupported X requests, not observed slots.
    baseline = expectation(case.film, SPACES[i], ("EEE" if case.film == "X" else "122")[i])
    return not exact_json(row, baseline)


def summarize(seed: bytes, cases):
    require(len(cases) == len(CASES), "scenario count")
    totals = {k: 0 for k in ("selected", "load", "empty", "init")}
    different = []
    unflagged = []
    shape_prevents = []
    for case, item in zip(CASES, cases, strict=True):
        raw = item["raw"]
        require(item["name"] == case.name and raw == index(seed, case.name), (case.name, "input"))
        check_index(case, raw, item["audit"])
        require(len(item["reads"]) == 3, "request count")
        for i, row in enumerate(item["reads"]):
            if check_observation(case, i, row):
                ref = [case.name, SPACES[i]]
                different.append(ref)
                if not case.audit:
                    unflagged.append(ref)
                if case.shape != "ok":
                    shape_prevents.append(ref)
            totals[row["stage"]] += 1
    return {
        "stages": totals,
        "changed_vs_seed": different,
        "audit_clean_changes": unflagged,
        "blocked_by_shape": shape_prevents,
    }
