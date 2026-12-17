#!/usr/bin/env python3
"""Schema validation and subprocess runner for the native rawspeed_probe CLI.

Standard library only. The probe output is one JSON line and must never carry
an input path, EXIF, camera name or pixel payload.
"""

import argparse
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path

ARMS = {"rawspeed", "libraw", "compare", "selftest", "unknown"}
STATUSES = {"ok", "match", "fallback", "rejected", "failed", "self-test-pass",
            "error"}
DECISIONS = {"adopt_rawspeed", "fallback_libraw", "reject", "none"}
REASON_RE = re.compile(r"^[A-Za-z0-9_:,;\-]*$")
METADATA_RE = re.compile(r"^[A-Za-z0-9_=.,+\- ]*$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$|^$")


def _require(cond, message):
    if not cond:
        raise ValueError(message)


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v):
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(float(v)))


def _string_list(v, name):
    _require(isinstance(v, list) and all(isinstance(x, str) for x in v),
             f"{name} must be a list of strings")
    _require(all(REASON_RE.match(x) for x in v),
             f"{name} contains unsafe text")


def validate(row, arm=None):
    """Validate one probe JSON row; raise ValueError on any contract error."""
    _require(isinstance(row, dict), "row must be an object")
    _require(row.get("schema") == 1, "schema must be 1")
    actual_arm = row.get("arm")
    _require(actual_arm in ARMS, f"bad arm: {actual_arm!r}")
    if arm is not None:
        _require(actual_arm == arm, f"arm mismatch: {actual_arm!r} != {arm!r}")

    status = row.get("status")
    decision = row.get("decision")
    _require(status in STATUSES, f"bad status: {status!r}")
    _require(decision in DECISIONS, f"bad decision: {decision!r}")
    reason = row.get("reason")
    _require(isinstance(reason, str) and REASON_RE.match(reason),
             f"bad or unsafe reason: {reason!r}")
    _require(isinstance(row.get("metadata"), str) and
             METADATA_RE.match(row["metadata"]) is not None,
             "metadata summary contains unexpected characters")
    _require(isinstance(row.get("fallback"), bool), "fallback must be bool")
    _require(isinstance(row.get("adopt"), bool), "adopt must be bool")

    for key in ("width", "height", "pixels", "oriented_width",
                "oriented_height"):
        _require(_is_int(row.get(key)) and row[key] >= 0,
                 f"{key} must be a non-negative int")
    _require(row["pixels"] == row["width"] * row["height"],
             "pixels must equal width * height")
    _require(_is_int(row.get("orientation")) and
             0 <= row["orientation"] <= 8,
             "orientation must be 0..8")
    _require(_is_int(row.get("flip")) and -1 <= row["flip"] <= 7,
             "flip must be -1..7")
    _require(isinstance(row.get("metadata"), str), "metadata must be string")
    _require(isinstance(row.get("rawspeed_version"), str) and
             row["rawspeed_version"], "missing rawspeed_version")
    _require(isinstance(row.get("libraw_version"), str) and
             row["libraw_version"], "missing libraw_version")

    for side in ("rawspeed", "libraw"):
        obj = row.get(side)
        _require(isinstance(obj, dict), f"{side} must be an object")
        _require(isinstance(obj.get("ok"), bool), f"{side}.ok must be bool")
        _require(isinstance(obj.get("skipped"), bool),
                 f"{side}.skipped must be bool")
        _require(isinstance(obj.get("error"), str) and
                 REASON_RE.match(obj["error"]),
                 f"{side}.error must be a safe code string")
        _require(not (obj["ok"] and obj["skipped"]),
                 f"{side} cannot be ok and skipped")
        stages = 0.0
        for key in ("read_ms", "table_ms", "parse_ms", "unpack_ms",
                    "adapt_ms", "total_ms"):
            _require(_is_num(obj.get(key)) and obj[key] >= 0,
                     f"{side}.{key} must be finite and >= 0")
        for key in ("read_ms", "table_ms", "parse_ms", "unpack_ms",
                    "adapt_ms"):
            stages += float(obj[key])
        _require(obj["total_ms"] + 0.01 >= stages,
                 f"{side}.total_ms must include all stages")
        if obj["skipped"]:
            _require(all(obj[k] == 0 for k in
                         ("read_ms", "table_ms", "parse_ms", "unpack_ms",
                          "adapt_ms", "total_ms")),
                     f"skipped {side} must have zero timings")
        if obj["ok"]:
            _require(not obj["error"], f"{side}.error must be empty when ok")

    compare = row.get("compare")
    _require(isinstance(compare, dict), "compare must be an object")
    for key in ("performed", "pixels_equal", "metadata_match"):
        _require(isinstance(compare.get(key), bool),
                 f"compare.{key} must be bool")
    for key in ("pixels_compared", "pixel_mismatches", "max_abs_diff"):
        _require(_is_int(compare.get(key)) and compare[key] >= 0,
                 f"compare.{key} must be a non-negative int")
    _require(isinstance(compare.get("first_mismatch"), str),
             "compare.first_mismatch must be string")
    for key in ("rawspeed_sha256", "libraw_sha256"):
        _require(isinstance(compare.get(key), str) and
                 SHA_RE.match(compare[key]), f"bad compare.{key}")
    for key in ("metadata_mismatches", "unconfirmed", "blockers"):
        _string_list(compare.get(key), f"compare.{key}")
    if compare["performed"]:
        _require(compare["pixels_equal"] ==
                 (compare["pixel_mismatches"] == 0),
                 "pixels_equal/pixel_mismatches disagree")
        if compare["pixel_mismatches"] == 0:
            _require(compare["max_abs_diff"] == 0 and
                     compare["first_mismatch"] == "",
                     "no pixel mismatches but diff fields set")
        else:
            _require(compare["max_abs_diff"] > 0 and
                     compare["first_mismatch"] != "",
                     "pixel mismatch without details")
        _require(compare["metadata_match"] ==
                 (len(compare["metadata_mismatches"]) == 0),
                 "metadata_match disagrees with mismatch list")
        _require(("pixel_mismatch" in compare["blockers"]) ==
                 (not compare["pixels_equal"]),
                 "blockers/pixels_equal disagree")
    else:
        _require(compare["pixels_compared"] == 0 and
                 compare["pixel_mismatches"] == 0 and
                 not compare["pixels_equal"],
                 "non-performed compare must be empty")

    guard = row.get("guard")
    _require(isinstance(guard, dict), "guard must be an object")
    _require(isinstance(guard.get("kind"), str) and
             REASON_RE.match(guard["kind"]), "bad guard.kind")
    for key in ("is_tiff", "is_dng", "arw6", "wrong_image"):
        _require(isinstance(guard.get(key), bool), f"guard.{key} must be bool")
    _string_list(guard.get("codes"), "guard.codes")

    rs = row["rawspeed"]
    lr = row["libraw"]
    if status == "match":
        _require(decision == "adopt_rawspeed" and row["adopt"] and
                 not row["fallback"], "match must adopt RawSpeed")
        _require(actual_arm == "compare", "match requires compare arm")
        _require(rs["ok"] and lr["ok"] and compare["performed"] and
                 compare["pixels_equal"] and compare["metadata_match"] and
                 not compare["blockers"],
                 "match requires equal pixels and confirmed metadata")
        _require(reason == "", "match reason must be empty")
        _require(_is_int(row["width"]) and row["width"] > 0,
                 "match needs positive dimensions")
        _require(row["width"] <= 1 << 20 and row["height"] <= 1 << 20,
                 "match dimensions out of range")
    elif status == "fallback":
        _require(decision == "fallback_libraw" and row["fallback"] and
                 not row["adopt"], "fallback must keep LibRaw")
        _require(actual_arm == "compare", "fallback requires compare arm")
        _require(bool(reason), "fallback requires a reason")
        _require(lr["ok"], "fallback requires a successful LibRaw arm")
        if compare["performed"]:
            _require(bool(compare["blockers"]), "fallback requires blockers")
        else:
            _require(reason in guard["codes"],
                     "uncompared fallback must name a guard code")
    elif status == "ok":
        _require(decision == "none" and not row["fallback"] and
                 not row["adopt"], "ok is a single-arm result")
        _require(actual_arm in {"rawspeed", "libraw"}, "ok arm mismatch")
        _require(not compare["performed"], "ok must not compare")
        active = rs if actual_arm == "rawspeed" else lr
        skipped = lr if actual_arm == "rawspeed" else rs
        _require(active["ok"] and not active["skipped"],
                 "ok requires active arm success")
        _require(skipped["skipped"] and not skipped["ok"],
                 "ok requires inactive arm skipped")
    elif status == "rejected":
        _require(decision in {"reject", "fallback_libraw"} and
                 not row["adopt"] and bool(reason),
                 "rejected needs reject/fallback_libraw and reason")
        _require(row["fallback"] == (decision == "fallback_libraw"),
                 "rejected fallback flag disagrees")
        if guard["arw6"]:
            _require(decision == "fallback_libraw" and row["fallback"],
                     "ARW6 must keep LibRaw")
            _require(rs["skipped"] and not rs["ok"],
                     "ARW6 must not run RawSpeed")
            _require(reason == "arw6_unsupported",
                     "ARW6 reason must be arw6_unsupported")
    elif status == "failed":
        _require(decision == "reject" and not row["fallback"] and
                 not row["adopt"] and bool(reason),
                 "failed must reject with reason")
        _require(not rs["ok"] and not lr["ok"],
                 "failed requires both arms failed/skipped")
        _require(compare["performed"] is False,
                 "failed must not compare")
    elif status == "self-test-pass":
        _require(actual_arm == "selftest" and decision == "none" and
                 reason == "", "self-test-pass contract")
    elif status == "error":
        _require(decision == "none" and not row["adopt"] and
                 not row["fallback"] and bool(reason), "error contract")
    return row


def run_probe(binary, arm, file_path, cameras=None, timeout=120, env=None):
    """Run one probe invocation and return (row, returncode, stdout, stderr).

    Enforces one-line JSON, schema validity and absence of path/basename in
    stdout/stderr.
    """
    binary = str(binary)
    args = [binary, arm]
    if arm != "selftest":
        args.append(str(file_path))
    if cameras:
        args.extend(["--cameras", str(cameras)])
    run_env = dict(os.environ)
    run_env.setdefault("OMP_NUM_THREADS", "4")
    run_env.setdefault("RAWPROBE_THREADS", "4")
    if env:
        run_env.update(env)
    proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                          env=run_env)
    out = proc.stdout
    lines = out.splitlines()
    _require(len(lines) == 1, f"expected one-line JSON, got {len(lines)} lines")
    try:
        row = json.loads(lines[0])
    except Exception as exc:
        raise ValueError(f"stdout is not JSON: {exc}") from exc
    validate(row, arm)
    if proc.stderr:
        _require(not proc.stderr.strip(),
                 f"probe wrote unexpected stderr: {proc.stderr[:120]!r}")
    if arm != "selftest":
        text = out + proc.stderr
        p = Path(file_path)
        _require(str(p) not in text and p.name not in text,
                 "probe output leaked the input path/name")
    return row, proc.returncode, out, proc.stderr


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bin", required=True, type=Path)
    ap.add_argument("--arm", required=True, choices=["rawspeed", "libraw",
                                                     "compare", "selftest"])
    ap.add_argument("--file", type=Path)
    ap.add_argument("--cameras", type=Path)
    args = ap.parse_args()
    if args.arm != "selftest" and args.file is None:
        ap.error("--file is required for non-selftest arms")
    row, code, _out, _err = run_probe(args.bin, args.arm, args.file,
                                      args.cameras)
    print(json.dumps(row, sort_keys=True))
    return 0 if code == 0 else code


if __name__ == "__main__":
    sys.exit(main())
