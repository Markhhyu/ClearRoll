"""No decoder runs here. Verify source scope and inject controls only into copies."""

from copy import deepcopy
from difflib import unified_diff
from hashlib import sha256
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
with patch.object(sys, "path", [str(HERE.parents[2] / "tools/imaging_next"), *sys.path]):
    from raw_origin import generate as gen, run_origin as origin


class OriginPreflight(unittest.TestCase):
    def test_change_is_confined_to_spatial_lookup(self):
        source = gen.DECODER.read_text(encoding="utf-8")
        delta = list(unified_diff(source.splitlines(), gen.transform().splitlines(), n=0))
        removed = [s[1:].strip() for s in delta[2:] if s.startswith("-")]
        added = [s[1:].strip() for s in delta[2:] if s.startswith("+")]
        self.assertEqual(len(removed), 2)
        self.assertEqual(len(added), 3)
        self.assertIn("std::make_unique<detail::CameraLibRaw>", removed[0])
        self.assertIn("std::make_unique<::raw_origin::Camera>", added[0])
        self.assertEqual("const auto origin = raw->origin();", added[1])
        self.assertEqual(added[2].replace(" + origin[0])", "").replace(" + origin[1])", "").replace(
            "((size_t", "(size_t"
        ), removed[1])
        observer = gen.observer()
        self.assertNotIn("int main(", observer)
        self.assertNotIn("observe_library", observer)
        self.assertIn("unpack_bayer_raw(source, &wb, false, false", observer)

    def test_frozen_input_membership_and_geometry(self):
        slots = changed = 0
        digests = set()
        for case, prior, data in origin.matrix():
            truth, source = origin.reference(data)
            self.assertEqual(source["active"], [*case.start, *case.size])
            self.assertEqual(source["landed"], prior["production"]["geometry"][2:6])
            digests.add(prior["input_sha256"])
            differences = sum(a != b for a, b in zip(truth, prior["production"]["black"], strict=True))
            slots += differences
            changed += int(bool(differences))
        self.assertEqual((len(digests), slots, changed), (80, 96, 24))

    def test_offline_origin_controls(self):
        # Injected positive, using literal answers for one both-axes shift. Never written as a receipt.
        case, prior, data = next(args for args in origin.matrix() if args[0].key == "RGGB-t1l1-40x32-b4")
        truth, source = origin.reference(data)
        self.assertEqual(truth, [960, 704, 576, 512])
        self.assertEqual(source["ifd_filters"], 0x94949494)
        source["fc"] = [2, 3, 1, 0] * 4
        row = {
            "case": case.key,
            "input_sha256": prior["input_sha256"],
            "origin": source,
            "candidate": dict(prior["production"], black=truth),
        }
        self.assertEqual(origin.compare(case, prior, data, row), (4, 1209, 1209))
        for key, index in (
            ("active", 0), ("active", 1), ("active", 2), ("landed", 3),
            ("selection", 0), ("selection", 1), ("selection", 2), ("selection", 3),
            ("selection", 4), ("selection", 5), ("layout", 4), ("layout", 5),
            ("layout", 7), ("layout", 8), ("ifd_black", 7), ("parsed_black", 9),
            ("unpack_black", 10), ("delta", 0), ("delta", 1), ("fc", 3),
        ):
            bad = deepcopy(row)
            bad["origin"][key][index] += 1
            with self.assertRaisesRegex(ValueError, "provenance"):
                origin.compare(case, prior, data, bad)
        for field in ("cfa", "black", "white", "pattern", "channels", "scale_bits", "wb_bits", "clipped"):
            bad = deepcopy(row)
            bad["candidate"][field][0] ^= 1
            with self.assertRaises(ValueError, msg=field):
                origin.compare(case, prior, data, bad)
        with self.assertRaisesRegex(ValueError, "input identity"):
            origin.compare(case, prior, data[:-1], row)

    def test_timeout_preserves_evidence_without_retry(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(origin.subprocess, "run") as run:
            probe = Path(temp) / "raw_origin"
            probe.touch()
            out = Path(temp) / "first"
            run.side_effect = TimeoutError("controlled")
            with self.assertRaises(TimeoutError):
                origin.collect(probe, out)
            run.assert_called_once()
            self.assertEqual(len(run.call_args.args[0]), 2)
            self.assertIn("STOP TimeoutError", (out / "stderr.log").read_text(encoding="ascii"))
            self.assertFalse((out / "summary.json").exists())
            with self.assertRaises(FileExistsError):
                origin.collect(probe, out)
            run.assert_called_once()


class OriginNativeReplay(unittest.TestCase):
    def test_sealed_matrix(self):
        records = HERE / "observations.jsonl"
        self.assertEqual(
            sha256(records.read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
            "e05ad329f78c6c7781aa48dded53a4c9cd167aa4c54a9bc91d2d50ac1021f80d",
        )
        self.assertEqual(
            origin.replay(records),
            {
                "scope": "synthetic_single_ifd_only",
                "cases": 80,
                "original_black_mismatch_cases": 24,
                "candidate_black_mismatch_cases": 0,
                "changed_slots": 96,
                "affected_positions": 28740,
                "matched_bayer_codes": 97304,
                "unchanged_cases": 56,
                "nomination_allowed": False,
                "real_error_signed": False,
            },
        )

    def test_incomplete_and_inconsistent_records(self):
        records = HERE / "observations.jsonl"
        first, second = records.read_bytes().splitlines()[:2]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "partial.jsonl"
            for content in (first, first + b"\n" + first, second):
                path.write_bytes(content)
                with self.assertRaises(ValueError):
                    origin.replay(path)
        case, prior, data = next(origin.matrix())
        row = origin.parse(first)
        row["candidate"]["bayer"]["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "digest"):
            origin.compare(case, prior, data, row)


if __name__ == "__main__":
    unittest.main()
