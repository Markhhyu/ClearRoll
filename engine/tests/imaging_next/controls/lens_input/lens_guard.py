"""For the GPU copy only, instrument the pinned reference after its existing flush."""

from pathlib import Path

if __package__:
    from . import lens_reference
else:
    import lens_reference

GUARD = b"""
bool intact(const std::array<float,64>& block, float expected) {
    return std::all_of(block.begin(),block.end(),[=](float v){ return v == expected; });
}

void guard_test() {
    std::array<float,64> values;
    values.fill(-777.5f);
    check(intact(values,-777.5f),"reject clean");
    for (float& x:values) {
        x=0.f;
        check(!intact(values,-777.5f),"accepted corruption");
        x=-777.5f;
    }
}

"""

TAIL = b"""
        if (need_vig) {
            static_assert(kGuardFloats == 64);
            std::array<float,64> tail{};
            check(gpu->read(cur.get(),in_rgb.size()*sizeof(float),tail.data(),sizeof(tail),e),e);
            check(intact(tail,kSentinel),"intermediate vignette guard");
        }
"""


def once(data, source, target):
    if data.count(source) != 1:
        raise ValueError("guard anchor")
    return data.replace(source, target)


def header(raw):
    base = lens_reference.header(raw)
    start = b"void run_gpu_passes("
    prefix, rest = base.split(start)
    original = rest
    rest = once(rest, b"    std::string e;", b"    int calls=0;\n    std::string e;")
    for marker in (
        b"        cur = std::move(out1);",
        b"        check(gpu->flush(e), e);\n\n        std::vector<float> buf2",
    ):
        rest = once(rest, marker, b"        ++calls;\n" + marker)
    marker = b"        std::vector<float> buf2(init2.size());"
    rest = once(rest, marker, TAIL + marker)
    marker = b"        out_clip = in_clip;\n    }\n}"
    rest = once(rest, marker, marker[:-1] + b"    return calls;\n}")
    if [l for l in rest.splitlines() if b"dispatch(" in l] != [
        l for l in original.splitlines() if b"dispatch(" in l
    ]:
        raise ValueError("dispatch drift")
    return prefix + GUARD + b"int run_gpu_passes(" + rest


def caller(source):
    result = once(source, b"        run_gpu_passes(", b"        calls=run_gpu_passes(")
    witness = b"int(p.vig_model||p.tca_model)+int(p.dist_model||p.tca_model||p.inv_scale!=1.f)"
    result = once(
        result, b"calls=" + witness + b";", b"check_status(calls==" + witness + b',"dispatch count");'
    )
    result = once(result, b"    negatives();", b"    guard_test();\n    negatives();")
    return once(
        result,
        b'    if(mode=="catalog")',
        b'    if(mode=="guard"){guard_test();return 0;}\n    if(mode=="catalog")',
    )


def sources(engine):
    raw = (engine / "tests/gpu_vulkan_lens_correct.cpp").read_bytes()
    cpu = Path(__file__).with_name("lens_native.cpp").read_bytes().replace(b"\r\n", b"\n")
    return {"lens_kernels.hpp": header(raw), "lens_native.cpp": caller(cpu)}


if __name__ == "__main__":
    import sys

    if len(sys.argv) != 3:
        raise ValueError("expected engine root and empty folder")
    for name, data in sources(Path(sys.argv[1])).items():
        with (Path(sys.argv[2]) / name).open("xb") as file:
            file.write(data)
