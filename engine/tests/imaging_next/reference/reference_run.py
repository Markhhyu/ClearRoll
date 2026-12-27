"""Seal the independently generated old exposure, then compare to the fixed S baseline."""

import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "controls" / "spectral_base"))
import reference_exposure as rexp
import reference_table as tbl
import spectral_base as sb
import spectral_inputs as inp
import spectral_source as src

CAPTURE = "6e95f03df68a8e3a5325acba0cd7b777e0d5a875588572a6a6b711f6eb296a72"
HWC = (48, 64, 3)
LAYOUT = {
    "matrix": (3, 3),
    "table": (192, 192, 3),
    "raw": HWC,
    "after": HWC,
    "input": HWC,
    "rounded": HWC,
    "tc": (48, 64, 2),
    "brightness": (48, 64, 1),
}


def scene(baseline):
    from importlib.util import module_from_spec, spec_from_file_location

    name = Path(baseline) / "capture.py"
    src.pinned(name, src.CAPTURE_SHA256)
    spec = spec_from_file_location("pinned_b1", name)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    src.pinned(name, src.CAPTURE_SHA256)
    data = module.scene().tobytes()
    inp.require(
        sb.digest(data) == sb.SCENE_ID
        and sb.canonical(module.recipe("50d_2383")) == sb.canonical(sb.FIXED),
        "wrong source",
    )
    return data


def exclusive(path, buff):
    with path.open("xb") as stream:
        inp.require(stream.write(buff) == len(buff), "short write")


def generate(resources, baseline, folder):
    chart = scene(baseline)
    folder = Path(folder)
    folder.mkdir()
    table, matrix, metadata = tbl.build(resources)
    arrays, controls = rexp.generated(table, matrix, np.frombuffer(chart, "<f4").reshape(HWC))
    meta = {
        "scene": sb.digest(chart),
        "recipe": sb.RECIPE_ID,
        "constants": src.CONSTANTS,
        "profile": src.PROFILE,
        "axes": ["i", "j", "RGB"],
        "table": metadata,
        "inputs": controls,
        "files": {},
    }
    arrays.update(matrix=matrix, table=table)
    inp.require(set(arrays) == set(LAYOUT), "names")
    for key, dims in LAYOUT.items():
        a = arrays[key]
        inp.require(a.dtype.str == "<f8" and a.shape == dims and np.isfinite(a).all(), "precision")
        buff = a.tobytes()
        meta["files"][key] = sb.digest(buff)
        exclusive(folder / (key + ".f64"), buff)
    exclusive(folder / "scene.f32", chart)
    reg = sb.canonical(meta)
    exclusive(folder / "generated.json", reg)
    return {"generated": sb.digest(reg), "count": len(arrays)}


def read_b1(path):
    p = Path(path)
    sb.regular(p)
    index = sb.decode(src.pinned(p / "arrays.json", CAPTURE))
    inp.require(
        index["source"] == sb.SCENE_ID and index["recipe"] == sb.RECIPE_ID and index["order"] == sb.ORDER,
        "old identity",
    )
    allowed = {"scene.f32", "arrays.json"}
    data = {}
    for i, (role, items) in enumerate(zip(sb.ORDER, index["branches"], strict=True), 1):
        for name, expected in items.items():
            filename = f"{i:02}-{role}-{name}"
            sb.regular(p / filename)
            allowed.add(filename)
            buff = src.pinned(p / filename, expected)
            if name in data:
                inp.require(data[name] == buff, "old mismatch")
            data[name] = buff
    inp.require(len(allowed) == 84 and {v.name for v in p.iterdir()} == allowed, "old batch")
    data["scene.f32"] = src.pinned(p / "scene.f32", sb.SCENE_ID)
    return data


def read_generated(path, external):
    p = Path(path)
    sb.regular(p)
    names = {k + ".f64" for k in LAYOUT} | {"scene.f32", "generated.json"}
    inp.require({v.name for v in p.iterdir()} == names, "unregistered")
    for name in names:
        sb.regular(p / name)
        inp.require((p / name).is_file(), "ordinary")
    reg = sb.decode(src.pinned(p / "generated.json", external))
    sb.fields(
        reg,
        {
            "scene": sb.SCENE_ID,
            "recipe": sb.RECIPE_ID,
            "profile": src.PROFILE,
            "constants": src.CONSTANTS,
            "axes": ["i", "j", "RGB"],
        },
    )
    inp.require(set(reg["files"]) == set(LAYOUT), "registry")
    data = {
        k: sb.numeric(src.pinned(p / (k + ".f64"), reg["files"][k]), k + ".f64", dims)
        for k, dims in LAYOUT.items()
    }
    chart = src.pinned(p / "scene.f32", sb.SCENE_ID)
    img = np.frombuffer(chart, "<f4").reshape(HWC)
    rebuilt, controls = rexp.generated(data["table"], data["matrix"], img)
    for k, v in rebuilt.items():
        inp.require(data[k].tobytes() == v.tobytes(), "derived " + k)
    inp.require(sb.canonical(controls) == sb.canonical(reg["inputs"]), "controls")
    return data, img, reg


def compare(folder, external, numeric):
    values, img, reg = read_generated(folder, external)
    previous = read_b1(numeric)
    inp.require(img.tobytes() == previous["scene.f32"], "chart")
    report = {
        "generated": external,
        "basis": CAPTURE,
        "table": reg["table"],
        "inputs": reg["inputs"],
        "same": False,
    }
    for k, record in (("table", "lut.f64"), ("matrix", "matrix.f64")):
        diff = tbl.compare(values[k], sb.numeric(previous[record], record, values[k].shape), k)
        report[k + "_diff"] = diff
        if diff["outside"] or diff["upload_diff"]:
            report["stop"] = k
            return report
    grey = inp.grey(values["matrix"], values["table"])
    orig = np.frombuffer(previous["grey_exposure.f64"], "<f8")
    report["grey_max"] = float(np.max(abs(grey - orig)))
    if np.any(abs(grey - orig) > 2e-12 * (1 + abs(orig))):
        report["stop"] = "grey_exposure"
        return report
    old = previous["film_scale_and_expose.f32"]
    inp.require(all(previous[stage + ".f32"] == old for stage in sb.STAGES[:4]), "old exposure")
    reference = sb.numeric(old, "film.f32", HWC)
    groups = rexp.regions(img)
    for k in ("input", "rounded"):
        report[k] = {name: rexp.stats(values[k], reference, mask) for name, mask in groups.items()}
    if report["input"]["all"]["outside"]:
        first = tuple(map(int, np.argwhere(np.abs(values["input"] - reference) > 3e-5)[0]))
        report["first_y_x_channel"] = list(first)
        report["stop"] = "layer exposure"
    else:
        report["same"] = True
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    s = p.add_subparsers(dest="action", required=True)
    for task, fields in (("generate", "resources baseline folder"), ("compare", "folder external numeric")):
        q = s.add_parser(task)
        for name in fields.split():
            q.add_argument(name)
    ns = vars(p.parse_args())
    action = ns.pop("action")
    out = {"generate": generate, "compare": compare}[action](**ns)
    print(sb.canonical(out).decode())
    return int(not out.get("same", True))


if __name__ == "__main__":
    sys.exit(main())
