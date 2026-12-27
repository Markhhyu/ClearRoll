"""Bind the CMake target to the checked source set, including the full Sony overlay."""

from hashlib import sha256
from pathlib import Path
import sys

ENGINE = Path(__file__).resolve().parents[3]
PRODUCT = "fb9ea22cb8475019ee8f9a87898a8ead89dd9f3d04e1f0fb77650bf1fbbeeae1"
LIBRAW = "82d06bff23cd061c791d1f9333dab030b64eb410bc33fced367e7a06b8e5b380"


def source_id(root, files):
    digest = sha256()
    for name in sorted(files):
        data = (root / name).read_bytes().replace(b"\r\n", b"\n")
        digest.update(name.encode() + b"\0" + sha256(data).digest())
    return digest.hexdigest()


def check_product():
    files = ["cmake/LibRaw.cmake"]
    files.extend(
        "src/io/raw_" + name
        for name in ("camera.hpp", "decoder.cpp", "decoder.hpp", "headroom.cpp", "headroom.hpp")
    )
    if source_id(ENGINE, files) != PRODUCT:
        raise ValueError("review the decoder and build rules against 9fb59147")


def check_libraw(root):
    files = [
        path.relative_to(root).as_posix()
        for directory in ("src", "internal", "libraw")
        for path in (root / directory).rglob("*")
        if path.is_file() and path.suffix.lower() in (".cpp", ".h")
    ]
    if source_id(root, files) != LIBRAW:
        raise ValueError("expected the setup-verified LibRaw 0.22.3 sources with the complete overlay")


if __name__ == "__main__":
    check_product()
    check_libraw(Path(sys.argv[1]))
    print(f"raw-phase sources {PRODUCT} {LIBRAW}")
