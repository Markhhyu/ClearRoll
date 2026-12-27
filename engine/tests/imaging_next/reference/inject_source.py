"""Build a forwarding observation layer against the sealed legacy GPU ABI."""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "controls" / "spectral_base"))
import spectral_source as src

GPU_HEADER = "4a0d604fca0d25e69ea1a39e13063e9a52e8db88d8f5e115ba6db6ef53df2e49"
PIPELINE = "cbd96c5d488c086e2ccbebf89cd6d4d2b5c260c217436dd61d5298fe9a200f00"
VULKAN = "9da57377f61d987f6effee4c39ee1e5fccd746485aa1b99d005640ea790ffecd"
HERE = Path(__file__).resolve().parent


def forwarding(header):
    # The reviewed ABI is pinned, including virtual methods with default implementations.
    code = (
        src.pinned(header, GPU_HEADER)
        .decode("utf-8")
        .split("class Gpu {", 1)[1]
        .split("inline BufferRef", 1)[0]
    )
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
        if fn in {"dispatch", "upload_persistent_f32", "upload_lut_2d", "upload"}:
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


def derive(engine, here=HERE):
    engine = Path(engine)
    src.pinned(engine / "src/pipeline/pipeline.cpp", PIPELINE)
    src.pinned(engine / "src/gpu/vulkan_gpu.cpp", VULKAN)
    original = src.witness(engine / "tests/imaging_next/baseline/stages.cpp").decode("utf-8")
    body = (here / "inject.hpp").read_text("utf-8")
    body = replace(body, "// FWD", forwarding(engine / "src/gpu/gpu.hpp"))
    code = src.after(
        original, "#include <vector>", "\n#include <map>\n#include <array>\n#include <cstdint>"
    )
    code = replace(code, "}  // namespace\n\nint main", body + "\n}  // namespace\n\nint main")
    code = replace(
        code,
        "std::unique_ptr<Gpu> gpu(Gpu::create_vulkan",
        "std::unique_ptr<Gpu> native(Gpu::create_vulkan",
    )
    code = replace(
        code,
        "require(bool(gpu), error);",
        "require(bool(native), error);\n    Observer impl(*native);\n    Observer* gpu = &impl;",
    )
    code = src.after(code, "std::string error;", "\nunsigned period = 0;")
    code = src.after(
        code, "    require(pipe.run_film(source, negative, nullptr, error), error);", "\n    period = 1;"
    )
    code = src.after(code, "    capture(*gpu, pipe);", "\n    period = 2;\n    inject(*gpu, pipe);")
    code = replace(code, "Pipeline pipe(gpu.get(),", "Pipeline pipe(gpu,")
    return code.encode("utf-8")


def replace(code, needle, value):
    if code.count(needle) != 1:
        raise ValueError("injection structure")
    return code.replace(needle, value)
