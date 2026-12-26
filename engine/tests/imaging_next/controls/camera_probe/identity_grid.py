"""Generate or independently read the eight synthetic C/B1 DNG identity cases."""

import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE.parents[1] / "raw03a")]
from raw03a_instrument import _reject_git_worktree, _reject_reparse_ancestors
from wp3i_fixtures import Tag, make_tiff


CASES = tuple(f"{i:03b}" for i in range(8))
ENDPOINTS = {
    "000": "0a204d5626279882c919b6e56289cd462be65f67459a3c20495225b3d0781280",
    "111": "2342cb6779445b2972b8a04bd57fcf44a1857646f75656e38904efb20d811825",
}


def _write_case(bits, strip):
    """Build the same fixed non-identity tags as the original 07, from constants."""
    def short(key, *values):
        return Tag(key, 3, len(values), struct.pack("<" + "H"*len(values), *values))

    def long(key, *values):
        return Tag(key, 4, len(values), struct.pack("<" + "I"*len(values), *values))

    offset = long(273, 0)
    matrix = b"".join(struct.pack("<ii", v, 10000) for v in
                      (10000, 0, 0, 0, 10000, 0, 0, 0, 10000))
    tags = [
        long(254, 0), long(256, 128), long(257, 96), short(258, 16), short(259, 1),
        short(262, 32803), offset, short(274, 1), short(277, 1), long(278, 96),
        long(279, len(strip)), short(33421, 2, 2), Tag(33422, 1, 4, bytes((0, 1, 1, 2))),
        Tag(50706, 1, 4, bytes((1, 4, 0, 0))), Tag(50707, 1, 4, bytes((1, 1, 0, 0))),
        short(50711, 1), long(50714, 0), long(50717, 65535), long(50719, 0, 0),
        long(50720, 128, 96), Tag(50721, 10, 9, matrix),
        Tag(50728, 5, 3, struct.pack("<II", 1, 1)*3), short(50778, 21),
    ]
    for flag, key, value in zip(bits, (271, 272, 50708), (b"SONY", b"ILCE-7M4", b"ILCE-7M4"),
                                strict=True):
        field = (value if flag == "1" else b"") + b"\0"
        tags.append(Tag(key, 2, len(field), field))
    offset.data = struct.pack("<I", len(make_tiff(tags)))
    return make_tiff(tags) + strip


def _read_case(bits, raw):
    """Parse contiguous classic TIFF storage without calling the generator or a codec."""
    def check(ok, message):
        if not ok:
            raise ValueError(f"{bits}: {message}")

    check(25014 <= len(raw) <= 25040 and raw[:10] == b"II*\0\x08\0\0\0\x1a\0",
          "unexpected length, byte order or IFD")
    cursor = 10 + 26*12 + 4
    check(raw[cursor-4:cursor] == bytes(4), "unexpected next IFD")
    tags = {}
    widths = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 10: 8}
    previous = 0
    for pos in range(10, cursor-4, 12):
        key, kind, count, offset = struct.unpack_from("<HHII", raw, pos)
        check(key > previous and kind in widths and count > 0, "invalid or duplicate entry")
        previous = key
        size = widths[kind]*count
        if size <= 4:
            data = raw[pos+8:pos+8+size]
            check(raw[pos+8+size:pos+12] == bytes(4-size), "nonzero inline padding")
        else:
            check(offset == cursor and offset+size <= len(raw), "invalid data offset")
            data = raw[offset:offset+size]
            cursor += size
            if size % 2:
                check(raw[cursor:cursor+1] == b"\0", "nonzero word padding")
                cursor += 1
        tags[key] = kind, count, data
    check(tags.pop(273, None) == (4, 1, struct.pack("<I", cursor))
          and len(raw)-cursor == 128*96*2, "invalid strip")
    names = []
    for key, mask, expected in ((271, 4, "SONY"), (272, 2, "ILCE-7M4"), (50708, 1, "ILCE-7M4")):
        expected = expected if int(bits, 2) & mask else ""
        item = tags.pop(key, None)
        check(item == (2, len(expected)+1, expected.encode("ascii") + b"\0"), f"wrong tag {key}")
        names.append(item[2][:-1].decode("ascii"))
    digest = hashlib.sha256(raw).hexdigest()
    if bits in ENDPOINTS:
        check(digest == ENDPOINTS[bits], "original endpoint differs")
    row = dict(bits=bits, file=bits+".dng", make=names[0], model=names[1],
               unique_camera_model=names[2], bytes=len(raw), strip_offset=cursor, sha256=digest)
    return row, tags, raw[cursor:]


def assess(blobs):
    if set(blobs) != set(CASES):
        raise ValueError("expected exactly eight cases")
    rows = []
    for bits in CASES:
        row, tags, strip = _read_case(bits, blobs[bits])
        if bits == "000":
            original_tags, original_strip = tags, strip
        elif tags != original_tags or strip != original_strip:
            raise ValueError(f"{bits}: non-identity tag or CFA changed")
        rows.append(row)
    return dict(bit_order=[271, 272, 50708], cfa_sha256=hashlib.sha256(original_strip).hexdigest(),
                synthetic=True, decoded=False, rows=rows)


def verify(folder):
    folder = Path(folder)
    _reject_reparse_ancestors(folder)
    if {p.name for p in folder.iterdir()} != {bits+".dng" for bits in CASES}:
        raise ValueError("unexpected grid inventory")
    blobs = {}
    for bits in CASES:
        path = folder / (bits+".dng")
        _reject_reparse_ancestors(path)
        if not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_size > 25040:
            raise ValueError(f"{bits}: invalid fixture file")
        blobs[bits] = path.read_bytes()
    return assess(blobs)


def generate(folder):
    folder = Path(folder)
    _reject_reparse_ancestors(folder)
    _reject_git_worktree(folder)
    folder.mkdir(parents=True)
    strip = b"".join(struct.pack("<H", 1600 + 171*x + 83*y + (4800, 800, 800, 2400)[2*(y%2)+x%2])
                     for y in range(96) for x in range(128))
    for bits in CASES:
        with (folder / (bits+".dng")).open("xb") as f:
            f.write(_write_case(bits, strip))
    return verify(folder)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("generate", "verify"))
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    result = generate(args.folder) if args.action == "generate" else verify(args.folder)
    print(json.dumps(result, sort_keys=True))
