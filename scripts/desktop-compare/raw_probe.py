"""Small controlled Bayer ramp, two known exposures. This is not sensor validation."""
import json
from pathlib import Path
import sys
import threading

import numpy as np

from fixture import BASE, Host, ROOT, isolated

sys.path.insert(0, str(ROOT / "engine/tests/imaging_next/raw03a"))
from raw03a_synth import write_dng


def probe(out, install):
    if not __debug__:
        raise RuntimeError("validation disabled")
    out.mkdir(parents=True)
    # 24 uniform patches. Known input gains. Short and long share the same geometry.
    def signal(x, y):
        patch = x // 16
        channel = ((0, 1), (1, 2))[y % 2][x % 2]
        return (patch + 1) / 20 * (1.28, 1., .8)[channel]

    for k in [1, 4]:
        write_dng(out / f"g{k}.dng", 384, 128,
                  lambda x, y: round(min(1, signal(x, y) / k) * 65535))
    host = Host([str(install / "clearroll-host.exe"), "--resources", str(install / "host/engine")],
                env=isolated(out))
    timer = threading.Timer(100, host.p.kill)
    timer.start()

    def invoke(op, **kw):
        h, b = host.call(op, kw)
        if not h["ok"]:
            raise RuntimeError((op, h["error"]["code"]))
        return h["result"], b

    def draw(mode, k):
        a, _ = invoke("open", path=str(out / f"g{k}.dng"), params=BASE, process_version=2,
                      decode=dict(half_size=False, raw_mode=mode, white_balance={"mode": "as_shot"}))
        assert a["kind"] == "raw" and a["process_version"] == 2
        req = dict(session=a["session"], tier="full", process_version=2, format="rgba16",
                   long_edge=0, display="srgb", no_film=True, generation=1,
                   adjustments={"enabled": True, "exposure": -2 if k == 1 else 0})
        result, payload = invoke("render_view", **req)
        im = result["image"]
        assert (im["width"], im["height"], im["color_space"]) == (384, 128, "sRGB")
        _, repeat = invoke("render_view", **req)
        assert repeat == payload
        invoke("close", session=a["session"])
        rgb = np.frombuffer(payload, dtype="<u2").reshape(128, 384, 4)[:, :, :3]
        return np.stack([np.median(rgb[30:98, 16*i+5:16*i+11], axis=(0, 1)) for i in range(24)])

    try:
        hello, _ = invoke("hello")
        assert hello["backend"]["render_core"] == "native-vulkan"
        results = {}
        for mode in ["compatible16", "headroom"]:
            ref, long = draw(mode, 4), draw(mode, 1)
            assert np.array_equal(draw(mode, 4), ref)
            # Compare only to a short exposure under exactly the same decode policy.
            error = abs(ref-long).mean(axis=1)
            results[mode] = dict(short=ref.tolist(), long=long.tolist(),
                                 group_mae=[round(float(error[i:j].mean()), 2)
                                            for i, j in ((0, 15), (15, 19), (19, 24))])
        host.call("shutdown")
        assert host.p.wait(timeout=8) == 0
        (out / "result.json").write_text(json.dumps(results, indent=2))
        print({k: v["group_mae"] for k, v in results.items()})
    finally:
        timer.cancel()
        if host.p.poll() is None:
            host.p.kill()
            host.p.wait(timeout=5)


if __name__ == "__main__":
    probe(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
