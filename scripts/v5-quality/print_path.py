"""Install an isolated PV2 print-path probe, separate from the PV1 output study.

Only use a private, disposable, untouched export of PRODUCT. No host is run.
The CLI verifies every source before writing. Discard the copy on I/O failure.
"""

import argparse
import hashlib
import os
from pathlib import Path
import stat
import subprocess

from cross_probe import after, is_link, isolated_directory, once


PRODUCT = "4f6d289ddb7475e8c2ad298069ee879ba3e2f8db"
BLOBS = {
    "pipeline/engine.cpp": "7570e0e55aa69ee65761ad8a31839d2fd1d45306",
    "pipeline/pipeline.hpp": "136402bfaf3420606415d293c98d944e941cb41b",
    "pipeline/pipeline.cpp": "c8956d1206adfe242da11496ce08791df2313130",
    "gpu/vulkan_gpu.cpp": "39acc462eb479943b607b08ad50214530592a42a",
    "core/printing.cpp": "c12300c85feb215d3b4503c6aaf0a3ad1901b361",
}
EXTRA = "pipeline/r05_print_path.hpp"
INCLUDE = '#include "../pipeline/r05_print_path.hpp"\n'

HEADER = r'''#pragma once
#include <array>
#include <atomic>
#include <bit>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <initializer_list>
#include <string>
#include <string_view>

namespace r05path {
static_assert(std::endian::native == std::endian::little && sizeof(double)==8 && sizeof(float)==4);
inline uint64_t fnv(const void* data, size_t n) {
    auto p = static_cast<const unsigned char*>(data);
    uint64_t h = 14695981039346656037ULL;
    for (size_t i=0; i<n; ++i) h = (h ^ p[i]) * 1099511628211ULL;
    return h;
}
inline std::string hex(uint64_t v) {
    char s[17];
    std::snprintf(s, sizeof s, "%016llx", static_cast<unsigned long long>(v));
    return s;
}
inline std::string triple(const double* v) {
    std::string s = "[";
    for (int i=0; i<3; ++i) {
        if (!std::isfinite(v[i])) return {};
        if (i) s += ',';
        s += '"' + hex(std::bit_cast<uint64_t>(v[i])) + '"';
    }
    return s + "]";
}
inline bool clean() {
    return !std::getenv("SPK_V2_REFERENCE_OPTICAL") && !std::getenv("SPK_NEGATIVE_HUE") &&
           !std::getenv("SPEKTRAFILM_DISABLE_FUSION") && !std::getenv("R05_ARM");
}

// Only durable evidence travels with a cached print. No pointer is serialized.
struct Print {
    unsigned origin = 0, w = 0, h = 0;
    char source_arm = 0;
    const void *kept = nullptr, *input = nullptr;
    bool negative_cached = false, hue_ready = false, hue = false;
    std::string route, kernels, variants, native_cc, cc, light, ixs, gain, offset, exposure, table;
};
// An expected buffer or borrowed inline array. Never keep these references
// in Print: the temporaries are valid only through this dispatch.
struct Slot {
    const void *buffer, *bytes = nullptr;
    size_t size = 0;
    Slot(const void* value = nullptr) : buffer(value) {}
};
template<class T, size_t N>
Slot data(const T (&value)[N]) {
    Slot slot;
    slot.bytes = value;
    slot.size = sizeof value;
    return slot;
}
struct Probe;
inline thread_local Probe* active = nullptr;
inline std::atomic<unsigned> sequence{0};
struct Probe {
    Print p;
    char arm = 0;
    unsigned seq = 0;
    const char* path = nullptr;
    bool measuring = false, invalid = false;
    const void *target = nullptr, *negative = nullptr, *last = nullptr;
    const void *lut = nullptr, *optical = nullptr, *scan = nullptr, *curve = nullptr;
    const void *layers = nullptr, *gamut = nullptr, *map = nullptr;
    uint64_t payload = 0;
    std::array<Slot,13> expected;
    size_t pending = 0;
    ~Probe() { if (active == this) active = nullptr; }
    bool paper2383() const { return arm == 'A' || arm == 'F' || arm == 'S'; }
    bool begin(unsigned& session_seq, std::string_view paper) {
        const char* name = std::getenv("R05_PATH_ARM");
        path = std::getenv("R05_PATH_RECEIPT");
        if (!name && !path) return true;
        if (active || !name || std::strlen(name)!=1 || !std::strchr("AFSDEH", *name) ||
            !path || !*path || !clean()) return false;
        p.source_arm = arm = *name;
        seq = ++sequence;
        if (seq > 2 || seq != ++session_seq || paper != (paper2383() ? "kodak_2383" : "kodak_2393")) return false;
        active = this;
        return true;
    }
    bool bind_negative(const void* source, const Print& saved) {
        if (!source || negative || (p.negative_cached &&
            (seq!=2 || saved.origin!=1 || saved.source_arm!=arm || saved.input!=source))) return false;
        negative = p.input = source;
        return true;
    }
    // Called with the actual grading pack, only for this refresh's PrintConstants.
    // No mutable session state changes. M/Y offsets are separately required zero.
    bool calibrate(double* actual) {
        constexpr double f[3] = {0,50.56998940268494,57.61856208793342};
        constexpr double e[3] = {0,60.15255680401095,70.85597546370028};
        if (!p.native_cc.empty()) return false;
        p.native_cc = triple(actual);
        if (p.native_cc != triple(paper2383() ? f : e)) return false;
        if (arm=='D') std::memcpy(actual, f, sizeof f);
        p.cc = triple(actual);
        return true;
    }
    template<class Vec>
    bool spectrum(const Vec& light, const Vec& ixs) {
        if (light.size()!=81 || ixs.size()!=243) return false;
        for (double x : light) if (!std::isfinite(x)) return false;
        float uploaded[243];
        for (size_t i=0; i<243; ++i) {
            uploaded[i] = float(ixs[i]);
            if (!std::isfinite(uploaded[i])) return false;
        }
        p.light = hex(fnv(light.data(), 81*sizeof(double)));
        p.ixs = hex(fnv(uploaded, sizeof uploaded));
        return true;
    }
    void expect(std::initializer_list<Slot> slots) {
        if (pending || slots.size()>expected.size()) { invalid = true; return; }
        for (auto slot : slots) expected[pending++] = slot;
    }
    template<class Args>
    void dispatch(std::string_view kernel, std::string_view variant, const Args& a) {
        if (!measuring || invalid) return;
        if (pending!=a.size() || !pending) { invalid = true; return; }
        for (size_t i=0; i<pending; ++i) {
            const auto& slot = expected[i];
            if ((!slot.buffer && !slot.bytes) || slot.buffer!=a[i].buffer ||
                slot.bytes!=a[i].bytes || slot.size!=a[i].size) {
                invalid = true;
                return;
            }
        }
        pending = 0;
        // All watched kernels have output last. Hue consumes the original
        // negative in slot 0 and the previous scan in slot 1.
        const bool hue = kernel == "spk_negative_hue";
        auto base = variant;
        if (base.ends_with("_push")) base.remove_suffix(5);
        if ((kernel!=base && !(kernel=="spk_minilab_image" && base=="spk_minilab_image_linear")) ||
            !last || a.size()<2 || a[hue ? 1 : 0].buffer!=last || !a.back().buffer) {
            invalid = true;
            return;
        }
        const bool first = p.kernels.empty();
        if (first && (kernel=="spk_minilab" || kernel=="spk_minilab_image")) {
            p.route = "table";
            invalid = payload!=0x18961f7e6acb3522ULL;
            p.table = hex(payload);
        } else if (first && kernel=="spk_print_expose_develop") {
            p.route = "fused";
        } else if (kernel=="spk_spectral_epilogue") {
            if (first) p.route = "split";
        } else if (hue) {
            p.hue = true;
        } else if (kernel!="spk_print_exposure" && kernel!="spk_curves") invalid = true;
        if (!first) { p.kernels += ','; p.variants += ','; }
        p.kernels += kernel;
        p.variants += variant;
        last = a.back().buffer;
    }
    bool finish(const void* output) {
        measuring = false;
        if (invalid || pending || !negative || last!=output || !optical || !scan || !curve ||
            p.cc.empty() || p.gain.empty() || p.offset.empty() || p.exposure.empty() ||
            p.light.empty() || p.ixs.empty() || p.hue!=(arm=='H') || (p.hue && !p.hue_ready)) return false;
        if (arm=='A') return p.kernels=="spk_minilab,spk_spectral_epilogue" ||
                             p.kernels=="spk_minilab_image,spk_spectral_epilogue";
        if (arm=='S') return p.kernels=="spk_spectral_epilogue,spk_print_exposure,spk_curves,spk_spectral_epilogue";
        return p.kernels == (arm=='H' ? "spk_print_expose_develop,spk_spectral_epilogue,spk_negative_hue"
                                      : "spk_print_expose_develop,spk_spectral_epilogue");
    }
    bool reuse(const Print& saved, const void* buffer) {
        if (seq!=2 || !buffer || saved.origin!=1 || saved.source_arm!=arm || saved.kept!=buffer ||
            !saved.input || negative || p.negative_cached || !p.kernels.empty()) return false;
        p = saved;
        return true;
    }
    bool write(bool cached) const {
        if ((cached ? (seq!=2 || p.origin!=1) : p.origin!=seq) || !p.kept || p.route.empty()) return false;
        auto file = std::fopen(path, seq==1 ? "wbx" : "r+b");
        if (!file) return false;
        const bool ok = !std::fseek(file, 0, SEEK_END) && std::fprintf(file,
            "{\"arm\":\"%c\",\"paper\":\"%s\",\"pv\":2,\"seq\":%u,\"cached\":%d,\"origin\":%u,"
            "\"negative_cached\":%d,\"w\":%u,\"h\":%u,\"route\":\"%s\",\"map\":0,"
            "\"kernels\":\"%s\",\"variants\":\"%s\",\"table\":\"%s\",\"hue_ready\":%d,\"hue\":%d,"
            "\"native_cc\":%s,\"cc\":%s,\"light\":\"%s\",\"ixs\":\"%s\",\"gain\":%s,"
            "\"offset\":%s,\"exposure\":%s}\n",
            arm, paper2383() ? "kodak_2383" : "kodak_2393", seq, int(cached), p.origin,
            int(p.negative_cached), p.w, p.h, p.route.c_str(), p.kernels.c_str(), p.variants.c_str(),
            p.table.c_str(), int(p.hue_ready), int(p.hue), p.native_cc.c_str(), p.cc.c_str(),
            p.light.c_str(), p.ixs.c_str(), p.gain.c_str(), p.offset.c_str(), p.exposure.c_str()) > 0;
        return std::fclose(file)==0 && ok;
    }
};
} // namespace r05path
'''


def engine(source):
    source = after(source, "struct spk_session {", "\n    unsigned r05_path_seq = 0;")
    source = after(source, "        Image view_print;", "\n        r05path::Print path_print;")
    source = after(source, "            install(tier.view_print, slots.view_print);", "\n            tier.path_print = {};")
    # A replaced allocation may have the same address, including after a
    # legacy render. Invalidate old provenance at the write as well as resume.
    source = after(source, "    state.negative = std::move(kept);", "\n    state.path_print = {};")
    source = after(source, '    view_stamp("tier_image");', r'''
    r05path::Probe rp;
    if (!rp.begin(session->r05_path_seq, session->params.print.info.stock)) {
        error = "print-path identity"; return false;
    }
    if (rp.seq && (!working_linear || request.tier!="full" || no_film || di_view || request.cineon ||
        session->params.film.info.stock!="kodak_vision3_50d" || session->params.settings.striped ||
        session->params.film_render.overscan.pair || !request.pair.is_null() || request.proof_long_edge ||
        request.long_edge || request.viewport.width || !request.local_layers.empty() || request.look ||
        request.target_space!="sRGB" || !request.rgba16 || request.linear_output || any_print_exposure_map(session))) {
        error = "print-path scope"; return false;
    }''')
    source = after(source, "        if (!negative_for(session, *tier, &session->progress, negative, error)) return false;", r'''
        if (rp.seq && !rp.bind_negative(negative.buf.get(), state.path_print)) {
            error = "print-path negative provenance"; return false;
        }''')
    source = after(source, '        MemoryEstimateTrace trace(session, "film", "hit", state.negative, 0);',
                   "\n        if (r05path::active) r05path::active->p.negative_cached = true;")
    source = after(source, "            state.view_print = print;", r'''
            if (rp.seq) {
                if (rp.measuring || rp.p.route.empty() || rp.p.w!=print.w || rp.p.h!=print.h) {
                    error = "print-path missing execution"; return false;
                }
                rp.p.origin = rp.seq;
                rp.p.kept = print.buf.get();
                state.path_print = {};
            }''')
    source = after(source, "        print = state.view_print;", r'''
        if (rp.seq && !rp.reuse(state.path_print, print.buf.get())) {
            error = "print-path stale cache"; return false;
        }''')
    return after(source, "    result.print_ms += pair_print_ms; result.post_ms += pair_post_ms;", r'''
    if (rp.seq && !rp.write(result.print_cached)) { error = "print-path receipt"; return false; }
    if (rp.seq && !result.print_cached) state.path_print = rp.p;''')


def printing(source):
    source = once(source, "    const double cc[3] = {params.enlarger.c_filter_neutral,",
                  "    double cc[3] = {params.enlarger.c_filter_neutral,")
    call = "    color_enlarger(light, dichroics, cc, out.print_illuminant);"
    return once(source, call, r'''    if (auto* rp = r05path::active; rp && rp->target==&out && !rp->calibrate(cc)) {
        error = "print-path calibration"; return false;
    }
''' + call)


def bindings(source):
    # Use the owning pipeline's handles, not the dispatch argument vector.
    # In particular, spectral() and curve_interp() take generic buffer refs.
    # Their role here is fixed by the print stage and its position in the chain.
    slots = {
        'return gpu_->dispatch(kernel,\n                          {gpu::Arg::buf(in.buf), gpu::Arg::buf(baked_.di_chd),':
            """rp->negative, baked_.di_chd.get(), baked_.di_zero_base.get(), baked_.di_ixs.get(),
            r05path::data(ep), r05path::data(meta), baked_.di_curve_x.get(), baked_.di_curve_inv.get(),
            baked_.di_curve_y.get(), rp->lut, r05path::data(minilab_lo_), r05path::data(minilab_inv_), out.buf.get()""",
        'if (!gpu_->dispatch("spk_print_expose_develop",':
            """rp->negative, print_chd_.get(), print_base_.get(), rp->optical, ep_buf.get(),
            baked_.print_curve_x.get(), baked_.print_curve_inv.get(), rp->curve, r05path::data(meta), out.buf.get()""",
        'return gpu_->dispatch("spk_spectral_epilogue",':
            """rp->last, rp->p.kernels.empty() ? print_chd_.get() : baked_.scan_chd.get(),
            rp->p.kernels.empty() ? print_base_.get() : baked_.scan_base.get(),
            rp->p.kernels.empty() ? rp->optical : rp->scan, ep_buf.get(), r05path::data(meta), out.buf.get()""",
        'return gpu_->dispatch("spk_print_exposure",':
            "rp->last, k_buf.get(), r05path::data(n), out.buf.get()",
        'return gpu_->dispatch("spk_curves",':
            """rp->last, baked_.print_curve_x.get(), baked_.print_curve_inv.get(), rp->curve,
            r05path::data(meta), out.buf.get()""",
        'return gpu_->dispatch("spk_negative_hue",':
            """rp->negative, rp->last, rp->layers, p_buf.get(), rp->gamut, rp->map,
            r05path::data(meta), out.buf.get()""",
    }
    for call, inputs in slots.items():
        hook = "if (auto* rp = r05path::active; rp && rp->measuring)\n        rp->expect({" + inputs + "});"
        source = once(source, "    " + call, "    " + hook + "\n    " + call)
    return source


def pipeline(source):
    source = bindings(source)
    source = after(source, "            if (!minilab_table_) return false;", r'''
            path_lut_ = minilab_table_.get();
            path_payload_ = table.side==65 && table.values.size()==65*65*65*3
                ? r05path::fnv(table.values.data(), table.values.size()*sizeof(float)) : 0;''')
    source = after(source, "bool Pipeline::refresh_print_constants(std::string& error) {", r'''
    auto* rp = r05path::active;
    if (rp) {
        const auto& en = params_.enlarger;
        if (en.illuminant!="TH-KG3" || en.dichroics!="custom" || en.m_filter_shift!=0 ||
            en.y_filter_shift!=0 || en.print_exposure!=1 || en.preflash_exposure!=0 ||
            !params_.settings.neutral_print_filters_from_database || params_.print_render.density_curves_morph.active ||
            params_.scanner.black_correction || params_.scanner.white_correction ||
            params_.film.info.stock!="kodak_vision3_50d" ||
            params_.print.info.stock!=(rp->paper2383() ? "kodak_2383" : "kodak_2393")) {
            error = "print-path conditions"; return false;
        }
        rp->target = &print_constants_;
    }''')
    source = after(source, "        print_exposure_gain_[c] = params_.enlarger.print_exposure * bw_gain;", r'''
    if (rp) {
        rp->target = nullptr;
        rp->p.gain = r05path::triple(print_gain_);
        rp->p.offset = r05path::triple(print_offset_);
        rp->p.exposure = r05path::triple(print_exposure_gain_);
        if (!rp->spectrum(print_constants_.print_illuminant, sc.illum_x_sens)) {
            error = "print-path spectrum"; return false;
        }
    }''')
    source = after(source, "    const Image negative = cur;", r'''
    auto* rp = r05path::active;
    if (rp) {
        if (rp->negative!=negative.buf.get() || mask_on_ || dodge_burn_active_ || print_grain_wanted() ||
            enlarger_blur_sigma()>0 || minilab_active_!=rp->paper2383() ||
            (minilab_active_ && (negative_hue_active_ || path_payload_!=0x18961f7e6acb3522ULL ||
                                 path_lut_!=minilab_table_.get()))) {
            error = "print-path initialization"; return false;
        }
        rp->p.w = cur.w; rp->p.h = cur.h;
        rp->p.hue_ready = negative_hue_active_;
        rp->last = rp->negative;
        rp->lut = path_lut_; rp->payload = path_payload_;
        rp->optical = print_ixs_.get(); rp->scan = baked_.scan_ixs.get();
        rp->curve = baked_.print_curve_y.get();
        rp->layers = negative_hue_layers_.get(); rp->gamut = negative_hue_gamut_.get();
        rp->map = negative_hue_map_.get();
        rp->measuring = true;
    }''')
    source = once(source, "if (minilab_active_ && !dodge_burn_active_) {",
                  "if (minilab_active_ && !dodge_burn_active_ && (!rp || rp->arm=='A')) {")
    source = once(source, "if (pointwise_fusion_enabled() && !blur_enlarger && !dodge_burn_active_) {",
                  "if (pointwise_fusion_enabled() && !blur_enlarger && !dodge_burn_active_ && (!rp || rp->arm!='S')) {")
    source = once(source, "    if (negative_hue_active_) {",
                  "    if (negative_hue_active_ && (!rp || rp->arm=='H')) {")
    anchor = "    SPK_NODE(advance_if_ok(node_bw_correction(cur, next, error), cur, next));"
    return once(source, anchor, r'''    if (rp && !rp->finish(cur.buf.get())) { error = "print-path dispatch"; return false; }
''' + anchor)


def product():
    return {name: subprocess.check_output(
        ["git", "show", f"{PRODUCT}:engine/src/{name}"], cwd=Path(__file__).parent,
        env={**os.environ, "GIT_NO_LAZY_FETCH": "1"}, timeout=15) for name in BLOBS}


def instrument(blobs):
    source = {}
    for name, sha in BLOBS.items():
        data = blobs[name]
        if hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() != sha:
            raise ValueError(f"product source drift: {name}")
        source[name] = data.decode("utf-8")
    dispatch = "        vkCmdDispatch(batch_cb_, uint32_t(groups_x), uint32_t(groups_y), 1);"
    return {
        EXTRA: HEADER,
        "pipeline/engine.cpp": INCLUDE + engine(source["pipeline/engine.cpp"]),
        "pipeline/pipeline.cpp": INCLUDE + pipeline(source["pipeline/pipeline.cpp"]),
        "pipeline/pipeline.hpp": after(source["pipeline/pipeline.hpp"], "    gpu::BufferRef minilab_table_;",
                                      "\n    const void* path_lut_ = nullptr;\n    uint64_t path_payload_ = 0;"),
        "core/printing.cpp": INCLUDE + printing(source["core/printing.cpp"]),
        "gpu/vulkan_gpu.cpp": INCLUDE + after(source["gpu/vulkan_gpu.cpp"], dispatch,
            "\n        if (auto* rp = r05path::active) rp->dispatch(kernel, variant, args);"),
    }


def install(root, verify=False):
    # Reuse the PV1 guard (including the no-Git, no-link checks for pipeline
    # and gpu). Also check core, which only this probe touches.
    src = isolated_directory(root).parent
    core = src / "core"
    if is_link(core.lstat()) or not core.is_dir() or os.path.lexists(core / ".git"):
        raise ValueError("expected a private core directory")
    if not verify and os.path.lexists(src / EXTRA):
        raise ValueError("probe already installed")
    for name in (*BLOBS, EXTRA) if verify else BLOBS:
        info = (src / name).lstat()
        if is_link(info) or info.st_nlink != 1 or not stat.S_ISREG(info.st_mode):
            raise ValueError("expected unshared sources")
    original = product() if verify else {name: (src / name).read_bytes() for name in BLOBS}
    for name, text in instrument(original).items():
        path = src / name
        if verify:
            if path.read_bytes() != text.encode():
                raise ValueError(f"installed source drift: {name}")
        else:
            with path.open("xb" if name == EXTRA else "wb") as dest:
                dest.write(text.encode())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    try:
        install(args.root, args.verify)
    except ValueError as exc:
        parser.error(str(exc))
    except (OSError, subprocess.SubprocessError):
        parser.error("isolated copy or local Git I/O failed")
