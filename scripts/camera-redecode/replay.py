"""Offline replay from raw requests, receipts, final planes and selection events."""
import hashlib
import json
from pathlib import Path
import struct
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "engine/tests/imaging_next/controls/camera_probe"))
import b1_evidence as ev


def require(ok, why):
    if not ok:
        raise ValueError(why)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def load(path):
    def pairs(items):
        require(len(dict(items)) == len(items), "duplicate key")
        return dict(items)
    return json.loads(path.read_text(), object_pairs_hook=pairs)


def diff(a, b):
    x, y = [np.frombuffer(v, "<u2").reshape(96, 128, 4) for v in (a, b)]
    require(np.array_equal(x[:, :, 3], y[:, :, 3]), "alpha")
    d = np.abs(x[:, :, :3].astype(np.int32) - y[:, :, :3])
    return [int(d.any(axis=2).sum()), int(d.max())]


def tap(raw, state):
    magic, w, h, c, node, used, colour, off, size = struct.unpack_from("<4s8I", raw)
    require(magic == b"CB1T" and (w, h, c) == (128, 96, 3) and node in (1, 2)
            and used == int(bool(state[6])) and colour == 1 and off == int(state[5] == "off"), "tap")
    start = 36 + size
    require(len(raw) == start + 180 + 2*128*96*12 + 72
            and raw[36:start] == state[4].encode(), "trace hint")
    matrices = np.frombuffer(raw, "<f8", 18, start).reshape(2, 3, 3)
    bound = raw[start+144:start+180]
    planes = np.frombuffer(raw[start+180:-72], "<f4").reshape(2, -1, 3)
    response = np.frombuffer(raw[-72:], "<f8").reshape(3, 3)
    require(all(np.isfinite(a).all() for a in (planes, matrices, response))
            and all(np.any(p[:, 0] != p[:, 1]) for p in planes)
            and matrices[1].astype("<f4").tobytes() == bound, "invalid plane or matrix")
    if used:
        require(np.allclose(matrices[0] @ response, matrices[1], rtol=1e-12, atol=1e-12), "response")
    else:
        require(not response.any() and np.array_equal(*matrices), "bypass")
    return dict(linear=sha(planes[0].tobytes()), node=node, node_input=sha(planes[1].tobytes()),
                matrix=sha(bound), base=sha(matrices[0].tobytes()), applied=used)


def inspect(folder, path, mode, traced):
    status = load(folder / "completion.json")
    require(status["exit"] == 0 and not status["errors"] and status["samples"]
            and all(q["eof"] and not q["error_lines"] for q in status["streams"].values())
            and not status["streams"]["stdout"]["tail_bytes"], "incomplete host")
    require(all(a >= 6*1024**2 and rss <= 2560*1024 and (p != 2 or c >= 6*1024**2)
                for a, _, c, rss, p in status["samples"]), "resource limit")
    rows = load(folder / "rpc.json")
    steps = {"A0": 0, "A1": 1, "A2": 2, "repeat": 0}[path]
    methods = ["hello", "open", "get_params"] + ["redecode", "get_params"] * steps + [
        "render_source", "render", "progress", "get_params", "close", "shutdown"]
    require([r["method"] for r in rows] == methods, "RPC order")
    replies = []
    for i, r in enumerate(rows, 1):
        reply = r["reply"]
        require(reply["id"] == i and reply["ok"] is True, "reply order")
        replies.append(reply["result"])
        if i > 2 and r["method"] != "shutdown":
            require(r["params"]["session"] == replies[1]["session"], "foreign session")
    require("llvmpipe" in replies[0]["backend"]["device_name"].lower(), "backend")
    recipe = rows[1]["params"]["params"]
    require(recipe == dict(ev.PARAMS, camera_ssf_profile=mode)
            and rows[1]["params"]["path"].endswith("/cam459/evidence/F01.dng")
            and set(rows[1]["params"]) == {"params", "decode", "path", "process_version"}, "request")
    for j in range(steps + 1):
        idx = 1 + 2*j
        request = rows[idx]["params"]
        current = replies[idx]
        half = j < steps
        expected = dict(raw_mode="compatible16", half_size=half, lens_correction=False,
                        input_color_space_override="auto", color_calibration="decoder",
                        white_balance={"mode": "as_shot"})
        require(request["decode"] == expected and request["process_version"] == 2
                and (not j or set(request) == {"session", "process_version", "decode"}), "decode")
        meta = current["metadata"]
        require(meta["make"] == "Sony" and meta["model"] == "ILCE-7M4" and meta["orientation"] == 1
                and meta["profile"]["unique_camera_model"] == "ILCE-7M4"
                and current["session"] == replies[1]["session"] and current["kind"] == "raw"
                and current["process_version"] == 2 and current["full_resolution"] is not half
                and (current["width"], current["height"]) == ((64, 48) if half else (128, 96)), "identity")
        timing = current["timings_ms"]
        require(not timing["prefetch_hit"] and ("raw" in timing) == (j == 0 or j == 2)
                and current.get("bayer_reused") is (True if path == "A1" and j else None), "redecode")
        actual = replies[idx+1]["params"]
        require(actual == current["params"] and "camera_model_hint" not in actual
                and all(actual[k] == v for k, v in recipe.items()), "recipe readback")
        if traced:
            probe = replies[idx+1]["b1"]
            require(probe["revision"] == j and probe["bayer_version"] == 2
                    and probe["decode"]["half_size"] is half and not probe["headroom"]
                    and not probe["camera_profile_requested"], "source revision")
    src, img, progress = replies[-6:-3]
    require(replies[-3] == replies[-7] and src["source"] == "decoded"
            and src["image"]["format"] == "rgba8" and img["image"]["format"] == "rgba16"
            and img["tier"] == "full" and not img["negative_was_cached"]
            and all((x["image"]["width"], x["image"]["height"]) == (128, 96) for x in (src, img))
            and src["image"]["color_space"] == "sRGB" and img["image"]["color_space"] == "ProPhoto RGB"
            and progress["progress_id"] == img["engine_progress_id"]
            and progress["pct"] == 100 and not progress["memory_pressure_critical"]
            and "filming.expose.upsample" in progress["node_times"], "final frame")
    pixel = (folder / "render.bin").read_bytes()
    source = (folder / "render_source.bin").read_bytes()
    require(len(pixel) == 98304 and len(source) == 49152, "payload")
    facts = dict(preview=sha(pixel), source=sha(source))
    if traced:
        final = replies[-3]["b1"]
        ev._settings(final)
        facts["calibration"] = sha(json.dumps([final[k] for k in ("wb", "restore", "camera_to_output")]).encode())
        route = [line.split("|") for line in (folder / "route.txt").read_text().splitlines()]
        actions = ["open"] + (["promote"] if path == "A1" else ["rebalance", "open"] if path == "A2" else [])
        require([r[0] for r in route] == actions, "wrong path")
        for j, row in enumerate(route):
            require(len(row) == 9 and row[1] == ("2" if j == 2 else "1")
                    and row[2] in (("0", "1") if row[0] == "open" else ("-1",))
                    and row[3] == row[4] and row[5] == mode and row[7:] == ["1", str(int(j < steps))],
                    "engine state")
            if j != 2:
                require(row[3] == "Sony ILCE-7M4" and (j or row[2] == "1"), "initial or retained hint")
            if mode != "auto" or j != 2:
                require(row[6] == ("" if mode == "off" else "sony_a7m4"), "selection control")
        facts.update(tap((folder / "tap.bin").read_bytes(), route[-1]), route=route)
    else:
        require(not (folder / "tap.bin").exists() and not (folder / "route.txt").exists()
                and "b1" not in replies[2], "original instrumented")
    return pixel, facts


def replay(root):
    require(sha((root / "F01.dng").read_bytes()) ==
            "2342cb6779445b2972b8a04bd57fcf44a1857646f75656e38904efb20d811825", "fixture")
    images, records = {}, {}
    for mode in ("off", "sony_a7m4", "auto"):
        paths = ["A0", "A1", "A2"] + (["repeat"] if mode == "auto" else [])
        for path in paths:
            label = f"{path}-{mode}"
            x, ref = inspect(root / ("M-" + label), path, mode, False)
            t, facts = inspect(root / ("T-" + label), path, mode, True)
            require(x == t and ref.items() <= facts.items(), "observation changed " + label)
            images[label], records[label] = x, facts
    require(records["repeat-auto"] == records["A0-auto"], "unstable cold control")
    for key in ("linear", "source", "base", "node", "node_input", "calibration"):
        require(len({r[key] for r in records.values()}) == 1, "different source or matrix " + key)
    for mode in ("off", "sony_a7m4"):
        for key in ("preview", "matrix"):
            require(len({records[f"{p}-{mode}"][key] for p in ("A0", "A1", "A2")}) == 1, "unstable " + mode)
    after = records["A2-auto"]["route"][-1]
    for other in ("A2-off", "A2-sony_a7m4"):
        require(records[other]["route"][-1][2:5] == after[2:5], "different reopen inputs")
    if after[2:7] == ["0", "", "", "auto", ""]:
        finding = "missing_after_reopen"
        control = "off"
    elif after[2:7] == ["1", "Sony ILCE-7M4", "Sony ILCE-7M4", "auto", "sony_a7m4"]:
        finding = "retained_after_reopen"
        control = "sony_a7m4"
    else:
        raise ValueError("unclassified automatic selection")
    for p in ("A0", "A1", "A2"):
        target = control if p == "A2" else "sony_a7m4"
        for key in ("matrix", "preview"):
            require(records[p+"-auto"][key] == records[p+"-"+target][key], "unexplained automatic result")
    deltas = {f"{a}/{b}": diff(images[a], images[b]) for a, b in [
        ("A0-auto", "A1-auto"), ("A0-auto", "A2-auto"), ("A2-auto", "A2-off"),
        ("A0-sony_a7m4", "A0-off"), ("A0-auto", "repeat-auto")]}
    separated = {k: records["A0-off"][k] != records["A0-sony_a7m4"][k]
                 for k in ("matrix", "preview")}
    effect = all(separated.values()) and deltas["A0-auto/A2-auto"][0] > 0
    return dict(finding=finding, controls_separated=separated, pixel_effect=effect,
                deltas=deltas, records=records)


if __name__ == "__main__":
    result = replay(Path(sys.argv[1]))
    print(json.dumps(result, sort_keys=True, allow_nan=False, indent=2))
