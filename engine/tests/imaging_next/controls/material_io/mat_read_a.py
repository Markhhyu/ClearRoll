"""Independent CPU readback check for an isolated, pre-populated fixture folder.

python -B mat_read_a.py FOLDER NEW_REPORT.json

Only manifest.json and the named .lut3d/.bin pairs are inputs. No catalog,
product code or bake generator is consulted. A matching exceptional case
has ok=true but usable=false. Words are binary32 bits except the raw input
in first_nonfinite, which keeps its original precision and sign.
"""

import json
import math
import re
import stat
import struct
import sys
from functools import lru_cache
from pathlib import Path

SIDE = 65
COUNT = SIDE**3 * 3
HEADER = struct.Struct("<7I")
U16, U32 = struct.Struct("<H"), struct.Struct("<I")
F16, F32 = struct.Struct("<e"), struct.Struct("<f")
NEG_ZERO, INF = 0x80000000, 0x7F800000
EXCEPTIONAL = {
    "overflow_span": ((-3e38, 3e38), (-0.5, 1.0), (0.25, 5.25)),
    "overflow_inverse": ((0.0, 2.0**-128), (-0.5, 1.0), (0.25, 5.25)),
}
DEVICE = re.compile(r"(?:con|aux|nul|prn|com[0-9]|lpt[0-9])", re.IGNORECASE)


def _hex(word):
    return None if word is None else f"0x{word:08x}"


def _word(value):
    """Round once to binary32. Some Python builds raise on finite overflow."""
    try:
        return U32.unpack(F32.pack(value))[0]
    except OverflowError:
        return INF if value > 0 else INF | NEG_ZERO


def _float(word):
    return F32.unpack(U32.pack(word))[0]


@lru_cache(maxsize=65536)
def _widen(half):
    return _word(F16.unpack(U16.pack(half))[0])


def _domain(lo, hi):
    low, high = _float(lo), _float(hi)
    if not (math.isfinite(low) and math.isfinite(high) and high > low):
        return "invalid", None, None
    # Materialize the intermediate binary32 subtraction before dividing.
    span = _word(high - low)
    if span == INF:
        return "overflow_span", span, 0
    if not 0 < span < INF:
        return "invalid", span, None
    inverse = _word(1.0 / _float(span))
    if inverse == INF:
        return "overflow_inverse", span, inverse
    return ("regular" if 0 < inverse < INF else "invalid"), span, inverse


def _axis(i, src, dst, case, errors):
    lo, hi = src[1 + i], src[4 + i]
    got_lo, got_inv = dst[1 + i], dst[4 + i]
    kind, span, inverse = _domain(lo, hi)
    wanted = case if i == 0 else "regular"
    issues = []
    if case in EXCEPTIONAL and (lo, hi) != tuple(map(_word, EXCEPTIONAL[case][i])):
        issues.append("fixture_endpoints")
    if kind != wanted:
        issues.append("domain_class")
    if got_lo != lo:
        issues.append("lo_bits")
    if inverse is None or got_inv != inverse:
        issues.append("inverse_bits")
    errors.extend(f"axis{i}.{issue}" for issue in issues)
    return {
        "axis": i,
        "kind": kind,
        "expected_kind": wanted,
        "lo": _hex(lo),
        "hi": _hex(hi),
        "span": _hex(span),
        "expected_inv": _hex(inverse),
        "observed_lo": _hex(got_lo),
        "observed_inv": _hex(got_inv),
        "usable": not issues and kind == "regular",
    }


def _counts():
    return {
        "positive_zero": 0,
        "negative_zero": 0,
        "nonfinite": 0,
        "first_nonfinite": None,
        "first": [],
        "last": [],
    }


def _tally(counts, i, word, raw, half=False):
    if word == 0:
        counts["positive_zero"] += 1
    elif word == NEG_ZERO:
        counts["negative_zero"] += 1
    elif (word & INF) == INF:
        counts["nonfinite"] += 1
        if counts["first_nonfinite"] is None:
            counts["first_nonfinite"] = {
                "index": i,
                "raw": f"0x{raw:04x}" if half else _hex(raw),
            }
    if i < 3:
        counts["first"].append(_hex(word))
    elif i >= COUNT - 3:
        counts["last"].append(_hex(word))


def _payload(src, dst, half, errors):
    # Keep float32 words raw, including the sign of zeros. Binary16 NaNs may
    # be quieted by struct's conversion. Any nonfinite payload fails outright.
    raw = (U16 if half else U32).iter_unpack(memoryview(src)[HEADER.size :])
    native = U32.iter_unpack(memoryview(dst)[HEADER.size :])
    expected, observed = _counts(), _counts()
    checked = mismatches = zero_sign_changes = 0
    first = last = None
    for i, ((source,), (got,)) in enumerate(zip(raw, native, strict=True)):
        want = _widen(source) if half else source
        _tally(expected, i, want, source, half)
        _tally(observed, i, got, got)
        checked += 1
        if want != got:
            mismatches += 1
            if want in (0, NEG_ZERO) and got in (0, NEG_ZERO):
                zero_sign_changes += 1
            if first is None:
                first = {"index": i, "expected": _hex(want), "observed": _hex(got)}
            last = i
    if checked != COUNT:
        errors.append("payload.count")
    if mismatches:
        errors.append("payload.bits")
    if expected["nonfinite"] or observed["nonfinite"]:
        errors.append("payload.nonfinite")
    return {
        "checked": checked,
        "mismatches": mismatches,
        "first_mismatch": first,
        "last_mismatch_index": last,
        "zero_sign_changes": zero_sign_changes,
        "expected": expected,
        "observed": observed,
    }


def _stat(path, directory=False):
    info = path.lstat()
    check = stat.S_ISDIR if directory else stat.S_ISREG
    if not check(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError("unexpected file type or reparse point")
    return info


def _blob(path, width, label, result):
    expected_size = HEADER.size + width * COUNT
    meta = result[label] = {"expected_bytes": expected_size}
    try:
        size = _stat(path).st_size
        words, remainder = divmod(max(0, size - HEADER.size), width)
        meta.update(bytes=size, payload_words=words, tail_bytes=remainder)
        if size != expected_size:
            result["errors"].append(label + ".length")
            return None
        with path.open("rb") as stream:
            data = stream.read(expected_size + 1)
        if len(data) != expected_size:
            result["errors"].append(label + ".read_length")
            return None
    except (OSError, ValueError):
        result["errors"].append(label + ".unreadable")
        return None
    meta["side"] = U32.unpack_from(data)[0]
    if meta["side"] != SIDE:
        result["errors"].append(label + ".side")
    return data


def _row(folder, row):
    ident, half = row["id"], row["dtype"] == "float16"
    result = dict(row, errors=[], axes=[], payload=None)
    result["effective_dtype"] = "float16" if half else "float32"
    src = _blob(folder / (ident + ".lut3d"), 2 if half else 4, "source", result)
    dst = _blob(folder / (ident + ".bin"), 4, "native", result)
    errors = result["errors"]
    if src is not None and dst is not None:
        a, b = HEADER.unpack_from(src), HEADER.unpack_from(dst)
        result["axes"] = [_axis(i, a, b, row["class"], errors) for i in range(3)]
        result["payload"] = _payload(src, dst, half, errors)
    result["ok"] = not errors
    result["usable"] = result["ok"] and row["class"] == "regular"
    return result


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def _manifest(folder):
    _stat(folder, directory=True)
    path = folder / "manifest.json"
    _stat(path)
    with path.open("rb") as stream:
        raw = stream.read(1048577)
    if len(raw) > 1048576:
        raise ValueError("oversized manifest")
    obj = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
    if not isinstance(obj, dict) or set(obj) != {"rows"}:
        raise ValueError("invalid manifest")
    rows = obj["rows"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("empty or malformed rows")
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"id", "dtype", "class"}:
            raise ValueError("invalid row")
        ident = row["id"]
        if (
            not isinstance(ident, str)
            or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", ident)
            or DEVICE.fullmatch(ident)
            or ident.lower() in seen
        ):
            raise ValueError("invalid or repeated id")
        seen.add(ident.lower())
        if row["dtype"] not in ("float16", "float32", "omitted"):
            raise ValueError("invalid dtype")
        if row["class"] not in ("regular", *EXCEPTIONAL):
            raise ValueError("invalid class")
    return rows


def main(args):
    if len(args) != 2:
        print("usage: mat_read_a.py FOLDER NEW_REPORT.json", file=sys.stderr)
        return 2
    folder, report = map(Path, args)
    if (
        report.suffix.lower() != ".json"
        or ":" in report.name
        or DEVICE.fullmatch(report.name.split(".")[0])
    ):
        print("invalid report name", file=sys.stderr)
        return 2
    try:
        specs = _manifest(folder)
    except (ValueError, OSError, RecursionError):
        result = {
            "ok": False,
            "checked": 0,
            "failed": 0,
            "rows": [],
            "error": "invalid_or_unreadable_manifest",
        }
    else:
        rows = [_row(folder, spec) for spec in specs]
        failed = sum(not row["ok"] for row in rows)
        result = {"ok": failed == 0, "checked": len(rows), "failed": failed, "rows": rows}
    text = json.dumps(result, allow_nan=False, indent=2)
    try:
        with report.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text + "\n")
    except OSError:
        print("could not create new report", file=sys.stderr)
        return 2
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
