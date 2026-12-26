"""Independent frozen binding check for B2 synthetic Minilab observations."""
from __future__ import annotations

import hashlib
import json
import math
import re
import struct
import sys
from array import array
from copy import deepcopy
from pathlib import Path

import verify_fixtures as _FIXTURES

STATUSES = ("match", "empty", "reject", "unbound")
SIDE = 65
TABLE_BYTES = 28 + SIDE ** 3 * 3 * 2
STOCK_RE = re.compile(r"^[A-Za-z0-9_-]{1,96}$")
PIN_RE = re.compile(r"^[0-9a-f]{16}$")
SPACES = ("sRGB", "ProPhoto RGB", "Display P3")
SLOTS = {
    "sRGB": "sRGB",
    "ProPhoto RGB": "ProPhoto RGB",
    "Display P3": "ProPhoto RGB",
}
CALIBRATION_SPACES = {"sRGB", "ProPhoto RGB"}
TABLE_FIRST = {
    "f0_p_srgb.lut3d": 1.0,
    "f0_p_prophoto.lut3d": 2.0,
    "f1_fa_p_shared.lut3d": 3.0,
}
REQUIRED_FIELDS = (
    "request", "output", "stage", "error", "side", "marker",
    "film_density", "film_density40", "paper_density", "base",
    "lookup", "declared",
)
# pair -> slot -> (source file, marker, calibration_space)
FROZEN_BINDINGS = {
    "F0|P": {
        "sRGB": ("f0_p_srgb.lut3d", 1.0, "sRGB"),
        "ProPhoto RGB": ("f0_p_prophoto.lut3d", 2.0, "ProPhoto RGB"),
    },
    "F1|P": {
        "sRGB": ("f1_fa_p_shared.lut3d", 3.0, "ProPhoto RGB"),
        "ProPhoto RGB": ("f1_fa_p_shared.lut3d", 3.0, "ProPhoto RGB"),
    },
    "FA|P": {
        "sRGB": ("f1_fa_p_shared.lut3d", 3.0, "ProPhoto RGB"),
        "ProPhoto RGB": ("f1_fa_p_shared.lut3d", 3.0, "ProPhoto RGB"),
    },
}
FROZEN_ALIAS_BASE = {"FA": "F0"}
FROZEN_ALIAS_STOCKS = {"FA", "F1"}
VERIFY_FIXTURES_LF_SHA256 = (
    "6749572ED62D074DD158D23066CB84BBC45B04A725C4B5E76DD7F5BA1FCABF04"
)


def _verify_fixtures_sha256():
    data = Path(_FIXTURES.__file__).read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest().upper()


if _verify_fixtures_sha256() != VERIFY_FIXTURES_LF_SHA256:
    raise RuntimeError("verify_fixtures.py LF SHA256 differs from the frozen baseline")


def _frozen_documents():
    docs = {
        "F0": _FIXTURES._profile_document("F0", seed=1, paper=False),
        "F1": _FIXTURES._profile_document("F1", seed=2, paper=False),
        "P": _FIXTURES._profile_document("P", seed=3, paper=True),
        "FA": _FIXTURES._alias_document(),
    }
    extra = deepcopy(docs["F0"])
    extra["info"]["stock"] = "X"
    docs["X"] = extra
    return docs


_FROZEN_DOCS = _frozen_documents()
_FROZEN_TABLES = {}
for _name, _first in TABLE_FIRST.items():
    _raw = _FIXTURES.table_bytes(_first)
    _FROZEN_TABLES[_name] = (_raw, _FIXTURES.fnv1a64(_raw))


def _finite(value):
    if type(value) is bool or type(value) not in (int, float):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _same_number(left, right):
    a = _finite(left)
    b = _finite(right)
    return a is not None and b is not None and a == b


def _json_equal(left, right):
    """Full JSON semantic equality without Python's bool/int equivalence."""
    if type(left) is bool or type(right) is bool:
        return type(left) is bool and type(right) is bool and left is right
    if type(left) in (int, float) or type(right) in (int, float):
        return _same_number(left, right)
    if left is None or right is None:
        return left is None and right is None
    if type(left) is str or type(right) is str:
        return type(left) is str and type(right) is str and left == right
    if type(left) is list or type(right) is list:
        return (type(left) is list and type(right) is list and
                len(left) == len(right) and
                all(_json_equal(a, b) for a, b in zip(left, right)))
    if type(left) is dict or type(right) is dict:
        return (type(left) is dict and type(right) is dict and
                set(left) == set(right) and
                all(_json_equal(left[key], right[key]) for key in left))
    return False


def _pin(value):
    return type(value) is str and PIN_RE.fullmatch(value) is not None


def _safe_table_name(value):
    return (type(value) is str and value not in ("", ".", "..") and
            not any(char in value for char in ("/", "\\", "\x00", ":")) and
            ".." not in value)


def _pair_error(value, label):
    if type(value) is not str:
        return f"{label} must be a string"
    parts = value.split("|")
    if len(parts) != 2 or any(STOCK_RE.fullmatch(part) is None for part in parts):
        return f"{label} {value!r} is not a valid film|paper pair"
    return None


def _pin_matches_profile(pin, data):
    if _FIXTURES.fnv1a64(data) == pin:
        return True
    lf = data.count(b"\n")
    crlf = data.count(b"\r\n")
    cr = data.count(b"\r")
    if cr != crlf or lf == 0 or (crlf and crlf != lf):
        return False
    alternate = (data.replace(b"\r\n", b"\n") if crlf
                 else data.replace(b"\n", b"\r\n"))
    return _FIXTURES.fnv1a64(alternate) == pin


class _StrictJsonError(ValueError):
    pass


def _pairs_hook(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise _StrictJsonError(f"duplicate key {key!r}")
        result[key] = value
    return result


def _constant_hook(text):
    raise _StrictJsonError(f"non-standard JSON constant {text!r}")


def _float_hook(text):
    value = float(text)
    if not math.isfinite(value):
        raise _StrictJsonError(f"non-finite JSON number {text!r}")
    return value


def _parse_json(raw, label):
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        return None, f"{label} has invalid UTF-8 at byte {exc.start}"
    try:
        value = json.loads(text, object_pairs_hook=_pairs_hook,
                           parse_constant=_constant_hook,
                           parse_float=_float_hook)
    except (_StrictJsonError, json.JSONDecodeError, RecursionError, ValueError) as exc:
        return None, f"{label} is invalid JSON: {exc}"
    if type(value) is not dict:
        return None, f"{label} root is not a JSON object"
    return value, None


def _read(path, label):
    try:
        if not path.is_file():
            return None, f"{label} is missing or not a regular file"
        return path.read_bytes(), None
    except OSError as exc:
        return None, f"{label} is unreadable: {exc}"


def _info_error(info, label, role, alias):
    if type(info) is not dict:
        return f"{label} has no info object"
    stock = info.get("stock")
    if type(stock) is not str or STOCK_RE.fullmatch(stock) is None:
        return f"{label} has invalid info.stock {stock!r}"
    ptype = info.get("type")
    if type(ptype) is not str or ptype not in ("negative", "positive"):
        return f"{label} has invalid info.type {ptype!r}"
    support, stage = info.get("support"), info.get("stage")
    want = ("film", "filming") if role == "film" else ("paper", "printing")
    if type(support) is not str or type(stage) is not str or (support, stage) != want:
        return f"{label} role mismatch: support={support!r} stage={stage!r} for {role}"
    if not alias:
        base_material = info.get("base_material")
        if type(base_material) is not str or not base_material:
            return f"{label} has invalid info.base_material {base_material!r}"
    for key in ("base_thickness_um", "log_sensitivity_density_over_min", "iso"):
        if key in info and _finite(info[key]) is None:
            return f"{label} has invalid info.{key} {info[key]!r}"
    return None


def _data_error(doc, label):
    data = doc.get("data")
    if type(data) is not dict:
        return f"{label} has no data object"

    def vector(value, length):
        return (type(value) is list and len(value) == length and
                all(_finite(item) is not None for item in value))

    def matrix(value, rows, cols):
        return (type(value) is list and len(value) == rows and
                all(type(row) is list and len(row) == cols and
                    all(_finite(item) is not None for item in row) for row in value))

    if not vector(data.get("wavelengths"), 81):
        return f"{label} data.wavelengths is not 81 finite numbers"
    if not matrix(data.get("log_sensitivity"), 81, 3):
        return f"{label} data.log_sensitivity is not 81x3 finite numbers"
    if not matrix(data.get("channel_density"), 81, 3):
        return f"{label} data.channel_density is not 81x3 finite numbers"
    if not vector(data.get("base_density"), 81):
        return f"{label} data.base_density is not 81 finite numbers"
    if "midscale_neutral_density" in data:
        if not vector(data.get("midscale_neutral_density"), 81):
            return f"{label} data.midscale_neutral_density is not 81 finite numbers"
    exposure = data.get("log_exposure")
    if type(exposure) is not list or len(exposure) < 2 or not all(
            _finite(item) is not None for item in exposure):
        return f"{label} data.log_exposure needs at least two finite numbers"
    count = len(exposure)
    if not matrix(data.get("density_curves"), count, 3):
        return f"{label} data.density_curves is not {count}x3 finite numbers"
    if "density_curves_layers" in data:
        layers = data.get("density_curves_layers")
        if type(layers) is not list or len(layers) != count:
            return f"{label} data.density_curves_layers has wrong length"
        for item in layers:
            if not matrix(item, 3, 3):
                return f"{label} data.density_curves_layers is not {count}x3x3"
    return None


def _load_profile(root, stock, role):
    raw, error = _read(root / "profiles" / f"{stock}.json", f"profile {stock}")
    if error is not None:
        return None, error
    doc, error = _parse_json(raw, f"profile {stock}")
    if error is not None:
        return None, error
    alias = "derived_from" in doc
    error = _info_error(doc.get("info"), f"profile {stock}", role, alias)
    if error is not None:
        return None, error
    result = {
        "stock": stock, "raw": raw, "doc": doc,
        "info_stock": doc["info"]["stock"],
        "derived_from": None, "base_raw": None, "base_doc": None,
    }
    if alias:
        base = doc["derived_from"]
        if type(base) is not str or STOCK_RE.fullmatch(base) is None:
            return None, f"profile {stock} has invalid derived_from {base!r}"
        if base == stock:
            return None, f"profile {stock} derives from itself"
        if "data" in doc:
            return None, f"alias profile {stock} carries its own data"
        base_raw, error = _read(root / "profiles" / f"{base}.json",
                                f"base profile {base}")
        if error is not None:
            return None, error
        base_doc, error = _parse_json(base_raw, f"base profile {base}")
        if error is not None:
            return None, error
        if "derived_from" in base_doc:
            return None, f"profile {stock} derives from alias {base}"
        error = _info_error(base_doc.get("info"), f"base profile {base}",
                            role, False)
        if error is not None:
            return None, error
        if base_doc["info"]["stock"] != base:
            return None, (f"base profile {base} identity mismatch: "
                          f"declares {base_doc['info']['stock']!r}")
        error = _data_error(base_doc, f"base profile {base}")
        if error is not None:
            return None, error
        data = base_doc["data"]
        result.update({"derived_from": base, "base_raw": base_raw,
                       "base_doc": base_doc})
    else:
        if result["info_stock"] != stock:
            return None, (f"profile {stock} identity mismatch: declares "
                          f"{result['info_stock']!r}")
        error = _data_error(doc, f"profile {stock}")
        if error is not None:
            return None, error
        data = doc["data"]
    base_density = data["base_density"]
    result["d0"] = float(base_density[0])
    result["d40"] = float(base_density[40])
    return result, None


def _load_index(root):
    raw, error = _read(root / "minilab" / "index.json", "catalog index")
    if error is not None:
        return None, error
    doc, error = _parse_json(raw, "catalog index")
    if error is not None:
        return None, error
    version = doc.get("version")
    if type(version) is not int or version != 1:
        return None, f"catalog index version {version!r} is not integer 1"
    pairs = doc.get("pairs")
    if type(pairs) is not dict:
        return None, "catalog index pairs is not an object"
    return pairs, None


def _entry_error(entry, film_prof, paper_prof, request, slot):
    if type(entry) is not dict:
        return f"catalog entry for {request} {slot} is not an object"
    required = ("file", "side", "dtype", "hash", "film_hash", "paper_hash",
                "look_retention", "calibration_space")
    missing = [key for key in required if key not in entry]
    if missing:
        return f"catalog entry for {request} {slot} missing {', '.join(missing)}"
    file_name = entry["file"]
    if not _safe_table_name(file_name):
        return f"catalog entry for {request} {slot} has invalid file {file_name!r}"
    if type(entry["side"]) is not int or entry["side"] != SIDE:
        return f"catalog entry for {request} {slot} side {entry['side']!r} is not integer {SIDE}"
    if type(entry["dtype"]) is not str or entry["dtype"] != "float16":
        return f"catalog entry for {request} {slot} dtype {entry['dtype']!r} is invalid"
    for key in ("hash", "film_hash", "paper_hash"):
        if not _pin(entry[key]):
            return f"catalog entry for {request} {slot} has invalid {key} pin {entry[key]!r}"
    look = _finite(entry["look_retention"])
    if look is None or look < 0.0 or look > 1.0:
        return f"catalog entry for {request} {slot} look_retention {entry['look_retention']!r} is outside 0..1"
    calibration = entry["calibration_space"]
    if type(calibration) is not str or calibration not in CALIBRATION_SPACES:
        return f"catalog entry for {request} {slot} calibration_space {calibration!r} is invalid"
    for key in ("film_base_hash", "paper_base_hash"):
        if key in entry and not _pin(entry[key]):
            return f"catalog entry for {request} {slot} has invalid {key} pin {entry[key]!r}"
    if not _pin_matches_profile(entry["film_hash"], film_prof["raw"]):
        return f"catalog film_hash pin does not match profile {film_prof['stock']} for {request} {slot}"
    if not _pin_matches_profile(entry["paper_hash"], paper_prof["raw"]):
        return f"catalog paper_hash pin does not match profile {paper_prof['stock']} for {request} {slot}"
    for role, profile, key in (("film", film_prof, "film_base_hash"),
                               ("paper", paper_prof, "paper_base_hash")):
        if profile["derived_from"] is not None:
            if key not in entry:
                return f"alias {role} profile {profile['stock']} lacks {key} for {request} {slot}"
            if not _pin_matches_profile(entry[key], profile["base_raw"]):
                return f"{key} does not match base profile {profile['derived_from']} for {profile['stock']}"
        elif key in entry:
            return f"{key} declared for non-alias {role} profile {profile['stock']}"
    return None


def _inspect_table(raw):
    if len(raw) != TABLE_BYTES:
        return None, f"size {len(raw)} != {TABLE_BYTES}"
    side, lo0, lo1, lo2, hi0, hi1, hi2 = struct.unpack_from("<i3f3f", raw, 0)
    if side != SIDE:
        return None, f"header side {side} is not {SIDE}"
    for channel, (lo, hi) in enumerate(zip((lo0, lo1, lo2), (hi0, hi1, hi2))):
        if not (math.isfinite(lo) and math.isfinite(hi) and hi > lo):
            return None, f"invalid header domain channel {channel}"
    first = struct.unpack_from("<e", raw, 28)[0]
    if not math.isfinite(first):
        return None, "nonfinite payload"
    values = array("H")
    values.frombytes(raw[28:])
    if sys.byteorder != "little":
        values.byteswap()
    for value in values:
        if (value & 0x7C00) == 0x7C00:
            return None, "nonfinite payload"
    return float(first), None


def _check_alias(film, profile, base):
    if profile["derived_from"] != base:
        return f"alias {film} base {profile['derived_from']!r} != frozen {base!r}"
    if profile["base_doc"] is None or not _json_equal(
            profile["base_doc"], _FROZEN_DOCS[base]):
        return f"alias {film} base {base} content differs from frozen seed"
    frozen = _FROZEN_DOCS[film]
    doc = profile["doc"]
    if set(doc) != set(frozen):
        return f"alias {film} fields differ from frozen seed"
    if not _json_equal(doc.get("metadata"), frozen.get("metadata")):
        return f"alias {film} metadata differs from frozen seed"
    info, frozen_info = doc.get("info"), frozen.get("info")
    if type(info) is not dict or set(info) != set(frozen_info):
        return f"alias {film} info fields differ from frozen seed"
    for key, expected in frozen_info.items():
        if key == "stock":
            if info[key] not in FROZEN_ALIAS_STOCKS:
                return f"alias {film} declared stock {info[key]!r} is not allowed"
        elif not _json_equal(info[key], expected):
            return f"alias {film} info.{key} differs from frozen seed"
    return None


def _check_selected(root, request, slot, row, film_prof, paper_prof, trusted):
    pairs, error = _load_index(root)
    if error is not None:
        return ("reject", error)
    if request not in pairs:
        return ("reject", f"catalog pair {request!r} is missing for selected observation")
    pair = pairs[request]
    if type(pair) is not dict or slot not in pair:
        return ("reject", f"catalog slot {slot!r} missing for pair {request!r}")
    entry = pair[slot]
    error = _entry_error(entry, film_prof, paper_prof, request, slot)
    if error is not None:
        return ("reject", error)
    file_name = entry["file"]
    raw, error = _read(root / "minilab" / file_name, f"table {file_name}")
    if error is not None:
        return ("reject", error)
    first, error = _inspect_table(raw)
    if error is not None:
        return ("reject", f"table {file_name} invalid: {error}")
    if trusted:
        spec = FROZEN_BINDINGS.get(request, {}).get(slot)
        if spec is None:
            return ("reject", f"pair {request!r} {slot!r} is not a frozen listed binding")
        expected_file, expected_marker, expected_cal = spec
        if file_name != expected_file:
            return ("reject", f"selected source file {file_name!r} != frozen {expected_file!r} for {request} {slot}")
        if entry["calibration_space"] != expected_cal:
            return ("reject", f"calibration_space {entry['calibration_space']!r} != frozen {expected_cal!r} for {request} {slot}")
        if not _same_number(entry["look_retention"], 1):
            return ("reject", f"look_retention {entry['look_retention']!r} != frozen 1 for {request} {slot}")
        expected_raw, expected_fnv = _FROZEN_TABLES[expected_file]
        if entry["hash"] != expected_fnv:
            return ("reject", f"table hash pin {entry['hash']!r} != frozen digest {expected_fnv} for {file_name}")
        if raw != expected_raw:
            return ("reject", f"table {file_name} full content differs from frozen seed table for {request} {slot}")
        film, paper = request.split("|")
        if paper not in _FROZEN_DOCS or paper_prof["derived_from"] is not None:
            return ("reject", f"paper profile {paper!r} is not a frozen direct profile")
        if not _json_equal(paper_prof["doc"], _FROZEN_DOCS[paper]):
            return ("reject", f"paper profile {paper} content differs from frozen seed")
        if film in FROZEN_ALIAS_BASE:
            error = _check_alias(film, film_prof, FROZEN_ALIAS_BASE[film])
            if error is not None:
                return ("reject", error)
        else:
            if film not in _FROZEN_DOCS or film_prof["derived_from"] is not None:
                return ("reject", f"film profile {film!r} is not a frozen direct profile")
            if not _json_equal(film_prof["doc"], _FROZEN_DOCS[film]):
                return ("reject", f"film profile {film} content differs from frozen seed")
        if not _same_number(row["marker"], first) or not _same_number(row["marker"], expected_marker):
            return ("reject", f"marker {row['marker']!r} != table first {first!r}/frozen {expected_marker!r} for {request} {slot}")
        return ("match", f"selected {request} {slot} binds frozen {expected_file} calibration {expected_cal} marker {expected_marker}")
    actual_fnv = _FIXTURES.fnv1a64(raw)
    if entry["hash"] != actual_fnv:
        return ("reject", f"table hash pin {entry['hash']!r} != actual digest {actual_fnv} for {file_name}")
    if not _same_number(row["marker"], first):
        return ("reject", f"marker {row['marker']!r} != table first value {first!r} for {request} {slot}")
    return ("unbound", f"selected {request} {slot} internally consistent with {file_name} marker {first} but lacks frozen evidence")


def _check_empty(root, request, film_prof, paper_prof, trusted):
    pairs, error = _load_index(root)
    if error is not None:
        return ("reject", error)
    if request in pairs:
        return ("reject", f"empty observation for catalog pair {request!r} that exists in index")
    if not trusted:
        return ("unbound", f"unlisted pair {request!r} internally consistent but lacks frozen evidence")
    if request in FROZEN_BINDINGS:
        return ("reject", f"empty observation for frozen listed pair {request!r}")
    film, paper = request.split("|")
    for stock, profile in ((film, film_prof), (paper, paper_prof)):
        if stock not in _FROZEN_DOCS or profile["derived_from"] is not None:
            return ("reject", f"unlisted pair {request!r} profile {stock} is not a frozen direct profile")
        if not _json_equal(profile["doc"], _FROZEN_DOCS[stock]):
            return ("reject", f"unlisted pair {request!r} profile {stock} content differs from frozen seed")
    return ("empty", f"unlisted pair {request!r} has no frozen catalog entry and profiles match frozen seed")


def _validate_row(row):
    if type(row) is not dict:
        return f"row must be a dict, got {type(row).__name__}"
    missing = [key for key in REQUIRED_FIELDS if key not in row]
    if missing:
        return "row missing required field(s): " + ", ".join(missing)
    for key in ("request", "lookup", "declared"):
        error = _pair_error(row[key], key)
        if error is not None:
            return error
    output = row["output"]
    if type(output) is not str or output not in SPACES:
        return f"invalid output space {output!r}"
    stage = row["stage"]
    if type(stage) is not str or stage not in ("init", "profile", "load", "selected", "empty"):
        return f"unknown stage {stage!r}"
    if type(row["error"]) is not str:
        return "error must be a string"
    if type(row["side"]) is not int:
        return f"side must be an int, got {type(row['side']).__name__}"
    marker = row["marker"]
    if marker is not None and _finite(marker) is None:
        return f"marker must be a finite number or null, got {type(marker).__name__}"
    for key in ("film_density", "film_density40", "paper_density"):
        if _finite(row[key]) is None:
            return f"{key} must be a finite number"
    base = row["base"]
    if type(base) is not str or (base and STOCK_RE.fullmatch(base) is None):
        return f"invalid base stock {base!r}"
    if stage == "selected":
        if row["error"] != "":
            return "selected stage has non-empty error"
        if row["side"] != SIDE:
            return f"selected stage requires side {SIDE}"
        if marker is None:
            return "selected stage requires a finite marker"
    elif stage == "empty":
        if row["error"] != "":
            return "empty stage has non-empty error"
        if row["side"] != 0:
            return "empty stage requires side 0"
        if marker is not None:
            return "empty stage requires null marker"
    elif marker is not None:
        return f"stage {stage} requires null marker"
    return None


def _check(root, row, trusted):
    if type(trusted) is not bool:
        return ("reject", f"trusted must be bool, got {type(trusted).__name__}")
    if not isinstance(root, Path):
        return ("reject", f"root must be pathlib.Path, got {type(root).__name__}")
    if not root.is_dir():
        return ("reject", f"root is not an existing directory: {root}")
    error = _validate_row(row)
    if error is not None:
        return ("reject", f"invalid native row: {error}")
    stage = row["stage"]
    if stage in ("init", "profile", "load"):
        return ("reject", f"native {stage} failure: {row['error'] or 'no error detail'}")
    request, lookup, declared = row["request"], row["lookup"], row["declared"]
    slot = SLOTS[row["output"]]
    req_film, req_paper = request.split("|")
    film_prof, error = _load_profile(root, req_film, "film")
    if error is not None:
        return ("reject", error)
    paper_prof, error = _load_profile(root, req_paper, "paper")
    if error is not None:
        return ("reject", error)
    eff_film = req_film if film_prof["derived_from"] is not None else film_prof["info_stock"]
    eff_paper = req_paper if paper_prof["derived_from"] is not None else paper_prof["info_stock"]
    if lookup != f"{eff_film}|{eff_paper}":
        return ("reject", f"lookup {lookup!r} != profile-derived lookup {eff_film}|{eff_paper}")
    if lookup != request:
        return ("reject", f"lookup {lookup!r} does not match request {request!r}")
    computed_declared = f"{film_prof['info_stock']}|{paper_prof['info_stock']}"
    if declared != computed_declared:
        return ("reject", f"declared {declared!r} != profile-derived declared {computed_declared!r}")
    expected_base = film_prof["derived_from"] or ""
    if row["base"] != expected_base:
        return ("reject", f"row base {row['base']!r} != profile derived_from {expected_base!r}")
    if not _same_number(row["film_density"], film_prof["d0"]):
        return ("reject", f"row film_density {row['film_density']!r} != profile value {film_prof['d0']!r}")
    if not _same_number(row["film_density40"], film_prof["d40"]):
        return ("reject", f"row film_density40 {row['film_density40']!r} != profile value {film_prof['d40']!r}")
    if not _same_number(row["paper_density"], paper_prof["d0"]):
        return ("reject", f"row paper_density {row['paper_density']!r} != profile value {paper_prof['d0']!r}")
    if stage == "selected":
        return _check_selected(root, request, slot, row, film_prof, paper_prof, trusted)
    return _check_empty(root, request, film_prof, paper_prof, trusted)


def check(root: Path, row: dict, *, trusted: bool = True) -> tuple[str, str]:
    """Classify one trusted native observation against a synthetic seed copy.

    Returns one of ``match``, ``empty``, ``reject`` or ``unbound`` together
    with a concrete non-empty reason.  ``root`` is only read and ``row`` is
    never modified.
    """
    try:
        return _check(root, row, trusted)
    except (OSError, UnicodeError) as exc:
        return ("reject", f"unreadable input: {type(exc).__name__}: {exc}")
