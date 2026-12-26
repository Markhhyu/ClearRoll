"""Read only the paired synthetic RGB arrays. No camera data or system logs."""

import json
import os
import stat
import sys
from pathlib import Path

import numpy as np
from diagnostics import COMMON, PAIRS, require

KEYS = tuple(sorted({key for pair in PAIRS.values() for key in pair}))
AREAS = {(1080, 720): (31318, 33260, 713022), (1536, 1024): (63353, 67261, 1442250)}


def geometry(w, h):
    # All displacements use width units, including the vertical coordinate.
    x = (np.arange(w, dtype=np.float64) + 0.5) / w - 0.22
    y = ((np.arange(h, dtype=np.float64)[:, None] + 0.5) / h - 0.28) * (h / w)
    dx, dy = 0.04, 0.02 * (h / w)
    t = np.clip((x * dx + y * dy) / (dx * dx + dy * dy), 0.0, 1.0)
    distance = np.hypot(x - t * dx, y - t * dy)
    near, far = distance <= 0.08, distance > 0.12
    counts = tuple(int(x.sum()) for x in (near, ~(near | far), far))
    require(counts == AREAS[w, h], "stroke partition")
    return near, far


def local_file(p, directory=False):
    st = p.lstat()
    require(not (getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT), "reparse point")
    require((stat.S_ISDIR if directory else stat.S_ISREG)(st.st_mode), "type")
    if not directory:
        require(st.st_nlink == 1, "alias")
    return st.st_size


def folder(root):
    p = os.fspath(root)
    require(
        not p.startswith(("//", "\\\\")) and not (len(p) > 1 and p[1] == ":" and not root.is_absolute()),
        "local",
    )
    require(".." not in root.parts, "traversal")
    absolute = root.absolute()
    for item in (*reversed(absolute.parents), absolute):
        local_file(item, True)
    expected = {f"{w}x{h}-{key}.f32" for w, h in COMMON for key in KEYS}
    require({p.name for p in root.iterdir()} == expected, "unexpected inventory")
    return root


def frame(path, w, h):
    require(local_file(path) == w * h * 12, "frame size")
    a = np.fromfile(path, dtype="<f4")
    require(a.size == w * h * 3 and np.all(np.isfinite(a)), "bad RGB")
    return a.reshape(h, w, 3)


def size_result(arm, frames, near, far):
    require(arm in ("M", "R") and set(frames) == set(KEYS), "arm or frame set")
    require(
        near.dtype == far.dtype == np.bool_
        and near.shape == far.shape
        and near.any()
        and far.any()
        and not np.any(near & far),
        "geometry",
    )
    for a in frames.values():
        require(
            a.shape == (*near.shape, 3) and a.dtype == np.dtype("<f4") and np.all(np.isfinite(a)),
            "invalid RGB",
        )
    result = {}
    for name, (ka, kb) in PAIRS.items():
        a, b = frames[ka], frames[kb]
        with np.errstate(over="raise", invalid="raise"):
            rgb = np.abs(a - b).max(axis=-1)
        peak = float(rgb[near].max())
        distant = float(rgb[far].max())
        changed = rgb != 0
        nfar = int(np.count_nonzero(changed & far))
        outside = int(np.count_nonzero(changed & ~near))
        if name != "empty record":
            require(peak > float(np.float32(0.01)), "weak near")
        else:
            require(peak < float(np.float32(0.001)), "empty mark")
        leak = arm == "M" and name in ("refined", "empty record", "inverse erase")
        require(
            (nfar > 0) == leak
            and ((arm != "R" or name not in ("refined", "inverse erase")) or not outside),
            "locality",
        )
        result[name] = {
            "near": peak,
            "far": distant,
            "far_pixels": nfar,
            "outside": outside,
            "changed": int(changed.sum()),
        }
    if arm == "R":
        require(np.array_equal(frames["empty"], frames["base"]), "empty changed subject")
        for key, first, second in (("refined", "base", "painted"), ("inverse erase", "erased", "inverse")):
            signed = float((frames[first][:, :, 0] - frames[second][:, :, 0])[near].max())
            require(signed > float(np.float32(0.05)), "wrong sign")
            result[key]["signed"] = signed
    return result


def compare(first, second):
    require(first.absolute() != second.absolute(), "same input")
    folders = {"M": folder(first), "R": folder(second)}
    require(not folders["M"].samefile(folders["R"]), "same input")
    out = {"M": {}, "R": {}}
    for w, h in COMMON:
        near, far = geometry(w, h)
        name = f"{w}x{h}"
        previous = {}
        for arm, root in folders.items():
            current = {key: frame(root / f"{name}-{key}.f32", w, h) for key in KEYS}
            out[arm][name] = size_result(arm, current, near, far)
            if arm == "M":
                previous = {key: current[key] for key in ("base", "inverse", "paired")}
            else:
                for key in previous:
                    require(np.array_equal(previous[key], current[key]), "cross-version " + key)
            del current
    return out


def projection(results, printed):
    for size in (f"{w}x{h}" for w, h in COMMON):
        for name in PAIRS:
            metrics = results[size][name]
            expected = [float(format(metrics[k], ".9g")) for k in ("near", "far")]
            require(printed[size][name] == [*expected, metrics["far_pixels"]], "probe and RGB disagree")


if __name__ == "__main__":
    m, r = sys.argv[1:]
    print(json.dumps(compare(Path(m), Path(r)), sort_keys=True, allow_nan=False))
