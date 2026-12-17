"""Make a 3:2 synthetic source with asymmetric gradients and row markers."""
from pathlib import Path
import struct
import sys
import zlib


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def generate(folder):
    folder.mkdir(parents=True, exist_ok=False)
    width, height = 4320, 2880
    xx = bytes((i * 251 // width for i in range(width)))
    yy = bytes((i % 253 for i in range(width)))
    stream = zlib.compressobj(2)
    with (folder / "frame.png").open("xb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)))
        row = bytearray(1 + width * 3)
        row[1::3] = xx
        for y in range(height):
            row[2::3] = bytes([y * 255 // height]) * width
            k = y % width
            row[3::3] = yy[k:] + yy[:k]
            buf = stream.compress(row)
            if buf:
                f.write(chunk(b"IDAT", buf))
        f.write(chunk(b"IDAT", stream.flush()))
        f.write(chunk(b"IEND", b""))


if __name__ == "__main__":
    generate(Path(sys.argv[1]))
