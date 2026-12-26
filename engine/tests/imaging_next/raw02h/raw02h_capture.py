"""Instrument only a disposable RAW-02H source export, preserving the product tree."""
from pathlib import Path
import argparse
import importlib.util

HERE = Path(__file__).resolve().parent
SRC = Path("engine/src")
GPU = SRC / "gpu/vulkan_gpu.cpp"
CORE = SRC / "core/minilab.cpp"
PIPE = SRC / "pipeline/pipeline.cpp"
ENGINE = SRC / "pipeline/engine.cpp"
SHADER = SRC / "shaders/vulkan/spk_minilab.comp"
CMAKE = Path("engine/CMakeLists.txt")
SIDE = SRC / "shaders/vulkan/spk_minilab_trace.comp"
HEADER = SRC / "pipeline/trace_default.hpp"


def sibling(name, relative):
    spec = importlib.util.spec_from_file_location(name, HERE.parent / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def replace(text, anchor, new):
    if text.count(anchor) != 1:
        raise ValueError(f"missing or repeated RAW02H anchor {anchor!r}")
    return text.replace(anchor, new)


def shader(text):
    # Dedicated observation kernel, no changes to production SPIR-V.
    return replace(text, "#ifdef SPK_LUT_LINEAR", """
    {
        vec3 sums = vec3(a0, a1, a2);
        vec3 logs = vec3(v0, v1, v2);
        vec3 q = vec3(q0, q1, q2);
        for (uint c = 0; c < 3u; ++c) {
            float raw = (positive[c] - lo_data.value[c]) * inv_span_data.value[c];
            uint at = i*3u + c;
            output_data.value[3u*n + at] = sums[c];
            output_data.value[6u*n + at] = logs[c];
            output_data.value[9u*n + at] = positive[c];
            output_data.value[12u*n + at] = raw;
            output_data.value[15u*n + at] = q[c];
        }
        // Fetch each voxel via binding 9 from the same bound table as the primary dispatch.
        if (i < S*S*S) {
#ifdef SPK_LUT_IMAGE
            vec4 voxel = texelFetch(lut_image, ivec3(i%S, (i/S)%S, i/(S*S)), 0);
            for (uint c = 0; c < 4u; ++c)
                output_data.value[18u*n + 4u*i+c] = voxel[c];
#else
            for (uint c = 0; c < 3u; ++c)
                output_data.value[18u*n + 3u*i+c] = lut_data.value[3u*i+c];
#endif
        }
    }
#ifdef SPK_LUT_LINEAR""")


READ = """
    auto save = [&](const char* name, const gpu::BufferRef& b, size_t count, size_t offset=0) {
        std::vector<float> values(count);
        return gpu_->read(b.get(), offset, values.data(), count*sizeof(float), error) &&
               raw02e::record(name, values.data(), count, error);
    };
"""


def pipeline(text):
    # Pair the actual CPU inputs with the persistent buffers read at dispatch.
    for key, field in (("chd", "di_.chd"), ("base_di", "zero"), ("ixs", "di_.ixs"),
                       ("x", "di_.curve.x"), ("inv", "di_.curve.inv"), ("y", "di_.curve.y"),
                       ("scan_chd", "sc.channel_density"), ("scan_base", "sc.base_density"),
                       ("scan_ixs", "sc.illum_x_sens")):
        lhs = f"baked_.{key} = " if key.startswith("scan_") else ""
        anchor = f"{lhs}gpu_->upload_persistent_f32({field}.data(), {field}.size(), error);"
        text = replace(text, anchor, anchor + f"""
        if (minilab_active_ && !raw02e::record("host_{key}", {field}.data(), {field}.size(), error))
            return false;""")
    text = replace(text, '    Timer t(this, "printing.minilab");',
                   '    Timer t(this, "printing.minilab");' + READ + """
    const bool trace_h = raw02e::full(in) && !raw02e::target("h_meta").empty();
    const size_t voxels = size_t(minilab_side_)*minilab_side_*minilab_side_;
    const size_t payload = voxels * (gpu_->is_sampled_lut(minilab_table_.get()) ? 4u : 3u);
    if (trace_h && (in.w != 768 || in.h != 512 || in.pixels() < voxels)) {
        error = "RAW02H: expected synthetic fixture geometry";
        return false;
    }""")
    text = replace(text, "    return gpu_->dispatch(kernel,\n                          {gpu::Arg::buf(in.buf), gpu::Arg::buf(baked_.di_chd),", """
    if (trace_h) {
        if (!save("chd", baked_.di_chd, nl*3) || !save("base_di", baked_.di_zero_base, nl) ||
            !save("ixs", baked_.di_ixs, nl*3) || !save("x", baked_.di_curve_x, di_.curve.x.size()) ||
            !save("inv", baked_.di_curve_inv, di_.curve.inv.size()) ||
            !save("y", baked_.di_curve_y, di_.curve.y.size()) ||
            !raw02e::record("h_meta", meta, 4, error) || !raw02e::record("ep", ep, 6, error) ||
            !raw02e::record("lo", minilab_lo_, 3, error) ||
            !raw02e::record("inv_span", minilab_inv_, 3, error) ||
            !raw02e::grid(gpu_, in, "minilab_input", error)) return false;
    }
    std::vector<gpu::Arg> args =
                          {gpu::Arg::buf(in.buf), gpu::Arg::buf(baked_.di_chd),""")
    prefix = "gpu::Arg::inline_bytes(minilab_inv_, 3), gpu::Arg::buf(out.buf)}"
    text = replace(text, prefix + ",\n                          in.pixels(), error);", prefix + """;
    if (!gpu_->dispatch(kernel, args, in.pixels(), error)) return false;
    if (!trace_h) return true;
    if (!raw02e::grid(gpu_, out, "minilab_output", error)) return false;
    auto diagnostic = gpu_->alloc(in.bytes()*6 + payload*sizeof(float), error);
    if (!diagnostic) return false;
    args[12] = gpu::Arg::buf(diagnostic);
    const char* trace = gpu_->is_sampled_lut(minilab_table_.get()) ?
                        "spk_minilab_trace_image" : "spk_minilab_trace";
    if (!gpu_->dispatch(trace, args, in.pixels(), error)) return false;
    return save("trace_paper", diagnostic, in.elements()) &&
           save("registers", diagnostic, 5*in.elements(), in.bytes()) &&
           save("device", diagnostic, payload, 6*in.bytes());""")
    return replace(text, '    return gpu_->dispatch("spk_spectral_epilogue",', READ + """
    if (raw02e::full(cmy) && chd.get() == baked_.scan_chd.get() &&
        !raw02e::target("scan_meta").empty()) {
        if (!save("scan_chd", chd, n_lambda*3) || !save("scan_base", base, n_lambda) ||
            !save("scan_ixs", ixs, n_lambda*3) || !save("scan_ep", ep_buf, 6) ||
            !raw02e::record("scan_meta", meta, 3, error)) return false;
    }
    return gpu_->dispatch("spk_spectral_epilogue",""")


INCLUDE = '#include "../pipeline/trace_default.hpp"\n'


def loader(text):
    return INCLUDE + replace(text, "    float hi[3];", """
    const auto identity = film + "\\n" + paper + "\\n" + space + "\\n" + name + "\\n" + dtype;
    if (!raw02e::record("identity", identity.data(), identity.size(), error) ||
        !raw02e::record("loaded", bytes.data(), bytes.size(), error)) return false;
    float hi[3];""")


def cmake(text):
    text = replace(text, "            spk_minilab_image_linear\n",
                   "            spk_minilab_image_linear\n"
                   "            spk_minilab_trace spk_minilab_trace_image spk_minilab_trace_image_linear\n")
    anchor = "        include(cmake/VulkanPushBindings.cmake)"
    return replace(text, anchor, anchor + "\n        set(SPK_PUSH_spk_minilab_trace ${SPK_PUSH_spk_minilab})")


def vulkan(text):
    anchor = '    {"spk_minilab_image_linear", 13, kWorkgroup, 9},'
    text = replace(text, anchor, anchor + """
    {"spk_minilab_trace", 13, kWorkgroup},
    {"spk_minilab_trace_image", 13, kWorkgroup, 9},
    {"spk_minilab_trace_image_linear", 13, kWorkgroup, 9},""")
    text = replace(text, 'spec = find_kernel("spk_minilab_image_linear");',
                   'spec = find_kernel(std::strcmp(kernel, "spk_minilab_trace_image") == 0 ? '
                   '"spk_minilab_trace_image_linear" : "spk_minilab_image_linear");')
    text = replace(text, '        if (!supports_lut(side, true))', """
        if (!raw02e::record("upload", data, count, error)) return {};
        if (!supports_lut(side, true))""")
    anchor = "            rgba[4 * i + 3] = 0.0f;\n        }"
    text = replace(text, anchor, anchor + """
        if (volume && !raw02e::record("rgba", rgba, 4*texels, error))
            return fail(VK_SUCCESS, "");""")
    anchor = "        shader_create.pCode = code.data();"
    text = replace(text, anchor, anchor + """
        if (std::string(variant).find("spk_minilab") == 0 ||
            std::string(variant).find("spk_spectral_epilogue") == 0) {
            const std::string file = std::string(variant) + ".spv";
            if (!raw02e::record(file.c_str(), code.data(), code.size(), error)) return std::nullopt;
        }""")
    anchor = "        ComputePipeline* pipeline = get_pipeline(*spec, push, error);"
    return INCLUDE + replace(text, anchor, anchor + """
        if (pipeline && std::string(kernel).find("spk_minilab") == 0 &&
            static_cast<const uint32_t*>(args[5].bytes)[0] == 768*512) {
            const std::string name = variant;
            if (!raw02e::record("arg_ep", static_cast<const float*>(args[4].bytes), 6, error) ||
                !raw02e::record("arg_lo", static_cast<const float*>(args[10].bytes), 3, error) ||
                !raw02e::record("arg_inv", static_cast<const float*>(args[11].bytes), 3, error))
                return false;
            if (!raw02e::record(name.find("_trace") == std::string::npos ? "variant" : "trace_variant",
                                name.data(), name.size(), error)) return false;
        }
        if (pipeline && !std::strcmp(kernel, "spk_spectral_epilogue") &&
            static_cast<const uint32_t*>(args[5].bytes)[0] == 768*512 &&
            static_cast<const uint32_t*>(args[5].bytes)[2] == 1 &&
            raw02e::target("scan_meta").empty()) {
            const std::string name = variant;
            if (!raw02e::record("scan_variant", name.data(), name.size(), error)) return false;
        }""")


def instrument(root):
    root = Path(root).absolute()
    safety = sibling("h_safety", "raw03c/raw03c_instrument.py")
    safety._reject_reparse_ancestors(root)
    safety._reject_git_worktree(root)
    files = (ENGINE, GPU, PIPE, CORE, SHADER, CMAKE)
    for name in (*files, HEADER, SIDE):
        path = root / name
        safety._reject_reparse_ancestors(path)
        if name in (HEADER, SIDE):
            if path.exists() or path.is_symlink():
                raise ValueError("already instrumented")
        elif not path.is_file() or path.stat().st_nlink != 1 or path.is_symlink():
            raise ValueError("unsafe source")
    e = sibling("h_grid", "raw02e/trace_default.py")
    g = sibling("h_effective", "raw02g/effective.py")
    heap = sibling("h_heap", "raw01d_probe/heap_probe.py")
    data = {n: (root / n).read_text(encoding="utf8") for n in files}
    gpu, engine = heap.ledger(heap.bounded(data[GPU]), data[ENGINE])
    updates = {
        GPU: vulkan(gpu), CORE: loader(data[CORE]), ENGINE: e.modify(ENGINE.name, engine),
        PIPE: pipeline(g.modify(e.modify(PIPE.name, data[PIPE]))), SIDE: shader(data[SHADER]),
        CMAKE: cmake(data[CMAKE]),
    }
    (root / HEADER).write_bytes((HERE.parent / "raw02e/trace.hpp").read_bytes())
    for name, value in updates.items():
        (root / name).write_text(value, encoding="utf8", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    instrument(parser.parse_args().export)
