#!/usr/bin/env python3
"""WP-3J: check PV2 straightening, export reduction and HDR registration."""
import argparse
from importlib import import_module
import json
import math
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

import numpy as np

# The second case combines straightening with a clockwise quarter turn.
CASES = ((7.25, 0, 1537), (-13.5, 1, 1024))


def fit(width, height, edge):
    if not edge or edge >= max(width, height):
        return width, height
    scale = edge / max(width, height)
    return tuple(max(1, math.floor(n * scale + 0.5)) for n in (width, height))


def capture_frame(args, source, folder, original, case, stage):
    from hdr_alignment import crop_box, recipe
    from host_hdr_feasibility import isolated_host
    from host_proof import good

    angle, turns, edge = case
    _, _, w, h = crop_box(*original)
    edge = 0 if stage == "rotated" else edge
    size = fit(h, w, edge) if turns else fit(w, h, edge)
    edits = recipe(*original, masks=stage in ("stock", "masked"))
    edits["geometry"].update(angle=angle, quarterTurns=turns)
    probe = stage != "stock"
    folder.mkdir()
    dest = folder / "base.jpg"
    with isolated_host(args.probe if probe else args.host, args.resources, folder, capture=probe) as host:
        hello, _ = good(host, "hello")
        params = dict(grain_active=False, glare_active=False, halation_active=False, auto_exposure=False,
                      film_stock="kodak_portra_400", print_stock="kodak_portra_endura")
        opened, _ = good(host, "open", dict(path=str(source), process_version=2, params=params,
                                            decode={"raw_mode": "headroom"}))
        assert (opened["width"], opened["height"]) == original and opened["kind"] == "raw"
        sid = opened["session"]
        result, _ = good(host, "export_frame", dict(session=sid, path=str(dest), source_path=str(source),
                                                   process_version=2, params=params, format="jpeg",
                                                   quality=98, color_space="sRGB", long_edge=edge, **edits))
        assert (result["width"], result["height"]) == size
        assert result["exif_copied"] and result["bytes"] == dest.stat().st_size
        good(host, "close", {"session": sid})
        good(host, "shutdown")
        assert host.p.wait(timeout=20) == 0
    plane = folder / "pre-gamut.rgb32f"
    if probe:
        assert plane.stat().st_size == size[0] * size[1] * 12
    else:
        assert not plane.exists()
    return hello["backend"]["device_name"], size


def capture_set(args, root):
    from hdr_alignment import capture, digest

    before = digest(args.raw)
    source = root / ("input" + args.raw.suffix)
    shutil.copyfile(args.raw, source)
    device, original = capture(args, source, root, "original")
    cases = []
    for index, case in enumerate(CASES):
        folder = root / str(index)
        folder.mkdir()
        frames = {name: capture_frame(args, source, folder / name, original, case, name)
                  for name in ("rotated", "scaled", "masked", "stock")}
        assert all(frame[0] == device for frame in frames.values())
        assert frames["stock"] == frames["masked"] == frames["scaled"]
        assert frames["rotated"][1] != frames["scaled"][1], "choose a larger input"
        assert digest(folder / "stock/base.jpg") == digest(folder / "masked/base.jpg")
        assert digest(folder / "scaled/base.jpg") != digest(folder / "masked/base.jpg")
        cases.append(dict(angle=case[0], turns=case[1], rotated=frames["rotated"][1],
                          output=frames["scaled"][1], identical_sdr=True))
    assert digest(args.raw) == before == digest(source)
    return dict(device=device, original=original, cases=cases)


def straighten(source, box, degrees, turns):
    """Inverse-map pixel centres in source-pixel units, then apply the exact quarter turn."""
    x, y, w, h = box
    theta = math.radians(degrees)
    c, s = math.cos(theta), math.sin(theta)
    cx, cy = x + (w - 1) / 2, y + (h - 1) / 2
    u = np.arange(w) - (w - 1) / 2
    result = np.empty((h, w, 3), dtype=np.float32)
    for start in range(0, h, 64):
        end = min(start + 64, h)
        v = (np.arange(start, end) - (h - 1) / 2)[:, None]
        px = np.clip(cx + c * u - s * v, 0, source.shape[1] - 1)
        py = np.clip(cy + s * u + c * v, 0, source.shape[0] - 1)
        ix, iy = px.astype(np.intp), py.astype(np.intp)
        jx, jy = np.minimum(ix + 1, source.shape[1] - 1), np.minimum(iy + 1, source.shape[0] - 1)
        dx, dy = (px - ix)[..., None], (py - iy)[..., None]
        top = (1 - dx) * source[iy, ix] + dx * source[iy, jx]
        bottom = (1 - dx) * source[jy, ix] + dx * source[jy, jx]
        result[start:end] = (1 - dy) * top + dy * bottom
    return np.rot90(result, -turns)


def reduce_axis(image, count):
    """Float64 normalized Lanczos3 reference on axis 0, with clipped edge support."""
    size = image.shape[0]
    if size == count:
        return image
    ratio = size / count
    centres = (np.arange(count) + 0.5) * ratio - 0.5
    output = np.empty((count, *image.shape[1:]), dtype=np.float32)
    for row, centre in enumerate(centres):
        first = max(0, math.ceil(centre - 3 * ratio))
        last = min(size, math.floor(centre + 3 * ratio) + 1)
        distances = (np.arange(first, last) - centre) / ratio
        weights = np.sinc(distances) * np.sinc(distances / 3)
        output[row] = np.einsum("i,ijk->jk", weights / weights.sum(), image[first:last])
    return output


def reduce_print(image, size):
    width, height = size
    horizontal = reduce_axis(image.swapaxes(0, 1), width).swapaxes(0, 1)
    return reduce_axis(horizontal, height)


def half_pixel_errors(target, codes, render):
    """Move just the gain map by half a pixel in each direction, excluding the border."""
    h, w = target.shape[:2]
    if h < 3 or w < 3 or codes.shape != target.shape:
        raise ValueError("incompatible gain-map dimensions")
    offsets = {"centre": (0, 0), "left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}
    totals = dict.fromkeys(offsets, 0.0)
    for start in range(1, h - 1, 128):
        end = min(start + 128, h - 1)
        expected = np.clip(target[start:end, 1:-1], 0, 4)
        centre = codes[start:end, 1:-1].astype(np.float32)
        for name, (dx, dy) in offsets.items():
            neighbour = codes[start+dy:end+dy, 1+dx:w-1+dx]
            shifted = (centre + neighbour) * 0.5
            error = np.abs(render(start, end, shifted) - expected)
            totals[name] += float(error.sum(dtype=np.float64))
    scores = {k: v / ((h - 2) * (w - 2) * 3) for k, v in totals.items()}
    if not all(scores["centre"] < v for k, v in scores.items() if k != "centre"):
        raise ValueError(f"inconclusive half-pixel registration: {scores}")
    return scores


def check_gain(path, target):
    from PIL import Image
    from hdr_readback import linear_base, read_profile, reconstruct

    with Image.open(path) as base, Image.open(path) as gain:
        info, encoding = read_profile(base, gain)
        assert encoding == "RGB" and info.weight(4) == 1
        linear = linear_base(np.asarray(base))

        def render(start, end, codes):
            return reconstruct(linear[start:end, 1:-1], codes, info, 1.0)

        return half_pixel_errors(target, np.asarray(gain), render)


def read_frame(folder, size):
    w, h = size
    return np.memmap(folder / "pre-gamut.rgb32f", mode="r", shape=(h, w, 3), dtype="<f4")


def differences(expected, actual):
    if expected.shape != actual.shape:
        raise ValueError("unexpected print dimensions")
    error = np.abs(expected - actual)
    if not np.isfinite(error).all():
        raise ValueError("non-finite print")
    return dict(mae=float(error.mean(dtype=np.float64)), maximum=float(error.max()))


def check_stages(original, folder, case):
    from hdr_alignment import crop_box, expected_gain

    rotated = read_frame(folder / "rotated", case["rotated"])
    box = crop_box(original.shape[1], original.shape[0])
    case["angle_error"] = differences(straighten(original, box, case["angle"], case["turns"]), rotated)
    scaled = read_frame(folder / "scaled", case["output"])
    case["scale_error"] = differences(reduce_print(rotated, case["output"]), scaled)
    w, h = case["output"]
    gain = expected_gain(w, h, 0, h)
    masked = read_frame(folder / "masked", case["output"])
    case["mask_error"] = differences(scaled * gain[..., None], masked)
    return masked


def evaluate(app, root, metrics):
    from host_hdr_full import compare, intents

    original = read_frame(root / "original", metrics["original"])
    for index, case in enumerate(metrics["cases"]):
        folder = root / str(index)
        masked = check_stages(original, folder, case)
        if (case["angle_error"]["mae"] > 1e-4 or case["scale_error"]["maximum"] > 1e-4
                or case["mask_error"]["maximum"] > 1e-4):
            raise ValueError(f"PV2 print mismatch: {case}")
        dest = folder / "masked"
        case["target"], boundary = intents(dest, masked, [95])
        case["hdr"] = compare(app, dest, masked, boundary, 95)
        case["half_pixel"] = check_gain(dest / "candidate-95.jpg", masked)
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("host", "probe", "resources", "uhdr", "raw"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "win32" or not __debug__:
        parser.error("use Windows CPython with assertions enabled for the host experiment")
    for key, path in vars(args).items():
        setattr(args, key, path.resolve(strict=True))
    if args.host.samefile(args.probe) or "CLEARROLL_TEST_HDR_CAPTURE" in os.environ:
        parser.error("use distinct hosts and leave CLEARROLL_TEST_HDR_CAPTURE unset")
    sys.path.append(str(Path(__file__).resolve().parents[1] / "engine" / "tests"))
    try:
        for module in ("hdr_alignment", "hdr_readback", "host_hdr_full"):
            import_module(module)
    except ImportError as exc:
        parser.error(f"{exc}. Check PYTHONPATH and the dependencies of PRs #211, #215 and #218")
    with TemporaryDirectory(prefix="clearroll-hdr-resample-") as tmp:
        root = Path(tmp)
        metrics = evaluate(args.uhdr, root, capture_set(args, root))
    print(json.dumps(metrics, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
