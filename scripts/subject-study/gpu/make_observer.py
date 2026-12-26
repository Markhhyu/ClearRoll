"""Create test-only copies of the two frozen synthetic GPU probes."""

import hashlib
import sys
from pathlib import Path

IDS = {"M": "d254cee213e373eaf7eb125abddbee2aa14fd4b7", "R": "37d9ed69dbb5db40824452d94c937ac62c4525eb"}
ANCHORS = (
    (b"namespace {\n", b'#include "recorder.hpp"\n\nnamespace {\n'),
    (
        b"    Delta measure(const char* name, const Image& a, const Image& b) {\n",
        b"    Delta measure(const char* name, const Image& a, const Image& b) {\n        observe(w, h, name, a, b);\n",
    ),
)


def instrument(source, arm):
    identity = hashlib.sha1(b"blob %d\0" % len(source) + source, usedforsecurity=False).hexdigest()
    if identity != IDS[arm]:
        raise ValueError("unexpected test source")
    result = source
    for old, new in ANCHORS:
        if result.count(old) != 1 or new in result:
            raise ValueError("unexpected anchor")
        result = result.replace(old, new)
    restored = result
    for old, new in reversed(ANCHORS):
        if restored.count(new) != 1:
            raise ValueError("non-unique edit")
        restored = restored.replace(new, old)
    if restored != source:
        raise ValueError("unexplained source change")
    return result


def write(directory, original, arm):
    code = instrument(original.read_bytes(), arm)
    directory.mkdir()
    for name, data in (
        ("record.cpp", code),
        ("recorder.hpp", Path(__file__).with_name("recorder.hpp").read_bytes()),
    ):
        with (directory / name).open("xb") as f:
            f.write(data)


if __name__ == "__main__":
    which, probe, new = sys.argv[1:]
    write(Path(new), Path(probe), which)
