"""Four different crops of one open image. No image, digest or PID is returned."""

import hashlib
import tempfile
from pathlib import Path
from unittest.mock import patch

from measure import KEEP, SUBJECT, Samples, host, release, require, stages, status, tm, trial


def compare(build, work, ort, photo, monitor, device, stop, background=()):
    rows = []
    reference = None
    for arm in "AB":
        tm.exclusive(*background)
        require(device.free() >= 2500 and not stop.exists(), "preflight-free")
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            folder = Path(tmp)
            env = tm.env(folder)
            if arm == "B":
                env[KEEP] = "1"
            with patch.object(tm, "env", return_value=env):
                h = host.Host(build, folder, ort, trial.MODEL, stop)
            obs = Samples(monitor, device, h, background)
            outputs, rounds = [], []
            with h, obs:
                h.open(photo)
                require(not h.raw, "input")
                for x, y in [(0, 0), (0.18, 0), (0.18, 0.18), (0, 0.18)]:
                    crop = {"x": x, "y": y, "width": 0.82, "height": 0.82}
                    reply, mask, _ = h.rpc(
                        "mask_preview",
                        session=h.sid,
                        width=256,
                        height=256,
                        no_film=True,
                        adjustments=SUBJECT,
                        geometry={"crop": crop},
                    )
                    ai = reply["subject_ai"]
                    require(ai["source"] == "ai" and ai["model"] == "isnet", "model")
                    require(ai["inferred"] is True and ai["cache"] == "none", "execution")
                    require(ai["provider"] == "DirectML" and ai["cpu_fallback"] is False, "provider")
                    require(len(mask) == 65536 and min(mask) < max(mask), "mask")
                    outputs.append(hashlib.sha256(mask).digest())
                    tm.check_modules(h.proc, ort, True)
                    require(status(h)[1] == (arm == "B"), "initial-state")
                    live = obs.settled()
                    release(h, arm == "B")
                    after = obs.settled()
                    rounds.append([live, after])
                (device_id,) = obs.adapters
            stages(h, 4)
            require(len(set(outputs)) == 4 and h.proc.returncode == 0, "output")
            if reference is None:
                reference = outputs, device_id
            require((outputs, device_id) == reference, "pair")
            rows.append({"arm": arm, "rounds": rounds, "peak": obs.peak(0), "free": obs.min_free})
    return rows
