#!/usr/bin/env python3
"""Static/synthetic tests for the DIR-27 plan and record validator."""
from __future__ import annotations

import copy
import unittest

import plan27
import verify25
import verify27
import test_verify25


def build_record(index, process_overrides=None):
    overrides = process_overrides or {}
    plan = plan27.schedule(index)
    entries = []
    for row in plan["schedule"]:
        default_process = 7650.0
        if row["phase"] == "normal":
            default_process = (
                7600.0 if row["arm"] in ("host", "device") else 8100.0)
        process_ms = overrides.get(
            (row["arm"], row["phase"]), default_process)
        entry = test_verify25._entry(
            row["arm"], row["mode"], row["phase"], row["order"],
            row["direction"], row["repeat_count"], process_ms=process_ms,
            index=index, width=plan["width"], height=plan["height"])
        entry.update({key: row[key] for key in (
            "stratum", "pair_id", "aa_set", "aa_block")})
        entries.append(entry)
    launches = [{
        "index": entry["order"], "arm": entry["arm"],
        "mode": entry["mode"], "phase": entry["phase"],
        "order": entry["order"], "direction": entry["direction"],
        "repeat_count": entry["repeat_count"],
        "stratum": entry["stratum"], "pair_id": entry["pair_id"],
        "aa_set": entry["aa_set"], "aa_block": entry["aa_block"],
        "launch_checks": entry["launch_checks"],
        "instant": entry["instant"], "complete": True, "error": None,
    } for entry in entries]
    instant = [entry["instant"] for entry in entries]
    scan = test_verify25._record(0)["scan"]
    previous = plan27.PREVIOUS_LABEL[index]
    record = {
        "schema": "iir27-tier-record-v1",
        "baseline": plan27.BASELINE,
        "label": "g%da" % index,
        "index": index,
        "width": plan["width"], "height": plan["height"],
        "pin": "pin-fixture", "build_lock": "lock-fixture",
        "build_lock_ref": plan27.BUILD_LOCK_REF,
        "entries": entries, "launches": launches, "instant": instant,
        "hosts": len(entries), "passed": True, "valid": len(entries),
        "clean": True, "scan": scan, "failure": None,
        "unknown_start": False, "ownerFailure": None,
        "controls_approved": True, "promotion": False,
        "elapsed": 100.0,
        "approved": {"controls": True, "previous": previous},
        "previous_check": {
            "label": previous, "exit": 0, "passed": True,
            "pin": "pin-fixture", "build_lock": "lock-fixture",
            "same_version": True,
        },
    }
    record.update(plan27.summarize(entries, plan))
    return record, plan


class Dir27PlanTests(unittest.TestCase):
    def test_all_tier_plans_fixed_and_priority(self):
        self.assertEqual(plan27.PRIORITY_TIERS, (4, 3))
        for index in range(5):
            plan = plan27.validate_plan(plan27.schedule(index))
            self.assertEqual(plan["aa_set"],
                             "holdout" if index in (4, 3) else "calibration")
        plan2048 = plan27.schedule(3)
        self.assertEqual(plan2048["eligible_arms"], ["20", "host"])
        self.assertEqual(plan2048["expected_entries"], 18)
        plan1021 = plan27.schedule(4)
        self.assertEqual(plan1021["expected_entries"], 34)
        self.assertEqual(plan1021["normal_pairs"], 2)

    def test_plan_2048_rejects_v18_or_device(self):
        plan = copy.deepcopy(plan27.schedule(3))
        plan["eligible_arms"] = ["18", "20", "host", "device"]
        with self.assertRaises(ValueError):
            plan27.validate_plan(plan)
        plan = copy.deepcopy(plan27.schedule(3))
        plan["eligible_arms"] = ["20", "host", "device"]
        with self.assertRaises(ValueError):
            plan27.validate_plan(plan)


class Dir27RecordTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = {}
        cls.plans = {}
        for index in (2, 3, 4):
            cls.records[index], cls.plans[index] = build_record(index)

    def test_priority_1021_and_2048_positive(self):
        out = verify27.validate_record(self.records[4])
        self.assertTrue(out["passed"])
        self.assertEqual(out["valid"], 34)
        self.assertEqual(out["aa_set"], "holdout")
        self.assertTrue(out["cold_excluded"] and out["warm_excluded"])
        out2048 = verify27.validate_record(self.records[3])
        self.assertTrue(out2048["passed"])
        self.assertEqual(out2048["valid"], 18)
        self.assertEqual(out2048["aa_set"], "holdout")
        self.assertEqual(
            {e["arm"] for e in self.records[3]["entries"]},
            {"20", "host"})
        # 1021x1031 qualification includes both seam resets and tail bands.
        self.assertEqual(
            len(self.records[4]["seam_tail"]), 12)
        self.assertTrue(any(row["mode"] == "reset-x"
                            for row in self.records[4]["seam_tail"]))
        self.assertTrue(any(row["mode"] == "reset-y"
                            for row in self.records[4]["seam_tail"]))

    def test_calibration_1024_positive_and_disjoint(self):
        out = verify27.validate_record(self.records[2])
        self.assertTrue(out["passed"])
        self.assertEqual(out["aa_set"], "calibration")
        self.assertTrue(self.records[2]["aa"]["disjoint"])
        self.assertTrue(self.records[4]["aa"]["disjoint"])
        self.assertFalse(
            set(self.records[2]["aa"]["calibration_tiers"]) &
            set(self.records[4]["aa"]["holdout_tiers"]))

    def test_1021_seam_tail_and_cap_counterexamples(self):
        record = copy.deepcopy(self.records[4])
        entry = next(e for e in record["entries"]
                     if e["phase"] == "qualification" and
                     e["mode"] == "reset-x" and e["arm"] == "18")
        entry["proof"]["x_sides"][0]["before"] = 0
        entry["proof"]["x_sides"][0]["after"] = 0
        with self.assertRaises(ValueError):
            verify27.validate_record(record)
        record = copy.deepcopy(self.records[4])
        entry = next(e for e in record["entries"]
                     if e["phase"] == "qualification" and
                     e["mode"] == "reset-y" and e["arm"] == "20")
        entry["proof"]["y"]["tailChanged"] = 10 ** 9
        with self.assertRaises(ValueError):
            verify27.validate_record(record)
        record = copy.deepcopy(self.records[4])
        entry = next(e for e in record["entries"]
                     if e["arm"] in ("host", "device"))
        entry["stats"]["allocs"][0]["allocation_bytes"] += (
            verify25.BUDGET_BYTES)
        with self.assertRaises(ValueError):
            verify27.validate_record(record)

    def test_fixed_pairs_and_bidirectional_5pct(self):
        record = copy.deepcopy(self.records[3])
        record["normal_pairs"].pop()
        with self.assertRaises(ValueError):
            verify27.validate_record(record)
        # Build a valid record whose host normal pairs are equal to V20
        # (0% reduction), then try to claim bidirectional 5%.
        equal, _ = build_record(3, process_overrides={("host", "normal"): 8100.0})
        out = verify27.validate_record(equal)
        self.assertTrue(out["passed"])
        self.assertFalse(equal["bidirectional_5pct"]["host"]
                         ["bidirectional_5pct"])
        fake = copy.deepcopy(equal)
        fake["bidirectional_5pct"]["host"]["bidirectional_5pct"] = True
        with self.assertRaises(ValueError):
            verify27.validate_record(fake)
        fake = copy.deepcopy(equal)
        fake["original_screening_5pct"]["bidirectional"]["host"][
            "forward_all_meet_5pct"] = True
        with self.assertRaises(ValueError):
            verify27.validate_record(fake)

    def test_aa_split_and_threshold_counterexamples(self):
        record = copy.deepcopy(self.records[4])
        record["aa"]["threshold_fraction"] = 0.10
        with self.assertRaises(ValueError):
            verify27.validate_record(record)
        record = copy.deepcopy(self.records[4])
        record["aa"]["split"] = "calibration"
        with self.assertRaises(ValueError):
            verify27.validate_record(record)
        record = copy.deepcopy(self.records[4])
        repeat = next(e for e in record["entries"]
                      if e["phase"] == "repeat")
        repeat["aa_set"] = "calibration"
        with self.assertRaises(ValueError):
            verify27.validate_record(record)

    def test_decomposition_counterexamples(self):
        record = copy.deepcopy(self.records[3])
        record["decomposition"]["v20_unpack"][0]["host_unpack_ms"] += 1.0
        with self.assertRaises(ValueError):
            verify27.validate_record(record)
        record = copy.deepcopy(self.records[3])
        record["decomposition"]["v24_sync_wait_drain"][0]["sync"][
            "fence_wait_ms_total"] += 1.0
        with self.assertRaises(ValueError):
            verify27.validate_record(record)
        record = copy.deepcopy(self.records[3])
        record["decomposition"]["nested_no_double_count"] = False
        with self.assertRaises(ValueError):
            verify27.validate_record(record)

    def test_cold_warm_exclusion_counterexample(self):
        record = copy.deepcopy(self.records[3])
        record["strata"]["cold"]["excluded_from_performance"] = False
        with self.assertRaises(ValueError):
            verify27.validate_record(record)

    def test_trusted_files_rejects_dual_binding_manifest_tamper(self):
        record = copy.deepcopy(self.records[3])
        entry = next(e for e in record["entries"]
                     if e["arm"] == "host" and
                     e["phase"] == "qualification" and
                     e["mode"] == "exact")
        binding = entry["reference_binding"]
        trusted = {
            binding["reference_file"]: binding["reference_sha256"],
            binding["expected_file"]: binding["expected_sha256"],
        }
        fake = "0" * 64
        binding["reference_sha256"] = fake
        binding["expected_sha256"] = fake
        binding["lock_manifest"] = {
            binding["reference_file"]: fake,
            binding["expected_file"]: fake,
        }
        # Internally consistent binding+manifest tamper is only caught by the
        # trusted files returned by cpu_binding.validate().
        self.assertTrue(verify27.validate_record(record)["passed"])
        with self.assertRaises(ValueError):
            verify27.validate_record(record, trusted_files=trusted)
        record = copy.deepcopy(self.records[3])
        record["strata"]["warm"]["excluded_from_aa"] = False
        with self.assertRaises(ValueError):
            verify27.validate_record(record)

    def test_passed_metadata_and_previous_counterexamples(self):
        for name, mutate in [
            ("unknown start", lambda r: r.update({"unknown_start": True})),
            ("owner failure",
             lambda r: r.update({"ownerFailure": "after-alive"})),
            ("controls", lambda r: r.update({"controls_approved": False})),
            ("promotion", lambda r: r.update({"promotion": True})),
            ("elapsed zero", lambda r: r.update({"elapsed": 0.0})),
            ("elapsed", lambda r: r.update({"elapsed": 900.0})),
            ("previous label",
             lambda r: r["approved"].update({"previous": "g0a"})),
            ("previous pin",
             lambda r: r["previous_check"].update({"pin": "other"})),
            ("previous exit",
             lambda r: r["previous_check"].update({"exit": 1})),
            ("launch index",
             lambda r: r["launches"][0].update({"index": 99})),
            ("launch metadata",
             lambda r: r["launches"][0].update({"stratum": "warm"})),
        ]:
            with self.subTest(name=name):
                record = copy.deepcopy(self.records[3])
                mutate(record)
                with self.assertRaises(ValueError):
                    verify27.validate_record(record)

    def test_aa_threshold_and_read_calls_are_descriptive(self):
        record = self.records[3]
        self.assertFalse(record["aa"]["calibration_used_for_threshold"])
        for arm in record["aa"]["arms"].values():
            self.assertFalse(arm["calibration_used_for_threshold"])
            self.assertTrue(arm["calibration_description_only"])
        for item in record["decomposition"]["v20_unpack"]:
            self.assertIsNone(item["read_transfer_calls"])

    def test_failed_branch_early_stop_and_prefix(self):
        def failed_record():
            record = copy.deepcopy(self.records[3])
            record["passed"] = False
            record["valid"] = 0
            record["entries"] = []
            record["launches"] = record["launches"][:1]
            record["instant"] = record["instant"][:1]
            record["hosts"] = 1
            record["unknown_start"] = False
            record["elapsed"] = 100.0
            record["failure"] = {
                "reason": "stop", "message": "stop",
                "type": "RuntimeError", "stage": "prescreen",
                "entry_index": 1, "hosts": 1, "secondary": [],
                "partial": None, "unknown_start": False,
                "clean": True, "elapsed": 100.0,
            }
            for key in ("strata", "normal_pairs", "bidirectional_5pct",
                        "aa", "decomposition", "seam_tail",
                        "original_screening_5pct"):
                record[key] = None
            return record

        out = verify27.validate_record(failed_record())
        self.assertFalse(out["passed"])
        self.assertEqual(out["valid"], 0)
        for name, mutate in [
            ("positive pairs",
             lambda r: r.update({"normal_pairs": self.records[3]["normal_pairs"]})),
            ("positive screening",
             lambda r: r.update({"original_screening_5pct":
                                 self.records[3]["original_screening_5pct"]})),
            ("entries not zero",
             lambda r: r.update({"entries": [self.records[3]["entries"][0]]})),
            ("hosts over launches",
             lambda r: r.update({"hosts": 2})),
            ("unknown without approved last",
             lambda r: (r["launches"][0].update({"complete": False,
                                                 "error": "stop"}),
                        r["launches"][0]["launch_checks"].update(
                            {"complete": False}),
                        r.update({"unknown_start": True}),
                        r["failure"].update({"unknown_start": True}))),
            ("launch prefix order",
             lambda r: r["launches"][0].update({"order": 9})),
            ("entry index",
             lambda r: r["failure"].update({"entry_index": 2})),
            ("failure clean",
             lambda r: r["failure"].update({"clean": False})),
            ("failure first error",
             lambda r: r["failure"].update({"reason": ""})),
            ("failure partial",
             lambda r: r["failure"].update({"partial": {"stage": "child"}})),
            ("failure elapsed",
             lambda r: r.update({"elapsed": -1.0})),
        ]:
            with self.subTest(name=name):
                record = failed_record()
                mutate(record)
                with self.assertRaises(ValueError):
                    verify27.validate_record(record)

        # unknown_start is valid only for the last admitted-unconfirmed
        # launch: prefix with two complete launches, only one confirmed.
        record = copy.deepcopy(self.records[3])
        record["passed"] = False
        record["valid"] = 0
        record["entries"] = []
        record["launches"] = record["launches"][:2]
        record["instant"] = record["instant"][:2]
        record["hosts"] = 1
        record["unknown_start"] = True
        record["elapsed"] = 100.0
        record["failure"] = {
            "reason": "stop", "message": "stop",
            "type": "RuntimeError", "stage": "child",
            "entry_index": 2, "hosts": 1, "secondary": [],
            "partial": None, "unknown_start": True,
            "clean": True, "elapsed": 100.0,
        }
        for key in ("strata", "normal_pairs", "bidirectional_5pct",
                    "aa", "decomposition", "seam_tail",
                    "original_screening_5pct"):
            record[key] = None
        out = verify27.validate_record(record)
        self.assertTrue(out["unknown_start"])

    def test_failure_prefix_plan_fields_hosts_and_partial(self):
        summary_keys = (
            "strata", "normal_pairs", "bidirectional_5pct", "aa",
            "decomposition", "seam_tail", "original_screening_5pct")

        def partial(owner="owner", stage="child"):
            return {
                "stage": stage,
                "pre_first_missing": {
                    "no-instance": 0, "no-positive-local": 0,
                    "events": []},
                "post_first_missing": {
                    "no-instance": 0, "no-positive-local": 0,
                    "events": []},
                "first": None, "gapMs": None, "tailMs": None,
                "ready_wait_ms": None, "drained_wait_ms": None,
                "wallMs": 50.0, "process_ms": 50.0,
                "g_start_ms": 50.0, "start_to_wait_ms": 50.0,
                "sampler_stop_ms": 50.0, "handoff_verify_ms": 50.0,
                "x_send_ms": 50.0, "proc_wait_return_ms": 50.0,
                "summary_clock_ms": 50.0, "ownerFailure": owner,
            }

        def failed(count=1, hosts=1, unknown=False, scan="full",
                   failure_extra=None, record_extra=None):
            record = copy.deepcopy(self.records[3])
            record["passed"] = False
            record["valid"] = 0
            record["entries"] = []
            record["launches"] = copy.deepcopy(
                record["launches"][:count])
            record["instant"] = copy.deepcopy(record["instant"][:count])
            record["hosts"] = hosts
            record["unknown_start"] = unknown
            record["elapsed"] = 100.0
            record["ownerFailure"] = None
            if scan == "full":
                record["scan"] = copy.deepcopy(self.records[3]["scan"])
            else:
                record["scan"] = scan
            record["failure"] = {
                "reason": "stop", "message": "stop",
                "type": "RuntimeError", "stage": "prescreen",
                "entry_index": count, "hosts": hosts, "secondary": [],
                "partial": None, "unknown_start": unknown,
                "clean": True, "elapsed": 100.0,
            }
            if failure_extra:
                record["failure"].update(failure_extra)
            if record_extra:
                record.update(record_extra)
            for key in summary_keys:
                record[key] = None
            return record

        # Real pre-start failure: zero launches, failed/null prescreen and
        # even an unset pin/build_lock must validate as a sealed failure.
        record = failed(
            count=0, hosts=0, scan=None,
            failure_extra={"entry_index": 0, "hosts": 0,
                           "elapsed": None},
            record_extra={"elapsed": None, "pin": None,
                          "build_lock": None, "previous_check": None})
        out = verify27.validate_record(record)
        self.assertFalse(out["passed"])
        self.assertEqual(out["hosts"], 0)
        self.assertFalse(out["unknown_start"])
        self.assertFalse(verify27.validate_record(
            failed(count=0, hosts=0))["passed"])

        # One admitted launch known; one rejected last launch with hosts=len-1;
        # two admitted launches with unknown_start and hosts=len-1; partial
        # bound ownerFailure/elapsed.
        self.assertFalse(verify27.validate_record(
            failed(count=1, hosts=1))["passed"])
        record = failed(count=1, hosts=0)
        record["launches"][0]["complete"] = False
        record["launches"][0]["error"] = "rejected"
        record["launches"][0]["launch_checks"]["complete"] = False
        self.assertFalse(verify27.validate_record(record)["passed"])
        record = failed(count=2, hosts=1)
        record["launches"][1]["complete"] = False
        record["launches"][1]["error"] = "rejected"
        record["launches"][1]["launch_checks"]["complete"] = False
        self.assertFalse(verify27.validate_record(record)["passed"])
        # runner25/on_error pre-start failure shape: internal complete false,
        # final instantaneous equals the outer point, pre/low may be null.
        record = failed(count=1, hosts=0)
        last = record["launches"][0]
        point = last["instant"]
        last["complete"] = False
        last["error"] = "admit-rejected"
        last["launch_checks"] = {
            "regular": [], "interim": [], "sensors": [],
            "final_instantaneous": copy.deepcopy(point),
            "pre": None, "low": None, "complete": False,
        }
        self.assertFalse(verify27.validate_record(record)["passed"])
        self.assertTrue(verify27.validate_record(
            failed(count=2, hosts=1, unknown=True))["unknown_start"])
        record = failed(
            count=1, hosts=1,
            failure_extra={"stage": "child",
                           "partial": partial("owner", "child")},
            record_extra={"ownerFailure": "owner"})
        self.assertFalse(verify27.validate_record(record)["passed"])
        record = failed(
            count=1, hosts=1,
            failure_extra={"stage": "child",
                           "partial": partial(None, "child")},
            record_extra={"ownerFailure": None})
        self.assertFalse(verify27.validate_record(record)["passed"])

        # Reject 2048 failure first arm changed to 18, and any plan field
        # mismatch.
        record = failed(count=1, hosts=1)
        record["launches"][0]["arm"] = "18"
        with self.assertRaises(ValueError):
            verify27.validate_record(record)
        for key, value in [
            ("stratum", "warm"), ("mode", "reset-x"),
            ("phase", "repeat"), ("order", 9),
            ("direction", "reverse"), ("repeat_count", 9),
            ("pair_id", "bad"), ("aa_set", "calibration"),
            ("aa_block", 1),
        ]:
            with self.subTest(plan_field=key):
                record = failed(count=1, hosts=1)
                record["launches"][0][key] = value
                with self.assertRaises(ValueError):
                    verify27.validate_record(record)

        # Reject two admitted launches with hosts=0 known/unknown, and a
        # rejected last launch that still counted hosts.
        with self.assertRaises(ValueError):
            verify27.validate_record(failed(count=2, hosts=0,
                                            unknown=False))
        with self.assertRaises(ValueError):
            verify27.validate_record(failed(count=2, hosts=0,
                                            unknown=True))
        for count in (1, 2):
            with self.subTest(rejected_last=count):
                record = failed(count=count, hosts=count)
                record["launches"][-1]["complete"] = False
                record["launches"][-1]["error"] = "rejected"
                record["launches"][-1]["launch_checks"][
                    "complete"] = False
                with self.assertRaises(ValueError):
                    verify27.validate_record(record)
        record = failed(count=2, hosts=1)
        record["launches"][0]["complete"] = False
        record["launches"][0]["error"] = "rejected"
        record["launches"][0]["launch_checks"]["complete"] = False
        with self.assertRaises(ValueError):
            verify27.validate_record(record)

        # Prefix cannot exceed plan; launches require complete prescreen.
        record = failed(count=18, hosts=18)
        record["launches"].append(
            copy.deepcopy(record["launches"][-1]))
        record["instant"].append(copy.deepcopy(record["instant"][-1]))
        record["failure"]["entry_index"] = 19
        with self.assertRaises(ValueError):
            verify27.validate_record(record)
        with self.assertRaises(ValueError):
            verify27.validate_record(failed(count=1, hosts=1, scan=None))

        # Admitted launch_checks must be complete and valid.
        record = failed(count=1, hosts=1)
        record["launches"][0]["launch_checks"]["complete"] = False
        with self.assertRaises(ValueError):
            verify27.validate_record(record)
        record = failed(count=1, hosts=1)
        record["launches"][0]["launch_checks"]["pre"] = (
            record["launches"][0]["launch_checks"]["low"] + 1)
        with self.assertRaises(ValueError):
            verify27.validate_record(record)
        record = failed(count=1, hosts=1)
        record["launches"][0]["launch_checks"][
            "final_instantaneous"] = {
                "smi": 1, "nvml": 1, "smiNs": 1, "nvmlNs": 1}
        with self.assertRaises(ValueError):
            verify27.validate_record(record)
        # Unadmitted last launch must agree with internal complete flag and
        # instantaneous point.
        record = failed(count=1, hosts=0)
        record["launches"][0]["complete"] = False
        record["launches"][0]["error"] = "rejected"
        with self.assertRaises(ValueError):
            verify27.validate_record(record)
        record = failed(count=1, hosts=0)
        record["launches"][0]["complete"] = False
        record["launches"][0]["error"] = "rejected"
        record["launches"][0]["launch_checks"]["complete"] = False
        record["launches"][0]["launch_checks"][
            "final_instantaneous"] = {
                "smi": 1, "nvml": 1, "smiNs": 1, "nvmlNs": 1}
        with self.assertRaises(ValueError):
            verify27.validate_record(record)

        # Failed elapsed/ownerFailure must bind partial.
        record = failed(
            count=1, hosts=1,
            failure_extra={"stage": "child",
                           "partial": partial("owner", "child"),
                           "elapsed": None},
            record_extra={"ownerFailure": "owner", "elapsed": None})
        with self.assertRaises(ValueError):
            verify27.validate_record(record)
        record = failed(
            count=1, hosts=1,
            failure_extra={"stage": "child",
                           "partial": partial("owner", "child")},
            record_extra={"ownerFailure": "other"})
        with self.assertRaises(ValueError):
            verify27.validate_record(record)
        with self.assertRaises(ValueError):
            verify27.validate_record(failed(
                count=1, hosts=1,
                record_extra={"ownerFailure": "owner"}))
        with self.assertRaises(ValueError):
            verify27.validate_record(failed(
                count=1, hosts=1,
                failure_extra={"elapsed": 99.0}))
        record = failed(count=1, hosts=1)
        del record["failure"]["elapsed"]
        with self.assertRaises(ValueError):
            verify27.validate_record(record)
        with self.assertRaises(ValueError):
            verify27.validate_record(failed(
                count=1, hosts=1,
                failure_extra={
                    "stage": "admitted",
                    "partial": partial("owner", "child")},
                record_extra={"ownerFailure": "owner"}))
        with self.assertRaises(ValueError):
            verify27.validate_record(failed(
                count=0, hosts=0, unknown=True,
                failure_extra={"entry_index": 0, "hosts": 0,
                               "unknown_start": True}))


if __name__ == "__main__":
    unittest.main()
