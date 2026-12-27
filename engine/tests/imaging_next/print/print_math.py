"""P1 first observation only. Feed the 88 approved synthetic PRun2 files, never an original host run."""

import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np

from print_measures import observe, radii, require

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "controls" / "print_baseline"))
import print_checks as ck

SEAL = {
    "records.json": "ddccacc77911cf420bad5708815155941d5841a4030bfc6c5f7ce0984ff1bce8",
    "fixture.png": "32a3a4421923cbb70d1a6a83d2b5dc467b226465641d0a3313879ed2b3c39eda",
    "C.bin": "17a91fe99a91b9c11b65ee4256e3a5e04e61a1f755eaf4cb64ea8175a167e036",
    "Q.bin": "5165f4cae503628d135a19542d4f72bc1caf68c5e5b3b26384a8f770da4d7ebf",
}
FORMATS = {"preview": ("<u2", 4), "proof": ("u1", 4), "tiff16": ("<u2", 3)}
SCHEDULE = tuple((i, warm) for i in range(1, 15) for warm in (True, False))
OLD16 = (2036, 6101, 35069, -31174.0, 30921.286)
OLD8 = (1994, 5909, 136, -122.0, 120.514)


def name(surface, step, warm):
    return f"{surface}_{'warm' if warm else 'cold'}{step:02d}.bin"


def listing(root):
    root = Path(root)
    require(root.is_dir() and not root.is_symlink() and not root.is_junction(), "flat directory")
    expected = set(SEAL) | {name(s, i, warm) for s in FORMATS for i, warm in SCHEDULE}
    entries = list(root.iterdir())
    require({p.name for p in entries} == expected and len(entries) == 88, "closed listing")
    require(all(p.is_file() and not p.is_symlink() for p in entries), "regular files")


def sealed(root, filename, size, digest):
    file = root / filename
    require(file.stat().st_size == size, f"{filename} length")
    data = file.read_bytes()
    require(len(data) == size and ck.old.digest(data) == digest, f"{filename} digest")
    return data


def grids(c, q):
    summary = {}
    planes = []
    for arm, data, distance in zip("CQ", (c, q), radii(240, 320), strict=True):
        summary[arm] = ck.check_grid(data, arm)
        ev = np.frombuffer(data, "<f4", 320 * 240).reshape(240, 320)
        mask = np.frombuffer(data, "u1", offset=320 * 240 * 4)
        nz = ev > 0
        require((nz.sum(), (ev == 1.5).sum(), mask.astype(bool).sum()) == (2758, 1324, 2716), "weights")
        margin = 0.20 - float(distance[nz].max())
        require(margin >= 2 * np.hypot(1 / 320, 1 / 240), "grid support margin")
        summary[arm].update(positive=2758, full=1324, mask_nonzero=2716, margin=margin)
        planes.append(nz)
    require(not (planes[0] & planes[1]).any(), "overlapping strokes")
    return summary


def check_row(row, surface, i, warm):
    active, uploaded, cached = (flag == "1" for flag in ck.status(i, warm))
    nodes = set() if cached else ck.SCAN | (ck.OPTICAL if active else ck.TABLE)
    if i == 1 or not warm:
        nodes = nodes | ck.FILM
    require(type(row) is dict and type(row.get("digest")) is str, "record")
    digest = row["digest"]
    require(re.fullmatch("[0-9a-f]{64}", digest) is not None, "SHA256")
    expected = {
        "i": i,
        "warm": warm,
        "active": active,
        "uploaded": uploaded,
        "cached": cached,
        "width": 320 if active else 0,
        "height": 240 if active else 0,
        "bytes": 307200 if active else 0,
        "nodes": sorted(nodes),
        "file": name(surface, i, warm),
        "digest": digest,
    }
    ck.equal(row, expected, "trajectory or dispatch")
    return "cached" if cached else "optical" if active else "table"


def frame(root, surface, i, warm, digest):
    dtype, channels = FORMATS[surface]
    size = 144 * 192 * channels * np.dtype(dtype).itemsize
    data = sealed(root, name(surface, i, warm), size, digest)
    code = np.frombuffer(data, dtype).reshape(144, 192, channels)
    if channels == 4:
        require((code[:, :, 3] == np.iinfo(dtype).max).all(), "alpha")
    return code[:, :, :3]


def target_controls(frames, surface):
    check = ck.warm_controls(frames)
    contrast = {}
    for i, j in ((4, 6), (4, 7), (6, 7)):
        count = int(np.any(frames[i] != frames[j], axis=2).sum())
        require(count >= 27286, "composition contrast")
        contrast[f"{i:02d}-{j:02d}"] = count

    delta = frames[4].astype(np.int32) - frames[9].astype(np.int32)
    points = check["centres"]
    require([p["samples"] for p in points] == [35, 35] and check["far_pixels"] == 20706, "old areas")
    reference = (
        int(np.any(delta, axis=2).sum()),
        int(np.count_nonzero(delta)),
        int(np.abs(delta).max()),
        *(round(p["mean_delta_green"], 3) for p in points),
    )
    require(reference == (OLD8 if surface == "proof" else OLD16), "old C/Q contrast")
    shift = float(np.abs(np.array([p["xy"] for p in points]) - [[0.24, 0.29], [0.76, 0.29]]).max())
    require(shift <= 0.000122, "old centre bound")
    check.update(
        max_axis_error=shift,
        composition_changed=contrast,
        changed=reference[0],
        changed_components=reference[1],
        maximum=reference[2],
    )
    return check


def surface_frames(root, surface, rows):
    require(type(rows) is list and len(rows) == len(SCHEDULE), "28 records")
    frames = {}
    counts = {key: {"table": 0, "optical": 0, "cached": 0} for key in ("warm", "cold")}
    for row, (i, warm) in zip(rows, SCHEDULE, strict=True):
        stage = check_row(row, surface, i, warm)
        counts["warm" if warm else "cold"][stage] += 1
        rgb = frame(root, surface, i, warm, row["digest"])
        if warm:
            frames[i] = rgb
        else:
            require(np.array_equal(frames[i], rgb), f"cold mismatch {surface}/{i}")
    require(counts["warm"] == {"table": 3, "optical": 6, "cached": 5}, "warm path")
    require(counts["cold"] == {"table": 7, "optical": 7, "cached": 0}, "cold path")
    return frames, counts


def analyze(root):
    """All historical controls must hold before any far-field report is produced."""
    root = Path(root)
    listing(root)
    data = {
        key: sealed(root, key, size, SEAL[key])
        for key, size in (
            ("records.json", 48660),
            ("fixture.png", 461143),
            ("C.bin", 384000),
            ("Q.bin", 384000),
        )
    }
    records = ck.decode(data["records.json"])
    require(type(records) is dict and records.keys() == FORMATS.keys(), "three surfaces")
    grid = grids(data["C.bin"], data["Q.bin"])
    controls, by_surface = {}, {}
    for surface, rows in records.items():
        frames, counts = surface_frames(root, surface, rows)
        by_surface[surface] = frames
        controls[surface] = {"pairs": 14, "paths": counts, "baseline": target_controls(frames, surface)}
    listing(root)
    for surface, frames in by_surface.items():
        controls[surface].update(observe(frames[1], frames[4], frames[9]))
    return {
        "scope": "PRun2-png-srgb-ordinary-observation",
        "files": 88,
        "pairs": 42,
        "seals": SEAL.copy(),
        "grid": grid,
        "counts_order": ["negative", "zero", "positive"],
        "difference": "first minus second, native code",
        "O": "Q on L, C elsewhere. Algebraic cross-control only. No active blank B.",
        "surfaces": controls,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    print(json.dumps(analyze(parser.parse_args().root), allow_nan=False, sort_keys=True))
