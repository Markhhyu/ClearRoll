"""Synthetic-only real host smoke. Accept builds, never input files."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from threading import Timer
from time import monotonic

import gpu_study as gpu
import reopen
from host_smoke import Host, write_dng_without_preview
from raw_pairs import check
from reopen_audit import decode, end_of_stream, read_reply

raw = gpu.raw
replay = gpu.replay
SIZE = (1200, 192)


def validate_diagnostics(diagnostics, layer_required):
    log = diagnostics.lower()
    check(
        not any(
            tag in log
            for tag in (
                "validation error",
                "sync-hazard",
                "vuid-",
                "runtime error:",
                "addresssanitizer",
                "undefinedbehaviorsanitizer",
                "was not loaded",
                "failed to load layer",
            )
        ),
        "diagnostic error",
    )
    if layer_required:
        check(
            "khronos validation layer active" in log
            and re.search(
                r"current enables:[^\r\n]*\b(?:vk_validation_feature_enable_)?synchronization[_ ]validation(?:_ext)?\b",
                log,
            ),
            "no active synchronization validation evidence",
        )


def validation_log(folder):
    # Settings apply only to this synthetic child's temporary working directory.
    # Keep layer diagnostics off the host's binary RPC stream.
    validation = folder / "validation.log"
    (folder / "vk_layer_settings.txt").write_text(
        "khronos_validation.debug_action = VK_DBG_LAYER_ACTION_LOG_MSG\n"
        "khronos_validation.report_flags = error,warn,info\n"
        f"khronos_validation.log_filename = {validation}\n",
        encoding="utf8",
    )
    return validation


def run(build, folder, paths):
    exe = build / "engine/host" / ("clearroll-host.exe" if os.name == "nt" else "clearroll-host")
    resources = build / "engine/resources"
    env = gpu.capture_env(folder, "A")
    # Keep only the runner's sanitizer and validation settings. Never inherit
    # an application cache or a real input. No stderr redirection on failure.
    for key in (
        "ASAN_OPTIONS",
        "UBSAN_OPTIONS",
        "VK_INSTANCE_LAYERS",
        "VK_LAYER_ENABLES",
        "VK_DRIVER_FILES",
        "VK_LOADER_DEBUG",
        "SPEKTRAFILM_VULKAN_STRICT_LIMITS",
    ):
        if key in os.environ:
            env[key] = os.environ[key]
    log = folder / "synthetic.log"
    validation = validation_log(folder) if "VK_INSTANCE_LAYERS" in env else None
    with (
        log.open("xb") as err,
        subprocess.Popen(
            [exe, "--resources", resources],
            cwd=folder,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=err,
        ) as child,
    ):
        rpc = Host.__new__(Host)
        rpc.p, rpc.next_id = child, 1

        def call(method, params=None):
            return read_reply(child.stdout, rpc.send(method, params), pixels=method == "render_view")

        timer = Timer(240, child.kill)
        job = None
        timer.start()
        try:
            if os.name == "nt":
                job = raw.protect(child)
            hello, _ = call("hello")
            backend = hello["backend"]
            caps = hello["capabilities"]["backend"]
            check(
                backend["available"] is True
                and backend["api"] == "vulkan"
                and backend["render_core"] == "native-vulkan"
                and backend["math_mode"].startswith("Vulkan probe passed")
                and caps["working_precision"] == "float32"
                and caps["vulkan_api_version"] == "1.2"
                and Path(hello["resources_dir"]).resolve() == resources,
                "wrong Vulkan backend",
            )
            views = []
            sessions = set()
            for i, path in enumerate(paths, 1):
                probe, _ = call("probe", {"path": str(path)})
                opened, _ = call("open", {"path": str(path), "params": replay.RECIPE, "process_version": 2})
                for r in (probe, opened):
                    check(r["kind"] == "raw" and (r["width"], r["height"]) == SIZE, "not a RAW")
                decode(opened)
                sid = opened["session"]
                check(sid and sid not in sessions and opened["full_resolution"] is True, "stale session")
                sessions.add(sid)
                session = {"session": sid}
                params = call("get_params", session)[0]["params"]
                check(all(params[k] == v for k, v in replay.RECIPE.items()), "recipe drift")
                frame, pixels = call(
                    "render_view", dict(raw.VIEW, **session, generation=i, trace_id="first")
                )
                views.append(gpu.verify_frame(frame, pixels, "first", i, SIZE))
                if i == 1:
                    target = folder / "synthetic.tif"
                    saved, body = call(
                        "export_frame",
                        dict(
                            session,
                            path=str(target),
                            params=params,
                            process_version=2,
                            format="tiff16",
                            color_space="sRGB",
                            source_path=str(path),
                            long_edge=0,
                        ),
                    )
                    check(
                        not body
                        and saved["print_cached"] is True
                        and saved["bytes"] == target.stat().st_size,
                        "missing export",
                    )
                    rgb, icc = replay.rgb_digest(target, *SIZE)
                    check(icc == gpu.sha(resources / "io/sRGB.icc"), "ICC mismatch")
                call("close", session)
            call("shutdown")
            check(child.wait(timeout=15) == 0, "host exit")
            end_of_stream(child.stdout)
        finally:
            timer.cancel()
            timer.join()
            if child.poll() is None:
                child.kill()
                child.wait(timeout=15)
            if job:
                import ctypes

                ctypes.windll.kernel32.CloseHandle(job)
            err.flush()
            diagnostics = log.read_text(encoding="utf8", errors="replace")
            if validation and validation.is_file():
                diagnostics += "\n" + validation.read_text(encoding="utf8", errors="replace")
            print(diagnostics, file=sys.stderr, flush=True)
    validate_diagnostics(diagnostics, "VK_INSTANCE_LAYERS" in env)
    return views, rgb


def fixtures(base):
    a, b = base / "a.dng", base / "b.dng"
    write_dng_without_preview(a, *SIZE)
    write_dng_without_preview(b, *SIZE, sample=lambda x, y: 45000 - 28 * x - 12 * y)
    return a, b


def matrix(plain, timing):
    """Windows only. Exercise the private collector with public, tiny DNGs."""
    builds = {"A": plain, "D": timing}
    frozen = reopen.identity(builds)
    plan = [("A", 1, "fresh"), ("A", 2, "fresh")]
    plan.extend((arm, 1, cell) for cell in reopen.CELLS for arm in "AD")
    refs, rows = {}, []
    deadline = monotonic() + 900
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp).resolve()
        for i, (arm, group, cell) in enumerate(plan, 1):
            state = raw.preflight(out, deadline)
            with gpu.scratch(out) as folder:
                a, b = fixtures(folder)
                photos = [a if group == 1 else b]
                if cell != "fresh":
                    photos.append(a if cell.startswith("same") else b)
                first, other, _, row = reopen.capture(builds[arm], folder, arm, cell, photos, deadline, {})
                reopen.compare(refs, group, cell, first, other)
                row.update(ordinal=i, group=group, arm=arm, cell=cell, state=state, matched=True)
                reopen.validate_row(row)
                rows.append(row)
    check(reopen.identity(builds) == frozen, "build drift")
    print(json.dumps(reopen.trace_stats(rows), indent=2))
    print("PASS synthetic matrix: 10 hosts, 18 opens, 48 views, 6 TIFF16 + ICC, zero exits")


def smoke(build):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        a, b = fixtures(base)
        first, second = base / "first", base / "second"
        first.mkdir()
        second.mkdir()
        ref, rgb = run(build, first, [b])
        observed, other = run(build, second, [a, b, a])
        check(
            observed[0] != ref[0] and observed[1] == ref[0] and observed[2] == observed[0] and other != rgb,
            "stale pixels",
        )
        print("PASS synthetic RAW: 2 hosts, 4 opens, 4 verified first views, 2 TIFF16 + ICC, zero exits")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("--timing", type=Path, help="run the separate Windows A/D synthetic matrix")
    args = parser.parse_args()
    if args.timing:
        matrix(args.build.resolve(strict=True), args.timing.resolve(strict=True))
    else:
        smoke(args.build.resolve(strict=True))
