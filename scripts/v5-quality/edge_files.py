"""Check the two edge / EDR cases from one trusted, local R-05 desktop run."""
import argparse
import json
from pathlib import Path

import numpy as np

from style_files import compare, q8, read_file, reencode, require, unique


ORDER = ("XA16", "A16", "A8", "AJ95", "N16", "R16",
         "XB16", "B16", "B8", "BJ95", "O16", "S16")


def edge_diff(reference, candidate):
    """Split the outer fifth and central 60% on each axis, in output coordinates."""
    result = compare(reference, candidate)
    h, w = reference.shape[:2]
    ys, xs = slice(h // 5, h - h // 5), slice(w // 5, w - w // 5)
    core = compare(reference[ys, xs], candidate[ys, xs])
    return dict(**result, core=core["pixels"], core_peak=core["peak"],
                outer=result["pixels"] - core["pixels"])


def capture(root, case, icc):
    name = case["id"]
    meta = case["c"]
    w, h = meta["w"], meta["h"]
    jpg = name.endswith("J95")
    depth = 16 if name.endswith("16") else 8
    params = case["params"]
    stats = meta["stats"]
    require((params["id"], params["format"], params["bitDepth"], params["colorSpace"],
             params["longEdge"], params["quality"], params["instantFrame"]) ==
            (name, "jpeg" if jpg else "tiff", depth, "sRGB", 1024, 95, False), "export")
    require(meta["cs"] == "srgb" and "sRGB" in stats and "→" not in stats
            and f"{w} × {h}" in stats and f"{depth} bit" in stats
            and ("JPEG" in stats) == jpg and max(w, h) == 1024 and min(w, h) > 100, "proof")
    require(case["complete"] is True and case["sessionOK"] is True, "unfinished")
    rgba = np.fromfile(root / (name + ".rgba"), np.uint8).reshape(h, w, 4)
    require(np.all(rgba[:, :, 3] == 255), "alpha")
    for step, extension in [("before2", ".second"), ("after", ".after")]:
        require(all(meta[k] == case[step][k] for k in ("w", "h", "cs", "stats", "window")),
                "unstable proof settings")
        require(np.array_equal(rgba.ravel(), np.fromfile(root / (name + extension), np.uint8)),
                "unstable proof pixels")
    path, = (root / name).iterdir()
    rgb = read_file(path, icc, jpg)
    require(rgb.dtype == (np.uint16 if depth == 16 else np.uint8)
            and rgb.shape == (h, w, 3) and np.ptp(rgb) > 0, "file")
    return rgba[:, :, :3], rgb


def verify(root, icc, parity=False):
    data = json.loads((root / "report.json").read_text(encoding="utf8"), object_pairs_hook=unique)
    order = ("A16", "N16", "R16") if parity else ORDER
    require(data["ok"] is True and data["errors"] == [] and data["host"]["api"].lower() == "vulkan"
            and tuple(c["id"] for c in data["cases"]) == order, "batch")
    require(icc[36:40] == b"acsp" and len(icc) >= 128, "profile")
    files, metrics = {}, {}
    for i, case in enumerate(data["cases"]):
        name = case["id"]
        group = "A" if i < 6 else "B"
        number = (13 if parity else 28) if name == "N16" else 12
        params = case["saved"]["raw"]["params"]
        require(params["filmEdge"]["frameNumber"] == number
                and params["filmEdge"]["active"] is True
                and params["extendedDynamicRange"] is (group == "B" and name != "O16"),
                "control assignment " + name)
        proof, file = capture(root, case, icc)
        files[name] = file
        shown = q8(file) if file.dtype == np.uint16 else file
        diff = compare(proof, shown)
        metrics[name] = dict(**diff, width=file.shape[1], height=file.shape[0])
        if name.endswith("J95"):
            tiff = files[group + "8"]
            require(np.array_equal(proof, tiff), "pre-compression reference")
            jpeg, = (root / name).iterdir()
            metrics[name]["encoded"] = reencode(jpeg, file, tiff)
            metrics[name]["mae"] = diff["total"] / file.size
        else:
            require(diff["pixels"] == 0, f"proof/file {name}")
        if name == group + "8":
            require(np.array_equal(q8(files[group + "16"]), file), "lossless depth")
    arms = [("A", "N16", "R16")]
    if not parity:
        arms.append(("B", "O16", "S16"))
    for group, changed, restored in arms:
        ref = files[group + "16"]
        controls = [changed, restored] if parity else ["X" + group + "16", changed, restored]
        for name in controls:
            delta = edge_diff(ref, files[name])
            if name == changed and delta["pixels"]:
                metrics[name]["display_change"] = edge_diff(q8(ref), q8(files[name]))
                y, x = np.nonzero(np.any(ref != files[name], axis=2))
                delta["bounds_xy_inclusive"] = [int(x.min()), int(y.min()), int(x.max()), int(y.max())]
            metrics[name]["vs_applied"] = delta
            if name == restored:
                require(delta["pixels"] == 0, "restore " + name)
            elif name.startswith("X"):
                require(delta["pixels"] > 0, "style " + name)
        region = "outer" if group == "A" else "core"
        responded = metrics[changed]["vs_applied"][region] > 0
        metrics[changed]["response"] = "observed" if responded else "NOT OBSERVED"
        # The original 12 -> 28 comparison did not establish sensitivity.
        # Preserve that failure explicitly, and check the odd-number run separately.
        if parity or group == "B":
            require(responded, "missing response " + changed)
        else:
            require(metrics[changed]["vs_applied"]["pixels"] == 0,
                    "same-parity result changed; re-evaluate the original control")
    return metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("icc", type=Path)
    parser.add_argument("--parity", action="store_true", help="separate 12, 13, 12 run only")
    args = parser.parse_args()
    print(json.dumps(verify(args.run, args.icc.read_bytes(), args.parity), indent=2))
