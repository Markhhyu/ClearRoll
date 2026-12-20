"""One subprocess per check. The coordinator owns cwd, environment and timeout."""
from __future__ import annotations

import itertools
import json
import os
from pathlib import Path
import runpy
import sys
import threading

from run import ORIGINAL, PIN, TESTS

sys.path.insert(0, str(TESTS))


def catalog(resources):
    from minilab_catalog_check import check, profile_hash_matches

    problems, entries, tables = check(resources)
    index = json.loads((resources / "minilab/index.json").read_text(encoding="utf-8"))
    pair = "kodak_portra_400|kodak_portra_endura"
    spaces = index["pairs"][pair]
    pin = spaces["sRGB"]["film_hash"]
    data = (resources / "profiles/kodak_portra_400.json").read_bytes().replace(b"\r\n", b"\n")
    # A deliberately incomplete fixture never points at staged tables or overwrites a pin.
    fixture = Path("missing-table/minilab")
    fixture.mkdir(parents=True)
    (fixture / "index.json").write_text(json.dumps({"version": 1, "pairs": {pair: spaces}}),
                                       encoding="utf-8")
    missing, count, _ = check(fixture.parent)
    checks = {
        "complete_catalog": not problems and entries > 0 and tables > 0,
        "lf": profile_hash_matches(data, pin),
        "crlf": profile_hash_matches(data.replace(b"\n", b"\r\n"), pin),
        "changed_content_rejected": not profile_hash_matches(data + b"x", pin),
        "missing_tables_rejected": count == len(spaces) == len(missing)
        and all("missing " in reason for reason in missing),
    }
    return checks, dict(entries=entries, tables=tables, errors=problems, negative_control=missing)


def heads(engine, optical):
    import numpy as np
    from phase1_realism_checks import BASE_COLOR

    patch = np.full((64, 64, 3), [0.35, 0.18, 0.08], np.float32)
    paths = []
    diffs = {}
    for shift in (0.0, 0.4):
        frames = {}
        for head in ("custom", "durst_digital_light", "edmund_optics", "thorlabs"):
            params = dict(BASE_COLOR, enlarger_dichroics=head, m_filter_shift=shift, y_filter_shift=shift)
            with engine.open(patch, params) as session:
                frames[head] = session.render("full")[0][..., :3].astype(np.int32)
                nodes = session.progress()["node_times"]
                paths.append([k for k in nodes if k in ("printing.minilab", "printing.develop.print_curves")])
        diffs[str(shift)] = {a + "|" + b: int(np.abs(frames[a] - frames[b]).max())
                            for a, b in itertools.combinations(frames, 2)}
    expected = "printing.develop.print_curves" if optical else "printing.minilab"
    checks = {"actual_path": all(path == [expected] for path in paths)}
    if optical:
        checks["all_pairs_over_5"] = min(diffs["0.4"].values()) > 5
    else:
        checks["unshifted_identity"] = max(diffs["0.0"].values()) == 0
        checks["shifted_response"] = max(diffs["0.4"].values()) > 0
    return checks, dict(paths=paths, max_16bit_by_shift=diffs)


def lens_spot(engine):
    import numpy as np
    from lens_aberrations_engine_checks import LENS, centroid, render, spot

    x, y = int(768 * 0.88), 256
    image = spot(512, 768, x, y)
    base = render(engine, image, {})
    disabled = render(engine, image, {"lens_aberrations_active": False, "lens_lateral_ca_r": 2.0})
    red = render(engine, image, {**LENS, "lens_lateral_ca_r": 2.0})
    def centers(frame):
        return [centroid(frame[..., i], x, y)[0] for i in range(3)]
    zero, active = centers(base), centers(red)
    # Full-chain control only. Do not turn the existing green-channel failure into a pass.
    return {"disabled_exact": np.array_equal(base, disabled), "red_moves": active[0] > zero[1] + 0.2}, {
        "base_x": zero, "red_only_x": active, "green_shift_px": active[1] - zero[1],
        "original_green_under_0.15": abs(active[1] - zero[1]) < 0.15,
    }


def scan_backend(hello):
    # The host owns API selection. The engine capabilities report the negotiated version.
    backend = hello["backend"]
    caps = (hello.get("capabilities") or {}).get("backend", {})
    native = (backend.get("available") is True and backend.get("api") == "vulkan"
              and backend.get("render_core") == caps.get("render_core") == "native-vulkan")
    return native, {**backend, "vulkan_api_version": caps.get("vulkan_api_version")}


def scan_metrics(frames):
    import numpy as np
    base, scan, both, viewing = frames
    delta = np.abs(scan - base).max(axis=1)
    return dict(peak=float(delta.max()), over_002=int((delta > .002).sum()),
                same=float(np.abs(scan - both).max()), view_a=float(np.abs(viewing - base).max()))


def scan(host_path, resources, chart):
    import numpy as np
    from host_proof import good
    from host_smoke import Host
    sys.path.insert(0, str(TESTS.parent / "tools/film_assessment"))
    from assess_film import ADJ, DECODE, EFFECTS_OFF, GEOM, gray_flat, save_png

    if chart:
        tiles = [[205,155,134], [171,112,90], [241,202,176], [108,70,55], [211,120,110], [192,89,76],
                 [143,57,57], [228,171,97], [75,132,89], [50,85,65], [168,192,118], [187,215,230],
                 [97,162,211], [48,83,165], [134,88,159], [66,176,175]]
        tiles += [[v] * 3 for v in (24, 60, 95, 118, 160, 196, 223, 247)]
        rgb = np.full((10, 8, 3), 160, np.uint8)
        rgb[:3] = rgb[7:] = np.array(tiles).reshape(3, 8, 3)
        image = rgb.repeat(48, 0).repeat(64, 1)
    else:
        image = gray_flat(160, 128)
    path = save_png(image, "control.png")
    host = Host([str(host_path), "--resources", str(resources)])
    try:
        hello, _ = good(host, "hello")
        native, backend = scan_backend(hello)
        schema, _ = good(host, "params_schema")
        defaults = {f["name"]: f["default"] for f in schema["fields"] if "default" in f}
        checks = {"native": native,
                  "default_pair": (defaults["film_stock"], defaults["print_stock"])
                  == ("kodak_portra_400", "kodak_portra_endura")}
        results = {}
        for pv, tier in itertools.product((1, 2), ("live", "full")):
            frames = []
            for changes in ({}, dict(scan_illuminant="D65"),
                            dict(scan_illuminant="D65", viewing_illuminant="D65"),
                            dict(viewing_illuminant="A")):
                params = {**defaults, **EFFECTS_OFF, **changes}
                opened, _ = good(host, "open", dict(path=path, params=params, decode=DECODE, process_version=pv))
                sid = opened["session"]
                request = dict(session=sid, params=params, adjustments=ADJ, geometry=GEOM, tier=tier,
                               display="srgb", long_edge=512, format="rgba16", process_version=pv)
                header, data = good(host, "render_view", request)
                good(host, "close", {"session": sid})
                h, w = header["image"]["height"], header["image"]["width"]
                if header["process_version"] != pv or (h, w) != image.shape[:2]:
                    raise ValueError("wrong process version or chart dimensions")
                rgb = np.frombuffer(data, "<u2").reshape(h, w, 4)[..., :3] / 65535.
                frames.append(rgb[24:144:48, 32::64].reshape(24, 3) if chart else rgb.mean((0, 1))[None, :])
            key = f"pv{pv}_{tier}"
            results[key] = m = scan_metrics(frames)
            checks[key + "_scan"] = m["peak"] > .002
            checks[key + "_view"] = m["view_a"] > .01
            checks[key + "_no_double_adaptation"] = m["same"] < .0002
        good(host, "shutdown")
        checks["shutdown"] = host.p.wait(timeout=10) == 0
        return checks, dict(samples=24 if chart else 1, results=results, backend=backend)
    finally:
        if host.p.poll() is None:
            host.p.kill()
            host.p.wait(timeout=10)
        if host.stderr:
            print("\n".join(host.stderr[-20:]), file=sys.stderr)


def main(name, host, library, resources):
    if name in ORIGINAL:
        script = ORIGINAL[name][0]
        sys.argv = [str(TESTS / script), "--resources", str(resources)]
        if script != PIN:
            sys.argv.extend(["--library", str(library)])
        runpy.run_path(sys.argv[0], run_name="__main__")
        raise RuntimeError(f"{script} did not exit")
    if name == "catalog":
        checks, metrics = catalog(resources)
    elif name.startswith("scan_"):
        checks, metrics = scan(host, resources, name == "scan_chart")
    else:
        from spk_ctypes import Engine
        with Engine(library=library, resources=resources) as engine:
            checks, metrics = lens_spot(engine) if name == "lens_spot" else heads(engine, name == "heads_optical")
            metrics["build"] = engine.build_info
    evidence = dict(id=name, checks=checks, metrics=metrics)
    Path("evidence.json").write_text(json.dumps(evidence, allow_nan=False), encoding="utf-8")
    return int(not all(checks.values()))


def parent_watch():
    # The runner holds the write end throughout wait(). EOF means it died.
    if sys.platform == "win32":
        # A blocking read can keep grandchild Python interpreters from initializing stdin.
        import _winapi
        import time
        handle = _winapi.GetStdHandle(_winapi.STD_INPUT_HANDLE)
        try:
            while True:
                _winapi.PeekNamedPipe(handle, 0)
                time.sleep(.25)
        except BrokenPipeError:
            os._exit(125)
    elif not os.read(0, 1):
        os._exit(125)


if __name__ == "__main__":
    threading.Thread(target=parent_watch, daemon=True).start()
    sys.exit(main(sys.argv[1], *(Path(p) for p in sys.argv[2:])))
