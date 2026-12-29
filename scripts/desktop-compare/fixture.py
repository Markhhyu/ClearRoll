"""Make the sole synthetic source. Use a locally installed native host, never a catalog."""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import sys
import threading
import time

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "engine/tests"))
from host_smoke import Host

SIZE = (1920, 1280)
BASE = dict(film_stock="kodak_vision3_50d", print_stock="kodak_2383",
            auto_exposure=False, grain_active=False, halation_active=False, glare_active=False)


def isolated(folder):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("CLEARROLL_", "SPEKTRALAB_", "WEBVIEW2_"))}
    for key in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP",
                "WEBVIEW2_USER_DATA_FOLDER", "CLEARROLL_TEST_DATA_DIR"):
        path = folder / key
        path.mkdir(parents=True, exist_ok=True)
        env[key] = str(path)
    return env


def pattern():
    y, x = np.mgrid[:SIZE[1], :SIZE[0]]
    rgb = np.stack((x * 255 // 1919, y * 255 // 1279,
                    ((x ^ y) % 251 + 2 * (1919 - x) * 255 // 1919) // 3), axis=-1)
    rgb[:192] = (x[:192] * 255 // 1919)[:, :, None]
    rgb[1056:] = ((x[1056:] // 6 + y[1056:] // 11) % 2 * 255)[:, :, None]
    rgb[320:580, 400:760] = [211, 152, 115]
    rgb[320:580, 780:1140] = [102, 69, 51]
    return Image.fromarray(rgb.astype(np.uint8))


def produce(out, install, matrix=False, policy=None, reverse=False):
    if not __debug__:
        raise RuntimeError("Use normal Python with validation enabled")
    out.mkdir(parents=True)
    src = out / "scene.png"
    pattern().save(src)
    resources = install / "host/engine"
    h = Host([str(install / "clearroll-host.exe"), "--resources", str(resources)],
             env=isolated(out / "profile"))
    watchdog = threading.Timer(120, h.p.kill)
    watchdog.start()

    def call(op, args=None):
        msg, data = h.call(op, args)
        if not msg.get("ok"):
            raise RuntimeError((op, msg.get("error", {}).get("code")))
        return msg["result"], data

    try:
        hello, _ = call("hello")
        gpu = hello["backend"]
        assert gpu["available"] and gpu["api"] == "vulkan" and gpu["render_core"] == "native-vulkan"
        assert Path(hello["resources_dir"]).resolve() == resources.resolve()
        info = dict(device=gpu["device_name"], api=gpu["api"], core=gpu["render_core"],
                    version=hello["host_version"], cases=[])
        rows = [("kodak_vision3_50d", "kodak_2383")]
        if matrix:
            rows.extend([("kodak_vision3_50d", "kodak_2393"),
                         ("kodak_portra_400", "kodak_portra_endura"),
                         ("kodak_ektar_100", "kodak_portra_endura")])
        info["product_defaults"] = policy
        if reverse:
            rows.reverse()
        for ev in ([0, -1, 1] if matrix else [0]):
            for film, paper in rows:
                recipe = dict(BASE, film_stock=film, print_stock=paper, exposure_compensation_ev=ev)
                start = time.monotonic()
                params = recipe if policy is None else dict(recipe, product_defaults=policy)
                opened, _ = call("open", dict(path=str(src), params=params, process_version=2))
                assert opened["process_version"] == 2
                session = opened["session"]
                readback, _ = call("get_params", dict(session=session))
                assert all(readback["params"].get(k) == v for k, v in recipe.items())
                view = dict(session=session, tier="full", long_edge=1920, format="rgba8", display="srgb")
                result, pixels = call("render_view", view)
                im = result["image"]
                assert (im["width"], im["height"]) == SIZE and im["color_space"] == "sRGB"
                assert len(pixels) == np.prod(SIZE) * 4
                elapsed = round(1000*(time.monotonic()-start), 2)
                _, second = call("render_view", view)
                assert second == pixels
                call("close", dict(session=session))
                data = np.frombuffer(pixels, np.uint8).reshape(1280, 1920, 4)
                assert data[:, :, 3].min() == 255
                if ev == 0 and (film, paper) == ("kodak_vision3_50d", "kodak_2383"):
                    info["digest"] = hashlib.sha256(pixels).hexdigest()
                    (out / "input.rgba").write_bytes(pixels)
                    Image.fromarray(data).save(out / "input.png")
                if matrix:
                    Image.fromarray(data).convert("RGB").resize((384, 256), Image.Resampling.LANCZOS).save(
                        out / f"tile-{ev}-{film}-{paper}.png")
                info["cases"].append(dict(ev=ev, film=film, paper=paper, first_ms=elapsed, repeat=True,
                                          output=hashlib.sha256(pixels).hexdigest(),
                                          grey=int(data[96, 960, 1]),
                                          patches=[data[450, x, :3].tolist() for x in (560, 900)]))
        h.call("shutdown")
        assert h.p.wait(timeout=15) == 0
        (out / "fixture.json").write_text(json.dumps(info, indent=2), encoding="utf8")
        print(info)
    finally:
        watchdog.cancel()
        if h.p.poll() is None:
            h.p.kill()
            h.p.wait(timeout=5)


if __name__ == "__main__":
    import argparse
    cli = argparse.ArgumentParser()
    cli.add_argument("out", type=Path)
    cli.add_argument("install", type=Path)
    cli.add_argument("--matrix", action="store_true")
    cli.add_argument("--reverse", action="store_true")
    cli.add_argument("--defaults", choices=["true", "false"])
    args = cli.parse_args()
    policy = {"true": True, "false": False, None: None}[args.defaults]
    produce(args.out.resolve(), args.install.resolve(), args.matrix, policy, args.reverse)
