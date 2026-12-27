"""Score S1 re-injection against both its in-process control and the sealed old baseline."""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "controls" / "spectral_base"))
import reference_run as rr
import spectral_base as sb
import spectral_record as sr
from spectral_inputs import require

ORDER = "IFI"
GENERATED = "a69e1fbb0c88955d963b77dfdda97b809ddc16b2701748ce5b739098d660fccc"
PARAMETERS = "4e8464b85e604c489dd635a5c651b9afb938673c373f1b0e36a1f1fc2ee4c17b"
PLANES = [s + ".f32" for s in sb.STAGES] + ["log_e.f32", "packed.u16"]
ARM = {"in_matrix.f64", "in_table.f64", "in_gain.f32", "calls.u32", "i_reupload.f32"}
ARM.update("i_" + s for s in PLANES)
ARM.update(f"obs_{i}_{name}" for i in range(3) for name in ("scene.f32", "matrix.f64", "table.f64"))


def inputs(values, role):
    require(role in ("I", "F"), "arm")
    return {
        "in_matrix.f64": values["matrix"].tobytes(),
        "in_table.f64": values["table"].tobytes(),
        "in_gain.f32": np.array([1 if role == "I" else 2], dtype="<f4").tobytes(),
    }


def calls(data, role):
    require(len(data) == 3 * 14 * 4 and role in ("I", "F"), "dispatch count")
    ledger = np.frombuffer(data, "<u4").reshape(3, 14)
    mode = int(ledger[0, 1])
    require(mode in (0, 1), "sampler")
    m, t, m2, t2 = map(int, ledger[[0, 0, 2, 2], [4, 5, 4, 5]])
    require(
        0 < t and t + 1 == m < t2 and t2 + 1 == m2 and ledger[0, 12] == ledger[1, 12],
        "fresh ordered table and matrix",
    )
    for i, row in enumerate(ledger):
        mat, lut = (m2, t2) if i == 2 else (m, t)
        gain = 0x40000000 if i == 2 and role == "F" else 0x3F800000
        expected = [i, mode, mode, 3072, mat, lut, gain, 192, 3072, 1]
        require(row[:10].tolist() == expected, f"dispatch {i}")
        require(
            row[10] == 36
            and row[11] == (589824 if mode else 442368)
            and (row[12:] >= 36864).all()
            and (row[12:] % 4 == 0).all(),
            "allocation",
        )
    return "image" if mode else "buffer"


def compare(data, expected, name):
    dims = (48, 64, 4) if name == "packed.u16" else rr.HWC
    a = sb.numeric(data, name, dims)
    b = sb.numeric(expected, name, dims)
    delta = abs(a.astype(float) - b.astype(float))
    dtype = "<u2" if name == "packed.u16" else "<u4"
    bits = a.view(dtype) != b.view(dtype)
    first = np.argwhere(bits)
    byte = np.flatnonzero(np.frombuffer(data, "u1") != np.frombuffer(expected, "u1"))
    return {
        "all": a.size,
        "bits": int(bits.sum()),
        "different": int(np.count_nonzero(delta)),
        "first": first[0].tolist() if first.size else None,
        "first_byte": int(byte[0]) if byte.size else None,
        "maximum": float(delta.max()),
    }


def numbers(data, role, base, values):
    require(set(data) == ARM, "injection members")
    layout = inputs(values, role)
    require(all(data[k] == v for k, v in layout.items()), "injection input")
    for name, prior in (("matrix", "matrix.f64"), ("table", "lut.f64")):
        x = rr.tbl.compare(
            values[name].reshape(rr.LAYOUT[name]), sb.numeric(base[prior], prior, rr.LAYOUT[name]), name
        )
        require(x["outside"] == 0 and x["upload_diff"] == 0, "old model")
    mode = calls(data["calls.u32"], role)
    for i in range(3):
        prefix = f"obs_{i}_"
        require(data[prefix + "scene.f32"] == base["scene.f32"], "dispatch scene")
        for k, old in (("matrix", "matrix.f64"), ("table", "lut.f64")):
            current = layout["in_" + k + ".f64"]
            require(current != base[old], "insensitive FP64 carrier")
            require(data[prefix + k + ".f64"] == (current if i == 2 else base[old]), "dispatch " + k)
    result = {k: data["i_" + k] for k in PLANES}
    diff = {k: compare(result[k], base[k], k) for k in PLANES}
    exposure = PLANES[0]
    require(result[exposure] == data["i_reupload.f32"], "round trip")
    if role == "I":
        for name in PLANES:
            d = diff[name]
            require(d["bits"] == 0, f"first injected mismatch {name} {d}")
    else:
        original = sb.numeric(base[exposure], exposure, rr.HWC)
        require(
            result[exposure] == (original * np.float32(2)).tobytes()
            and diff[exposure]["different"] == np.count_nonzero(original) > 0,
            "one stop",
        )
        for n in range(len(PLANES)):
            require(diff[PLANES[n]]["different"] > 0, "undetected gain " + PLANES[n])
    # Shared W checks apply to both arms. Inputs and calibration are held fixed.
    local = {**base, **result}
    sb.stages(local, "R", None)
    log = sb.numeric(result["log_e.f32"], "log_e.f32", rr.HWC)
    active = [sb.numeric(result[PLANES[j]], PLANES[j], rr.HWC) for j in (0, 4, 5, 7, 9, 11, 12)]
    for j, left in enumerate(active):
        require(np.min(np.ptp(left, axis=(0, 1))) > 0, "flat injected plane")
        for right in active[:j]:
            require(not np.array_equal(left, right), "duplicated active plane")
    if role == "F":
        originals = [sb.numeric(base[PLANES[j]], PLANES[j], rr.HWC) for j in (0, 4, 5, 7, 9, 11, 12)]
        require(not any(np.array_equal(p, q) for p in active for q in originals), "wrong original plane")
    sb.check_log(sb.numeric(result["film_blurs.f32"], "film_blurs.f32", rr.HWC), log)
    frame = sb.numeric(result["packed.u16"], "packed.u16", (48, 64, 4))
    require(
        (frame[:, :, 3] == 65535).all() and np.ptp(frame[:, :, :3], axis=(0, 1)).min() > 0, "packed output"
    )
    sb.check_pack(sb.numeric(result["print_output.f32"], "print_output.f32", rr.HWC), frame)
    return {"role": role, "mode": mode, "diff": diff, "codes": {k: sb.digest(v) for k, v in result.items()}}


def observation(path, index, role, device, base, values, material, earlier):
    require(
        type(index) is int and 1 <= index <= 3 and index == len(earlier) + 1 and ORDER[index - 1] == role,
        "sequence",
    )
    path = Path(path)
    sb.regular(path)
    require({p.name for p in path.iterdir()} == sb.files("W") | ARM, "membership")
    old = {k: sr.read(path, k) for k in sb.files("W")}
    reference = sb.verify(old, "W", device, base["scene.f32"], material)
    require(reference["params"] == PARAMETERS, "configuration")
    for name in set(old) - {"stdout.txt", "stderr.txt", "params.json"}:
        require(old[name] == base[name], "original disturbance " + name)
    new = {k: sr.read(path, k) for k in ARM}
    record = numbers(new, role, base, values)
    facts = {
        "arm": index,
        "original": reference,
        "injected": record,
        "files": {k: sb.digest(v) for k, v in {**old, **new}.items()},
    }
    for past in earlier:
        require(past["original"] == reference and past["injected"]["mode"] == record["mode"], "state")
        if past["injected"]["role"] == role:
            require(past["injected"] == record, "restoration")
    return facts


def seal(records, registration):
    require(len(records) == 3 and [r["arm"] for r in records] == [1, 2, 3], "batch")
    require([r["injected"]["role"] for r in records] == list(ORDER), "arms")
    return sb.canonical(
        {
            "registration": sr.code(registration),
            "order": ORDER,
            "base": rr.CAPTURE,
            "generated": GENERATED,
            "records": records,
        }
    )


def replay(root, registration, signature, device, base, values, material):
    root = Path(root)
    sb.regular(root)
    names = [f"{i:02}-{k}" for i, k in enumerate(ORDER, 1)]
    require({p.name for p in root.iterdir()} == set(names) | {"receipt.json"}, "batch members")
    stored = sr.read(root, "receipt.json")
    require(sb.digest(stored) == sr.code(signature), "seal")
    results = []
    for i, n in enumerate(names, 1):
        results.append(observation(root / n, i, n[-1], device, base, values, material, results))
    require(stored == seal(results, registration), "receipt changed")
    return {"arms": 3, "mode": results[0]["injected"]["mode"], "F": results[1]["injected"]["diff"]}
