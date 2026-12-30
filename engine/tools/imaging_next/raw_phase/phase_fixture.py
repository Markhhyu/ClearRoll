"""Tiny deterministic DNGs. The fixture has no reader, image path or LibRaw dependency."""

from dataclasses import dataclass
from itertools import product
from struct import pack

WIDTH, HEIGHT = 48, 40
WHITE = 32767
WB = (2, 1, 3, 1.5)
# A green in the red row and a green in the blue row have independent stimulus codes.
TILES = {"RGGB": (0, 1, 3, 2), "GRBG": (1, 0, 2, 3), "GBRG": (3, 2, 0, 1), "BGGR": (2, 3, 1, 0)}
MARGINS = ((0, 0), (2, 2), (1, 2), (2, 1), (1, 1))
LEVELS = ((512,), (512, 576, 704, 960))


@dataclass(frozen=True)
class Case:
    phase: str
    start: tuple[int, int]
    size: tuple[int, int]
    black: tuple[int, ...]

    @property
    def key(self):
        y, x = self.start
        w, h = self.size
        return f"{self.phase}-t{y}l{x}-{w}x{h}-b{len(self.black)}"

    @property
    def area(self):
        y, x = self.start
        w, h = self.size
        return y, x, y + h, x + w

    def sensor(self):
        top, left, bottom, right = self.area
        filters = TILES[self.phase]
        levels = self.black * (4 // len(self.black))
        result = []
        for y in range(HEIGHT):
            for x in range(WIDTH):
                pos = y * WIDTH + x
                if not (top <= y < bottom and left <= x < right):
                    result.append(50000 + pos)
                    continue
                slot = 2 * ((y - top) % 2) + (x - left) % 2
                code = 2048 + 4096 * filters[slot] + pos
                if y in (8, 9):
                    if x in (8, 9):
                        code = levels[slot]
                    elif x in (12, 13):
                        code = WHITE + int(x == 13)
                    elif x in (16, 17):
                        code = WHITE - int(y == 9 and x == 17)
                    elif x == 20 and y == 8:
                        code = WHITE
                result.append(code)
        return result


CASES = tuple(Case(*args) for args in product(TILES, MARGINS, ((40, 32), (39, 31)), LEVELS))


def dng(case):
    """One little-endian TIFF strip. CFA and spatial black start at the requested ActiveArea."""
    tags = {}

    def tag(number, kind, *values):
        fmt = {1: "B", 2: "B", 3: "H", 4: "I", 5: "II", 10: "ii"}[kind]
        tags[number] = kind, len(values) // len(fmt), pack("<" + fmt * (len(values) // len(fmt)), *values)

    tag(254, 4, 0)
    tag(256, 4, WIDTH)
    tag(257, 4, HEIGHT)
    tag(258, 3, 16)
    tag(259, 3, 1)
    tag(262, 3, 32803)
    tag(273, 4, 0)
    tag(274, 3, 1)
    tag(277, 3, 1)
    tag(278, 4, HEIGHT)
    tag(279, 4, WIDTH * HEIGHT * 2)
    tag(33421, 3, 2, 2)
    tag(33422, 1, *("RGB".index(c) for c in case.phase))
    tag(50706, 1, 1, 4, 0, 0)
    tag(50707, 1, 1, 1, 0, 0)
    tag(50708, 2, *b"ClearRoll SyntheticPhase\0")
    tag(50710, 1, 0, 1, 2)
    tag(50711, 3, 1)
    dim = 2 if len(case.black) == 4 else 1
    tag(50713, 3, dim, dim)
    tag(50714, 4, *case.black)
    tag(50717, 4, WHITE)
    tag(50719, 4, 0, 0)
    tag(50720, 4, *case.size)
    tag(50721, 10, *(v for i in range(9) for v in (int(i % 4 == 0), 1)))
    tag(50728, 5, 1, 1, 1, 1, 1, 1)
    tag(50778, 3, 21)
    tag(50829, 4, *case.area)
    # Sort the directory, word-align external values and write the final strip offset.
    start = 8 + 2 + len(tags) * 12 + 4
    offset = start + sum(len(v) + len(v) % 2 for _, _, v in tags.values() if len(v) > 4)
    tag(273, 4, offset)
    result = bytearray(pack("<2sHIH", b"II", 42, 8, len(tags)))
    data = bytearray()
    for number, (kind, count, value) in sorted(tags.items()):
        if len(value) > 4:
            pointer = start + len(data)
            data.extend(value + b"\0" * (len(value) % 2))
            value = pack("<I", pointer)
        result.extend(pack("<HHI4s", number, kind, count, value))
    return bytes(result) + bytes(4) + data + pack(f"<{WIDTH * HEIGHT}H", *case.sensor())
