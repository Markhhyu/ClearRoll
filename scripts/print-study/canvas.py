"""Re-run the original optical_canvas against a named M snapshot with synthetic input."""

from __future__ import annotations

import argparse
import hashlib
import json
import linecache
import math
import os
import re
import sys
import threading
import traceback
from array import array
from pathlib import Path

from snapshot import ARMS, digest, put, require

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SOURCES = {
    "host_linear_print.py": "42c266e621c5690c72ff7d3ddb6bb9bbd64384b4",
    "host_smoke.py": "ac582337f345decee7e6e46501538b6e9def6dac",
    "host_proof.py": "5793657f314a3170dcc28a97f779b5b91bd81fa6",
}
FAILED = {
    'assert grid["active"] and (grid["width"], grid["height"]) == (320, round(320 * h / w)), grid': "canvas",
    'assert reply["print_cached"] == (i > 0 and flip == flips[i - 1]), reply': "cache",
}
EXPECTED = {"M": "canvas", "C": "canvas", "G": "cache", "CG": "pass"}


def check_code(tests):
    for name, expected in SOURCES.items():
        loc = tests / name
        require(loc.resolve() == loc and loc.is_file(), "unexpected test location")
        raw = loc.read_bytes().replace(b"\r\n", b"\n")
        require(
            hashlib.sha1(b"blob %d\0" % len(raw) + raw, usedforsecurity=False).hexdigest() == expected,
            "test snapshot mismatch",
        )


def encode(value):
    return json.dumps(value, allow_nan=False, sort_keys=True).encode() + b"\n"


def frame(req, reply, data):
    img = reply["image"]
    require(
        all(
            type(x) is int and x > 0
            for x in (
                img["source_width"],
                img["source_height"],
                img["width"],
                img["height"],
                img["row_bytes"],
            )
        ),
        "invalid image dimensions",
    )
    require(
        type(reply["generation"]) is int
        and type(req["generation"]) is int
        and type(reply["process_version"]) is int,
        "wrong counter type",
    )
    require(reply["process_version"] == 2 and reply["generation"] == req["generation"], "wrong return")
    require(
        img["format"] == "rgb32f" and img["color_space"] == "ProPhoto RGB" and img["linear"] is True,
        "wrong print",
    )
    require(
        img["row_bytes"] == img["width"] * 12 and len(data) == img["row_bytes"] * img["height"] > 0,
        "payload",
    )
    values = array("f")
    values.frombytes(data)
    require(all(math.isfinite(x) for x in values) and min(values) < max(values), "degenerate print")
    grid = reply["optical_dodge_burn"]
    require(
        all(type(grid[k]) is int and grid[k] > 0 for k in ("width", "height", "bytes"))
        and grid["bytes"] == 4 * grid["width"] * grid["height"],
        "grid bytes",
    )
    source = (img["source_width"], img["source_height"])
    need = (320, round(320 * source[1] / source[0]))
    require(source[0] > 320 and source[1] > 214 and source[0] > source[1], "invalid overscan")
    require(grid["active"] is True and type(grid["uploaded"]) is bool, "inactive grid")
    require(type(reply["print_cached"]) is bool and type(req["geometry"]["flipH"]) is bool, "invalid flags")
    return {
        "source": list(source),
        "grid": [grid["width"], grid["height"]],
        "expected": list(need),
        "ratio": 320 * source[1] / source[0],
        "bytes": grid["bytes"],
        "upload": grid["uploaded"],
        "hit": reply["print_cached"],
        "index": req["generation"],
        "flip": req["geometry"]["flipH"],
        "hash": digest(data),
        "size": len(data),
        "pixels": [img["width"], img["height"]],
    }


def check_frames(rows, arm, failure):
    status = EXPECTED[arm]
    require(failure == status, "unexpected assertion")
    n = {"canvas": 1, "cache": 3, "pass": 5}[status]
    require(len(rows) == n, "incomplete render sequence")
    shapes = set()
    for i, row in enumerate(rows):
        first = i in (0, 4)
        require(row["index"] == [0, 1, 2, 3, 0][i] and row["flip"] is (i in (2, 4)), "wrong request order")
        require(row["upload"] is first, "incorrect upload")
        require(row["hit"] is (i == 1 or (i == 2 and status == "cache")), "incorrect hit")
        shapes.add(tuple(row["source"]))
        good = row["grid"] == row["expected"]
        require(
            good == (status != "canvas")
            and row["grid"][0] == 320
            and (status != "canvas" or row["grid"][1] == 214),
            "wrong shape",
        )
        require(row["bytes"] == 4 * row["grid"][0] * row["grid"][1], "incomplete bytes")
    require(len(shapes) == 1, "source changed")
    if n >= 3:
        require(rows[0]["hash"] == rows[1]["hash"], "repeat drift")
    if status == "cache":
        require(rows[0]["hash"] == rows[2]["hash"], "cache flag alone")
    if status == "pass":
        hashes = [r["hash"] for r in rows]
        require(hashes[0] == hashes[3] and hashes[2] == hashes[4] and hashes[0] != hashes[2], "flip/undo")


DEVICE_FAILURE = re.compile(
    r"\b(?:device[_\s-]*lost|vk_error\w*|out[_\s-]*of[_\s-]*(?:(?:device|host)[_\s-]*)?memory)\b"
    r"|VUID-|SYNC-HAZARD-|(?:vk[_\s-]*)?result[^\r\n\d-]*-[1-9]\d*\b",
    re.IGNORECASE,
)


def healthy(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if re.fullmatch(r"(?:vk[_\s-]*)?result", key, re.IGNORECASE):
                if type(item) in (float, int):
                    require(item >= 0 and math.isfinite(item), "negative device status")
                if isinstance(item, str):
                    require(not re.match(r"\s*-\s*[1-9]", item), "negative device status")
            if item is not False:
                healthy(key)
            healthy(item)
    elif isinstance(value, list):
        for item in value:
            healthy(item)
    elif isinstance(value, str):
        require(not DEVICE_FAILURE.search(value), "device diagnostic")
    elif isinstance(value, float):
        require(math.isfinite(value), "non-finite metadata")


def identify(hello, res, gpu):
    api = hello["capabilities"]["backend"]
    front = hello["backend"]
    path = Path(hello["resources_dir"])
    require(path.is_absolute() and path.resolve(strict=True) == res and res.is_dir(), "resource drift")
    require(
        front["api"] == "vulkan"
        and front["available"] is True
        and front["render_core"] == api["render_core"] == "native-vulkan"
        and api["vulkan_api_version"] == "1.2"
        and api["working_precision"] == "float32"
        and api["gpu_available"] is True
        and front["device_name"] == api["gpu"] == gpu
        and bool(gpu)
        and front["math_mode"] == api["math_mode"]
        and api["math_mode"].startswith("Vulkan probe passed"),
        "host backend",
    )
    return api


def execute(arm, host, res, out, tests, gpu):
    require(__debug__, "original assertions required")
    check_code(tests)
    sys.path.insert(0, str(tests))
    import host_linear_print as original
    import host_proof
    import host_smoke

    for mod in (original, host_proof, host_smoke):
        require(Path(mod.__file__).resolve() == tests / (mod.__name__ + ".py"), "import provenance")
    require(not out.exists() and out.resolve() == out and not out.is_symlink(), "fresh output required")
    out.mkdir()
    photo = out / "gate.png"
    done = threading.Event()
    rows = []
    active = set()
    sessions = set()

    clean = threading.Event()

    class Traced(host_smoke.Host):
        def read_frame(self):
            meta, data = super().read_frame()
            healthy(meta)
            return meta, data

        def _drain(self):
            try:
                super()._drain()
                clean.set()
            finally:
                done.set()

        def call(self, method, params=None, payload=b""):
            meta, data = super().call(method, params, payload)
            if meta.get("ok"):
                result = meta["result"]
                if method == "open":
                    sid = result["session"]
                    require(not active and sid not in sessions, "unexpected session")
                    sessions.add(sid)
                    active.add(sid)
                if method == "render_linear_print":
                    require(params["session"] in active, "foreign session")
                    row = frame(params, result, data)
                    put(out / f"p{len(rows)}.f32", data)
                    rows.append(row)
                if method == "close":
                    active.remove(params["session"])
            return meta, data

    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(("SPEKTRA", "VK_", "SPK_", "CR_", "NV_"))
    }
    env.update(SPEKTRAFILM_VULKAN_PIPELINE_CACHE="off", SPEKTRAFILM_VULKAN_SYNC_DISPATCH="1")
    for key in (
        "TEMP",
        "TMP",
        "APPDATA",
        "LOCALAPPDATA",
        "WEBVIEW2_USER_DATA_FOLDER",
        "CLEARROLL_TEST_DATA_DIR",
    ):
        (out / key).mkdir()
        env[key] = str(out / key)
    client = Traced([str(host), "--resources", str(res)], env=env)
    timer = threading.Timer(65, client.p.kill)
    timer.start()
    failure = "pass"
    try:
        hello, _ = original.good(client, "hello")
        api = identify(hello, res, gpu)
        try:
            original.optical_canvas(client, photo)
        except AssertionError as error:
            entry = traceback.extract_tb(error.__traceback__)[-1]
            require(
                Path(entry.filename).resolve() == tests / "host_linear_print.py"
                and entry.name == "sequence",
                "unexpected assertion site",
            )
            line = linecache.getline(entry.filename, entry.lineno).strip()
            require(line in FAILED, "unexpected assertion text")
            failure = FAILED[line]
        require(
            len(active) == int(failure != "pass") and len(sessions) == (2 if failure == "pass" else 1),
            "lifecycle",
        )
        for sid in list(active):
            original.good(client, "close", {"session": sid})
        original.good(client, "shutdown")
        require(not active and client.p.wait(timeout=15) == 0, "host shutdown")
        require(done.wait(2) and clean.is_set(), "undrained diagnostics")
        require(not client.early and client.p.stdout.read(1) == b"", "trailing protocol")
        result = {
            "arm": arm,
            "status": failure,
            "frames": rows,
            "fixture": digest(photo.read_bytes()),
            "gpu": api["gpu"],
            "math": api["math_mode"],
        }
        put(out / "canvas.json", encode(result))
        healthy("\n".join(client.stderr))
        check_frames(rows, arm, failure)
        check_code(tests)
        print(encode(result).decode().strip())
    finally:
        timer.cancel()
        if client.p.poll() is None:
            client.p.kill()
            client.p.wait(timeout=3)
        done.wait(2)
        sys.stderr.write("\n".join(client.stderr) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=ARMS)
    for key in ("host", "resources", "out"):
        parser.add_argument(key, type=Path)
    parser.add_argument("gpu")
    args = parser.parse_args()
    execute(
        args.arm,
        args.host.resolve(),
        args.resources.resolve(),
        args.out.resolve(),
        ROOT / "engine/tests",
        args.gpu,
    )
