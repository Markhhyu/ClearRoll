"""Emit a checked, test-only GPU proxy for filter_device.cpp."""

import hashlib
import re
from pathlib import Path

GPU_HEADER = "4a0d604fca0d25e69ea1a39e13063e9a52e8db88d8f5e115ba6db6ef53df2e49"


def forwarding(header):
    data = Path(header).read_bytes()
    if hashlib.sha256(data).hexdigest() != GPU_HEADER:
        raise ValueError("unexpected GPU interface")
    code = data.decode("utf-8").split("class Gpu {", 1)[1].split("inline BufferRef", 1)[0]
    code = code.replace("size_t = size_t(64) << 20", "size_t")
    api = re.findall(
        r"^\s*virtual\s+([\w :*]+?)\s+(\w+)\(([^)]*)\)\s*((?:const)?(?:\s*noexcept)?)\s*[={]",
        code,
        re.MULTILINE,
    )
    if len(api) != 43 or len({fn for _, fn, _, _ in api}) != 43:
        raise ValueError("GPU interface")
    methods = []
    for typ, fn, params, qual in api:
        if fn in {"dispatch", "upload_persistent_f32", "upload"}:
            continue
        args = []
        names = []
        for n, arg in enumerate(params.split(",")) if params else ():
            decl = arg.strip()
            if decl in {"size_t", "uint32_t", "uint64_t", "Buffer*"}:
                decl += f" v{n}"
            args.append(decl)
            names.append(decl.split()[-1])
        methods.append(
            f"    {typ} {fn}({', '.join(args)}) {qual.strip()} override {{ return out.{fn}({', '.join(names)}); }}"
        )
    return "\n".join(methods)


if __name__ == "__main__":
    import sys

    if len(sys.argv) != 3:
        raise ValueError("expected header and destination")
    with Path(sys.argv[2]).open("x", encoding="utf8", newline="\n") as output:
        output.write(forwarding(sys.argv[1]) + "\n")
