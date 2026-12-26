"""Synthetic positive/negative tests for RAW02I-D frozen candidate.

Uses only public constants/header from the repository and synthetic 65^3
payloads; no private images, raw logs, old experiment directories or GPU.
"""
from __future__ import annotations

import hashlib
import csv
import io
import os
import tempfile
import unittest
from pathlib import Path

import numpy as np

import candidate


def make_source(*, diagonal_base=2.5, diagonal_step=0.01, offdiag=0.5,
                outside=1.234):
    header = candidate.public_header()
    lut = np.full((candidate.SIDE, candidate.SIDE, candidate.SIDE, 3),
                  np.float32(outside), dtype=np.float32)
    frozen = set(candidate.frozen_vertices())
    for i, j, k in frozen:
        if i == j == k:
            lut[i, j, k] = np.float32(diagonal_base - diagonal_step * i)
        else:
            lut[i, j, k] = np.float32(offdiag)
    # The sixth diagonal anchor (5,5,5) is read-only and outside the frozen set.
    lut[5, 5, 5] = np.float32(diagonal_base - diagonal_step * 5)
    return header + lut.astype("<f4").tobytes()


def vertex_offset(i, j, k):
    return candidate.HEADER_BYTES + ((i * candidate.SIDE + j) * candidate.SIDE + k) * 12


class CandidateTests(unittest.TestCase):
    def test_frozen_region_lists(self):
        self.assertEqual(candidate.ALGORITHM,
                         "RAW02I-D-dark-end-diagonal-envelope-clamp-v1")
        self.assertEqual(len(candidate.frozen_cells()), 11)
        self.assertEqual(len(candidate.frozen_vertices()), 48)
        cells = set(candidate.frozen_cells())
        self.assertIn((0, 0, 0), cells)
        self.assertIn((4, 3, 3), cells)
        vertices = set(candidate.frozen_vertices())
        self.assertIn((0, 1, 0), vertices)
        self.assertIn((4, 4, 4), vertices)
        self.assertIn((5, 4, 4), vertices)
        self.assertNotIn((5, 5, 5), vertices)
        self.assertEqual(len(candidate.public_header()), 28)

    def test_positive_bright_corners_clamped_and_bytes_preserved(self):
        source = make_source(offdiag=0.5)
        cand, _ = candidate._generate_detail(source, require_public_hash=False)
        self.assertIsInstance(cand, bytes)
        self.assertEqual(len(cand), len(source))
        self.assertEqual(cand[:28], source[:28])
        self.assertNotEqual(cand, source)
        changes = candidate._changes(source, cand, require_public_hash=False)
        self.assertTrue(changes)
        self.assertEqual([tuple(c["index"]) for c in changes],
                         sorted(tuple(c["index"]) for c in changes))
        frozen = set(candidate.frozen_vertices())
        for item in changes:
            idx = tuple(item["index"])
            self.assertIn(idx, frozen)
            self.assertFalse(idx[0] == idx[1] == idx[2])
            self.assertTrue(all(v > 0.5 for v in item["new"]))
            self.assertTrue(all(v >= o for v, o in zip(item["new"], item["old"])))
            diffs = [n - o for n, o in zip(item["new"], item["old"])]
            self.assertLess(max(diffs) - min(diffs), 2e-5)
            off = vertex_offset(*idx)
            self.assertEqual(cand[off:off + 12].hex(), item["new_hex"])
            self.assertEqual(source[off:off + 12].hex(), item["old_hex"])
        src_lut = np.frombuffer(source, "<u4", offset=28).reshape(65, 65, 65, 3)
        cand_lut = np.frombuffer(cand, "<u4", offset=28).reshape(65, 65, 65, 3)
        mask = np.zeros((65, 65, 65), dtype=bool)
        for idx in frozen:
            mask[idx] = True
        np.testing.assert_array_equal(src_lut[~mask], cand_lut[~mask])
        for i, j, k in frozen:
            if i == j == k:
                np.testing.assert_array_equal(src_lut[i, j, k], cand_lut[i, j, k])
        # Repeated generation is byte-identical; identity is deterministic.
        cand2, _ = candidate._generate_detail(source, require_public_hash=False)
        self.assertEqual(cand2, cand)
        ident = candidate._identity(source, cand, require_public_hash=False)
        self.assertEqual(ident, candidate._identity(source, cand2, require_public_hash=False))
        self.assertEqual(ident["algorithm"], candidate.ALGORITHM)
        self.assertEqual(ident["changes_count"], len(changes))
        self.assertEqual(ident["source_sha256"],
                         hashlib.sha256(source).hexdigest())
        self.assertEqual(ident["candidate_sha256"],
                         hashlib.sha256(cand).hexdigest())
        self.assertEqual(ident["changes"], changes)
        report = candidate._verify(source, cand, require_public_hash=False)
        self.assertTrue(report["ok"])
        self.assertTrue(report["rollback_exact"])
        self.assertEqual(report["changes_count"], len(changes))
        self.assertEqual(candidate._rollback(source, cand, require_public_hash=False), source)

    def test_negative_no_change_when_not_brighter(self):
        equal = make_source(diagonal_base=2.0, diagonal_step=0.0,
                            offdiag=2.0, outside=2.0)
        cand, _ = candidate._generate_detail(equal, require_public_hash=False)
        self.assertEqual(cand, equal)
        self.assertEqual(candidate._changes(equal, cand, require_public_hash=False), [])
        ident = candidate._identity(equal, cand, require_public_hash=False)
        self.assertEqual(ident["changes_count"], 0)
        report = candidate._verify(equal, cand, require_public_hash=False)
        self.assertTrue(report["ok"])
        self.assertEqual(report["changes_count"], 0)
        self.assertEqual(candidate._rollback(equal, cand, require_public_hash=False), equal)
        darker = make_source(diagonal_base=2.0, diagonal_step=0.0,
                             offdiag=4.0, outside=1.0)
        cand_dark, _ = candidate._generate_detail(darker, require_public_hash=False)
        self.assertEqual(cand_dark, darker)
        self.assertEqual(candidate._changes(darker, cand_dark, require_public_hash=False), [])

    def test_apply_non_overwrite_and_tamper_checks(self):
        source = make_source(offdiag=0.5)
        cand, _ = candidate._generate_detail(source, require_public_hash=False)
        temp_root = (Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir()))
                     / "CR-RAW02I-80D7" / "D")
        temp_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="raw02i-test-", dir=temp_root) as tmp:
            root = Path(tmp)
            dest = root / "candidate.lut3d"
            result = candidate._apply(source, dest, require_public_hash=False)
            self.assertTrue(result["applied"])
            self.assertEqual(result["bytes_written"], len(cand))
            self.assertEqual(dest.read_bytes(), cand)
            self.assertEqual(result["candidate_sha256"],
                             hashlib.sha256(cand).hexdigest())
            existing = root / "existing.lut3d"
            existing.write_bytes(b"keep-me")
            with self.assertRaises(FileExistsError):
                candidate._apply(source, existing, require_public_hash=False)
            self.assertEqual(existing.read_bytes(), b"keep-me")
            with self.assertRaises(FileExistsError):
                candidate._apply(source, dest, require_public_hash=False)
            self.assertEqual(dest.read_bytes(), cand)
        # Tampering outside the frozen neighborhood or header is rejected.
        outside_tamper = bytearray(cand)
        outside_tamper[vertex_offset(64, 64, 64)] ^= 1
        with self.assertRaises(ValueError):
            candidate._changes(source, bytes(outside_tamper), require_public_hash=False)
        with self.assertRaises(ValueError):
            candidate._verify(source, bytes(outside_tamper), require_public_hash=False)
        with self.assertRaises(ValueError):
            candidate._rollback(source, bytes(outside_tamper), require_public_hash=False)
        header_tamper = bytearray(cand)
        header_tamper[0] ^= 1
        with self.assertRaises(ValueError):
            candidate._verify(source, bytes(header_tamper), require_public_hash=False)
        diagonal_tamper = bytearray(cand)
        off = vertex_offset(1, 1, 1)
        diagonal_tamper[off:off + 12] = np.array([1.0, 1.0, 1.0], "<f4").tobytes()
        with self.assertRaises(ValueError):
            candidate._changes(source, bytes(diagonal_tamper), require_public_hash=False)
        with self.assertRaises(ValueError):
            candidate._verify(source, bytes(diagonal_tamper), require_public_hash=False)
        # A modified frozen non-diagonal byte fails deterministic verify but can
        # still be rolled back to the exact source bytes.
        frozen_tamper = bytearray(cand)
        idx = tuple(candidate._changes(source, cand, require_public_hash=False)[0]["index"])
        off = vertex_offset(*idx)
        frozen_tamper[off:off + 12] = np.array([9.0, 9.0, 9.0], "<f4").tobytes()
        with self.assertRaises(ValueError):
            candidate._verify(source, bytes(frozen_tamper), require_public_hash=False)
        self.assertEqual(candidate._rollback(source, bytes(frozen_tamper),
                                             require_public_hash=False), source)

    def test_invalid_sources_and_outputs(self):
        source = make_source()
        with self.assertRaises(TypeError):
            candidate.generate(None)
        with self.assertRaises(ValueError):
            candidate.generate(source[:-1])
        with self.assertRaises(ValueError):
            candidate.generate(b"x" + source[1:])
        bad_payload = bytearray(source)
        bad_payload[28:32] = np.array([np.nan], "<f4").tobytes()
        with self.assertRaises(ValueError):
            candidate._generate_detail(bytes(bad_payload), require_public_hash=False)
        cand, _ = candidate._generate_detail(source, require_public_hash=False)
        with self.assertRaises(ValueError):
            candidate._verify(source, cand[:-1], require_public_hash=False)
        with self.assertRaises(ValueError):
            candidate._verify(source, b"x" + cand[1:], require_public_hash=False)
        bad_cand = bytearray(cand)
        bad_cand[28:32] = np.array([np.inf], "<f4").tobytes()
        with self.assertRaises(ValueError):
            candidate._changes(source, bytes(bad_cand), require_public_hash=False)
        with self.assertRaises(ValueError):
            candidate._verify(source, bytes(bad_cand), require_public_hash=False)
        with self.assertRaises(ValueError):
            candidate._rollback(source, bytes(bad_cand), require_public_hash=False)

    def test_public_api_requires_h_file_sha256_identity(self):
        source = make_source(offdiag=0.5)
        cand, _ = candidate._generate_detail(source, require_public_hash=False)
        self.assertNotEqual(cand, source)
        # Synthetic payload has the public header but not the public H-file SHA-256.
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            candidate.generate(source)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            candidate.changes(source, cand)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            candidate.identity(source, cand)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            candidate.verify(source, cand)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            candidate.rollback(source, cand)
        temp_root = (Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir()))
                     / "CR-RAW02I-80D7" / "D")
        temp_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="raw02i-hash-", dir=temp_root) as tmp:
            dest = Path(tmp) / "candidate.lut3d"
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                candidate.apply(source, dest)
            self.assertFalse(dest.exists())

    def test_public_constants_digest_mismatch_rejected(self):
        public = candidate._load_public()
        ident = public["identity"]
        constants = public["constants"]
        # Every loaded public FP32 constant is checked by little-endian digest.
        for key in sorted(constants):
            tampered = {k: v.copy() for k, v in constants.items()}
            arr = tampered[key].copy()
            arr[0] = np.nextafter(arr[0], np.float32(np.inf))
            self.assertEqual(arr.shape, constants[key].shape)
            self.assertTrue(np.isfinite(arr).all())
            tampered[key] = arr
            with self.assertRaisesRegex(ValueError, "SHA-256", msg=key):
                candidate._validate_public_constant_digests(ident, tampered)
        # _load_public itself rejects a same-shape finite scan constant edit.
        temp_root = (Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir()))
                     / "CR-RAW02I-80D7" / "D")
        temp_root.mkdir(parents=True, exist_ok=True)
        original_docs = candidate.DOCS
        try:
            with tempfile.TemporaryDirectory(prefix="raw02i-digest-", dir=temp_root) as tmp:
                docs = Path(tmp)
                (docs / "RAW02H-ID.json").write_text(
                    (original_docs / "RAW02H-ID.json").read_text(encoding="utf-8"),
                    encoding="utf-8")
                with (original_docs / "RAW02H-CONSTANTS.csv").open(
                        encoding="utf-8", newline="") as fp:
                    rows = list(csv.DictReader(fp))
                found = False
                for row in rows:
                    if row["key"] == "scan_chd" and row["index"] == "0":
                        row["fp32"] = repr(float(np.nextafter(
                            np.float32(float(row["fp32"])), np.float32(np.inf))))
                        found = True
                self.assertTrue(found)
                buf = io.StringIO()
                writer = csv.DictWriter(buf, fieldnames=["key", "index", "fp32"],
                                        lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
                (docs / "RAW02H-CONSTANTS.csv").write_text(buf.getvalue(), encoding="utf-8")
                candidate.DOCS = docs
                candidate._load_public.cache_clear()
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    candidate._load_public()
        finally:
            candidate.DOCS = original_docs
            candidate._load_public.cache_clear()


if __name__ == "__main__":
    unittest.main()
