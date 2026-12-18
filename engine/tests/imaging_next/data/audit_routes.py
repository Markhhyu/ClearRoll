"""Audit B3 route assignments and historical links using two local metadata files."""

import argparse
import hashlib
import io
import json
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.dont_write_bytecode = True

import check_splits
from route_groups import build_groups
from route_policy import ROUTES, assess, validate_required

PLAN_FIELDS = {"format", "manifest_sha256", "required", "uses", "history"}
PURPOSES = {"explore": "research", "validation": "review_once", "sealed": "reserve"}
EXIT = {"clear": 0, "blocked": 1, "error": 2, "insufficient": 3}


class Invalid(ValueError):
    """Only fixed reasons and numeric locations may reach the report."""


def fields(value, expected, where):
    if not isinstance(value, dict) or value.keys() != expected:
        raise Invalid(f"{where}: wrong fields")


def read_plan(data, pin):
    if hashlib.sha256(data).hexdigest() != pin:
        raise Invalid("plan: digest mismatch")
    try:
        plan = json.loads(data.decode("utf-8"), object_pairs_hook=check_splits.unique_keys)
    except (ValueError, RecursionError):
        raise Invalid("plan: invalid JSON or duplicate key") from None
    fields(plan, PLAN_FIELDS, "plan")
    if plan["format"] != "b3-routes-v1":
        raise Invalid("plan: wrong format")
    try:
        validate_required(plan["required"])
    except ValueError as error:
        raise Invalid(str(error)) from None
    for key in ("uses", "history"):
        if not isinstance(plan[key], list):
            raise Invalid(f"{key}: expected array")
    return plan


def bind_uses(rows, uses):
    pending = {row["sample"]: row for row in rows}
    for index, use in enumerate(uses, 1):
        where = f"use {index}"
        fields(use, {"sample", "route", "purpose", "grant"}, where)
        token = use["sample"]
        if not isinstance(token, str) or token not in pending:
            raise Invalid(f"{where}: unknown or duplicate sample")
        row = pending.pop(token)
        split = row["split"]
        if use["purpose"] != PURPOSES[split]:
            raise Invalid(f"{where}: purpose conflicts with split")
        allowed = ROUTES if split == "validation" else (None,)
        if use["route"] not in allowed:
            raise Invalid(f"{where}: invalid route for split")
        if use["grant"] not in ("approved", "unknown", "denied"):
            raise Invalid(f"{where}: invalid grant")
        row.update(event=None, route=use["route"], purpose=split, grant=use["grant"])
    if pending:
        raise Invalid("uses: missing assignment")


def historical_rows(events):
    for index, event in enumerate(events, 1):
        where = f"history {index}"
        fields(event, check_splits.IDENTITY | {"event"}, where)
        if event["event"] not in ("seen", "revoked") or event["kind"] not in check_splits.KINDS:
            raise Invalid(f"{where}: invalid event or kind")
        try:
            check_splits.validate_identity(event)
        except ValueError as error:
            raise Invalid(f"{where}: {error}") from None
        yield dict(event, split=None)


def audit_with_groups(manifest, plan_bytes, pin):
    """Keep the exact components and policy decisions for follow-up diagnostics."""
    plan = read_plan(plan_bytes, pin)
    if hashlib.sha256(manifest).hexdigest() != plan["manifest_sha256"]:
        raise Invalid("manifest: digest mismatch")
    try:
        rows = [row for _, _, row in check_splits.manifest_rows(io.BytesIO(manifest))]
    except ValueError as error:
        raise Invalid(f"manifest: {error}") from None
    bind_uses(rows, plan["uses"])
    current = len(rows)
    rows.extend(historical_rows(plan["history"]))
    groups, conflicts = build_groups(rows)
    counts, problems = assess(rows, groups, conflicts, plan["required"])
    return summarize(current, groups, counts, problems), rows, groups, problems


def audit(manifest, plan_bytes, pin):
    report, *_ = audit_with_groups(manifest, plan_bytes, pin)
    return report


def summarize(current, groups, counts, problems):
    """Expose one-based positions in the two inputs, never row data or digests."""
    findings = []
    blocked = False
    for group in groups:
        reasons = problems.get(group[0])
        if not reasons:
            continue
        blocked |= any(code != "grant_unknown" for code in reasons)
        findings.append({
            "lines": [i + 1 for i in group if i < current],
            "history": [i - current + 1 for i in group if i >= current],
            "reasons": sorted(reasons),
        })
    status = "clear"
    if findings or any(item["shortfall"] for item in counts.values()):
        status = "insufficient"
    if blocked:
        status = "blocked"
    return {"status": status, "scope": "metadata_only", "routes": counts, "findings": findings}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's default error includes the caller's untrusted arguments.
        self.exit(2, '{"status":"error","reason":"invalid arguments"}\n')


def read_local(name):
    path = Path(name)
    if name.replace("\\", "/").startswith("//") or not path.is_file():
        raise OSError
    return path.read_bytes()


def main():
    parser = Parser(prog="audit_routes.py", description=__doc__, allow_abbrev=False)
    parser.add_argument("manifest")
    parser.add_argument("plan")
    parser.add_argument("--plan-sha256", action="append", required=True,
                        help="independently recorded SHA-256 of plan bytes")
    args = parser.parse_args()
    if len(args.plan_sha256) != 1 or not check_splits.SHA256.fullmatch(args.plan_sha256[0]):
        parser.error("provide one lowercase SHA-256 digest")
    try:
        report = audit(read_local(args.manifest), read_local(args.plan), args.plan_sha256[0])
    except Invalid as error:
        report = {"status": "blocked", "reason": str(error)}
    except OSError:
        report = {"status": "error", "reason": "cannot read local metadata"}
    print(json.dumps(report, sort_keys=True))
    return EXIT[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
