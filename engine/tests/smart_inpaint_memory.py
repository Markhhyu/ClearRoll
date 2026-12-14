"""Exercise Smart Object Removal with a real Vulkan pack and a synthetic ROI."""

import argparse
from array import array
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import threading


def frame(header, payload=b""):
    header = json.dumps(header).encode()
    return struct.pack("<II", len(header), len(payload)) + header + payload


def unpack_frames(data):
    while data:
        assert len(data) >= 8, "incomplete worker reply"
        h, p = struct.unpack_from("<II", data)
        assert h > 0 and h + p + 8 <= len(data), "worker stdout contains unframed output"
        yield json.loads(data[8:8 + h]), data[8 + h:8 + h + p]
        data = data[8 + h + p:]


def run(worker, model, cli=None, *, large=False):
    width, height, steps = (1024, 1024, 20) if large else (96, 88, 4)
    left, right, top, bottom = (256, 768, 256, 768) if large else (30, 66, 25, 59)
    pixels = width * height
    mask = bytes(255 if left <= i % width < right and top <= i // width < bottom else 0
                 for i in range(pixels))
    scale = 2 * width if large else 200
    rgb = array("f", (value for i in range(pixels)
                     for value in (0.25 + (i % width) / scale, 0.4, 0.55)))
    source = rgb.tobytes()
    request = {"id": 2, "method": "inpaint_roi",
               "params": {"model_path": str(model), "width": width, "height": height,
                          "steps": steps, "seed": 1729, "prompt": "a smooth studio backdrop"}}
    requests = frame({"id": 1, "method": "hello"}) + frame(request, source + mask)
    if not cli:
        requests += frame({**request, "id": 3}, source + mask)
    requests += frame({"id": 4, "method": "shutdown"})
    env = os.environ.copy()
    for key in ("CLEARROLL_WORKER_TEST_DRIVER", "CLEARROLL_SD_CLI"):
        env.pop(key, None)
    if cli:
        env["CLEARROLL_SD_CLI"] = str(cli)
    saw_temp_file = threading.Event()
    finished = threading.Event()
    with tempfile.TemporaryDirectory(prefix="clearroll-inpaint-test-") as base:
        work = Path(base)
        temp = work / "temp"
        temp.mkdir()
        env.update({key: str(temp) for key in ("TEMP", "TMP", "TMPDIR")})

        def watch_temp():
            while not finished.wait(0.02):
                if any(temp.iterdir()):
                    saw_temp_file.set()

        watcher = threading.Thread(target=watch_temp, daemon=True)
        watcher.start()
        try:
            proc = subprocess.run([str(worker)], input=requests, capture_output=True, cwd=work,
                                  env=env, timeout=240, check=False)
        finally:
            finished.set()
            watcher.join()

        stderr = proc.stderr.decode(errors="replace")
        assert proc.returncode == 0, stderr
        replies = list(unpack_frames(proc.stdout))
        assert replies[0][0]["result"]["worker"] == "clearroll-inpaint-worker", replies[0]
        header, result = next((h, p) for h, p in replies if h.get("id") == 2)
        assert header["ok"], (header, stderr[-6000:])
        expected = "sd-worker:sd-cli" if cli else "sd-worker:ggml-vulkan"
        assert header["result"]["backend_used"] == expected, (header, stderr[-6000:])
        assert any(h.get("event") == "progress" for h, _ in replies)
        # Bypass the host on purpose. The worker must send complete frames and
        # await shutdown, even when it recommends retiring the Vulkan process.
        direct = "smart Vulkan convolution=direct" in stderr
        assert not direct or (large and not cli), stderr[-6000:]
        assert header["result"].get("release_worker", False) is direct, header

        def check_pixels(output):
            assert len(output) == len(source), "incorrect output dimensions"
            assert output != source, "generated patch did not change selected pixels"
            for i, selected in enumerate(mask):
                if not selected:
                    begin = i * 12
                    assert output[begin:begin + 12] == source[begin:begin + 12], i

        check_pixels(result)
        if not cli:
            repeat, repeated = next((h, p) for h, p in replies if h.get("id") == 3)
            assert repeat["ok"] and repeat["result"]["backend_used"] == expected, (repeat, stderr[-6000:])
            assert repeat["result"].get("release_worker", False) is direct, repeat
            check_pixels(repeated)
            if large:
                for step in (0, 1, steps // 2, steps):
                    checkpoint = f"smart Vulkan sampling step={step}/{steps} elapsed_ms="
                    assert stderr.count(checkpoint) == 2, (checkpoint, stderr[-6000:])
                assert stderr.count(f"smart Vulkan input=1024x1024 steps={steps} ") == 2, stderr[-6000:]
                for line in stderr.splitlines():
                    if "smart Vulkan" in line:
                        print(line)
            assert not saw_temp_file.is_set(), "Vulkan path created a temporary ROI"
        assert not list(temp.iterdir()), "worker left temporary files behind"
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", required=True, type=Path)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--compare-cli", type=Path)
    parser.add_argument("--large", action="store_true",
                        help="exercise two full 1024x1024, 20-step requests and check timing milestones")
    args = parser.parse_args()
    worker = args.worker.resolve(strict=True)
    model = args.model.resolve(strict=True)
    result = run(worker, model, large=args.large)
    print("Vulkan in-memory ROI, progress, unchanged unmasked bytes, and zero temporary files passed.")
    if args.compare_cli:
        legacy = run(worker, model, args.compare_cli.resolve(strict=True), large=args.large)
        delta = max(abs(a - b) for a, b in zip(
            struct.unpack(f"<{len(result) // 4}f", result),
            struct.unpack(f"<{len(legacy) // 4}f", legacy)))
        print(f"Legacy CLI fallback passed. Maximum pixel difference from Vulkan memory path: {delta:.8g}")


if __name__ == "__main__":
    main()
