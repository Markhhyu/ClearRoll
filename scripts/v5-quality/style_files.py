"""R-05 style handoff. Recheck a private desktop run offline.

The input is trusted local evidence. Never publish the report, paths or media.
The output contains only counts. No application or device APIs are used here.
"""
import argparse
from io import BytesIO
import json
from pathlib import Path

import numpy as np
from PIL import Image, JpegImagePlugin
import tifffile

from replay import unique


def require(condition, message):
    if not condition:
        raise ValueError(message)


def q8(image):
    return ((image.astype(np.uint32) + 128) // 257).astype(np.uint8)


def compare(a, b):
    require(a.shape == b.shape and a.dtype == b.dtype and a.ndim == 3
            and a.shape[2] == 3, "incompatible images")
    diff = np.abs(a.astype(np.int32) - b.astype(np.int32))
    return dict(pixels=int(np.any(diff, axis=2).sum()), peak=int(diff.max()),
                total=int(diff.sum()))


def payload(raw):
    require(raw[:2] == b"\xff\xd8" and raw[-2:] == b"\xff\xd9", "JPEG markers")
    pos = 2
    while raw[pos] == 255 and (224 <= raw[pos+1] <= 239 or raw[pos+1] == 254):
        length = int.from_bytes(raw[pos+2:pos+4], "big")
        require(2 <= length <= len(raw) - pos - 4, "JPEG segment")
        pos += 2 + length
    require(raw[pos:pos+2] == b"\xff\xdb", "JPEG tables")
    return raw[pos:]


def reencode(jpeg, ref, baseline):
    raw = payload(jpeg.read_bytes())
    result = {"payload_bytes": len(raw)}
    for quality in (95, 94):
        buf = BytesIO()
        Image.fromarray(baseline).save(buf, "JPEG", quality=quality, subsampling=0,
                                       progressive=False, optimize=False)
        same = payload(buf.getvalue()) == raw
        with Image.open(BytesIO(buf.getvalue())) as check:
            delta = compare(np.asarray(check), ref)
        require(same == (quality == 95) == (delta["pixels"] == 0), "JPEG control")
        result[str(quality)] = delta["pixels"]
    return result


def read_file(path, icc, jpeg):
    if jpeg:
        with Image.open(path) as image:
            require(image.format == "JPEG" and image.mode == "RGB"
                    and image.getexif().get(274, 1) == 1 and image.info.get("icc_profile") == icc
                    and JpegImagePlugin.get_sampling(image) == 0, "JPEG profile")
            return np.asarray(image)
    with tifffile.TiffFile(path) as t:
        page = t.pages[0]
        orientation = page.tags.get(274)
        require(len(t.pages) == 1 and page.compression == 1 and page.photometric == 2
                and page.samplesperpixel == 3 and (not orientation or orientation.value == 1)
                and page.tags[34675].value == icc, "TIFF profile")
        return page.asarray()


# Every output comes from the same target; all arms use manual 50D, PV1.
ARMS = {"T16": ("2393", .75), "T8": ("2393", .75), "J95": ("2393", .75),
        "H16": ("2393", .75), "U16": ("2393", 1.25), "W16": ("2393", 2),
        "K16": ("2383", .75), "R16": ("2393", .75)}


def frame(case):
    name = case["id"]
    paper, stops = ARMS[name]
    require(case["paper"] == "kodak_" + paper and case["stops"] == stops, "arm")
    saved = case["saved"]
    p = saved["raw"]["params"]
    require(saved["token"]["stamp"] == case["stamp"] and case["stamp"]
            and case["complete"] is True and case["sessionOK"] is True, "revision")
    require((p["filmStock"], p["printStock"], p["printBrightnessStops"],
             p["exposureBaselineEV"], p["exposureCompensationEV"], p["autoExposure"])
            == ("kodak_vision3_50d", case["paper"], stops, -.5, .5, False), "exposure")
    meta = case["c"]
    width, height = meta["w"], meta["h"]
    bits = 16 if name.endswith("16") else 8
    recipe = case["params"]
    require((width, height) == ((3514, 2344) if name == "H16" else (512, 342)), "size")
    require((recipe["id"], recipe["longEdge"], recipe["bitDepth"], recipe["colorSpace"],
             recipe["format"], recipe["quality"]) ==
            (name, width, bits, "sRGB", "jpeg" if name == "J95" else "tiff", 95), "recipe")
    for capture in (case["before2"], case["after"]):
        require(all(meta[k] == capture[k] for k in ("w", "h", "cs", "window", "stats")),
                "unstable layout")
    stats = meta["stats"]
    require(meta["cs"] == "srgb" and "sRGB" in stats and f"{width} × {height}" in stats
            and "→" not in stats and f"{bits} bit" in stats and
            ("JPEG" in stats) == (name == "J95"), "proof target")
    return height, width, bits


def verify(root, icc):
    require(len(icc) >= 128 and icc[36:40] == b"acsp", "missing reference profile")
    report = json.loads((root / "report.json").read_text(encoding="utf8"), object_pairs_hook=unique)
    cases = report["cases"]
    require(report.get("ok") is True and not report["errors"] and report["host"]["api"].lower() == "vulkan"
            and [case["id"] for case in cases] == list(ARMS), "incomplete batch")
    # Stamps have meaning within one desktop process only. The four initial
    # exports share a process, the controls are separate launches.
    require(all(case["saved"] == report["applied"] for case in cases[:4]), "wrong generation")
    require(report["patch"] == dict(filmStock="kodak_vision3_50d", printStock="kodak_2393",
                                   printBrightnessStops=.75), "projection")
    metrics = {}
    references = {}
    for case in cases:
        name = case["id"]
        h, w, depth = frame(case)
        rgba = np.fromfile(root / (name + ".rgba"), np.uint8).reshape(h, w, 4)
        require(np.all(rgba[:, :, 3] == 255), "alpha")
        proof = rgba[:, :, :3]
        path, = (root / name).iterdir()
        rgb = read_file(path, icc, name == "J95")
        require(rgb.shape == (h, w, 3) and np.ptp(rgb) > 0 and np.ptp(proof) > 0
                and rgb.dtype == (np.uint16 if depth == 16 else np.uint8), "image")
        target = q8(rgb) if depth == 16 else rgb
        diff = metrics[name] = compare(proof, target)
        if name == "J95":
            require(np.array_equal(proof, references["T8"]), "lossless reference")
            diff["encoded"] = reencode(path, rgb, references["T8"])
            diff["mean"] = diff["total"] / target.size
            diff["p99"] = int(np.quantile(np.abs(proof.astype(np.int16) - target), .99, method="higher"))
        else:
            require(diff["pixels"] == 0, "unexplained proof/file difference " + name)
        if name in ("T16", "T8"):
            references[name] = rgb
        if name == "T8":
            metrics["lossless_8"] = compare(q8(references["T16"]), rgb)
            require(metrics["lossless_8"]["pixels"] == 0, "different small lossless proofs")
        if name == "T16":
            faulty = target.copy()
            faulty[0, 0, 0] ^= 1
            require(compare(proof, faulty) == dict(pixels=1, peak=1, total=1), "missed one code")
            metrics["shift"] = compare(proof, np.roll(target, 1, axis=1))
            require(metrics["shift"]["pixels"] > 0, "missed shift")
        if name in ("U16", "W16", "K16", "R16"):
            diff["vs_correct_16"] = compare(references["T16"], rgb)
            diff["vs_correct_8"] = compare(q8(references["T16"]), proof)
            for key in ("vs_correct_16", "vs_correct_8"):
                require((diff[key]["pixels"] == 0) == (name == "R16"), "control " + name)
    return metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("icc", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.run, args.icc.read_bytes()), indent=2))
