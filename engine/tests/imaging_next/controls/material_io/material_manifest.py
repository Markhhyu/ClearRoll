"""Closed preflight for eleven reviewed direct print pairs.

The locked slot names, role semantics and calibration assignment are checked
against an external list, never inferred from whichever index is supplied.
This cannot certify the inputs to a historical bake.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from material_numbers import DEFAULT, F16
from material_slots import S, W, require, shape, strict

PAIRS = (
    "kodak_portra_400|kodak_portra_endura",
    "kodak_portra_400|kodak_endura_premier",
    "kodak_portra_160|kodak_portra_endura",
    "kodak_portra_800|kodak_endura_premier",
    "kodak_gold_200|kodak_portra_endura",
    "kodak_ektar_100|kodak_endura_premier",
    "fujifilm_c200|fujifilm_crystal_archive_typeii",
    "kodak_vision3_500t|kodak_2383",
    "fujifilm_pro_400h|fujifilm_crystal_archive_typeii",
    "kodak_vision3_250d|kodak_2383",
    "kodak_vision3_50d|kodak_2383",
)
SPLIT = "kodak_portra_400|kodak_portra_endura"


@dataclass(frozen=True)
class Link:
    pair: str
    space: str
    file: str
    dtype: str
    calibration: str


def links():
    for pair in PAIRS:
        for space in (S, W):
            split = pair == SPLIT
            file = pair.replace("|", "__") + ("_pp" if split and space == W else "") + ".lut3d"
            yield Link(pair, space, file, DEFAULT if split else F16, space if split else W)


def check_index(raw: bytes):
    require(shape(raw) == "ok", "shape")
    pairs = strict(raw)["pairs"]
    require(set(pairs) == set(PAIRS), "pair set")
    names = {}
    for link in links():
        item = pairs[link.pair][link.space]
        require(
            item.get("file") == link.file and item.get("calibration_space") == link.calibration,
            "assignment",
        )
        require((item.get("dtype") == F16 if link.dtype == F16 else "dtype" not in item), "dtype")
        require(type(item.get("look_retention")) in {int, float} and item["look_retention"] == 1, "look")
        require("film_base_hash" not in item and "paper_base_hash" not in item, "base")
        require(names.setdefault(link.file, item) == item, "shared table")
    require(len(names) == 12, "resources")


def check_roles(profiles):
    roles = {}
    for pair in PAIRS:
        film, paper = pair.split("|")
        roles[film] = ("film", "filming")
        roles[paper] = ("film" if paper == "kodak_2383" else "paper", "printing")
    require(len(roles) == 14 and set(profiles) == set(roles), "profile set")
    for name, role in roles.items():
        data = strict(profiles[name])
        info = data["info"]
        require(
            info["stock"] == name
            and (info["support"], info["stage"]) == role
            and "derived_from" not in data,
            "role",
        )


def check_audit(report):
    c = report["catalog"]
    require(
        report["policy"] == "both"
        and set(report["policies"]) == {"strict", "newline"}
        and c["checked"] is True,
        "audit scope",
    )
    expected = {
        "pairs": 11,
        "entries": 22,
        "table_references": 22,
        "unique_tables": 12,
        "profile_references": 44,
        "unique_profiles": 14,
        "direct_profile_references": 44,
        "base_profile_references": 0,
    }
    require(all(c[k] == v for k, v in expected.items()) and len(c["shared_tables"]) == 10, "counts")
    kinds = c["profile_classifications"]["direct"]
    n = kinds["newline-only"]
    require(0 <= n <= 44 and kinds["raw-match"] == 44 - n and sum(kinds.values()) == 44, "direct pins")
    require(c["profile_classifications"]["base"]["raw-match"] == 0, "base pins")
    for name in ("strict", "newline"):
        policy = report["policies"][name]
        wanted = n if name == "strict" else 0
        problems = policy["problems"]
        require(
            policy["passed"] is (not wanted)
            and policy["problem_count"] == len(problems) == wanted
            and Counter(p["code"] for p in problems) == Counter({"profile-newline-only": wanted}),
            "policy",
        )
    require(report["exit_code"] == int(bool(n)), "exit")
    return {"raw": 44 - n, "alternate_newline": n}
