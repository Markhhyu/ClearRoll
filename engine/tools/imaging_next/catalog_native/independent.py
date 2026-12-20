#!/usr/bin/env python3
"""Independent oracle, positive cases, and counterexample verifier for CR-65F-SQL-80D7.

Derived strictly from desktop/src-tauri/src/catalog_db.rs (baseline b24fa43c).

Native fixture protocol:
  Invocation: <exe> fixture A  and  <exe> fixture B
  stdin JSON: {"entries":[...],"corrupt":[...],"queries":[...],"loads":[{"limit":int,"afterRow":int},...]}
  stdout (single-line JSON): {"queries":[{"ok":...}|{"error":"..."},...],"loads":[{"ok":...}|{"error":"..."},...]}

Usage:
  python independent.py --self-test
  python independent.py --bin <exe>
"""

from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import math
import subprocess
import sys
from typing import Any, Callable

VALID_FLAGS = ("none", "pick", "reject")
VALID_LABELS = ("none", "red", "yellow", "green", "blue", "purple")
DOC_METADATA_KEYS = (
    "version",
    "folders",
    "collections",
    "smartCollections",
    "lastView",
    "lastSelection",
    "updatedAt",
)
SOURCE_BASELINE = "desktop/src-tauri/src/catalog_db.rs@b24fa43c"
VARIANTS = ("A", "B")


# ---------------------------------------------------------------------------
# Strict JSON comparison (distinguishes bool vs int/float and int vs float)
# ---------------------------------------------------------------------------

def strict_json_equal(actual: Any, expected: Any, path: str = "$") -> str | None:
    """Return None if strictly equal as JSON values, else a concise mismatch description."""
    if type(actual) is not type(expected):
        return (
            f"{path}: type mismatch "
            f"(actual={type(actual).__name__}:{actual!r}, expected={type(expected).__name__}:{expected!r})"
        )
    if actual is None or isinstance(actual, (bool, str, int)):
        return None if actual == expected else f"{path}: value mismatch (actual={actual!r}, expected={expected!r})"
    if isinstance(actual, float):
        if math.isnan(actual) or math.isnan(expected) or actual != expected:
            return f"{path}: float mismatch (actual={actual!r}, expected={expected!r})"
        return None
    if isinstance(actual, list):
        if len(actual) != len(expected):
            return f"{path}: list length mismatch (actual={len(actual)}, expected={len(expected)})"
        for i, (a, e) in enumerate(zip(actual, expected)):
            if (diff := strict_json_equal(a, e, f"{path}[{i}]")) is not None:
                return diff
        return None
    if isinstance(actual, dict):
        a_keys, e_keys = set(actual.keys()), set(expected.keys())
        if a_keys != e_keys:
            return f"{path}: dict keys mismatch (missing={sorted(e_keys - a_keys)}, extra={sorted(a_keys - e_keys)})"
        for k in sorted(e_keys):
            if (diff := strict_json_equal(actual[k], expected[k], f"{path}.{k}")) is not None:
                return diff
        return None
    return f"{path}: unsupported JSON type {type(actual).__name__}"


def is_exact_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


# ---------------------------------------------------------------------------
# Independent Ground-Truth Oracle (pure Python, derived from catalog_db.rs)
# ---------------------------------------------------------------------------

def _rust_round_half_away(value: float) -> int:
    return int(math.floor(value + 0.5)) if value >= 0.0 else int(math.ceil(value - 0.5))


def _as_str(row: dict[str, Any], key: str) -> str:
    val = row.get(key)
    return val if isinstance(val, str) else ""


def _normalize_flag(value: Any) -> str | None:
    return value if isinstance(value, str) and value in VALID_FLAGS else None


def _normalize_label(value: Any) -> str | None:
    return value if isinstance(value, str) and value in VALID_LABELS else None


def _normalize_rating(row: dict[str, Any]) -> int:
    val = row.get("rating")
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return 0
    fval = float(val)
    if not math.isfinite(fval):
        return 0
    rounded = _rust_round_half_away(fval)
    return rounded if 0 <= rounded <= 5 else 0


def _folder_key(path: str) -> str:
    return path.replace("\\", "/").rstrip("/").lower()


def _catalog_folder_contains(query_folder: str, entry_folder: str) -> bool:
    folder, entry = _folder_key(query_folder), _folder_key(entry_folder)
    return entry == folder or (entry.startswith(folder) and entry[len(folder):].startswith("/"))


@dataclasses.dataclass
class StoredRow:
    rowid: int
    path: str
    folder: str
    name: str
    rating: int
    flag: str
    label: str
    captured_at: str
    edited: int
    lens: str | None
    iso: float | None
    film_stock: str | None
    raw_json: dict[str, Any]
    corrupted: bool = False


class CatalogOracle:
    """Pure-Python independent reference model of catalog_db.rs."""

    def __init__(self, entries: list[dict[str, Any]], corrupt_paths: list[str]) -> None:
        self.rows_by_path: dict[str, StoredRow] = {}
        self.agent_revision: int = 0
        next_rowid = 1

        for raw in entries:
            if not isinstance(raw, dict):
                continue
            path = _as_str(raw, "path")
            if not path:
                continue  # upsert_rows skips empty paths
            shooting = raw.get("shooting")
            lens = shooting.get("lens") if isinstance(shooting, dict) and isinstance(shooting.get("lens"), str) else None
            iso: float | None = None
            if isinstance(shooting, dict):
                raw_iso = shooting.get("iso")
                if not isinstance(raw_iso, bool) and isinstance(raw_iso, (int, float)):
                    f_iso = float(raw_iso)
                    if math.isfinite(f_iso) and f_iso > 0.0:
                        iso = f_iso
            raw_film = raw.get("filmStock")
            film_stock = raw_film if isinstance(raw_film, str) else None

            if path in self.rows_by_path:
                # ON CONFLICT(path) DO UPDATE preserves existing SQLite rowid
                rowid = self.rows_by_path[path].rowid
            else:
                rowid = next_rowid
                next_rowid += 1

            self.rows_by_path[path] = StoredRow(
                rowid=rowid,
                path=path,
                folder=_as_str(raw, "folder"),
                name=_as_str(raw, "name"),
                rating=_normalize_rating(raw),
                flag=_normalize_flag(raw.get("flag")) or "none",
                label=_normalize_label(raw.get("label")) or "none",
                captured_at=_as_str(raw, "capturedAt"),
                edited=1 if raw.get("edited") is True else 0,
                lens=lens,
                iso=iso,
                film_stock=film_stock,
                raw_json=copy.deepcopy(raw),
                corrupted=False,
            )

        for cpath in corrupt_paths:
            if cpath not in self.rows_by_path:
                raise ValueError(f"corrupt path does not exist in saved entries: {cpath!r}")
            row = self.rows_by_path[cpath]
            row.corrupted = True
            row.lens = row.iso = row.film_stock = None

    def valid_rows_by_path(self) -> list[StoredRow]:
        return sorted((r for r in self.rows_by_path.values() if not r.corrupted), key=lambda r: r.path)

    def valid_rows_by_rowid(self) -> list[StoredRow]:
        return sorted((r for r in self.rows_by_path.values() if not r.corrupted), key=lambda r: r.rowid)

    def eval_query(self, q: dict[str, Any]) -> dict[str, Any]:
        raw_limit = q.get("limit")
        limit = 200 if raw_limit is None else raw_limit
        if not is_exact_int(limit) or not (1 <= limit <= 1000):
            return {"error": "catalog query limit must be 1–1000"}

        rating_min = q.get("ratingMin")
        if rating_min is not None and (not is_exact_int(rating_min) or not (0 <= rating_min <= 5)):
            return {"error": "catalog rating must be 0–5"}

        iso = q.get("iso")
        if iso is not None:
            if isinstance(iso, bool) or not isinstance(iso, (int, float)) or not math.isfinite(float(iso)) or float(iso) <= 0.0:
                return {"error": "catalog ISO must be positive and finite"}

        flag_filter: str | None = None
        if q.get("flag") is not None:
            flag_filter = _normalize_flag(q["flag"])
            if flag_filter is None:
                return {"error": "invalid catalog flag filter"}

        label_filter: str | None = None
        if q.get("label") is not None:
            label_filter = _normalize_label(q["label"])
            if label_filter is None:
                return {"error": "invalid catalog label filter"}

        after_str = "" if q.get("after") is None else q["after"]
        folder, edited_only = q.get("folder"), q.get("editedOnly")
        lens, film_stock, collection_id = q.get("lens"), q.get("filmStock"), q.get("collectionId")

        matched: list[StoredRow] = []
        for row in self.valid_rows_by_path():
            if not (row.path > after_str):
                continue
            if folder is not None and not _catalog_folder_contains(folder, row.folder):
                continue
            if rating_min is not None and rating_min > 0 and row.rating < rating_min:
                continue
            if flag_filter is not None and row.flag != flag_filter:
                continue
            if label_filter is not None and row.label != label_filter:
                continue
            if edited_only is True and row.edited != 1:
                continue
            if isinstance(lens, str) and lens != "" and row.lens != lens:
                continue
            if iso is not None and (row.iso is None or row.iso != float(iso)):
                continue
            if isinstance(film_stock, str) and film_stock != "" and row.film_stock != film_stock:
                continue
            if collection_id is not None:
                continue  # fixture stdin populates no collections
            matched.append(row)

        page_rows = matched[:limit]
        next_cursor = page_rows[-1].path if len(matched) > limit else None
        return {"ok": {"entries": [copy.deepcopy(r.raw_json) for r in page_rows], "nextCursor": next_cursor}}

    def eval_load(self, req: dict[str, Any]) -> dict[str, Any]:
        limit, after_row = req.get("limit"), req.get("afterRow")
        if not is_exact_int(limit) or not is_exact_int(after_row) or not (1 <= limit <= 1000) or after_row < 0:
            return {"error": "catalog snapshot limit must be 1–1000 with a nonnegative cursor"}

        matched = [r for r in self.valid_rows_by_rowid() if r.rowid > after_row]
        page_rows = matched[:limit]
        next_row = page_rows[-1].rowid if len(matched) > limit else None
        entries_json = [copy.deepcopy(r.raw_json) for r in page_rows]
        if after_row == 0:
            page: dict[str, Any] = {
                "version": 1.0,
                "folders": [],
                "entries": entries_json,
                "collections": [],
                "smartCollections": [],
                "lastView": "library",
                "lastSelection": None,
                "updatedAt": 0,
                "agentRevision": self.agent_revision,
                "nextRow": next_row,
            }
        else:
            page = {"entries": entries_json, "nextRow": next_row, "agentRevision": self.agent_revision}
        return {"ok": page}


# ---------------------------------------------------------------------------
# Synthetic Scenario Construction (S01..S07)
# ---------------------------------------------------------------------------

@dataclasses.dataclass
class StitchSpec:
    kind: str  # "queries" or "loads"
    indices: list[int]
    expected_paths: list[str]
    label: str


@dataclasses.dataclass
class Scenario:
    name: str
    description: str
    entries: list[dict[str, Any]]
    corrupt: list[str]
    queries: list[dict[str, Any]]
    loads: list[dict[str, Any]]
    stitch_checks: list[StitchSpec] = dataclasses.field(default_factory=list)

    def stdin_payload(self) -> dict[str, Any]:
        return {"entries": self.entries, "corrupt": self.corrupt, "queries": self.queries, "loads": self.loads}

    def expected_output(self) -> dict[str, Any]:
        ora = CatalogOracle(self.entries, self.corrupt)
        return {
            "queries": [ora.eval_query(q) for q in self.queries],
            "loads": [ora.eval_load(l) for l in self.loads],
        }


def _make_entry(
    path: str,
    *,
    folder: str = "/synth/root",
    name: str | None = None,
    rating: Any = 0,
    flag: Any = "none",
    label: Any = "none",
    edited: Any = False,
    captured_at: Any = "2026:12:01 10:00:00",
    lens: Any = None,
    iso: Any = None,
    film_stock: Any = None,
    seq: int = 0,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "path": path,
        "name": path.replace("\\", "/").rsplit("/", 1)[-1] if name is None else name,
        "folder": folder,
        "size": 1000 + seq,
        "mtimeMs": 1700000000000 + seq,
        "importedAt": 1700000001000 + seq,
        "rating": rating,
        "flag": flag,
        "label": label,
        "keywords": [f"k{seq % 7}"],
        "edited": edited,
        "thumb": (seq % 2 == 0),
        "capturedAt": captured_at,
    }
    if lens is not None or iso is not None:
        shooting: dict[str, Any] = {"camera": "SynthCam-1", "fileFormat": "ARW"}
        if lens is not None:
            shooting["lens"] = lens
        if iso is not None:
            shooting["iso"] = iso
        row["shooting"] = shooting
    if film_stock is not None:
        row["filmStock"] = film_stock
    if extra:
        row.update(extra)
    return row


def _scenario_s01() -> Scenario:
    return Scenario(
        name="S01_empty_and_skipped_paths",
        description="Empty/missing/non-string paths skipped by save_into; empty DB queries and loads.",
        entries=[
            {"path": "", "folder": "/synth", "name": "empty.ARW", "flag": "pick"},
            {"folder": "/synth", "name": "missing_path.ARW", "flag": "pick"},
            {"path": 12345, "folder": "/synth", "name": "non_str_path.ARW", "flag": "pick"},
        ],
        corrupt=[],
        queries=[{}, {"flag": "none", "limit": 1}, {"flag": "pick", "limit": 500}, {"after": "", "limit": 1000}],
        loads=[{"limit": 1000, "afterRow": 0}, {"limit": 1, "afterRow": 0}, {"limit": 10, "afterRow": 5}],
    )


def _scenario_s02() -> Scenario:
    entries = [
        _make_entry("/synth/dup.ARW", flag="pick", rating=5, label="red", edited=True, seq=1, extra={"tag": "first_version"}),
        _make_entry("/synth/z_last_by_path.ARW", flag="pick", rating=2.5, label="green", edited=False, lens="FE 35mm F1.4 GM", iso=800, film_stock="kodak_gold_200", seq=2),
        {"path": "/synth/a_sparse.ARW", "folder": "", "name": ""},
        _make_entry("/synth/dup.ARW", flag="reject", rating=1, label="blue", edited=False, seq=3, extra={"tag": "second_version"}),
        _make_entry("/synth/dup_pick.ARW", flag="pick", rating=4, seq=4, extra={"rev": "old"}),
        _make_entry("/synth/norm_upper.ARW", flag="PICK", label="RED", rating=5.4, edited=1, lens="", iso=0, film_stock="", seq=5),
        _make_entry("/synth/norm_oob.ARW", flag="", label="orange", rating=5.5, edited="true", lens=50, iso=-200, film_stock=400, seq=6),
        _make_entry("/synth/norm_neg.ARW", flag=None, label=None, rating=-0.4, edited=True, lens="FE 35mm F1.4 GM", iso=800.0, film_stock="kodak_gold_200", seq=7),
        _make_entry("/synth/dup_pick.ARW", flag="pick", rating=5, label="purple", edited=True, lens="FE 85mm F1.8", iso=1600, seq=8, extra={"rev": "new"}),
        _make_entry("/synth/b_pick_extra.ARW", flag="pick", rating=3, label="yellow", edited=False, folder="D:\\NonSlashRoot", seq=9),
        {"path": "", "folder": "/synth", "name": "skip_me.ARW", "flag": "pick"},
    ]
    queries = [
        {"flag": "pick", "limit": 2},
        {"flag": "pick", "limit": 2, "after": "/synth/dup_pick.ARW"},
        {"flag": "reject", "limit": 10},
        {"flag": "none", "limit": 10},
        {"ratingMin": 0, "limit": 20},
        {"ratingMin": 1, "limit": 20},
        {"ratingMin": 3, "limit": 20},
        {"ratingMin": 5, "limit": 20},
        {"label": "none", "limit": 20},
        {"label": "blue", "limit": 20},
        {"label": "red", "limit": 20},
        {"editedOnly": True, "limit": 20},
        {"editedOnly": False, "limit": 20},
        {"lens": "", "limit": 20},
        {"lens": "FE 35mm F1.4 GM", "iso": 800, "limit": 20},
        {"filmStock": "", "limit": 20},
        {"filmStock": "kodak_gold_200", "limit": 20},
        {"folder": "", "limit": 20},
        {"collectionId": "nonexistent", "limit": 20},
    ]
    loads = [
        {"limit": 3, "afterRow": 0},
        {"limit": 3, "afterRow": 3},
        {"limit": 3, "afterRow": 6},
        {"limit": 100, "afterRow": 0},
    ]
    return Scenario(
        name="S02_normalization_empty_fields_and_dup_paths",
        description="Duplicate paths (rowid preserved on upsert), duplicate flags, empty/invalid fields, Rust rounding, virtual columns.",
        entries=entries,
        corrupt=[],
        queries=queries,
        loads=loads,
    )


def _scenario_s03() -> Scenario:
    specs = [
        ("01_pick_corrupt.ARW", "pick", True),
        ("02_pick_ok.ARW", "pick", False),
        ("03_pick_corrupt_mid.ARW", "pick", True),
        ("04_pick_ok.ARW", "pick", False),
        ("05_pick_ok.ARW", "pick", False),
        ("06_pick_corrupt_tail.ARW", "pick", True),
        ("07_rej_ok.ARW", "reject", False),
        ("08_rej_ok.ARW", "reject", False),
        ("09_rej_corrupt_mid.ARW", "reject", True),
        ("10_rej_ok.ARW", "reject", False),
        ("11_none_corrupt_only.ARW", "none", True),
        ("12_pick_corrupt_last_rowid.ARW", "pick", True),
    ]
    entries = [_make_entry(f"/synth/c/{name}", flag=flag, seq=i + 1) for i, (name, flag, _) in enumerate(specs)]
    corrupt = [f"/synth/c/{name}" for name, _, is_bad in specs if is_bad]
    queries = [
        {"flag": "pick", "limit": 3},
        {"flag": "pick", "limit": 2},
        {"flag": "pick", "limit": 2, "after": "/synth/c/04_pick_ok.ARW"},
        {"flag": "pick", "limit": 5, "after": "/synth/c/03_pick_corrupt_mid.ARW"},
        {"flag": "reject", "limit": 2},
        {"flag": "reject", "limit": 2, "after": "/synth/c/08_rej_ok.ARW"},
        {"flag": "none", "limit": 10},
        {"limit": 6},
    ]
    loads = [
        {"limit": 6, "afterRow": 0},
        {"limit": 2, "afterRow": 0},
        {"limit": 2, "afterRow": 4},
        {"limit": 2, "afterRow": 7},
        {"limit": 3, "afterRow": 3},
        {"limit": 5, "afterRow": 10},
    ]
    return Scenario(
        name="S03_corrupt_json_and_index_filter_interaction",
        description="Corrupted JSON at head/mid/tail/limit+1 boundaries for both flag-indexed queries and rowid snapshots.",
        entries=entries,
        corrupt=corrupt,
        queries=queries,
        loads=loads,
    )


def _scenario_s04() -> Scenario:
    entries = [
        _make_entry("/Älbum/a.ARW", folder="/Älbum", rating=3, flag="pick", label="red", edited=True, seq=1),
        _make_entry("/Älbum/B.ARW", folder="/Älbum", rating=5, flag="pick", label="red", edited=True, seq=2),
        _make_entry("/Älbum/day/c.ARW", folder="/Älbum/day", rating=4, flag="pick", label="blue", edited=False, seq=3),
        _make_entry("/ÄlbumExtra/d.ARW", folder="/ÄlbumExtra", rating=5, flag="pick", label="red", edited=True, seq=4),
        _make_entry("/älbum/e.ARW", folder="/älbum", rating=5, flag="reject", label="red", edited=True, seq=5),
        _make_entry("D:\\Trips\\Island\\01.ARW", folder="D:\\Trips\\Island", flag="pick", rating=4, seq=6),
        _make_entry("D:\\Trips\\Island\\Day 1\\02.ARW", folder="d:/trips/Island/Day 1", flag="pick", rating=4, seq=7),
        _make_entry("D:\\Trips\\Island\\Day 2\\03.ARW", folder="D:\\Trips\\Island\\Day 2", flag="none", rating=2, seq=8),
        _make_entry("D:\\Trips\\Island Annex\\04.ARW", folder="D:\\Trips\\Island Annex", flag="pick", rating=5, seq=9),
        _make_entry(
            "/synth/sqli/' OR '1'='1; --.ARW",
            folder="/synth/sqli/'_%_",
            flag="pick",
            rating=5,
            label="purple",
            edited=True,
            lens="Lens '50mm' % _",
            iso=400,
            film_stock="stock'; DROP TABLE entries;--",
            seq=10,
        ),
        _make_entry("/Synth/a_lower.ARW", folder="/Synth", flag="pick", rating=1, seq=11),
        _make_entry("/Synth/B_upper.ARW", folder="/Synth", flag="pick", rating=1, seq=12),
    ]
    queries = [
        {"folder": "/älbum", "ratingMin": 3, "flag": "pick", "limit": 2},
        {"folder": "/Älbum/", "ratingMin": 3, "flag": "pick", "limit": 2, "after": "/Älbum/a.ARW"},
        {"folder": "d:\\TRIPS\\ISLAND\\", "limit": 10},
        {"folder": "d:\\TRIPS\\ISLAND\\", "flag": "pick", "limit": 10},
        {"folder": "/synth/sqli/'_%_", "lens": "Lens '50mm' % _", "filmStock": "stock'; DROP TABLE entries;--", "limit": 10},
        {"after": "' OR '1'='1", "limit": 20},
        {"folder": "/Synth", "flag": "pick", "limit": 10},
        {"flag": "pick", "after": "/Synth/B_upper.ARW", "limit": 2},
        {"after": "\uffff", "limit": 10},
        {"flag": "pick", "after": "D:\\Trips\\Island\\Day 1\\02.ARW", "limit": 10},
    ]
    return Scenario(
        name="S04_filters_unicode_windows_paths_and_cursors",
        description="UTF-8 binary path order, Unicode/Windows folder subtree matching, SQL metacharacter literals, edge cursors.",
        entries=entries,
        corrupt=[],
        queries=queries,
        loads=[{"limit": 12, "afterRow": 0}, {"limit": 10, "afterRow": 999999}],
    )


def _scenario_s05() -> Scenario:
    entries = [_make_entry(f"/synth/inv/{i:02d}.ARW", flag=VALID_FLAGS[i % 3], rating=i % 6, seq=i) for i in range(5)]
    queries = [
        {"limit": 0}, {"limit": 1001}, {"ratingMin": 6}, {"ratingMin": 999},
        {"flag": ""}, {"flag": "PICK"}, {"flag": "all"}, {"flag": "bogus"},
        {"label": ""}, {"label": "RED"}, {"label": "orange"},
        {"iso": 0}, {"iso": -100},
        {"folder": "/synth/root", "flag": "pick", "limit": 5},
    ]
    loads = [
        {"limit": 0, "afterRow": 0}, {"limit": 1001, "afterRow": 0},
        {"limit": 10, "afterRow": -1}, {"limit": 1000, "afterRow": -999}, {"limit": 0, "afterRow": -1},
        {"limit": 2, "afterRow": 0}, {"limit": 2, "afterRow": 2},
    ]
    return Scenario(
        name="S05_invalid_filters_and_cursors",
        description="All invalid query filters/limits and illegal snapshot limits/negative cursors, plus post-error recovery.",
        entries=entries,
        corrupt=[],
        queries=queries,
        loads=loads,
    )


def _scenario_s06() -> Scenario:
    raw_specs: list[tuple[str, str, int, str, bool, str, int, str | None]] = []
    groups = [
        ("p", 1052, "pick", 3, ("FE 35mm F1.4 GM", "FE 85mm F1.8", 4), (800, 100, 5), ("kodak_portra_400", 6)),
        ("r", 501, "reject", 2, ("FE 50mm F1.2 GM", "FE 85mm F1.8", 2), (400, 200, 3), ("ilford_hp5", 5)),
        ("n", 952, "none", 4, ("FE 35mm F1.4 GM", "FE 24mm F1.4 GM", 7), (800, 1600, 4), ("kodak_gold_200", 8)),
    ]
    for prefix, count, flag, ed_mod, (l_a, l_b, l_mod), (i_a, i_b, i_mod), (stock, s_mod) in groups:
        for i in range(count):
            raw_specs.append((
                f"/synth/big/{prefix}/{i:04d}.ARW", flag, i % 6, VALID_LABELS[i % 6], i % ed_mod == 0,
                l_a if i % l_mod == 0 else l_b, i_a if i % i_mod == 0 else i_b, stock if i % s_mod == 0 else None,
            ))

    head, tail = raw_specs[:-1], raw_specs[-1]
    n_head, stride = len(head), 797  # gcd(797, 2504) == 1
    ordered_specs = [head[(k * stride) % n_head] for k in range(n_head)] + [tail]
    entries = [
        _make_entry(
            path, folder=path.rsplit("/", 1)[0], flag=flag, rating=rating, label=label,
            edited=edited, lens=lens, iso=iso, film_stock=stock, seq=idx + 1,
        )
        for idx, (path, flag, rating, label, edited, lens, iso, stock) in enumerate(ordered_specs)
    ]
    corrupt = [
        "/synth/big/p/0250.ARW",
        "/synth/big/p/1001.ARW",
        "/synth/big/r/0500.ARW",
        "/synth/big/n/0400.ARW",
        "/synth/big/n/0951.ARW",
    ]
    ora = CatalogOracle(entries, corrupt)
    valid_picks = [r.path for r in ora.valid_rows_by_path() if r.flag == "pick"]
    valid_rejects = [r.path for r in ora.valid_rows_by_path() if r.flag == "reject"]
    valid_by_rowid = ora.valid_rows_by_rowid()
    assert len(valid_picks) == 1050 and len(valid_rejects) == 500 and len(valid_by_rowid) == 2500

    p1_cursor, p2_cursor = valid_picks[499], valid_picks[999]
    l1_next_row, l2_next_row = valid_by_rowid[999].rowid, valid_by_rowid[1999].rowid
    queries = [
        {"flag": "pick", "limit": 500},
        {"flag": "pick", "limit": 500, "after": p1_cursor},
        {"flag": "pick", "limit": 500, "after": p2_cursor},
        {"flag": "pick", "limit": 1000},
        {"flag": "pick", "limit": 1000, "after": p2_cursor},
        {"flag": "reject", "limit": 500},
        {"flag": "none"},
        {"lens": "FE 35mm F1.4 GM", "iso": 800, "limit": 500},
        {"filmStock": "kodak_portra_400", "limit": 500},
        {"limit": 500, "after": "/synth/big/p/0500.ARW"},
    ]
    loads = [
        {"limit": 1000, "afterRow": 0},
        {"limit": 1000, "afterRow": l1_next_row},
        {"limit": 1000, "afterRow": l2_next_row},
        {"limit": 500, "afterRow": l2_next_row},
    ]
    stitch_checks = [
        StitchSpec("queries", [0, 1, 2], valid_picks, "flag=pick 500-page full traversal (1050 rows)"),
        StitchSpec("queries", [3, 4], valid_picks, "flag=pick 1000-page full traversal (1050 rows)"),
        StitchSpec("loads", [0, 1, 2], [r.path for r in valid_by_rowid], "snapshot 1000-page full traversal (2500 rows in rowid order)"),
    ]
    return Scenario(
        name="S06_page_500_1000_deep_and_full_traversal",
        description="2505 rows (5 corrupt, 2500 valid): 500 first/deep/tail traversal, 1000 snapshot traversal, non-target queries, exact 500 boundary.",
        entries=entries,
        corrupt=corrupt,
        queries=queries,
        loads=loads,
        stitch_checks=stitch_checks,
    )


def _scenario_s07() -> Scenario:
    entries = [_make_entry(f"/synth/exact1k/{i:04d}.ARW", flag="pick", rating=(i % 5) + 1, seq=i + 1) for i in range(1001)]
    corrupt = ["/synth/exact1k/1000.ARW"]
    valid_paths = [r.path for r in CatalogOracle(entries, corrupt).valid_rows_by_path()]
    assert len(valid_paths) == 1000
    return Scenario(
        name="S07_exact_1000_boundary",
        description="Exact 1000 valid rows + 1 trailing corrupt row: verifies nextCursor=None and nextRow=None at 500/1000 limits.",
        entries=entries,
        corrupt=corrupt,
        queries=[
            {"flag": "pick", "limit": 1000},
            {"flag": "pick", "limit": 500},
            {"flag": "pick", "limit": 500, "after": valid_paths[499]},
        ],
        loads=[
            {"limit": 1000, "afterRow": 0},
            {"limit": 500, "afterRow": 0},
            {"limit": 500, "afterRow": 500},
        ],
        stitch_checks=[
            StitchSpec("queries", [1, 2], valid_paths, "exact-1000 500+500 query traversal"),
            StitchSpec("loads", [1, 2], valid_paths, "exact-1000 500+500 snapshot traversal"),
        ],
    )


def build_scenarios() -> list[Scenario]:
    return [_scenario_s01(), _scenario_s02(), _scenario_s03(), _scenario_s04(), _scenario_s05(), _scenario_s06(), _scenario_s07()]


# ---------------------------------------------------------------------------
# Strict Response Verifier
# ---------------------------------------------------------------------------

def parse_single_line_stdout(raw_stdout: str) -> tuple[dict[str, Any] | None, list[str]]:
    stripped = raw_stdout.rstrip("\r\n")
    if not stripped:
        return None, ["stdout is empty"]
    if "\n" in stripped or "\r" in stripped:
        return None, ["stdout violates single-line JSON contract (contains internal newline)"]
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError as exc:
        return None, [f"stdout is not valid JSON: {exc}"]
    if not isinstance(parsed, dict):
        return None, [f"stdout root must be JSON object, got {type(parsed).__name__}"]
    return parsed, []


def _check_result_union(item: Any, ctx: str) -> tuple[str | None, Any, str | None]:
    if not isinstance(item, dict):
        return None, None, f"{ctx}: result item must be object, got {type(item).__name__}"
    keys = set(item.keys())
    if keys == {"ok"}:
        return "ok", item["ok"], None
    if keys == {"error"}:
        err_val = item["error"]
        if not isinstance(err_val, str) or not err_val.strip():
            return None, None, f"{ctx}: error value must be non-empty string, got {err_val!r}"
        return "error", err_val, None
    return None, None, f"{ctx}: result item must have exactly 'ok' or 'error', got keys {sorted(keys)}"


def verify_case_output(scenario: Scenario, actual: dict[str, Any], *, expected: dict[str, Any] | None = None) -> list[str]:
    errors: list[str] = []
    expected = scenario.expected_output() if expected is None else expected
    if not isinstance(actual, dict):
        return [f"{scenario.name}: root output must be dict"]
    for section, reqs in (("queries", scenario.queries), ("loads", scenario.loads)):
        if section not in actual or not isinstance(actual[section], list):
            return [f"{scenario.name}: missing or non-list '{section}'"]
        if len(actual[section]) != len(reqs):
            return [f"{scenario.name}: {section} count mismatch (actual={len(actual[section])}, expected={len(reqs)})"]

    corrupt_set = set(scenario.corrupt)

    for idx, (q_req, a_item, e_item) in enumerate(zip(scenario.queries, actual["queries"], expected["queries"])):
        ctx = f"{scenario.name}.queries[{idx}]"
        kind, payload, uerr = _check_result_union(a_item, ctx)
        if uerr is not None:
            errors.append(uerr)
            continue
        if "error" in e_item:
            if kind != "error":
                errors.append(f"{ctx}: expected error ({e_item['error']!r}), got ok")
            continue
        if kind != "ok":
            errors.append(f"{ctx}: expected ok, got error {payload!r}")
            continue
        if not isinstance(payload, dict) or set(payload.keys()) != {"entries", "nextCursor"}:
            errors.append(f"{ctx}: CatalogPage object/keys mismatch (got {sorted(payload.keys()) if isinstance(payload, dict) else type(payload).__name__})")
            continue

        a_entries, a_cursor = payload["entries"], payload["nextCursor"]
        e_entries, e_cursor = e_item["ok"]["entries"], e_item["ok"]["nextCursor"]
        if not isinstance(a_entries, list):
            errors.append(f"{ctx}: entries must be list")
            continue
        if a_cursor is not None and not isinstance(a_cursor, str):
            errors.append(f"{ctx}: nextCursor must be str or null, got {a_cursor!r}")
            continue

        prev_path: str | None = None
        after_bound = q_req.get("after") or ""
        for r_i, row in enumerate(a_entries):
            if not isinstance(row, dict) or not isinstance(row.get("path"), str) or not row["path"]:
                errors.append(f"{ctx}.entries[{r_i}]: missing valid path")
                break
            r_path = row["path"]
            if r_path in corrupt_set:
                errors.append(f"{ctx}.entries[{r_i}]: leaked corrupted row {r_path!r}")
                break
            if not (r_path > after_bound):
                errors.append(f"{ctx}.entries[{r_i}]: path {r_path!r} not > after {after_bound!r}")
                break
            if prev_path is not None:
                if r_path == prev_path:
                    errors.append(f"{ctx}.entries[{r_i}]: duplicate row path {r_path!r}")
                    break
                if not (r_path > prev_path):
                    errors.append(f"{ctx}.entries[{r_i}]: path order violation ({prev_path!r} before {r_path!r})")
                    break
            prev_path = r_path

        if (diff := strict_json_equal(a_entries, e_entries, f"{ctx}.entries")) is not None:
            errors.append(diff)
        if a_cursor != e_cursor:
            errors.append(f"{ctx}.nextCursor: mismatch (actual={a_cursor!r}, expected={e_cursor!r})")

    for idx, (l_req, a_item, e_item) in enumerate(zip(scenario.loads, actual["loads"], expected["loads"])):
        ctx = f"{scenario.name}.loads[{idx}]"
        kind, payload, uerr = _check_result_union(a_item, ctx)
        if uerr is not None:
            errors.append(uerr)
            continue
        if "error" in e_item:
            if kind != "error":
                errors.append(f"{ctx}: expected error ({e_item['error']!r}), got ok")
            continue
        if kind != "ok":
            errors.append(f"{ctx}: expected ok, got error {payload!r}")
            continue
        if not isinstance(payload, dict):
            errors.append(f"{ctx}: snapshot page must be object, got {type(payload).__name__}")
            continue

        missing_req = [k for k in ("entries", "nextRow", "agentRevision") if k not in payload]
        if missing_req:
            for k in missing_req:
                errors.append(f"{ctx}: missing required field '{k}'")
            continue

        if l_req["afterRow"] == 0:
            missing_meta = [k for k in DOC_METADATA_KEYS if k not in payload]
            if missing_meta:
                errors.append(f"{ctx}: afterRow=0 snapshot missing document metadata {missing_meta}")
        else:
            leaked_meta = [k for k in DOC_METADATA_KEYS if k in payload]
            if leaked_meta:
                errors.append(f"{ctx}: afterRow>0 snapshot must not repeat document metadata {leaked_meta}")

        a_entries, a_next_row, a_rev = payload["entries"], payload["nextRow"], payload["agentRevision"]
        e_page = e_item["ok"]
        if not isinstance(a_entries, list):
            errors.append(f"{ctx}: entries must be list")
            continue
        if a_next_row is not None and not is_exact_int(a_next_row):
            errors.append(f"{ctx}: nextRow must be int or null, got {a_next_row!r}")
        if not is_exact_int(a_rev) or a_rev != e_page["agentRevision"]:
            errors.append(f"{ctx}.agentRevision: mismatch (actual={a_rev!r}, expected={e_page['agentRevision']!r})")
        if a_next_row != e_page["nextRow"]:
            errors.append(f"{ctx}.nextRow: mismatch (actual={a_next_row!r}, expected={e_page['nextRow']!r})")

        seen_paths: set[str] = set()
        for r_i, row in enumerate(a_entries):
            if not isinstance(row, dict) or not isinstance(row.get("path"), str):
                errors.append(f"{ctx}.entries[{r_i}]: missing valid path")
                break
            r_path = row["path"]
            if r_path in corrupt_set:
                errors.append(f"{ctx}.entries[{r_i}]: leaked corrupted row {r_path!r}")
                break
            if r_path in seen_paths:
                errors.append(f"{ctx}.entries[{r_i}]: duplicate row path {r_path!r}")
                break
            seen_paths.add(r_path)

        actual_paths = [r.get("path") for r in a_entries if isinstance(r, dict)]
        expected_paths = [r["path"] for r in e_page["entries"]]
        if len(actual_paths) == len(expected_paths) and actual_paths != expected_paths and sorted(actual_paths) == sorted(expected_paths):
            errors.append(f"{ctx}.entries: rowid order mismatch (first actual={actual_paths[0]!r}, expected={expected_paths[0]!r})")
        if (diff := strict_json_equal(a_entries, e_page["entries"], f"{ctx}.entries")) is not None:
            errors.append(diff)

    for spec in scenario.stitch_checks:
        stitched: list[str] = []
        valid_pages = True
        for page_idx in spec.indices:
            item = actual[spec.kind][page_idx]
            entries = item["ok"].get("entries") if isinstance(item, dict) and isinstance(item.get("ok"), dict) else None
            if not isinstance(entries, list):
                valid_pages = False
                break
            stitched.extend(r["path"] for r in entries if isinstance(r, dict) and isinstance(r.get("path"), str))
        if not valid_pages:
            errors.append(f"{scenario.name}.stitch({spec.label}): skipped due to failed page")
        elif len(stitched) != len(set(stitched)):
            errors.append(f"{scenario.name}.stitch({spec.label}): duplicate rows across pages (total={len(stitched)}, unique={len(set(stitched))})")
        elif stitched != spec.expected_paths:
            missing = len(set(spec.expected_paths) - set(stitched))
            extra = len(set(stitched) - set(spec.expected_paths))
            errors.append(f"{scenario.name}.stitch({spec.label}): traversal mismatch (actual={len(stitched)}, expected={len(spec.expected_paths)}, missing={missing}, extra={extra})")

    return errors


def _project_output_for_ab(out: dict[str, Any]) -> dict[str, Any]:
    return {
        "queries": [{"ok": item["ok"]} if "ok" in item else {"error": True} for item in out["queries"]],
        "loads": [
            {
                "ok": {
                    "entries": item["ok"].get("entries"),
                    "nextRow": item["ok"].get("nextRow"),
                    "agentRevision": item["ok"].get("agentRevision"),
                    "hasDocMeta": all(k in item["ok"] for k in DOC_METADATA_KEYS),
                }
            }
            if "ok" in item
            else {"error": True}
            for item in out["loads"]
        ],
    }


def verify_ab_equivalence(scenario_name: str, out_a: dict[str, Any], out_b: dict[str, Any]) -> list[str]:
    diff = strict_json_equal(_project_output_for_ab(out_a), _project_output_for_ab(out_b), f"{scenario_name}.A_vs_B")
    return [] if diff is None else [diff]


# ---------------------------------------------------------------------------
# Self-Test: Faithful Output Pass + 2 Wire/Parity + 18 Counterexample Mutants
# ---------------------------------------------------------------------------

def _build_mutants(sc_map: dict[str, Scenario]) -> list[tuple[str, str, str, Callable[[dict[str, Any]], None]]]:
    s3_corrupt0 = sc_map["S03_corrupt_json_and_index_filter_interaction"].entries[0]

    def _swap(entries: list[Any], i: int, j: int) -> None:
        entries[i], entries[j] = entries[j], entries[i]

    def _set_item(container: Any, key: Any, value: Any) -> None:
        container[key] = value

    def _m17(out: dict[str, Any]) -> None:
        out["queries"][7] = {"ok": {"entries": [], "nextCursor": None}}
        out["loads"][2] = {"ok": {"entries": [], "nextRow": None, "agentRevision": 0}}

    return [
        ("M01_corrupt_row_leaked", "S03_corrupt_json_and_index_filter_interaction", "leaked corrupted", lambda o: o["queries"][0]["ok"]["entries"].insert(0, copy.deepcopy(s3_corrupt0))),
        ("M02_corrupt_row_caused_error", "S03_corrupt_json_and_index_filter_interaction", "expected ok", lambda o: _set_item(o["queries"], 0, {"error": "invalid json encountered"})),
        ("M03_corrupt_phantom_cursor", "S03_corrupt_json_and_index_filter_interaction", "nextCursor", lambda o: _set_item(o["queries"][0]["ok"], "nextCursor", "/synth/c/05_pick_ok.ARW")),
        ("M04_corrupt_phantom_next_row", "S03_corrupt_json_and_index_filter_interaction", "nextRow", lambda o: _set_item(o["loads"][0]["ok"], "nextRow", 10)),
        ("M05_missing_row_500", "S06_page_500_1000_deep_and_full_traversal", "length mismatch", lambda o: o["queries"][0]["ok"]["entries"].pop(123)),
        ("M06_duplicate_row_500", "S06_page_500_1000_deep_and_full_traversal", "duplicate row", lambda o: _set_item(o["queries"][0]["ok"]["entries"], 10, copy.deepcopy(o["queries"][0]["ok"]["entries"][9]))),
        ("M07_wrong_path_order", "S04_filters_unicode_windows_paths_and_cursors", "path order", lambda o: _swap(o["queries"][6]["ok"]["entries"], 0, 1)),
        ("M08_load_sorted_by_path", "S02_normalization_empty_fields_and_dup_paths", "rowid order mismatch", lambda o: o["loads"][3]["ok"]["entries"].sort(key=lambda r: r["path"])),
        ("M09_partial_row_projection", "S02_normalization_empty_fields_and_dup_paths", "keys mismatch", lambda o: o["queries"][0]["ok"]["entries"][0].pop("keywords", None)),
        ("M10_dup_path_wrong_winner", "S02_normalization_empty_fields_and_dup_paths", "value mismatch", lambda o: _set_item(o["queries"][2]["ok"]["entries"][0], "tag", "first_version")),
        ("M11_bool_int_coercion", "S02_normalization_empty_fields_and_dup_paths", "type mismatch", lambda o: _set_item(o["queries"][11]["ok"]["entries"][0], "edited", 1)),
        ("M12_wrong_next_cursor", "S06_page_500_1000_deep_and_full_traversal", "nextCursor", lambda o: _set_item(o["queries"][0]["ok"], "nextCursor", None)),
        ("M13_wrong_next_row", "S03_corrupt_json_and_index_filter_interaction", "nextRow", lambda o: _set_item(o["loads"][1]["ok"], "nextRow", 3)),
        ("M14_missing_agent_revision", "S06_page_500_1000_deep_and_full_traversal", "agentRevision", lambda o: o["loads"][1]["ok"].pop("agentRevision", None)),
        ("M15_wrong_agent_revision", "S07_exact_1000_boundary", "agentRevision", lambda o: _set_item(o["loads"][0]["ok"], "agentRevision", 1)),
        ("M16_load_repeats_doc_metadata", "S06_page_500_1000_deep_and_full_traversal", "must not repeat", lambda o: _set_item(o["loads"][1]["ok"], "folders", [])),
        ("M17_accepted_invalid_filter_and_cursor", "S05_invalid_filters_and_cursors", "expected error", _m17),
        ("M18_empty_error_string", "S05_invalid_filters_and_cursors", "non-empty string", lambda o: _set_item(o["queries"], 0, {"error": "   "})),
    ]


def run_self_test() -> dict[str, Any]:
    scenarios = build_scenarios()
    sc_map = {s.name: s for s in scenarios}
    report: dict[str, Any] = {
        "mode": "self-test",
        "sourceBaseline": SOURCE_BASELINE,
        "positiveCases": [],
        "wireAndParityChecks": [],
        "mutants": [],
        "passed": True,
    }

    for sc in scenarios:
        expected = sc.expected_output()
        raw = json.dumps(expected, ensure_ascii=False, separators=(",", ":")) + "\n"
        parsed_a, errs_a = parse_single_line_stdout(raw)
        parsed_b, errs_b = parse_single_line_stdout(raw)
        if parsed_a is not None:
            errs_a.extend(verify_case_output(sc, parsed_a, expected=expected))
        if parsed_b is not None:
            errs_b.extend(verify_case_output(sc, parsed_b, expected=expected))
        ab_errs = verify_ab_equivalence(sc.name, parsed_a, parsed_b) if parsed_a and parsed_b else ["parse failed"]
        ok = not errs_a and not errs_b and not ab_errs
        report["passed"] = report["passed"] and ok
        report["positiveCases"].append({
            "name": sc.name,
            "entries": len(sc.entries),
            "corrupt": len(sc.corrupt),
            "queries": len(sc.queries),
            "loads": len(sc.loads),
            "passed": ok,
            "errors": errs_a + errs_b + ab_errs,
        })

    _, ml_errs = parse_single_line_stdout(json.dumps(sc_map["S01_empty_and_skipped_paths"].expected_output(), indent=2) + "\n")
    s3_exp = sc_map["S03_corrupt_json_and_index_filter_interaction"].expected_output()
    s3_b_bad = copy.deepcopy(s3_exp)
    s3_b_bad["queries"][0]["ok"]["nextCursor"] = "/synth/c/05_pick_ok.ARW"
    ab_div_errs = verify_ab_equivalence("S03", s3_exp, s3_b_bad)
    for name, errs in (("W01_multiline_stdout_rejected", ml_errs), ("W02_ab_divergence_rejected", ab_div_errs)):
        rejected = bool(errs)
        report["passed"] = report["passed"] and rejected
        report["wireAndParityChecks"].append({"check": name, "rejected": rejected, "diagnostic": errs[0] if errs else ""})

    for mutant_id, sc_name, hint, mutator in _build_mutants(sc_map):
        sc = sc_map[sc_name]
        expected = sc.expected_output()
        mutated = copy.deepcopy(expected)
        mutator(mutated)
        errs = verify_case_output(sc, mutated, expected=expected)
        rejected = bool(errs) and any(hint in e for e in errs)
        report["passed"] = report["passed"] and rejected
        report["mutants"].append({
            "id": mutant_id,
            "scenario": sc_name,
            "rejected": rejected,
            "diagnostic": errs[0] if errs else "MISSED (no error reported)",
        })

    return report


# ---------------------------------------------------------------------------
# Real Native Binary Execution (always runs both A and B arms)
# ---------------------------------------------------------------------------

def run_native_bin(bin_path: str, timeout_sec: float) -> dict[str, Any]:
    report: dict[str, Any] = {
        "mode": "native-bin",
        "sourceBaseline": SOURCE_BASELINE,
        "binary": bin_path,
        "variants": list(VARIANTS),
        "cases": [],
        "passed": True,
    }

    for sc in build_scenarios():
        expected = sc.expected_output()
        stdin_text = json.dumps(sc.stdin_payload(), ensure_ascii=False, separators=(",", ":"))
        variant_outputs: dict[str, dict[str, Any]] = {}
        case_entry: dict[str, Any] = {"name": sc.name, "variants": {}, "abEquivalence": None, "passed": True}

        for variant in VARIANTS:
            cmd = [bin_path, "fixture", variant]
            try:
                proc = subprocess.run(
                    cmd, input=stdin_text, text=True, encoding="utf-8",
                    capture_output=True, timeout=timeout_sec, check=False,
                )
            except subprocess.TimeoutExpired:
                case_entry["variants"][variant] = {"passed": False, "errors": [f"timeout after {timeout_sec}s"]}
                case_entry["passed"] = False
                continue

            if proc.returncode != 0:
                stderr_snip = (proc.stderr or "").strip()[:400]
                case_entry["variants"][variant] = {"passed": False, "errors": [f"exit code {proc.returncode}; stderr={stderr_snip!r}"]}
                case_entry["passed"] = False
                continue

            parsed, errs = parse_single_line_stdout(proc.stdout)
            if parsed is not None:
                errs.extend(verify_case_output(sc, parsed, expected=expected))
                variant_outputs[variant] = parsed
            v_ok = not errs
            case_entry["variants"][variant] = {"passed": v_ok, "errors": errs[:10]}
            case_entry["passed"] = case_entry["passed"] and v_ok

        if "A" in variant_outputs and "B" in variant_outputs:
            ab_errs = verify_ab_equivalence(sc.name, variant_outputs["A"], variant_outputs["B"])
            case_entry["abEquivalence"] = {"passed": not ab_errs, "errors": ab_errs[:5]}
            case_entry["passed"] = case_entry["passed"] and not ab_errs
        else:
            case_entry["passed"] = False

        report["passed"] = report["passed"] and case_entry["passed"]
        report["cases"].append(case_entry)

    return report


def _print_summary(report: dict[str, Any]) -> None:
    mode = report["mode"]
    print(f"independent.py [{mode}] baseline={report['sourceBaseline']}")
    if mode == "self-test":
        pos, wire, muts = report["positiveCases"], report["wireAndParityChecks"], report["mutants"]
        print(f"  positive cases : {sum(c['passed'] for c in pos)}/{len(pos)} passed")
        for c in pos:
            print(f"    [{'PASS' if c['passed'] else 'FAIL'}] {c['name']} (entries={c['entries']}, corrupt={c['corrupt']}, queries={c['queries']}, loads={c['loads']})")
            for e in c["errors"][:3]:
                print(f"           err: {e}")
        print(f"  wire & parity  : {sum(w['rejected'] for w in wire)}/{len(wire)} rejected")
        for w in wire:
            print(f"    [{'PASS' if w['rejected'] else 'FAIL'}] {w['check']}: {w['diagnostic']}")
        print(f"  mutants        : {sum(m['rejected'] for m in muts)}/{len(muts)} rejected")
        for m in muts:
            print(f"    [{'PASS' if m['rejected'] else 'FAIL'}] {m['id']}: {m['diagnostic']}")
    else:
        cases = report["cases"]
        print(f"  binary   : {report['binary']} variants={report['variants']}")
        print(f"  scenarios: {sum(c['passed'] for c in cases)}/{len(cases)} passed")
        for c in cases:
            print(f"    [{'PASS' if c['passed'] else 'FAIL'}] {c['name']}")
            for v, vr in c["variants"].items():
                for e in (vr["errors"][:3] if not vr["passed"] else ()):
                    print(f"           [{v}] {e}")
            if c["abEquivalence"] and not c["abEquivalence"]["passed"]:
                for e in c["abEquivalence"]["errors"][:2]:
                    print(f"           [A!=B] {e}")
    print(f"OVERALL: {'PASS' if report['passed'] else 'FAIL'}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Independent oracle and counterexample suite for CR-65F-SQL-80D7 catalog_db fixture."
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--self-test",
        action="store_true",
        help="Run self-verification + 2 wire/parity checks + 18 mutation discriminators (default).",
    )
    group.add_argument(
        "--bin",
        dest="bin_path",
        default=None,
        help="Path to native catalog_native executable (runs both 'fixture A' and 'fixture B').",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="Per-scenario subprocess timeout in seconds (default: 30).",
    )
    args = parser.parse_args(argv)
    report = run_native_bin(args.bin_path, args.timeout) if args.bin_path else run_self_test()
    _print_summary(report)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
