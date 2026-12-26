"""One-variable 50D exposure comparisons, offline FP64. No spectral table is distributed."""

import hashlib
from pathlib import Path

import numpy as np
import spectral_cases as fixtures
import spectral_simple as simple
from spectral_io import MODELS, MODES, NAMES, SHAPES, hp1, predict_inputs, scalar_check

# S1 modules are resolved by spectral_io against the checkout. Keep these imports after it.
# isort: split
import reference_exposure as rexp
import reference_table as table
from spectral_inputs import close, material, require, unpack, xy
from spectral_source import CONSTANTS, pinned

# S1 independent CPU table. Do not compare host FP64 to these byte for byte.
S1 = {
    "matrix": "1341caa008985926ddec2696fb5649ac6930d949c45608092cf35b966e66b5ab",
    "table": "fbc5bbfd89e40bb55a01a6a9caf3790f44a7d07eb177724d99b02be7be72755b",
}
OBSERVER = "67353d5763477a0c39ea061f37b46c4c7bfc768f963aebd151ec0830f62903a1"


def fp(a):
    return hashlib.sha256(a.astype("<f8", copy=False).tobytes(order="C")).hexdigest()


def assemble(folder, external):
    folder = Path(folder)
    old = material(folder)
    pack = unpack(pinned(folder / "spektrafilm_constants.bin", CONSTANTS))
    observer = pack["colour/cmfs_1931_2deg"].astype(np.float64)
    require(fp(observer) == OBSERVER, "S1 XYZ observer")
    lamps = {k: pack["colour/sd_illuminant/" + k].astype(np.float64) for k in ("D55", "D65", "A")}
    lamps.update(fixtures.lights())
    lamps["HP1"] = hp1(external)
    require(tuple(lamps) == NAMES, "lamp order")
    forward = old["matrix"]
    bank = pack["hanatos/spectra_lut"]
    require(bank.shape == (192, 192, 81) and bank.dtype.str == "<f2", "basis")
    origin = xy(old["light"], observer)
    uv = table.square(table.mapped(table.grid(192), origin, table.band_locus(observer)))
    raw = table.accumulate(bank, old["weights"])
    base = table.interpolate(raw, uv)
    require(fp(base) == S1["table"] and fp(forward) == S1["matrix"], "S1 reproduction")
    unwindowed = table.accumulate(bank, old["sensitivity"])
    h = {"H": base, "N": table.interpolate(unwindowed, uv), "H0": raw, "N0": unwindowed}
    # Fix both simple maps before computing any study surface.
    fits = {}
    for light, key in (("D55", "L"), ("D65", "L65")):
        training = simple.templates()
        result = predict_inputs(training, lamps[light], observer, old["sensitivity"], pack)
        scalar_check(training, lamps[light], observer, old["sensitivity"], result)
        fits[key] = simple.fit(result["rgb"], result["target"])
    require(tuple(h) + tuple(fits) == MODELS, "arm order")
    require(
        len(set(map(fp, h.values()))) == len(h) and fp(fits["L"]) != fp(fits["L65"]),
        "uninformative control",
    )
    return old, pack, observer, lamps, h, fits


def apply(rgb, matrix, h, fits):
    white = rexp.exposure(h["H"], matrix, np.ones((1, 3)))[0]
    require(np.min(white) > 0, "old white")
    prediction = [rexp.exposure(a, matrix, rgb) for a in h.values()]
    prediction.extend((rgb @ f.T) * white for f in fits.values())
    raw = np.stack(prediction)
    require(np.isfinite(raw).all() and raw.shape == (6, len(rgb), 3), "exposure shape")
    return raw


def attribution(rgb, matrix):
    coords, brightness, _ = rexp.project(rgb, matrix)
    return {
        "negative": (rgb < 0).sum(axis=1),
        "over_one": (rgb > 1).sum(axis=1),
        "nonpositive_sum": (brightness[:, 0] <= 0),
        "edge": np.any((coords == 0) | (coords == 1), axis=1),
    }


def observation(matrix, h, fits):
    grey = np.repeat(np.array([0, 1e-3, 0.0184, 0.184, 0.5, 1, 4])[:, None], 3, axis=1)
    rgbs = np.array([np.roll([v, 0.184, 0.184], i) for v in (-0.05, 2) for i in range(3)])
    controls = np.concatenate((grey, rgbs))
    raw = apply(controls, matrix, h, fits)
    require((raw[:, 0] == 0).all() and (raw[:, 5] > 0).all(), "black and white")
    close(raw[:, : len(grey)], grey[None, ...] * raw[:, 5:6], "neutral homogeneity")
    return {"inputs": controls, "raw": raw, **attribution(controls, matrix)}


def invisible(old, pack, observer, h, fits):
    e = old["light"]
    r = simple.pair(e, observer)
    val = predict_inputs(r, e, observer, old["sensitivity"], pack)
    scalar_check(r, e, observer, old["sensitivity"], val)
    function = simple.sensor()
    camera = (r * e) @ function / (e @ function)
    xyz = val["absolute"][:, 3:] / val["white"][3:]
    a = apply(val["rgb"], old["matrix"], h, fits)
    for name, obs in (("camera", camera), ("XYZ", xyz)):
        require(np.max(np.abs(obs[0] - obs[1])) <= 2e-12, name)
    close(val["rgb"][0], val["rgb"][1], "same RGB")
    close(a[:, 0], a[:, 1], "same predictions")
    gap = np.abs(np.diff(val["target"], axis=0)[0])
    require(np.max(gap) > 1e-6, "no metamer witness")
    return {
        "camera": camera,
        "XYZ": xyz,
        "raw": a,
        "rgb": val["rgb"],
        "target": val["target"],
        "delta": gap,
    }


def confirm_input(old, pack, observer, lamps):
    controls = fixtures.surfaces()
    require(tuple(controls) == SHAPES and all(v.shape == (4, 81) for v in controls.values()), "group order")
    original = np.vstack(tuple(controls.values()))
    training = {fp(v) for v in simple.templates()}
    require(
        len({fp(v) for v in original}) == 32 and not training.intersection(map(fp, original)), "duplicate"
    )
    # The window recovers a white response. A non-neutral set must still expose the mismatch.
    lamp = lamps["D55"]
    truth = predict_inputs(original, lamp, observer, old["sensitivity"], pack)
    filtered = old["weights"] * old["light"][:, None]
    white = 5 * filtered.sum(axis=0)
    close(truth["white"][:3], white, "D55 optical white")
    gap = np.abs(truth["target"] - (5 * original @ filtered) / white)
    require(np.max(gap) > 1e-6, "uninformative optical contrast")
    return original, float(gap.max())


def collect(folder, external):
    old, pack, observer, lamps, h, fits = assemble(folder, external)
    matrix = old["matrix"]
    controls = observation(matrix, h, fits)
    pair = invisible(old, pack, observer, h, fits)
    original, contrast = confirm_input(old, pack, observer, lamps)
    actual = []
    origin = {"probe": fp(controls["raw"])}
    for mode in MODES:
        curves = fixtures.extend(original, mode)
        for lamp_name, lamp in lamps.items():
            item = predict_inputs(curves, lamp, observer, old["sensitivity"], pack)
            scalar_check(curves, lamp, observer, old["sensitivity"], item)
            rgb = item["rgb"]
            estimates = apply(rgb, matrix, h, fits)
            close(apply(4 * rgb, matrix, h, fits), 4 * estimates, "highlights")
            origin[mode + "/" + lamp_name] = {
                "layers": {k: fp(v) for k, v in zip(MODELS, estimates, strict=True)},
                "input": {
                    k: fp(np.asarray(item[k]))
                    for k in ("white", "absolute", "rgb", "target", "inverse_white", "condition")
                },
            }
            actual.append({**item, **attribution(rgb, matrix), "raw": estimates})
    # Per-condition first, then arm, surface and layer. Always keep raw numbers.
    combined = {
        k: np.stack([v[k] for v in actual]).reshape(len(MODES), len(NAMES), *np.shape(x))
        for k, x in actual[0].items()
    }
    require(
        combined["raw"].shape == (3, 7, 6, 32, 3) and combined["target"].shape == (3, 7, 32, 3),
        "full series",
    )
    anchors = controls["raw"][:, 5]
    require(
        np.array_equal(np.broadcast_to(combined["white"][:1], (3, 7, 6)), combined["white"]),
        "reference white drift",
    )
    combined["frozen"] = combined["raw"] / anchors[0]
    combined["own"] = combined["raw"] / anchors[None, None, :, None, :]
    for label, group in (("probe", controls), ("metamer", pair)):
        combined.update({label + "_" + key: value for key, value in group.items()})
    combined.update(fits)
    combined["window_control"] = np.array([contrast])
    return combined, origin
