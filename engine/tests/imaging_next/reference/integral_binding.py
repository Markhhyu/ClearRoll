"""Bind the independent integral to approved materials. No use of the reconstructed table."""

import hashlib
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "controls" / "spectral_base"))
import spectral_base as sb
from direct_integral import calculate
from spectral_inputs import BANDS, close, require, unpack
from spectral_source import CONSTANTS, PROFILE, pinned

CONSTANTS_RGB = [0.0, 0.001, 0.0184, 0.184, 0.5, 1.0]


def spectrum(n):
    if n < 6:
        return [CONSTANTS_RGB[n]] * 81
    if n < 87:
        return [float(k == n - 6) for k in range(81)]
    return [[k / 80, 1 - k / 80, 1.0 - (k % 2), float(k % 2)][n - 87] for k in range(81)]


def keys(data, names):
    require(type(data) is dict and set(data) == set(names.split()), "unexpected fields")


def finite(x):
    return type(x) in (int, float) and math.isfinite(x)


def vector(v, size):
    require(type(v) is list and len(v) == size and all(finite(x) for x in v), "finite numeric vector")
    return np.asarray(v, np.float64)


def coordinate(point, shape):
    return (
        type(point) is list
        and len(point) == len(shape)
        and all(type(j) is int and 0 <= j < m for j, m in zip(point, shape, strict=True))
    )


def observe(record, shape, negative=False):
    keys(
        record,
        "count failed first_failed mean_absolute p95_absolute max_absolute max_absolute_index max_limit_ratio worst_index",
    )
    n = math.prod(shape)
    require(type(record["count"]) is int and record["count"] == n, "comparison size")
    bad = record["failed"]
    require(type(bad) is int and 0 <= bad <= n, "failure count")
    for k in ("max_absolute_index", "worst_index"):
        require(coordinate(record[k], shape), "coordinate")
    for k in ("mean_absolute", "p95_absolute", "max_absolute", "max_limit_ratio"):
        require(finite(record[k]) and record[k] >= 0, k)
    hi = record["max_absolute"]
    require(
        record["p95_absolute"] <= hi and record["mean_absolute"] <= hi * (1 + 1e-14), "error statistics"
    )
    first = record["first_failed"]
    level = record["max_limit_ratio"]
    require(
        (bad > 0 and level > 1 and coordinate(first, shape))
        if negative
        else (bad == 0 and level <= 1 and first is None),
        "comparison result",
    )


def audit(report):
    checks = report["checks"]
    keys(checks, "scalar d55_times_two normalized_light_times_two closures")
    for key, records in checks.items():
        short = key == "closures"
        keys(
            records, "response relative xyz_raw xyz" if short else "response relative xyz_raw xyz stops xy"
        )
        for field, record in records.items():
            shape = (3, 3) if short else {"stops": (90, 3), "xy": (2,)}.get(field, (91, 3))
            observe(record, shape)
    controls = report["negative_controls"]
    keys(controls, "passed undetected rejected numerical")
    require(controls["passed"] is True and controls["undetected"] == [], "undetected controls")
    keys(
        controls["rejected"],
        "wrong_grid cmf_axis layer_axis bad_light nonfinite_layer negative_reflectance",
    )
    require(all(v is True for v in controls["rejected"].values()), "rejections")
    keys(
        controls["numerical"],
        "width_missing width_twice half_endpoints light_twice wrong_bin wrong_layer logs_as_linear white_preserving_taper",
    )
    for r in controls["numerical"].values():
        observe(r, (91, 6), True)


OBSERVER_SHA = "67353d5763477a0c39ea061f37b46c4c7bfc768f963aebd151ec0830f62903a1"


def signed_mask(observer, sealed):
    require(type(sealed) is bool, "observer mode")
    values = np.asarray(observer)
    require(
        values.shape == (81, 3) and values.dtype == np.float64 and np.isfinite(values).all(),
        "observer shape",
    )
    if sealed:
        require(
            hashlib.sha256(values.astype("<f8").tobytes(order="C")).hexdigest() == OBSERVER_SHA
            and np.argwhere(values < 0).tolist() == [[54, 2]]
            and values[54, 2] == -1.2705494208814505e-21,
            "sealed observer",
        )
    else:
        require((values >= 0).all(), "observer")
    return sealed


def verify(report, light, observer, logs, *, sealed_observer=False):
    signed = signed_mask(observer, sealed_observer)
    keys(
        report,
        "wavelengths_nm bin_width_nm count cmf_order layer_order reference_gray valid_stops row_order stop_check_first_row closure_order control_columns normalized_d55 white rows atol rtol checks negative_controls",
    )
    sb.fields(
        report,
        {
            "wavelengths_nm": list(range(380, 781, 5)),
            "bin_width_nm": 5,
            "count": 91,
            "cmf_order": ["X", "Y", "Z"],
            "layer_order": ["R", "G", "B"],
            "reference_gray": 0.184,
            "valid_stops": 270,
            "row_order": ["0:6 constants", "6:87 pulses", "87:91 ramp, complement, even, odd"],
            "stop_check_first_row": 1,
            "closure_order": ["pulses", "ramps", "even+odd"],
            "control_columns": list("RGBXYZ"),
            "atol": 2e-12,
            "rtol": 2e-12,
        },
    )
    audit(report)
    rows = report["rows"]
    require(type(rows) is list and len(rows) == 91, "count")
    e = np.asarray(light, dtype=np.float64) * 81 / math.fsum(light)
    illumination = vector(report["normalized_d55"], 81)
    require((illumination > 0).all(), "light")
    close(illumination, e, "D55")
    base = np.column_stack((np.power(10.0, logs), observer))
    weighted = base * (5 * e[:, None])
    white = np.sum(weighted, axis=0)
    require((white > 0).all(), "white")
    white_xyz = white[3:] / white[4]
    w = report["white"]
    keys(w, "response xyz_raw xyz xy")
    for key, expected in (
        ("response", white[:3]),
        ("xyz_raw", white[3:]),
        ("xyz", white_xyz),
        ("xy", white_xyz[:2] / white_xyz.sum()),
    ):
        values = vector(w[key], len(expected))
        close(values, expected, key)
        if key != "xy":
            require(sb.canonical(w[key]) == sb.canonical(rows[5].get(key)), "white row")

    direct_light = np.asarray(light, np.float64)
    direct_light = direct_light / direct_light.mean()
    require(illumination.tobytes() == direct_light.tobytes(), "source light")
    y_sum = 0.0
    for i in range(81):
        y_sum += float(direct_light[i]) * float(observer[i, 1])
    direct_y = 5 * y_sum
    require(w["xyz_raw"][1] == direct_y, "source white Y")
    names = ["constant_" + s for s in ("0", "0.001", "0.0184", "0.184", "0.5", "1")]
    names.extend(f"pulse_{wavelength}nm" for wavelength in range(380, 781, 5))
    names.extend(["ramp", "ramp_complement", "even", "odd"])
    for n, row in enumerate(rows):
        keys(row, "index name reflectance response relative stops xyz_raw xyz")
        r = spectrum(n)
        sb.fields(row, {"index": n, "name": names[n], "reflectance": r})
        target = np.asarray(r) @ weighted
        relative = target[:3] / white[:3]
        for key, ref in (
            ("response", target[:3]),
            ("relative", relative),
            ("xyz_raw", target[3:]),
            ("xyz", target[3:] / white[4]),
        ):
            v = vector(row[key], 3)
            close(v, ref, key)
            if n == 0:
                require((v == 0).all(), "black")
            elif key in ("response", "relative"):
                require((v > 0).all(), "layers")
            elif n == 60 and signed:
                raw = 5 * (direct_light[54] * observer[54, 2])
                exact = raw if key == "xyz_raw" else raw / direct_y
                require((v[:2] >= 0).all() and v[2] == exact and exact < 0, "signed Z")
            else:
                require((v >= 0).all(), "XYZ")
        if n:
            require((relative > 0).all(), "stops domain")
            close(vector(row["stops"], 3), np.log2(relative / 0.184), "stops")
        else:
            require(row["stops"] == [None] * 3, "black")
    close(rows[3]["stops"], np.zeros(3), "gray")
    # Recreate the audit statistics rather than accepting a substituted receipt.
    # This is a consistency check. The separate matrix calculation above is the oracle.
    replay = calculate(BANDS, light, observer, logs, sealed_observer=sealed_observer)
    for key in ("checks", "negative_controls"):
        require(sb.canonical(report[key]) == sb.canonical(replay[key]), "audit mismatch")
    return weighted


def run(resources):
    resources = Path(resources)
    blob = unpack(pinned(resources / "spektrafilm_constants.bin", CONSTANTS))
    profile = sb.decode(pinned(resources / "profiles/kodak_vision3_50d.json", PROFILE))
    require(
        profile["info"]["stock"] == "kodak_vision3_50d"
        and profile["info"]["reference_illuminant"] == "D55",
        "stock",
    )
    d = profile["data"]
    light = blob["colour/sd_illuminant/D55"].astype(np.float64)
    observer = blob["colour/cmfs_1931_2deg"].astype(np.float64)
    require(
        np.min(light) > 0
        and np.array_equal(blob["spectral/wavelengths"], BANDS)
        and np.array_equal(blob["colour/wavelengths"], BANDS)
        and np.array_equal(d["wavelengths"], BANDS),
        "identity",
    )
    logs = np.asarray(d["log_sensitivity"], np.float64)
    signed_mask(observer, True)
    result = calculate(BANDS, light, observer, logs, sealed_observer=True)
    expected = verify(result, light, observer, logs, sealed_observer=True)

    # Only this negative control uses the historical window. It must preserve white
    # while differing from the direct absolute targets for other reflectances.
    from spectral_inputs import reconstruct

    actual = reconstruct(blob, profile)
    wrong = actual["weights"] * (5 * actual["light"][:, None])
    close(wrong.sum(axis=0), expected[:, :3].sum(axis=0), "windowed white")
    fails = abs(wrong - expected[:, :3]) > 2e-12 * (1 + abs(expected[:, :3]))
    require(fails.any(axis=0).all(), "undetectable window")
    return {
        "protocol": "signed 50D analytic exploration",
        "profile": PROFILE,
        "constants": CONSTANTS,
        "window_pulse_failures": np.count_nonzero(fails, axis=0).tolist(),
        "simulation": result,
    }


if __name__ == "__main__":
    print(sb.canonical(run(sys.argv[1])).decode())
