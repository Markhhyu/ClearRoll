"""Local-only B1 RAW capture. stdout is an allowlist of anonymous numeric observations."""

import argparse
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import composition as base
import numpy as np
from raw_checks import (
    Blind,
    Reject,
    check,
    compare,
    controls,
    coverage,
    crop,
    decode_tiff,
    exact,
    fit,
    receipt,
    stroke,
)


def emit(**row):
    print(json.dumps(row, allow_nan=False, separators=(",", ":")), flush=True)


def portrait(path):
    # Sony ARW IFD0. This is only a sampling hint. Verify the actual decoded aspect.
    with path.open("rb") as f:
        header = f.read(8)
        check(header[:4] in (b"II*\0", b"MM\0*"), "ARW header")
        endian = "<" if header[:2] == b"II" else ">"
        f.seek(struct.unpack_from(endian + "I", header, 4)[0])
        for _ in range(struct.unpack(endian + "H", f.read(2))[0]):
            tag, kind, n, value = struct.unpack(endian + "HHI4s", f.read(12))
            if tag == 274:
                check(kind == 3 and n == 1, "orientation")
                return struct.unpack_from(endian + "H", value)[0] in (5, 6, 7, 8)
    return False


def order(items):
    if not items:
        return []
    n = len(items)
    return [items[i] for i in dict.fromkeys([n // 4, 3 * n // 4, *range(n)])]


def candidates(root):
    groups = [[], []]
    for path in sorted(root.iterdir(), key=lambda p: (p.name.casefold(), p.name)):
        if path.suffix.lower() != ".arw" or path.is_symlink() or not path.is_file():
            continue
        info = path.stat(follow_symlinks=False)
        if getattr(info, "st_file_attributes", 0) & 0x400 or path.resolve().parent != root:
            continue
        groups[portrait(path)].append(path)
    return [iter(order(group)) for group in groups]


def grid_probe(tool, arm, size):
    w, h = size
    args = {
        "adjustments": {"opticalDodgeBurn": base.layers(arm)},
        "width": w,
        "height": h,
        "with_coverage": True,
    }
    raw = subprocess.run(
        [tool], input=json.dumps(args).encode(), capture_output=True, timeout=base.TIMEOUT, check=True
    ).stdout
    check(len(raw) == w * h * 5, "probe length")
    plane = np.frombuffer(raw, "<f4", w * h).reshape(h, w)
    mask = np.frombuffer(raw, "u1", offset=w * h * 4).reshape(h, w)
    return base.digest(raw), coverage(plane, mask, arm == "mirror"), mask.tobytes()


def decode(surface, reply, payload, size, state, path):
    check(reply["generation"] == state + 1, "generation")
    full = crop(size)
    if surface == "tiff16":
        check(
            not payload
            and reply["bytes"] == path.stat().st_size
            and reply["color_space"] == "sRGB"
            and reply["path"] == str(path)
            and (reply["width"], reply["height"]) == full,
            "export",
        )
        return decode_tiff(path, full)
    image = reply["image"]
    preview = surface == "preview"
    if preview:
        # downscale truncates the live tier, unlike the optical map, which rounds.
        scale = min(1, 1600 / max(size))
        tier = tuple(int(n * scale) for n in size)
        expected = crop(tier)
        check(
            reply["tier"] == "live"
            and reply["process_version"] == 2
            and image["processed"] is True
            and image["geometry"] == base.STATES[state]
            # view::render replaces the tier dimensions with the full canvas.
            and (image["source_width"], image["source_height"]) == size,
            "live",
        )
    else:
        expected = fit(full, 1600)
        check(
            (reply["file_width"], reply["file_height"]) == full
            and reply["bit_depth"] == 16
            and reply["color_space"] == "sRGB",
            "proof",
        )
    w, h = expected
    check(
        (image["width"], image["height"]) == expected
        and image["color_space"] == "sRGB"
        and image["format"] == ("rgba16" if preview else "rgba8")
        and image["row_bytes"] == w * (8 if preview else 4),
        "display",
    )
    rgba = np.frombuffer(payload, "<u2" if preview else "u1").reshape(h, w, 4)
    check(np.all(rgba[:, :, 3] == np.iinfo(rgba.dtype).max), "alpha")
    return rgba[:, :, :3], None, 0


class Capture:
    def __init__(self, build, tool):
        self.exe = build / base.freeze.ARTIFACTS[0]
        self.resources = build / "engine/resources"
        self.tool = tool
        self.device = None
        self.processes = 0
        self.stage = {}
        self.partial = {}

    def session(self, folder, source, surface, arm, states, fixed):
        active = arm != "blank"
        host = base.Host([str(self.exe), "--resources", str(self.resources)], env=base.isolated(folder))
        self.processes += 1
        timer = threading.Timer(base.TIMEOUT, host.p.kill)
        timer.start()
        try:
            hello, _ = base.call(host, "hello")
            device = hello["backend"]
            check(
                device["api"] == "vulkan"
                and device["render_core"] == "native-vulkan"
                and device["available"] is True
                and "optical_dodge_burn" in hello["view_options"]
                and hello["capabilities"]["backend"]["vulkan_api_version"] == "1.2"
                and Path(hello["resources_dir"]).resolve() == self.resources
                and self.device in (None, device),
                "backend",
            )
            self.device = device
            opened, _ = base.call(
                host, "open", {"path": str(source), "params": base.PARAMS, "process_version": 2}
            )
            sid = opened["session"]
            # Process IDs can be recycled after exit. Keep the actual pair local
            # and export only an ordinal assigned to this new process.
            fixed.setdefault("sessions", []).append((host.p.pid, sid))
            size = opened["width"], opened["height"]
            check(
                sid
                and opened["kind"] == "raw"
                and opened["process_version"] == 2
                and opened["full_resolution"] is True
                and min(size) > 0
                and max(size) >= 1600,
                "RAW",
            )
            params = opened["params"]
            base.check_params(params)
            check(fixed.setdefault("open", (size, params)) == (size, params), "open drift")
            grid = fit(size, 1600 if surface == "preview" else 4096)
            images, events = [], []
            for i, state in enumerate(states):
                self.stage.update(index=i)
                args = dict(base.request(surface, arm, state), session=sid)
                path = folder / f"{i}.tif"
                if surface == "proof":
                    args["proof_long_edge"] = 1600
                if surface == "tiff16":
                    args["path"] = str(path)
                reply, data = base.call(host, base.METHOD[surface], args)
                back, _ = base.call(host, "get_params", {"session": sid})
                base.check_params(back["params"])
                check(back["params"] == params, "parameter drift")
                opt = reply["optical_dodge_burn"]
                receipt(reply["print_cached"], opt, arm, i, grid)
                rgb, icc, strips = decode(surface, reply, data, size, state, path)
                if icc:
                    check(fixed.setdefault("icc", icc) == icc, "profile drift")
                images.append(rgb)
                events.append([state, int(reply["print_cached"]), int(opt["uploaded"]), opt["ms"], strips])
            if active:
                small = fit(size, 1024)
                info, mask = base.call(
                    host,
                    "mask_preview",
                    {
                        "session": sid,
                        "process_version": 2,
                        "adjustments": {"localAdjustments": base.layers(arm)},
                        "width": small[0],
                        "height": small[1],
                    },
                )
                check((info["width"], info["height"]) == small, "mask size")
            base.call(host, "close", {"session": sid})
            base.call(host, "shutdown")
            check(host.p.wait(timeout=15) == 0, "exit")
        finally:
            timer.cancel()
            if host.p.poll() is None:
                host.p.kill()
                host.p.wait(timeout=15)
            self.stage["exit"] = host.p.returncode
        signature = center = None
        if active:
            signature, center, _ = grid_probe(self.tool, arm, grid)
            _, _, reference = grid_probe(self.tool, arm, small)
            check(mask == reference, "host coverage")
        return (
            images,
            signature,
            {
                "process": self.processes,
                "events": events,
                "grid": grid if active else [0, 0],
                "center": center,
                "parameter_deltas": 0,
            },
        )

    def surface(self, source, surface, fixed):
        frames, grids, runs, pairs = {}, {}, [], []
        self.partial = {"runs": runs, "pairs": pairs}
        self.stage = {"surface": surface}
        schedule = list(base.schedule())
        expected = [
            (a, "warm", [0, 0, 1, 2, 3]) if i < 0 else (a, f"cold{i}", [i])
            for a in ("brush", "blank")
            for i in range(-1, 4)
        ]
        check(schedule == [*expected, ("mirror", "cold0", [0])], "schedule")
        for arm, label, states in schedule:
            self.stage = {"surface": surface, "arm": arm, "run": label, "index": 0}
            with tempfile.TemporaryDirectory(dir=source.parent) as folder:
                images, grid, row = self.session(Path(folder), source, surface, arm, states, fixed)
            runs.append(dict(arm=arm, run=label, **row))
            if label == "warm":
                frames[arm] = images
                grids[arm] = grid
                for index in (1, 4):
                    if not np.array_equal(images[0], images[index]):
                        raise Reject(
                            "repeat/restore", frame=index, **base.difference(images[0], images[index])
                        )
                if arm == "blank":
                    check(
                        all(not np.array_equal(images[a], images[b]) for a, b in ((1, 2), (1, 3), (2, 3))),
                        "unchanged targets",
                    )
            elif arm == "mirror":
                mirror = images[0]
                wrong = grid
            else:
                state = states[0]
                result = compare(frames[arm][state + 1], images[0], grids[arm], grid)
                if not exact(result):
                    raise Reject(
                        "warm/cold",
                        grid_equal=result["grid_equal"],
                        **base.difference(frames[arm][state + 1], images[0]),
                    )
                pairs.append(dict(arm=arm, state=state, **result))
        # Exact equality above proves the same localization for both members.
        brush, blank = frames["brush"][1:], frames["blank"][1:]
        self.stage = {"surface": surface, "arm": "brush"}
        points = []
        self.partial["strokes"] = points
        for state, (a, b) in enumerate(zip(brush, blank, strict=True)):
            self.stage.update(state=state)
            points.append(stroke(a, b))
        self.stage.update(arm="mirror", state=0)
        mirrored = stroke(mirror, blank[0], True)
        self.stage = {"surface": surface, "arm": "negative"}
        negative = controls(brush, blank, mirror, grids["brush"], wrong, runs[0]["grid"])
        return {
            "surface": surface,
            "output": brush[0].shape[1::-1],
            "runs": runs,
            "pairs": pairs,
            "strokes": points,
            "mirror": mirrored,
            "negative": negative,
        }

    def collect(self, root, scratch):
        check(tuple(base.METHOD) == ("preview", "proof", "tiff16"), "surfaces")
        groups = candidates(root)
        seen = set()
        completed = [0, 0]
        for wanted in (0, 1, 0, 1):
            while True:
                path = next(groups[wanted], None)
                check(path is not None, "insufficient samples", completed=completed)
                key = base.freeze.sha(path)
                if key in seen:
                    continue
                seen.add(key)
                sample = len(seen)
                with tempfile.TemporaryDirectory(dir=scratch) as tmp:
                    source = Path(tmp) / "input.arw"
                    shutil.copyfile(path, source)
                    check(base.freeze.sha(source) == key, "copy")
                    fixed = {}
                    pending = []
                    for surface in base.METHOD:
                        emit(start=sample, surface=surface, processes=self.processes)
                        try:
                            row = self.surface(source, surface, fixed)
                        except Blind as exc:
                            emit(blind=sample, reason=str(exc), stage=self.stage, **exc.numbers)
                            break
                        size = fixed["open"][0]
                        orientation = int(size[1] > size[0])
                        check(size[0] != size[1] and orientation == wanted, "decoded orientation")
                        pending.append(row)
                    else:
                        for row in pending:
                            emit(sample=sample, portrait=orientation, size=size, **row)
                        completed[orientation] += 1
                        break
        check(completed == [2, 2], "sample count")
        return completed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("build", "manifest", "grid-tool", "root-file", "scratch"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    probe = None
    try:
        build = args.build.resolve(strict=True)
        saved = base.load(args.manifest)
        identity = saved["identity"]
        check(identity["toolchain"]["CMAKE_BUILD_TYPE"] == "Release", "Release")
        base.freeze.check_lock(identity, base.freeze.build_manifest(build))
        emit(commit=saved["commit"], release=True, locked=True, vulkan=1.2)
        probe = Capture(build, args.grid_tool.resolve(strict=True))
        location = Path(args.root_file.read_text(encoding="utf-8-sig").strip())
        check(location.is_absolute() and not location.drive.startswith("\\\\"), "local root")
        root, scratch = location.resolve(strict=True), args.scratch.resolve(strict=True)
        check(
            root.is_dir()
            and scratch.is_dir()
            and not scratch.is_relative_to(root)
            and not scratch.is_relative_to(base.ENGINE.parent)
            and not scratch.is_relative_to(build),
            "scratch isolation",
        )
        completed = probe.collect(root, scratch)
        base.freeze.check_lock(identity, base.freeze.build_manifest(build))
        emit(completed=completed, processes=probe.processes, api=1.2)
        return 0
    except Exception as exc:  # noqa: BLE001 - redact arbitrary exceptions at the private boundary
        # Host messages, tracebacks, paths, hashes, stderr and EXIF stay private.
        stage = probe.stage if probe else {}
        partial = probe.partial if probe else {}
        if isinstance(exc, Reject):
            emit(stop=str(exc), stage=stage, partial=partial, **exc.numbers)
        else:
            tb = sys.exc_info()[2]
            lines = []
            while tb:
                lines.append(tb.tb_lineno)
                tb = tb.tb_next
            emit(stop=type(exc).__name__, stage=stage, partial=partial, lines=lines)
        return 2


if __name__ == "__main__":
    sys.exit(main())
