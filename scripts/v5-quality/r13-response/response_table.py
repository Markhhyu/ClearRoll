"""Read archived G9 summaries. Verifies development eligibility, never promotes a method."""
import argparse
import json
from pathlib import Path


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def panels(tag, chart):
    for name in ("T", "B", "P", "L"):
        arms = [chart[k]["arms"][name] for k in ("RGGB", "GRBG", "GBRG", "BGGR")]
        require(all(a["change"] <= .060003 and a["dy"] <= 2e-6 for a in arms), "bounds")
        print(tag, name, "miss/errors/wrong/spill/new_noise",
              *(sum(len(a[k]) if k != "wrong" else a[k] for a in arms)
                for k in ("misses", "errors", "wrong", "spill", "new_noise")),
              "original/extra (count added removed)",
              *([sum(a[k][m] for a in arms) for m in ("count", "added", "removed")]
                for k in ("original", "extra")))
        for label in ("all", "weak_single"):
            data = [a["strata"][label] for a in arms if label in a["strata"]]
            if data:
                n = sum(s["n"] for s in data)
                print(label, n, "RGB purple cross Y",
                      *(sum(s[k][0]*s["n"] for s in data)/n
                        for k in ("rgb", "purple_mae", "cross_mae", "y_mae")))
        if name == "P" and tag in ("rv9", "rv9w", "rv8w", "rv7w", "wings"):
            require(all(not (a["errors"] or a["wrong"] or a["spill"]) for a in arms), "crossing")


def witnesses(previous):
    """Print the six measured red responses and two paired bias checks."""
    import numpy as np
    from response import ARMS, chart, restore
    from response_regression import inputs, g8_driver as g8, old, wings
    from edge_score import paired, crop
    from metrics import EPS
    for tag, role, start in (("rv9", "GBRG", 12), ("rv9w", "BGGR", 60)):
        raw, (_, _, f) = inputs(previous/(tag+"-batch"), role)
        recipes = g8.parameters(tag)
        _, entries = (wings.chart_data if tag.endswith("w") else g8.crossing_chart)(recipes)
        frames = {name: f.copy() for name in ARMS}
        for i in range(start, start+3):
            def roi(img):
                return chart.tile(img, i)[chart.ROI]
            outputs, _ = restore(roi(raw), old.LAYOUTS[role], roi(f))
            for frame, result in zip(frames.values(), outputs, strict=True):
                roi(frame)[:] = result
        if tag == "rv9":
            _, _, truth, masks = entries[13]
            mask = masks["D"] & (truth[..., 0]-truth[..., 2] >= recipes[1][10]/2)
            for name, frame in frames.items():
                v = crop(frame, 13)[mask]
                color = v[:, 0]-v[:, 2]
                print(name, "13 R-B", color.tolist())
                require(len(v) == 6 and np.all(color <= EPS if name == "T" else color > EPS),
                        "half peak")
        else:
            for area in ("A", "R"):
                print("60", area, {name: paired(frame, start, entries[start][3][area])
                                    for name, frame in dict(F=f, **frames).items()})


def check(root):
    def load(key):
        return json.loads((root/(key+".json")).read_text(encoding="utf-8"))

    controls = load("controls")
    witness = controls["rv9"]["GBRG"]["witnesses"]
    require([witness[str(i)]["trace"][:2] for i in range(12, 15)] ==
            [[1, 1], [0, 1], [1, 1]], "red crossing")
    for n in ("rv6", "wings", "rv7", "rv7w", "rv8", "rv8w", "rv9", "rv9w"):
        panels(n, controls[n])
    stops = load("breaks")
    for case in ("far", "near", "core", "rival"):
        s = stops[case]
        require(s["n"] == 96 and not any(s[k] for k in ("before", "after", "added", "new")), case)
    require(stops["center"]["n"] == 84 and not stops["center"]["new"], "missing row")
    for index in range(4):
        curve = load("curve"+str(index))
        t, p = (curve["arms"][k] for k in ("T", "P"))
        require(curve["n"] == 192, "curves")
        if index in (0, 3):
            def down(a):
                return a["down_gap"]+a["down_full"]
            require(down(p) <= down(t)-int(index == 3), "three levels")
        print(index, [(a["reverse"], a["point"], a["flat"], a["error"]) for a in (t, p)])
    for k in ("guard", "reserved"):
        for n, atlas in load(k).items():
            print(n, "static same", atlas["static"].get("same"))
            for kind, buckets in atlas["by_band"].items():
                aggregate = atlas["motion"][kind]
                require(sum(b["n"] for b in buckets.values()) == aggregate["n"], "pair count")
                for arm, values in aggregate["arms"].items():
                    for key, value in values.items():
                        parts = [(b["n"], b["arms"][arm][key]) for b in buckets.values()]
                        expected = (sum(v for _, v in parts) if isinstance(value, int) else
                                    sum(m*v for m, v in parts)/aggregate["n"])
                        require(abs(expected-value) <= 1e-9, "motion "+key)
                print(n, kind, "acted false_gap false_through worse",
                      *([a[f] for f in ("acted", "false_gap", "false_through", "worse")]
                        for a in aggregate["arms"].values()))
    proof = load("evidence")
    for n in ("rv10", "rv10w"):
        panels(n, proof[n])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path, default=Path(__file__).parent, nargs="?")
    cli.add_argument("--witnesses", type=Path, help="G8 readback parent, witnesses only")
    args = cli.parse_args()
    if args.witnesses:
        witnesses(args.witnesses)
    else:
        check(args.directory)
