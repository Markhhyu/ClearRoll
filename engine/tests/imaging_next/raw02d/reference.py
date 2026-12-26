"""Offline TIFF intake for operator-confirmed completed exports only.

The input is the TIFF root, never a RAW directory. No recursive discovery,
sidecar lookup, automatic retry, resampling or writes to the input tree.
"""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import stat
import struct
import sys
import time
import zlib

import numpy as np
import tifffile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "raw02"))
from native import registration
from paired_tails import levels, compare_registered

APPS = ("CaptureOne", "Lightroom", "DxO")
BATCHES = ("Default", "Neutral")
IDS = tuple(f"S{i:02}" for i in range(1, 13))
MAX_BYTES = 512 << 20
FILE_ERRORS = (OSError, ValueError, RuntimeError, IndexError, KeyError, TypeError,
               OverflowError, struct.error, zlib.error, EOFError)


class Reject(ValueError):
    """Only constant reason codes go to the offline checklist."""


def local(path):
    path = Path(path)
    if path.drive.startswith("\\\\") or ".." in path.parts:
        raise Reject("unsafe_path")
    path = path.absolute()
    for p in reversed((path, *path.parents)):
        try:
            meta = p.lstat()
        except FileNotFoundError:
            break
        if stat.S_ISLNK(meta.st_mode) or getattr(meta, "st_file_attributes", 0) & 1024:
            raise Reject("linked")
    return path


@contextlib.contextmanager
def locked(path):
    if os.name != "nt":
        with path.open("rb") as stream:
            yield stream
        return
    import ctypes
    import msvcrt
    from ctypes import wintypes as wt
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    create = api.CreateFileW
    create.restype = wt.HANDLE
    create.argtypes = (wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID,
                       wt.DWORD, wt.DWORD, wt.HANDLE)
    handle = create(str(path), 0x80000000, 1, None, 3, 0x00200000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise Reject("busy")
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        api.CloseHandle(wt.HANDLE(handle))
        raise
    with os.fdopen(fd, "rb") as stream:
        yield stream


def complete(path):
    path = local(path)
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise Reject("not_regular")
    if not 0 < info.st_size <= MAX_BYTES or time.time() - info.st_mtime < 30:
        raise Reject("unfinished_or_size")
    with locked(path) as stream:
        before = os.fstat(stream.fileno())
        data = stream.read(info.st_size + 1)
        after = os.fstat(stream.fileno())
    if len(data) != info.st_size or any(
        (s.st_size, s.st_mtime_ns) != (info.st_size, info.st_mtime_ns)
        or not os.path.samestat(info, s) for s in (before, after, path.stat())
    ):
        raise Reject("changed")
    return data


def profile_kind(blob, standard):
    if not isinstance(blob, bytes) or not 132 <= len(blob) <= 4 << 20:
        raise Reject("missing_or_invalid_icc")
    if (int.from_bytes(blob[:4], "big") != len(blob)
            or blob[36:40] != b"acsp" or blob[16:20] != b"RGB "):
        raise Reject("icc_header")
    if blob == standard:
        return "exact"
    from icc import compatible
    if not compatible(blob, standard):
        raise Reject('other_icc')
    return 'matrix_trc'


def decode(data, standard):
    return _decode(data, standard, False)


def observe_default(data, standard, app, expected_shape):
    """Opt in to native inspection only. Never submit these records to scan."""
    if app not in APPS:
        raise Reject("slot")
    pixels, info = _decode(data, standard, app)
    h, w = pixels.shape[:2]
    if (w > h) != (expected_shape[1] > expected_shape[0]):
        raise Reject("upright_aspect_mismatch")
    return pixels, dict(info, status="DEFERRED_EXTERNAL", pixel_comparison=False,
                        orientation_verified=False, operator_settings="unknown",
                        same_size=tuple(expected_shape[:2]) == (h, w))


def _thumbnail(page, w, h):
    if (page.subifds or page.dtype != np.uint8 or page.samplesperpixel != 3
            or page.photometric != 2 or page.planarconfig != 1 or page.extrasamples
            or not 0 < page.imagewidth <= min(512, w // 4)
            or not 0 < page.imagelength <= min(512, h // 4)
            or page.tags.valueof(254) not in (None, 0, 1)
            or page.compression != 1 or page.is_tiled):
        raise Reject("extra_page_unknown")
    if (not page.dataoffsets or sum(page.databytecounts) != 3 * page.imagewidth * page.imagelength):
        raise Reject("extra_page_bounds")
    return list(zip(page.dataoffsets, page.databytecounts, strict=True))


def _decode(data, standard, observation):
    with tifffile.TiffFile(io.BytesIO(data)) as tif:
        n = len(tif.pages)
        if n not in ((1, 2) if observation else (1,)) or tif.pages[0].subifds:
            raise Reject("pages")
        page = tif.pages[0]
        if (page.dtype != np.uint16 or page.bitspersample != 16
                or page.samplesperpixel != 3 or page.photometric != 2
                or page.planarconfig != 1 or page.extrasamples):
            raise Reject("rgb16")
        h, w = page.imagelength, page.imagewidth
        if min(h, w) < 64 or max(h, w) > 16384 or h * w > 64_000_000:
            raise Reject("dimensions")
        omitted = 274 not in page.tags
        if page.tags.valueof(274) != 1 and not (omitted and observation == "Lightroom"):
            raise Reject("orientation_unknown_or_not_upright")
        if page.compression not in (1, 5, 8, 32946):
            raise Reject("compression")
        spans = sorted(zip(page.dataoffsets, page.databytecounts, strict=True))
        end = 8
        extra = _thumbnail(tif.pages[1], w, h) if n == 2 else []
        for start, count in sorted(spans + extra):
            if start < end or count <= 0 or start + count > len(data):
                raise Reject("strip_bounds")
            end = start + count
        if not spans:
            raise Reject("empty")
        if not page.is_tiled:
            stride = page.rowsperstrip
            if stride <= 0 or len(spans) != (h + stride - 1) // stride:
                raise Reject("strips")
            if page.compression == 1 and any(
                count != min(stride, h - i * stride) * w * 6
                for i, count in enumerate(page.databytecounts)
            ):
                raise Reject("short_strip")
        else:
            th, tw = page.tilelength, page.tilewidth
            if (not 0 < th <= 4096 or not 0 < tw <= 4096 or th % 16 or tw % 16
                    or len(spans) != ((h + th - 1) // th) * ((w + tw - 1) // tw)
                    or (page.compression == 1 and any(n != th * tw * 6 for _, n in spans))):
                raise Reject("tiles")
        if observation == "DxO" and 34675 not in page.tags:
            exif = page.tags.valueof(34665) or {}
            if not isinstance(exif, dict) or exif.get("ColorSpace") != 1:
                raise Reject("unknown_encoding")
            profile = "icc_missing_exif_srgb_only"
        else:
            profile = profile_kind(page.tags.valueof(34675), standard)
        image = page.asarray(maxworkers=1)
        if image.shape != (h, w, 3) or image.dtype != np.uint16:
            raise Reject("decoded_shape")
        if all(np.count_nonzero(np.bincount(image[..., k].ravel(), minlength=65536)) <= 256
               for k in range(3)):
            raise Reject('suspected_8bit')
        flags = dict(extra_pages_thumbnail_only=bool(extra),
                     orientation_tag_omitted_assumed_1=omitted) if observation else {}
        return image, dict(**flags, scale_warning=bool(image.max() <= 32768), size=[w, h],
                           byteorder=tif.byteorder, icc=profile, compression=int(page.compression),
                           depth=16, orientation=None if omitted else 1)


def stems_for(app, batch, key):
    if app not in APPS or batch not in BATCHES or key not in IDS:
        raise Reject("slot")
    # The operator's DxO Default exports append this exact stem suffix.
    # An alias never takes precedence over another file for the same slot.
    return (key, key + "_DxO") if (app, batch) == ("DxO", "Default") else (key,)


def stray_tiff_count(root, app, batch):
    """Optional names-only audit. Do not open or report unexpected files."""
    allowed = {stem + ext for key in IDS for stem in stems_for(app, batch, key)
               for ext in (".tif", ".tiff")}
    folder = local(root / app / batch)
    return sum(p.suffix.lower() in (".tif", ".tiff") and p.name not in allowed
               for p in folder.iterdir())


def inspect(root, app, batch, key, standard):
    stems = stems_for(app, batch, key)
    folder = local(root / app / batch)
    paths = [local(folder / (stem + ext)) for stem in stems for ext in (".tif", ".tiff")]
    found = []
    for path in paths:
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        found.append(path)
    if len(found) != 1:
        raise Reject("duplicate" if found else "missing")
    return decode(complete(found[0]), standard)


def compare_field(reference, candidate, profile):
    if reference.shape != candidate.shape:
        return dict(field="different_size")
    if min(reference.shape[:2]) < 192:
        return dict(field="insufficient_for_local_grid")
    if profile not in ("exact", "matrix_trc"):
        return dict(field="profile_unconfirmed")
    try:
        summary = compare_registered(reference, candidate)
    except ValueError:
        return dict(field="ambiguous")
    h, w = reference.shape[:2]
    excluded = []
    for i in range(3):
        for j in range(3):
            box = np.s_[h*i//3:h*(i+1)//3, w*j//3:w*(j+1)//3]
            try:
                registration(reference[box], candidate[box])
            except ValueError:
                excluded.append(3*i + j)
    if excluded:
        return dict(field="local_veto", excluded=excluded)
    return dict(field="screened", **summary)


def scan(root, batch, standard, provider=None, consume=None):
    """provider(key, version) returns an independently verified upright sRGB16 array."""
    records = {}
    for key in IDS:
        for app in APPS:
            row = records.setdefault(key, {})[app] = dict(settings="unknown")
            try:
                pixels, info = inspect(root, app, batch, key, standard)
            except Reject as err:
                row["status"] = str(err)
                continue
            except FILE_ERRORS:
                row["status"] = "unreadable_or_codec"
                continue
            row.update(status="decoded", **info, levels=levels(pixels))
            if provider is not None:
                for pv in ("PV1", "PV2"):
                    try:
                        reference = provider(key, pv)
                    except FILE_ERRORS:
                        row[pv] = dict(field="internal_reference_rejected")
                        continue
                    row[pv] = (dict(field="unavailable") if reference is None
                               else compare_field(reference, pixels, info["icc"]))
            if consume is not None:
                consume(key, app, pixels, row)
            del pixels
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--batch", choices=BATCHES, default="Default")
    parser.add_argument("--pairs", type=Path, help="Separate approved ClearRoll TIFF root")
    args = parser.parse_args()
    if not os.getenv("ORCA_EXPERIMENT_ACTIVE") and os.name == "nt":
        parser.error("use the experiment gate")
    root, out = local(args.root), local(args.output)
    if not root.is_dir() or out.exists() or out.is_relative_to(root):
        parser.error("use an existing input and a new separate private output")
    icc = (Path(__file__).resolve().parents[3] / "resources/io/sRGB.icc").read_bytes()

    def provider(key, pv):
        path = local(args.pairs / args.batch / pv / (key + ".tif"))
        if not path.exists():
            return None
        pixels, info = decode(complete(path), icc)
        if info["icc"] != "exact":
            raise Reject("internal_icc")
        return pixels

    if args.pairs and out.is_relative_to(local(args.pairs)):
        parser.error("separate output required")
    records = scan(root, args.batch, icc, provider if args.pairs else None)
    from slots import checked_batch
    report = checked_batch(args.batch, records)
    with out.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, allow_nan=False, indent=2)


if __name__ == "__main__":
    main()
