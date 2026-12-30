"""C1-RAW-I1. Serial real-host RPC. Never schedule a second attempt."""
import os
from pathlib import Path
import sys
import threading
import time

from prepare_raw import HERE, fixture, lab, files, put, require, save
import b1_evidence as ev
import camera_files
sys.path.insert(0, str(HERE.parent / "composition-study"))
from capture import budget

# The second direct auto open is a separate cold process.
CASES = [(path, mode) for mode in ("off", "sony_a7m4", "auto")
         for path in ("A0", "A1", "A2")] + [("repeat", "auto")]


def collect(root, arm, path, mode):
    out = root / "evidence"
    dng = out / "F01.dng"
    label = f"{arm}-{path}-{mode}"
    work = out / label
    work.mkdir()
    resources = root / "build/engine/resources"
    binary = root / arm / "clearroll-host"
    env = {k: os.environ[k] for k in ("PATH", "VK_DRIVER_FILES", "VK_ICD_FILENAMES")}
    env.update(OMP_NUM_THREADS="1", LP_NUM_THREADS="2", SPEKTRALAB_LOCAL_THREADS="1",
               SPEKTRAFILM_VULKAN_PIPELINE_CACHE="off", SPEKTRAFILM_VULKAN_STRICT_LIMITS="1",
               SPEKTRAFILM_NODE_TIMINGS="1")
    for key in ("HOME", "TMP", "TEMP", "TMPDIR", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR",
                "APPDATA", "LOCALAPPDATA", "WEBVIEW2_USER_DATA_FOLDER", "CLEARROLL_TEST_DATA_DIR"):
        private = root / label / key
        private.mkdir(mode=0o700, parents=True)
        env[key] = str(private)
    if arm == "T":
        env.update(CR_B1_TRACE=str(work / "tap.bin"), C1_ROUTE=str(work / "route.txt"))
    samples, errors, rows = [budget()], [], []
    started = time.monotonic()
    client = camera_files.SerialClient([str(binary), "--resources", str(resources)], env)
    proc = client.p
    stop = threading.Event()

    def guard():
        try:
            while proc.poll() is None:
                require(time.monotonic() - started < 115, "host timeout")
                samples.append(budget(proc.pid))
                if stop.wait(.2):
                    return
        except Exception as exc:
            errors.append(str(exc))
            if proc.poll() is None:
                proc.kill()

    monitor = threading.Thread(target=guard, daemon=True)
    monitor.start()

    def rpc(method, **params):
        rows.append(dict(method=method, params=params))
        header, payload = client.call(method, params)
        rows[-1]["reply"] = header
        if payload:
            put(work / (method + ".bin"), payload)
        return header["result"]

    try:
        info = rpc("hello")
        require("llvmpipe" in info["backend"]["device_name"].lower()
                and info["backend"]["api"] == "vulkan" and info["backend"]["available"]
                and Path(info["resources_dir"]).samefile(resources), "wrong device or resources")
        request = ev.REQUEST
        half = path in ("A1", "A2")
        recipe = dict(request["params"], camera_ssf_profile=mode)
        decode = dict(request["decode"], half_size=half)
        opened = rpc("open", path=str(dng), process_version=2, params=recipe, decode=decode)
        sid = opened["session"]
        require(opened["full_resolution"] is not half and not opened["timings_ms"]["prefetch_hit"]
                and (opened["width"], opened["height"]) == ((64, 48) if half else (128, 96)),
                "initial size or prefetch")
        rpc("get_params", session=sid)
        if path == "A2":
            half_reply = rpc("redecode", session=sid, process_version=2, decode=decode)
            require(not half_reply["full_resolution"] and "raw" not in half_reply["timings_ms"],
                    "missing in-place rebalance")
            rpc("get_params", session=sid)
        if half:
            end = rpc("redecode", session=sid, process_version=2, decode=dict(decode, half_size=False))
            require(end["full_resolution"] and (end["width"], end["height"]) == (128, 96)
                    and (end.get("bayer_reused") is True) == (path == "A1")
                    and ("raw" in end["timings_ms"]) == (path == "A2"), "route")
            rpc("get_params", session=sid)
        rpc("render_source", session=sid, process_version=2, long_edge=0, display="srgb")
        image = rpc("render", session=sid, tier="full", format="rgba16", reprint=False)
        progress = rpc("progress", session=sid, engine_progress_id=image["engine_progress_id"])
        require(progress["pct"] == 100 and not progress["memory_pressure_critical"], "pressure or progress")
        rpc("get_params", session=sid)
        rpc("close", session=sid)
        rpc("shutdown")
        tail = threading.Thread(target=client.drain_tail, daemon=True)
        tail.start()
        require(proc.wait(timeout=12) == 0, "host exit")
        tail.join(timeout=5)
        require(not tail.is_alive() and client.finished.wait(5), "pipes did not drain")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
        stop.set()
        monitor.join(4)
        client.finished.wait(4)
        save(work / "rpc.json", rows)
        save(work / "completion.json", dict(exit=proc.returncode, streams=client.streams,
             errors=errors, samples=samples, elapsed=time.monotonic()-started))
        put(work / "stderr.txt", ("\n".join(client.stderr) + "\n").encode())
        if not rows or "reply" not in rows[-1]:
            print("Stopped:", label, rows[-1]["method"] if rows else "startup", client.stderr[-5:])
    require(not errors and not monitor.is_alive() and all(
        x["eof"] and not x["error_lines"] for x in client.streams.values())
        and not client.streams["stdout"]["tail_bytes"], "host diagnostics or drain")
    require((work / "tap.bin").is_file() == (arm == "T"), "trace activation")
    print(label, "completed", flush=True)


if __name__ == "__main__":
    root = lab()
    for arm in ("M", "T"):
        manifest = fixture.load(root / "evidence" / (arm + ".json"))
        require(files(root / "build/engine/resources") == manifest["resources"]
                and fixture.sha(root / arm / "clearroll-host") == manifest["host"], "binary drift")
        for path, mode in CASES:
            collect(root, arm, path, mode)
