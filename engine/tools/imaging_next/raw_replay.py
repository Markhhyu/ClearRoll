"""Local-only PV2 RAW round trip. Use approved copies and a fresh private output directory."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import sys
from tempfile import TemporaryDirectory
from threading import Timer
from time import perf_counter

from freeze import ROOT, build_manifest, check_lock, sha

sys.path.insert(0, str(ROOT / "engine/tests"))
from host_smoke import Host

FILM = "kodak_vision3_50d"
ALTERNATE = "kodak_vision3_250d"
RECIPE = {"film_stock": FILM, "print_stock": "kodak_2383", "auto_exposure": False,
          "grain_active": False, "halation_active": False, "glare_active": False}


class ReplayError(ValueError):
    """Messages here must never contain input paths, metadata or host diagnostics."""


def require(ok, reason):
    if not ok:
        raise ReplayError(reason)


def rgb_digest(path, width, height):
    """Read uncompressed RGB16 strips in row order. Digest the ICC profile separately."""
    with path.open("rb") as f:
        require(f.read(4) == b"II*\x00", "invalid TIFF header")
        f.seek(struct.unpack("<I", f.read(4))[0])
        tags = {}
        for _ in range(struct.unpack("<H", f.read(2))[0]):
            tag, kind, count, value = struct.unpack("<HHII", f.read(12))
            require(tag not in tags, "duplicate TIFF tag")
            tags[tag] = (kind, count, value)
        for key, expected in ((256, width), (257, height), (259, 1), (262, 2), (277, 3), (274, 1), (284, 1)):
            require(tags[key][1:] == (1, expected), f"wrong TIFF field {key}")
        require(tags.get(317, (3, 1, 1)) == (3, 1, 1), "unexpected TIFF predictor")
        require(tags[258][:2] == (3, 3), "expected three channels")
        f.seek(tags[258][2])
        require(struct.unpack("<HHH", f.read(6)) == (16, 16, 16), "wrong bit depth")
        kind, count, offset = tags[34675]
        require(kind == 7 and 128 <= count <= 16 * 1024 * 1024, "invalid ICC size")
        f.seek(offset)
        icc = f.read(count)
        require(len(icc) == count and icc[36:40] == b"acsp" and icc[16:20] == b"RGB ", "invalid RGB ICC")
        rows = tags[278][2]
        require(0 < rows <= height, "invalid rows per strip")
        strips = (height + rows - 1) // rows

        def values(key):
            typ, n, value = tags[key]
            require(typ == 4 and n == strips, f"invalid strip table {key}")
            if n == 1:
                return (value,)
            f.seek(value)
            return struct.unpack(f"<{n}I", f.read(4 * n))

        digest = hashlib.sha256()
        end = 0
        for i, (start, length) in enumerate(zip(values(273), values(279))):
            require(start >= end and length == width * min(rows, height - i * rows) * 6,
                    "overlapping or incorrectly sized strips")
            f.seek(start)
            data = f.read(length)
            require(len(data) == length, "truncated pixel data")
            digest.update(data)
            end = start + length
        return digest.hexdigest(), hashlib.sha256(icc).hexdigest()


def validate_preview(frame, pixels, cached, source_size):
    image = frame["image"]
    w, h = image["width"], image["height"]
    require(frame["process_version"] == 2 and frame["print_cached"] is cached, "PV2/cache mismatch")
    require(frame["tier"] == "full" and image["processed"] is True and image["format"] == "rgba16"
            and image["row_bytes"] == w * 8 and image["color_space"] == "sRGB", "preview format")
    width, height = source_size
    require(max(w, h) == 1200 and min(w, h) > 0 and len(pixels) == w * h * 8
            and abs(w * height - h * width) <= max(source_size), "broken preview")
    return [w, h]


def exercise(host, photo, resources):
    timings = {}

    def call(method, args=None, *, label=None):
        start = perf_counter()
        reply, pixels = host.call(method, args)
        if label:
            timings[label] = round((perf_counter() - start) * 1000, 2)
        require(reply.get("ok"), f"{method} failed")
        return reply["result"], pixels

    hello, _ = call("hello")
    device = hello["backend"]
    require(device["available"] and device["api"] == "vulkan" and device["render_core"] == "native-vulkan"
            and hello["capabilities"]["backend"]["vulkan_api_version"] == "1.2"
            and Path(hello["resources_dir"]).resolve() == resources, "wrong backend or resources")
    probe, _ = call("probe", {"path": str(photo)})
    width, height = probe["width"], probe["height"]
    require(probe["kind"] == "raw" and min(width, height) > 0 and max(width, height) >= 1200,
            "large camera RAW required")

    def open_copy(label):
        opened, _ = call("open", {"path": str(photo), "params": RECIPE, "process_version": 2}, label=label)
        require(opened["kind"] == "raw" and (opened["width"], opened["height"]) == (width, height)
                and opened["process_version"] == 2 and opened["full_resolution"] is True,
                "unexpected decoded frame")
        return opened["session"]

    preview_size = None

    def view(session, film, cached, label):
        nonlocal preview_size
        params, _ = call("get_params", {"session": session})
        require(all(params["params"][k] == v for k, v in dict(RECIPE, film_stock=film).items()),
                "unexpected recipe")
        frame, pixels = call("render_view", {"session": session, "tier": "full", "long_edge": 1200,
                                             "format": "rgba16", "display": "srgb"}, label=label)
        size = validate_preview(frame, pixels, cached, (width, height))
        require(preview_size in (None, size), "preview size changed")
        preview_size = size
        return hashlib.sha256(pixels).hexdigest()

    session = open_copy("open")
    first = view(session, FILM, False, "first")
    require(view(session, FILM, True, "cached") == first, "repeat differs")
    call("set_params", {"session": session, "delta": {"film_stock": ALTERNATE}})
    changed = view(session, ALTERNATE, False, "alternate")
    require(changed != first, "switch had no effect")
    call("set_params", {"session": session, "delta": {"film_stock": FILM}})
    require(view(session, FILM, False, "restore") == first, "restore differs")
    call("close", {"session": session})
    session = open_copy("reopen")
    require(view(session, FILM, False, "reopened_frame") == first, "reopen differs")
    target = photo.with_suffix(".tif")
    effective, _ = call("get_params", {"session": session})
    saved, payload = call("export_frame", {"session": session, "path": str(target),
                                           "params": effective["params"], "process_version": 2,
                                           "format": "tiff16", "color_space": "sRGB",
                                           "source_path": str(photo), "long_edge": 0}, label="export")
    require(not payload and (saved["width"], saved["height"]) == (width, height), "resized export")
    require(saved["color_space"] == "sRGB" and saved["bytes"] == target.stat().st_size, "export metadata")
    exported, profile = rgb_digest(target, width, height)
    require(profile == sha(resources / "io/sRGB.icc"), "wrong sRGB profile")
    require(view(session, FILM, True, "after_export") == first, "export changed preview")
    memory, _ = call("memory_report")
    call("close", {"session": session})
    call("shutdown")
    require(host.p.wait(timeout=15) == 0, "host shutdown failed")
    return {"size": [width, height], "preview_size": preview_size, "preview": first,
            "alternate": changed, "rgb16": exported, "icc": profile,
            "ms": timings, "peak_working_set": memory.get("process_peak_rss_bytes")}


def replay(build, source, out):
    before = sha(source)
    with TemporaryDirectory(dir=out) as tmp:
        photo = Path(tmp) / ("frame" + source.suffix)
        shutil.copyfile(source, photo)
        require(before == sha(photo), "input copy differs")
        env = {k: v for k, v in os.environ.items() if not k.startswith(
            ("SPK_", "SPEKTRAFILM_", "CLEARROLL_HOST_"))}
        for key in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "CLEARROLL_TEST_DATA_DIR",
                    "WEBVIEW2_USER_DATA_FOLDER"):
            env[key] = tmp
        env.update(SPEKTRAFILM_VULKAN_API="1.2", SPEKTRAFILM_VULKAN_PIPELINE_CACHE="off")
        resources = build / "engine/resources"
        host = Host([str(build / "engine/host/clearroll-host.exe"), "--resources", str(resources)], env=env)
        timer = Timer(300, host.p.kill)
        timer.start()
        try:
            result = exercise(host, photo, resources)
        finally:
            timer.cancel()
            if host.p.poll() is None:
                host.p.kill()
                host.p.wait(timeout=15)
        require(before == sha(source) == sha(photo), "RAW changed")
    return dict(result, input_sha256=before)


def compare(rows, previous):
    require(len(rows) == len(previous) > 0, "sample count mismatch")
    for index, (a, b) in enumerate(zip(rows, previous), 1):
        for key in ("input_sha256", "size", "preview_size", "preview", "alternate", "rgb16", "icc"):
            require(a[key] == b[key], f"sample {index} differs in {key}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("build", "manifest", "out"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--copies", type=Path, nargs="+", required=True)
    args = parser.parse_args()
    build, out = args.build.resolve(strict=True), args.out.resolve()
    sources = [p.resolve(strict=True) for p in args.copies]
    for directory in [ROOT, build, *(p.parent for p in sources)]:
        require(not out.is_relative_to(directory), "use a separate private output directory")
    manifest_sha = sha(args.manifest)
    identity = json.loads(args.manifest.read_text(encoding="utf8"))["identity"]
    check_lock(identity, build_manifest(build))
    out.mkdir(parents=True, exist_ok=False)
    rows = []
    for i, source in enumerate(sources, 1):
        print(f"Checking sample {i}", flush=True)
        rows.append(replay(build, source, out))
        print(i, rows[-1]["size"], rows[-1]["ms"], flush=True)
    require(len({r["input_sha256"] for r in rows}) == len(rows), "duplicate inputs")
    check_lock(identity, build_manifest(build))
    require(sha(args.manifest) == manifest_sha, "manifest changed")
    report = {"manifest_sha256": manifest_sha, "script_sha256": sha(Path(__file__)),
              "recipe": RECIPE, "rows": rows}
    if args.compare:
        prior_bytes = args.compare.read_bytes()
        prior = json.loads(prior_bytes)
        require(all(prior[k] == report[k] for k in ("script_sha256", "recipe")), "replay method changed")
        compare(rows, prior["rows"])
        report["compared_sha256"] = hashlib.sha256(prior_bytes).hexdigest()
    (out / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf8")


if __name__ == "__main__":
    try:
        main()
    except ReplayError as error:
        sys.exit(f"RAW check failed: {error}")
    except Exception as error:
        # File errors can name private inputs. EOFError can include the host's full stderr.
        sys.exit(f"RAW check failed ({type(error).__name__})")
