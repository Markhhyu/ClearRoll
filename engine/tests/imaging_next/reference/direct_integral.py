"""S1 analytic spectra only. Inputs are supplied in memory, with no file or device access."""

from decimal import Decimal, localcontext
from hashlib import sha256

import numpy as np

GRID = np.arange(380, 781, 5, dtype=np.float64)
GREYS = ("0", "0.001", "0.0184", "0.184", "0.5", "1")
TOL = 2e-12
FIELDS = ("response", "relative", "stops", "xyz_raw", "xyz")
CMF_1931_SHA256 = "67353d5763477a0c39ea061f37b46c4c7bfc768f963aebd151ec0830f62903a1"
Z_650 = -1.2705494208814505e-21


def _require(condition, text):
    if not condition:
        raise ValueError(text)


def _array(data, shape, label):
    _require(not np.ma.is_masked(data), f"{label} missing values")
    raw = np.asarray(data)
    _require(raw.shape == shape and raw.dtype.kind in "iuf", f"{label} shape or type")
    # A mixed list of bools and numbers otherwise converts to a plain numeric array.
    if not isinstance(data, np.ndarray):
        _require(not any(isinstance(x, (bool, np.bool_)) for x in np.asarray(data, object).flat), label)
    values = raw.astype(np.float64)
    _require(np.isfinite(values).all(), f"{label} nonfinite")
    return values


def _inputs(wavelengths, relative_d55, cmf, log_sensitivity, *, sealed_observer=False):
    _require(type(sealed_observer) is bool, "sealed_observer must be bool")
    nm = _array(wavelengths, (81,), "wavelengths")
    _require(np.array_equal(nm, GRID), "expected exactly 380..780 nm in 5 nm steps")
    light = _array(relative_d55, (81,), "D55")
    _require((light > 0).all(), "positive D55")
    cmf = _array(cmf, (81, 3), "CMF")
    _require((cmf[:, 1] > 0).any(), "positive white Y")
    if sealed_observer:
        # Preserve the exact tabulated value. No general near-zero exception.
        _require(
            np.count_nonzero(cmf < 0) == 1
            and cmf[54, 2] == Z_650
            and sha256(cmf.astype("<f8", copy=False).tobytes(order="C")).hexdigest() == CMF_1931_SHA256,
            "unregistered negative CMF",
        )
    else:
        _require((cmf >= 0).all(), "nonnegative CMF")
    logs = _array(log_sensitivity, (81, 3), "log sensitivity")
    return light, cmf, logs


def _spectra():
    i = np.arange(81)
    names = (
        [f"constant_{g}" for g in GREYS]
        + [f"pulse_{int(w)}nm" for w in GRID]
        + ["ramp", "ramp_complement", "even", "odd"]
    )
    values = np.vstack(
        (
            np.repeat(np.array(GREYS, dtype=np.float64)[:, None], 81, axis=1),
            np.eye(81),
            i / 80,
            1 - i / 80,
            (i % 2 == 0),
            (i % 2 == 1),
        )
    )
    return names, values


def _bins(reflectance):
    r = _array(reflectance, (91, 81), "reflectance")
    _require(((0 <= r) & (r <= 1)).all(), "reflectance out of range")
    return r


def _integrate(reflectance, light, layers):
    # Deliberately accumulate in wavelength order. Never half-weight the endpoints.
    out = np.zeros((91, 6), dtype=np.float64)
    for i in range(81):
        out += reflectance[:, i, None] * light[i] * layers[i]
    return 5 * out


def _measure(reflectance, light, layers, *, sealed_observer=False):
    raw = _integrate(reflectance, light, layers)
    exposure, xyz = raw[:, :3], raw[:, 3:]
    _require(np.isfinite(raw).all(), "invalid integrated value")
    _require((raw[0] == 0).all() and (exposure[1:] > 0).all(), "black or nonzero spectral response")
    _require(xyz[5, 1] > 0, "white Y")
    if sealed_observer:
        # The signed Z pulse is smaller than the absolute tolerance. Check the
        # closed form in exactly the same binary64 operation order as the sum.
        _require(
            layers[54, 5] == Z_650
            and np.count_nonzero(xyz < 0) == 1
            and xyz[60, 2] == 5.0 * (light[54] * Z_650) < 0,
            "650 nm signed Z pulse",
        )
    else:
        _require((xyz >= 0).all(), "negative XYZ")
    normalized = xyz / xyz[5, 1]
    _require(np.array_equal(normalized < 0, xyz < 0), "normalized XYZ sign")
    relative = exposure / exposure[5]
    _require((relative[1:] > 0).all(), "underflow in white-relative response")
    return {
        "response": exposure,
        "relative": relative,
        # Leave the black row out of arithmetic, including subtraction in the comparisons.
        "stops": np.log2(relative[1:] / 0.184),
        "xyz_raw": xyz,
        "xyz": normalized,
        "xy": xyz[5, :2] / xyz[5].sum(),
    }


def _scalar(light, cmf, logs):
    """Independent 60-digit scalar reference, using exact FP64 inputs and rational test spectra."""
    with localcontext() as ctx:
        ctx.prec = 60
        d = Decimal.from_float
        illumination = [d(float(v)) for v in light]
        scale = Decimal(405) / sum(illumination)
        rows = []
        for i, energy in enumerate(illumination):
            s = [Decimal(10) ** d(float(v)) for v in logs[i]]
            rows.append([energy * scale * v for v in s + [d(float(v)) for v in cmf[i]]])
        white = [sum(column) for column in zip(*rows, strict=True)]
        cases = [[Decimal(g) * w for w in white] for g in ("0", ".001", ".0184", ".184", ".5", "1")]
        # One pulse has closed-form response equal to the entire width of one bin.
        cases.extend(rows)
        for factors in (
            [Decimal(i) / 80 for i in range(81)],
            [Decimal(80 - i) / 80 for i in range(81)],
            [Decimal(1 - i % 2) for i in range(81)],
            [Decimal(i % 2) for i in range(81)],
        ):
            cases.append([sum(factors[i] * rows[i][c] for i in range(81)) for c in range(6)])
        ratio = [[row[c] / white[c] for c in range(3)] for row in cases]
        ln2 = Decimal(2).ln()
        stops = [[(v / Decimal(".184")).ln() / ln2 for v in row] for row in ratio[1:]]
        return {
            "response": np.array([r[:3] for r in cases], float),
            "relative": np.array(ratio, float),
            "stops": np.array(stops, float),
            "xyz_raw": np.array([r[3:] for r in cases], float),
            "xyz": np.array([[v / white[4] for v in r[3:]] for r in cases], float),
            "xy": np.array([v / sum(white[3:]) for v in white[3:5]], float),
        }


def _compare(got, expected, *, enforce=True):
    _require(got.shape == expected.shape, "comparison shape")
    _require(np.isfinite(got).all() and np.isfinite(expected).all(), "nonfinite comparison")
    error = np.abs(got - expected)
    limit = TOL + TOL * np.abs(expected)
    ratio = error / limit
    failed = int(np.count_nonzero(error > limit))
    index = [int(i) for i in np.unravel_index(ratio.argmax(), ratio.shape)]
    first = np.argwhere(error > limit)[0].tolist() if failed else None
    rank = (95 * error.size - 1) // 100
    if enforce:
        _require(
            failed == 0, f"integral disagreement at {first}, worst at {index}, {failed} over tolerance"
        )
    return {
        "count": error.size,
        "failed": failed,
        "first_failed": first,
        "mean_absolute": float(error.mean()),
        "p95_absolute": float(np.partition(error.ravel(), rank)[rank]),
        "max_absolute": float(error.max()),
        "max_absolute_index": [int(i) for i in np.unravel_index(error.argmax(), error.shape)],
        "max_limit_ratio": float(ratio.max()),
        "worst_index": index,
    }


def _compare_fields(got, expected, raw_factor=1):
    for key in ("xyz_raw", "xyz"):
        _require(np.array_equal(got[key] < 0, expected[key] < 0), f"{key} sign disagreement")
    return {
        key: _compare(got[key], ref * (raw_factor if key in ("response", "xyz_raw") else 1))
        for key, ref in expected.items()
    }


def _controls(r, light, cmf, logs, e, sensitivity, reference, sealed_observer):
    rejected = {}

    def must_reject(name, operation):
        try:
            operation()
        except ValueError:
            rejected[name] = True
        else:
            raise ValueError(f"control accepted: {name}")

    def validate(*args):
        return _inputs(*args, sealed_observer=sealed_observer)

    must_reject("wrong_grid", lambda: validate(GRID[::-1], light, cmf, logs))
    must_reject("cmf_axis", lambda: validate(GRID, light, cmf.T, logs))
    must_reject("layer_axis", lambda: validate(GRID, light, cmf, logs.T))
    must_reject("bad_light", lambda: validate(GRID, -light, cmf, logs))
    bad = logs.copy()
    bad[40, 2] = np.nan
    must_reject("nonfinite_layer", lambda: validate(GRID, light, cmf, bad))
    invalid = r.copy()
    invalid[0, 0] = -0.001
    must_reject("negative_reflectance", lambda: _bins(invalid))

    # Compare faulty absolute responses to the scalar oracle, before white normalization
    # can hide a duplicated bin width. The synthetic taper is not a camera calibration.
    wrong = {}
    both = np.column_stack((sensitivity, cmf))
    raw = np.column_stack((reference["response"], reference["xyz_raw"]))

    def record(label, values):
        wrong[label] = _compare(values, raw, enforce=False)

    integrated = _integrate(r, e, both)
    record("width_missing", integrated / 5)
    record("width_twice", 5 * integrated)
    half = e.copy()
    half[[0, -1]] *= 0.5
    record("half_endpoints", _integrate(r, half, both))
    record("light_twice", _integrate(r, e * e, both))
    record("wrong_bin", _integrate(r, e, np.roll(both, 1, axis=0)))
    record("wrong_layer", _integrate(r, e, np.column_stack((sensitivity[:, [1, 2, 0]], cmf))))
    record("logs_as_linear", _integrate(r, e, np.column_stack((logs, cmf))))
    taper = (1.0 - 0.5 * np.abs(np.arange(81) - 40) / 40)[:, None]
    windowed = sensitivity * taper
    windowed *= (e @ sensitivity) / (e @ windowed)
    record("white_preserving_taper", _integrate(r, e, np.column_stack((windowed, cmf))))
    undetected = [name for name, stats in wrong.items() if stats["failed"] == 0]
    return {"rejected": rejected, "numerical": wrong, "undetected": undetected, "passed": not undetected}


def _calculate(light, cmf, logs, sealed_observer):
    names, values = _spectra()
    r = _bins(values)
    e = light / light.mean()
    sensitivity = np.power(10.0, logs)
    _require((sensitivity > 0).all() and np.isfinite(sensitivity).all(), "invalid linear sensitivity")
    layers = np.column_stack((sensitivity, cmf))
    results = _measure(r, e, layers, sealed_observer=sealed_observer)
    scalar = _scalar(light, cmf, logs)
    checks = {"scalar": _compare_fields(results, scalar)}
    scaled = 2 * light
    checks["d55_times_two"] = _compare_fields(
        _measure(r, scaled / scaled.mean(), layers, sealed_observer=sealed_observer), scalar
    )
    checks["normalized_light_times_two"] = _compare_fields(
        _measure(r, 2 * e, layers, sealed_observer=sealed_observer), scalar, 2
    )
    checks["closures"] = {}
    for field in ("response", "relative", "xyz_raw", "xyz"):
        data = results[field]
        sums = np.stack((data[6:87].sum(axis=0), data[87] + data[88], data[89] + data[90]))
        checks["closures"][field] = _compare(sums, np.broadcast_to(data[5], (3, 3)))
    rows = []
    for i, name in enumerate(names):
        row = {"index": i, "name": name, "reflectance": r[i].tolist()}
        for field in FIELDS:
            if field == "stops":
                row[field] = results[field][i - 1].tolist() if i else [None, None, None]
            else:
                row[field] = results[field][i].tolist()
        rows.append(row)
    white = {key: rows[5][key].copy() for key in ("response", "xyz_raw", "xyz")}
    white["xy"] = results["xy"].tolist()
    return {
        "wavelengths_nm": GRID.astype(int).tolist(),
        "bin_width_nm": 5,
        "layer_order": ["R", "G", "B"],
        "cmf_order": ["X", "Y", "Z"],
        "reference_gray": 0.184,
        "row_order": ["0:6 constants", "6:87 pulses", "87:91 ramp, complement, even, odd"],
        "stop_check_first_row": 1,
        "closure_order": ["pulses", "ramps", "even+odd"],
        "control_columns": ["R", "G", "B", "X", "Y", "Z"],
        "normalized_d55": e.tolist(),
        "count": len(rows),
        "valid_stops": results["stops"].size,
        "white": white,
        "rows": rows,
        "atol": TOL,
        "rtol": TOL,
        "checks": checks,
        "negative_controls": _controls(r, light, cmf, logs, e, sensitivity, scalar, sealed_observer),
    }


def calculate(wavelengths, relative_d55, cmf, log_sensitivity, *, sealed_observer=False):
    """Use (81,), (81,), (81,3) XYZ and (81,3) nominal log10 RGB, in increasing nm.

    Rows 0..5 are greys, 6..86 are impulses, 87..90 are ramp/complement/even/odd.
    The first index in checks for stops starts at row 1 (black is excluded).
    Only sealed_observer=True accepts the registered observer's exact signed 650 nm Z.
    Verify negative_controls.passed and the other material identities separately.
    """
    try:
        with np.errstate(divide="raise", invalid="raise", over="raise", under="ignore"):
            values = _inputs(
                wavelengths, relative_d55, cmf, log_sensitivity, sealed_observer=sealed_observer
            )
            return _calculate(*values, sealed_observer=sealed_observer)
    except ArithmeticError as error:
        raise ValueError("integral out of range") from error
