"""Generate only the existing CPU reference and the two guarded shader calls."""

import hashlib
from pathlib import Path

PIN = "b87641710c7188303eda7c1da095e3ecdf84560cfb9d6054b4ca9aaf4e25cc9d"


def header(source):
    data = source.replace(b"\r\n", b"\n")
    if hashlib.sha256(data).hexdigest() != PIN:
        raise ValueError("recheck the native lens test")
    first = b'#include "pipeline/view.hpp"'
    end = b"double test_kernel_parity("
    if data.count(first) != 1 or data.count(end) != 1:
        raise ValueError("reference boundary")
    return data[data.index(first) : data.index(end)] + b"\n} // namespace\n"


if __name__ == "__main__":
    import sys

    if len(sys.argv) != 3:
        raise ValueError("expected engine root, fresh destination")
    contents = header((Path(sys.argv[1]) / "tests/gpu_vulkan_lens_correct.cpp").read_bytes())
    with (Path(sys.argv[2]) / "lens_kernels.hpp").open("xb") as dest:
        dest.write(contents)
