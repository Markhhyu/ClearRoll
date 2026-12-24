"""Compare independent RAW-01 path declarations. Pure, in-memory, no I/O."""

FIELDS = (
    "pv",
    "kernel",
    "fallback",
    "frame",
    "surface",
    "raw_mode",
    "half_size",
    "src_width",
    "src_height",
    "cancelled",
    "cache_revision",
    "output_pixel_class",
)
FRAME_FIELDS = (
    "sample",
    "session",
    "generation",
    "sequence",
    "build",
    "resources",
    "extent",
)
PV_VALUES = (1, 2)
KERNELS = ("rcd", "malvar", "2x2")
LIBRAW_ALGORITHMS = (
    "linear",
    "bilinear",
    "vng",
    "ppg",
    "ahd",
    "dcb",
    "aahd",
    "afd",
    "vcd",
    "mixed",
    "lmmse",
    "amaze",
    "dht",
    "rcd",
    "xtrans",
    "half_size",
)
FALLBACKS = (
    "none",
    "gpu_disabled",
    "pixel_changing_config",
    "gpu_unavailable",
    "gpu_error",
)
SURFACES = (
    "preview_fit_first",
    "preview_full_quality",
    "preview_1to1",
    "preview_half_fast",
    "proof",
    "tiff16",
    "export_base",
    "export_film",
)
RAW_MODES = ("compatible16", "headroom")
EXTENTS = ("full", "half")
HALF_SIZE_SURFACES = ("preview_half_fast", "preview_fit_first")
_FULL_ONLY_SURFACES = (
    "preview_full_quality",
    "preview_1to1",
    "proof",
    "tiff16",
    "export_base",
    "export_film",
)
INPUT_REASONS = (
    "expected_invalid",
    "observed_invalid",
    "expected_unsupported_field",
    "expected_inconsistent",
    "observed_inconsistent",
)
REASON_CODES = tuple(
    sorted(
        INPUT_REASONS
        + tuple(
            f"{field}_{suffix}"
            for field in FIELDS
            for suffix in ("expected_unknown", "observed_unknown", "mismatch")
        )
    )
)
_RESERVED_IDS = (
    "unknown",
    "unmeasured",
    "missing",
    "null",
    "none",
    "undefined",
    "n/a",
    "na",
)
_CPU_KERNEL_PREFIX = "libraw:"


def _is_int(value):
    return type(value) is int


def _is_id(value):
    if type(value) is not str or not value:
        return False
    if value.lower() in _RESERVED_IDS:
        return False
    for ch in value:
        code = ord(ch)
        if (
            ch.isspace()
            or code < 32
            or 0x7F <= code <= 0x9F
            or ch in "/\\"
        ):
            return False
    return True


def _valid_pv(value):
    return _is_int(value) and value in PV_VALUES


def _valid_kernel(value):
    if type(value) is not str:
        return False
    if value in KERNELS:
        return True
    if not value.startswith(_CPU_KERNEL_PREFIX):
        return False
    return value[len(_CPU_KERNEL_PREFIX):] in LIBRAW_ALGORITHMS


def _valid_fallback(value):
    return type(value) is str and value in FALLBACKS


def _valid_extent(value):
    return type(value) is str and value in EXTENTS


def _valid_nonneg_int(value):
    return _is_int(value) and value >= 0


_FRAME_VALIDATORS = {
    "sample": _is_id,
    "session": _is_id,
    "generation": _valid_nonneg_int,
    "sequence": _valid_nonneg_int,
    "build": _is_id,
    "resources": _is_id,
    "extent": _valid_extent,
}


def _valid_surface(value):
    return type(value) is str and value in SURFACES


def _valid_raw_mode(value):
    return type(value) is str and value in RAW_MODES


def _valid_half_size(value):
    return type(value) is bool


def _valid_src_dim(value):
    return _is_int(value) and value >= 1


def _valid_cancelled(value):
    return type(value) is bool


def _valid_output_pixel_class(value):
    return _is_id(value)


_VALIDATORS = {
    "pv": _valid_pv,
    "kernel": _valid_kernel,
    "fallback": _valid_fallback,
    "surface": _valid_surface,
    "raw_mode": _valid_raw_mode,
    "half_size": _valid_half_size,
    "src_width": _valid_src_dim,
    "src_height": _valid_src_dim,
    "cancelled": _valid_cancelled,
    "cache_revision": _is_id,
    "output_pixel_class": _valid_output_pixel_class,
}


def _compare_frame(expected, observed, reasons):
    expected_dict = type(expected) is dict
    observed_dict = type(observed) is dict
    expected_unknown = not expected_dict
    observed_unknown = not observed_dict
    mismatch = False

    if expected_dict:
        if any(key not in FRAME_FIELDS for key in expected):
            expected_unknown = True
        if any(key not in expected for key in FRAME_FIELDS):
            expected_unknown = True
    if observed_dict:
        if any(key not in FRAME_FIELDS for key in observed):
            observed_unknown = True
        if any(key not in observed for key in FRAME_FIELDS):
            observed_unknown = True

    if expected_dict and observed_dict:
        for key in FRAME_FIELDS:
            expected_present = key in expected
            observed_present = key in observed
            expected_value = expected[key] if expected_present else None
            observed_value = observed[key] if observed_present else None
            expected_valid = (
                expected_present and _FRAME_VALIDATORS[key](expected_value)
            )
            observed_valid = (
                observed_present and _FRAME_VALIDATORS[key](observed_value)
            )
            if not expected_valid:
                expected_unknown = True
            if not observed_valid:
                observed_unknown = True
            if expected_valid and observed_valid and expected_value != observed_value:
                mismatch = True

    if expected_unknown:
        reasons.add("frame_expected_unknown")
    if observed_unknown:
        reasons.add("frame_observed_unknown")
    if mismatch:
        reasons.add("frame_mismatch")


def _inconsistent(record):
    kernel = record.get("kernel")
    fallback = record.get("fallback")
    half_size = record.get("half_size")
    pv = record.get("pv")
    src_width = record.get("src_width")
    src_height = record.get("src_height")
    surface = record.get("surface")
    frame = record.get("frame")
    cancelled = record.get("cancelled")
    output_pixel_class = record.get("output_pixel_class")

    kernel_ok = _valid_kernel(kernel)
    fallback_ok = _valid_fallback(fallback)
    half_ok = _valid_half_size(half_size)
    surface_ok = _valid_surface(surface)
    extent_ok = (
        type(frame) is dict
        and "extent" in frame
        and _valid_extent(frame["extent"])
    )
    extent = frame["extent"] if extent_ok else None

    if surface_ok:
        if half_ok:
            if half_size:
                if surface not in HALF_SIZE_SURFACES:
                    return True
            elif surface == "preview_half_fast":
                return True
        if extent_ok:
            if extent == "half":
                if surface in _FULL_ONLY_SURFACES:
                    return True
            elif surface == "preview_half_fast":
                return True
        if kernel_ok:
            kernel_is_half = kernel in ("2x2", "libraw:half_size")
            if surface == "preview_half_fast":
                if not kernel_is_half:
                    return True
            elif surface in _FULL_ONLY_SURFACES:
                if kernel_is_half:
                    return True
    if half_ok and extent_ok and half_size != (extent == "half"):
        return True
    if (
        _valid_cancelled(cancelled)
        and cancelled
        and _valid_output_pixel_class(output_pixel_class)
    ):
        return True
    if kernel_ok and fallback_ok:
        is_cpu = kernel.startswith(_CPU_KERNEL_PREFIX)
        is_fallback = fallback != "none"
        if is_cpu != is_fallback:
            return True
    if not kernel_ok:
        return False

    if kernel in ("rcd", "malvar"):
        if half_ok and half_size:
            return True
        if not half_ok and extent_ok and extent == "half":
            return True
        if fallback_ok and fallback != "none":
            return True
        if kernel == "rcd":
            if _valid_pv(pv) and pv == 1:
                return True
            if _valid_src_dim(src_width) and src_width < 9:
                return True
            if _valid_src_dim(src_height) and src_height < 9:
                return True
        elif (
            _valid_pv(pv) and pv == 2
            and _valid_src_dim(src_width) and src_width >= 9
            and _valid_src_dim(src_height) and src_height >= 9
        ):
            return True
        return False

    if kernel == "2x2":
        if half_ok and not half_size:
            return True
        if not half_ok and extent_ok and extent == "full":
            return True
        if fallback_ok and fallback != "none":
            return True
        return False

    if kernel.startswith(_CPU_KERNEL_PREFIX):
        if kernel == "libraw:half_size":
            if half_ok and not half_size:
                return True
            if not half_ok and extent_ok and extent == "full":
                return True
            if fallback_ok and fallback == "none":
                return True
            return False
        if half_ok and half_size:
            return True
        if not half_ok and extent_ok and extent == "half":
            return True
        if fallback_ok and fallback == "none":
            return True
        return False

    return False


def classify(expected, observed):
    """Compare independent path dictionaries; return status and finite reason codes."""
    if type(expected) is not dict or type(observed) is not dict:
        reasons = []
        if type(expected) is not dict:
            reasons.append("expected_invalid")
        if type(observed) is not dict:
            reasons.append("observed_invalid")
        return {"status": "unknown", "reasons": tuple(sorted(reasons))}

    reasons = set()
    if any(key not in FIELDS for key in expected):
        reasons.add("expected_unsupported_field")

    for field in FIELDS:
        expected_value = expected.get(field)
        observed_value = observed.get(field)
        if field == "frame":
            _compare_frame(expected_value, observed_value, reasons)
            continue
        expected_valid = _VALIDATORS[field](expected_value)
        observed_valid = _VALIDATORS[field](observed_value)
        if not expected_valid:
            reasons.add(f"{field}_expected_unknown")
        if not observed_valid:
            reasons.add(f"{field}_observed_unknown")
        if expected_valid and observed_valid and expected_value != observed_value:
            reasons.add(f"{field}_mismatch")

    if _inconsistent(expected):
        reasons.add("expected_inconsistent")
    if _inconsistent(observed):
        reasons.add("observed_inconsistent")

    if any(reason.endswith("_mismatch") for reason in reasons):
        status = "fail"
    elif reasons:
        status = "unknown"
    else:
        status = "pass"
    return {"status": status, "reasons": tuple(sorted(reasons))}
