#!/usr/bin/env python3
"""Schema validation and subprocess runner for the native rawspeed_probe CLI.

Standard library only. The probe output is one JSON line and must never carry
an input path, EXIF, camera name or pixel payload.
"""

import argparse
import hashlib
import json
import math
import os
import re
import struct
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
ZERO_SHA = "0" * 64
FIRST_MISMATCH_RE = re.compile(r"^\d+,\d+$")
BAYER_SHA_RE = re.compile(r"(?:^| )bayer_sha256=([0-9a-f]{64})(?: |$)")
CAL_RE = re.compile(r"(?:^| )cal=(cm_present|cm_absent)(?: |$)")
CM_RE = re.compile(r"(?:^| )cm=([^ ]+)(?: |$)")
CM_SHA_RE = re.compile(r"(?:^| )cm_sha256=([0-9a-f]{64})(?: |$)")

# Must match adapter.cpp::is_hard_unsupported_code().
HARD_CODES = frozenset({
    "unsupported_dng_version", "unsupported_dng_layout",
    "unsupported_dng_samples", "unsupported_dng_bps",
    "unsupported_dng_sample_format", "unsupported_dng_compression",
    "dng_lossy_jpeg_unsupported", "unsupported_cfa_pattern",
    "unsupported_cfa_layout", "non_bayer_cfa", "active_area_invalid",
    "dng_crop_invalid", "dng_black_invalid", "dng_white_invalid",
})
GUARD_KINDS = {
    "dng_bayer", "dng_non_bayer", "tiff_bayer", "arw6", "not_raw",
    "malformed_tiff", "empty_file", "unknown",
}
WRONG_REASONS = {"not_raw_image", "not_bayer_raw", "malformed_tiff",
                 "empty_file"}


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


def _unique_list(v, name):
    _string_list(v, name)
    _require(len(v) == len(set(v)), f"{name} contains duplicates")


def _digest(v, name, allow_empty=True):
    _require(isinstance(v, str) and SHA_RE.match(v) is not None,
             f"bad {name}")
    if v == "":
        _require(allow_empty, f"{name} must not be empty")
    else:
        _require(v != ZERO_SHA, f"{name} must not be an all-zero placeholder")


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

    guard = row.get("guard")
    _require(isinstance(guard, dict), "guard must be an object")
    _require(isinstance(guard.get("kind"), str) and
             guard["kind"] in GUARD_KINDS, "bad guard.kind")
    for key in ("is_tiff", "is_dng", "arw6", "wrong_image"):
        _require(isinstance(guard.get(key), bool), f"guard.{key} must be bool")
    _unique_list(guard.get("codes"), "guard.codes")
    kind = guard["kind"]
    _require(guard["is_dng"] == (kind in {"dng_bayer", "dng_non_bayer"}),
             "guard.is_dng disagrees with guard.kind")
    if kind in {"dng_bayer", "dng_non_bayer", "tiff_bayer", "arw6"}:
        _require(guard["is_tiff"], "TIFF/DNG/ARW6 guard kind requires is_tiff")
    if kind in {"unknown", "empty_file"}:
        _require(not guard["is_tiff"] and not guard["is_dng"],
                 "non-TIFF guard kind has is_tiff/is_dng set")
    _require(guard["arw6"] == (kind == "arw6"),
             "guard.arw6 disagrees with guard.kind")
    _require(("arw6_unsupported" in guard["codes"]) == guard["arw6"],
             "guard.arw6/guard.codes disagree")
    if guard["wrong_image"]:
        _require(kind in {"not_raw", "malformed_tiff", "empty_file"},
                 "wrong_image requires not_raw/malformed_tiff/empty_file")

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
        for key in ("read_ms", "scan_ms", "table_ms", "parse_ms", "unpack_ms",
                    "adapt_ms", "total_ms"):
            _require(_is_num(obj.get(key)) and obj[key] >= 0,
                     f"{side}.{key} must be finite and >= 0")
        for key in ("read_ms", "scan_ms", "table_ms", "parse_ms", "unpack_ms",
                    "adapt_ms"):
            stages += float(obj[key])
        _require(obj["total_ms"] + 0.01 >= stages,
                 f"{side}.total_ms must include all stages")
        if obj["skipped"]:
            _require(all(obj[k] == 0 for k in
                         ("read_ms", "scan_ms", "table_ms", "parse_ms", "unpack_ms",
                          "adapt_ms", "total_ms")),
                     f"skipped {side} must have zero timings")
            _require(not obj["ok"], f"skipped {side} cannot be ok")
            if obj["error"]:
                _require(side == "rawspeed" and guard["arw6"] and
                         obj["error"] == "arw6_unsupported" and
                         reason == "arw6_unsupported",
                         f"skipped {side} has unexpected error")
        else:
            _require(obj["ok"] == (obj["error"] == ""),
                     f"{side} ok/error disagree")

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
        _digest(compare.get(key), f"compare.{key}")
    for key in ("metadata_mismatches", "unconfirmed", "blockers"):
        _unique_list(compare.get(key), f"compare.{key}")

    rs = row["rawspeed"]
    lr = row["libraw"]
    if not rs["skipped"] and not lr["skipped"]:
        _require(rs["read_ms"] == lr["read_ms"] and
                 rs["scan_ms"] == lr["scan_ms"],
                 "both arms must share one read/scan measurement")

    # Top-level dimensions/metadata/compare invariants shared by all rows.
    if row["width"] == 0:
        _require(row["height"] == 0 and row["pixels"] == 0 and
                 row["oriented_width"] == 0 and row["oriented_height"] == 0 and
                 row["orientation"] == 0 and row["flip"] == -1 and
                 row["metadata"] == "",
                 "zero-width row must keep default dimensions/metadata")
    else:
        _require(row["height"] > 0 and row["pixels"] > 0 and
                 row["width"] <= 1 << 20 and row["height"] <= 1 << 20 and
                 row["metadata"].startswith(
                     f"w={row['width']} h={row['height']} raw="),
                 "row dimensions/metadata summary disagree")
        digest_match = BAYER_SHA_RE.search(row["metadata"])
        _require(digest_match is not None,
                 "metadata summary missing bayer_sha256")
        _digest(digest_match.group(1), "metadata bayer_sha256",
                allow_empty=False)
        cal_matches = CAL_RE.findall(row["metadata"])
        _require(len(cal_matches) == 1,
                 "metadata summary must contain exactly one cal field")
        cm_matches = CM_RE.findall(row["metadata"])
        cm_sha_matches = CM_SHA_RE.findall(row["metadata"])
        if cal_matches[0] == "cm_present":
            _require(len(cm_matches) == 1 and len(cm_sha_matches) == 1,
                     "cm_present requires cm and cm_sha256 summary")
            tokens = cm_matches[0].split(",")
            _require(len(tokens) == 9, "cm summary must contain 9 values")
            values = []
            for token in tokens:
                try:
                    value = float(token)
                except ValueError as exc:
                    raise ValueError("bad cm value") from exc
                _require(math.isfinite(value), "cm value must be finite")
                values.append(value)
            _digest(cm_sha_matches[0], "metadata cm_sha256",
                    allow_empty=False)
            try:
                packed = struct.pack("<9f", *values)
            except (OverflowError, struct.error) as exc:
                raise ValueError("cm values do not fit float32") from exc
            _require(hashlib.sha256(packed).hexdigest() == cm_sha_matches[0],
                     "metadata cm/cm_sha256 mismatch")
        else:
            _require(not cm_matches and not cm_sha_matches,
                     "cm_absent must not carry cm summary")
        if 0 <= row["flip"] <= 7:
            exp_w, exp_h = ((row["height"], row["width"])
                            if row["flip"] & 4
                            else (row["width"], row["height"]))
            _require((row["oriented_width"], row["oriented_height"]) ==
                     (exp_w, exp_h), "oriented dimensions disagree with flip")
        else:
            _require((row["oriented_width"], row["oriented_height"]) ==
                     (row["width"], row["height"]),
                     "unknown flip must keep unoriented dimensions")

    if compare["performed"]:
        _require(actual_arm == "compare",
                 "performed compare requires compare arm")
        _require(rs["ok"] and lr["ok"] and not rs["skipped"] and
                 not lr["skipped"],
                 "performed compare requires both arms to succeed")
        _digest(compare["rawspeed_sha256"], "compare.rawspeed_sha256",
                allow_empty=False)
        _digest(compare["libraw_sha256"], "compare.libraw_sha256",
                allow_empty=False)
        _require(compare["pixels_compared"] in (0, row["pixels"]),
                 "pixels_compared must be 0 or width*height")
        if compare["pixels_compared"] == 0:
            _require(not compare["pixels_equal"] and
                     compare["pixel_mismatches"] == 0 and
                     compare["max_abs_diff"] == 0 and
                     compare["first_mismatch"] == "",
                     "zero pixels compared cannot be pixels_equal")
        else:
            _require(compare["pixel_mismatches"] <= compare["pixels_compared"],
                     "pixel_mismatches exceeds pixels_compared")
            _require(compare["pixels_equal"] ==
                     (compare["pixel_mismatches"] == 0),
                     "pixels_equal/pixel_mismatches disagree")
            if compare["pixel_mismatches"] == 0:
                _require(compare["max_abs_diff"] == 0 and
                         compare["first_mismatch"] == "",
                         "no pixel mismatches but diff fields set")
            else:
                _require(compare["max_abs_diff"] > 0 and
                         FIRST_MISMATCH_RE.match(
                             compare["first_mismatch"]) is not None,
                         "pixel mismatch without valid details")
        if compare["pixels_equal"]:
            _require(compare["pixels_compared"] > 0 and
                     compare["pixel_mismatches"] == 0 and
                     compare["max_abs_diff"] == 0 and
                     compare["first_mismatch"] == "" and
                     compare["rawspeed_sha256"] ==
                     compare["libraw_sha256"],
                     "pixels_equal requires full equal pixel evidence")
        _require(compare["metadata_match"] ==
                 (len(compare["metadata_mismatches"]) == 0),
                 "metadata_match disagrees with mismatch list")
        expected_blockers = []
        if not compare["pixels_equal"]:
            expected_blockers.append("pixel_mismatch")
        for item in (list(compare["metadata_mismatches"]) +
                     list(compare["unconfirmed"])):
            if item not in expected_blockers:
                expected_blockers.append(item)
        _require(compare["blockers"] == expected_blockers,
                 "blockers must exactly reflect mismatches/unconfirmed")
    else:
        _require(compare["pixels_compared"] == 0 and
                 compare["pixel_mismatches"] == 0 and
                 compare["max_abs_diff"] == 0 and
                 compare["first_mismatch"] == "" and
                 not compare["pixels_equal"] and
                 not compare["metadata_match"] and
                 not compare["metadata_mismatches"] and
                 not compare["unconfirmed"] and
                 not compare["blockers"],
                 "non-performed compare must be empty")

    # Guard-level protections are authoritative and cannot be bypassed by a
    # forged status/decision.
    if guard["wrong_image"]:
        _require(actual_arm in {"compare", "rawspeed", "libraw"},
                 "wrong image arm")
        _require(status == "rejected" and decision == "reject" and
                 not row["fallback"] and not row["adopt"] and
                 reason in WRONG_REASONS,
                 "wrong image must be rejected/reject")
        _require(rs["skipped"] and lr["skipped"] and not rs["ok"] and
                 not lr["ok"] and rs["error"] == "" and lr["error"] == "",
                 "wrong image must not call libraries")
        _require(not compare["performed"], "wrong image must not compare")
    if guard["arw6"]:
        _require(actual_arm in {"compare", "rawspeed", "libraw"},
                 "ARW6 arm")
        _require(status == "rejected" and decision == "fallback_libraw" and
                 row["fallback"] and not row["adopt"] and
                 reason == "arw6_unsupported",
                 "ARW6 must be rejected while keeping LibRaw")
        _require(rs["skipped"] and not rs["ok"] and
                 rs["error"] == "arw6_unsupported",
                 "ARW6 must skip RawSpeed")
        _require(not compare["performed"], "ARW6 must not compare")
        if actual_arm == "rawspeed":
            _require(lr["skipped"] and not lr["ok"] and lr["error"] == "",
                     "ARW6 rawspeed arm must skip LibRaw")
        else:
            _require(not lr["skipped"], "ARW6 reference arm must run LibRaw")
    hard_in_guard = [c for c in guard["codes"] if c in HARD_CODES]
    if hard_in_guard:
        _require(actual_arm in {"compare", "rawspeed", "libraw"},
                 "hard unsupported arm")
        _require(status == "rejected" and decision == "reject" and
                 not row["fallback"] and not row["adopt"] and
                 reason in HARD_CODES and reason in guard["codes"],
                 "hard unsupported code must be rejected/reject")
        _require(rs["skipped"] and lr["skipped"] and not rs["ok"] and
                 not lr["ok"] and rs["error"] == "" and lr["error"] == "",
                 "hard unsupported must not call libraries")
        _require(not compare["performed"] and row["width"] == 0,
                 "hard unsupported must not produce image/compare")
    if "non_dng_unconfirmed" in guard["codes"]:
        _require(not guard["is_dng"] and kind == "tiff_bayer",
                 "non-DNG guard code requires non-DNG Bayer TIFF kind")
        _require(rs["skipped"] and not rs["ok"] and rs["error"] == "",
                 "non-DNG guard must skip RawSpeed before any library call")

    if status == "match":
        _require(decision == "adopt_rawspeed" and row["adopt"] and
                 not row["fallback"], "match must adopt RawSpeed")
        _require(actual_arm == "compare", "match requires compare arm")
        _require(guard["is_dng"] and kind == "dng_bayer" and
                 guard["is_tiff"] and not guard["arw6"] and
                 not guard["wrong_image"] and not guard["codes"],
                 "match requires clean Bayer DNG guard")
        _require(CAL_RE.findall(row["metadata"]) == ["cm_present"],
                 "match requires calibration matrix summary")
        _require(rs["ok"] and lr["ok"] and not rs["skipped"] and
                 not lr["skipped"],
                 "match requires both arms to succeed")
        _require(compare["performed"] and compare["pixels_equal"] and
                 compare["metadata_match"] and compare["pixels_compared"] > 0,
                 "match requires performed equal pixel comparison")
        _require(compare["pixels_compared"] == row["pixels"] and
                 compare["pixel_mismatches"] == 0 and
                 compare["max_abs_diff"] == 0 and
                 compare["first_mismatch"] == "" and
                 compare["metadata_mismatches"] == [] and
                 compare["unconfirmed"] == [] and compare["blockers"] == [],
                 "match has incomplete/invalid compare evidence")
        _require(compare["rawspeed_sha256"] == compare["libraw_sha256"],
                 "match digests must be equal")
        digest_match = BAYER_SHA_RE.search(row["metadata"])
        _require(digest_match is not None and
                 digest_match.group(1) == compare["rawspeed_sha256"],
                 "match digest must match metadata summary")
        _require(reason == "", "match reason must be empty")
        _require(row["width"] > 0 and 1 <= row["orientation"] <= 8 and
                 0 <= row["flip"] <= 7,
                 "match needs positive dimensions and valid orientation")
    elif status == "fallback":
        _require(decision == "fallback_libraw" and row["fallback"] and
                 not row["adopt"], "fallback must keep LibRaw")
        _require(actual_arm in {"compare", "libraw"},
                 "fallback requires compare or libraw arm")
        _require(bool(reason), "fallback requires a reason")
        _require(lr["ok"] and not lr["skipped"],
                 "fallback requires a successful LibRaw arm")
        if compare["performed"]:
            _require(actual_arm == "compare", "performed fallback must compare")
            _require(rs["ok"] and not rs["skipped"],
                     "performed fallback requires successful RawSpeed arm")
            _require(bool(compare["blockers"]), "fallback requires blockers")
            _require(reason == compare["blockers"][0],
                     "fallback reason must name first blocker")
            _require(not compare["pixels_equal"] or
                     not compare["metadata_match"] or
                     bool(compare["unconfirmed"]) or
                     bool(compare["metadata_mismatches"]),
                     "fallback needs mismatch/unconfirmed evidence")
        else:
            guard_evidence = reason in guard["codes"]
            arm_evidence = (not rs["ok"] and not rs["skipped"] and
                            reason != "" and rs["error"] == reason)
            _require(guard_evidence or arm_evidence,
                     "uncompared fallback needs guard or arm error evidence")
            if guard_evidence:
                _require(reason == "non_dng_unconfirmed" and
                         not guard["is_dng"] and kind == "tiff_bayer",
                         "uncompared guard-code fallback must be non-DNG")
                _require(rs["skipped"] and rs["error"] == "" and
                         not lr["skipped"],
                         "non-DNG fallback must skip RawSpeed and run LibRaw")
            if arm_evidence:
                _require(actual_arm == "compare" and not rs["skipped"] and
                         not lr["skipped"] and guard["is_dng"],
                         "arm-error fallback must be compare on DNG")
    elif status == "ok":
        _require(decision == "none" and not row["fallback"] and
                 not row["adopt"] and reason == "",
                 "ok is a single-arm result without reason")
        _require(actual_arm in {"rawspeed", "libraw"}, "ok arm mismatch")
        _require(not guard["arw6"] and not guard["wrong_image"] and
                 guard["is_dng"] and kind == "dng_bayer",
                 "ok single arm requires DNG guard")
        _require(not compare["performed"], "ok must not compare")
        active = rs if actual_arm == "rawspeed" else lr
        skipped = lr if actual_arm == "rawspeed" else rs
        _require(active["ok"] and not active["skipped"] and
                 active["error"] == "",
                 "ok requires active arm success")
        _require(skipped["skipped"] and not skipped["ok"] and
                 skipped["error"] == "",
                 "ok requires inactive arm skipped")
        _require(row["width"] > 0 and row["height"] > 0,
                 "ok needs positive dimensions")
    elif status == "rejected":
        _require(actual_arm in {"compare", "rawspeed", "libraw"},
                 "rejected arm mismatch")
        _require(decision in {"reject", "fallback_libraw"} and
                 not row["adopt"] and bool(reason),
                 "rejected needs reject/fallback_libraw and reason")
        _require(row["fallback"] == (decision == "fallback_libraw"),
                 "rejected fallback flag disagrees")
        _require(not compare["performed"],
                 "rejected must not have performed compare")
        if decision == "fallback_libraw":
            if not guard["arw6"]:
                _require(reason == "libraw_reference_failed" and
                         actual_arm == "compare" and rs["ok"] and
                         not rs["skipped"] and not lr["ok"] and
                         not lr["skipped"] and lr["error"] != "",
                         "rejected fallback_libraw needs LibRaw reference failure")
                _require(row["width"] > 0,
                         "libraw_reference_failed must retain RawSpeed image data")
        else:
            # wrong_image and hard unsupported are enforced above.
            if not guard["wrong_image"] and not hard_in_guard:
                _require(reason in guard["codes"],
                         "rejected/reject needs wrong-image or guard evidence")
                _require(reason == "non_dng_unconfirmed" and
                         not guard["is_dng"] and kind == "tiff_bayer",
                         "non-image rejection must be non-DNG raw")
                if actual_arm == "compare":
                    _require(rs["skipped"] and not rs["ok"] and
                             rs["error"] == "" and not lr["skipped"] and
                             not lr["ok"] and lr["error"] != "" and
                             row["width"] == 0,
                             "non-DNG compare rejection requires LibRaw failure and skipped RawSpeed")
                elif actual_arm == "rawspeed":
                    _require(rs["skipped"] and not rs["ok"] and
                             rs["error"] == "" and lr["skipped"] and
                             not lr["ok"] and lr["error"] == "" and
                             row["width"] == 0,
                             "non-DNG rawspeed arm must skip both libraries")
                else:
                    _require(not lr["skipped"] and not lr["ok"] and
                             lr["error"] != "" and rs["skipped"] and
                             not rs["ok"] and rs["error"] == "" and
                             row["width"] == 0,
                             "non-DNG libraw rejection requires failed LibRaw arm")
    elif status == "failed":
        _require(actual_arm in {"compare", "rawspeed", "libraw"},
                 "failed arm mismatch")
        _require(decision == "reject" and not row["fallback"] and
                 not row["adopt"] and bool(reason),
                 "failed must reject with reason")
        _require(not compare["performed"] and not guard["arw6"] and
                 not guard["wrong_image"] and not hard_in_guard,
                 "failed must not compare or carry guard protection")
        if actual_arm == "compare":
            _require(not rs["skipped"] and not lr["skipped"] and
                     not rs["ok"] and not lr["ok"] and
                     rs["error"] != "" and lr["error"] != "" and
                     reason == "decode_failed",
                     "failed compare requires both arms failed")
        else:
            active = rs if actual_arm == "rawspeed" else lr
            inactive = lr if actual_arm == "rawspeed" else rs
            _require(not active["skipped"] and not active["ok"] and
                     active["error"] == reason,
                     "failed single arm reason must equal arm error")
            _require(inactive["skipped"] and not inactive["ok"] and
                     inactive["error"] == "",
                     "failed single arm must skip inactive arm")
        _require(row["width"] == 0, "failed row must have zero dimensions")
    elif status == "self-test-pass":
        _require(actual_arm == "selftest" and decision == "none" and
                 reason == "" and not row["fallback"] and not row["adopt"],
                 "self-test-pass contract")
        _require(rs["skipped"] and lr["skipped"] and not rs["ok"] and
                 not lr["ok"] and rs["error"] == "" and lr["error"] == "",
                 "self-test-pass arms must be skipped")
        _require(kind == "unknown" and not guard["is_tiff"] and
                 not guard["is_dng"] and not guard["arw6"] and
                 not guard["wrong_image"] and not guard["codes"] and
                 row["width"] == 0 and row["metadata"] == "",
                 "self-test-pass guard/image contract")
    elif status == "error":
        _require(not row["adopt"] and not row["fallback"],
                 "error must not adopt/fallback")
        _require(rs["skipped"] and lr["skipped"] and not rs["ok"] and
                 not lr["ok"] and rs["error"] == "" and lr["error"] == "",
                 "error arms must be skipped")
        _require(not compare["performed"] and row["width"] == 0 and
                 row["metadata"] == "",
                 "error row must have no image/compare")
        if reason == "usage":
            _require(decision == "none" and kind == "unknown" and
                     not guard["is_tiff"] and not guard["is_dng"] and
                     not guard["arw6"] and not guard["wrong_image"] and
                     not guard["codes"],
                     "usage error contract")
        elif reason in {"io_error", "file_too_large"}:
            _require(decision == "reject" and kind == "not_raw" and
                     not guard["is_tiff"] and not guard["is_dng"] and
                     not guard["arw6"] and not guard["wrong_image"] and
                     not guard["codes"],
                     "read error contract")
        else:
            raise ValueError(f"unsupported error reason: {reason!r}")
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
