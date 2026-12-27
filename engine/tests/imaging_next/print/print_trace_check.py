"""P1 T0, one output at a time. No file access or capture provenance inference.

analyze(traces, grids) accepts only the six observed T arms, never U/X frames.
FP32 fields are bytes in binding order, little-endian, without alignment padding.
Images are interleaved (240,320,3). The independent C/Q grids are (240,320)
EV planes alone, without their coverage suffix. The caller authenticates both
grids, dispatches, resources, readback, and the separate visible X/U controls.
"""

import struct

import numpy as np

W, H = 320, 240
N = W * H
ARMS = ("TA", "TB", "TC", "TQ", "TS", "TF")
ACTIVE = ("TB", "TC", "TQ")
SPLIT = (*ACTIVE, "TS")
TABLE = ("spk_minilab", "spk_minilab_image", "spk_minilab_image_linear")
SCAN = ["spk_spectral_epilogue", "spk_matmul3"]
UNIT = struct.pack("<6f", 1, 1, 1, 0, 0, 0)
# pipeline.cpp:2908, view_process.cpp:76. u[0:6] grid, paper, row0, total rows.
# u[6:13] cx, cy, cw, ch, cos, sin, aspect. Identity flag and two reserved floats
# are +0. Last four uint32s are pixel count, quarter turns, flips and reserved.
PARAMS = struct.pack("<16f4I", W, H, W, H, 0, H, 0.4, 0.45, 0.6, 0.6, 1, 0, 0.75, 0, 0, 0, N, 0, 0, 0)

SPECTRA = {"chd": 243, "base": 81, "ixs": 243}
SCAN_FIELDS = {"scan_" + name: size for name, size in SPECTRA.items()}
COMMON = {"negative": 3 * N, "cmy": 3 * N, "working": 3 * N, "matrix": 9, "scan_ep": 6, **SCAN_FIELDS}
PLANES = {"spectral": 3 * N, "exposure": 3 * N, "curve_input": 3 * N}
MAPS = {"original_map": N, "effective_map": N, "readback_map": N}


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _keys(obj, expected, name):
    _require(type(obj) is dict and obj.keys() == set(expected), f"{name}: field set")


def _floats(data, n, name):
    _require(type(data) is bytes and len(data) == 4 * n, f"{name}: FP32 bytes")
    values = np.frombuffer(data, "<f4")
    _require(np.isfinite(values).all(), f"{name}: nonfinite")
    return values


def _same(a, b, name):
    if a != b:
        if type(a) is bytes and type(b) is bytes and len(a) == len(b):
            index = int(np.argmax(np.frombuffer(a, "<u4") != np.frombuffer(b, "<u4")))
            raise ValueError(f"{name}: first different word {index}")
        raise ValueError(f"{name}: mismatch")


def _validate(arm, row):
    _require(type(row) is dict, f"{arm}: record")
    fields = COMMON.copy()
    meta = {"scan_meta": [N, 81, 1]}
    other = {"ops"}
    if arm == "TA":
        ops = row.get("ops")
        _require(type(ops) is list and ops and type(ops[0]) is str and ops[0] in TABLE, "TA: table")
        kernels = [ops[0]]
        fields["table_ep"] = 6
        # digital_intermediate.cpp:240-241 neutral wedge [-14,14] by .05. This
        # 561-knot inverse is independent of the paper profile's optical k.
        meta["table_meta"] = [N, 81, 561, 65]
    else:
        k = row.get("k")
        _require(type(k) is int and 2 <= k <= 0xFFFFFFFF, f"{arm}: paper k")
        other.add("k")
        fields.update(SPECTRA, curve_x=3 * k, curve_y=3 * k, curve_inv=3 * (k - 1))
        if arm == "TF":
            kernels = ["spk_print_expose_develop"]
            meta["fused_meta"] = [N, 81, k]
            fields["fused_ep"] = 9
        else:
            kernels = ["spk_spectral_epilogue", "spk_print_exposure"]
            meta.update(spectral_meta=[N, 81, 0], curve_meta=[k, N])
            fields.update(PLANES, ep=6, gain=3)
            other.add("exposure_count")
            n = row.get("exposure_count")
            _require(type(n) is int and n == 3 * N, f"{arm}: exposure_count")
            if arm in ACTIVE:
                kernels.append("spk_optical_dodge_burn")
                fields.update(MAPS)
                other.add("params")
                p = row.get("params")
                _require(type(p) is bytes and p == PARAMS, f"{arm}: params")
            kernels.append("spk_curves")
    _keys(row, fields.keys() | meta.keys() | other, arm)
    for key, expected in {"ops": kernels + SCAN, **meta}.items():
        parts = row[key]
        _require(
            type(parts) is list and all(type(x) is type(expected[0]) for x in parts) and parts == expected,
            f"{arm}: {key}",
        )
    arrays = {key: _floats(row[key], size, f"{arm}.{key}") for key, size in fields.items()}
    for key in ("negative", "cmy", "working", *(PLANES if arm in SPLIT else ())):
        image = arrays[key].reshape(H, W, 3)
        _require(np.any(image != image[0, 0], axis=(0, 1)).all(), f"{arm}: flat {key}")
        arrays[key] = image
    return arrays


def _constants(traces, arrays):
    # During capture C is the first optical arm. Whole-group analysis
    # retains B as its reference. Neither path invents missing arms.
    a = traces["TA"]
    first = next((key for key in SPLIT if key in traces), None)
    _same(a["scan_ep"], UNIT, "scan_ep")
    _same(a["table_ep"], UNIT, "table_ep")
    for arm in ARMS[1:]:
        if arm not in traces:
            continue
        row = traces[arm]
        for key in ("negative", *SCAN_FIELDS, "scan_ep", "matrix"):
            _same(row[key], a[key], f"{arm}.{key}")
        for key in (*SPECTRA, "k", "curve_x", "curve_inv", "curve_y"):
            _same(row[key], traces[first][key], f"{arm}.{key}")
    m = arrays["TA"]["matrix"].reshape(3, 3).astype(np.float64)
    _require(np.linalg.matrix_rank(m) == 3 and not np.array_equal(m, np.eye(3)), "XYZ matrix")
    for arm, prefix in (("TA", "scan_"), (first, "")):
        if arm is None:
            continue
        for key in ("chd", "ixs"):
            values = arrays[arm][prefix + key].reshape(81, 3)
            _require(np.any(values != 0, axis=0).all(), f"{prefix}{key}: dead column")

    if first is None:
        return
    b, split = traces[first], arrays[first]
    # curves.cpp:99-110 uses the same paper log axis for all three channels.
    # inv is calculated before the FP32 upload, not from the rounded x.
    x = split["curve_x"].reshape(-1, 3)
    inv = split["curve_inv"].reshape(-1, 3)
    y = split["curve_y"].reshape(-1, 3)
    for key, table in (("curve_x", x), ("curve_inv", inv)):
        words = table.view("<u4")
        _require(np.all(words == words[:, :1]), f"{key}: RGB axes")
    _require(np.all(x[1:] > x[:-1]) and np.all(inv > 0), "paper curve steps")
    _require(np.any(y != y[0], axis=0).all(), "paper curve flat")

    # The true double x and inv lie between the adjacent FP32 neighbours.
    # Their step product must straddle one, including rounded common inputs.
    def bounds(axis):
        v = axis[:, 0]
        _require(np.all(np.abs(v) < np.finfo("<f4").max), "paper curve range")
        return (np.nextafter(v, np.float32(d)).astype(np.float64) for d in (-np.inf, np.inf))

    xlo, xhi = bounds(x)
    ilo, ihi = bounds(inv)
    _require(
        np.all((xlo[1:] - xhi[:-1]) * ilo <= 1) and np.all((xhi[1:] - xlo[:-1]) * ihi >= 1),
        "paper inverse step bounds",
    )
    # No black/white correction, print_exposure=1, preflash off.
    _same(b["gain"], UNIT[:12], "exposure gain")
    _require(np.all(split["ep"][:3] > 0), "print gains")
    _same(b["ep"][12:], UNIT[12:], "preflash")
    if "TF" in traces:
        _same(traces["TF"]["fused_ep"], b["ep"] + b["gain"], "TF.fused_ep")
    for arm in SPLIT:
        if arm not in traces or arm == first:
            continue
        for key in ("ep", "gain", "spectral", "exposure"):
            _same(traces[arm][key], b[key], f"{arm}.{key}")
    for arm in ("TB", "TS"):
        if arm not in traces:
            continue
        _same(traces[arm]["curve_input"], traces[arm]["exposure"], f"{arm}.curve_input")
    if "TS" not in traces:
        return
    for key in ("cmy", "working"):
        _same(traces["TB"][key], traces["TS"][key], f"TB/TS.{key}")


CROP = (slice(36, 180), slice(32, 224))
CENTRES = {"C": 0.24, "Q": 0.76}
U = 2.0**-24


def _radius(w, h, arm):
    y, x = np.ogrid[:h, :w]
    return np.hypot((x + 0.5) / w - CENTRES[arm], (y + 0.5) / h - 0.29)


def _sample_bounds(grid):
    """Predeclared T0 FP32 diagnostic envelope for spk_optical_dodge_burn.

    At crop-relative pixel i the ideal cell coordinate is (5*i+1)/3.
    Assume at most 8u relative per division and round-to-nearest for basic
    operations. The 32u allowance on each normalized axis includes both
    divisions, centre/extent rounding, aspect, grid scale and half-cell
    subtraction. All crop edges are at least half a paper pixel away.
    The only cell line this rectangle can cross is the exact centre line
    (other fractions are 1/3 and 2/3). The extrema of a bilinear patch are
    at corners. Evaluate those corners on both sides of each crossed line.
    """

    def axis(size, length):
        mid = (5 * np.arange(size) + 1) / 3
        for sign in (-1, 0, 1):
            coord = np.clip(mid + sign * 32 * U * length, 0, length - 1)
            low = coord.astype(np.int64)
            yield low, np.minimum(low + 1, length - 1), coord - low

    plane = grid.astype(np.float64)
    low = np.full((144, 192), np.inf)
    high = np.zeros_like(low)
    corners = np.zeros_like(low)
    for j, k, wy in axis(144, H):
        for i, l, wx in axis(192, W):
            a, b = plane[np.ix_(j, i)], plane[np.ix_(j, l)]
            c, d = plane[np.ix_(k, i)], plane[np.ix_(k, l)]
            ev = ((1 - wx) * a + wx * b) * (1 - wy[:, None]) + ((1 - wx) * c + wx * d) * wy[:, None]
            low = np.minimum(low, ev)
            high = np.maximum(high, ev)
            corners = np.maximum.reduce((corners, a, b, c, d))
    # Absolute in local corner units, so a cancellation near zero does not
    # rely on a relative error bound. 16u covers both mix levels (either
    # algebraic form), the log10(2) multiplier and contraction or separate
    # rounding of the product. The final addition is bracketed separately.
    margin = 16 * U * corners
    scale = float(np.float32(0.3010299956639812))
    lower = np.zeros((H, W))
    upper = np.zeros_like(lower)
    lower[CROP] = np.maximum(0, low - margin) * scale
    upper[CROP] = (high + margin) * scale
    return lower, upper


def _sampling(arrays, arm, grid):
    before, after = arrays["exposure"], arrays["curve_input"]
    delta = after.astype(np.float64) - before
    changed = after.view("<u4") != before.view("<u4")
    active = changed.any(axis=2)
    lower, upper = _sample_bounds(grid)
    possible = upper > 0
    _require(not np.any(active & ~possible), f"{arm}: copied zero region")
    _require(np.all(delta[changed] > 0), f"{arm}: positive EV sign")
    # The shader adds one log10 exposure offset to all three channels. For
    # each FP32 result bracket the possible pre-rounding value by the two
    # adjacent midpoints. The three offset intervals must intersect.
    # Include unchanged pixels: a definite nonzero offset that cannot round
    # back to the input cannot be silently dropped. Where the cell is truly
    # tiny, a rounded copy may still be consistent with the grid.
    values = after[possible]
    _require(np.all(np.abs(values) < np.finfo("<f4").max), f"{arm}: optical range")
    pre = before[possible].astype(np.float64)
    post = values.astype(np.float64)
    lo = (np.nextafter(values, np.float32(-np.inf)) + post) * 0.5 - pre
    hi = (np.nextafter(values, np.float32(np.inf)) + post) * 0.5 - pre
    _require(np.all(lo.max(axis=1) <= hi.min(axis=1)), f"{arm}: unequal channel offsets")
    radius = _radius(192, 144, arm)
    core = radius <= 0.02
    center = delta[CROP][core]
    _require(len(center) == 35 and np.all(center > 0), f"{arm}: core")
    _require(not active[CROP][radius > 0.20].any(), f"{arm}: locality")
    valid = (lo.max(axis=1) <= upper[possible]) & (hi.min(axis=1) >= lower[possible])
    if not valid.all():
        y, x = np.argwhere(possible)[int(np.argmin(valid))]
        raise ValueError(f"{arm}: sample envelope at ({x},{y})")
    return {
        "active_pixels": int(active.sum()),
        "possible_pixels": int(possible.sum()),
        "zero_copy_pixels": int((~possible).sum()),
        "consistent_unchanged_pixels": int((possible & ~active).sum()),
        "max_grid_log10_interval": float(np.max(upper - lower)),
        "core_pixels": len(center),
        "core_mean_added_log10": center.mean(axis=0).tolist(),
        "nominal_core_added_log10": 1.5 * float(np.log10(2.0)),
        "max_added_log10": delta.max(axis=(0, 1)).tolist(),
    }


def _maps(traces, arrays, grids):
    result = {}
    for arm in ACTIVE:
        if arm not in traces:
            continue
        name = "Q" if arm == "TQ" else "C"
        row = traces[arm]
        _same(row["original_map"], grids[name], f"{arm}.original_map")
        effective = bytes(4 * N) if arm == "TB" else grids[name]
        for field in ("effective_map", "readback_map"):
            _same(row[field], effective, f"{arm}.{field}")
        if arm != "TB":
            grid = arrays[arm]["readback_map"].reshape(H, W)
            radius = _radius(W, H, name)
            _require(
                not np.signbit(grid).any()
                and np.all(grid <= 1.5)
                and np.all(grid[radius <= 0.02] == 1.5)
                and np.all(grid[radius > 0.20] == 0),
                f"{arm}: grid geometry",
            )
            result[arm] = _sampling(arrays[arm], name, grid)
            if "TB" not in arrays:
                continue
            core = _radius(192, 144, name) <= 0.02
            for field in ("cmy", "working"):
                response = arrays[arm][field][CROP][core] != arrays["TB"][field][CROP][core]
                _require(response.any(), f"{arm}: no {field} core response")
    return result


def _dependencies(arrays):
    # spk_curves is pointwise and channel-wise. The scanner and matmul3
    # depend on the full CMY triplet. Check even where other pixels changed.
    present = [arm for arm in ARMS if arm in arrays]
    for i, arm in enumerate(present):
        a = arrays[arm]
        for ref in present[:i]:
            b = arrays[ref]
            same_cmy = a["cmy"].view("<u4") == b["cmy"].view("<u4")
            if arm in SPLIT and ref in SPLIT:
                same_input = a["curve_input"].view("<u4") == b["curve_input"].view("<u4")
                _require(not np.any(same_input & ~same_cmy), f"{arm}/{ref}: curve determinism")
            changed = a["working"].view("<u4") != b["working"].view("<u4")
            _require(
                not np.any(same_cmy.all(axis=2) & changed.any(axis=2)), f"{arm}/{ref}: scan determinism"
            )


def _paper(row, arm):
    """Right-biased spk_curves interpolation with uploaded FP32 coefficients."""
    axis = row["curve_x"].reshape(-1, 3)[:, 0]
    inv = row["curve_inv"].reshape(-1, 3)[:, 0].astype(np.float64)
    values = row["curve_y"].reshape(-1, 3)
    inputs = row["curve_input"].reshape(-1, 3)
    output = row["cmy"].reshape(-1, 3)
    endpoints = 0
    peak = 0.0
    for channel in range(3):
        x = inputs[:, channel]
        y = values[:, channel]
        observed = output[:, channel]
        for mask, endpoint in ((x <= axis[0], 0), (x >= axis[-1], -1)):
            _require(
                np.all(observed[mask].view("<u4") == y[endpoint].view("<u4")), f"{arm}: curve endpoint"
            )
            endpoints += int(mask.sum())
        middle = (x > axis[0]) & (x < axis[-1])
        v = x[middle].astype(np.float64)
        i = np.searchsorted(axis, v, side="right") - 1
        f = (v - axis[i]) * inv[i]
        y0 = y[i].astype(np.float64)
        term = f * (y[i + 1] - y0)
        # Two subtractions, two products and the sum. The magnitude of
        # each term before the final cancellation covers separate or fused
        # evaluation; the two clamped branches above are literal copies.
        error = np.abs(observed[middle] - (y0 + term))
        bound = 8 * U * (np.abs(y0) + np.abs(term))
        _require(np.all(error <= bound), f"{arm}: curve envelope channel {channel}")
        peak = max(peak, float(error.max(initial=0)))
    return {"endpoint_words": endpoints, "interpolated_words": 3 * N - endpoints, "max_abs_error": peak}


def _exposure(b):
    # spk_print_exposure: unit gain, exp2 -> add 1e-10 -> log. The floor
    # changes dark values. Even at gain one the two planes need not match.
    # 32u times the scale of input and reference is a pre-registered FP32
    # diagnostic bound for the transcendental round trip, not an assertion
    # of correctly rounded device log/exp or a general GPU error guarantee.
    s = b["spectral"].astype(np.float64)
    expected = np.logaddexp(s * np.log(10.0), np.log(1e-10)) / np.log(10.0)
    err = np.abs(b["exposure"] - expected)
    bound = 32 * U * (1 + np.abs(s) + np.abs(expected))
    if np.any(err > bound):
        y, x, c = np.argwhere(err > bound)[0]
        raise ValueError(f"split: exposure envelope at ({x},{y},{c})")
    return {
        "words": 3 * N,
        "max_abs_error": float(err.max()),
        "max_error_over_bound": float((err / bound).max()),
    }


def check_prefix(traces, grids):
    """Stop before the next process as soon as a check becomes observable.

    A prefix is not evidence of a complete group. analyze() still requires
    all six observed arms and independently repeats every check.
    """
    order = ("TA", "TC", "TQ", "TB", "TS", "TF")
    _require(type(traces) is dict and traces and tuple(traces) == order[: len(traces)], "prefix")
    _keys(grids, CENTRES, "grids")
    arrays = {arm: _validate(arm, row) for arm, row in traces.items()}
    _constants(traces, arrays)
    _maps(traces, arrays, grids)
    _dependencies(arrays)
    if "TC" in arrays:
        _exposure(arrays["TC"])
    for arm in SPLIT:
        if arm in arrays:
            _paper(arrays[arm], arm)


def _split_checks(arrays):
    """Report bit equality separately from transfer-function consistency."""
    b = arrays["TB"]
    return {
        "bs_equal_words": {
            name: int(np.count_nonzero(b[name].view("<u4") == arrays["TS"][name].view("<u4")))
            for name in (*PLANES, "cmy", "working")
        },
        "exposure_to_curve_equal_words": {
            arm: int(
                np.count_nonzero(
                    arrays[arm]["exposure"].view("<u4") == arrays[arm]["curve_input"].view("<u4")
                )
            )
            for arm in ("TB", "TS")
        },
        "exposure": _exposure(b),
        "paper": {arm: _paper(arrays[arm], arm) for arm in SPLIT},
    }


def _difference(a, b):
    """First and worst are zero-based (x, y, channel) in full plane order."""
    changed = a.view("<u4") != b.view("<u4")
    delta = a.astype(np.float64) - b
    absolute = np.abs(delta)
    peak = float(absolute.max())
    worst = changed & (absolute == peak)

    def first(mask):
        if not mask.any():
            return None
        pixel, c = divmod(int(mask.argmax()), 3)
        return [pixel % W, pixel // W, c]

    return {
        "changed_pixels": int(changed.any(axis=2).sum()),
        "changed_words": int(changed.sum()),
        "signed_mean": delta.mean(axis=(0, 1)).tolist(),
        "abs_mean": absolute.mean(axis=(0, 1)).tolist(),
        "abs_p95": np.partition(absolute.reshape(N, 3), N * 95 // 100 - 1, axis=0)[
            N * 95 // 100 - 1
        ].tolist(),
        "peak_abs": peak,
        "first": first(changed),
        "worst": first(worst),
        "ties": int(worst.sum()),
    }


def analyze(traces, grids):
    """Return JSON-compatible T-only checks, or raise ValueError on a broken invariant.

    The scanner constants, original negative and all intermediate images are
    compared at their logical byte lengths. The result is for one surface.
    SF and FA are observations. Neither is required to be zero.
    """
    _keys(traces, ARMS, "traces")
    _keys(grids, CENTRES, "grids")
    for name in CENTRES:
        _floats(grids[name], N, name)
    arrays = {arm: _validate(arm, traces[arm]) for arm in ARMS}
    _constants(traces, arrays)
    sampling = _maps(traces, arrays, grids)
    _dependencies(arrays)
    split_checks = _split_checks(arrays)
    pairs = ("BA", "CB", "QB", "CA", "QA", "CQ", "BS", "SF", "FA")
    comparisons = {
        key: {pair: _difference(arrays["T" + pair[0]][key], arrays["T" + pair[1]][key]) for pair in pairs}
        for key in ("cmy", "working")
    }
    return {
        "pixels": N,
        "components": 3 * N,
        "shape": [H, W, 3],
        "paper_k": traces["TB"]["k"],
        "table_kernel": traces["TA"]["ops"][0],
        "ops": {arm: traces[arm]["ops"].copy() for arm in ARMS},
        "print_ep": arrays["TB"]["ep"].tolist(),
        "exposure_gain": arrays["TB"]["gain"].tolist(),
        "zero_map_words": N,
        "sampling": sampling,
        "split_checks": split_checks,
        "differences": comparisons,
    }
