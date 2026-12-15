"""Offline B4 replay. Output counts only. No media, host, GPU or device identifiers."""

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import re
import sys

import churn

R2_STOCKS = {"A": "kodak_vision3_50d", "B": "kodak_vision3_250d", "C": "kodak_portra_400",
             "D": "kodak_ektar_100", "E": "kodak_gold_200"}
R2_ROUTES = {"resident": "ABCDBA", "evicted": "ACDEBA"}
R2_SAMPLE_FIELDS = {"pair", "arm", "stock", "pixel_sha256", "setup_before", "setup_after", *churn.TIMINGS}
R2_MANIFEST = "9faa0704e34204563e5b399023164282848b9ae8203ff0e2539b5f523f282f3f"
R2_FIXTURE = "31fcef5e6b43accaab58aeaa2ccd7378e0bc2b2ee90a792e4592da83e106adb1"
# The three independent R2 runs agreed. Catch relabelled mixed-light reports too.
R2_PIXELS = {
    "A": "38b64cae2d6dce697c5d1a5aedd858584290bc649b42aa523b36d7b4ce34cd4f",
    "B": "6c51d6a3424ea75c1dfe5a1ec69c1746b7e42b25fa215ec9a4bc8b274c58dfba",
    "C": "faf66d198bf98efc979a5d8eab372b125f7df48066774194d4ce09d4e49d2379",
    "D": "204cd8e78745a44d772bc74b69b37a946439527676b9b5bb599b06ad7e77e1d5",
    "E": "3e7f319e0f8c26804fd8e777ca0205df35d2838680243688b31b45c20356e943",
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def unique_keys(items):
    result = dict(items)
    require(len(result) == len(items), "duplicate JSON key")
    return result


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys)


def approved_sessions(report, expected):
    require(set(report) == {"format", "approved", "manifest_sha256", "sessions"}
            and report["format"] == "reuse-v1" and report["approved"] is True,
            "expected approved reuse-v1 events")
    require(digest(expected) and report["manifest_sha256"] == expected, "wrong baseline")
    sessions = report["sessions"]
    require(isinstance(sessions, list) and sessions, "no sessions")
    ids = set()
    for session in sessions:
        require(set(session) == {"id", "count", "events"}, "invalid session")
        token, count, events = session["id"], session["count"], session["events"]
        require(isinstance(token, str) and re.fullmatch("[0-9a-f]{32}", token) and token not in ids,
                "invalid or duplicate session")
        ids.add(token)
        require(type(count) is int and count > 0 and isinstance(events, list) and len(events) == count,
                "missing or extra events")
        for i, event in enumerate(events, 1):
            require(set(event) == {"seq", "table", "coord"} and type(event["seq"]) is int
                    and event["seq"] == i, "sequence gap or duplicate")
            require(digest(event["table"]), "missing table key")
            coord = event["coord"]
            require(coord in (None, "off") or digest(coord), "invalid coordinate key")
        yield events


def r2_rows(report):
    device = report.get("device", {})
    require(device.get("available") is True and device.get("api") == "vulkan"
            and device.get("render_core") == "native-vulkan", "wrong host renderer")
    require(report["manifest_sha256"] == R2_MANIFEST and report["fixture_sha256"] == R2_FIXTURE,
            "wrong host baseline or chart")
    require(report["scope"] == "synthetic host B->A churn; setup counters combine CAM16 and tc_lut"
            and report["api"] == "1.2" and report["paper"] == "kodak_2383"
            and report["process_version"] == 2 and report.get("stocks") == R2_STOCKS
            and report["routes"] == R2_ROUTES and report["target"] == "B->A"
            and report["warmup_pair"] == -1, "wrong churn configuration")
    rows, pairs = report["samples"], report["pairs"]
    require(type(pairs) is int and 2 <= pairs <= 100 and isinstance(rows, list)
            and len(rows) == 10 * (pairs + 1), "wrong sample count")
    for row in rows:
        require(isinstance(row, dict) and set(row) == R2_SAMPLE_FIELDS, "unexpected churn sample fields")
        require(type(row["pair"]) is int and row.get("stock") in R2_PIXELS
                and row["pixel_sha256"] == R2_PIXELS[row["stock"]], "invalid pair, stock or pixels")
        require(all(type(row[k]) in (int, float) and math.isfinite(row[k]) and row[k] > 0
                    for k in churn.TIMINGS)
                and math.isclose(row["switch_ms"], row["set_params_ms"] + row["render_ms"], abs_tol=1e-6),
                "inconsistent timing")
    require(churn.summary(rows, pairs) == report["summary"], "churn summary mismatch")
    return rows


def check_setup(before, after, previous, hit, size):
    for snapshot in (before, after):
        require(set(snapshot) == {"hits", "misses", "setup_cam16", "setup_tc_luts"}
                and all(type(v) is int and v >= 0 for v in snapshot.values()), "invalid counters")
    # Initial open + first render already populated A and both CAM16 entries.
    # In this fixture, each switch + its repeat account for four combined lookups.
    require(before == previous and after["setup_cam16"] == 2 and after["setup_tc_luts"] == size
            and after["misses"] - before["misses"] == int(not hit)
            and after["hits"] - before["hits"] == 3 + int(hit), "inconsistent setup counters")


EMPTY = object()


def step(previous, current):
    """One active coordinate lookup. None is missing evidence, not an empty slot."""
    if previous is EMPTY:
        return current, "coord_miss"
    if previous is None or current is None:
        return current, "uncertain"
    return current, "coord_hit" if previous == current else "coord_miss"


def replay(events, initial=None):
    tables = []  # Oldest first, most recently used last.
    slot = EMPTY
    if initial is not None:
        table, slot = initial
        tables.append(table)
    for table, coord in events:
        counts = Counter()
        hit = table in tables
        if hit:
            tables.remove(table)
            counts["table_hit"] = 1
        else:
            counts["table_miss"] = 1
            if len(tables) == 4:
                tables.pop(0)
            if coord == "off":
                counts["off"] = 1
            else:
                slot, outcome = step(slot, coord)
                counts[outcome] = 1
                counts["unknown_key"] = int(coord is None)
        tables.append(table)
        yield hit, len(tables), counts


def summary(totals):
    hits = totals["table_hit"]
    misses = totals["table_miss"]
    queries = misses - totals["off"]
    low = totals["coord_hit"]
    high = low + totals["uncertain"]
    require(queries == high + totals["coord_miss"], "coordinate totals disagree")
    return {"table_queries": hits + misses, "table_hits": hits, "table_misses": misses,
            "table_hit_rate": hits / (hits + misses) if hits + misses else None,
            "compression_off_misses": totals["off"], "coordinate_queries": queries,
            "unknown_keys_on_lookup": totals["unknown_key"], "uncertain": totals["uncertain"],
            "potential_reuses": [low, high], "coordinate_misses": [queries - high, queries - low],
            "potential_rate_per_lookup": [low / queries, high / queries] if queries else None,
            "potential_rate_per_event": [low / (hits + misses), high / (hits + misses)] if hits + misses else None}


def analyze_events(report, expected):
    total = Counter()
    known, active = {}, {}
    for events in approved_sessions(report, expected):
        for event in events:
            table, coord = event["table"], event["coord"]
            require(active.setdefault(table, coord != "off") == (coord != "off"), "mixed compression state")
            if coord is not None:
                require(known.setdefault(table, coord) == coord, "conflicting coordinate identity")
        for _, _, counts in replay((e["table"], e["coord"]) for e in events):
            total.update(counts)
    return {"scope": "submitted_sequences_only", "sessions": len(report["sessions"]), **summary(total)}


def analyze_churn(reports):
    require(reports, "missing host reports")
    fingerprints = set()
    totals = {"all": Counter(), "measured": Counter(), "target": Counter()}
    for report in reports:
        rows = r2_rows(report)
        # The schedule and expected counters/pixels are fixed by length. Compare the
        # independent timings numerically (1 == 1.0), ignoring the derived switch_ms.
        fingerprint = tuple((r["set_params_ms"], r["render_ms"], r["repeat_ms"]) for r in rows)
        require(fingerprint not in fingerprints, "duplicate host evidence")
        fingerprints.add(fingerprint)
        previous = dict(hits=2, misses=3, setup_cam16=2, setup_tc_luts=1)
        stream = replay(((r["stock"], None) for r in rows), initial=("A", None))
        for row, (hit, size, counts) in zip(rows, stream, strict=True):
            check_setup(row["setup_before"], row["setup_after"], previous, hit, size)
            previous = row["setup_after"]
            totals["all"].update(counts)
            if row["pair"] >= 0:
                totals["measured"].update(counts)
                if row["stock"] == "A":
                    totals["target"].update(counts)
    windows = {k: summary(v) for k, v in totals.items()}
    # R2's separate geometry control proved equality only under these defaults.
    # Do not turn that assumption into observed per-request coordinate IDs.
    for window in windows.values():
        window["if_shared_default_d55"] = window["coordinate_queries"]
    return {"scope": "synthetic_churn", "runs": len(reports), **windows}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--churn", nargs="+", type=Path, metavar="R2_REPORT")
    group.add_argument("--events", type=Path, metavar="LOCAL_EVENTS")
    parser.add_argument("--expected-manifest", help="approved SHA-256 for --events")
    args = parser.parse_args(argv)
    try:
        if args.churn:
            require(args.expected_manifest is None, "churn uses fixed R2 manifest")
            result = analyze_churn([load(p) for p in args.churn])
        else:
            result = analyze_events(load(args.events), args.expected_manifest)
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError, RecursionError):
        # Errors from file and JSON libraries may include sensitive paths or values.
        print("Rejected: check input format, baseline, order, identities and counters.", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
