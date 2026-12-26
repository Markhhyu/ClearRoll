"""Independent M-Q3 request oracle. No shared session code or step tables."""

import json
from pathlib import Path

FIXED = {
    "film_stock": "kodak_vision3_50d",
    "print_stock": "kodak_2383",
    "scan_film": False,
    "auto_exposure": True,
    "auto_exposure_method": "balanced",
    "grain_seed": 12403,
    "grain_active": False,
    "glare_active": False,
    "print_grain_amount": 0,
    "halation_active": False,
    "contrast_mask_active": False,
    "scanner_unsharp_amount": 0,
    "scanner_lens_blur": 0,
    "overscan_active": False,
    "date_imprint_active": False,
    "preview_long_edge": 1600,
    "filter_shift_scale": 40,
}
ORIGINAL = {"y_filter_shift": 0.40, "m_filter_shift": -0.30}
SECOND = {"y_filter_shift": 0.65, "m_filter_shift": -0.35}
MANUAL = {"y_filter_shift": 0.25, "m_filter_shift": -0.15}
ZERO = {"y_filter_shift": 0.0, "m_filter_shift": 0.0}

# Explicit camera sessions, operations and generations, separate from the driver.
SCRIPT = (
    "openA check {P} v1 progress check {W} "
    "e2-repeat progress check v3 progress check "
    "edit check v4 progress check e5-manual progress check "
    "reset check v6 progress check e7-zero progress check "
    "edit check e8-restored progress check v9 progress check "
    "rebuild check v10 progress check e11-rebuild progress check close "
    "openB check v12 progress check close openA check v13 progress check e14-return progress check close"
)


def verify_stream(role, packets, ids, base):
    if (
        role not in ("MC0", "MP", "MW", "MC1", "RC0", "RP", "RW", "RC1")
        or len(set(ids)) != len(ids)
        or len(ids) != 3
    ):
        raise ValueError("unregistered sequence")
    if not isinstance(base, Path):
        raise TypeError("base")
    tag = role[1:]
    tasks = SCRIPT.format(
        P="solve check" if tag == "P" else "", W="solve check" if tag == "W" else ""
    ).split()
    entries = [("hello", {})]
    document = iter(ids)
    active = None
    for step in tasks:
        if step in ("openA", "openB"):
            if active is not None:
                raise ValueError("overlap")
            ab = step[-1]
            a = ORIGINAL if ab == "A" else SECOND
            entries.append(
                (
                    "open",
                    {"path": str(base / (ab + ".png")), "process_version": 2, "params": {**FIXED, **a}},
                )
            )
            active = next(document)
            continue
        if not active:
            raise ValueError("missing open")
        opts = {"session": active}
        method = step
        if step == "check":
            method = "get_params"
        elif step == "close":
            active = None
        elif step == "solve":
            opts["target"] = "both"
        elif step in ("edit", "reset", "rebuild"):
            method = "set_params"
            opts["delta"] = {"edit": MANUAL, "reset": ZERO, "rebuild": {**FIXED, **MANUAL}}[step]
        elif step == "progress":
            pass
        elif step[0] in ("v", "e"):
            gen, _, label = step[1:].partition("-")
            opts.update(
                process_version=2,
                geometry={},
                adjustments={},
                tier="full",
                display="srgb",
                long_edge=0,
                generation=int(gen),
            )
            if step[0] == "v":
                method = "render_view"
                opts.update(format="rgba16", export_intent=False)
            else:
                method = "export_frame"
                opts.update(
                    path=str(base / (label + ".tif")),
                    format="tiff16",
                    color_space="sRGB",
                    tiff_compression="none",
                )
        else:
            raise ValueError("unknown operation")
        entries.append((method, opts))
    required = 62 if tag in ("P", "W") else 60
    if len(entries) != required or len(packets) != required or active is not None:
        raise ValueError("sequence length")
    for i, (actual, (command, fields)) in enumerate(zip(packets, entries, strict=True), 1):
        expected = {"id": i, "method": command, "params": fields}
        if json.dumps(actual, sort_keys=True, allow_nan=False) != json.dumps(
            expected, sort_keys=True, allow_nan=False
        ):
            raise ValueError("command sequence " + str(i))
