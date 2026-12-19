"""Lead-only caller supplies one private scratch directory and read-only copies.

The library has no path discovery and emits no material from individual photos.
"""
from pathlib import Path
import numpy as np

from capture import clock, ms, require, ORDERS
from reduce_series import stats


def prepare(s, photos):
    """#359 no-film source route. Do not open a second photo on this host."""
    rows, images = [], []
    for i, photo in enumerate(photos):
        folder = s.work / f"input{i}"
        folder.mkdir()
        with s.start(folder, "A") as h:
            opened = h.open(photo)
            require(h.raw, "raw")
            w, ht, payload, render, _ = h.view(1, source=True)
            start = clock()
            pixels = np.frombuffer(payload, np.uint8).reshape(ht, w, 4)
            images.append(pixels[:, :, :3].copy())
            convert = ms(start)
        rows.append([opened, render, convert, ms(h.start)])
    return images, dict(zip(("open", "render", "copy", "outer"), map(stats, zip(*rows))))


def write_slots(folder: Path, images):
    for i, image in enumerate(images):
        ht, w, c = image.shape
        require(c == 3 and image.dtype == np.uint8, "input")
        with (folder / f"{i}.f32").open("xb") as dst:
            (image.astype("<f4") / np.float32(255)).tofile(dst)
        with (folder / f"{i}.txt").open("x", encoding="ascii") as info:
            info.write(f"{w} {ht} 1\n")


def singles(s, photos):
    """Matched A/B separate original host launches. No inter-photo session reuse."""
    groups = {a: [] for a in "AB"}
    for i, photo in enumerate(photos):
        ref = None
        for arm in ORDERS[i%4]:
            row, masks = s.stock(photo, [{}], [0], arm)
            require(ref is None or ref == masks, "single-parity")
            ref = masks
            groups[arm].append(row)
    return {a: dict(**{key: stats(r[key] for r in rows)
                        for key in ("open", "outer", "startup", "other", "teardown", "peak")},
                    mask=stats(r["calls"][0] for r in rows),
                    loaded=sum(r["loaded"] for r in rows),
                    phases=dict(zip(("prepare","infer","release"),
                                    map(stats,zip(*(r["phases"][0] for r in rows))))))
            for a,rows in groups.items()}
