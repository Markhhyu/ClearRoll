"""Post-capture numerical replay. Never infer device state from identical arrays."""

import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inject_check as check
from inject_check import rr, sb
from spectral_inputs import require
from spectral_source import pinned

NUMERICAL = "c68240b08963c5ccf8cc499adb7cb527bdbe9cb6e275142a7957dfde6ac66ac9"
WITNESS = set(sb.RAW) | set(sb.WIT) | {"scene.f32", "packed.u16"}


def stats(observed, baseline, name):
    rgba = name == "packed.u16"
    shape = (48, 64, 4 if rgba else 3)
    data, old = (sb.numeric(buf, name, shape) for buf in (observed, baseline))
    error = np.abs(data[:, :, :3].astype(np.float64) - old[:, :, :3].astype(np.float64))
    rank = (95 * error.size - 1) // 100
    where = list(map(int, np.unravel_index(error.argmax(), error.shape)))
    return {
        "changed": int(np.count_nonzero(error)),
        "pixels": int(error.any(axis=2).sum()),
        "values": error.size,
        "peak_y_x_c": where,
        "peak": float(error.max()),
        "mean": float(error.mean()),
        "p95": float(np.partition(error.ravel(), rank)[rank]),
    }


def replay(generated, baseline, directory):
    values, _, _ = rr.read_generated(generated, check.GENERATED)
    old = rr.read_b1(baseline)
    root = Path(directory)
    sb.regular(root)
    ids = sb.decode(pinned(root / "arrays.json", NUMERICAL))
    sb.fields(ids, {"order": check.ORDER, "basis": rr.CAPTURE, "table": check.GENERATED})
    names = {f"{i:02}-{role}-{k}" for i, role in enumerate(check.ORDER, 1) for k in WITNESS | check.ARM}
    require(
        names == set(ids["files"]) and {p.name for p in root.iterdir()} == names | {"arrays.json"},
        "members",
    )
    records = []
    control = None
    for i, role in enumerate(check.ORDER, 1):
        prefix = f"{i:02}-{role}-"
        record = {}
        for file in WITNESS | check.ARM:
            name = prefix + file
            sb.regular(root / name)
            b = pinned(root / name, ids["files"][name])
            if file in WITNESS:
                require(old[file] == b, "witness mismatch " + file)
            else:
                record[file] = b
        records.append(check.numbers(record, role, old, values))
        if role == "F":
            control = {k: stats(record["i_" + k], old[k], k) for k in check.PLANES}
    require(records[0] == records[2] and records[0]["mode"] == records[1]["mode"], "repeat")
    return {"files": len(names), "mode": records[0]["mode"], "order": check.ORDER, "fault_rgb": control}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("generated", "baseline", "directory"):
        p.add_argument(name)
    print(sb.canonical(replay(**vars(p.parse_args()))).decode())
