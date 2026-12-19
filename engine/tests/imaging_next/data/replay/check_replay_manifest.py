#!/usr/bin/env python3
"""Read-only validator for anonymous legacy-replay and sample-use manifests.

Exit codes:
  0  manifest accepted
  1  manifest parsed but contains findings (including invalid JSON/UTF-8)
  2  command-line usage or manifest read failure

Only the manifest path named on the command line is read. Referenced media,
licenses, sidecars and sealed data are never opened. The tool writes nothing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

FORMAT = "r4-05-replay-v1"
CURRENT_SCHEMA_VERSION = 3
DEFAULT_PROCESS_VERSION = 1
KNOWN_PROCESS_VERSIONS = (1, 2)
DEFAULT_HOST_PROCESS_VERSIONS = (1, 2)
SPLITS = ("explore", "validation", "sealed")
KINDS = ("raw", "film", "scan", "spectrum", "synthetic")
HISTORIES = ("unseen", "selected", "opened", "unknown")
TRAININGS = ("excluded", "overlap", "unknown")
USES = ("research", "display", "history_seen", "sealed")
LICENSE_USES = ("research", "display", "sealed")
REQUIRED_SCOPE = {
    "research": "research",
    "display": "display",
    "history_seen": "research",
    "sealed": "sealed",
}
TOKEN_RE = re.compile(r"[0-9a-f]{32}\Z")
SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
TOP_FIELDS = {"format", "works", "samples"}
WORK_FIELDS = {"work", "source", "license", "original", "replay"}
SIDE_FIELDS = {"input_sha256", "preview_sha256", "export_sha256"}
SIDE_OPTIONAL = {"schemaVersion", "processVersion"}
LICENSE_FIELDS = {"credential_sha256", "uses"}
SAMPLE_FIELDS = {
    "sample", "sha256", "source", "session", "family", "subjects", "roll",
    "kind", "split", "approved", "history", "training", "use", "license",
}


class _Pairs(list):
    """JSON object represented as ordered pairs before duplicate checks."""

    __slots__ = ()


class _JsonError(ValueError):
    def __init__(self, code: str, detail: str):
        self.code = code
        self.detail = detail
        super().__init__(detail)


def _reject_constant(text: str) -> None:
    raise _JsonError("invalid_json", f"non-standard JSON constant {text!r}")


def _convert_pairs(value, path: str, duplicates: list):
    if isinstance(value, _Pairs):
        seen = {}
        repeated = {}
        result = {}
        for index, (key, item) in enumerate(value):
            if key in seen:
                repeated.setdefault(key, [seen[key]]).append(index)
            else:
                seen[key] = index
            child = f"{path}[{json.dumps(key, ensure_ascii=False)}]"
            converted = _convert_pairs(item, child, duplicates)
            if key not in result:
                result[key] = converted
        for key, positions in repeated.items():
            duplicates.append({"path": path, "key": key, "occurrences": positions})
        return result
    if isinstance(value, list):
        return [_convert_pairs(item, f"{path}[{index}]", duplicates)
                for index, item in enumerate(value)]
    return value


def parse_json_bytes(data: bytes):
    """Return ``(value, duplicates, error)`` without folding duplicate keys.

    When any duplicate exists, ``value`` is ``None`` so callers never see a
    last-key-wins dictionary.
    """
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        return None, [], {"code": "invalid_utf8",
                          "detail": f"invalid UTF-8 at byte {exc.start}"}
    try:
        parsed = json.loads(text, object_pairs_hook=_Pairs,
                            parse_constant=_reject_constant)
        duplicates = []
        value = _convert_pairs(parsed, "$", duplicates)
    except _JsonError as exc:
        return None, [], {"code": exc.code, "detail": exc.detail}
    except json.JSONDecodeError as exc:
        return None, [], {"code": "invalid_json",
                          "detail": f"{exc.msg} at line {exc.lineno} column {exc.colno}"}
    except RecursionError:
        return None, [], {"code": "invalid_json",
                          "detail": "JSON nesting is too deep"}
    except ValueError as exc:
        return None, [], {"code": "invalid_json", "detail": str(exc)}
    if duplicates:
        return None, duplicates, None
    return value, [], None


def _add(findings: list, code: str, detail: str, **extra) -> None:
    record = {"code": code, "detail": detail}
    record.update(extra)
    findings.append(record)


def _check_fields(obj: dict, required: set, optional: set, findings: list,
                  prefix: str = "") -> None:
    allowed = required | optional
    for name in sorted(required):
        if name not in obj:
            _add(findings, "missing_field",
                 f"missing required field {prefix}{name}", field=prefix + name)
    for name in sorted(set(obj) - allowed):
        _add(findings, "unknown_field",
             f"unexpected field {prefix}{name}", field=prefix + name)


def _token(findings: list, obj: dict, field: str, prefix: str = ""):
    if field not in obj:
        return None
    full = prefix + field
    value = obj[field]
    if not (isinstance(value, str) and TOKEN_RE.fullmatch(value)):
        _add(findings, "invalid_anonymous_id",
             f"{full} must be 32 lowercase hexadecimal characters", field=full)
        return None
    return value


def _digest(findings: list, obj: dict, field: str, prefix: str = ""):
    if field not in obj:
        return None
    full = prefix + field
    value = obj[field]
    if not (isinstance(value, str) and SHA256_RE.fullmatch(value)):
        _add(findings, "invalid_digest",
             f"{full} must be 64 lowercase hexadecimal characters", field=full)
        return None
    return value


def _check_license(obj: dict, required_scope, findings: list):
    if "license" not in obj:
        return None
    value = obj["license"]
    if not isinstance(value, dict):
        _add(findings, "invalid_license", "license must be an object", field="license")
        return None
    _check_fields(value, LICENSE_FIELDS, set(), findings, prefix="license.")
    credential = _digest(findings, value, "credential_sha256", prefix="license.")
    uses = None
    if "uses" in value:
        raw = value["uses"]
        if not isinstance(raw, list) or not raw:
            _add(findings, "invalid_license_uses",
                 "license.uses must be a non-empty array", field="license.uses")
        else:
            seen = set()
            for item in raw:
                if not isinstance(item, str) or item not in LICENSE_USES:
                    _add(findings, "invalid_license_use",
                         "license.uses contains an unsupported scope", field="license.uses")
                elif item in seen:
                    _add(findings, "duplicate_license_use",
                         "license.uses contains a duplicate scope", field="license.uses")
                else:
                    seen.add(item)
            if seen:
                uses = sorted(seen)
    if required_scope and uses is not None and required_scope not in uses:
        _add(findings, "missing_license_scope",
             f"license credential does not cover required scope {required_scope}",
             field="license.uses", required_scope=required_scope)
    return {"credential_sha256": credential, "uses": uses}


def _version_report(side: dict, prefix: str, host_versions, findings: list) -> dict:
    if "schemaVersion" not in side:
        schema = {"declared": None, "effective": CURRENT_SCHEMA_VERSION,
                  "class": "omitted"}
    else:
        value = side["schemaVersion"]
        if type(value) is not int or value < 1:
            schema = {"declared": None, "effective": None, "class": "invalid"}
            _add(findings, "invalid_schema_version",
                 f"{prefix}schemaVersion must be an integer >= 1",
                 field=prefix + "schemaVersion")
        elif value < CURRENT_SCHEMA_VERSION:
            schema = {"declared": value, "effective": value, "class": "legacy"}
        elif value == CURRENT_SCHEMA_VERSION:
            schema = {"declared": value, "effective": value, "class": "current"}
        else:
            schema = {"declared": value, "effective": value, "class": "future"}
            _add(findings, "future_schema_version",
                 "schemaVersion is newer than supported; preserve it read-only",
                 field=prefix + "schemaVersion", declared=value,
                 supported=CURRENT_SCHEMA_VERSION)

    if "processVersion" not in side:
        process = {"declared": None, "effective": DEFAULT_PROCESS_VERSION,
                   "class": "omitted"}
    else:
        value = side["processVersion"]
        if type(value) is not int or value < 1:
            process = {"declared": None, "effective": None, "class": "invalid"}
            _add(findings, "invalid_process_version",
                 f"{prefix}processVersion must be an integer >= 1",
                 field=prefix + "processVersion")
        elif value not in KNOWN_PROCESS_VERSIONS:
            process = {"declared": value, "effective": value, "class": "future"}
            _add(findings, "future_process_version",
                 "processVersion is not supported by this build",
                 field=prefix + "processVersion", declared=value,
                 supported=list(KNOWN_PROCESS_VERSIONS))
        else:
            process = {"declared": value, "effective": value,
                       "class": "legacy" if value == DEFAULT_PROCESS_VERSION else "current"}

    if (process["effective"] in KNOWN_PROCESS_VERSIONS and host_versions is not None
            and process["effective"] not in host_versions):
        _add(findings, "process_version_unavailable",
             "effective processVersion is not offered by hostProcessVersions",
             field=prefix + "processVersion", effective=process["effective"],
             available=list(host_versions))
    return {"schemaVersion": schema, "processVersion": process}


def _check_side(value, name: str, host_versions, findings: list):
    prefix = name + "."
    if not isinstance(value, dict):
        _add(findings, "invalid_type", f"{name} must be an object", field=name)
        return None
    _check_fields(value, SIDE_FIELDS, SIDE_OPTIONAL, findings, prefix=prefix)
    versions = _version_report(value, prefix, host_versions, findings)
    return {
        "schemaVersion": versions["schemaVersion"],
        "processVersion": versions["processVersion"],
        "input_sha256": _digest(findings, value, "input_sha256", prefix=prefix),
        "preview_sha256": _digest(findings, value, "preview_sha256", prefix=prefix),
        "export_sha256": _digest(findings, value, "export_sha256", prefix=prefix),
    }


def _check_work(record, index: int, host_versions, seen_works: dict,
                work_history: dict | None = None) -> dict:
    findings = []
    empty_pairing = {
        "schemaVersion": False, "processVersion": False,
        "input_sha256": False, "preview_sha256": False, "export_sha256": False,
        "all_match": False,
    }
    if not isinstance(record, dict):
        _add(findings, "invalid_type", "work record must be an object", field="$")
        return {"section": "works", "record": index, "eligible": False,
                "original": None, "replay": None, "pairing": empty_pairing,
                "license": None, "findings": findings}

    _check_fields(record, WORK_FIELDS, set(), findings)
    work_id = _token(findings, record, "work")
    if work_id is not None:
        first = seen_works.setdefault(work_id, index)
        if first != index:
            _add(findings, "repeated_work", "work identifier repeats an earlier record",
                 field="work", first_record=first)
    source = _token(findings, record, "source")
    if source is not None and work_history is not None:
        work_history["sources"].setdefault(source, []).append(index)
    license_report = _check_license(record, "research", findings)

    original = (_check_side(record["original"], "original", host_versions, findings)
                if "original" in record else None)
    replay = (_check_side(record["replay"], "replay", host_versions, findings)
              if "replay" in record else None)
    if work_history is not None:
        for side_name, side_report in (("original", original), ("replay", replay)):
            if side_report is None:
                continue
            for digest_name in ("input_sha256", "preview_sha256", "export_sha256"):
                value = side_report[digest_name]
                if value is not None:
                    work_history["digests"].setdefault(value, []).append({
                        "work_record": index,
                        "side": side_name,
                        "digest": digest_name,
                    })

    pairing = dict(empty_pairing)
    if original is not None and replay is not None:
        for field in ("schemaVersion", "processVersion"):
            left = original[field]["effective"]
            right = replay[field]["effective"]
            if left is not None and right is not None:
                pairing[field] = left == right
                if left != right:
                    _add(findings, "version_pair_mismatch",
                         f"original and replay {field} differ", field=field,
                         original=left, replay=right)
        for field, code in (
            ("input_sha256", "input_digest_mismatch"),
            ("preview_sha256", "preview_digest_mismatch"),
            ("export_sha256", "export_digest_mismatch"),
        ):
            left = original[field]
            right = replay[field]
            if left is not None and right is not None:
                pairing[field] = left == right
                if left != right:
                    _add(findings, code,
                         f"original and replay {field} differ", field=field,
                         original=left, replay=right)
        pairing["all_match"] = all(pairing[field] for field in (
            "schemaVersion", "processVersion", "input_sha256",
            "preview_sha256", "export_sha256"))
    return {"section": "works", "record": index, "eligible": not findings,
            "original": original, "replay": replay, "pairing": pairing,
            "license": license_report, "findings": findings}


def _check_sample(record, index: int, state: dict,
                  work_history: dict | None = None) -> dict:
    findings = []
    if not isinstance(record, dict):
        _add(findings, "invalid_type", "sample record must be an object", field="$")
        return {"section": "samples", "record": index, "eligible": False,
                "use": None, "split": None, "history": None, "training": None,
                "kind": None, "license": None, "findings": findings}

    _check_fields(record, SAMPLE_FIELDS, set(), findings)
    sample_id = _token(findings, record, "sample")
    if sample_id is not None:
        first = state["samples"].setdefault(sample_id, index)
        if first != index:
            _add(findings, "repeated_sample", "sample identifier repeats an earlier record",
                 field="sample", first_record=first)
    sha256 = _digest(findings, record, "sha256")
    if sha256 is not None:
        first = state["sha256"].setdefault(sha256, index)
        if first != index:
            _add(findings, "repeated_sha256", "sha256 repeats an earlier record",
                 field="sha256", first_record=first)
    source = _token(findings, record, "source")
    session = _token(findings, record, "session")
    family = _token(findings, record, "family")

    subjects = None
    if "subjects" in record:
        raw = record["subjects"]
        if not isinstance(raw, list) or not raw:
            _add(findings, "invalid_subjects",
                 "subjects must be a non-empty array", field="subjects")
        else:
            values = []
            seen_subjects = set()
            ok = True
            for item in raw:
                if not (isinstance(item, str) and TOKEN_RE.fullmatch(item)):
                    _add(findings, "invalid_anonymous_id",
                         "subjects entries must be 32 lowercase hexadecimal characters",
                         field="subjects")
                    ok = False
                elif item in seen_subjects:
                    _add(findings, "duplicate_subject",
                         "subjects contains a duplicate identifier", field="subjects")
                    ok = False
                else:
                    seen_subjects.add(item)
                    values.append(item)
            if ok:
                subjects = values

    kind = None
    if "kind" in record:
        value = record["kind"]
        if isinstance(value, str) and value in KINDS:
            kind = value
        else:
            _add(findings, "invalid_kind", "kind is not a supported sample kind",
                 field="kind")

    roll = None
    roll_present = "roll" in record
    roll_valid = False
    if roll_present:
        value = record["roll"]
        if value is None:
            roll_valid = True
        elif isinstance(value, str) and TOKEN_RE.fullmatch(value):
            roll = value
            roll_valid = True
        else:
            _add(findings, "invalid_anonymous_id",
                 "roll must be null or 32 lowercase hexadecimal characters",
                 field="roll")
    if kind in ("film", "scan") and roll_present and record["roll"] is None:
        _add(findings, "missing_roll",
             "film and scan samples require a roll identifier", field="roll")
        roll_valid = False

    split = None
    if "split" in record:
        value = record["split"]
        if isinstance(value, str) and value in SPLITS:
            split = value
        else:
            _add(findings, "invalid_split", "split is not a supported split", field="split")
    history = None
    if "history" in record:
        value = record["history"]
        if isinstance(value, str) and value in HISTORIES:
            history = value
        else:
            _add(findings, "invalid_history", "history is not a supported status",
                 field="history")
    training = None
    if "training" in record:
        value = record["training"]
        if isinstance(value, str) and value in TRAININGS:
            training = value
        else:
            _add(findings, "invalid_training", "training is not a supported status",
                 field="training")
    use = None
    if "use" in record:
        value = record["use"]
        if isinstance(value, str) and value in USES:
            use = value
        else:
            _add(findings, "invalid_use", "use is not a supported usage class", field="use")

    if "approved" in record and record["approved"] is not True:
        _add(findings, "use_not_approved", "approved must be the boolean true",
             field="approved")

    if split in ("validation", "sealed") and history is not None and training is not None:
        if history != "unseen" or training != "excluded":
            _add(findings, "uncertain_independence",
                 "validation and sealed splits require unseen history and excluded training",
                 field="split", split=split, history=history, training=training)

    if use is not None and split is not None:
        if (split == "sealed") != (use == "sealed"):
            _add(findings, "use_split_mismatch",
                 "sealed split and sealed use must coincide", field="use",
                 split=split, use=use)
        elif use == "history_seen" and split != "explore":
            _add(findings, "use_split_mismatch",
                 "history_seen use requires the explore split", field="use",
                 split=split, use=use)
        elif use == "display" and split != "explore":
            _add(findings, "use_split_mismatch",
                 "display use requires the explore split", field="use",
                 split=split, use=use)
        if use == "history_seen" and history is not None and history not in ("selected", "opened"):
            _add(findings, "history_seen_mismatch",
                 "history_seen use requires selected or opened history",
                 field="history", history=history)

    required_scope = REQUIRED_SCOPE.get(use) if use is not None else None
    license_report = _check_license(record, required_scope, findings)

    # Works are historical replay records. A validation/sealed sample that
    # reuses a work's source or any original/replay evidence digest is not an
    # unseen holdout. Report every matching work side; explore reuse is allowed.
    if split in ("validation", "sealed") and work_history is not None:
        if source is not None:
            for work_record in work_history["sources"].get(source, ()):
                _add(findings, "historical_source_conflict",
                     f"{split} sample source matches historical work {work_record}",
                     field="source", work_record=work_record)
        if sha256 is not None:
            for match in work_history["digests"].get(sha256, ()):
                _add(findings, "historical_digest_conflict",
                     f"{split} sample sha256 matches historical work "
                     f"{match['work_record']} {match['side']}.{match['digest']}",
                     field="sha256", work_record=match["work_record"],
                     work_side=match["side"], work_digest=match["digest"])

    group_fields_valid = (
        split is not None and source is not None and session is not None
        and family is not None and subjects is not None and roll_valid
        and not (kind in ("film", "scan") and roll is None)
    )
    if group_fields_valid:
        keys = [("source", source), ("session", session), ("family", family)]
        if roll is not None:
            keys.append(("roll", roll))
        keys.extend(("subject", subject) for subject in subjects)
        for key, value in keys:
            first, first_split = state["groups"].setdefault((key, value), (index, split))
            if first != index and first_split != split:
                _add(findings, "repeated_group",
                     f"{key} appears in more than one split", group=key,
                     first_record=first, first_split=first_split)

    return {"section": "samples", "record": index, "eligible": not findings,
            "use": use, "split": split, "history": history, "training": training,
            "kind": kind, "license": license_report, "findings": findings}


def _finish(report: dict) -> dict:
    items = report["items"]
    works = [item for item in items if item["section"] == "works"]
    samples = [item for item in items if item["section"] == "samples"]
    top_findings = report["findings"]
    item_findings = sum(len(item["findings"]) for item in items)
    report["summary"] = {
        "works": {
            "total": len(works),
            "eligible": sum(1 for item in works if item["eligible"]),
            "ineligible": sum(1 for item in works if not item["eligible"]),
        },
        "samples": {
            "total": len(samples),
            "eligible": sum(1 for item in samples if item["eligible"]),
            "ineligible": sum(1 for item in samples if not item["eligible"]),
            "by_use": {name: sum(1 for item in samples if item.get("use") == name)
                       for name in USES},
            "by_split": {name: sum(1 for item in samples if item.get("split") == name)
                         for name in SPLITS},
        },
        "finding_count": len(top_findings) + item_findings,
    }
    passed = (not top_findings and bool(works) and bool(samples)
              and all(item["eligible"] for item in items))
    report["passed"] = passed
    report["exit_code"] = 0 if passed else 1
    return report


def check_manifest(data: bytes) -> dict:
    """Validate anonymous manifest bytes and return a JSON-serializable report."""
    report = {
        "tool": "check_replay_manifest",
        "format": FORMAT,
        "passed": False,
        "exit_code": 1,
        "manifest_sha256": hashlib.sha256(data).hexdigest(),
        "host_process_versions": None,
        "findings": [],
        "items": [],
        "summary": {},
    }
    value, duplicates, error = parse_json_bytes(data)
    if duplicates:
        for duplicate in duplicates:
            report["findings"].append({
                "code": "duplicate_key",
                "path": duplicate["path"],
                "key": duplicate["key"],
                "occurrences": duplicate["occurrences"],
                "detail": "duplicate key in JSON object",
            })
        return _finish(report)
    if error is not None:
        report["findings"].append(error)
        return _finish(report)
    if not isinstance(value, dict):
        _add(report["findings"], "invalid_type",
             "manifest root must be a JSON object", field="$")
        return _finish(report)

    top = report["findings"]
    _check_fields(value, TOP_FIELDS, {"hostProcessVersions"}, top)
    if "format" in value:
        if not (isinstance(value["format"], str) and value["format"] == FORMAT):
            _add(top, "invalid_format", "unsupported manifest format", field="format")

    host_versions = list(DEFAULT_HOST_PROCESS_VERSIONS)
    if "hostProcessVersions" in value:
        raw = value["hostProcessVersions"]
        if not isinstance(raw, list):
            _add(top, "invalid_host_process_versions",
                 "hostProcessVersions must be an array", field="hostProcessVersions")
            host_versions = None
        else:
            seen = set()
            ok = True
            for item in raw:
                if type(item) is not int or item not in KNOWN_PROCESS_VERSIONS:
                    _add(top, "invalid_host_process_versions",
                         "hostProcessVersions entries must be known process versions",
                         field="hostProcessVersions")
                    ok = False
                elif item in seen:
                    _add(top, "duplicate_host_process_version",
                         "hostProcessVersions contains a duplicate",
                         field="hostProcessVersions")
                    ok = False
                else:
                    seen.add(item)
            host_versions = sorted(seen) if ok else None
    report["host_process_versions"] = host_versions

    history = {"sources": {}, "digests": {}}
    if "works" in value:
        works = value["works"]
        if not isinstance(works, list):
            _add(top, "invalid_type", "works must be an array", field="works")
        else:
            if not works:
                _add(top, "empty_section",
                     "works must contain at least one record", field="works")
            seen_works = {}
            for index, record in enumerate(works, 1):
                report["items"].append(_check_work(record, index, host_versions,
                                                   seen_works, history))

    if "samples" in value:
        samples = value["samples"]
        if not isinstance(samples, list):
            _add(top, "invalid_type", "samples must be an array", field="samples")
        else:
            if not samples:
                _add(top, "empty_section",
                     "samples must contain at least one record", field="samples")
            state = {"samples": {}, "sha256": {}, "groups": {}}
            for index, record in enumerate(samples, 1):
                report["items"].append(_check_sample(record, index, state, history))
            if samples:
                split_counts = {name: 0 for name in SPLITS}
                for item in report["items"]:
                    if item["section"] == "samples" and item["split"] in split_counts:
                        split_counts[item["split"]] += 1
                for name in SPLITS:
                    if split_counts[name] == 0:
                        _add(top, "empty_split",
                             f"split {name} must be nonempty", field="samples",
                             split=name)
    return _finish(report)


def _error_report(code: str, detail: str, exit_code: int) -> dict:
    return {
        "tool": "check_replay_manifest",
        "format": FORMAT,
        "passed": False,
        "exit_code": exit_code,
        "manifest_sha256": None,
        "host_process_versions": None,
        "findings": [{"code": code, "detail": detail}],
        "items": [],
        "summary": {
            "works": {"total": 0, "eligible": 0, "ineligible": 0},
            "samples": {"total": 0, "eligible": 0, "ineligible": 0,
                        "by_use": {name: 0 for name in USES},
                        "by_split": {name: 0 for name in SPLITS}},
            "finding_count": 1,
        },
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path,
                        help="path to the anonymous JSON manifest")
    args = parser.parse_args(argv)
    try:
        data = args.manifest.read_bytes()
    except OSError:
        report = _error_report("input_unreadable", "cannot read manifest", 2)
        print(json.dumps(report, sort_keys=True, allow_nan=False))
        return 2
    report = check_manifest(data)
    print(json.dumps(report, sort_keys=True, allow_nan=False))
    return report["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
