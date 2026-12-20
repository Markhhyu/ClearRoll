"""B1/B2 WP-3E ordinary brush. Capture original B0 host replies, then replay offline."""

import argparse
import hashlib
import json
import os
import struct
import subprocess
import sys
import threading
import zlib
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[2]
sys.path.insert(0, str(ENGINE / "tests"))
sys.path.insert(0, str(ENGINE / "tools/imaging_next"))
import freeze
from host_smoke import Host

METHOD = {"preview": "render_view", "proof": "render_proof", "tiff16": "export_frame"}
PARAMS = dict(
    film_stock="kodak_vision3_50d",
    print_stock="kodak_2393",
    scan_film=False,
    auto_exposure=False,
    grain_seed=12403,
    grain_active=False,
    glare_active=False,
    # Keep the blank on the separate exposure/curves path too (pipeline.cpp).
    print_grain_amount=0,
    halation_active=False,
    enlarger_lens_blur=1,
    contrast_mask_active=False,
    scanner_unsharp_amount=0,
    scanner_lens_blur=0,
    overscan_active=False,
    date_imprint_active=False,
    preview_long_edge=1600,
)
TIMEOUT = 120
IDENTITY = dict(
    geometry_crop_x=0,
    geometry_crop_y=0,
    geometry_crop_w=1,
    geometry_crop_h=1,
    geometry_flip_h=False,
    geometry_flip_v=False,
    geometry_quarter_turns=0,
    geometry_rotation_deg=0,
)
W, H = 320, 240
CROP = dict(x=0.10, y=0.15, width=0.60, height=0.60)
BASE = dict(crop=CROP, flipH=False)
STATES = [BASE, dict(BASE, flipH=True), dict(BASE, crop=dict(CROP, x=0.30, y=0.25)), BASE]


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def save(path, record):
    with path.open("x", encoding="utf8") as stream:
        json.dump(record, stream, allow_nan=False, indent=2)


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def fixture():
    """An asymmetric grey ramp, with a flat patch around the T0 stroke."""

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    y, x = np.indices((H, W))
    plane = 22000 + 60 * x + 30 * y
    plane[42:118, 45:110] = 30000
    rgb = np.repeat(plane[:, :, None], 3, axis=2)
    rgb[:20, -30:, 0] = 60000
    rows = b"".join(b"\0" + row.tobytes() for row in rgb.astype(">u2"))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 16, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows, 0))
        + chunk(b"IEND", b"")
    )


def layers(arm):
    if arm == "blank":
        return []
    points = [[0.22, 0.28], [0.26, 0.30]]
    if arm == "mirror":
        points = [[1 - x, y] for x, y in points]
    return [
        dict(
            kind="brush",
            enabled=True,
            invert=False,
            ev=1.5,
            strokes=[dict(points=points, radius=0.08, feather=0.35, erase=False)],
        )
    ]


def request(surface, arm, state):
    common = dict(
        process_version=2,
        params=PARAMS,
        source_geometry={},
        geometry=STATES[state],
        adjustments={"opticalDodgeBurn": layers(arm)},
        generation=state + 1,
        tier="live" if surface == "preview" else "full",
        display="srgb",
        long_edge=0,
    )
    if surface == "preview":
        return dict(common, format="rgba16", export_intent=False)
    if surface == "proof":
        common["proof_long_edge"] = 192
    return dict(common, format="tiff16", color_space="sRGB", tiff_compression="none")


def schedule():
    for arm in ("brush", "blank"):
        yield arm, "warm", [0, 0, 1, 2, 3]
        for state in range(4):
            yield arm, f"cold{state}", [state]
    yield "mirror", "cold0", [0]


def isolated(folder):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(("CLEARROLL_", "SPK_", "SPEKTRA", "VK_", "OMP_"))
    }
    for key in (
        "APPDATA",
        "LOCALAPPDATA",
        "CLEARROLL_TEST_DATA_DIR",
        "WEBVIEW2_USER_DATA_FOLDER",
        "TEMP",
        "TMP",
        "TMPDIR",
        "XDG_CACHE_HOME",
    ):
        (folder / key).mkdir()
        env[key] = str(folder / key)
    env.update(SPEKTRAFILM_VULKAN_API="1.2", SPEKTRALAB_LOCAL_THREADS="1", OMP_NUM_THREADS="1")
    return env


def call(host, method, args=None):
    header, data = host.call(method, args)
    require(header.get("ok") is True, (method, header.get("error")))
    return header["result"], data


def capture_session(build, out, surface, arm, label, states):
    folder = out / f"{surface}-{arm}-{label}"
    folder.mkdir()
    exe = build / freeze.ARTIFACTS[0]
    source = out / "fixture.png"
    host = Host([str(exe), "--resources", str(build / "engine/resources")], env=isolated(folder))
    timer = threading.Timer(TIMEOUT, host.p.kill)
    timer.start()
    try:
        hello, _ = call(host, "hello")
        save(folder / "hello.json", hello)
        opened, _ = call(host, "open", dict(process_version=2, params=PARAMS, path=str(source)))
        sid = opened["session"]
        save(
            folder / "session.json",
            dict(
                pid=host.p.pid, opened=opened, timeout=TIMEOUT, method=METHOD[surface], source=source.name
            ),
        )
        for index, state in enumerate(states):
            args = dict(request(surface, arm, state), session=sid)
            if surface == "tiff16":
                args["path"] = str(folder / f"{index}.tif")
            reply, data = call(host, METHOD[surface], args)
            if surface == "tiff16":
                require(not data, "unexpected export payload")
            else:
                (folder / f"{index}.rgba").write_bytes(data)
            readback, _ = call(host, "get_params", dict(session=sid))
            save(folder / f"{index}.json", dict(args=args, result=reply, params=readback["params"]))
        # A separate WP-3C coverage observation, after the measurements. No GPU map readback.
        if arm != "blank":
            grid = reply["optical_dodge_burn"]
            _, mask = call(
                host,
                "mask_preview",
                dict(
                    session=sid,
                    process_version=2,
                    adjustments=dict(localAdjustments=layers(arm)),
                    width=grid["width"],
                    height=grid["height"],
                ),
            )
            (folder / "mask.u8").write_bytes(mask)
        call(host, "close", dict(session=sid))
        call(host, "shutdown")
        code = host.p.wait(timeout=15)
        require(code == 0, f"host exit {code}")
        save(folder / "exit.json", code)
    finally:
        timer.cancel()
        if host.p.poll() is None:
            host.p.kill()
            host.p.wait(timeout=15)
        (folder / "host.log").write_text("\n".join(host.stderr), encoding="utf8")


def capture(build, lock, out, grid_tool):
    require(not out.is_relative_to(ENGINE.parent) and not out.is_relative_to(build), "external output only")
    saved = load(lock)
    freeze.check_lock(saved["identity"], freeze.build_manifest(build))
    out.mkdir()
    (out / "fixture.png").write_bytes(fixture())
    save(
        out / "run.json",
        dict(
            manifest=freeze.sha(lock),
            commit=saved["commit"],
            probe=freeze.sha(Path(__file__)),
            grid_tool=freeze.sha(grid_tool),
            host=saved["identity"]["binaries"][freeze.ARTIFACTS[0]],
            input=freeze.sha(out / "fixture.png"),
            recalculateEffectsAfterCrop=False,
            parameterDelta={},
            api="1.2",
            threads=1,
        ),
    )
    for arm in ("brush", "mirror"):
        plane = subprocess.run(
            [grid_tool],
            input=json.dumps(request("preview", arm, 0)).encode(),
            stdout=subprocess.PIPE,
            check=True,
            timeout=15,
        ).stdout
        require(len(plane) == W * H * 4, "short WP-3E plane")
        (out / f"{arm}.f32").write_bytes(plane)
    for surface in METHOD:
        for arm, label, states in schedule():
            print(surface, arm, label, flush=True, file=sys.stderr)
            capture_session(build, out, surface, arm, label, states)
    freeze.check_lock(saved["identity"], freeze.build_manifest(build))
    save(out / "checked.json", dict(manifest=freeze.sha(lock), files=inventory(out)))


def inventory(out):
    return {
        p.relative_to(out).as_posix(): freeze.sha(p)
        for pattern in ("*.f32", "run.json", "fixture.png", "*/*.json", "*/*.rgba", "*/*.tif", "*/*.u8")
        for p in out.glob(pattern)
    }


def tiff16(raw):
    """Only the host's uncompressed, single-strip, little-endian RGB16 output."""
    require(raw[:4] == b"II*\0", "TIFF header")
    offset = struct.unpack_from("<I", raw, 4)[0]
    fields = {}
    for i in range(struct.unpack_from("<H", raw, offset)[0]):
        tag, kind, count, value = struct.unpack_from("<HHII", raw, offset + 2 + 12 * i)
        require(tag not in fields, "duplicate TIFF tag")
        fields[tag] = kind, count, value

    def scalar(tag, default=None):
        kind, count, value = fields.get(tag, (3, 1, default))
        require(count == 1 and kind in (3, 4) and value is not None, f"TIFF tag {tag}")
        return value

    require(
        fields[258][:2] == (3, 3)
        and struct.unpack_from("<3H", raw, fields[258][2]) == (16,) * 3
        and (scalar(259), scalar(262), scalar(274, 1), scalar(277), scalar(284, 1)) == (1, 2, 1, 3, 1),
        "TIFF encoding",
    )
    w, h, start, size = map(scalar, (256, 257, 273, 279))
    require(size == w * h * 6 and start + size <= len(raw), "TIFF strip")
    kind, count, profile = fields[34675]
    require(
        kind == 7
        and count >= 128
        and profile + count <= len(raw)
        and raw[profile + 36 : profile + 40] == b"acsp",
        "ICC profile",
    )
    return (
        np.frombuffer(raw, "<u2", count=w * h * 3, offset=start).reshape(h, w, 3),
        digest(raw[profile : profile + count]),
    )


def pixels(folder, surface, i, result, state):
    icc = None
    if surface == "tiff16":
        path = folder / f"{i}.tif"
        require(result["bytes"] == path.stat().st_size and result["color_space"] == "sRGB", "TIFF file")
        require(result["generation"] == state + 1, "TIFF generation")
        data, icc = tiff16(path.read_bytes())
        require(data.shape[:2] == (result["height"], result["width"]), "TIFF dimensions")
    else:
        image = result["image"]
        w, h = image["width"], image["height"]
        preview = surface == "preview"
        require(
            image["format"] == ("rgba16" if preview else "rgba8")
            and image["color_space"] == "sRGB"
            and result["generation"] == state + 1
            and image["row_bytes"] == w * (8 if preview else 4),
            "display format",
        )
        if preview:
            require(
                result["tier"] == "live"
                and result["process_version"] == 2
                and image["geometry"] == STATES[state],
                "preview geometry",
            )
        else:
            require(
                (result["file_width"], result["file_height"], result["bit_depth"], result["color_space"])
                == (192, 144, 16, "sRGB"),
                "proof target",
            )
        data = np.fromfile(folder / f"{i}.rgba", "<u2" if preview else "u1").reshape(h, w, 4)
        require(np.all(data[:, :, 3] == np.iinfo(data.dtype).max), "alpha")
    require(data.shape[:2] == (144, 192), "unexpected crop")
    return data, icc


def difference(a, b):
    require(a.shape == b.shape and a.dtype == b.dtype, "pixel layout mismatch")
    # pixels() checks opaque alpha separately. Use the same RGB denominator for all surfaces.
    delta = np.abs(a[:, :, :3].astype(np.int32) - b[:, :, :3])
    y, x, c = map(int, np.unravel_index(delta.argmax(), delta.shape))
    return dict(
        max=int(delta.max()),
        mean=float(delta.mean()),
        p95=float(np.percentile(delta, 95)),
        count=int(np.count_nonzero(delta)),
        worst_xyc=[x, y, c] if delta.any() else None,
    )


def location(weights):
    h, w = weights.shape
    total = weights.sum()
    if not total:
        return None
    return [
        float((weights.sum(axis=axis) @ (np.arange(n) + 0.5)) / (n * total))
        for axis, n in enumerate((w, h))
    ]


def stroke(active, blank):
    weight = np.abs(active[:, :, :3].astype(np.int32) - blank[:, :, :3]).max(axis=2)
    y, x = np.indices(weight.shape)
    far = np.hypot((x + 0.5) / weight.shape[1] - 0.24, (y + 0.5) / weight.shape[0] - 0.29) > 0.20
    return dict(center=location(weight), peak=int(weight.max()), far=int(weight[far].max()))


def on_target(point, x=0.24):
    return point is not None and abs(point[0] - x) <= 0.03 and abs(point[1] - 0.29) <= 0.03


def grid_check(plane, mask, arm):
    require(
        plane.shape == mask.shape == (H, W)
        and np.isfinite(plane).all()
        and plane.min() == 0
        and plane.max() == 1.5,
        "EV grid",
    )
    require(on_target(location(plane), 0.76 if arm == "mirror" else 0.24), "grid center")
    require(np.max(np.abs(plane.astype(float) * 170 - mask)) <= 0.5001, "grid coverage")
    return dict(
        cpu_f32=digest(plane.tobytes()),
        mask_u8=digest(mask.tobytes()),
        center=location(plane),
        gpu_readback=None,
    )


def compare(target, sample):
    expected, expected_grid = target
    observed, grid = sample
    delta = difference(expected, observed)
    return dict(delta, grid_equal=grid == expected_grid, equal=delta["max"] == 0 and grid == expected_grid)


def controls(frames):
    brush, grid = frames["brush", "cold0", 0]
    mirror, wrong = frames["mirror", "cold0", 0]
    blank = frames["blank", "cold0", 0][0]
    p2 = stroke(brush, blank)
    require(on_target(p2["center"]) and p2["far"] == 0, ("P2 localization", p2))
    require(on_target(stroke(mirror, blank)["center"], 0.76), "N2 mirror not visible")
    changed = brush.copy()
    changed[0, 0, 0] ^= 2
    target = (brush, grid)
    # Substitute stale print coordinates, then apply the requested horizontal flip.
    flip_blank = frames["blank", "cold1", 0][0]
    residual = brush.astype(np.int32) - blank
    stale = np.clip(flip_blank + residual[:, ::-1], 0, np.iinfo(brush.dtype).max).astype(brush.dtype)
    stale_point = stroke(stale, flip_blank)["center"]
    require(
        on_target(stale_point, 0.76) and stale_point[0] - p2["center"][0] >= 0.40,
        ("N1 stale flip", stale_point),
    )
    # T2 moves the crop origin right by 64 and down by 24 source pixels.
    # Keep the target background, project only the old stroke in the overlap.
    moved = frames["blank", "cold2", 0][0].copy()
    overlap = moved[:-24, :-64]
    overlap[:] = np.clip(overlap + residual[24:, 64:], 0, np.iinfo(brush.dtype).max)
    moved_point = stroke(moved, frames["blank", "cold2", 0][0])["center"]
    require(moved_point and moved_point[0] < 0.03, ("N1 clipped stroke", moved_point))
    checks = dict(
        stale_flip=compare(frames["brush", "cold1", 0], (stale, grid)),
        stale_crop=compare(frames["brush", "cold2", 0], (moved, grid)),
        mirror_grid=compare(target, (brush, wrong)),
        mirror_pixels=compare(target, (mirror, grid)),
        two_codes=compare(target, (changed, grid)),
    )
    require(all(not check["equal"] for check in checks.values()), ("insensitive", checks))
    return dict(p2=p2, stale_center=stale_point, clipped_center=moved_point, rejected=checks)


def check_params(actual):
    expected = {**PARAMS, **IDENTITY}
    delta = {
        k: actual.get(k)
        for k, v in expected.items()
        if actual.get(k) != v or type(actual.get(k)) is not type(v)
    }
    require(not delta, ("parameter delta", delta))


def observe(folder, surface, arm, label, states, device, frames, params):
    opened = load(folder / "session.json")
    info = opened["opened"]
    hello = load(folder / "hello.json")
    backend = hello["backend"]
    require(
        opened["source"] == "fixture.png"
        and opened["method"] == METHOD[surface]
        and opened["timeout"] == TIMEOUT
        and info["params"] == params
        and info["session"]
        and load(folder / "exit.json") == 0
        and info["process_version"] == 2
        and (info["width"], info["height"]) == (W, H),
        "open/exit",
    )
    require(
        backend["api"] == "vulkan"
        and backend["render_core"] == "native-vulkan"
        and backend["available"] is True
        and "optical_dodge_burn" in hello["view_options"]
        and hello["capabilities"]["backend"]["vulkan_api_version"] == "1.2"
        and backend == device,
        "hello",
    )
    grid = None
    if arm != "blank":
        grid = grid_check(
            np.fromfile(folder.parent / f"{arm}.f32", "<f4").reshape(H, W),
            np.fromfile(folder / "mask.u8", "u1").reshape(H, W),
            arm,
        )
    rows = []
    for i, state in enumerate(states):
        record = load(folder / f"{i}.json")
        args = record["args"]
        expected = dict(request(surface, arm, state), session=info["session"])
        if surface == "tiff16":
            destination = args["path"]
            require(
                destination == record["result"]["path"]
                and destination.replace(chr(92), "/").endswith(f"/{folder.name}/{i}.tif"),
                "TIFF destination",
            )
            expected["path"] = destination
        require(args == expected, ("request", folder.name, i))
        check_params(record["params"])
        require(record["params"] == params, "readback drift")
        result = record["result"]
        optical = result["optical_dodge_burn"]
        hit = result["print_cached"]
        require(
            type(hit) is bool
            and type(optical["uploaded"]) is bool
            and optical["active"] is (arm != "blank")
            and optical["ms"] >= 0,
            "optical fields",
        )
        dims = (optical["width"], optical["height"], optical["bytes"])
        require(dims == ((W, H, W * H * 4) if grid else (0, 0, 0)), ("grid dimensions", dims))
        if i == 0:
            require(not hit and optical["uploaded"] == bool(grid), "not cold")
        if i == 1:
            require(hit and not optical["uploaded"] and optical["ms"] == 0, "P2 miss")
        data, icc = pixels(folder, surface, i, result, state)
        frames[arm, label, i] = data, grid
        rows.append(
            dict(
                session=info["session"],
                pid=opened["pid"],
                arm=arm,
                run=label,
                index=i,
                state=state,
                tier=args["tier"],
                print_cached=hit,
                optical=optical,
                grid=grid,
                pixels=digest(data.tobytes()),
                icc=icc,
            )
        )
    return rows


def evaluate(frames, rows):
    for row in rows:
        optical = row["optical"]
        if optical["uploaded"]:
            require(not row["print_cached"], "contradictory upload and print hit")
        else:
            require(optical["ms"] == 0, "contradictory raster time without upload")
    for arm in ("brush", "blank"):
        require(compare(frames[arm, "warm", 0], frames[arm, "warm", 1])["equal"], "P2 repeat")
        require(compare(frames[arm, "cold0", 0], frames[arm, "cold3", 0])["equal"], "cold restore")
    checks = controls(frames)
    results = []
    for state in range(4):
        label = f"cold{state}"
        warm = frames["brush", "warm", state + 1]
        cold = frames["brush", label, 0]
        base = frames["blank", label, 0]
        require(compare(base, frames["blank", "warm", state + 1])["equal"], "P1 blank")
        expected = stroke(cold[0], base[0])
        require(on_target(expected["center"]) and expected["far"] == 0, ("cold center", state, expected))
        pair = compare(cold, warm)
        row = rows[state + 1]
        results.append(
            dict(
                state=state,
                geometry=STATES[state],
                triggered=row["print_cached"],
                uploaded=row["optical"]["uploaded"],
                cold=expected,
                warm=stroke(warm[0], base[0]),
                comparison=pair,
            )
        )
    return dict(
        rows=rows,
        controls=checks,
        pairs=results,
        consistent=all(p["comparison"]["equal"] for p in results),
        all_hits=all(p["triggered"] for p in results),
    )


def replay(out, lock):
    run = load(out / "run.json")
    saved = load(lock)
    freeze.validate_cases(saved["identity"]["cases"])
    checked = load(out / "checked.json")
    require(checked["files"] == inventory(out), "capture contents changed")
    require(
        run["manifest"] == checked["manifest"] == freeze.sha(lock)
        and run["host"] == saved["identity"]["binaries"][freeze.ARTIFACTS[0]]
        and run["commit"] == saved["commit"]
        and run["recalculateEffectsAfterCrop"] is False
        and run["parameterDelta"] == {}
        and run["api"] == "1.2"
        and run["threads"] == 1
        and run["input"] == freeze.sha(out / "fixture.png") == digest(fixture()),
        "run identity",
    )
    device = load(out / "preview-brush-warm/hello.json")["backend"]
    params = load(out / "preview-brush-warm/session.json")["opened"]["params"]
    check_params(params)
    pids = set()
    report = dict(run=run, backend=device, params=PARAMS, layers=layers("brush"), surfaces={})
    for surface in METHOD:
        frames, rows = {}, []
        for arm, label, states in schedule():
            folder = out / f"{surface}-{arm}-{label}"
            batch = observe(folder, surface, arm, label, states, device, frames, params)
            pid = batch[0]["pid"]
            require(pid > 0 and pid not in pids, "process identity ambiguous")
            pids.add(pid)
            rows.extend(batch)
        require(len({row["icc"] for row in rows}) == 1, "ICC drift")
        report["surfaces"][surface] = evaluate(frames, rows)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--capture", type=Path, metavar="BUILD")
    parser.add_argument("--grid-tool", type=Path)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    out = args.directory.resolve()
    if args.capture:
        if not args.grid_tool:
            parser.error("capture requires --grid-tool")
        capture(args.capture.resolve(), args.manifest, out, args.grid_tool.resolve())
    report = replay(out, args.manifest)
    print(json.dumps(report, allow_nan=False))
    if not all(s["consistent"] for s in report["surfaces"].values()):
        return 1
    return 0 if all(s["all_hits"] for s in report["surfaces"].values()) else 3


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (
        ValueError,
        KeyError,
        OSError,
        EOFError,
        TypeError,
        struct.error,
        subprocess.SubprocessError,
    ) as error:
        print(f"INVALID: {error}", file=sys.stderr)
        sys.exit(2)
