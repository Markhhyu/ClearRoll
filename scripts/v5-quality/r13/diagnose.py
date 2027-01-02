"""Post hoc diagnosis on the fixed R-13 frames. Never used to choose thresholds."""
import argparse
import json
from pathlib import Path

import numpy as np

from replay import chart, old, require, verify
from model import purple


def indistinguishable(image, role, observed):
    """Substitute only one clean tile, leaving every other photosite unchanged."""
    red_y, red_x = divmod(old.LAYOUTS[role].index(0), 2)
    ambiguous = []
    y, x = np.indices((72, 72))
    for i, coord, red in ((21, x, red_x), (24, x, red_x),
                          (33, y, red_y), (36, y, red_y),
                          (45, x+y, red_x+red_y), (48, x+y, red_x+red_y)):
        phase = int(i in (24, 36, 48))
        # Integer values of cos(pi/2 * (coordinate + phase)), independent of chart.wave.
        signal = np.array([1, 0, -1, 0])[(coord+phase) % 4]
        neutral = (.18 - .288*.004*signal).astype("<f4")
        patch = chart.tile(image, i)
        require(np.array_equal(patch[..., 1], neutral) and np.array_equal(patch[..., 2], neutral),
                "achromatic alternative")
        codes = np.rint(neutral.astype(float)*65535).astype("<u2")
        actual = chart.tile(observed, i)
        same = actual.tobytes() == codes.tobytes()
        require(same == bool((red+phase) % 2), "photosite parity")
        if same:
            ambiguous.append(i)
        else:
            require(np.array_equal(actual != codes, ((x % 2) == red_x) & ((y % 2) == red_y)),
                    "orthogonal phase control")
    require(len(ambiguous) == 3, "phase controls")
    return ambiguous


def cases(root, role, item):
    folder = root/("atlas-"+role)
    shape = chart.SHAPE
    image = np.fromfile(folder/"input.f32", dtype="<f4").reshape(shape)
    if role != "RGB":
        mosaic = np.fromfile(folder/"mosaic.u16", dtype="<u2").reshape(shape[:2])
        same = indistinguishable(image, role, mosaic)
        yield ["same_raw", role, same]

    def frame(name):
        blob = (folder/(name+".bin")).read_bytes().split(b"\n", 1)[1]
        return np.frombuffer(blob, dtype="<f4").reshape(shape)

    o, d, f = (frame(n) for n in old.LABELS[:3])
    t = np.fromfile(root/("derived-"+role)/"T.f32", dtype="<f4").reshape(shape)
    for i in (1, 10):
        def band(a):
            patch = chart.tile(a, i)[chart.ROI]
            return patch if i == 1 else patch.transpose(1, 0, 2)
        sides = purple(band(o).astype(float))[:, [17, 19]]
        pc = purple(band(d).astype(float))[:, 18]
        yield ["support", role, i, float(sides.min()), float(sides.max()), int((sides.min(1) >= pc/2).sum())]
    for i, region in ((27, chart.ROI), (45, chart.ROI), (66, np.s_[16:56, 16:56])):
        frac = [float(np.any(chart.tile(t, j)[region] != chart.tile(f, j)[region], axis=2).mean())
                for j in (i, i+1, i+2)]
        yield ["T_changed", role, i, *frac]
    for name, v in item["decisions"].items():
        yield ["decision", role, name, v["gain"], v["eligible"], v["violations"], v["held_violations"]]
        for section, key in (("stages", "violations"), ("held", "held_violations")):
            for reason, i in v[key]:
                if reason == "phase":
                    pair = []
                    for s in ("F", name):
                        wave = next(w for w in item[section][s]["waves"] if 0 <= i-w["tile"] < 3)
                        p = wave["signals"][i-wave["tile"]]
                        pair.extend((p["in_phase"], p["phase_deg"], p["vector_error"]))
                    yield ["phase", role, name, i, *pair]
    for key, stage in item["stages"].items():
        for e in stage["edges"]:
            if e["tile"] in (1, 10) or (e["tile"] == 0 and e["artifact"]):
                yield ["edge", role, key, e["tile"], e["center"], e["mae"], e["peak"], e["chroma"]]
        for w in stage["waves"] + item["held"][key]["waves"]:
            if key == "H":
                continue
            z, a, b = w["signals"]
            yield ["wave", role, key, w["tile"], z.get("in_phase"), z.get("quadrature"),
                   z.get("vector_error"), w["noise"], w["bias"], z["mae"], a["mae"], b["mae"]]


def export(root):
    verify(root)
    report = json.loads((root/"report.json").read_bytes())
    plan = json.loads((root/"plan.json").read_bytes())
    rows = [["source", plan["source"], plan["device"]["backend"], plan["atlas"]],
            ["advance", report["advance"]], ["old", "route", "stage", "true3", "wide5", "level3", "fringe1", "amplitude"],
            ["same_raw", "route", "tiles with identical grayscale codes"],
            ["support", "route", "tile", "flank min", "flank max", "both >= half center out of 36"],
            ["T_changed", "route", "tile", "clean fraction", "+n fraction", "-n fraction"],
            ["decision", "route", "candidate", "primary", "eligible", "core vetoes", "holdout vetoes"],
            ["phase", "route", "candidate", "tile", "F re", "F angle", "F error", "candidate re", "candidate angle", "candidate error"],
            ["edge", "route", "stage", "tile (0 neutral target)", "purple", "mae", "peak", "opponent RMS"],
            ["wave", "route", "stage", "tile", "re", "im", "vector error", "noise", "bias", "clean MAE", "+n MAE", "-n MAE"]]
    for x in report["control"]:
        for s, r in zip("ODF", x["rows"], strict=True):
            rows.append(["old", x["route"], s, *(r["purple"][k][0] for k in old.CASES), r["amplitude"]])
    for role, item in report["atlas"].items():
        rows.extend(cases(root, role, item))
    lines = [json.dumps([round(x, 10) if isinstance(x, float) else x for x in row],
                        separators=(",", ":"), allow_nan=False) for row in rows]
    return "[\n" + ",\n".join("  "+line for line in lines) + "\n]\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = export(args.batch.resolve(strict=True))
    with args.output.open("x", encoding="utf-8", newline="\n") as fp:
        fp.write(result)
