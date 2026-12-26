"""RAW-04 B fixtures. Only the four registered synthetic inputs are accepted."""
from __future__ import annotations

import contextlib
import functools
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE.parents[1] / "raw03a")]
try:
    import wp3i_fixtures as wp
    from raw03a_instrument import _reject_git_worktree, _reject_reparse_ancestors
finally:
    del sys.path[:2]

W, H = 128, 96
MODEL, WRONG = "Synthetic WP3I", "Synthetic OTHER"
NAME, SIGNATURE = "RAW04", "com.synthetic.raw04"
TABLE = struct.pack("<12f", *([0., 1., .5] * 4))
FROZEN = {
    "source.dng": "d719e649f808afc06e45bb4a98b98053985a24f37f94f1989cfcc8b22efe70b4",
    "active.dcp": "25d0dfd26396e297f3befae4b0d78d4e6c5d9893a366b343c286f48b58e54fb1",
    "identity.dcp": "f26d78f3731877c836a0651ba5111c440a37a96092af284605bd0935e762661a",
    "wrong.dcp": "e848b479517a3f00e7d30c7e6901d92c769b4a7e901a2fa93dfa336b7889b19c",
}


def require(test, reason):
    if not test:
        raise ValueError(reason)


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def canonical(data):
    return json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def parse(blob):
    def unique(pairs):
        out = dict(pairs)
        require(len(out) == len(pairs), "duplicate JSON key")
        return out
    result = json.loads(blob.decode("utf-8"), object_pairs_hook=unique)
    canonical(result)  # Reject non-finite values, including overflowing decimal inputs.
    require(isinstance(result, dict), "JSON object required")
    return result


def local(path):
    require(".." not in path.parts and not path.anchor.startswith(("\\\\", "//")), "local path")
    path = Path(os.path.abspath(path))
    _reject_reparse_ancestors(path)
    _reject_git_worktree(path)
    return path


def fresh(path):
    path = local(path)
    path.mkdir(parents=True, exist_ok=False)
    return path


def read(path, size=None):
    _reject_reparse_ancestors(path)
    info = path.stat()
    require(path.is_file() and info.st_nlink == 1, "regular file: " + path.name)
    require(info.st_size == size if size is not None else info.st_size < 8 << 20,
            "size: " + path.name)
    data = path.read_bytes()
    require(len(data) == info.st_size, "unstable read")
    return data


def cfa():
    # RGGB at (0,0). Top ramp, middle colour patches, bottom diagonal edges.
    colours = ((42000, 17000, 8000), (8000, 36000, 16000),
               (12000, 16000, 46000), (24000, 24000, 24000))
    out = bytearray()
    for y in range(H):
        for x in range(W):
            if y < 32:
                value = 1024 + (x // 2) * 832
            else:
                block = x // 32 if y < 64 else ((x + y) // 7) % 4
                value = colours[block][(x & 1) + (y & 1)]
            out += struct.pack("<H", value)
    return bytes(out)


class Sink(io.BytesIO):
    def open(self, mode):
        require(mode == "wb", "DNG writer mode")
        return contextlib.nullcontext(self)


def profile(model, scale):
    tags = wp.profile_tags({"name": NAME, "signature": SIGNATURE,
                            "look_dims": [2, 2, 1], "look_encoding": 0,
                            "look": [0., 1., scale] * 4})
    body = model.encode("ascii") + b"\0"
    return wp.make_tiff([*tags, wp.Tag(50708, wp.ASCII, len(body), body)])


def ifd(blob):
    """Independent IFD0 reader, intentionally limited to the frozen TIFF subset."""
    require(blob[:8] == b"II*\0\x08\0\0\0", "TIFF header")
    count, = struct.unpack_from("<H", blob, 8)
    end = 10 + 12 * count
    require(blob[end:end + 4] == bytes(4), "extra IFD")
    tags = {}
    for cell in range(10, end, 12):
        tag, kind, n, pointer = struct.unpack_from("<HHII", blob, cell)
        require(tag not in tags and n > 0, "duplicate or empty TIFF field")
        size = n * {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 10: 8, 11: 4}[kind]
        start = cell + 8 if size <= 4 else pointer
        require((size <= 4 or start >= end + 4) and start + size <= len(blob), "TIFF bounds")
        tags[tag] = (kind, blob[start:start + size])
    return tags


@functools.lru_cache(maxsize=1)
def material():
    sink = Sink()
    wp.write_dng(sink, width=W, height=H, rggb16=cfa(), cal1=wp.IDENTITY_CAL,
                 as_shot_neutral=[(1, 1)] * 3)
    dng = sink.getvalue()
    tags = ifd(dng)
    require([tags[i] for i in (271, 272, 50708)] ==
            [(2, b"Synthetic\0"), (2, b"WP3I Fixture\0"), (2, b"Synthetic WP3I\0")],
            "DNG labels")
    require(tags[33422] == (1, bytes([0, 1, 1, 2])) and
            dng[struct.unpack("<I", tags[273][1])[0]:] == cfa(), "DNG CFA")
    require(not set(tags).intersection({50722, 50779, 50937, 50981, 51008, 51009, 51022}),
            "unexpected sidecars")
    files = {"source.dng": dng}
    for name, model, scale in (("active", MODEL, .5), ("identity", MODEL, 1.),
                               ("wrong", WRONG, .5)):
        raw = profile(model, scale)
        require(ifd(raw) == {
            50708: (2, model.encode() + b"\0"), 50932: (2, SIGNATURE.encode() + b"\0"),
            50936: (2, NAME.encode() + b"\0"), 50981: (4, struct.pack("<III", 2, 2, 1)),
            50982: (11, struct.pack("<fff", 0., 1., scale) * 4), 51108: (4, bytes(4)),
        }, name + " profile fields")
        files[name + ".dcp"] = raw
    require({name: digest(blob) for name, blob in files.items()} == FROZEN,
            "fixture generator drift")
    return files


def inputs_at(directory):
    directory = local(directory)
    files = material()
    require({p.name for p in directory.iterdir()} == set(files), "input inventory")
    for name, blob in files.items():
        require(read(directory / name, len(blob)) == blob, "input drift: " + name)
    return {name: digest(blob) for name, blob in files.items()}


def fixture(directory):
    files = material()
    directory = fresh(directory)
    for name, blob in files.items():
        with (directory / name).open("xb") as out:
            out.write(blob)
    return inputs_at(directory)
