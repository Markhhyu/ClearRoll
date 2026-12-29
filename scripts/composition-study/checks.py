"""Stop at the first unexpected observation. Use same-target references only."""
import sys

import numpy as np

from prepare import HERE, digest, require
import canvas

sys.path.insert(0, str(HERE.parents[1] / "engine/tests/imaging_next/baseline"))
import composition as original

GRID = dict(film_stock="kodak_vision3_50d", print_stock="kodak_2393", grain_active=False,
            glare_active=False, halation_active=False, auto_exposure=False, overscan_active=True,
            overscan_format="135", overscan_frame_seed=7, overscan_camera_seed=3)
LAYER = dict(kind="brush", ev=1.5, strokes=[dict(points=[[.22, .28], [.26, .30]],
                                               radius=.08, feather=.35)])
TARGETS = {"A": 0, "F": 1, "P": 2, "B": 0}


def delta(a, b):
    require(a.shape == b.shape and a.dtype == b.dtype, "layout")
    diff = np.abs(a[:, :, :3].astype(np.float64) - b[:, :, :3])
    ys, xs = np.where(diff.any(axis=2))
    y, x, channel = map(int, np.unravel_index(diff.argmax(), diff.shape))
    return dict(pixels=int(xs.size), components=int(np.count_nonzero(diff)),
                max=float(diff.max()), mean=float(diff.mean()), p95=float(np.percentile(diff, 95)),
                worst=[x, y, channel] if xs.size else None,
                box=list(map(int, [xs.min(), ys.min(), xs.max(), ys.max()])) if xs.size else None)


def frame(arm, name, target, args, reply, raw):
    image = reply["image"]
    optical = reply["optical_dodge_burn"]
    linear = name.startswith("grid")
    active = not (name.startswith("blank") or name == "gridBlank")
    require(reply["generation"] == args["generation"] and reply["process_version"] == 2,
            "version or generation")
    if linear:
        entry = canvas.frame(args, reply, raw) if active else None
        require(image["format"] == "rgb32f" and image["linear"] is True
                and image["color_space"] == "ProPhoto RGB", "linear format")
        shape = (334, 309)
        width, height = shape
        dtype, channels = "<f4", 3
        need = (320, round(320 * height / width))
        if name == "grid0" and arm != "G":
            need = (320, 214)
        upload = name in ("grid0", "gridRef") or (name == "grid1" and arm != "G")
        hit = active and not upload
        if entry:
            require(tuple(entry["expected"]) == (320, 296), "canvas ratio")
    else:
        require(image["geometry"] == args["geometry"] == original.STATES[TARGETS[target]]
                and image["format"] == "rgba16" and image["color_space"] == "sRGB"
                and reply["tier"] == "live", "preview geometry or format")
        shape = need = (320, 240)
        width, height, dtype, channels = 192, 144, "<u2", 4
        upload = active and name not in ("flip1", "flip2", "flip3", "pan1", "pan2", "pan3", "repeatB")
        hit = name in ("flip1", "pan1", "repeatB") or (
            name in ("flip2", "flip3", "pan2", "pan3") and arm != "C")
    require((image["source_width"], image["source_height"]) == shape
            and (image["width"], image["height"]) == (width, height)
            and image["row_bytes"] == width * channels * np.dtype(dtype).itemsize
            and len(raw) == height * image["row_bytes"], (name, image, len(raw)))
    if not active:
        need = (0, 0)
    require(optical["active"] is active and optical["uploaded"] is upload
            and reply["print_cached"] is hit and (optical["width"], optical["height"]) == need
            and optical["bytes"] == 4 * need[0] * need[1] and optical["ms"] >= 0
            and (upload or optical["ms"] == 0), (name, optical, reply["print_cached"]))
    data = np.frombuffer(raw, dtype).reshape(height, width, channels)
    require(np.isfinite(data).all() and np.ptp(data[:, :, :3]) > 0, "nonfinite or empty")
    if not linear:
        require(np.all(data[:, :, 3] == 65535), "alpha")
    return data


class Trial:
    def __init__(self, arm, baseline):
        self.arm, self.baseline = arm, baseline
        self.frames, self.results, self.hashes = {}, {}, {}

    def check(self, name, target, args, reply, raw):
        data = frame(self.arm, name, target, args, reply, raw)
        self.frames[name] = data
        self.hashes[name] = digest(raw)
        changed = (self.arm == "C" and name in ("flip2", "pan2")) or (
            self.arm == "G" and name == "grid0")
        if self.baseline:
            require((self.baseline[name] != self.hashes[name]) == changed, (name, "cross-arm drift"))
        if name.startswith("grid"):
            self.grid(name, data)
        elif target == "B":
            if name == "coldB":
                require(raw != self.frames["coldA"].tobytes(), "same pictures")
            else:
                require(raw == self.frames["coldB"].tobytes(), "replacement frame")
        elif not name.startswith("blank"):
            self.preview(name, target, data)

    def preview(self, name, target, data):
        impact = original.stroke(data, self.frames["blank" + target])
        center = impact["center"]
        diff = delta(data, self.frames["cold" + target])
        stale = name in ("flip2", "pan2") and self.arm != "C"
        print(self.arm, name, impact, diff)
        require(bool(diff["pixels"]) == stale, "wrong hot/cold signature")
        if not stale:
            require(original.on_target(center) and impact["far"] == 0, "incorrect brush")
        elif target == "F":
            require(original.on_target(center, 0.76), "wrong flip direction")
        else:
            require(center and center[0] < .03 and abs(center[1] - (.29 - 24/144)) <= .03,
                    "wrong translation")
        self.results[name] = dict(impact=impact, delta=diff)

    def grid(self, name, data):
        if name in ("grid2", "gridRef"):
            require(data.tobytes() == self.frames["grid1"].tobytes(), "unstable grid")
        if name == "grid1":
            diff = delta(self.frames["grid0"], data)
            print(self.arm, name, diff)
            require(bool(diff["pixels"]) == (self.arm != "G"), "first-frame discrimination")
            if diff["pixels"]:
                ys, xs = np.nonzero((self.frames["grid0"] != data).any(axis=2))
                radius = np.hypot((xs + .5) / 334 - .24, (ys + .5) / 309 - .29)
                require(radius.max() <= .20, "grid region")
            self.results["grid"] = diff
        if name == "gridRef":
            diff = delta(data, self.frames["gridBlank"])
            require(diff["pixels"] > 0, "invisible stroke")
            self.results["gridImpact"] = diff
