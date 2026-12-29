"""Offline independent replay of R2 #391. Reads only the raw synthetic evidence."""

import argparse
import copy
import hashlib
import json
import math
import re
import struct
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

import numpy as np


# Independent expectations from the two registered fixtures. Never import the collector.
ARMS = "MCGU"
PRODUCT = "c03f20d31079bd78f83a27a2c83254439b3860a7"
RESEARCH = "f5794a09dd7d4dd31acd4df8963369ccbf7f163c"
BASE = dict(
    film_stock="kodak_vision3_50d", print_stock="kodak_2393",
    grain_active=False, glare_active=False, halation_active=False, auto_exposure=False,
)
PREVIEW = dict(
    BASE, scan_film=False, grain_seed=12403, print_grain_amount=0,
    enlarger_lens_blur=1, contrast_mask_active=False, scanner_unsharp_amount=0,
    scanner_lens_blur=0, overscan_active=False, date_imprint_active=False, preview_long_edge=1600,
)
GRID = dict(BASE, overscan_active=True, overscan_format="135", overscan_frame_seed=7, overscan_camera_seed=3)
IDENTITY = dict(
    geometry_crop_x=0, geometry_crop_y=0, geometry_crop_w=1, geometry_crop_h=1,
    geometry_flip_h=False, geometry_flip_v=False, geometry_quarter_turns=0, geometry_rotation_deg=0,
)
STROKE = dict(points=[[0.22, 0.28], [0.26, 0.30]], radius=0.08, feather=0.35)
BRUSH = dict(kind="brush", ev=1.5, strokes=[STROKE])
VISIBLE = dict(BRUSH, strokes=[dict(STROKE, erase=False)], enabled=True, invert=False)
# One tuple per open, in order. The last two opens coexist for the cancel/switch.
SESSIONS = [
    ("blankA",), ("blankF",), ("blankP",), ("coldA",), ("coldF",), ("coldP",),
    ("flip0", "flip1", "flip2", "flip3"), ("pan0", "pan1", "pan2", "pan3"),
    ("grid0", "grid1", "grid2"), ("gridBlank", "gridRef"), ("coldB",), ("old",), ("newB", "repeatB"),
]
NAMES = [n for group in SESSIONS for n in group]
PAYLOADS = set(NAMES) - {"old"}
BAD_LOG = re.compile(
    r"VK_ERROR|VUID-|SYNC-HAZARD-|device[ _-]*lost|out[ _-]*of[ _-]*(?:(?:device|host)[ _-]*)?memory"
    r"|vk[ _-]*result[^\n\d-]*-[1-9]|fatal error|segmentation fault", re.I,
)


class Invalid(ValueError):
    pass


def need(ok, why):
    if not ok:
        raise Invalid(why)


def exact(actual, expected, why):
    # JSON bools must never be accepted as integer counters or coordinates.
    need(json.dumps(actual, sort_keys=True, allow_nan=False) ==
         json.dumps(expected, sort_keys=True, allow_nan=False), why)


def read(path):
    def unique(pairs):
        obj = dict(pairs)
        need(len(pairs) == len(obj), "duplicate key")
        return obj

    def finite(text):
        x = float(text)
        need(math.isfinite(x), "nonfinite metadata")
        return x

    return json.loads(path.read_bytes(), object_pairs_hook=unique, parse_float=finite, parse_constant=finite)


def fixture(name):
    """Generate expected PNG bytes without calling the acquisition helper."""
    h = 214 if name == "grid" else 240
    rows = bytearray()
    for y in range(h):
        rows.append(0)
        for x in range(320):
            if name == "A":
                gray = 30000 if 42 <= y < 118 and 45 <= x < 110 else 22000 + 60 * x + 30 * y
                red = 60000 if y < 20 and x >= 290 else gray
                rows.extend(struct.pack(">HHH", red, gray, gray))
            else:
                rows.extend((255 * x // 319, 255 * y // (h - 1), 128))

    def block(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    info = struct.pack(">IIBBBBB", 320, h, 16 if name == "A" else 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + block(b"IHDR", info)
            + block(b"IDAT", zlib.compress(rows, 0 if name == "A" else -1)) + block(b"IEND", b""))


def request(name, sid, generation):
    common = dict(session=sid, generation=generation)
    if name.startswith("grid"):
        return dict(common, geometry=dict(flipH=False),
                    adjustments=dict(opticalDodgeBurn=[] if name == "gridBlank" else [BRUSH]))
    flip = name in {"coldF", "blankF", "flip2", "old"}
    pan = name in {"coldP", "blankP", "pan2"}
    crop = dict(x=0.30 if pan else 0.10, y=0.25 if pan else 0.15, width=0.60, height=0.60)
    return dict(common, process_version=2, params=PREVIEW, source_geometry={}, tier="live",
                geometry=dict(crop=crop, flipH=flip), display="srgb", long_edge=0, format="rgba16",
                export_intent=False, adjustments=dict(opticalDodgeBurn=[] if name.startswith("blank") else [VISIBLE]))


def image(arm, name, args, result, data):
    linear = name.startswith("grid")
    w, h, pixel = (334, 309, 12) if linear else (192, 144, 8)
    sw, sh = (334, 309) if linear else (320, 240)
    img = result["image"]
    exact([img[k] for k in ("width", "height", "row_bytes", "source_width", "source_height")],
          [w, h, pixel * w, sw, sh], "dimensions")
    exact([result["generation"], result["process_version"]], [args["generation"], 2], "generation")
    need(len(data) == w * h * pixel, "size")
    if linear:
        need(img["linear"] is True and img["format"] == "rgb32f" and img["color_space"] == "ProPhoto RGB",
             "linear format")
        pixels = np.frombuffer(data, "<f4").reshape(h, w, 3)
        need(np.isfinite(pixels).all(), "nonfinite frame")
    else:
        need(result["tier"] == "live" and img["processed"] is True and
             img["format"] == "rgba16" and img["color_space"] == "sRGB", "preview format")
        exact(img["geometry"], args["geometry"], "returned geometry")
        pixels = np.frombuffer(data, "<u2").reshape(h, w, 4)
        need((pixels[:, :, 3] == 65535).all(), "alpha")
    need(np.ptp(pixels[:, :, :3]) > 0, "uniform image")
    grid = result["optical_dodge_burn"]
    active = bool(args["adjustments"]["opticalDodgeBurn"])
    first_wrong = linear and name == "grid0" and arm != "G"
    gw, gh = (320, 214 if first_wrong else round(320 * sh / sw)) if active else (0, 0)
    exact([grid[k] for k in ("active", "width", "height", "bytes")],
          [active, gw, gh, gw * gh * 4], "grid")
    upload = name in {"coldA", "coldF", "coldP", "flip0", "pan0", "grid0", "gridRef", "coldB", "newB"}
    upload |= name == "grid1" and arm != "G"
    hit = name in {"flip1", "pan1", "grid2", "repeatB"}
    hit |= name == "grid1" and arm == "G"
    hit |= name in {"flip2", "flip3", "pan2", "pan3"} and arm != "C"
    need(grid["uploaded"] is upload and result["print_cached"] is hit, "reuse")
    need(type(grid["ms"]) in (int, float) and (grid["ms"] >= 0 if upload else grid["ms"] == 0), "raster")
    return pixels


def check_builds(builds):
    need(set(builds) == set(ARMS), "arms")
    base = builds["M"]
    source = "engine/src/pipeline/engine.cpp"
    changes = {"M": set(), "U": set(), "C": {source},
               "G": {source, "engine/src/pipeline/view.hpp", "engine/host/mask_handlers.cpp"}}
    for arm, b in builds.items():
        for field in ("objects", "resources", "sources"):
            need(b[field] and b[field].keys() == base[field].keys(), field + " inventory")
            need(all(re.fullmatch("[a-f0-9]{64}", v) for v in b[field].values()), "digest")
        need(b["resources"] == base["resources"] and b["commands"] == base["commands"], "build drift")
        need(any(path.endswith(".spv") for path in b["resources"]), "no shader")
        diff = {p for p, v in b["sources"].items() if v != base["sources"][p]}
        need(diff == changes[arm], "source drift")
        need(re.fullmatch("[a-f0-9]{64}", b["host"]), "host digest")
        if arm != "M":
            need(any(p.endswith("/engine.cpp.o") for p in b["rebuilt"]), "no rebuild")
        if arm in "CG":
            need(any(p.endswith("/engine.cpp.o") and v != base["objects"][p]
                     for p, v in b["objects"].items()), "engine object unchanged")
    need(len({builds[a]["host"] for a in "MCG"}) == 3, "identical binary")
    need(len({builds[a]["sources"][source] for a in "MCG"}) == 3, "engine source unchanged")
    need(all(builds["U"][f] == base[f] for f in ("objects", "host")), "rollback")


def backend(hello, log):
    need(hello["host_version"] == "0.1.0+" + PRODUCT and 2 in hello["process_versions"], "host version")
    # M's committer timestamp, 1798524913 UTC, expands in spk_build_info at compile time.
    need(hello["build_info"] == "spektrafilm-native 0.1.0 (Dec 29 2026 06:15:13, math=probed)",
         "compiler timestamp")
    front = hello["backend"]
    api = hello["capabilities"]["backend"]
    gpu, math_mode = front["device_name"], front["math_mode"]
    need(front["api"] == "vulkan" and front["available"] is True and
         front["render_core"] == api["render_core"] == "native-vulkan" and api["gpu_available"] is True and
         api["gpu"] == gpu and "llvmpipe" in gpu.lower() and api["working_precision"] == "float32" and
         api["math_mode"] == math_mode and math_mode.startswith("Vulkan probe passed") and
         api["vulkan_api_version"] == "1.2", "backend")
    need({"render_linear_print", "render_view", "cancel"} <= set(hello["methods"]) and
         "optical_dodge_burn" in hello["view_options"], "methods")
    need(re.findall(r"vulkan dispatch: (\S+)", log) == ["batched"], "dispatch")
    need(not BAD_LOG.search(log), "device error")
    return gpu, math_mode, hello["resources_dir"]


def protocol(arm, rows, payloads):
    """Pair raw RPCs by issued id, check receive order and enforce session boundaries."""
    need(PAYLOADS == payloads.keys(), "payload list")
    need(len({row["name"] for row in rows}) == len(rows), "duplicate label")
    expected = ["hello"]
    for group in SESSIONS[:-2]:
        expected.append("open")
        for n in group:
            expected.extend([n, "get_params"])
        expected.append("close")
    expected += ["open", "open", "old", "cancel", "newB", "get_params", "repeatB", "get_params",
                 "close", "close", "shutdown"]
    actual = [r["name"] if r["method"] in ("render_view", "render_linear_print") else r["method"] for r in rows]
    need(actual == expected, "RPC sequence")
    arrivals = [r["receive"] for r in rows]
    exact(sorted(arrivals), list(range(1, len(rows) + 1)), "receive ordinals")
    start = expected.index("old")
    for i, arrival in enumerate(arrivals):
        if not start <= i <= start + 2:
            need(arrival == i + 1, "unexpected overlap")
    active, by_name, params, frames = {}, {}, {}, {}
    sessions = []
    summary = {}
    for index, row in enumerate(rows):
        method, args, head = row["method"], row["args"], row["header"]
        label = actual[index]
        exact(row["id"], index + 1, "issued id")
        exact(head["id"], index + 1, "request id")
        if label == "old":
            need(head["ok"] is False and "result" not in head and head["error"]["code"] == "cancelled",
                 "missing cancellation")
            result = None
        else:
            need(head["ok"] is True and "error" not in head, "RPC failure")
            result = head["result"]
        if method in ("hello", "shutdown"):
            need(not args, "unexpected arguments")
            continue
        if method == "open":
            sid = result["session"]
            need(type(sid) is str and sid and sid not in sessions, "reused session")
            group = SESSIONS[len(sessions)]
            sessions.append(sid)
            active[sid] = result["params"]
            by_name.update(dict.fromkeys(group, sid))
            file = "grid" if group[0].startswith("grid") else "B" if group[0].endswith("B") else "A"
            target = GRID if file == "grid" else PREVIEW
            need(Path(args["path"]).name == file + ".png", "photo")
            exact(args, dict(path=args["path"], params=target, process_version=2), "open arguments")
            exact([result["process_version"], result["width"], result["height"]],
                  [2, 320, 214 if file == "grid" else 240], "open dimensions")
            check = {**target, **IDENTITY}
            exact({k: active[sid][k] for k in check}, check, "parameters")
            exact(params.setdefault(file, active[sid]), active[sid], "session drift")
            continue
        sid = args["session"]
        need(sid in active, "inactive session")
        if method == "close":
            active.pop(sid)
        elif method == "get_params":
            need(sid == by_name[actual[index - 1]], "wrong readback")
            exact(result["params"], active[sid], "parameter drift")
        elif method == "cancel":
            old = rows[index - 1]["args"]
            exact(args, dict(session=old["session"], progress_id=old["progress_id"]), "cancel target")
            need(type(result["was_running"]) is bool, "cancel status")
            summary = dict(running=result["was_running"], received=arrivals[start:start + 3])
        else:
            need(by_name[label] == sid, "wrong session")
            need(method == ("render_linear_print" if label.startswith("grid") else "render_view"), "surface")
            req = request(label, sid, NAMES.index(label) + 1)
            if label == "old":
                need(type(args["progress_id"]) is str and args["progress_id"], "progress id")
                req["progress_id"] = args["progress_id"]
            exact(args, req, "target")
            if label != "old":
                frames[label] = image(arm, label, args, result, payloads[label])
    need(not active and frames.keys() == PAYLOADS, "unfinished")
    return frames, summary, params


def difference(a, b):
    delta = np.abs(a[:, :, :3].astype(float) - b[:, :, :3].astype(float))
    weights = delta.max(axis=2)
    y, x = np.nonzero(weights)
    record = dict(pixels=len(x), components=int(np.count_nonzero(delta)), peak=float(delta.max()))
    if x.size:
        h, w = weights.shape
        pos = np.column_stack(((x + 0.5) / w, (y + 0.5) / h))
        center = np.average(pos, axis=0, weights=weights[y, x])
        record.update(center=center.tolist(), box=[int(x.min()), int(y.min()), int(x.max()), int(y.max())],
                      radius=float(np.linalg.norm(pos - (0.24, 0.29), axis=1).max()))
    return record


def verify_pixels(arm, frames):
    report = {}
    for action, target in (("flip", "F"), ("pan", "P")):
        for i, state in enumerate(["A", "A", target, "A"]):
            name = action + str(i)
            warm = frames[name]
            cold = frames["cold" + state]
            blank = frames["blank" + state]
            for is_warm, candidate in ((True, warm), (False, cold)):
                impact = difference(candidate, blank)
                need(impact["pixels"] > 0, "invisible")
                x, y = impact["center"]
                stale = arm != "C" and i == 2 and is_warm
                if stale and state == "F":
                    need(abs(x - 0.76) <= 0.03 and abs(y - 0.29) <= 0.03, "flip location")
                elif stale:
                    need(x < 0.03 and abs(y - (0.29 - 24 / 144)) <= 0.03, "crop location")
                else:
                    need(abs(x - 0.24) <= 0.03 and abs(y - 0.29) <= 0.03 and impact["radius"] <= 0.20,
                         "brush position")
            diff = difference(warm, cold)
            need((diff["pixels"] > 0) == (arm != "C" and i == 2), "warm vs cold")
            if i == 2:
                report[name] = dict(delta=diff, warm=difference(warm, blank), cold=impact)
    for name in ("grid2", "gridRef"):
        need(frames[name].tobytes() == frames["grid1"].tobytes(), "unstable")
    need(difference(frames["gridRef"], frames["gridBlank"])["pixels"] > 0, "identical optical control")
    grid = difference(frames["grid0"], frames["grid1"])
    if arm == "G":
        need(frames["grid0"].tobytes() == frames["grid1"].tobytes(), "grid drift")
    else:
        need(grid["pixels"] > 0 and grid["radius"] <= 0.20 and max(grid["center"]) < 0.5, "grid region")
    report["grid"] = grid
    need(not np.array_equal(frames["coldA"], frames["coldB"]), "indistinct inputs")
    for name in ("newB", "repeatB"):
        need(np.array_equal(frames[name], frames["coldB"]), "stale B")
    return report


def compare(arm, base, samples):
    expected = {"M": set(), "C": {"flip2", "pan2"}, "G": {"grid0"}, "U": set()}
    changed = {n for n in PAYLOADS if base[n] != samples[n]}
    need(changed == expected[arm], "intervention")
    return sorted(changed)


def counterexamples(builds, rows, raw, baseline):
    """Mutate the confirmed C witness in memory. Require the intended rejection site."""
    rejected = []

    def reject(reason, call, *args):
        try:
            call(*args)
        except Invalid as exc:
            if str(exc) != reason:
                raise
            rejected.append(reason)
        else:
            raise Invalid("insensitive: " + reason)

    for name, scope, key, value, why in [
        ("flip2", "args", "geometry", request("coldA", "", 1)["geometry"], "target"),
        ("coldP", "result", "generation", 1, "generation"),
        ("flip2", "result", "print_cached", True, "reuse"),
        ("grid1", "optical", "height", 214, "grid"),
        ("cancel", "args", "progress_id", "", "cancel target"),
        ("old", "header", "ok", True, "missing cancellation"),
    ]:
        edited = copy.deepcopy(rows)
        row = next(r for r in edited if r["name"] == name)
        where = row["args"] if scope == "args" else row["header"]
        if scope in {"result", "optical"}:
            where = where["result"]
        if scope == "optical":
            where = where["optical_dodge_burn"]
        where[key] = value
        reject(why, protocol, "C", edited, raw)

    def pixels(samples):
        verify_pixels("C", protocol("C", rows, samples)[0])

    reject("payload list", pixels, dict(raw, old=raw["coldF"]))
    reject("size", pixels, dict(raw, coldA=raw["coldA"][:-1]))
    reject("alpha", pixels, dict(raw, coldA=raw["coldA"][:-1] + b"\x00"))
    reject("nonfinite frame", pixels, dict(raw, grid0=struct.pack("<f", math.nan) + raw["grid0"][4:]))
    reject("brush position", pixels, dict(raw, flip2=baseline["flip2"]))
    reject("stale B", pixels, dict(raw, newB=raw["coldA"]))
    altered = bytearray(raw["grid0"])
    altered[0] ^= 1
    reject("grid region", pixels, dict(raw, grid0=bytes(altered)))
    reject("intervention", compare, "U", baseline, dict(baseline, flip2=raw["coldF"]))
    reject("rollback", check_builds, dict(builds, U=dict(builds["U"], host=builds["C"]["host"])))
    return rejected


def verify(root):
    batch = (root / "batch.txt").read_text().splitlines()
    run, attempt, base, head, merge, main = batch[:6]
    need(batch[6] == "compiler clock 1798524913", "recorded compiler timestamp")
    need(run.isdecimal() and attempt == "1" and main == PRODUCT and base == RESEARCH
         and all(re.fullmatch("[a-f0-9]{40}", sha) for sha in (head, merge)), "batch")
    summary = read(root / "summary.json")
    exact([summary[k] for k in ("run", "attempt", "main", "research", "capture")],
          [run, 1, main, base, head], "reported batch")
    for name in ("admission", "capture", "prepare", "checks", "independent"):
        file = Path(__file__).with_name(name + ".py")
        digest = hashlib.sha256(file.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        need(f"{digest}  scripts/composition-study/{file.name}" in batch, "script " + name)
    builds = read(root / "build.json")
    check_builds(builds)
    for name in ("A", "B", "grid"):
        path = root / f"{name}.png"
        data = path.read_bytes()
        need(data == fixture(name) and hashlib.sha256(data).hexdigest() == summary["inputs"][path.name],
             "synthetic input")
    driver = re.findall(r"^\s*deviceName\s*=\s*(.+)$", (root / "device.txt").read_text(), re.M)
    report = {}
    processes = set()
    for arm in ARMS:
        folder = root / arm
        build = builds[arm]
        exact(read(root / f"{arm}.build.json"), build, "build manifest")
        commands = (root / f"{arm}.commands").read_bytes()
        need(hashlib.sha256(commands).hexdigest() == build["commands"], "build commands")
        cases = list(ET.parse(root / f"{arm}.xml").iter("testcase"))
        exact(sorted(t.get("name") for t in cases), ["spk_host_cancel_queue", "spk_host_optical_dodge_burn"],
              "test names")
        need(all(t.get("status") == "run" and not any(t.find(k) is not None
                 for k in ("error", "failure", "skipped")) for t in cases), "CTest")
        end = read(folder / "exit.json")
        exact([end["code"], end["errors"], end["drained"]], [0, [], True], "exit")
        need(end["pid"] > 0 and end["pid"] not in processes and 0 < end["seconds"] < 119, "lifecycle")
        processes.add(end["pid"])
        mem = end["samplesKiB"]
        need(len(mem) >= 2 and any(row[3] for row in mem), "memory samples")
        for free, swap, commit, high_water, policy in mem:
            need(free >= 6 * 1024**2 and swap >= 0 and 0 <= high_water <= 2560 * 1024
                 and policy in (0, 1, 2) and (policy != 2 or commit >= 6 * 1024**2), "memory")
        env = read(folder / "env.json")
        need("SOURCE_DATE_EPOCH" not in env, "build timestamp leaked to host")
        need(not any("SYNC_DISPATCH" in key or "NODE_TIMINGS" in key for key in env)
             and env["SPEKTRAFILM_VULKAN_PIPELINE_CACHE"] == "off"
             and env["VK_DRIVER_FILES"] == env["VK_ICD_FILENAMES"] and "lvp" in env["VK_DRIVER_FILES"],
             "driver environment")
        rows = read(folder / "rows.json")
        hello = read(folder / "hello.json")
        exact(rows[0]["header"]["result"], hello, "hello")
        gpu = backend(hello, (folder / "host.log").read_text())
        need([s.strip() for s in driver] == [gpu[0]], "driver")
        raw = {p.stem: p.read_bytes() for p in folder.glob("*.bin")}
        frames, switch, params = protocol(arm, rows, raw)
        if arm == "M":
            initial, machine, inputs = raw, gpu, params
        need(machine == gpu, "hardware drift")
        exact(inputs, params, "arm parameter drift")
        item = verify_pixels(arm, frames)
        item.update(changed=compare(arm, initial, raw), cancel=switch, frames=len(raw),
                    host=build["host"], peakKiB=max(r[3] for r in mem))
        report[arm] = item
        if arm == "C":
            rejected = counterexamples(builds, rows, raw, initial)
        claimed = read(root / f"{arm}.result.json")
        exact(claimed, summary["arms"][arm], "summary drift")
        exact([claimed["peakKiB"], claimed["seconds"], claimed["device"], claimed["math"]],
              [item["peakKiB"], end["seconds"], gpu[0], gpu[1]], "reported host")
        exact(claimed["hashes"], {key: hashlib.sha256(buf).hexdigest() for key, buf in raw.items()}, "hashes")
        exact([claimed["switch"][k] for k in ("running", "received")],
              [switch["running"], switch["received"]], "reported switch")
        for key in ("grid", "flip2", "pan2"):
            observed = item[key] if key == "grid" else item[key]["delta"]
            expected = claimed["results"][key]
            if key != "grid":
                expected = expected["delta"]
            exact([observed[k] for k in ("pixels", "components", "peak")],
                  [expected[k] for k in ("pixels", "components", "max")], "reported delta")
    return dict(run=run, head=head, arms=report, backend=machine[:2], rejected=rejected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    print(json.dumps(verify(parser.parse_args().evidence), allow_nan=False, sort_keys=True))
