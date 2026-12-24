#!/usr/bin/env python3
"""DIR-27 IIR record validator (static/synthetic only).

Reuses the DIR-26 baseline verify25 child/stats/proof/reference-binding rules
and the locked build artifacts without changing the IIR algorithm, shaders,
tiling or checkpoints.  Adds DIR-27 strata, fixed forward/reverse pairing,
independent A/A calibration/holdout, and V20/V24 decomposition checks.
"""
from __future__ import annotations

import plan27
import verify25


def _close(left, right, tolerance=1e-9):
    if type(left) is dict and type(right) is dict:
        return (set(left) == set(right) and
                all(_close(left[k], right[k], tolerance) for k in left))
    if type(left) in (list, tuple) and type(right) in (list, tuple):
        return (len(left) == len(right) and
                all(_close(a, b, tolerance)
                    for a, b in zip(left, right)))
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return abs(left - right) <= tolerance
    return left == right


def _keys(value, required, name):
    check = verify25.check
    check(type(value) is dict, "missing " + name)
    missing = set(required) - set(value)
    check(not missing, "missing %s fields: %s" % (name, sorted(missing)))
    return value


def _validate_admitted_launch(launch, point):
    check = verify25.check
    locked = launch["launch_checks"]
    _keys(locked, {
        "regular", "interim", "sensors", "final_instantaneous", "pre",
        "low", "complete"}, "admitted launch pre-start")
    check(locked["complete"] is True,
          "admitted launch pre-start incomplete")
    check(locked["final_instantaneous"] == point,
          "admitted launch instant mismatch")
    check(locked["pre"] == locked["low"],
          "admitted launch pre/low mismatch")
    verify25.validate_locked_prestart(
        {key: locked[key] for key in ("regular", "interim", "sensors")},
        locked["final_instantaneous"], locked["low"])


def validate_record(record, trusted_files=None):
    check = verify25.check
    _keys(record, {
        "schema", "baseline", "label", "index", "width", "height",
        "pin", "build_lock", "build_lock_ref", "entries", "launches",
        "instant", "hosts", "passed", "valid", "clean", "scan", "failure",
        "unknown_start", "ownerFailure", "controls_approved",
        "promotion", "elapsed", "previous_check", "approved",
        "strata", "normal_pairs", "bidirectional_5pct", "aa",
        "decomposition", "seam_tail", "original_screening_5pct",
    }, "record")
    check(record["schema"] == "iir27-tier-record-v1", "record schema")
    check(record["baseline"] == plan27.BASELINE, "record baseline")
    index = record["index"]
    plan = plan27.schedule(index)
    check((record["width"], record["height"]) == plan27.TIERS[index],
          "record tier")
    check(record["label"] == "g%da" % index, "record label")
    check(record["build_lock_ref"] == plan27.BUILD_LOCK_REF,
          "record build lock ref")
    passed = record["passed"]
    check(type(passed) is bool, "passed")
    if trusted_files is not None:
        check(type(trusted_files) is dict and trusted_files,
              "trusted files")
    if not passed:
        for key in ("pin", "build_lock"):
            check(record.get(key) is None or
                  (type(record[key]) is str and record[key] != ""),
                  "failure " + key)
        check(record["valid"] == 0, "failed valid")
        check(record["entries"] == [], "failed entries")
        check(record["clean"] is True, "failed clean")
        failure = _keys(record["failure"], {
            "reason", "message", "type", "stage", "entry_index", "hosts",
            "secondary", "partial", "unknown_start", "clean",
            "elapsed"}, "failure")
        check(failure["clean"] is True, "failure clean")
        for key in ("reason", "message", "type", "stage"):
            check(type(failure[key]) is str and failure[key] != "",
                  "failure first error field: " + key)
        check(type(failure["secondary"]) is list, "failure secondary")
        check(type(failure["unknown_start"]) is bool,
              "failure unknown_start type")
        check(type(record["unknown_start"]) is bool,
              "record unknown_start")
        check(failure["unknown_start"] is record["unknown_start"],
              "failure unknown_start mismatch")
        launches = record["launches"]
        instant = record["instant"]
        check(type(launches) is list and type(instant) is list and
              len(instant) == len(launches), "failure launch/instant")
        check(len(launches) <= plan["expected_entries"],
              "failure prefix exceeds plan")
        hosts = record["hosts"]
        check(type(hosts) is int and 0 <= hosts <= len(launches),
              "failure hosts")
        check(failure["entry_index"] == len(launches),
              "failure entry_index")
        check(failure["hosts"] == hosts, "failure hosts mismatch")
        if not launches:
            check(hosts == 0, "failure pre-start hosts")
            check(record["unknown_start"] is False,
                  "failure pre-start unknown_start")
        else:
            for position, (launch, point) in enumerate(
                    zip(launches, instant)):
                row = plan["schedule"][position]
                _keys(launch, {
                    "index", "arm", "mode", "phase", "order", "direction",
                    "repeat_count", "stratum", "pair_id", "aa_set",
                    "aa_block", "launch_checks", "instant", "complete",
                    "error"}, "failure launch")
                check(launch["index"] == position,
                      "failure launch index")
                for key in sorted(row):
                    check(launch.get(key) == row[key],
                          "failure launch plan field: " + key)
                check(launch["instant"] == point,
                      "failure launch instant alignment")
                check(type(launch["launch_checks"]) is dict,
                      "failure launch_checks dict")
                check(type(launch["complete"]) is bool,
                      "failure launch complete")
                if position < len(launches) - 1:
                    check(launch["complete"] is True and
                          launch["error"] is None,
                          "failure non-last launch must be admitted")
                    _validate_admitted_launch(launch, point)
                elif launch["complete"] is True:
                    check(launch["error"] is None,
                          "failure complete launch error")
                    _validate_admitted_launch(launch, point)
                else:
                    check(launch["error"] is not None,
                          "failure incomplete launch first error")
                    check(record["unknown_start"] is False,
                          "unknown_start on non-approved last launch")
                    locked = launch["launch_checks"]
                    check("complete" in locked and
                          locked["complete"] is False,
                          "unadmitted launch complete mismatch")
                    check("final_instantaneous" in locked and
                          locked["final_instantaneous"] == point,
                          "unadmitted launch instant mismatch")
            last = launches[-1]
            if last["complete"] is not True or record["unknown_start"]:
                check(hosts == len(launches) - 1,
                      "failure hosts must be len-1 for "
                      "unadmitted/unknown last")
            else:
                check(hosts == len(launches),
                      "failure hosts must be len for admitted prefix")
            if index == 3:
                check({item["arm"] for item in launches} <=
                      {"20", "host"},
                      "2048 failure arms must be V20/H")
            verify25.validate_prescreen(record["scan"],
                                        require_terminal=True)
        for key in ("strata", "normal_pairs", "bidirectional_5pct", "aa",
                    "decomposition", "seam_tail",
                    "original_screening_5pct"):
            value = record.get(key)
            check(value is None or value == {} or value == [],
                  "failed record positive summary: " + key)
        check(record.get("normal_pairs") in (None, []),
              "failed record positive pairs")
        check(record.get("bidirectional_5pct") in (None, {}),
              "failed record positive bidirectional")
        elapsed = record.get("elapsed")
        if elapsed is not None:
            check(type(elapsed) in (int, float) and elapsed >= 0,
                  "failure elapsed actual or null")
        failure_elapsed = failure["elapsed"]
        check(failure_elapsed == elapsed,
              "failure elapsed mismatch")
        if failure_elapsed is not None:
            check(type(failure_elapsed) in (int, float) and
                  failure_elapsed >= 0, "failure detail elapsed")
        partial_obj = failure["partial"]
        verify25._validate_failure_partial(partial_obj)
        if type(partial_obj) is dict:
            check(partial_obj.get("stage") == failure["stage"],
                  "failure stage vs partial")
            check(elapsed is not None and
                  type(elapsed) in (int, float) and elapsed >= 0,
                  "failure elapsed must bind partial")
            check(record["ownerFailure"] == partial_obj["ownerFailure"],
                  "failure ownerFailure must bind partial")
        else:
            check(record["ownerFailure"] is None,
                  "failure ownerFailure without partial")
        if not launches:
            verify25.validate_failed_prescreen(record["scan"])
        return {"passed": False, "valid": 0, "index": index,
                "hosts": hosts,
                "unknown_start": record["unknown_start"]}
    entries = record["entries"]
    for key in ("pin", "build_lock"):
        check(type(record[key]) is str and record[key] != "",
              "missing " + key)
    check(type(entries) is list, "entries list")
    check(len(entries) == plan["expected_entries"],
          "entry count")
    check(record["valid"] == len(entries), "valid count")
    check(record["hosts"] == len(entries), "hosts count")
    check(record["clean"] is True, "clean")
    check(record["failure"] is None, "passed failure")
    check(record["unknown_start"] is False, "passed unknown_start")
    check(record["ownerFailure"] is None, "passed ownerFailure")
    check(record["controls_approved"] is True, "passed controls_approved")
    check(record["promotion"] is False, "passed promotion")
    check(type(record["elapsed"]) in (int, float) and
          0 < record["elapsed"] < 900, "passed elapsed 0<elapsed<900")
    expected_previous = plan27.PREVIOUS_LABEL[index]
    approved = _keys(record["approved"], {"controls", "previous"},
                     "approved")
    check(approved["controls"] is True and
          approved["previous"] == expected_previous,
          "approved previous label")
    previous = _keys(record["previous_check"], {
        "label", "exit", "passed", "pin", "build_lock",
        "same_version"}, "previous_check")
    check(previous["label"] == expected_previous and
          previous["exit"] == 0 and previous["passed"] is True and
          previous["same_version"] is True and
          previous["pin"] == record["pin"] and
          previous["build_lock"] == record["build_lock"],
          "previous sign-off label/same pin")
    verify25.validate_prescreen(record["scan"], require_terminal=True)
    launches = record["launches"]
    instant = record["instant"]
    check(type(launches) is list and len(launches) == len(entries),
          "launches length")
    check(type(instant) is list and len(instant) == len(entries),
          "instant length")
    base_plan = verify25.batch_plan(index)
    for entry, row, launch, point in zip(entries, plan["schedule"],
                                         launches, instant):
        check(type(entry) is dict, "entry dict")
        check(entry.get("order") == row["order"], "entry order")
        for key in ("stratum", "arm", "mode", "phase", "order",
                    "direction", "repeat_count", "pair_id", "aa_set",
                    "aa_block"):
            check(entry.get(key) == row[key],
                  "entry plan metadata: " + key)
        verify25.validate_entry(entry, base_plan, row,
                                trusted_files=trusted_files)
        _keys(launch, {
            "index", "arm", "mode", "phase", "order", "direction",
            "repeat_count", "launch_checks", "instant", "complete",
            "error"}, "launch")
        check(launch["index"] == entry["order"], "launch index")
        for key in ("arm", "mode", "phase", "order", "direction",
                    "repeat_count", "stratum", "pair_id", "aa_set",
                    "aa_block"):
            check(launch[key] == entry[key], "launch metadata: " + key)
        check(launch["complete"] is True and launch["error"] is None,
              "launch incomplete")
        check(launch["launch_checks"] == entry["launch_checks"],
              "launch checks mismatch")
        check(launch["instant"] == entry["instant"] == point,
              "launch instant mismatch")
    if index == 3:
        check({e["arm"] for e in entries} <= {"20", "host"},
              "2048 must be V20/H only")
    if index == 4:
        check(any(e["phase"] == "qualification" and
                  e["mode"] == "reset-y" for e in entries),
              "1021x1031 tail qualification missing")
    summary = plan27.summarize(entries, plan)
    for key in ("strata", "normal_pairs", "bidirectional_5pct", "aa",
                "decomposition", "seam_tail", "original_screening_5pct"):
        check(_close(record[key], summary[key]),
              "summary section mismatch: " + key)
    aa = record["aa"]
    check(aa["split"] == plan["aa_set"], "AA split")
    check(aa["threshold_fraction"] == plan27.AA_DRIFT_THRESHOLD and
          aa["threshold_frozen"] is True, "AA threshold not frozen")
    check(aa["disjoint"] is True, "AA calibration/holdout overlap")
    check(aa.get("calibration_used_for_threshold") is False,
          "calibration must be descriptive only")
    for arm_data in aa["arms"].values():
        check(arm_data.get("calibration_used_for_threshold") is False,
              "arm calibration must be descriptive only")
    check(record["strata"]["cold"]["excluded_from_performance"] is True and
          record["strata"]["warm"]["excluded_from_performance"] is True and
          record["strata"]["cold"]["excluded_from_aa"] is True and
          record["strata"]["warm"]["excluded_from_aa"] is True,
          "cold/warm exclusion")
    check(record["decomposition"]["nested_no_double_count"] is True,
          "nested decomposition")
    for item in record["decomposition"]["v20_unpack"]:
        check(item.get("read_transfer_calls") is None,
              "read_transfer_calls must not reuse unpack calls")
    screening = record["original_screening_5pct"]
    check(screening["threshold"] == plan27.FULL_PROCESS_THRESHOLD and
          screening["candidate_claimed"] is False and
          screening["aa15_release_claimed"] is False and
          screening["reported_separately"] is True,
          "original 5% policy")
    check(len(record["normal_pairs"]) ==
          plan["normal_pairs"] * 2 * len(plan["v24_arms"]),
          "fixed pair count")
    return {
        "passed": True, "index": index, "valid": len(entries),
        "expected_entries": plan["expected_entries"],
        "aa_set": aa["split"],
        "cold_excluded": True, "warm_excluded": True,
        "bidirectional": record["bidirectional_5pct"],
    }


if __name__ == "__main__":
    print("DIR-27 IIR validator: static/synthetic only; no device or launch.")
