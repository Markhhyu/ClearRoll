"""Generate a probe only in a disposable export of product 1340567b.

One PV1 endpoint per process, two consecutive calls. R05_RECEIPT and
R05_REFERENCE are private local paths, R05_TAG is the collector's process ID.
Omit R05_ARM for observation / withdrawal, otherwise set on or off. Only the
first observed preview process sets R05_SEED=1. No request or output bytes are
copied to the repository. Discard the isolated source copy on any I/O failure.
"""

import argparse
import hashlib
import os
from pathlib import Path
import stat


# The release of interest is not the research branch's engine. Compare Git
# blob IDs after undoing a uniform Windows checkout conversion, nothing else.
PRODUCT = "1340567bb2bf1bd35ad4178f71be42344105ffc3"
BLOBS = {
    "engine.cpp": "7570e0e55aa69ee65761ad8a31839d2fd1d45306",
    "pipeline.cpp": "c8956d1206adfe242da11496ce08791df2313130",
    "pipeline.hpp": "136402bfaf3420606415d293c98d944e941cb41b",
    "view_process.cpp": "cb909796aca2fc6c5eeb62835b1b9395591da0e4",
    "vulkan_gpu.cpp": "39acc462eb479943b607b08ad50214530592a42a",
}
INCLUDE = '#include "r05_cross.hpp"\n'
HEADER = r'''#pragma once
#include <algorithm>
#include <array>
#include <atomic>
#include <bit>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>
#include <vector>

namespace cross_r05 {
static_assert(std::endian::native == std::endian::little && sizeof(float) == 4);
inline uint64_t fingerprint(const void* data, size_t n, uint64_t h = 14695981039346656037ULL) {
    auto p = static_cast<const unsigned char*>(data);
    for (size_t i=0; i<n; ++i) h = (h ^ p[i]) * 1099511628211ULL;
    return h;
}
inline std::string hex64(uint64_t h) {
    char value[17];
    std::snprintf(value, sizeof(value), "%016llx", static_cast<unsigned long long>(h));
    return value;
}
inline bool finite32(float f) {
    return (std::bit_cast<uint32_t>(f) & 0x7f800000u) != 0x7f800000u;
}
inline std::string words(const float* data, size_t n) {
    std::string result = "[";
    for (size_t i=0; i<n; ++i) {
        if (!finite32(data[i])) return {};
        if (i) result += ',';
        result += std::to_string(std::bit_cast<uint32_t>(data[i]));
    }
    return result + "]";
}

// Propagated with the tier's cached print only after successful packing and flush.
struct Print {
    const void* buffer = nullptr;
    const char* kernel = nullptr;
    const char* variant = nullptr;
    uint64_t table = 0;
    unsigned side = 0, origin = 0, w = 0, h = 0;
};
struct Observation;
inline thread_local Observation* active = nullptr;
inline std::atomic<unsigned> sequence{0};
struct Observation {
    Print print;
    const char* tag = std::getenv("R05_TAG");
    const char* receipt = std::getenv("R05_RECEIPT");
    const char* reference = std::getenv("R05_REFERENCE");
    const char* arm = std::getenv("R05_ARM");
    const char* seed = std::getenv("R05_SEED");
    unsigned seq = 0;
    bool delivery = false, establish = false, linear = false, cam = false;
    bool output = false, duplicate = false, fused = false;
    const void* table_binding = nullptr;
    const char *matrix_variant = nullptr, *decode_variant = nullptr;
    const char *cam_variant = nullptr, *pack_variant = nullptr;
    unsigned src = 0, dst = 0, shoulder = 0;
    std::string matrix, k = "[]", cam_table;

    template<class Session>
    bool begin(Session* session, bool exporting) {
        if (!receipt && !reference && !tag && !arm && !seed) return true;
        if (active || !receipt || !*receipt || !reference || !*reference ||
            !std::strcmp(receipt, reference) || !tag || !*tag || std::strlen(tag) > 64 ||
            std::strspn(tag, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-") != std::strlen(tag) ||
            (arm && std::strcmp(arm, "on") && std::strcmp(arm, "off")) ||
            (seed && (std::strcmp(seed, "1") || arm || exporting))) return false;
        seq = ++sequence;
        if (seq > 2 || ++session->r05_seq != seq) return false;
        if (seq == 1) session->r05_export = exporting;
        if (session->r05_export != exporting) return false;
        delivery = arm ? !std::strcmp(arm, "on") : exporting;
        establish = seed && seq == 1;
        active = this;
        return true;
    }
    ~Observation() { if (active == this) active = nullptr; }

    // kernel is the caller's choice. variant is the actual selected Vulkan
    // pipeline, including hardware LUT filtering and push-constant layout.
    // The names have static storage. Commit only after the caller's flush.
    template<class Args>
    void recorded(const char* kernel, const char* variant, const Args& args) {
        auto remember = [&](const char*& slot) {
            if (slot) duplicate = true;
            slot = variant;
        };
        if (!std::strcmp(kernel, "spk_minilab") || !std::strcmp(kernel, "spk_minilab_image")) {
            remember(print.variant);
            table_binding = args[9].buffer;
        }
        if (!output) return; // exclude earlier print-side CAM16 / matrix ops
        if (!std::strcmp(kernel, "spk_cctf_decode")) remember(decode_variant);
        if (!std::strcmp(kernel, "spk_cctf_decode_matmul3")) {
            fused = true;
            remember(matrix_variant);
        }
        if (!std::strcmp(kernel, "spk_matmul3")) remember(matrix_variant);
        if (!std::strcmp(kernel, "spk_cam16ucs_compress")) remember(cam_variant);
        if (!std::strcmp(kernel, "spk_view_pack")) remember(pack_variant);
    }

    // All calls reach this point after the target matrix and before CAM16.
    // Reuse a 1 MiB host window. No full-frame auxiliary GPU allocation.
    template<class Gpu, class Image>
    bool compare(Gpu* gpu, const Image& data, std::string& error) {
        if (linear || !data.valid() || data.c != 3 || data.w != print.w || data.h != print.h ||
            data.bytes() != size_t(data.w)*data.h*12) { error = "r05 linear shape"; return false; }
        if (!gpu->flush(error)) return false;
        const size_t chunk = 262144;
        std::vector<float> raw((std::min)(size_t(data.elements()), chunk));
        std::vector<float> ref(establish ? 0 : raw.size());
        std::unique_ptr<std::FILE, decltype(&std::fclose)> file(
            std::fopen(reference, establish ? "wbx" : "rb"), &std::fclose);
        if (!file) { error = "r05 reference open"; return false; }
        for (size_t offset=0; offset<data.elements();) {
            size_t count = (std::min)(raw.size(), size_t(data.elements()) - offset);
            if (!gpu->read(data.buf.get(), offset*4, raw.data(), count*4, error)) return false;
            for (size_t i=0; i<count; ++i) if (!finite32(raw[i])) {
                error = "r05 nonfinite linear"; return false;
            }
            if (establish) {
                if (std::fwrite(raw.data(), 4, count, file.get()) != count) {
                    error = "r05 reference write"; return false;
                }
            } else if (std::fread(ref.data(), 4, count, file.get()) != count) {
                error = "r05 reference short"; return false;
            } else if (std::memcmp(raw.data(), ref.data(), count*4)) {
                error = "r05 linear mismatch"; return false;
            }
            offset += count;
        }
        if (!establish && (std::fgetc(file.get()) != EOF || std::ferror(file.get()))) {
            error = "r05 reference length"; return false;
        }
        if (std::fclose(file.release())) { error = "r05 reference close"; return false; }
        linear = true;
        return true;
    }
    bool emit(bool exporting, bool cached, unsigned w, unsigned h,
              unsigned channels, unsigned bits, unsigned encoding) const {
        if (!linear || matrix.empty() || k.empty() || src != 1 || dst != 0 || encoding != dst ||
            duplicate || !print.variant || !matrix_variant || !pack_variant ||
            (fused == bool(decode_variant)) || cam != bool(cam_variant) ||
            delivery != cam || shoulder || !print.kernel || !print.buffer || print.side != 65 ||
            w != print.w || h != print.h || channels != (exporting ? 3u : 4u) || bits != 16 ||
            (cached ? (seq != 2 || print.origin != 1) : (print.origin != seq))) return false;
        auto file = std::fopen(receipt, seq == 1 ? "wbx" : "r+b");
        if (!file) return false;
        const bool ok = !std::fseek(file, 0, SEEK_END) && std::fprintf(file,
            "{\"tag\":\"%s\",\"seq\":%u,\"arm\":\"%s\",\"export\":%d,\"w\":%u,\"h\":%u,"
            "\"channels\":%u,\"bits\":%u,\"cached\":%d,\"origin\":%u,\"kernel\":\"%s\","
            "\"variant\":\"%s\",\"matrix_variant\":\"%s\",\"decode_variant\":\"%s\","
            "\"cam_variant\":\"%s\",\"pack_variant\":\"%s\","
            "\"table\":\"%s\",\"side\":%u,\"matrix\":%s,\"src\":%u,\"dst\":%u,"
            "\"cam\":%d,\"shoulder\":%u,\"k\":%s,\"cam_table\":\"%s\",\"linear\":\"%s\"}\n",
            tag, seq, arm ? arm : "native", int(exporting), w, h, channels, bits, int(cached),
            print.origin, print.kernel, print.variant, matrix_variant, decode_variant ? decode_variant : "",
            cam_variant ? cam_variant : "", pack_variant, hex64(print.table).c_str(), print.side, matrix.c_str(), src, dst,
            int(cam), shoulder, k.c_str(), cam_table.c_str(), establish ? "seed" : "equal") > 0;
        return std::fclose(file) == 0 && ok;
    }
};
} // namespace cross_r05
'''


def once(source, before, after):
    if source.count(before) != 1:
        raise ValueError("missing or duplicate product anchor")
    return source.replace(before, after)


def after(source, anchor, code):
    return once(source, anchor, anchor + code)


def pipeline(source):
    # Remember the expanded LUT at upload, even if build predates render().
    source = after(source, "            if (!minilab_table_) return false;", r'''
            r05_binding_ = minilab_table_.get();
            r05_table_ = table.values.size() == 65*65*65*3
                ? cross_r05::fingerprint(table.values.data(), table.values.size()*sizeof(float)) : 0;''')
    source = once(source, '''    return gpu_->dispatch(kernel,
                          {gpu::Arg::buf(in.buf), gpu::Arg::buf(baked_.di_chd),''',
                  '''    const std::vector<gpu::Arg> r05_args =
                          {gpu::Arg::buf(in.buf), gpu::Arg::buf(baked_.di_chd),''')
    return once(source, '''gpu::Arg::inline_bytes(minilab_inv_, 3), gpu::Arg::buf(out.buf)},
                          in.pixels(), error);''', r'''gpu::Arg::inline_bytes(minilab_inv_, 3), gpu::Arg::buf(out.buf)};
    if (!gpu_->dispatch(kernel, r05_args, in.pixels(), error)) return false;
    if (auto* obs = cross_r05::active) {
        if (obs->print.kernel || params_.film.info.stock != "kodak_vision3_50d" ||
            params_.print.info.stock != "kodak_2383" || meta[3] != 65 ||
            !r05_table_ || !r05_binding_ || r05_args[9].buffer != r05_binding_ ||
            !obs->print.variant || obs->table_binding != r05_binding_ || obs->duplicate) {
            error = "r05 minilab binding"; return false;
        }
        obs->print.kernel = kernel;
        obs->print.table = r05_table_;
        obs->print.side = meta[3];
        obs->print.w = in.w;
        obs->print.h = in.h;
    }
    return true;''')


def engine(source):
    source = after(source, "struct spk_session {", """
    unsigned r05_seq = 0;
    bool r05_export = false;""")
    source = after(source, "        Image view_print;", """
        cross_r05::Print r05_print;""")
    source = after(source, "            install(tier.view_print, slots.view_print);", """
            tier.r05_print = {};""")
    source = after(source, '    view_stamp("tier_image");', r'''
    cross_r05::Observation r05;
    if (!r05.begin(session, request.export_intent)) { error = "r05 identity"; return false; }
    if (r05.seq && (request.process_version != ProcessVersion::Encoded || request.tier != "full" ||
        request.target_space != "sRGB" || !request.rgba16 || request.linear_output ||
        request.cineon || di_view || no_film || request.proof_long_edge || request.long_edge ||
        request.viewport.width || request.look || !request.pair.is_null() || !request.local_layers.empty() ||
        session->params.film_render.overscan.pair || session->params.settings.striped)) {
        error = "r05 request"; return false;
    }''')
    source = after(source, "            state.view_print = print;", r'''
            if (r05.seq) {
                if (!r05.print.kernel || r05.print.w != print.w || r05.print.h != print.h) {
                    error = "r05 fresh print"; return false;
                }
                r05.print.buffer = print.buf.get();
                r05.print.origin = r05.seq;
                state.r05_print = r05.print;
            }''')
    source = after(source, "        print = state.view_print;", r'''
        if (r05.seq) {
            if (r05.print.kernel || r05.print.variant || r05.seq != 2 || state.r05_print.origin != 1 ||
                state.r05_print.buffer != print.buf.get()) {
                error = "r05 print cache"; return false;
            }
            r05.print = state.r05_print;
        }''')
    return once(source, "    if (request.export_intent || working_linear) {",
                "    if (r05.seq ? r05.delivery : (request.export_intent || working_linear)) {")


def process(source):
    source = after(source, "        const auto geometry = prepare_geometry(print.w, print.h, req);", r'''
        auto* r05 = cross_r05::active;
        if (r05 && (!geometry.steps.empty() || device_output || di_lut || print.c != 2 ||
                    r05->print.buffer != print.buf.get())) {
            error = "r05 print input"; return false;
        }''')
    source = once(source, "        if(!convert(transform,req.export_intent||working_linear,working_linear))return false;",
                  """        if (r05) r05->output = true;
        if(!convert(transform,r05 ? r05->delivery : (req.export_intent||working_linear),working_linear))return false;""")
    source = after(source, '            const Json& gc=transform.at("gamut_compress");', r'''
            if (r05) {
                if (source_linear || identity || r05->delivery != apply_gamut ||
                    transform.at("source_color_space").as_string() != "ProPhoto RGB" ||
                    transform.at("target_color_space").as_string() != "sRGB") {
                    error = "r05 transform"; return false;
                }
                r05->matrix = cross_r05::words(transpose.data(), 9);
                r05->src = uint32_t(transform.at("source_cctf_mode").as_int());
                r05->dst = encode_mode;
                if (!r05->compare(gpu, current, error)) return false;
            }''')
    source = after(source, '                if(!gpu->dispatch(req.proof_long_edge?"spk_view_cam16":'
                   '"spk_cam16ucs_compress",args,count,error)||!gpu->node_barrier(error))return false;', r'''
                if (r05) {
                    if (r05->cam || req.proof_long_edge || meta[3] || args[3].buffer != cb.get()) {
                        error = "r05 cam16 binding"; return false;
                    }
                    r05->cam = true;
                    r05->shoulder = meta[3];
                    r05->k = cross_r05::words(k.data(), 22);
                    auto hash = cross_r05::fingerprint(meta + 1, 8);
                    hash = cross_r05::fingerprint(mx.data(), 36, hash);
                    hash = cross_r05::fingerprint(mr.data(), 36, hash);
                    r05->cam_table = cross_r05::hex64(cross_r05::fingerprint(cmax, size_t(cmax_count)*4, hash));
                }''')
    return after(source, "        result.pixel_bytes=bytes;", r'''
        if (r05 && !r05->emit(req.export_intent, result.print_cached, w, h, output_channels, bits, encode_mode)) {
            error = "r05 receipt"; return false;
        }''')


def instrument(files):
    """Check all inputs and patch sites before producing any output."""
    sources = {}
    for name, digest in BLOBS.items():
        data = files[name]
        if data.count(b"\r\n") == data.count(b"\n"):
            data = data.replace(b"\r\n", b"\n")
        if hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() != digest:
            raise ValueError(f"expected product {PRODUCT} in {name}")
        sources[name] = data.decode("utf-8")
    return {
        "r05_cross.hpp": HEADER,
        "pipeline.hpp": after(sources["pipeline.hpp"], "    gpu::BufferRef minilab_table_;", """
    const void* r05_binding_ = nullptr;
    uint64_t r05_table_ = 0;"""),
        "pipeline.cpp": INCLUDE + pipeline(sources["pipeline.cpp"]),
        "engine.cpp": INCLUDE + engine(sources["engine.cpp"]),
        "view_process.cpp": INCLUDE + process(sources["view_process.cpp"]),
        "vulkan_gpu.cpp": '#include "../pipeline/r05_cross.hpp"\n' + after(
            sources["vulkan_gpu.cpp"],
            "        vkCmdDispatch(batch_cb_, uint32_t(groups_x), uint32_t(groups_y), 1);",
            "\n        if (auto* r05 = cross_r05::active) r05->recorded(kernel, variant, args);"),
    }


def source_file(target, name):
    return (target.parent / "gpu" if name == "vulkan_gpu.cpp" else target) / name


def isolated_directory(root):
    if not root.is_absolute() or ".." in root.parts or root.anchor.startswith(("\\\\", "//")):
        raise ValueError("expected an absolute local scratch path")
    target = root / "engine/src/pipeline"
    for path in (*reversed(target.parents), target, target.parent / "gpu"):
        info = path.lstat()
        if (not stat.S_ISDIR(info.st_mode) or is_link(info)
                or os.path.lexists(path / ".git") or path.name.lower() == ".git"):
            raise ValueError("expected an isolated export outside Git")
    if os.path.lexists(target / "r05_cross.hpp"):
        raise ValueError("probe already exists")
    for name in BLOBS:
        info = source_file(target, name).lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or is_link(info):
            raise ValueError("expected unshared source files")
    return target


def is_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def patch(root):
    target = isolated_directory(root)
    contents = instrument({name: source_file(target, name).read_bytes() for name in BLOBS})
    for name, content in contents.items():
        with source_file(target, name).open("xb" if name == "r05_cross.hpp" else "wb") as out:
            out.write(content.encode("utf-8"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("isolated_product_root", type=Path)
    try:
        patch(parser.parse_args().isolated_product_root)
    except ValueError as exc:
        parser.error(str(exc))
    except OSError:
        parser.error("isolated product I/O failed, discard this copy")
