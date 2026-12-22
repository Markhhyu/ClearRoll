"""Self-tests for the synthetic B2 positive-control material fixture."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import math
import shutil
import struct
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
TESTS = HERE.parents[2]
TOOLS = HERE.parents[3] / "tools"
sys.path[:0] = [str(HERE), str(TESTS), str(TOOLS)]

import audit_material_catalog as audit
import minilab_catalog_check as catalog_check
import rebake_minilab_hashes as rebake
import verify_fixtures as fixtures


@contextlib.contextmanager
def temp_dir(prefix="b2-verify-fixtures-"):
    # Path.mkdir() avoids the 0o700 directory ACL that Python 3.14's
    # TemporaryDirectory applies on Windows; restricted sandboxes need a
    # writable directory for nested fixture files.
    base = Path(tempfile.gettempdir())
    path = base / f"{prefix}{uuid.uuid4().hex}"
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def snapshot(root: Path) -> dict:
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*")) if path.is_file()}


class VerifyFixturesTests(unittest.TestCase):
    def assert_finite_number(self, value):
        self.assertIsInstance(value, (int, float))
        self.assertNotIsInstance(value, bool)
        self.assertTrue(math.isfinite(value))

    def validate_profile_like_engine(self, doc, expected_stock):
        self.assertIsInstance(doc, dict)
        info = doc.get("info")
        self.assertIsInstance(info, dict)
        self.assertEqual(info.get("stock"), expected_stock)
        self.assertIn(info.get("type", "negative"), ("negative", "positive"))

        grain = info.get("grain_structure")
        if grain is not None:
            self.assertIsInstance(grain, dict)
            if "clump_sigma_um" in grain:
                clump = grain["clump_sigma_um"]
                self.assertEqual(len(clump), 3)
                for value in clump:
                    self.assert_finite_number(value)
                    self.assertGreater(value, 0.0)
                amplitude = grain.get("amplitude_scale", 1.0)
                self.assert_finite_number(amplitude)
                self.assertGreater(amplitude, 0.0)
            else:
                self.assertIsInstance(grain.get("status"), str)
                self.assertTrue(grain["status"])

        reciprocity = info.get("reciprocity")
        if reciprocity is not None:
            self.assertIsInstance(reciprocity, dict)
            points = reciprocity.get("points", [])
            self.assertGreaterEqual(len(points), 2)
            previous = None
            for point in points:
                self.assertEqual(len(point), 2)
                time_s, stops = point
                self.assert_finite_number(time_s)
                self.assert_finite_number(stops)
                self.assertGreater(time_s, 0.0)
                self.assertGreaterEqual(stops, 0.0)
                if previous is not None:
                    self.assertGreater(time_s, previous)
                previous = time_s

        data = doc.get("data")
        self.assertIsInstance(data, dict)
        self.assertEqual(data["wavelengths"], [380.0 + 5.0 * i for i in range(81)])
        for key in ("log_sensitivity", "channel_density"):
            matrix = data[key]
            self.assertEqual(len(matrix), 81)
            for row in matrix:
                self.assertEqual(len(row), 3)
                for value in row:
                    self.assert_finite_number(value)
        base_density = data["base_density"]
        self.assertEqual(len(base_density), 81)
        for value in base_density:
            self.assert_finite_number(value)
        midscale = data.get("midscale_neutral_density")
        if midscale is not None:
            self.assertEqual(len(midscale), 81)
            for value in midscale:
                self.assert_finite_number(value)
        log_exposure = data["log_exposure"]
        self.assertGreaterEqual(len(log_exposure), 2)
        for value in log_exposure:
            self.assert_finite_number(value)
        curves = data["density_curves"]
        self.assertEqual(len(curves), len(log_exposure))
        for row in curves:
            self.assertEqual(len(row), 3)
            for value in row:
                self.assert_finite_number(value)
        layers = data.get("density_curves_layers")
        if layers is not None:
            self.assertEqual(len(layers), len(log_exposure))
            for item in layers:
                self.assertEqual(len(item), 3)
                for row in item:
                    self.assertEqual(len(row), 3)
                    for value in row:
                        self.assert_finite_number(value)

    def validate_alias_like_engine(self, alias_doc, base_doc):
        self.assertIsInstance(alias_doc, dict)
        self.assertEqual(alias_doc.get("derived_from"), fixtures.FILM_A)
        self.assertNotIn("data", alias_doc)
        info = alias_doc.get("info")
        self.assertIsInstance(info, dict)
        self.assertEqual(info.get("stock"), fixtures.ALIAS)
        self.assertIn(info.get("type", base_doc["info"].get("type")),
                      ("negative", "positive"))
        result = dict(base_doc["info"])
        for key in ("name", "type", "support", "stage", "use", "antihalation",
                    "target_print", "channel_model", "densitometer",
                    "reference_illuminant", "viewing_illuminant"):
            value = info.get(key)
            if isinstance(value, str):
                result[key] = value
        if "log_sensitivity_density_over_min" in info:
            result["log_sensitivity_density_over_min"] = info["log_sensitivity_density_over_min"]
        result["stock"] = fixtures.ALIAS
        result["base_stock"] = fixtures.FILM_A
        self.assertEqual(result["stock"], fixtures.ALIAS)
        self.assertEqual(result["base_stock"], fixtures.FILM_A)
        self.assertIn(result["type"], ("negative", "positive"))
        self.assertEqual(result["support"], "film")

    def test_fnv_and_constants_match_old_tools(self):
        self.assertEqual(fixtures.SIDE, 65)
        self.assertEqual(fixtures.DTYPE, "float16")
        self.assertEqual(fixtures.TABLE_BYTES, 1647778)
        self.assertEqual(fixtures.TABLE_BYTES, 28 + 65 ** 3 * 3 * 2)
        sample = b'{\r\n"x":1\r\n}'
        self.assertEqual(fixtures.fnv1a64(sample), "e0dd1faa32498a58")
        self.assertEqual(audit.fnv1a64(sample), fixtures.fnv1a64(sample))
        self.assertEqual(fixtures.fnv1a64(bytes(28 + 65 ** 3 * 3 * 2)),
                         "048bda08ec17506d")

    def test_table_builder_rejects_invalid_first_values(self):
        for value in (float("nan"), float("inf"), 1.0001):
            with self.subTest(value=value), self.assertRaises(ValueError):
                fixtures.table_bytes(value)

    def test_make_catalog_requires_fresh_root(self):
        with temp_dir() as tmp:
            existing_dir = tmp / "existing"
            existing_dir.mkdir()
            with self.assertRaises(FileExistsError):
                fixtures.make_catalog(existing_dir)
            self.assertEqual(list(existing_dir.iterdir()), [])

            existing_file = tmp / "existing-file"
            existing_file.write_bytes(b"keep")
            with self.assertRaises(FileExistsError):
                fixtures.make_catalog(existing_file)
            self.assertEqual(existing_file.read_bytes(), b"keep")

    def test_make_catalog_layout_and_lf_profiles(self):
        with temp_dir() as tmp:
            root = tmp / "catalog"
            manifest = fixtures.make_catalog(root)
            expected_files = sorted([
                "profiles/F0.json",
                "profiles/F1.json",
                "profiles/P.json",
                "profiles/FA.json",
                f"minilab/{fixtures.TABLE_F0_SRGB}",
                f"minilab/{fixtures.TABLE_F0_PROPHOTO}",
                f"minilab/{fixtures.TABLE_SHARED}",
                "minilab/index.json",
            ])
            actual_files = sorted(path.relative_to(root).as_posix()
                                  for path in root.rglob("*") if path.is_file())
            self.assertEqual(actual_files, expected_files)
            for rel in expected_files:
                if rel.endswith(".json"):
                    raw = (root / rel).read_bytes()
                    self.assertNotIn(b"\r", raw)
                    self.assertTrue(raw.endswith(b"\n"))

            docs = {stock: json.loads((root / "profiles" / f"{stock}.json").read_bytes())
                    for stock in fixtures.STOCKS}
            for stock in (fixtures.FILM_A, fixtures.FILM_B, fixtures.PAPER):
                self.assertEqual(docs[stock]["info"]["stock"], stock)
            self.assertEqual(docs[fixtures.PAPER]["info"]["support"], "paper")
            self.assertEqual(docs[fixtures.PAPER]["info"]["stage"], "printing")
            for stock in (fixtures.FILM_A, fixtures.FILM_B):
                self.assertEqual(docs[stock]["info"]["support"], "film")
                self.assertEqual(docs[stock]["info"]["stage"], "filming")
            self.assertEqual(docs[fixtures.ALIAS]["derived_from"], fixtures.FILM_A)
            self.assertEqual(docs[fixtures.ALIAS]["info"]["stock"], fixtures.ALIAS)
            self.assertNotEqual(docs[fixtures.FILM_A]["data"]["base_density"],
                                docs[fixtures.FILM_B]["data"]["base_density"])
            self.assertNotEqual(docs[fixtures.FILM_A]["data"]["base_density"],
                                docs[fixtures.PAPER]["data"]["base_density"])

            self.assertEqual(manifest["root"], str(root))
            self.assertEqual(manifest["stocks"], list(fixtures.STOCKS))
            self.assertEqual(manifest["spaces"], list(fixtures.SPACES))
            self.assertEqual(len({item["fnv1a64"] for item in manifest["profiles"].values()}), 4)
            for stock, item in manifest["profiles"].items():
                raw = (root / item["file"]).read_bytes()
                self.assertEqual(item["fnv1a64"], audit.fnv1a64(raw))
                self.assertEqual(item["fnv1a64"], fixtures.fnv1a64(raw))
                self.assertEqual(item["sha256"], hashlib.sha256(raw).hexdigest())
                expected_base = fixtures.FILM_A if stock == fixtures.ALIAS else None
                self.assertEqual(item["derived_from"], expected_base)
            for name, item in manifest["tables"].items():
                raw = (root / item["file"]).read_bytes()
                self.assertEqual(item["first_value"], fixtures.TABLE_FIRST_VALUES[name])
                self.assertEqual(item["fnv1a64"], audit.fnv1a64(raw))
                self.assertEqual(item["fnv1a64"], fixtures.fnv1a64(raw))
                self.assertEqual(item["sha256"], hashlib.sha256(raw).hexdigest())
            index_raw = (root / manifest["index"]["file"]).read_bytes()
            self.assertEqual(manifest["index"]["fnv1a64"], audit.fnv1a64(index_raw))
            self.assertEqual(manifest["index"]["sha256"], hashlib.sha256(index_raw).hexdigest())
            self.assertEqual(manifest["pairs"], json.loads(index_raw)["pairs"])

    def test_profiles_pass_engine_shape_rules(self):
        with temp_dir() as tmp:
            root = tmp / "catalog"
            fixtures.make_catalog(root)
            docs = {stock: json.loads((root / "profiles" / f"{stock}.json").read_bytes())
                    for stock in fixtures.STOCKS}
            for stock in (fixtures.FILM_A, fixtures.FILM_B, fixtures.PAPER):
                self.validate_profile_like_engine(docs[stock], stock)
            self.validate_alias_like_engine(docs[fixtures.ALIAS], docs[fixtures.FILM_A])

    def test_tables_are_valid_distinct_float16(self):
        with temp_dir() as tmp:
            root = tmp / "catalog"
            manifest = fixtures.make_catalog(root)
            digests = []
            raw_tables = []
            for name, first in fixtures.TABLE_FIRST_VALUES.items():
                raw = (root / "minilab" / name).read_bytes()
                self.assertEqual(len(raw), fixtures.TABLE_BYTES)
                self.assertEqual(len(raw), 28 + 65 ** 3 * 3 * 2)
                header = audit.parse_table_header(raw)
                self.assertTrue(header["valid"], header)
                self.assertEqual(header["side"], 65)
                side, lo0, lo1, lo2, hi0, hi1, hi2 = struct.unpack_from("<i3f3f", raw, 0)
                self.assertEqual(side, 65)
                for lo, hi in zip((lo0, lo1, lo2), (hi0, hi1, hi2)):
                    self.assertTrue(math.isfinite(lo))
                    self.assertTrue(math.isfinite(hi))
                    self.assertGreater(hi, lo)
                value = struct.unpack_from("<e", raw, 28)[0]
                self.assertTrue(math.isfinite(value))
                self.assertEqual(value, first)
                # Every remaining float16 payload value is +0.0, which is finite.
                self.assertEqual(raw[30:], bytes(len(raw) - 30))
                self.assertEqual(audit.fnv1a64(raw), manifest["tables"][name]["fnv1a64"])
                digests.append(manifest["tables"][name]["fnv1a64"])
                raw_tables.append(raw)
            self.assertEqual(sorted(fixtures.TABLE_FIRST_VALUES.values()), [1.0, 2.0, 3.0])
            self.assertEqual(len(set(digests)), 3)
            self.assertEqual(len(set(raw_tables)), 3)

    def test_index_pairs_spaces_and_raw_pins(self):
        with temp_dir() as tmp:
            root = tmp / "catalog"
            fixtures.make_catalog(root)
            index = json.loads((root / "minilab" / "index.json").read_bytes())
            self.assertEqual(index["version"], 1)
            pairs = index["pairs"]
            self.assertEqual(set(pairs), set(fixtures.PAIR_KEYS))
            profile_bytes = {stock: (root / "profiles" / f"{stock}.json").read_bytes()
                             for stock in fixtures.STOCKS}
            table_raw = {name: (root / "minilab" / name).read_bytes()
                         for name in fixtures.TABLE_NAMES}
            common_keys = {"file", "side", "dtype", "hash", "film_hash",
                           "paper_hash", "look_retention", "calibration_space"}
            for pair_key in fixtures.PAIR_KEYS:
                film, paper = pair_key.split("|")
                spaces = pairs[pair_key]
                self.assertEqual(set(spaces), set(fixtures.SPACES))
                for space, entry in spaces.items():
                    expected_keys = set(common_keys)
                    if film == fixtures.ALIAS:
                        expected_keys.add("film_base_hash")
                    self.assertEqual(set(entry), expected_keys)
                    self.assertIn(entry["file"], fixtures.TABLE_FIRST_VALUES)
                    self.assertEqual(entry["side"], 65)
                    self.assertEqual(entry["dtype"], "float16")
                    self.assertEqual(entry["look_retention"], 1)
                    self.assertIsInstance(entry["calibration_space"], str)
                    self.assertTrue(entry["calibration_space"])
                    self.assertEqual(entry["hash"], audit.fnv1a64(table_raw[entry["file"]]))
                    self.assertEqual(entry["film_hash"], audit.fnv1a64(profile_bytes[film]))
                    self.assertEqual(entry["paper_hash"], audit.fnv1a64(profile_bytes[paper]))
                    self.assertEqual(
                        audit.classify_profile_bytes(profile_bytes[film], entry["film_hash"])["classification"],
                        "raw-match")
                    self.assertEqual(
                        audit.classify_profile_bytes(profile_bytes[paper], entry["paper_hash"])["classification"],
                        "raw-match")
                    if film == fixtures.ALIAS:
                        self.assertEqual(entry["film_base_hash"],
                                         audit.fnv1a64(profile_bytes[fixtures.FILM_A]))
                        self.assertEqual(
                            audit.classify_profile_bytes(profile_bytes[fixtures.FILM_A],
                                                         entry["film_base_hash"])["classification"],
                            "raw-match")
                        self.assertNotIn("paper_base_hash", entry)
                    else:
                        self.assertNotIn("film_base_hash", entry)
                        self.assertNotIn("paper_base_hash", entry)

            f0 = pairs[f"{fixtures.FILM_A}|{fixtures.PAPER}"]
            self.assertNotEqual(f0["sRGB"]["file"], f0["ProPhoto RGB"]["file"])
            self.assertEqual(f0["sRGB"]["file"], fixtures.TABLE_F0_SRGB)
            self.assertEqual(f0["ProPhoto RGB"]["file"], fixtures.TABLE_F0_PROPHOTO)
            f1 = pairs[f"{fixtures.FILM_B}|{fixtures.PAPER}"]
            self.assertEqual(f1["sRGB"]["file"], fixtures.TABLE_SHARED)
            self.assertEqual(f1["ProPhoto RGB"]["file"], fixtures.TABLE_SHARED)
            fa = pairs[f"{fixtures.ALIAS}|{fixtures.PAPER}"]
            self.assertEqual(fa["sRGB"]["file"], fixtures.TABLE_SHARED)
            self.assertEqual(fa["ProPhoto RGB"]["file"], fixtures.TABLE_SHARED)
            first_values = {name: struct.unpack_from("<e", raw, 28)[0]
                            for name, raw in table_raw.items()}
            self.assertEqual(first_values, {
                fixtures.TABLE_F0_SRGB: 1.0,
                fixtures.TABLE_F0_PROPHOTO: 2.0,
                fixtures.TABLE_SHARED: 3.0,
            })

    def test_old_tools_accept_positive_control(self):
        with temp_dir() as tmp:
            root = tmp / "catalog"
            fixtures.make_catalog(root)
            before = snapshot(root)
            problems, entries, tables = catalog_check.check(root)
            self.assertEqual(problems, [])
            self.assertEqual((entries, tables), (6, 3))

            report = audit.audit_catalog(root, "both")
            self.assertEqual(report["exit_code"], 0)
            for policy in ("strict", "newline"):
                self.assertTrue(report["policies"][policy]["passed"])
                self.assertEqual(report["policies"][policy]["problem_count"], 0)
                self.assertEqual(report["policies"][policy]["problems"], [])
            catalog = report["catalog"]
            self.assertEqual(catalog["pairs"], 3)
            self.assertEqual(catalog["entries"], 6)
            self.assertEqual(catalog["table_references"], 6)
            self.assertEqual(catalog["unique_tables"], 3)
            self.assertEqual(len(catalog["shared_tables"]), 1)
            self.assertEqual(catalog["shared_tables"][0]["file"], fixtures.TABLE_SHARED)
            self.assertEqual(len(catalog["shared_tables"][0]["references"]), 4)
            self.assertEqual(catalog["profile_references"], 14)
            self.assertEqual(catalog["direct_profile_references"], 12)
            self.assertEqual(catalog["base_profile_references"], 2)
            self.assertEqual(catalog["unique_profiles"], 4)
            self.assertEqual(catalog["profile_classifications"]["direct"]["raw-match"], 12)
            self.assertEqual(catalog["profile_classifications"]["base"]["raw-match"], 2)
            self.assertEqual(len(report["table_checks"]), 3)
            for check in report["table_checks"]:
                self.assertTrue(check["exists"])
                self.assertTrue(check["header"]["valid"])
                self.assertTrue(all(issues == [] for issues in check["outcomes"].values()))

            out, err = io.StringIO(), io.StringIO()
            argv = ["rebake_minilab_hashes.py", "--resources", str(root)]
            with patch.object(sys, "argv", argv), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = rebake.main()
            self.assertEqual(code, 0)
            self.assertEqual(out.getvalue().splitlines(), ["minilab hashes already current"])
            self.assertEqual(err.getvalue(), "")
            self.assertEqual(snapshot(root), before)


if __name__ == "__main__":
    unittest.main()
