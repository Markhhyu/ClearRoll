"""Fixed CPU histories and synthetic derivatives. All output lives outside Git."""
from __future__ import annotations

import copy
import hashlib
from pathlib import Path
import shutil
import sys

HERE = Path(__file__).resolve().parent
TESTS = HERE.parents[2] / "tests/imaging_next"
sys.path[:0] = [str(HERE.parent / "white_open"), str(TESTS / "controls/material_cache")]
from route import MAIN, PACK, PAYLOADS, STOCKS, VERSIONS, digest, load, local, need, regular, save
from frame_wire import PARAMS

RESOURCE_SHA = "e7d3bf05d311f9e9800a05797fb1ed791f68f2034b1313e455130a8b93feb599"
OLD_TABLES = {
    "A": "a3e85feb807827a4b3c73c1ccf6fe8b137b670e6375bb29caa57b254462010d1",
    "B": "cdc6c478f3f8a95d70511cea01e8ae8bc25af19939e2c33e68c051a9a1fa1e84",
}
OLD_SENSITIVITY = "80f222cf8d87f8f93ba9ffd387ac4c3685868024fc42018469484efe19c8978c"
HISTORIES = ("OA", "OB", "WAOA", "WBOB", "WAOBOA", "WBOAOB", "WAWBOBOA", "WBWAOAOB")
ALIAS = (("T", "Incandescent"), ("K75P", "Kinoton 75P"), ("BB3400", "BB3400.0"),
         (None, "D55"), ("TH-KG3", "TH-KG3-L"))
LIGHTS = dict(A="D55", B="D65", C="D50", D="D75", E="E", Z="D99")
WINDOW = "hanatos2025_adaptation_window_params"
SURFACE = "hanatos2025_adaptation_surface_params"


def root(letter):
    return f"packs/{PACK}/{VERSIONS[letter][0]}/files"


def schedule():
    cases = []

    def append(name, group, sequence, mode="normal", named=False, alias=None):
        steps = []
        for offset in range(0, len(sequence), 2):
            token = sequence[offset:offset+2]
            role, letter = token
            white = LIGHTS.get(letter, "D55") if alias is None else ALIAS[alias][letter == "Q"]
            stock = "custom_" + letter.lower() if named and letter in "BCDEZ" else "custom"
            design = "standard"
            if mode in ("empty", "inactive"):
                design = mode
            elif letter in "XYUV":
                design = letter
            asset = f"synthetic/{design}-{stock}-{(white or 'missing').replace(' ', '_')}"
            if letter in "AB" and design == "standard" and stock == "custom":
                asset = root(letter)
            steps.append({"root": asset, "token": token, "role": role, "stock": stock,
                          "white": white or "D55", "default": white is None, "design": design,
                          "mode": ("knee1" if letter == "I" else "knee2") if mode == "knee" else mode})
        cases.append({"id": name, "group": group, "steps": steps})

    def opens(s):
        return "".join("O" + letter for letter in s)

    for name in HISTORIES:
        append(name, "main", name)
    for mode in ("window", "surface", "fourth", "compression"):
        append(mode, "active", opens("ABAZA"), mode)
    for mode in ("off", "empty", "inactive", "automatic"):
        append(mode, "independent", opens("ABZA"), mode)
    append("unknown", "unknown", opens("ZAZA"))
    for i in range(len(ALIAS)):
        append("pair" + str(i), "pairs", opens("PQP"), alias=i)
    append("lru_lights", "lru", opens("ABCDAEAB"))
    append("lru_stocks", "lru", opens("ABCDAEAB"), named=True)
    append("full_unknown", "lru", opens("ABCDZA"), named=True)
    for name in ("XYX", "YXY", "UVU", "VUV"):
        append(name, "fields", opens(name), "shape" if name[0] in "UV" else "normal")
    append("knee", "precision", opens("IJI"), "knee")
    need(len(cases) == 30 and sum(len(x["steps"]) for x in cases) == 112, "schedule")
    return cases


def derived(base, spec):
    doc = copy.deepcopy(base)
    info, data = doc["info"], doc["data"]
    info["stock"] = spec["stock"]
    if spec["default"]:
        del info["reference_illuminant"]
    else:
        info["reference_illuminant"] = spec["white"]
    design = spec["design"]
    values = [x for row in data[SURFACE] for x in row]
    need(len(data[WINDOW]) == 4 and list(map(len, data[SURFACE])) == [15]*3 and
         len(set(values)) > 1, "surface source")
    if design == "X":
        del data[SURFACE]
    elif design == "Y":
        data[SURFACE] = [data.pop(WINDOW)]
    elif design == "empty":
        del data[WINDOW]
    elif design in ("V", "inactive"):
        data[SURFACE] = [values]
    return doc


def resources(folder):
    sha = hashlib.sha256()
    count = 0
    for path in sorted(local(folder).rglob("*")):
        local(path)
        if path.is_file():
            need(path.resolve().is_relative_to(folder.resolve()), "escaped resource")
            sha.update(path.relative_to(folder).as_posix().encode() + b"\0" + bytes.fromhex(digest(path)))
            count += 1
    need(count == 338 and sha.hexdigest() == RESOURCE_SHA, "fixed resources")


def previous(prior):
    anchors = {}
    for i, history in enumerate(HISTORIES):
        name = history if i < 4 else history[:-2]
        case = prior / name
        steps = load(case / "result.json")
        need(len(steps)*2 == len(name), "old sequence")
        records = []
        for j, step in enumerate(steps):
            token = name[j*2:j*2+2]
            expected = {"sensitivity": OLD_SENSITIVITY, "target": OLD_TABLES[token[1]],
                        "actual": OLD_TABLES[name[1]]}
            for key, value in expected.items():
                need(digest(regular(case / f"{j}.{key}")) == value, "old raw bytes")
            need(step["step"] == token, "old role")
            records.append(expected)
        anchors[history] = records
    return anchors


def prepare(prior, out, plan_sha):
    old = load(prior / "plan.json")
    need(digest(prior / "plan.json") == plan_sha and old["mainline"] == MAIN and
         old["identity"]["resources"] == RESOURCE_SHA and old["identity"]["files"] == 338,
         "old plan")
    need(load(prior / "delta.json") == {**PARAMS, **STOCKS}, "prior control")
    resources(prior / "host/engine")
    anchors = previous(prior)
    need(not out.exists() and not out.is_relative_to(prior), "new output")
    out.mkdir()
    shutil.copytree(prior / "host/engine", out / "engine")
    resources(out / "engine")
    save(out / "delta.json", {**PARAMS, **STOCKS})
    catalog = load(prior / "packs/index.json")["packs"][PACK]
    need(catalog["active"] == "2.0.0" and
         [x["version"] for x in catalog["installed"]] == ["2.0.0", "1.0.0"], "registry")
    pack_files = ["packs/index.json"]
    for letter, (version, white) in VERSIONS.items():
        folder = prior / root(letter)
        row = old["routes"][letter]
        need(row["version"] == version and row["white"] == white and row["params"] == STOCKS and
             row["kind"] == "open" and row["processVersion"] == 1 and
             row["path"] == "/owned/photo" + ("1" if letter == "A" else "2") + ".dng" and
             row["sha256"] == PAYLOADS[letter] and Path(row["root_copy"]) == folder, "PV1 route")
        profile = regular(folder / "custom.json")
        manifest = load(folder.parent / "manifest.json")
        entry, = [x for x in catalog["installed"] if x["version"] == version]
        need(entry["manifestSha256"] == digest(folder.parent / "manifest.json") and
             (manifest["kind"], manifest["id"], manifest["version"]) == ("profile", PACK, version)
             and manifest["files"] == [{"path": "files/custom.json", "size": profile.stat().st_size,
                                        "sha256": PAYLOADS[letter]}]
             and digest(profile) == PAYLOADS[letter], "package")
        pack_files.extend([root(letter) + "/custom.json", f"packs/{PACK}/{version}/manifest.json"])
    for name in pack_files:
        source = regular(prior / name)
        need(old["copies"][name] == digest(source), "copy binding")
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, out / name)
        need(digest(out / name) == old["copies"][name], "pack drift")
    a, b = (load(out / root(letter) / "custom.json") for letter in "AB")
    need(a["info"]["reference_illuminant"] == "D55" and
         b["info"]["reference_illuminant"] == "D65" and a["info"]["stock"] == "custom", "source")
    b["info"]["reference_illuminant"] = "D55"
    need(a == b, "not a single-variable pair")
    cases = schedule()
    copies = {p: digest(out / p) for p in [*pack_files, "delta.json"]}
    for case in cases:
        for spec in case["steps"]:
            relative = spec["root"] + "/" + spec["stock"] + ".json"
            if relative not in copies:
                path = out / relative
                path.parent.mkdir(parents=True)
                save(path, derived(a, spec))
                copies[relative] = digest(path)
    plan = {"mainline": MAIN, "plan_sha": plan_sha, "resources": RESOURCE_SHA, "anchors": anchors,
            "front_sha": old["front_sha"], "back_sha": old["back_sha"], "copies": copies,
            "cases": cases}
    save(out / "plan.json", plan)
    return plan
