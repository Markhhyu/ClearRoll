#!/usr/bin/env python3
"""WP-3J experiment: constrain full-size RGB Q95 gain JPEGs using two readbacks."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

import numpy as np

LIMIT = 4.0
MAX_RETRIES = 3


def corrections(native, other, spans):
    """Uniform code decrement per JPEG block and component at full gain."""
    spans = np.asarray(spans, dtype=float)
    if (native.shape != other.shape or native.ndim != 3 or native.shape[2] != 3
            or spans.shape != (3,) or not np.isfinite(spans).all() or np.any(spans <= 0)):
        raise ValueError("expected two RGB planes and three positive stop ranges")
    worst = np.maximum(native, other)
    if not np.isfinite(native).all() or not np.isfinite(other).all():
        raise ValueError("non-finite decode")
    y, x, c = np.nonzero(worst > LIMIT)
    excess = np.log2((worst[y, x, c].astype(float) + 1/64) / (LIMIT + 1/64))
    steps = np.ceil(255 * excess / spans[c])
    plan = {}
    for row, col, channel, step in zip(y, x, c, steps):
        key = (int(row // 8), int(col // 8), int(channel))
        plan[key] = max(plan.get(key, 0), int(step))
    return plan


def apply(codes, plan):
    """Edit only source codes, never the decoded image. Partial edge blocks are legal."""
    for (row, col, channel), amount in plan.items():
        block = codes[row*8:row*8+8, col*8:col*8+8, channel]
        if not block.any():
            raise ValueError("gain block already at the code floor")
        np.subtract(block, np.minimum(block, min(255, amount)), out=block)


def collateral(before, after, target, touched):
    """Reject any changed decoded component outside the selected blocks."""
    changed = 0
    old_error = new_error = 0.0
    for start in range(0, len(before), 64):
        band = slice(start, start + 64)
        diff = before[band] != after[band]
        y, x, c = np.nonzero(diff)
        keys = set(zip((y + start) // 8, x // 8, c))
        if not keys.issubset(touched):
            raise ValueError("unrelated decoded components changed")
        if len(y):
            changed += int(np.count_nonzero(diff.any(axis=2)))
            ref = np.clip(target[band][diff], 0, LIMIT).astype(float)
            old_error += float(np.abs(before[band][diff] - ref).sum())
            new_error += float(np.abs(after[band][diff] - ref).sum())
    return dict(changed_pixels=changed, old_l1=old_error, new_l1=new_error)


def read_rgb(path, shape):
    return np.memmap(path, dtype="<f2", mode="r", shape=(*shape[:2], 4))[:, :, :3]


def jpeg_trials(candidates):
    """Encode every candidate as a separate RGB 4:4:4 JPEG block."""
    from io import BytesIO
    from PIL import Image

    h, w = candidates.shape[1:3]
    # Replicate the edited edge for partial blocks.
    tiles = np.pad(candidates, ((0, 0), (0, 8-h), (0, 8-w), (0, 0)), mode="edge")
    with BytesIO() as buf:
        Image.fromarray(tiles.reshape(-1, 8, 3)).save(buf, "JPEG", quality=95, keep_rgb=True, subsampling=0)
        buf.seek(0)
        with Image.open(buf) as trial:
            decoded = np.asarray(trial).reshape(-1, 8, 8, 3)[:, :h, :w]
    return decoded


def search_block(codes, channel, base, info, stored, native, target, *, single=False):
    """Fit the component after JPEG quantization, bounded to four local sweeps."""
    from hdr_readback import reconstruct

    h, w = codes.shape[:2]
    independent = reconstruct(base, stored, info, 1)
    worst = np.maximum(independent, native)[:, :, channel]
    y, x = np.unravel_index(worst.argmax(), worst.shape)
    count = int(codes[y, x, channel])
    if not count:
        return None
    ref = np.clip(target[..., channel], 0, LIMIT)
    step = float(info.maximum[channel] - info.minimum[channel]) / 255
    original = np.abs(native[..., channel] - ref).sum(dtype=float)
    best_loss = np.inf
    trial = codes.copy()
    for sweep in range(1 if single else 4):
        # Include every lower code at the brightest site on the first sweep.
        direct = count if sweep == 0 else 0
        offsets = np.array([d for d in range(-8, 9) if d], dtype=np.int16)
        sites = 0 if single else h * w * len(offsets)
        candidates = np.repeat(trial[None], direct + sites, axis=0)
        if direct:
            candidates[:direct, y, x, channel] = np.arange(count - 1, -1, -1)
        if sites:
            rows = np.arange(sites)
            i, j = np.divmod(rows // len(offsets), w)
            values = trial[i, j, channel] + offsets[rows % len(offsets)]
            candidates[direct + rows, i, j, channel] = np.clip(values, 0, 255)

        decoded = jpeg_trials(candidates)
        predicted = reconstruct(base, decoded, info, 1)[..., channel]
        # Estimate native changes from the decoded code difference. The actual
        # decoder always runs again on the complete JPEG before accepting it.
        delta = decoded[..., channel].astype(float) - stored[..., channel]
        estimate = (native[..., channel].astype(float) + 1/64) * np.exp2(step * delta) - 1/64
        feasible = (np.maximum(predicted, estimate) <= LIMIT).all(axis=(1, 2))
        loss = np.where(feasible, np.abs(estimate - ref).sum(axis=(1, 2)), np.inf)
        best = loss.argmin()
        if loss[best] >= best_loss:
            break
        best_loss = loss[best]
        trial = candidates[best].copy()
    return trial[..., channel] if best_loss < original else None


def retry_step(codes, channel, stored, native, other, span):
    """Find a uniform reduction that survives Q95 quantization on a stubborn block."""
    original = codes[..., channel]
    count = int(original.max())
    if not count:
        raise ValueError("gain block already at the code floor")
    # The JPEG decoder clamps to 255. Reducing a saturated input by one
    # code repeatedly can leave the stored maximum unchanged for many steps.
    steps = np.arange(1, count + 1, dtype=np.int16)[:, None, None]
    trials = np.repeat(codes[None], count, axis=0)
    trials[..., channel] = np.maximum(original - steps, 0)
    decoded = jpeg_trials(trials)[..., channel]
    delta = decoded.astype(float) - stored[..., channel]
    worst = np.maximum(native[..., channel], other[..., channel]).astype(float)
    estimate = (worst + 1/64) * np.exp2(span / 255 * delta) - 1/64
    feasible = np.flatnonzero((estimate <= LIMIT).all(axis=(1, 2)))
    # The full decode remains authoritative even at the code floor.
    return int(feasible[0]) + 1 if feasible.size else count


def inspect(folder, target, stats, search_codes=None, *, single=False, retry_codes=None):
    """Check actual JPEGs. Use the larger of the two decoded values for feedback."""
    from PIL import Image
    from hdr_readback import linear_base, read_profile, reconstruct

    shape = target.shape
    patches = {}
    native = read_rgb(folder / "decoded.raw", shape)
    plan = {}
    count = 0
    maximum = 0.0
    with Image.open(folder / "pair.jpg") as base, Image.open(folder / "pair.jpg") as gain:
        info, encoding = read_profile(base, gain)
        if (encoding != "RGB" or info.weight(LIMIT) != 1 or not np.all(info.gamma == 1)
                or not np.all(info.alternate_offset == 1/64) or base.size != (shape[1], shape[0])):
            raise ValueError("expected the full-size Q95 study profile")
        # Each band starts at a JPEG block boundary.
        for start in range(0, shape[0], 64):
            box = (0, start, shape[1], min(start + 64, shape[0]))
            linear = linear_base(np.asarray(base.crop(box)))
            stored = np.asarray(gain.crop(box))
            other = reconstruct(linear, stored, info, 1.0)
            count += int(np.count_nonzero(other.max(axis=2) > LIMIT))
            maximum = max(maximum, float(other.max()))
            band = native[start:box[3]].astype(np.float32)
            partial = corrections(band, other, info.maximum - info.minimum)
            for (row, col, channel), amount in partial.items():
                key = (row + start // 8, col, channel)
                plan[key] = amount
                if search_codes is not None or retry_codes is not None:
                    local = np.s_[row*8:row*8+8, col*8:col*8+8]
                    full = np.s_[start+row*8:start+row*8+8, col*8:col*8+8]
                    if retry_codes is not None:
                        span = float(info.maximum[channel] - info.minimum[channel])
                        plan[key] = retry_step(retry_codes[full], channel, stored[local],
                                               band[local], other[local], span)
                        continue
                    patch = search_block(search_codes[full], channel, linear[local], info,
                                         stored[local], band[local], target[full], single=single)
                    if patch is not None:
                        patches[key] = patch
    return dict(native=stats, independent_over=count, independent_max=maximum,
                blocks_to_adjust=len(plan), searched_patches=len(patches)), plan, patches


def feedback(app, folder, target, codes, control, metadata, *, mode="local"):
    from hdr_map_scale import measure

    first, plan, patches = inspect(folder, target, control, None if mode == "uniform" else codes,
                                   single=mode == "single")
    rounds = [first]
    touched = set()
    baseline = folder / "baseline.raw"
    for attempt in range(MAX_RETRIES):
        if not plan:
            break
        if not touched:
            shutil.copyfile(folder / "decoded.raw", baseline)
        for (row, col, channel), patch in patches.items():
            codes[row*8:row*8+8, col*8:col*8+8, channel] = patch
        apply(codes, {key: n for key, n in plan.items() if key not in patches})
        touched.update(plan)
        stats, current = measure(app, folder, target, codes, 1)
        if current != metadata:
            raise ValueError("gain metadata changed")
        report, plan, patches = inspect(folder, target, stats,
                                        retry_codes=codes if attempt + 1 < MAX_RETRIES else None)
        rounds.append(report)
    if plan:
        raise ValueError(f"remaining block components above limit after {MAX_RETRIES} retries: {len(plan)}")
    effects = dict(changed_pixels=0, old_l1=0.0, new_l1=0.0)
    if touched:
        effects = collateral(read_rgb(baseline, target.shape), read_rgb(folder / "decoded.raw", target.shape),
                             target, touched)
    return dict(mode=mode, rounds=rounds, adjusted_block_components=len(touched), **effects)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("host", "probe", "resources", "raw", "uhdr"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--mode", choices=("local", "single", "uniform"), default="local")
    args = parser.parse_args()
    if sys.platform != "win32" or not __debug__:
        parser.error("use Windows Python with assertions enabled")
    for key, path in vars(args).items():
        if isinstance(path, Path):
            setattr(args, key, path.resolve(strict=True))
    if args.host.samefile(args.probe) or "CLEARROLL_TEST_HDR_CAPTURE" in os.environ:
        parser.error("use distinct hosts and leave CLEARROLL_TEST_HDR_CAPTURE unset")
    sys.path.append(str(Path(__file__).resolve().parents[1] / "engine" / "tests"))
    from host_hdr_full import capture_pair, digest
    from hdr_map_scale import gain_codes, measure

    before = digest(args.raw)
    with TemporaryDirectory(prefix="clearroll-hdr-peak-") as tmp:
        root = Path(tmp)
        result = capture_pair(args, args.raw, root)
        folder = root / "probe"
        w, h = result["stock"]["size"]
        target = np.memmap(folder / "pre-gamut.rgb32f", dtype="<f4", mode="r", shape=(h, w, 3))
        try:
            codes = gain_codes(folder, target)
            stats, metadata = measure(args.uhdr, folder, target, codes, 1)
            result["feedback"] = feedback(args.uhdr, folder, target, codes, stats, metadata,
                                          mode=args.mode)
        finally:
            del target
        assert before == digest(args.raw) == digest(root / ("input" + args.raw.suffix))
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
