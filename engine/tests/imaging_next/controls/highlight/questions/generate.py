"""Rebuild RAW-03F synthetic blind questions from the registered PLAN only.

This file does not import the receiver or its reference implementation.  No real
input, host metadata, environment settings, or external files are read.  Run once
inside the coordinator's exclusive CPU gate with a 120-second process timeout.
The coordinator must independently hash the three outputs before handoff.

The bounded blind set samples the preregistered classes.  It does not replace the
receiver's separate 17 by 17 translation and affine-texture public tests.
"""
from __future__ import annotations

import io
import json
from pathlib import Path
import time
import zipfile

import numpy as np


HEIGHT, WIDTH = 96, 112
BLACK, WHITE = 64, 1088
FAR = ((12, 12), (99, 12), (12, 83), (99, 83))
NEAR = ((40, 32), (72, 32), (40, 64), (72, 64))
GRAY = ((25, 24), (86, 24), (25, 71), (86, 71))
ROI = tuple((x, y) for y in range(42, 54) for x in range(50, 62))
FLAT_SHORT = np.array((832, 704, 448), dtype=np.int64)
FLAT_LONG = np.array((1088, 1088, 832), dtype=np.int64)
SHUFFLE_SEED = 0x03F_6D2A_71C9


def deadline(start: float) -> None:
    if time.monotonic() - start > 115:
        raise TimeoutError("synthetic generation exceeded its internal time budget")


def shifted_twice(signal: np.ndarray, dx4: int, dy4: int) -> np.ndarray:
    """Forward translation, evaluated on long coordinates using exact integers.

    Only this generator's integer-valued synthetic fields are accepted.  The
    denominator is retained until after all nonzero bilinear terms are summed.
    """
    yy, xx = np.indices((HEIGHT, WIDTH), dtype=np.int64)
    source_x4, source_y4 = 4 * xx - dx4, 4 * yy - dy4
    x0, fx = np.divmod(source_x4, 4)
    y0, fy = np.divmod(source_y4, 4)
    numerator = np.zeros((HEIGHT, WIDTH, 3), dtype=np.int64)
    for ox, wx in ((0, 4 - fx), (1, fx)):
        for oy, wy in ((0, 4 - fy), (1, fy)):
            sx, sy = x0 + ox, y0 + oy
            weight = wx * wy
            inside = ((sx >= 0) & (sx < WIDTH) & (sy >= 0) &
                      (sy < HEIGHT) & (weight != 0))
            numerator[inside] += (signal[sy[inside], sx[inside]] *
                                  weight[inside, None])
    # Multiplication by the shutter ratio of two leaves denominator eight.
    if np.any(numerator % 8):
        raise AssertionError("generator field requires forbidden rounding")
    return numerator // 8


def marker_signal(point: tuple[int, int]) -> np.ndarray:
    image = np.zeros((HEIGHT, WIDTH, 3), dtype=np.int64)
    x, y = point
    kernel = 64 * np.outer((1, 2, 1), (1, 2, 1))
    image[y - 1:y + 2, x - 1:x + 2] = kernel[:, :, None]
    return image


def make_pair(dx4: int = 0, dy4: int = 0) -> tuple[np.ndarray, np.ndarray]:
    short = np.full((HEIGHT, WIDTH, 3), BLACK, dtype=np.int64)
    for point in FAR + NEAR:
        short += marker_signal(point)
    # Minimal support union: the fixed short 3x3 window, plus exactly the source
    # pixels with nonzero weight for the fixed long 3x3 window.  Do not extend a
    # common pad for every shift, or fill extra corners of the union's bounding box.
    # Static check for all 17x17 allowed displacements: in both frames this union
    # lies within center +/-3 on each axis.  Its x ranges [22,28] and [83,89] are
    # disjoint from every fixed marker window's x range: [6,18], [34,46],
    # [66,78], [93,105].  This covers every sign combination without a gray/marker
    # intersection; it is a construction bound, not an executed receiver test.
    for x, y in GRAY:
        short[y - 1:y + 2, x - 1:x + 2] = 192
        gx0 = (4 * (x - 1) - dx4) // 4
        gx1 = -(-(4 * (x + 1) - dx4) // 4)
        gy0 = (4 * (y - 1) - dy4) // 4
        gy1 = -(-(4 * (y + 1) - dy4) // 4)
        short[gy0:gy1 + 1, gx0:gx1 + 1] = 192
    # Construct support around the inverse of the fixed long-domain rectangle.
    # Padding is displacement-dependent to avoid contaminating marker windows.
    x0, x1 = (4 * 49 - dx4) // 4, -(-(4 * 62 - dx4) // 4)
    y0, y1 = (4 * 41 - dy4) // 4, -(-(4 * 54 - dy4) // 4)
    short[y0:y1 + 1, x0:x1 + 1] = FLAT_SHORT
    return short, render_long(short, dx4, dy4)


def render_long(short: np.ndarray, dx4: int, dy4: int) -> np.ndarray:
    return np.clip(BLACK + shifted_twice(short - BLACK, dx4, dy4), BLACK, WHITE)


def nonzero_support(x: int, y: int, dx4: int, dy4: int):
    """Integer geometry oracle; independent of any receiver or image fitting."""
    x0, fx = divmod(4 * x - dx4, 4)
    y0, fy = divmod(4 * y - dy4, 4)
    for ox, wx in ((0, 4 - fx), (1, fx)):
        for oy, wy in ((0, 4 - fy), (1, fy)):
            if wx * wy:
                yield x0 + ox, y0 + oy


def accepted_counts(dx4: int, dy4: int,
                    invalid_short: set[tuple[int, int]],
                    artifacts: set[tuple[int, int]]) -> list[int]:
    short_excluded = {p for p in ROI if
                      invalid_short.intersection(nonzero_support(*p, dx4, dy4))}
    artifact_only = (set(ROI) & artifacts) - short_excluded
    return [len(ROI) - len(short_excluded) - len(artifact_only),
            len(short_excluded), len(artifact_only)]


def move_one_marker(long: np.ndarray, point: tuple[int, int],
                    dx4: int, dy4: int, channel: int | None = None) -> None:
    original = shifted_twice(marker_signal(point), dx4, dy4)
    moved = shifted_twice(marker_signal(point), dx4 + 1, dy4)
    if channel is None:
        long += moved - original
    else:
        long[:, :, channel] += moved[:, :, channel] - original[:, :, channel]


def validate_accepted(short: np.ndarray, long: np.ndarray, dx4: int, dy4: int,
                      invalid_short: set[tuple[int, int]],
                      artifacts: set[tuple[int, int]], expected: list[int]) -> None:
    """Check construction promises, without deciding acceptance of unknown data."""
    if expected[0] <= 0 or sum(expected) != 144:
        raise AssertionError("invalid accepted-case count contract")
    for x, y in GRAY:
        if not (np.all(short[y - 1:y + 2, x - 1:x + 2] == 192) and
                np.all(long[y - 1:y + 2, x - 1:x + 2] == 320)):
            raise AssertionError("independent gray construction failed")
    for point in FAR + NEAR:
        x, y = point
        for image, energy, shift4 in ((short, 1024, (0, 0)),
                                      (long, 2048, (dx4, dy4))):
            signal = image[y - 6:y + 7, x - 6:x + 7] - BLACK
            yy, xx = np.indices((13, 13), dtype=np.int64)
            for channel in range(3):
                plane = signal[:, :, channel]
                if (int(plane.sum()) != energy or
                        int((plane * (4 * (xx + x - 6))).sum()) !=
                        energy * (4 * x + shift4[0]) or
                        int((plane * (4 * (yy + y - 6))).sum()) !=
                        energy * (4 * y + shift4[1])):
                    raise AssertionError("marker construction failed")
    for p in ROI:
        support = tuple(nonzero_support(*p, dx4, dy4))
        if invalid_short.intersection(support) or p in artifacts:
            continue
        if any(not np.array_equal(short[sy, sx], FLAT_SHORT) for sx, sy in support):
            raise AssertionError("accepted scored support is not the default flat field")
        if not np.array_equal(long[p[1], p[0]], FLAT_LONG):
            raise AssertionError("accepted long field changed at a scored point")


def assemble(start: float):
    cases = []

    def add(reason, short, long, displacement=(0, 0), answer=None,
            domain=0, direction=1, invalid_short=(), artifacts=()):
        deadline(start)
        dx4, dy4 = displacement
        if answer is not None:
            expected = accepted_counts(dx4, dy4, set(invalid_short), set(artifacts))
            if answer != expected:
                raise AssertionError("independent expected-count construction disagrees")
            validate_accepted(short, long, dx4, dy4, set(invalid_short),
                              set(artifacts), expected)
        for frame in (short, long):
            if frame.shape != (HEIGHT, WIDTH, 3) or np.any((frame < 0) | (frame > 65535)):
                raise AssertionError("invalid question image")
        cases.append((short.astype(np.uint16), long.astype(np.uint16),
                      (dx4, dy4), domain, direction, answer, reason))

    for displacement in ((0, 0), (8, 8), (-8, -8), (1, -3), (-7, 5)):
        add("registered_translation", *make_pair(*displacement), displacement,
            answer=[144, 0, 0])

    short, _ = make_pair()
    short[47, 62, 0] = WHITE
    add("zero_weight_neighbor", short, render_long(short, 0, 0),
        answer=[144, 0, 0], invalid_short=((62, 47),))

    for displacement, channel, endpoint, count in (
            ((0, 0), 0, WHITE, 1), ((1, 0), 1, BLACK, 2),
            ((1, -3), 2, WHITE, 4)):
        short, _ = make_pair(*displacement)
        short[47, 55, channel] = endpoint
        add("nonzero_weight_short_endpoint", short,
            render_long(short, *displacement), displacement,
            answer=[144 - count, count, 0], invalid_short=((55, 47),))

    short, long = make_pair()
    long[47, 55] = WHITE
    add("long_all_saturated_artifact", short, long, answer=[143, 0, 1],
        artifacts=((55, 47),))

    short, long = make_pair(-3, 1)
    long[47, 55] = BLACK
    long[49, 57] = BLACK
    add("long_no_signal_artifact", short, long, (-3, 1), answer=[142, 0, 2],
        artifacts=((55, 47), (57, 49)))

    short, _ = make_pair()
    short[47, 55, 0] = WHITE
    long = render_long(short, 0, 0)
    long[47, 55] = WHITE
    long[49, 57] = WHITE
    add("short_priority_over_long_artifact", short, long, answer=[142, 1, 1],
        invalid_short=((55, 47),), artifacts=((55, 47), (57, 49)))

    short, long = make_pair(1, -3)
    for x, y in GRAY:
        long[y - 1:y + 2, x - 1:x + 2] = 321
    add("observable_illumination_change", short, long, (1, -3))

    short, _ = make_pair()
    short[47, 55] = (800, 672, 416)
    long = render_long(short, 0, 0)
    long[47, 55] = FLAT_LONG
    long[47, 56] = (1088, 1088, 768)
    add("observable_local_motion", short, long)

    short, long = make_pair(1, -3)
    move_one_marker(long, NEAR[0], 1, -3)
    add("local_guard_motion", short, long, (1, -3))

    short, long = make_pair(-3, 1)
    move_one_marker(long, FAR[2], -3, 1)
    add("inconsistent_far_registration", short, long, (-3, 1))

    short, long = make_pair(1, -3)
    add("reversed_displacement_declaration", short, long, (-1, 3))

    short, long = make_pair(-7, 5)
    add("invalid_orientation", short, long, (-7, 5), direction=3)

    short, long = make_pair(3, -1)
    add("invalid_color_domain", short, long, (3, -1), domain=1)

    short, long = make_pair(9, 0)
    add("outside_translation_limit", short, long, (9, 0))

    short, _ = make_pair(1, -3)
    for x, y in ROI:
        for sx, sy in nonzero_support(x, y, 1, -3):
            short[sy, sx, 0] = WHITE
    add("empty_common_mask", short, render_long(short, 1, -3), (1, -3))

    short, long = make_pair()
    short[24, 25] = 191
    add("invalid_independent_gray", short, long)

    short, long = make_pair(1, -3)
    move_one_marker(long, NEAR[1], 1, -3, channel=0)
    add("channel_disagreement_in_registration", short, long, (1, -3))

    short, long = make_pair(-3, 1)
    long[47, 55, 2] = 831
    add("one_code_bright_region_drift", short, long, (-3, 1))

    if len(cases) != 24:
        raise AssertionError("registered blind question count changed")
    order = np.random.Generator(np.random.PCG64(SHUFFLE_SEED)).permutation(len(cases))
    cases = [cases[int(i)] for i in order]
    arrays = {
        "short": np.stack([c[0] for c in cases]),
        "long": np.stack([c[1] for c in cases]),
        "declared": np.asarray([c[2] for c in cases], dtype=np.int16),
        "domain": np.asarray([c[3] for c in cases], dtype=np.uint8),
        "direction": np.asarray([c[4] for c in cases], dtype=np.uint8),
    }
    return arrays, [c[5] for c in cases], [c[6] for c in cases]


def deterministic_npz(arrays) -> bytes:
    """Use constant ZIP headers: no machine names, real timestamps, or comments."""
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, array in arrays.items():
            payload = io.BytesIO()
            np.lib.format.write_array(payload, array, allow_pickle=False)
            info = zipfile.ZipInfo(name + ".npy", date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 0
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = 0
            archive.writestr(info, payload.getvalue())
    return output.getvalue()


def main() -> None:
    start = time.monotonic()
    directory = Path(__file__).resolve().parent
    names = ("questions.npz", "answers.json", "reasons.json")
    if any((directory / name).exists() for name in names):
        raise FileExistsError("blind outputs already exist; refusing to overwrite")
    arrays, answers, reasons = assemble(start)
    contents = (deterministic_npz(arrays),
                (json.dumps(answers, separators=(",", ":")) + "\n").encode("utf-8"),
                (json.dumps(reasons, separators=(",", ":")) + "\n").encode("utf-8"))
    deadline(start)
    # Exclusive creation also protects against a race after the initial check.
    # If an unexpected write error occurs, retain partial outputs for the owner.
    for name, content in zip(names, contents, strict=True):
        with (directory / name).open("xb") as stream:
            stream.write(content)
    print("generated_count=24; coordinator must independently freeze output hashes")


if __name__ == "__main__":
    main()
