#!/usr/bin/env python3
"""Read-only consistency audit for the minilab material catalog.

The audit compares two profile-pin policies:

* ``strict``  -- profile bytes must match their FNV-1a 64-bit pin exactly.
* ``newline`` -- raw bytes or one uniform LF/CRLF conversion may match.

Binary LUT tables are always checked byte for byte.  Duplicate keys in any
JSON object are rejected before a dictionary can overwrite an earlier value.
The tool never writes to the audited resources tree.  An optional report is
written atomically to a path outside that tree.

Exit codes: 0 clean, 1 consistency findings, 2 usage or I/O failure.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import struct
import sys
import tempfile

MASK = (1 << 64) - 1
FNV_OFFSET = 14695981039346656037
FNV_PRIME = 1099511628211
SIDE = 65
TABLE_BYTES = {
    "float16": 28 + SIDE ** 3 * 3 * 2,
    "float32": 28 + SIDE ** 3 * 3 * 4,
}
PIN_RE = re.compile(r"^[0-9a-f]{16}$")
POLICIES = ("strict", "newline")
DEFAULT_POLICY = "newline"
PROFILE_CLASSES = (
    "raw-match",
    "newline-only",
    "mixed-newlines",
    "irregular-newline",
    "content-change",
    "missing",
    "unreadable",
    "invalid-pin",
)


def fnv1a64(data: bytes) -> str:
    """FNV-1a 64-bit digest in the engine's 16-lowercase-hex form."""
    h = FNV_OFFSET
    prime = FNV_PRIME
    mask = MASK
    for byte in data:
        h = ((h ^ byte) * prime) & mask
    return f"{h:016x}"


class _Pairs(list):
    """JSON object represented as ordered pairs before duplicate checks."""

    __slots__ = ()


class _DocumentError(ValueError):
    def __init__(self, code: str, detail: str):
        self.code = code
        self.detail = detail
        super().__init__(detail)


def _reject_constant(text: str) -> None:
    raise _DocumentError("invalid-json", f"non-standard JSON constant {text!r}")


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


def parse_json_document(data: bytes):
    """Return ``(value, duplicates, error)`` without collapsing duplicates.

    ``duplicates`` lists every repeated key with its object path and occurrence
    indices, including nested objects.  When any duplicate exists, ``value`` is
    ``None`` so callers never receive a dictionary folded by last-key-wins.
    ``error`` is ``None`` or ``{"code": ..., "detail": ...}``.
    """
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        return None, [], {"code": "invalid-utf8",
                          "detail": f"invalid UTF-8 at byte {exc.start}"}
    try:
        parsed = json.loads(text, object_pairs_hook=_Pairs,
                            parse_constant=_reject_constant)
        duplicates = []
        value = _convert_pairs(parsed, "$", duplicates)
    except _DocumentError as exc:
        return None, [], {"code": exc.code, "detail": exc.detail}
    except json.JSONDecodeError as exc:
        return None, [], {"code": "invalid-json",
                          "detail": f"{exc.msg} at line {exc.lineno} column {exc.colno}"}
    except RecursionError:
        return None, [], {"code": "invalid-json",
                          "detail": "JSON nesting is too deep"}
    except ValueError as exc:
        return None, [], {"code": "invalid-json", "detail": str(exc)}
    if duplicates:
        return None, duplicates, None
    return value, duplicates, None


def safe_component(name) -> bool:
    """Reject names that could escape the catalog directory."""
    if not isinstance(name, str) or not name or name in (".", ".."):
        return False
    if any(char in name for char in ("/", "\\", "\x00", ":")):
        return False
    return ".." not in name


def _is_int(value) -> bool:
    return type(value) is int


def _valid_pin(value) -> bool:
    return isinstance(value, str) and PIN_RE.fullmatch(value) is not None


def _json_number(value: float):
    return float(value) if math.isfinite(value) else str(value)


def _os_detail(exc: OSError) -> str:
    return exc.strerror or type(exc).__name__


def _duplicate_detail(duplicate: dict) -> str:
    return (f"duplicate key {duplicate['key']!r} in JSON object at "
            f"{duplicate['path']} (occurrences {duplicate['occurrences']})")


def classify_profile_bytes(data: bytes, pin: str) -> dict:
    """Classify profile bytes against a valid pin.

    Returns ``classification``, ``raw_hash``, ``alternate_hash``, ``direction``
    and ``detail``.  Raw matches win; otherwise only a uniform LF/CRLF
    conversion is tried, and mixed or bare-CR line endings are rejected.
    """
    raw_hash = fnv1a64(data)
    if raw_hash == pin:
        return {"classification": "raw-match", "raw_hash": raw_hash,
                "alternate_hash": None, "direction": None,
                "detail": "raw bytes match the pin"}
    lf = data.count(b"\n")
    crlf = data.count(b"\r\n")
    cr = data.count(b"\r")
    if lf == 0:
        if cr:
            return {"classification": "irregular-newline", "raw_hash": raw_hash,
                    "alternate_hash": None, "direction": None,
                    "detail": "CR-only line endings"}
        return {"classification": "content-change", "raw_hash": raw_hash,
                "alternate_hash": None, "direction": None,
                "detail": "raw bytes differ and contain no newline to normalize"}
    if crlf and crlf != lf:
        return {"classification": "mixed-newlines", "raw_hash": raw_hash,
                "alternate_hash": None, "direction": None,
                "detail": f"mixed line endings: {crlf} CRLF of {lf} LF"}
    if cr != crlf:
        return {"classification": "irregular-newline", "raw_hash": raw_hash,
                "alternate_hash": None, "direction": None,
                "detail": f"bare CR byte(s): {cr - crlf}"}
    if crlf:
        direction = "CRLF->LF"
        alternate = data.replace(b"\r\n", b"\n")
    else:
        direction = "LF->CRLF"
        alternate = data.replace(b"\n", b"\r\n")
    alternate_hash = fnv1a64(alternate)
    if alternate_hash == pin:
        return {"classification": "newline-only", "raw_hash": raw_hash,
                "alternate_hash": alternate_hash, "direction": direction,
                "detail": f"raw bytes differ; uniform {direction} conversion matches the pin"}
    return {"classification": "content-change", "raw_hash": raw_hash,
            "alternate_hash": alternate_hash, "direction": direction,
            "detail": f"raw and {direction} hashes differ from the pin"}


def parse_table_header(data: bytes) -> dict:
    """Validate the 28-byte LUT header checked by the engine loader."""
    if len(data) < 28:
        detail = f"header truncated ({len(data)} bytes)"
        return {"valid": False, "side": None, "lo": [], "hi": [],
                "problems": [detail], "detail": detail}
    side = struct.unpack_from("<i", data, 0)[0]
    lo = struct.unpack_from("<3f", data, 4)
    hi = struct.unpack_from("<3f", data, 16)
    problems = []
    if side != SIDE:
        problems.append(f"side {side} is not {SIDE}")
    for channel in range(3):
        if not math.isfinite(lo[channel]) or not math.isfinite(hi[channel]):
            problems.append(f"channel {channel} domain is not finite")
        elif not hi[channel] > lo[channel]:
            problems.append(f"channel {channel} hi <= lo")
    return {"valid": not problems, "side": side,
            "lo": [_json_number(value) for value in lo],
            "hi": [_json_number(value) for value in hi],
            "problems": problems}


def _problem(code: str, path: str, detail: str, reference=None, **extra) -> dict:
    record = {"code": code, "path": path, "detail": detail}
    if reference is not None:
        record["reference"] = reference
    record.update(extra)
    return record


def _problem_sort_key(problem: dict):
    return (problem.get("path") or "", problem.get("reference") or "",
            problem.get("code") or "", problem.get("detail") or "")


class _Audit:
    def __init__(self, root: Path):
        self.root = root
        self.common = []
        self.policy_specific = {name: [] for name in POLICIES}
        self.documents = []
        self.document_labels = set()
        self.profile_checks = []
        self.table_checks = []
        self.profile_cache = {}
        self.catalog = {
            "checked": False,
            "pairs": 0,
            "entries": 0,
            "table_references": 0,
            "unique_tables": 0,
            "shared_tables": [],
            "profile_references": 0,
            "direct_profile_references": 0,
            "base_profile_references": 0,
            "unique_profiles": 0,
            "profile_classifications": {},
        }

    def common_problem(self, code: str, path: str, detail: str,
                       reference=None, **extra) -> None:
        self.common.append(_problem(code, path, detail, reference, **extra))

    def policy_problem(self, policy: str, code: str, path: str, detail: str,
                       reference=None, **extra) -> None:
        self.policy_specific[policy].append(
            _problem(code, path, detail, reference, **extra))

    def record_document(self, label: str, status: str,
                        duplicates=None, detail=None) -> None:
        if label in self.document_labels:
            return
        self.document_labels.add(label)
        record = {"path": label, "status": status}
        if duplicates:
            record["duplicates"] = duplicates
        if detail:
            record["detail"] = detail
        self.documents.append(record)

    def load_index(self):
        label = "minilab/index.json"
        path = self.root / "minilab" / "index.json"
        if not path.is_file():
            self.record_document(label, "missing", detail="minilab/index.json is missing")
            self.common_problem("index-missing", label, "minilab/index.json is missing")
            return None
        try:
            raw = path.read_bytes()
        except OSError as exc:
            detail = f"cannot read: {_os_detail(exc)}"
            self.record_document(label, "unreadable", detail=detail)
            self.common_problem("index-unreadable", label, detail)
            return None
        value, duplicates, error = parse_json_document(raw)
        if error is not None:
            self.record_document(label, error["code"], detail=error["detail"])
            self.common_problem(error["code"], label, error["detail"])
            return None
        if duplicates:
            self.record_document(label, "duplicate-keys", duplicates=duplicates)
            for duplicate in duplicates:
                self.common_problem("duplicate-key", label, _duplicate_detail(duplicate),
                                    duplicate=duplicate)
            return None
        self.record_document(label, "ok")
        if not isinstance(value, dict):
            self.common_problem("index-schema", label, "index root is not a JSON object")
            return None
        if not (_is_int(value.get("version")) and value.get("version") == 1):
            self.common_problem("index-schema", label,
                                f"version {value.get('version')!r} is not 1")
            return None
        pairs = value.get("pairs")
        if not isinstance(pairs, dict):
            self.common_problem("index-schema", label,
                                "pairs is missing or not an object")
            return None
        if not pairs:
            self.common_problem("index-empty", label, "pairs is empty")
            return None
        self.catalog["checked"] = True
        return pairs

    def profile_document(self, stock: str) -> dict:
        cached = self.profile_cache.get(stock)
        if cached is not None:
            return cached
        local = self.root / "profiles" / f"{stock}.json"
        overlay = self.root.parent / "resources_product" / "profiles" / f"{stock}.json"
        if local.is_file():
            path, label, source = local, f"profiles/{stock}.json", "resources"
        elif overlay.is_file():
            path, label, source = overlay, f"resources_product/profiles/{stock}.json", "resources_product"
        else:
            path, label, source = None, f"profiles/{stock}.json", None
        info = {
            "stock": stock, "path": path, "label": label, "source": source,
            "exists": path is not None, "readable": False, "data": None,
            "value": None, "duplicates": [], "error": None, "doc_ok": False,
            "derived_from": None, "derived_issue": False,
        }
        if path is None:
            self.record_document(
                label, "missing",
                detail="profile file not found in resources/profiles or resources_product/profiles")
            self.profile_cache[stock] = info
            return info
        try:
            data = path.read_bytes()
        except OSError as exc:
            detail = f"cannot read: {_os_detail(exc)}"
            info["error"] = {"code": "profile-unreadable", "detail": detail}
            self.record_document(label, "unreadable", detail=detail)
            self.profile_cache[stock] = info
            return info
        info["readable"] = True
        info["data"] = data
        value, duplicates, error = parse_json_document(data)
        if error is not None:
            info["error"] = error
            self.record_document(label, error["code"], detail=error["detail"])
            self.common_problem(error["code"], label, error["detail"])
            self.profile_cache[stock] = info
            return info
        if duplicates:
            info["duplicates"] = duplicates
            self.record_document(label, "duplicate-keys", duplicates=duplicates)
            for duplicate in duplicates:
                self.common_problem("duplicate-key", label, _duplicate_detail(duplicate),
                                    duplicate=duplicate)
            self.profile_cache[stock] = info
            return info
        if not isinstance(value, dict):
            detail = "profile root is not a JSON object"
            info["error"] = {"code": "invalid-json", "detail": detail}
            self.record_document(label, "invalid-json", detail=detail)
            self.common_problem("invalid-json", label, detail)
            self.profile_cache[stock] = info
            return info
        info["value"] = value
        info["doc_ok"] = True
        self.record_document(label, "ok")
        if "derived_from" in value:
            base = value["derived_from"]
            if not (isinstance(base, str) and base and safe_component(base)):
                info["derived_issue"] = True
                self.common_problem("profile-invalid-derived-from", label,
                                    f"invalid derived_from {base!r}")
            else:
                info["derived_from"] = base
        self.profile_cache[stock] = info
        return info

    def check_profile(self, *, kind: str, role: str, stock: str, pin,
                      pair: str, space: str) -> dict:
        reference = f"{pair} [{space}] {role}" + (" base" if kind == "base" else "")
        info = self.profile_document(stock)
        record = {
            "kind": kind, "role": role, "pair": pair, "space": space,
            "stock": stock, "profile": info["label"], "source": info["source"],
            "reference": reference, "pin": pin, "classification": None,
            "raw_hash": None, "alternate_hash": None, "direction": None,
            "detail": None, "policy_ok": {"strict": False, "newline": False},
        }
        self.profile_checks.append(record)
        if info["path"] is None:
            record["classification"] = "missing"
            record["detail"] = "profile file is missing"
            code = "profile-missing" if kind == "direct" else "base-profile-missing"
            self.common_problem(code, info["label"], record["detail"],
                                reference=reference, classification="missing")
            return record
        if not info["readable"]:
            record["classification"] = "unreadable"
            record["detail"] = (info["error"]["detail"] if info["error"]
                                else "profile file is unreadable")
            code = "profile-unreadable" if kind == "direct" else "base-profile-unreadable"
            self.common_problem(code, info["label"], record["detail"],
                                reference=reference, classification="unreadable")
            return record
        if pin is None:
            record["classification"] = "invalid-pin"
            record["detail"] = "profile pin is missing or invalid"
            return record
        result = classify_profile_bytes(info["data"], pin)
        record.update({
            "classification": result["classification"],
            "raw_hash": result["raw_hash"],
            "alternate_hash": result["alternate_hash"],
            "direction": result["direction"],
            "detail": result["detail"],
        })
        classification = result["classification"]
        if classification == "raw-match":
            record["policy_ok"] = {"strict": True, "newline": True}
            return record
        if classification == "newline-only":
            record["policy_ok"] = {"strict": False, "newline": True}
            code = "profile-newline-only" if kind == "direct" else "base-newline-only"
            self.policy_problem(
                "strict", code, info["label"], result["detail"],
                reference=reference, classification=classification,
                direction=result["direction"], raw_hash=result["raw_hash"],
                alternate_hash=result["alternate_hash"], pin=pin)
            return record
        code_map = {
            "direct": {
                "mixed-newlines": "profile-mixed-newlines",
                "irregular-newline": "profile-irregular-newline",
                "content-change": "profile-content-change",
            },
            "base": {
                "mixed-newlines": "base-mixed-newlines",
                "irregular-newline": "base-irregular-newline",
                "content-change": "base-content-change",
            },
        }
        code = code_map[kind][classification]
        self.common_problem(
            code, info["label"], result["detail"], reference=reference,
            classification=classification, raw_hash=result["raw_hash"],
            alternate_hash=result["alternate_hash"], pin=pin)
        return record

    def audit_tables(self, table_refs: list) -> None:
        groups = {}
        for ref in table_refs:
            groups.setdefault(ref["file"], []).append(ref)
        self.catalog["table_references"] = len(table_refs)
        self.catalog["unique_tables"] = len(groups)
        shared = []
        for file_name in sorted(groups):
            refs = groups[file_name]
            if len(refs) > 1:
                shared.append({"file": file_name,
                               "references": [ref["reference"] for ref in refs]})
        self.catalog["shared_tables"] = shared
        for file_name in sorted(groups):
            refs = groups[file_name]
            label = f"minilab/{file_name}"
            path = self.root / "minilab" / file_name
            check = {
                "file": file_name, "path": label,
                "references": [ref["reference"] for ref in refs],
                "exists": False, "bytes": None, "raw_hash": None,
                "header": None, "outcomes": {},
            }
            data = None
            read_error = None
            if path.is_file():
                check["exists"] = True
                try:
                    data = path.read_bytes()
                except OSError as exc:
                    read_error = _os_detail(exc)
                else:
                    check["bytes"] = len(data)
                    check["raw_hash"] = fnv1a64(data)
                    check["header"] = parse_table_header(data)
            for ref in refs:
                issues = []
                details = []
                if not check["exists"]:
                    issues.append("table-missing")
                    details.append(f"table {file_name} is missing or not a regular file")
                elif read_error is not None:
                    issues.append("table-unreadable")
                    details.append(f"table {file_name} cannot be read: {read_error}")
                else:
                    dtype = ref["dtype"]
                    if dtype is not None:
                        expected = TABLE_BYTES[dtype]
                        if len(data) != expected:
                            issues.append("table-size")
                            details.append(
                                f"table {file_name} is {len(data)} bytes, "
                                f"expected {expected} for {dtype}")
                    expected_hash = ref["hash"]
                    if expected_hash is not None and check["raw_hash"] != expected_hash:
                        issues.append("table-hash")
                        details.append(
                            f"table {file_name} FNV-1a {check['raw_hash']} "
                            f"!= pin {expected_hash}")
                    header = check["header"]
                    if header is not None and not header["valid"]:
                        issues.append("table-header")
                        details.append(
                            f"table {file_name} header invalid: "
                            f"{'; '.join(header['problems'])}")
                check["outcomes"][ref["reference"]] = issues
                for code, detail in zip(issues, details):
                    self.common_problem(code, label, detail,
                                        reference=ref["reference"], file=file_name)
            self.table_checks.append(check)

    def audit_pairs(self, pairs: dict) -> None:
        table_refs = []
        for pair in sorted(pairs):
            spaces = pairs[pair]
            if not isinstance(pair, str) or pair.count("|") != 1:
                self.common_problem("pair-key-invalid", "minilab/index.json",
                                    f"pair key {pair!r} is not film|paper",
                                    reference=str(pair))
                continue
            film, paper = pair.split("|")
            if not safe_component(film) or not safe_component(paper):
                self.common_problem("pair-key-invalid", "minilab/index.json",
                                    f"pair key {pair!r} has an unsafe film or paper name",
                                    reference=pair)
                continue
            if not isinstance(spaces, dict):
                self.common_problem("space-map-invalid", "minilab/index.json",
                                    f"pair {pair!r} spaces is not an object",
                                    reference=pair)
                continue
            if not spaces:
                self.common_problem("pair-empty", "minilab/index.json",
                                    f"pair {pair!r} has no space entries",
                                    reference=pair)
                continue
            self.catalog["pairs"] += 1
            for space in sorted(spaces):
                entry = spaces[space]
                reference = f"{pair} [{space}]"
                if not isinstance(space, str) or not space:
                    self.common_problem("space-key-invalid", "minilab/index.json",
                                        f"invalid space key {space!r} in pair {pair!r}",
                                        reference=reference)
                    continue
                if not isinstance(entry, dict):
                    self.common_problem("entry-invalid", "minilab/index.json",
                                        f"entry for {reference} is not an object",
                                        reference=reference)
                    continue
                self.catalog["entries"] += 1
                file_name = entry.get("file")
                if not safe_component(file_name):
                    self.common_problem("table-name-invalid", "minilab/index.json",
                                        f"invalid table file {file_name!r}",
                                        reference=reference)
                    file_name = None
                side = entry.get("side")
                if not (_is_int(side) and side == SIDE):
                    self.common_problem("entry-side", "minilab/index.json",
                                        f"side {side!r} is not {SIDE}",
                                        reference=reference)
                hash_pin = entry.get("hash")
                if not _valid_pin(hash_pin):
                    self.common_problem("entry-hash-pin", "minilab/index.json",
                                        f"invalid table hash pin {hash_pin!r}",
                                        reference=reference)
                    hash_pin = None
                dtype = entry.get("dtype", "float32")
                if not (isinstance(dtype, str) and dtype in TABLE_BYTES):
                    self.common_problem("entry-dtype", "minilab/index.json",
                                        f"unsupported dtype {dtype!r}",
                                        reference=reference)
                    dtype = None
                film_pin = entry.get("film_hash")
                if not _valid_pin(film_pin):
                    self.common_problem("entry-profile-pin", "minilab/index.json",
                                        f"invalid film_hash pin {film_pin!r}",
                                        reference=reference)
                    film_pin = None
                paper_pin = entry.get("paper_hash")
                if not _valid_pin(paper_pin):
                    self.common_problem("entry-profile-pin", "minilab/index.json",
                                        f"invalid paper_hash pin {paper_pin!r}",
                                        reference=reference)
                    paper_pin = None
                if "look_retention" in entry:
                    value = entry["look_retention"]
                    if not (_is_int(value) and value == 1):
                        self.common_problem("entry-look-retention", "minilab/index.json",
                                            f"look_retention {value!r} is not 1",
                                            reference=reference)
                if "calibration_space" in entry:
                    value = entry["calibration_space"]
                    if not (isinstance(value, str) and value):
                        self.common_problem("entry-calibration-space", "minilab/index.json",
                                            f"invalid calibration_space {value!r}",
                                            reference=reference)
                base_pins = {}
                for role, key in (("film", "film_base_hash"),
                                  ("paper", "paper_base_hash")):
                    if key in entry:
                        value = entry[key]
                        if _valid_pin(value):
                            base_pins[role] = (True, value)
                        else:
                            self.common_problem("entry-profile-pin", "minilab/index.json",
                                                f"invalid {key} pin {value!r}",
                                                reference=reference)
                            base_pins[role] = (True, None)
                    else:
                        base_pins[role] = (False, None)
                if file_name is not None:
                    table_refs.append({
                        "file": file_name, "pair": pair, "space": space,
                        "reference": f"{reference} table", "dtype": dtype,
                        "hash": hash_pin,
                    })
                for role, stock, pin in (("film", film, film_pin),
                                         ("paper", paper, paper_pin)):
                    self.check_profile(kind="direct", role=role, stock=stock,
                                       pin=pin, pair=pair, space=space)
                    info = self.profile_document(stock)
                    declared, base_pin = base_pins[role]
                    if info["doc_ok"] and not info["derived_issue"]:
                        if info["derived_from"] is not None:
                            if not declared:
                                self.common_problem(
                                    "profile-alias-without-base-hash", info["label"],
                                    f"{stock} is derived_from {info['derived_from']!r} "
                                    f"but {role}_base_hash is absent",
                                    reference=f"{reference} {role}")
                            elif base_pin is not None:
                                self.check_profile(
                                    kind="base", role=role, stock=info["derived_from"],
                                    pin=base_pin, pair=pair, space=space)
                        elif declared:
                            self.common_problem(
                                "profile-base-hash-without-alias", info["label"],
                                f"{role}_base_hash is declared but {stock} "
                                "has no derived_from",
                                reference=f"{reference} {role}")
        self.audit_tables(table_refs)

    def finish(self, policy: str) -> dict:
        counts = {kind: {name: 0 for name in PROFILE_CLASSES}
                  for kind in ("direct", "base")}
        for check in self.profile_checks:
            classification = check["classification"]
            if classification in counts[check["kind"]]:
                counts[check["kind"]][classification] += 1
        self.catalog["profile_classifications"] = counts
        self.catalog["profile_references"] = len(self.profile_checks)
        self.catalog["direct_profile_references"] = sum(
            1 for check in self.profile_checks if check["kind"] == "direct")
        self.catalog["base_profile_references"] = sum(
            1 for check in self.profile_checks if check["kind"] == "base")
        self.catalog["unique_profiles"] = len(
            {check["profile"] for check in self.profile_checks})

        policies = {}
        for name in POLICIES:
            problems = sorted(self.common + self.policy_specific[name],
                              key=_problem_sort_key)
            policies[name] = {
                "passed": not problems,
                "problem_count": len(problems),
                "problems": problems,
            }

        def key(problem):
            return (problem.get("code"), problem.get("path"),
                    problem.get("reference") or "", problem.get("detail"))

        strict_keys = {key(problem) for problem in policies["strict"]["problems"]}
        newline_keys = {key(problem) for problem in policies["newline"]["problems"]}
        strict_only = [problem for problem in policies["strict"]["problems"]
                       if key(problem) not in newline_keys]
        newline_only = [problem for problem in policies["newline"]["problems"]
                        if key(problem) not in strict_keys]
        common_count = sum(1 for problem in policies["strict"]["problems"]
                           if key(problem) in newline_keys)
        newline_only_checks = [
            {"kind": check["kind"], "pair": check["pair"], "space": check["space"],
             "role": check["role"], "stock": check["stock"],
             "profile": check["profile"], "pin": check["pin"],
             "direction": check["direction"], "reference": check["reference"]}
            for check in self.profile_checks
            if check["classification"] == "newline-only"
        ]
        comparison = {
            "strict_passed": policies["strict"]["passed"],
            "newline_passed": policies["newline"]["passed"],
            "strict_only_problems": strict_only,
            "newline_only_problems": newline_only,
            "common_problem_count": common_count,
            "newline_only_checks": newline_only_checks,
        }
        if policy == "both":
            exit_code = 0 if (policies["strict"]["passed"]
                              and policies["newline"]["passed"]) else 1
        else:
            exit_code = 0 if policies[policy]["passed"] else 1
        return {
            "schema": 1,
            "tool": "audit_material_catalog",
            "policy": policy,
            "exit_code": exit_code,
            "policies": policies,
            "comparison": comparison,
            "catalog": self.catalog,
            "documents": sorted(self.documents, key=lambda record: record["path"]),
            "profile_checks": self.profile_checks,
            "table_checks": self.table_checks,
        }


def audit_catalog(resources, policy: str = DEFAULT_POLICY) -> dict:
    """Audit a resources directory and return a JSON-serializable report."""
    if policy not in ("strict", "newline", "both"):
        raise ValueError(f"unknown policy {policy!r}")
    root = Path(resources).resolve()
    state = _Audit(root)
    pairs = state.load_index()
    if pairs is not None:
        state.audit_pairs(pairs)
    return state.finish(policy)


def report_path_error(report_path: Path, resources: Path):
    resolved = report_path.resolve()
    root = resources.resolve()
    if resolved == root or resolved.is_relative_to(root):
        return "report path must be outside the audited resources tree"
    overlay = (root.parent / "resources_product").resolve()
    if resolved.is_relative_to(overlay):
        return "report path must be outside the resources_product overlay"
    if resolved.exists() and resolved.is_dir():
        return "report path is a directory"
    if not resolved.parent.is_dir():
        return "report parent directory does not exist"
    return None


def write_report_atomic(path: Path, report: dict) -> None:
    """Write the complete report and atomically replace the target."""
    text = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".audit-report-", suffix=".tmp", dir=str(path.parent))
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _format_summary(report: dict) -> str:
    lines = [f"policy={report['policy']} exit={report['exit_code']}"]
    for name in POLICIES:
        policy = report["policies"][name]
        lines.append(f"{name}: {'PASS' if policy['passed'] else 'FAIL'} "
                     f"({policy['problem_count']} problem(s))")
    catalog = report["catalog"]
    lines.append(
        f"catalog: checked={catalog['checked']} pairs={catalog['pairs']} "
        f"entries={catalog['entries']} table_refs={catalog['table_references']} "
        f"unique_tables={catalog['unique_tables']} "
        f"shared_tables={len(catalog['shared_tables'])} "
        f"profile_refs={catalog['profile_references']} "
        f"unique_profiles={catalog['unique_profiles']}")
    comparison = report["comparison"]
    lines.append(
        f"comparison: strict_only={len(comparison['strict_only_problems'])} "
        f"newline_only={len(comparison['newline_only_problems'])} "
        f"common={comparison['common_problem_count']}")
    selected = POLICIES if report["policy"] == "both" else (report["policy"],)
    for name in selected:
        policy = report["policies"][name]
        if policy["passed"]:
            continue
        lines.append(f"{name} problems:")
        for problem in policy["problems"][:40]:
            reference = f" [{problem['reference']}]" if problem.get("reference") else ""
            lines.append(f"  {problem['code']} {problem['path']}{reference}: "
                         f"{problem['detail']}")
        if policy["problem_count"] > 40:
            lines.append(f"  ... {policy['problem_count'] - 40} more")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resources", type=Path, required=True,
                        help="resources directory containing minilab/ and profiles/")
    parser.add_argument("--policy", choices=("strict", "newline", "both"),
                        default=DEFAULT_POLICY,
                        help=f"profile pin policy to enforce (default: {DEFAULT_POLICY})")
    parser.add_argument("--report", type=Path,
                        help="write the complete JSON report atomically to this path "
                             "outside the audited tree")
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    resources = args.resources
    if not resources.exists():
        print(f"error: resources path does not exist: {resources}", file=sys.stderr)
        return 2
    if not resources.is_dir():
        print(f"error: resources path is not a directory: {resources}", file=sys.stderr)
        return 2
    root = resources.resolve()
    report_path = None
    if args.report is not None:
        error = report_path_error(args.report, root)
        if error is not None:
            print(f"error: {error}: {args.report}", file=sys.stderr)
            return 2
        report_path = args.report.resolve()
    try:
        report = audit_catalog(root, args.policy)
    except OSError as exc:
        print(f"error: audit I/O failure: {_os_detail(exc)}", file=sys.stderr)
        return 2
    print(_format_summary(report))
    if report_path is not None:
        try:
            write_report_atomic(report_path, report)
        except OSError as exc:
            print(f"error: cannot write report {args.report}: {_os_detail(exc)}",
                  file=sys.stderr)
            return 2
        except ValueError as exc:
            print(f"error: cannot serialize report: {exc}", file=sys.stderr)
            return 2
    return report["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
