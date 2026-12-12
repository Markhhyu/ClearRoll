#!/usr/bin/env python3
"""Compare ordinary PV2 preview and an exposure-only HDR path in one FP16 frame."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

import numpy as np

from hdr_display import capture_window, chart, score


def select_region(target):
    """Same integer crop on both paths, including a brightest reference pixel."""
    if (target.ndim != 3 or target.shape[2] != 3 or target.shape[0] < 64
            or target.shape[1] < 96 or not np.isfinite(target).all()):
        raise ValueError("expected a finite RGB image at least 96 by 64")
    y, x, _ = np.unravel_index(target.argmax(), target.shape)

    def span(n, peak):
        size = min(512, n)
        start = max(0, min(int(peak) - size // 2, n - size))
        return slice(start, start + size)
    return span(target.shape[0], y), span(target.shape[1], x)


def prepare(preview, linear, matrix, ev):
    if (linear.ndim != 3 or linear.shape[-1] != 3 or preview.shape != (*linear.shape[:2], 4)
            or preview.dtype != np.dtype("<u2") or linear.dtype != np.dtype("<f4")
            or not np.all(preview[..., 3] == 65535) or matrix.shape != (3, 3)
            or ev not in (0, 2)):
        raise ValueError("invalid PV2 frame pair")
    params = np.array([0, 2**ev, *matrix.ravel()], dtype="<f4")
    target = (linear.astype(float) * 2**ev) @ matrix.astype(float).T
    rows, cols = select_region(target)
    params[0] = cols.stop - cols.start
    inputs = {"preview.bin": preview[rows, cols], "print.bin": linear[rows, cols], "params.bin": params}
    return inputs, target[rows, cols], [cols.start, rows.start]


def compare(left, right, preview, target):
    # The ordinary preview is already encoded. Compare its own inverse transfer
    # independently so a second copy of the HDR candidate cannot pass as SDR.
    encoded = preview[..., :3].astype(float) / 65535
    ordinary = np.where(encoded <= .04045, encoded / 12.92, ((encoded + .055) / 1.055) ** 2.4)
    ref = np.clip(target, 0, 4)
    stats = score(left, right, ref)
    stats["reference"] = stats.pop("decoded")
    sdr_error = np.abs(left - ordinary)
    if sdr_error.max() > .025 or stats["maximum"] > .05:
        raise ValueError(f"window differs from reference: SDR {sdr_error.max()}, HDR {stats}")
    highlights = ref.max(axis=2) > 1.01
    observed = right.max(axis=2) > 1.01
    # Count pixels above white in all three channels separately. One large
    # component alone may simply reflect conversion between different gamuts.
    return dict(**stats, all_above=int((right.min(axis=2) > 1.01).sum()),
                reference_all_above=int((ref.min(axis=2) > 1.01).sum()),
                sdr_max_error=float(sdr_error.max()),
                missed=int((highlights & ~observed).sum()), extra=int((observed & ~highlights).sum()),
                above_four=int((target.max(axis=2) > 4).sum()))


def measure(exe, preview, linear, matrix, ev):
    inputs, target, origin = prepare(preview, linear, matrix, ev)
    h, w = target.shape[:2]
    with TemporaryDirectory(prefix="clearroll-linear-") as name:
        root = Path(name)
        for key, plane in inputs.items():
            (root / key).write_bytes(plane.tobytes())
        left, right, white = capture_window(exe, root, w, h, "--linear")
    return dict(origin=origin, size=[w, h], exposure=ev, white=white,
                **compare(left, right, inputs["preview.bin"], target))


def raw(args):
    from host_hdr_feasibility import isolated_host, linear_print
    from host_hdr_full import digest
    from host_proof import good

    initial = digest(args.raw)
    with TemporaryDirectory(prefix="clearroll-print-") as name:
        root = Path(name)
        photo = root / ("input" + args.raw.suffix)
        shutil.copyfile(args.raw, photo)
        with isolated_host(args.host, args.resources, root, capture=False) as host:
            hello, _ = good(host, "hello")
            assert hello["backend"]["render_core"] == "native-vulkan"
            params = dict(grain_active=False, glare_active=False, halation_active=False,
                          auto_exposure=False, preview_long_edge=1024,
                          film_stock="kodak_portra_400", print_stock="kodak_portra_endura")
            opened, _ = good(host, "open", dict(path=str(photo), params=params, process_version=2,
                                                decode={"raw_mode": "headroom"}))
            assert opened["kind"] == "raw"
            assert all(opened["params"][k] == v for k, v in params.items())
            req = dict(session=opened["session"], process_version=2, tier="live", generation=1, display="srgb")
            linear, matrix = linear_print(host, req)
            h, w = linear.shape[:2]
            view, payload = good(host, "render_view", dict(**req, format="rgba16", adjustments={"exposure": 2}))
            image = view["image"]
            assert (view["process_version"], view["tier"], view["print_cached"]) == (2, "live", True)
            assert (image["width"], image["height"], image["row_bytes"]) == (w, h, 8*w)
            assert (image["format"], image["color_space"]) == ("rgba16", "sRGB")
            preview = np.frombuffer(payload, "<u2").reshape(h, w, 4)
            good(host, "close", {"session": opened["session"]})
            good(host, "shutdown")
        assert initial == digest(photo) == digest(args.raw)
    return dict(full_size=[w, h], **measure(args.display, preview, linear, matrix, 2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("display", "host", "resources", "raw"):
        parser.add_argument("--" + key, type=Path, required=key == "display")
    args = parser.parse_args()
    if sys.platform != "win32" or not __debug__ or "CLEARROLL_TEST_HDR_CAPTURE" in os.environ:
        parser.error("use Windows with assertions and no HDR capture override")
    for key, path in vars(args).items():
        if path is not None:
            setattr(args, key, path.resolve(strict=True))
    inputs = (args.raw, args.host, args.resources)
    if any(inputs) and not all(inputs):
        parser.error("supply --raw, --host and --resources together")
    if args.raw:
        sys.path.append(str(Path(__file__).resolve().parents[1] / "engine" / "tests"))
        result = raw(args)
    else:
        linear = chart()
        preview = np.full((*linear.shape[:2], 4), 65535, dtype="<u2")
        preview[..., :3] = np.rint((1.055 * np.minimum(linear, 1)**(1/2.4) - .055) * 65535)
        result = measure(args.display, preview, linear, np.eye(3), 0)
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
