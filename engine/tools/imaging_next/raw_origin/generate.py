"""Generate only in a build directory. Keep the frozen decoder and observation code read-only."""

from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[2]
BASELINE = ENGINE / "tests/imaging_next/raw_phase/observations.jsonl"
OBSERVER = HERE.parent / "raw_phase/probe.cpp"
SHA_HEADER = ENGINE.parent / "scripts/raw-study/rawspeed/src/sha256.hpp"
DECODER = ENGINE / "src/io/raw_decoder.cpp"


def pinned(path, expected):
    data = path.read_bytes().replace(b"\r\n", b"\n")
    if sha256(data).hexdigest() != expected:
        raise ValueError(f"unexpected frozen input {path.name}")
    return data.decode("utf-8")


def baseline():
    text = pinned(BASELINE, "8cd2b44ae64c992d7cd9820c84e13fa18c30957493adf628cfdd784488653391")
    return [json.loads(line) for line in text.splitlines()]


def transform():
    original = pinned(DECODER, "92484e496088e3cdc95ce907d8234ad4d47622d653f2a267b3a151d7f2c3b40e")
    index = original.index("bool unpack_bayer_raw(")
    body = original[index:]
    edits = (
        ("std::make_unique<detail::CameraLibRaw>()", "std::make_unique<::raw_origin::Camera>()"),
        (
            "const std::uint32_t pat_c = color.cblack[5];",
            "const std::uint32_t pat_c = color.cblack[5];\n        const auto origin = raw->origin();",
        ),
        ("(size_t(dy) % pat_r)", "((size_t(dy) + origin[0]) % pat_r)"),
        ("(size_t(dx) % pat_c)", "((size_t(dx) + origin[1]) % pat_c)"),
    )
    for before, after in edits:
        if body.count(before) != 1:
            raise ValueError(f"ambiguous production anchor {before}")
        body = body.replace(before, after)
    return original[:index] + body


def observer():
    # Keep the original parent binding and exact production readback. Discard the
    # library-only arm and old CLI so no top/left value can enter the new worker.
    text = pinned(OBSERVER, "d4ed270085090bfb71e3fd07ed773c4603ae87f50d3328f9e35a0c992cf70d83")
    common = text[text.index("#include") : text.index("void state(")]
    return common.replace('"raw_decoder.cpp"', '"decoder.inc"') + text[
        text.index("void observe_production()") : text.index("int main(")
    ]


def generate(folder):
    folder = folder.resolve(strict=True)
    if folder.is_relative_to(ENGINE.parent):
        raise ValueError("use an external build folder")
    pinned(SHA_HEADER, "bd098b43ddbcc0b8dc0d16ce7bc9335572cb0b2f202e678e7f759db8a4fc4735")
    inputs = sorted({record["input_sha256"] for record in baseline()})
    if len(inputs) != 80:
        raise ValueError("incomplete input set")
    files = {
        "decoder.inc": transform(),
        "observer.inc": observer(),
        "allow.inc": ",\n".join(map(json.dumps, inputs)),
    }
    for name, content in files.items():
        path = folder / name
        data = content.encode("utf-8")
        if path.exists():
            if path.is_symlink() or not path.is_file() or path.read_bytes() != data:
                raise ValueError(f"unexpected previous output {name}")
        else:
            with path.open("xb") as target:
                target.write(data)
        print(name, sha256(data).hexdigest())


if __name__ == "__main__":
    generate(Path(sys.argv[1]))
