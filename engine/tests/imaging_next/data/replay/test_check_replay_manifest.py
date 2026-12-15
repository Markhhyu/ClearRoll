"""Synthetic-only tests for the R4-05 replay/sample manifest validator.

No real media, private manifests, licenses, sidecars or sealed data are read.
Temporary files are generated synthetic JSON manifests and are removed.
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
import uuid

import check_replay_manifest as tool


OMIT = object()


def token(value: int) -> str:
    return f"{value:032x}"


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def manifest_bytes(document) -> bytes:
    return (json.dumps(document, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def codes(findings) -> list:
    return [finding["code"] for finding in findings]


def has_finding(findings, code: str, field: str | None = None) -> bool:
    for finding in findings:
        if finding.get("code") != code:
            continue
        if field is None or finding.get("field") == field:
            return True
    return False


def work_item(report, index: int = 0):
    works = [item for item in report["items"] if item["section"] == "works"]
    return works[index]


def sample_item(report, index: int = 0):
    samples = [item for item in report["items"] if item["section"] == "samples"]
    return samples[index]


def side(number: int, schema=OMIT, process=OMIT, **overrides):
    result = {
        "input_sha256": digest(f"input-{number}"),
        "preview_sha256": digest(f"preview-{number}"),
        "export_sha256": digest(f"export-{number}"),
    }
    if schema is not OMIT:
        result["schemaVersion"] = schema
    if process is not OMIT:
        result["processVersion"] = process
    result.update(overrides)
    return result


def work(number: int, original_schema=OMIT, original_process=OMIT,
         replay_schema=OMIT, replay_process=OMIT, **overrides):
    record = {
        "work": token(5000 + number),
        "source": token(6000 + number),
        "license": {
            "credential_sha256": digest(f"work-license-{number}"),
            "uses": ["research"],
        },
        "original": side(number, original_schema, original_process),
        "replay": side(number, replay_schema, replay_process),
    }
    record.update(overrides)
    return record


def sample(number: int, split: str, use: str, **overrides):
    scope = {"research": "research", "display": "display",
             "history_seen": "research", "sealed": "sealed"}[use]
    history = "selected" if use == "history_seen" else "unseen"
    record = {
        "sample": token(number),
        "sha256": digest(f"sample-{number}"),
        "source": token(1000 + number),
        "session": token(2000 + number),
        "family": token(3000 + number),
        "subjects": [token(4000 + number)],
        "roll": None,
        "kind": "synthetic",
        "split": split,
        "approved": True,
        "history": history,
        "training": "excluded",
        "use": use,
        "license": {
            "credential_sha256": digest(f"sample-license-{number}"),
            "uses": [scope],
        },
    }
    record.update(overrides)
    return record


def valid_manifest():
    works = [
        work(1),  # omitted schemaVersion/processVersion: 3/1 by repo defaults
        work(2, 2, 1, 2, 1),  # legacy schemaVersion 2, PV1
        work(3, 3, 2, 3, 2),  # current schemaVersion 3, PV2
    ]
    samples = [
        sample(1, "explore", "research"),
        sample(2, "validation", "research"),
        sample(3, "explore", "display"),
        sample(4, "explore", "history_seen"),
        sample(5, "sealed", "sealed"),
    ]
    return {"format": tool.FORMAT, "works": works, "samples": samples}


@contextlib.contextmanager
def temp_dir(prefix="r4-05-replay-"):
    # Avoid TemporaryDirectory's restrictive mode on some Windows sandboxes.
    base = Path(tempfile.gettempdir())
    path = base / f"{prefix}{uuid.uuid4().hex}"
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


class ReplayManifestTests(unittest.TestCase):
    def test_valid_manifest_reports_sections_evidence_and_counts(self):
        document = valid_manifest()
        data = manifest_bytes(document)
        report = tool.check_manifest(data)

        self.assertEqual(report["exit_code"], 0)
        self.assertTrue(report["passed"])
        self.assertEqual(report["manifest_sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(report["host_process_versions"], [1, 2])
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["summary"]["works"],
                         {"total": 3, "eligible": 3, "ineligible": 0})
        self.assertEqual(report["summary"]["samples"]["total"], 5)
        self.assertEqual(report["summary"]["samples"]["eligible"], 5)
        self.assertEqual(report["summary"]["samples"]["by_use"],
                         {"research": 2, "display": 1, "history_seen": 1, "sealed": 1})
        self.assertEqual(report["summary"]["samples"]["by_split"],
                         {"explore": 3, "validation": 1, "sealed": 1})
        self.assertEqual(report["summary"]["finding_count"], 0)

        first = work_item(report)
        self.assertTrue(first["eligible"])
        self.assertEqual(first["pairing"], {
            "schemaVersion": True, "processVersion": True,
            "input_sha256": True, "preview_sha256": True, "export_sha256": True,
            "all_match": True,
        })
        self.assertEqual(first["original"]["schemaVersion"],
                         {"declared": None, "effective": 3, "class": "omitted"})
        self.assertEqual(first["original"]["processVersion"],
                         {"declared": None, "effective": 1, "class": "omitted"})
        self.assertEqual(first["original"]["preview_sha256"], digest("preview-1"))
        self.assertEqual(first["replay"]["export_sha256"], digest("export-1"))
        self.assertEqual(first["license"]["uses"], ["research"])

        for item in report["items"]:
            self.assertTrue(item["eligible"])
            self.assertEqual(item["findings"], [])
        self.assertEqual(sample_item(report, 4)["use"], "sealed")
        self.assertEqual(sample_item(report, 3)["history"], "selected")

        rendered = json.dumps(report, sort_keys=True)
        for value in (token(5001), token(6001), token(1), token(1001)):
            self.assertNotIn(value, rendered)
        self.assertIn(digest("preview-1"), rendered)
        self.assertIn(digest("export-1"), rendered)
        self.assertIn(digest("sample-license-1"), rendered)

    def test_cli_exit_codes_json_output_and_read_only_behavior(self):
        with temp_dir() as root:
            manifest = root / "manifest.json"
            data = manifest_bytes(valid_manifest())
            manifest.write_bytes(data)
            before = (manifest.read_bytes(), manifest.stat().st_mtime_ns)

            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = tool.main([str(manifest)])
            self.assertEqual(code, 0)
            self.assertEqual(err.getvalue(), "")
            payload = json.loads(out.getvalue())
            self.assertTrue(payload["passed"])
            self.assertEqual(payload["exit_code"], 0)
            self.assertEqual(manifest.read_bytes(), before[0])
            self.assertEqual(manifest.stat().st_mtime_ns, before[1])
            self.assertEqual(sorted(path.name for path in root.iterdir()), ["manifest.json"])

            bad = valid_manifest()
            bad["works"] = []
            manifest.write_bytes(manifest_bytes(bad))
            bad_before = manifest.read_bytes()
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = tool.main([str(manifest)])
            self.assertEqual(code, 1)
            self.assertEqual(err.getvalue(), "")
            payload = json.loads(out.getvalue())
            self.assertFalse(payload["passed"])
            self.assertEqual(payload["exit_code"], 1)
            self.assertIn("empty_section", codes(payload["findings"]))
            self.assertEqual(manifest.read_bytes(), bad_before)

            missing = root / "does-not-exist.json"
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = tool.main([str(missing)])
            self.assertEqual(code, 2)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["exit_code"], 2)
            self.assertEqual(payload["findings"][0]["code"], "input_unreadable")
            self.assertNotIn(str(root), out.getvalue())
            self.assertNotIn(str(missing), out.getvalue())
            self.assertEqual(err.getvalue(), "")

    def test_version_omission_legacy_current_and_pairing(self):
        document = valid_manifest()
        report = tool.check_manifest(manifest_bytes(document))
        self.assertTrue(report["passed"])
        self.assertEqual(work_item(report, 0)["original"]["schemaVersion"]["class"], "omitted")
        self.assertEqual(work_item(report, 1)["original"]["schemaVersion"]["class"], "legacy")
        self.assertEqual(work_item(report, 1)["original"]["processVersion"]["class"], "legacy")
        self.assertEqual(work_item(report, 2)["original"]["schemaVersion"]["class"], "current")
        self.assertEqual(work_item(report, 2)["original"]["processVersion"]["class"], "current")

        # Omission is the repo default, so explicit 3/1 is the same effective pair.
        omitted = valid_manifest()
        omitted["works"][0]["replay"] = side(1, 3, 1)
        report = tool.check_manifest(manifest_bytes(omitted))
        self.assertTrue(report["passed"])
        self.assertTrue(work_item(report)["pairing"]["all_match"])

        # Legacy schema 2 must not silently pair with current schema 3.
        upgraded = valid_manifest()
        upgraded["works"][1]["replay"] = side(2, 3, 1)
        report = tool.check_manifest(manifest_bytes(upgraded))
        self.assertFalse(report["passed"])
        self.assertTrue(has_finding(work_item(report, 1)["findings"], "version_pair_mismatch"))
        self.assertFalse(work_item(report, 1)["pairing"]["schemaVersion"])

        # Process version changes are also a pairing failure.
        changed = valid_manifest()
        changed["works"][1]["replay"] = side(2, 2, 2)
        report = tool.check_manifest(manifest_bytes(changed))
        self.assertTrue(has_finding(work_item(report, 1)["findings"], "version_pair_mismatch"))
        self.assertFalse(work_item(report, 1)["pairing"]["processVersion"])

        # A legacy schema 1 sidecar can still use PV2 in the repo's sidecar model.
        legacy = valid_manifest()
        legacy["works"][1]["original"] = side(2, 1, 2)
        legacy["works"][1]["replay"] = side(2, 1, 2)
        report = tool.check_manifest(manifest_bytes(legacy))
        self.assertTrue(report["passed"])
        self.assertEqual(work_item(report, 1)["original"]["schemaVersion"]["effective"], 1)

    def test_future_versions_are_blocked_and_preserved(self):
        future_schema = valid_manifest()
        future_schema["works"][0]["original"] = side(1, 4, 1)
        future_schema["works"][0]["replay"] = side(1, 4, 1)
        report = tool.check_manifest(manifest_bytes(future_schema))
        self.assertEqual(report["exit_code"], 1)
        item = work_item(report)
        self.assertFalse(item["eligible"])
        self.assertTrue(has_finding(item["findings"], "future_schema_version",
                                   "original.schemaVersion"))
        self.assertTrue(has_finding(item["findings"], "future_schema_version",
                                   "replay.schemaVersion"))
        self.assertEqual(item["original"]["schemaVersion"],
                         {"declared": 4, "effective": 4, "class": "future"})

        future_process = valid_manifest()
        future_process["works"][0]["original"] = side(1, 3, 99)
        future_process["works"][0]["replay"] = side(1, 3, 99)
        report = tool.check_manifest(manifest_bytes(future_process))
        item = work_item(report)
        self.assertTrue(has_finding(item["findings"], "future_process_version"))
        self.assertEqual(item["original"]["processVersion"],
                         {"declared": 99, "effective": 99, "class": "future"})
        self.assertFalse(item["eligible"])

        mixed = valid_manifest()
        mixed["works"][0]["original"] = side(1, 4, 1)
        mixed["works"][0]["replay"] = side(1, 3, 1)
        report = tool.check_manifest(manifest_bytes(mixed))
        item = work_item(report)
        self.assertTrue(has_finding(item["findings"], "future_schema_version"))
        self.assertTrue(has_finding(item["findings"], "version_pair_mismatch"))
        self.assertFalse(item["pairing"]["schemaVersion"])

    def test_host_process_version_capability(self):
        document = valid_manifest()
        document["hostProcessVersions"] = [1]
        report = tool.check_manifest(manifest_bytes(document))
        self.assertEqual(report["host_process_versions"], [1])
        self.assertFalse(work_item(report, 2)["eligible"])
        self.assertTrue(has_finding(work_item(report, 2)["findings"],
                                    "process_version_unavailable"))
        self.assertTrue(work_item(report, 0)["eligible"])
        self.assertTrue(work_item(report, 1)["eligible"])

        document = valid_manifest()
        document["hostProcessVersions"] = [1, 2]
        self.assertTrue(tool.check_manifest(manifest_bytes(document))["passed"])

        document = valid_manifest()
        document["hostProcessVersions"] = []
        report = tool.check_manifest(manifest_bytes(document))
        for index in range(3):
            self.assertTrue(has_finding(work_item(report, index)["findings"],
                                        "process_version_unavailable"))

        for bad in ([1, 1], [3], ["1"], [True], "1", None):
            document = valid_manifest()
            document["hostProcessVersions"] = bad
            report = tool.check_manifest(manifest_bytes(document))
            self.assertFalse(report["passed"])
            self.assertTrue(any(code in codes(report["findings"]) for code in (
                "invalid_host_process_versions", "duplicate_host_process_version")))

    def test_version_type_errors_are_not_defaulted(self):
        for bad in (0, -1, 3.0, "3", True, False, None, [], {}):
            document = valid_manifest()
            document["works"][0]["original"]["schemaVersion"] = bad
            report = tool.check_manifest(manifest_bytes(document))
            item = work_item(report)
            self.assertFalse(item["eligible"], bad)
            self.assertTrue(has_finding(item["findings"], "invalid_schema_version",
                                        "original.schemaVersion"), bad)
            self.assertEqual(item["original"]["schemaVersion"]["class"], "invalid")
            self.assertIsNone(item["original"]["schemaVersion"]["effective"])

        for bad in (0, -1, 1.5, 2.0, "2", True, False, None, [], {}):
            document = valid_manifest()
            document["works"][0]["original"]["processVersion"] = bad
            report = tool.check_manifest(manifest_bytes(document))
            item = work_item(report)
            self.assertFalse(item["eligible"], bad)
            self.assertTrue(has_finding(item["findings"], "invalid_process_version",
                                        "original.processVersion"), bad)
            self.assertEqual(item["original"]["processVersion"]["class"], "invalid")

        # Explicit null is a type error, not the omitted-value default.
        document = valid_manifest()
        document["works"][0]["original"]["schemaVersion"] = None
        document["works"][0]["original"]["processVersion"] = None
        report = tool.check_manifest(manifest_bytes(document))
        item = work_item(report)
        self.assertTrue(has_finding(item["findings"], "invalid_schema_version"))
        self.assertTrue(has_finding(item["findings"], "invalid_process_version"))
        self.assertNotEqual(item["original"]["schemaVersion"]["class"], "omitted")
        self.assertNotEqual(item["original"]["processVersion"]["class"], "omitted")

    def test_work_source_license_and_replay_evidence_are_required(self):
        for field in ("source", "license", "original", "replay"):
            document = valid_manifest()
            del document["works"][0][field]
            report = tool.check_manifest(manifest_bytes(document))
            item = work_item(report)
            self.assertFalse(item["eligible"], field)
            self.assertTrue(has_finding(item["findings"], "missing_field", field), field)

        document = valid_manifest()
        del document["works"][0]["license"]["credential_sha256"]
        del document["works"][0]["license"]["uses"]
        report = tool.check_manifest(manifest_bytes(document))
        item = work_item(report)
        self.assertTrue(has_finding(item["findings"], "missing_field",
                                    "license.credential_sha256"))
        self.assertTrue(has_finding(item["findings"], "missing_field", "license.uses"))

        document = valid_manifest()
        document["works"][0]["license"]["uses"] = ["display"]
        report = tool.check_manifest(manifest_bytes(document))
        self.assertTrue(has_finding(work_item(report)["findings"], "missing_license_scope"))

        for update, expected in (
            ({"credential_sha256": "bad"}, "invalid_digest"),
            ({"uses": []}, "invalid_license_uses"),
            ({"uses": ["research", "research"]}, "duplicate_license_use"),
            ({"uses": ["history_seen"]}, "invalid_license_use"),
            ({"extra": True}, "unknown_field"),
        ):
            document = valid_manifest()
            document["works"][0]["license"].update(update)
            report = tool.check_manifest(manifest_bytes(document))
            self.assertTrue(has_finding(work_item(report)["findings"], expected), update)

        # Self-reported booleans are unknown fields, not evidence.
        for field in ("replayable", "licensed", "approved", "verified"):
            document = valid_manifest()
            document["works"][0][field] = True
            report = tool.check_manifest(manifest_bytes(document))
            item = work_item(report)
            self.assertFalse(item["eligible"])
            self.assertTrue(has_finding(item["findings"], "unknown_field", field))

    def test_preview_export_and_input_digests_are_compared_and_preserved(self):
        for field, code, pairing_key in (
            ("preview_sha256", "preview_digest_mismatch", "preview_sha256"),
            ("export_sha256", "export_digest_mismatch", "export_sha256"),
            ("input_sha256", "input_digest_mismatch", "input_sha256"),
        ):
            document = valid_manifest()
            original_value = document["works"][0]["original"][field]
            replacement = digest(f"other-{field}")
            document["works"][0]["replay"][field] = replacement
            report = tool.check_manifest(manifest_bytes(document))
            item = work_item(report)
            self.assertFalse(item["eligible"])
            self.assertTrue(has_finding(item["findings"], code, field))
            self.assertFalse(item["pairing"][pairing_key])
            self.assertFalse(item["pairing"]["all_match"])
            self.assertEqual(item["original"][field], original_value)
            self.assertEqual(item["replay"][field], replacement)
            self.assertIn(original_value, json.dumps(item, sort_keys=True))
            self.assertIn(replacement, json.dumps(item, sort_keys=True))

        document = valid_manifest()
        document["works"][0]["original"]["preview_sha256"] = "A" * 64
        report = tool.check_manifest(manifest_bytes(document))
        self.assertTrue(has_finding(work_item(report)["findings"], "invalid_digest",
                                    "original.preview_sha256"))
        self.assertFalse(work_item(report)["pairing"]["preview_sha256"])

        document = valid_manifest()
        del document["works"][0]["original"]["export_sha256"]
        report = tool.check_manifest(manifest_bytes(document))
        item = work_item(report)
        self.assertTrue(has_finding(item["findings"], "missing_field",
                                    "original.export_sha256"))
        self.assertFalse(item["pairing"]["export_sha256"])

    def test_historical_replay_conflicts_block_validation_and_sealed(self):
        # Source overlap blocks both holdout splits and names the work record.
        for sample_index, work_index in ((1, 0), (4, 1)):
            document = valid_manifest()
            document["samples"][sample_index]["source"] = document["works"][work_index]["source"]
            report = tool.check_manifest(manifest_bytes(document))
            item = sample_item(report, sample_index)
            self.assertFalse(item["eligible"])
            conflicts = [finding for finding in item["findings"]
                         if finding["code"] == "historical_source_conflict"]
            self.assertEqual([finding["work_record"] for finding in conflicts],
                             [work_index + 1])
            self.assertEqual(conflicts[0]["field"], "source")
            self.assertFalse(report["passed"])

        # Every original/replay digest field is checked for both holdout splits.
        for sample_index in (1, 4):
            for field in ("input_sha256", "preview_sha256", "export_sha256"):
                document = valid_manifest()
                document["samples"][sample_index]["sha256"] = \
                    document["works"][0]["original"][field]
                report = tool.check_manifest(manifest_bytes(document))
                item = sample_item(report, sample_index)
                self.assertFalse(item["eligible"])
                conflicts = [finding for finding in item["findings"]
                             if finding["code"] == "historical_digest_conflict"]
                found = {(finding["work_record"], finding["work_side"],
                          finding["work_digest"]) for finding in conflicts}
                self.assertIn((1, "original", field), found)
                self.assertIn((1, "replay", field), found)

        # A work that is itself ineligible still contributes both historical
        # sides; original and replay matches are reported separately.
        document = valid_manifest()
        original_only = digest("original-only-input")
        replay_only = digest("replay-only-input")
        document["works"][0]["original"]["input_sha256"] = original_only
        document["works"][0]["replay"]["input_sha256"] = replay_only
        document["samples"][1]["sha256"] = original_only
        document["samples"][4]["sha256"] = replay_only
        report = tool.check_manifest(manifest_bytes(document))
        self.assertFalse(work_item(report, 0)["eligible"])
        validation = sample_item(report, 1)
        sealed = sample_item(report, 4)
        self.assertTrue(any(f["code"] == "historical_digest_conflict"
                            and f["work_record"] == 1
                            and f["work_side"] == "original"
                            and f["work_digest"] == "input_sha256"
                            for f in validation["findings"]))
        self.assertTrue(any(f["code"] == "historical_digest_conflict"
                            and f["work_record"] == 1
                            and f["work_side"] == "replay"
                            and f["work_digest"] == "input_sha256"
                            for f in sealed["findings"]))

        # Both conflict kinds can appear on the same holdout record.
        document = valid_manifest()
        document["samples"][1]["source"] = document["works"][0]["source"]
        document["samples"][1]["sha256"] = \
            document["works"][0]["original"]["preview_sha256"]
        report = tool.check_manifest(manifest_bytes(document))
        item = sample_item(report, 1)
        self.assertTrue(has_finding(item["findings"], "historical_source_conflict",
                                    "source"))
        self.assertTrue(has_finding(item["findings"], "historical_digest_conflict",
                                    "sha256"))

        # Multiple matching works and both sides are all reported.
        document = valid_manifest()
        document["works"][1]["source"] = document["works"][0]["source"]
        document["works"][1]["original"]["input_sha256"] = \
            document["works"][0]["original"]["input_sha256"]
        document["works"][1]["replay"]["input_sha256"] = \
            document["works"][0]["original"]["input_sha256"]
        document["samples"][1]["source"] = document["works"][0]["source"]
        document["samples"][1]["sha256"] = \
            document["works"][0]["original"]["input_sha256"]
        report = tool.check_manifest(manifest_bytes(document))
        item = sample_item(report, 1)
        source_records = sorted(
            finding["work_record"] for finding in item["findings"]
            if finding["code"] == "historical_source_conflict")
        self.assertEqual(source_records, [1, 2])
        digest_matches = {
            (finding["work_record"], finding["work_side"], finding["work_digest"])
            for finding in item["findings"]
            if finding["code"] == "historical_digest_conflict"
        }
        self.assertEqual(digest_matches, {
            (1, "original", "input_sha256"),
            (1, "replay", "input_sha256"),
            (2, "original", "input_sha256"),
            (2, "replay", "input_sha256"),
        })

        # An ineligible historical work still contributes its declared evidence.
        document = valid_manifest()
        document["works"][0]["original"]["schemaVersion"] = 4
        document["works"][0]["replay"]["schemaVersion"] = 4
        document["samples"][1]["source"] = document["works"][0]["source"]
        document["samples"][1]["sha256"] = \
            document["works"][0]["original"]["export_sha256"]
        report = tool.check_manifest(manifest_bytes(document))
        self.assertFalse(work_item(report, 0)["eligible"])
        item = sample_item(report, 1)
        self.assertTrue(any(f["code"] == "historical_source_conflict"
                            and f["work_record"] == 1 for f in item["findings"]))
        self.assertTrue(any(f["code"] == "historical_digest_conflict"
                            and f["work_record"] == 1
                            and f["work_side"] == "original"
                            and f["work_digest"] == "export_sha256"
                            for f in item["findings"]))

    def test_explore_may_reuse_historical_work_source_and_digest(self):
        document = valid_manifest()
        reuse = sample(6, "explore", "research")
        reuse["source"] = document["works"][0]["source"]
        reuse["sha256"] = document["works"][0]["original"]["preview_sha256"]
        document["samples"].append(reuse)
        report = tool.check_manifest(manifest_bytes(document))
        self.assertTrue(report["passed"], report["items"])
        item = sample_item(report, 5)
        self.assertTrue(item["eligible"])
        self.assertFalse(any(f["code"] in ("historical_source_conflict",
                                           "historical_digest_conflict")
                             for f in item["findings"]))

    def test_sample_use_classes_and_license_scopes(self):
        for use, split, history in (
            ("research", "explore", "unseen"),
            ("research", "validation", "unseen"),
            ("display", "explore", "unseen"),
            ("history_seen", "explore", "selected"),
            ("history_seen", "explore", "opened"),
            ("sealed", "sealed", "unseen"),
        ):
            document = valid_manifest()
            row = document["samples"][0]
            row.update(use=use, split=split, history=history, training="excluded")
            # Give the explore row a license scope matching its use.
            scope = {"research": "research", "display": "display",
                     "history_seen": "research", "sealed": "sealed"}[use]
            row["license"]["uses"] = [scope]
            # Replace the other samples so every split remains nonempty.
            document["samples"] = [row, sample(2, "validation", "research"),
                                   sample(3, "explore", "display"),
                                   sample(4, "explore", "history_seen"),
                                   sample(5, "sealed", "sealed")]
            # The edited row may collide with the canonical rows' groups; isolate it.
            row.update(source=token(9100), session=token(9200), family=token(9300),
                       subjects=[token(9400)], sample=token(9000),
                       sha256=digest("isolated-sample"))
            row["license"]["credential_sha256"] = digest(f"isolated-{use}-{split}")
            report = tool.check_manifest(manifest_bytes(document))
            self.assertTrue(report["passed"], (use, split, history, report["items"][3]))

        document = valid_manifest()
        document["samples"][0]["use"] = "unknown"
        report = tool.check_manifest(manifest_bytes(document))
        self.assertTrue(has_finding(sample_item(report, 0)["findings"], "invalid_use"))

        mismatches = [
            (0, {"use": "sealed", "split": "explore", "license": {"credential_sha256": digest("x"), "uses": ["sealed"]}}),
            (4, {"use": "research", "license": {"credential_sha256": digest("y"), "uses": ["research"]}}),
            (2, {"split": "validation", "training": "excluded"}),
            (3, {"split": "validation", "training": "excluded"}),
            (1, {"use": "display", "license": {"credential_sha256": digest("z"), "uses": ["display"]}}),
        ]
        for index, update in mismatches:
            document = valid_manifest()
            document["samples"][index].update(update)
            report = tool.check_manifest(manifest_bytes(document))
            self.assertTrue(has_finding(sample_item(report, index)["findings"],
                                        "use_split_mismatch"), (index, update))

        for history in ("unseen", "unknown"):
            document = valid_manifest()
            document["samples"][3]["history"] = history
            report = tool.check_manifest(manifest_bytes(document))
            self.assertTrue(has_finding(sample_item(report, 3)["findings"],
                                        "history_seen_mismatch"), history)

        # License scope is checked for every usage class, not just the label.
        for index, scope in ((0, "display"), (2, "research"),
                             (3, "display"), (4, "research")):
            document = valid_manifest()
            document["samples"][index]["license"]["uses"] = [scope]
            report = tool.check_manifest(manifest_bytes(document))
            self.assertTrue(has_finding(sample_item(report, index)["findings"],
                                        "missing_license_scope"), (index, scope))

    def test_sample_reuses_check_splits_rules(self):
        for approved in (False, 1, "true", None):
            document = valid_manifest()
            document["samples"][0]["approved"] = approved
            report = tool.check_manifest(manifest_bytes(document))
            self.assertTrue(has_finding(sample_item(report, 0)["findings"],
                                        "use_not_approved"), approved)

        # approved=true alone cannot stand in for a missing license.
        document = valid_manifest()
        del document["samples"][0]["license"]
        report = tool.check_manifest(manifest_bytes(document))
        item = sample_item(report, 0)
        self.assertFalse(item["eligible"])
        self.assertTrue(has_finding(item["findings"], "missing_field", "license"))

        for field in ("sample", "sha256", "source", "session", "family", "subjects",
                      "roll", "kind", "split", "approved", "history", "training",
                      "use", "license"):
            document = valid_manifest()
            del document["samples"][0][field]
            report = tool.check_manifest(manifest_bytes(document))
            self.assertTrue(has_finding(sample_item(report, 0)["findings"],
                                        "missing_field", field), field)

        for split in ("validation", "sealed"):
            index = 1 if split == "validation" else 4
            for update in ({"history": "selected"}, {"history": "opened"},
                           {"history": "unknown"}, {"training": "overlap"},
                           {"training": "unknown"}):
                document = valid_manifest()
                document["samples"][index].update(update)
                report = tool.check_manifest(manifest_bytes(document))
                self.assertTrue(has_finding(sample_item(report, index)["findings"],
                                            "uncertain_independence"), (split, update))

        document = valid_manifest()
        document["samples"][0].update(kind="film", roll=None)
        report = tool.check_manifest(manifest_bytes(document))
        self.assertTrue(has_finding(sample_item(report, 0)["findings"], "missing_roll"))
        document["samples"][0]["roll"] = token(777)
        report = tool.check_manifest(manifest_bytes(document))
        self.assertTrue(report["passed"])

        for key in ("sample", "sha256"):
            document = valid_manifest()
            document["samples"].append(copy.deepcopy(document["samples"][0]))
            report = tool.check_manifest(manifest_bytes(document))
            self.assertTrue(has_finding(sample_item(report, 5)["findings"],
                                        "repeated_" + key), key)

        for i, j in ((0, 1), (1, 2), (1, 3), (0, 4), (2, 4), (3, 4)):
            for key in ("source", "session", "family", "roll", "subjects"):
                document = valid_manifest()
                if key == "roll":
                    document["samples"][i].update(kind="film", roll=token(801))
                    document["samples"][j].update(kind="scan", roll=token(801))
                elif key == "subjects":
                    document["samples"][j]["subjects"] = list(document["samples"][i]["subjects"])
                else:
                    document["samples"][j][key] = document["samples"][i][key]
                report = tool.check_manifest(manifest_bytes(document))
                target = j
                self.assertTrue(has_finding(sample_item(report, target)["findings"],
                                            "repeated_group"), (i, j, key))
                finding = next(f for f in sample_item(report, target)["findings"]
                               if f["code"] == "repeated_group")
                self.assertEqual(finding["group"],
                                 "subject" if key == "subjects" else key)

        # Same-split shared groups are allowed by the existing check_splits rule.
        document = valid_manifest()
        extra = sample(6, "explore", "research")
        extra["source"] = document["samples"][0]["source"]
        extra["session"] = document["samples"][0]["session"]
        extra["family"] = document["samples"][0]["family"]
        extra["subjects"] = list(document["samples"][0]["subjects"])
        document["samples"].append(extra)
        report = tool.check_manifest(manifest_bytes(document))
        self.assertTrue(report["passed"])

        document = valid_manifest()
        document["samples"][0]["subjects"] = [token(4100), token(4100)]
        report = tool.check_manifest(manifest_bytes(document))
        self.assertTrue(has_finding(sample_item(report, 0)["findings"],
                                    "duplicate_subject"))

        for bad, code in (([], "invalid_subjects"), ("x", "invalid_subjects"),
                          (["private"], "invalid_anonymous_id"),
                          ([{}], "invalid_anonymous_id")):
            document = valid_manifest()
            document["samples"][0]["subjects"] = bad
            report = tool.check_manifest(manifest_bytes(document))
            self.assertTrue(has_finding(sample_item(report, 0)["findings"], code), bad)

        for field, bad, code in (
            ("kind", "image", "invalid_kind"),
            ("split", "test", "invalid_split"),
            ("history", None, "invalid_history"),
            ("training", [], "invalid_training"),
            ("source", "private", "invalid_anonymous_id"),
            ("sha256", "0" * 63, "invalid_digest"),
        ):
            document = valid_manifest()
            document["samples"][0][field] = bad
            report = tool.check_manifest(manifest_bytes(document))
            self.assertTrue(has_finding(sample_item(report, 0)["findings"], code,
                                        field), (field, bad))

    def test_sections_and_splits_must_be_nonempty(self):
        document = valid_manifest()
        document["works"] = []
        report = tool.check_manifest(manifest_bytes(document))
        self.assertTrue(has_finding(report["findings"], "empty_section", "works"))
        self.assertFalse(report["passed"])

        document = valid_manifest()
        document["samples"] = []
        report = tool.check_manifest(manifest_bytes(document))
        self.assertTrue(has_finding(report["findings"], "empty_section", "samples"))

        for split in ("explore", "validation", "sealed"):
            document = valid_manifest()
            document["samples"] = [row for row in document["samples"] if row["split"] != split]
            # Keep every use represented where needed; the missing split is the failure.
            if split == "sealed":
                document["samples"][0]["use"] = "research"
            report = tool.check_manifest(manifest_bytes(document))
            self.assertTrue(has_finding(report["findings"], "empty_split"), split)

    def test_strict_json_rejects_duplicates_constants_depth_and_bad_root(self):
        for raw in (b'{"a":1,"a":2}', b'{"a":2,"a":1}'):
            value, duplicates, error = tool.parse_json_bytes(raw)
            self.assertIsNone(value)
            self.assertIsNone(error)
            self.assertEqual(duplicates, [{"path": "$", "key": "a",
                                           "occurrences": [0, 1]}])

        value, duplicates, error = tool.parse_json_bytes(
            b'{"outer":{"x":1,"x":2},"tail":3}')
        self.assertIsNone(value)
        self.assertEqual(duplicates[0]["path"], '$["outer"]')
        self.assertEqual(duplicates[0]["key"], "x")
        self.assertEqual(duplicates[0]["occurrences"], [0, 1])

        value, duplicates, error = tool.parse_json_bytes(
            b'{"items":[{"z":1,"z":2}]}')
        self.assertIsNone(value)
        self.assertEqual(duplicates[0]["path"], '$["items"][0]')

        for raw, code in (
            (b"\xff", "invalid_utf8"),
            (b"{", "invalid_json"),
            (b'{"x":NaN}', "invalid_json"),
            (b'{"x":Infinity}', "invalid_json"),
            (b'{"x":-Infinity}', "invalid_json"),
            (b"\xef\xbb\xbf{}", "invalid_json"),
        ):
            value, duplicates, error = tool.parse_json_bytes(raw)
            self.assertIsNone(value)
            self.assertEqual(duplicates, [])
            self.assertEqual(error["code"], code, raw)

        depth = sys.getrecursionlimit() + 100
        value, duplicates, error = tool.parse_json_bytes(b"[" * depth + b"1" + b"]" * depth)
        self.assertIsNone(value)
        self.assertEqual(error["code"], "invalid_json")

        # Duplicate keys anywhere reject the manifest before folding.
        data = (b'{"format":"r4-05-replay-v1","format":"r4-05-replay-v1",'
                b'"works":[],"samples":[]}')
        report = tool.check_manifest(data)
        self.assertEqual(report["exit_code"], 1)
        self.assertTrue(has_finding(report["findings"], "duplicate_key"))
        self.assertEqual(report["items"], [])

        report = tool.check_manifest(b"[]")
        self.assertTrue(has_finding(report["findings"], "invalid_type", "$"))
        self.assertEqual(report["exit_code"], 1)

    def test_contract_shape_unknown_fields_and_duplicates(self):
        for update, code, field in (
            ({"format": "other"}, "invalid_format", "format"),
            ({"extra": True}, "unknown_field", "extra"),
        ):
            document = valid_manifest()
            document.update(update)
            report = tool.check_manifest(manifest_bytes(document))
            self.assertTrue(has_finding(report["findings"], code, field))

        for field in ("format", "works", "samples"):
            document = valid_manifest()
            del document[field]
            report = tool.check_manifest(manifest_bytes(document))
            self.assertTrue(has_finding(report["findings"], "missing_field", field))

        for field in ("works", "samples"):
            document = valid_manifest()
            document[field] = {}
            report = tool.check_manifest(manifest_bytes(document))
            self.assertTrue(has_finding(report["findings"], "invalid_type", field))

        document = valid_manifest()
        document["works"][0]["extra"] = True
        document["works"][0]["original"]["futureKey"] = 1
        report = tool.check_manifest(manifest_bytes(document))
        self.assertTrue(has_finding(work_item(report)["findings"], "unknown_field", "extra"))
        self.assertTrue(has_finding(work_item(report)["findings"], "unknown_field",
                                    "original.futureKey"))

        document = valid_manifest()
        document["samples"][0]["extra"] = True
        document["samples"][0]["license"]["extra"] = True
        report = tool.check_manifest(manifest_bytes(document))
        self.assertTrue(has_finding(sample_item(report)["findings"], "unknown_field", "extra"))
        self.assertTrue(has_finding(sample_item(report)["findings"], "unknown_field",
                                    "license.extra"))

        document = valid_manifest()
        document["works"].append(copy.deepcopy(document["works"][0]))
        report = tool.check_manifest(manifest_bytes(document))
        self.assertTrue(has_finding(work_item(report, 3)["findings"], "repeated_work"))

        document = valid_manifest()
        document["works"][0] = None
        document["samples"][0] = None
        report = tool.check_manifest(manifest_bytes(document))
        self.assertTrue(has_finding(work_item(report)["findings"], "invalid_type", "$"))
        self.assertTrue(has_finding(sample_item(report)["findings"], "invalid_type", "$"))
        self.assertEqual(report["exit_code"], 1)

    def test_report_never_echoes_anonymous_ids_or_input_paths(self):
        document = valid_manifest()
        tokens = []
        for row in document["works"]:
            tokens.extend([row["work"], row["source"]])
        for row in document["samples"]:
            tokens.extend([row["sample"], row["source"], row["session"],
                           row["family"], *row["subjects"]])
        report = tool.check_manifest(manifest_bytes(document))
        rendered = json.dumps(report, sort_keys=True)
        for value in tokens:
            self.assertNotIn(value, rendered)

        with temp_dir() as root:
            missing = root / "sensitive-name.json"
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(tool.main([str(missing)]), 2)
            self.assertNotIn(str(root), out.getvalue())
            self.assertNotIn(missing.name, out.getvalue())
            self.assertNotIn(str(root), err.getvalue())


if __name__ == "__main__":
    unittest.main()
