"""Read all thirteen desktop exports, including 0 EV repeats and a file switch."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np
import tifffile

from real import check


def measure(root):
    rows = json.loads((root / "result.json").read_text(encoding="utf8"))
    check(len(rows) == 13, "incomplete")
    zero = {}
    summary = []
    profile = None
    for i, row in enumerate(rows):
        group = min(i // 4, 2)
        target = [-1, 0, 1, 0][i % 4] if i != 12 else 0
        check(row["target"] == ("reopen" if i == 12 else target), "order")
        check(row["paper"] == ("kodak_2383" if not group else "kodak_2393")
              and row["film"] == "kodak_vision3_50d", "stock")
        check(row["legacy"] == (0.5 if group == 2 else 0)
              and abs(row["baseline"] + row["legacy"] - target) <= .08, "ev")
        check(row["samples"] > 0 and 0 < row["mean"] < 1, "preview")
        files = [p for p in (root / "exports" / f"case{i}").iterdir()
                 if p.suffix.lower() in (".tif", ".tiff")]
        check(len(files) == 1, "export count")
        with tifffile.TiffFile(files[0]) as t:
            page = t.pages[0]
            icc = page.tags[34675].value
            if profile is None:
                profile = icc
            check(icc[36:40] == b"acsp" and icc == profile, "profile")
            rgb = page.asarray()
        check(rgb.dtype == np.uint16 and rgb.ndim == 3 and rgb.shape[2] == 3
              and max(rgb.shape[:2]) == 1536, "depth/size")
        # Luma of encoded RGB for direction only, not scene luminance or a colour score.
        y = rgb.mean(axis=(0, 1)) @ np.array([.2126, .7152, .0722]) / 65535
        item = dict(index=i, baseline=row["baseline"], legacy=row["legacy"],
                    preview=round(row["mean"], 6), tiff=round(float(y), 6),
                    dimensions=list(rgb.shape[1::-1]))
        if target == 0:
            if group not in zero:
                zero[group] = (row, rgb)
            else:
                prev, pixels = zero[group]
                check(all(row[k] == prev[k] for k in ("baseline", "legacy", "mean", "samples")),
                      "return state")
                check(np.array_equal(pixels, rgb), "return pixels")
                item["same_as_first_zero"] = True
        summary.append(item)
    for k in (0, 4, 8):
        for field in ("preview", "tiff"):
            check(summary[k][field] < summary[k+1][field] < summary[k+2][field], "direction")
    return dict(rows=summary, same_profile=True, zero_split_changed_pixels=int(
        np.any(zero[1][1] != zero[2][1], axis=2).sum()))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("report", type=Path)
    try:
        print(json.dumps(measure(p.parse_args().report), allow_nan=False))
    except Exception as exc:
        print("STOP", type(exc).__name__, exc.__traceback__.tb_next.tb_lineno)
        sys.exit(2)
