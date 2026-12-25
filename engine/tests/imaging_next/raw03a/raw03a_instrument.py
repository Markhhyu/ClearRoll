"""RAW-03A out-of-tree stage instrumentation generator.

Run against a *fresh* exported copy of the baseline source tree, never against
the repository worktree, another git worktree, a reparse-point path or a tree
with hard-linked sources or pre-existing probe headers. The generated copy is
a research-only build: when RAW03A_STAGE_DIR is unset every tap is a no-op and
the pixel arithmetic is the baseline's; when it is set the taps read existing
stage buffers back and write them to that private local directory.

    python -B engine/tests/imaging_next/raw03a/raw03a_instrument.py <fresh_tree>
    python -B engine/tests/imaging_next/raw03a/raw03a_instrument.py <fresh_tree> --bounded-only

The target tree must contain engine/src/... from baseline 71e3088 or an
identical source state. Anchors that do not occur exactly once and every
preflight rejection abort before any file is written.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import stat
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = Path(__file__).resolve().parents[3] / "src"
_PARENTS = Path(__file__).resolve().parents
REPO_ROOT = _PARENTS[4] if len(_PARENTS) > 4 else None

HEADERS = {
    "engine/src/io/raw03a_tap.hpp": "raw03a_tap.hpp",
    "engine/src/pipeline/raw03a_gpu_tap.hpp": "raw03a_gpu_tap.hpp",
}

FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

SOURCES = (
    "engine/src/io/raw_decoder.cpp",
    "engine/src/pipeline/engine.cpp",
    "engine/src/pipeline/view_process.cpp",
    "engine/src/gpu/vulkan_gpu.cpp",
    "engine/src/shaders/vulkan/spk_bayer_demosaic.comp",
    "engine/src/shaders/vulkan/spk_bayer_rcd.comp",
    "engine/src/shaders/vulkan/spk_view_grade_body.glsl",
)


def once(text: str, before: str, after: str) -> str:
    count = text.count(before)
    if count != 1:
        raise ValueError(f"unexpected research baseline: anchor count {count}")
    return text.replace(before, after)


# --------------------------------------------------------------------------
# raw_decoder.cpp: raw normalization metadata, active crop vs legal border.
# --------------------------------------------------------------------------

RAW_INCLUDE_BEFORE = '#include "raw_camera.hpp"\n'
RAW_INCLUDE_AFTER = '#include "raw_camera.hpp"\n#include "raw03a_tap.hpp"\n'

RAW_COPY_ANCHOR = """        for (std::uint32_t y = 0; y < sizes.height; ++y) {
            const std::uint16_t* src_row =
                data.rawdata.raw_image + std::size_t(y + sizes.top_margin) * stride + sizes.left_margin;
            std::memcpy(result.bayer.data() + std::size_t(y) * sizes.width,
                        src_row, std::size_t(sizes.width) * sizeof(std::uint16_t));
        }
"""

RAW_COPY_TAP = """
        {
            raw03a::RawInfo info;
            info.w = result.width;
            info.h = result.height;
            info.out_w = result.output_width;
            info.out_h = result.output_height;
            info.raw_w = sizes.raw_width;
            info.raw_h = sizes.raw_height;
            info.left_margin = sizes.left_margin;
            info.top_margin = sizes.top_margin;
            info.raw_pitch = sizes.raw_pitch;
            info.flip = result.flip;
            for (int i = 0; i < 4; ++i) {
                info.cfa[i] = result.cfa[size_t(i)];
                info.black[i] = result.black[size_t(i)];
                info.white[i] = result.white[size_t(i)];
                info.wb_norm[i] = result.wb_norm[size_t(i)];
                info.as_shot_wb[i] = result.as_shot_wb[size_t(i)];
            }
            for (int i = 0; i < 9; ++i)
                info.camera_to_output[i] = result.camera_to_output[size_t(i)];
            info.inv_span = result.inv_span;
            info.exposure_restore = result.exposure_restore;
            info.headroom = result.headroom;
            info.half_size = result.half_size;
            info.white_level = result.metadata.white_level;
            info.black_level = result.metadata.black;
            info.clipped_words = uint32_t(result.clipped_pixels.size());
            uint32_t bits = 0;
            for (uint32_t word : result.clipped_pixels) {
                uint32_t v = word;
                while (v) { v &= v - 1u; ++bits; }
            }
            info.clipped_bits = bits;
            info.process_warnings = result.metadata.process_warnings;
            info.decoder_name = result.metadata.decoder_name;
            if (!raw03a::write_raw(info, result.bayer.data(), error)) return false;
        }
"""


def instrument_raw_decoder(text: str) -> str:
    text = once(text, RAW_INCLUDE_BEFORE, RAW_INCLUDE_AFTER)
    return once(text, RAW_COPY_ANCHOR, RAW_COPY_ANCHOR + RAW_COPY_TAP)


# --------------------------------------------------------------------------
# engine.cpp: demosaic/highlight flags, PV1 no-film print stage.
# --------------------------------------------------------------------------

ENGINE_INCLUDE_BEFORE = '#include "view_process.hpp"\n'
ENGINE_INCLUDE_AFTER = '#include "view_process.hpp"\n#include "raw03a_gpu_tap.hpp"\n'

RCD_SIGNATURE_BEFORE = """bool dispatch_bayer_rcd(gpu::Gpu* gpu, const spk_session::BayerState& bayer,
                        const gpu::BufferRef& params, bool headroom, Image& rgb,
                        std::string& error) {"""
RCD_SIGNATURE_AFTER = """bool dispatch_bayer_rcd(gpu::Gpu* gpu, const spk_session::BayerState& bayer,
                        const gpu::BufferRef& params, bool headroom, Image& rgb,
                        const gpu::BufferRef& raw03a_flags,
                        std::string& error) {"""

RCD_LOOP_BEFORE = """    for (uint32_t start = 0; start < h; start += rows_per_strip) {
        const uint32_t end = std::min(start + rows_per_strip, h);"""
RCD_LOOP_AFTER = """    raw03a::HighlightTap raw03a_highlight;
    if (!raw03a_highlight.begin(w, h, headroom, can_recover, static_cast<bool>(guide),
                                static_cast<bool>(recovered), error)) return false;
    for (uint32_t start = 0; start < h; start += rows_per_strip) {
        const uint32_t end = std::min(start + rows_per_strip, h);"""

RCD_STRIP_BEFORE = "{dir, g, opp, gpu::Arg::buf(color_strip)})) return false;"
RCD_STRIP_AFTER = "{dir, g, opp, gpu::Arg::buf(color_strip), gpu::Arg::buf(raw03a_flags)})) return false;"

RCD_FINISH_BEFORE = "} else if (!pass(\"spk_bayer_rcd_finish\", 0, {dir, g, opp, gpu::Arg::buf(rgb.buf)})) {"
RCD_FINISH_AFTER = "} else if (!pass(\"spk_bayer_rcd_finish\", 0, {dir, g, opp, gpu::Arg::buf(rgb.buf), gpu::Arg::buf(raw03a_flags)})) {"

RCD_LOOP_END_BEFORE = """        if (!gpu->flush(error)) return false;
    }
    return true;
}
"""
RCD_LOOP_END_AFTER = """        if (!gpu->flush(error)) return false;
        if (!raw03a_highlight.rows(gpu, recovered, recovered_start_plus_one, start, end, error))
            return false;
    }
    if (!raw03a_highlight.finish(error)) return false;
    return true;
}
"""

DEMOSAIC_USE_RCD_BEFORE = """    const bool use_rcd = process_version >= view::ProcessVersion::Linear &&
                         !bayer.half_size && bayer.src_w >= 9 && bayer.src_h >= 9;
"""
DEMOSAIC_USE_RCD_AFTER = """    bool use_rcd = process_version >= view::ProcessVersion::Linear &&
                   !bayer.half_size && bayer.src_w >= 9 && bayer.src_h >= 9;
    const char* raw03a_demosaic_arm = std::getenv("RAW03A_DEMOSAIC");
    if (raw03a_demosaic_arm && *raw03a_demosaic_arm &&
        std::strcmp(raw03a_demosaic_arm, "default") != 0) {
        if (bayer.half_size) { error = "RAW03A_DEMOSAIC requires full size"; return false; }
        if (std::strcmp(raw03a_demosaic_arm, "rcd") == 0) {
            if (bayer.src_w < 9 || bayer.src_h < 9) {
                error = "RAW03A_DEMOSAIC rcd requires at least 9x9"; return false;
            }
            use_rcd = true;
        } else if (std::strcmp(raw03a_demosaic_arm, "malvar") == 0) {
            use_rcd = false;
        } else {
            error = "invalid RAW03A_DEMOSAIC arm";
            return false;
        }
    }
    auto raw03a_flags = gpu->alloc(size_t(bayer.out_w) * bayer.out_h * 4, error);
    if (!raw03a_flags) return false;
"""

DEMOSAIC_RCD_BEFORE = """    if (use_rcd) {
        return dispatch_bayer_rcd(gpu, bayer, p_buf, headroom, out_rgb, error);
    }
"""
DEMOSAIC_RCD_AFTER = """    if (use_rcd) {
        if (!dispatch_bayer_rcd(gpu, bayer, p_buf, headroom, out_rgb, raw03a_flags, error))
            return false;
        return raw03a::dump_demosaic(gpu, out_rgb, raw03a_flags, bayer.src_w, bayer.src_h,
                                     bayer.flip, bayer.cfa_packed, headroom, true,
                                     bayer.half_size, error);
    }
"""

DEMOSAIC_MALVAR_BEFORE = """    return gpu->dispatch("spk_bayer_demosaic",
                         {gpu::Arg::buf(bayer.buf), gpu::Arg::buf(p_buf),
                          gpu::Arg::inline_bytes(meta, 8), gpu::Arg::buf(out_rgb.buf)},
                         pixels, error) &&
           gpu->flush(error);
"""
DEMOSAIC_MALVAR_AFTER = """    if (!gpu->dispatch("spk_bayer_demosaic",
                         {gpu::Arg::buf(bayer.buf), gpu::Arg::buf(p_buf),
                          gpu::Arg::inline_bytes(meta, 8), gpu::Arg::buf(out_rgb.buf),
                          gpu::Arg::buf(raw03a_flags)},
                         pixels, error) ||
        !gpu->flush(error)) return false;
    return raw03a::dump_demosaic(gpu, out_rgb, raw03a_flags, bayer.src_w, bayer.src_h,
                                 bayer.flip, bayer.cfa_packed, headroom, false,
                                 bayer.half_size, error);
"""

PRINT_BEFORE = """        if (!gpu->dispatch("spk_cctf_encode_matrix", {gpu::Arg::buf(source.buf), gpu::Arg::inline_bytes(identity, 9),
                gpu::Arg::inline_bytes(meta, 2), gpu::Arg::buf(print.buf)}, source.pixels(), error) || !gpu->flush(error)) return false;
"""
PRINT_AFTER = PRINT_BEFORE + """        if (!raw03a::dump_image(gpu, print, "print", "\\"kind\\":\\"pv1_prophoto_oetf\\"", error)) return false;
"""

OUTPUT_ARM_BEFORE = """    if (request.export_intent || working_linear) {
        char* text = nullptr;
        // PV1 applied the lightness shoulder during printing. PV2 uses the
        // full delivery transform on the graded print for view and export.
        const char* options = working_linear ? nullptr : "{\\"lightness_compression_active\\":false}";
        if (spk_output_transform(session->engine, "ProPhoto RGB", request.target_space.c_str(), options,
                                 &text, &cmax, &count) != SPK_OK) {
            error = spk_last_error(session->engine); return false;
        }
        bool parsed = Json::parse(text, transform, error); spk_string_free(text);
        if (!parsed) return false;
    } else if (!display_transform("ProPhoto RGB", request.target_space, transform)) return false;
"""
OUTPUT_ARM_AFTER = """    const char* raw03a_output_arm = std::getenv("RAW03A_OUTPUT");
    const bool raw03a_output_override = raw03a_output_arm && *raw03a_output_arm &&
        std::strcmp(raw03a_output_arm, "default") != 0;
    if (raw03a_output_override) {
        if (!no_film || request.proof_long_edge || request.target_space != "sRGB" ||
            request.linear_output || request.cineon ||
            (std::strcmp(raw03a_output_arm, "lc_off") != 0 &&
             std::strcmp(raw03a_output_arm, "lc_on") != 0 &&
             std::strcmp(raw03a_output_arm, "matrix_only") != 0)) {
            error = "invalid RAW03A_OUTPUT arm";
            return false;
        }
    }
    if (request.export_intent || working_linear || raw03a_output_override) {
        char* text = nullptr;
        // PV1 applied the lightness shoulder during printing. PV2 uses the
        // full delivery transform on the graded print for view and export.
        const char* options = working_linear ? nullptr : "{\\"lightness_compression_active\\":false}";
        if (raw03a_output_override) {
            if (std::strcmp(raw03a_output_arm, "lc_off") == 0)
                options = "{\\"lightness_compression_active\\":false}";
            else if (std::strcmp(raw03a_output_arm, "lc_on") == 0)
                options = "{\\"lightness_compression_active\\":true}";
            else
                options = "{\\"algorithm\\":\\"off\\"}";
        }
        if (spk_output_transform(session->engine, "ProPhoto RGB", request.target_space.c_str(), options,
                                 &text, &cmax, &count) != SPK_OK) {
            error = spk_last_error(session->engine); return false;
        }
        bool parsed = Json::parse(text, transform, error); spk_string_free(text);
        if (!parsed) return false;
    } else if (!display_transform("ProPhoto RGB", request.target_space, transform)) return false;
"""


def instrument_engine(text: str) -> str:
    text = once(text, ENGINE_INCLUDE_BEFORE, ENGINE_INCLUDE_AFTER)
    text = once(text, RCD_SIGNATURE_BEFORE, RCD_SIGNATURE_AFTER)
    text = once(text, RCD_LOOP_BEFORE, RCD_LOOP_AFTER)
    text = once(text, RCD_STRIP_BEFORE, RCD_STRIP_AFTER)
    text = once(text, RCD_FINISH_BEFORE, RCD_FINISH_AFTER)
    text = once(text, RCD_LOOP_END_BEFORE, RCD_LOOP_END_AFTER)
    text = once(text, DEMOSAIC_USE_RCD_BEFORE, DEMOSAIC_USE_RCD_AFTER)
    text = once(text, DEMOSAIC_RCD_BEFORE, DEMOSAIC_RCD_AFTER)
    text = once(text, DEMOSAIC_MALVAR_BEFORE, DEMOSAIC_MALVAR_AFTER)
    text = once(text, PRINT_BEFORE, PRINT_AFTER)
    return once(text, OUTPUT_ARM_BEFORE, OUTPUT_ARM_AFTER)


# --------------------------------------------------------------------------
# view_process.cpp: grade, output matrix, gamut map and pack taps.
# --------------------------------------------------------------------------

VIEW_INCLUDE_BEFORE = "#include <stdexcept>\n"
VIEW_INCLUDE_AFTER = "#include <stdexcept>\n#include <atomic>\n#include \"raw03a_gpu_tap.hpp\"\n"

VIEW_GRADE_BEFORE = """        Image current=allocate(gpu,print.w,print.h,error);if(!current.valid())return false;
        {
            auto curves=extended.empty() ? gpu->upload(table.data(),sizeof(table),error)
                                        : gpu->upload(extended.data(),extended.size()*sizeof(float),error);
            if(!curves)return false;
            uint32_t gm[]={uint32_t(print.pixels()),print.w,print.h,di_lut_size};
            std::vector<Arg> grade_args={Arg::buf(print.buf),Arg::inline_bytes(u.data(),u.size()),Arg::buf(curves),Arg::inline_bytes(gm,di_lut?4:3),Arg::buf(current.buf)};
            if(di_lut)grade_args.push_back(Arg::buf(di_lut));
            const char* grade_kernel=working_linear?"spk_view_grade_linear":
                di_lut?"spk_view_grade_di":print.c==3?"spk_view_grade_float":"spk_view_grade";
            if(!gpu->dispatch(grade_kernel,grade_args,print.pixels(),error)||!gpu->node_barrier(error))return false;
            // Args borrow raw pointers; end their scope and release the curve
            // table only after the dispatch that uses them has completed.
        }
"""
VIEW_GRADE_AFTER = """        const char* raw03a_grade_kernel="";
        Image current=allocate(gpu,print.w,print.h,error);if(!current.valid())return false;
        {
            auto curves=extended.empty() ? gpu->upload(table.data(),sizeof(table),error)
                                        : gpu->upload(extended.data(),extended.size()*sizeof(float),error);
            if(!curves)return false;
            const bool raw03a_use_flags=!di_lut&&!working_linear;
            gpu::BufferRef raw03a_grade_flags;
            if(raw03a_use_flags){raw03a_grade_flags=gpu->alloc(size_t(print.pixels())*4,error);if(!raw03a_grade_flags)return false;}
            uint32_t gm[]={uint32_t(print.pixels()),print.w,print.h,di_lut_size};
            std::vector<Arg> grade_args={Arg::buf(print.buf),Arg::inline_bytes(u.data(),u.size()),Arg::buf(curves),Arg::inline_bytes(gm,di_lut?4:3),Arg::buf(current.buf)};
            if(di_lut)grade_args.push_back(Arg::buf(di_lut));
            else if(raw03a_use_flags)grade_args.push_back(Arg::buf(raw03a_grade_flags));
            const char* grade_kernel=working_linear?"spk_view_grade_linear":
                di_lut?"spk_view_grade_di":print.c==3?"spk_view_grade_float":"spk_view_grade";
            raw03a_grade_kernel=grade_kernel;
            if(!gpu->dispatch(grade_kernel,grade_args,print.pixels(),error)||!gpu->node_barrier(error))return false;
            if(raw03a_use_flags){
                std::ostringstream raw03a_fm;
                raw03a_fm << "\\"w\\":" << print.w << ",\\"h\\":" << print.h << ",\\"format\\":\\"u32\\"";
                if(!raw03a::dump_buffer(gpu,raw03a_grade_flags.get(),size_t(print.pixels())*4,
                    "grade_flags","u32",raw03a_fm.str(),error))return false;
            }
            if(!raw03a::dump_image(gpu,current,"grade","",error))return false;
            // Args borrow raw pointers; end their scope and release the curve
            // table only after the dispatch that uses them has completed.
        }
"""

VIEW_CONVERT_HEAD_BEFORE = """        auto stats=gpu->alloc_zeroed(12,error);if(!stats)return false;
        uint32_t encode_mode=4;
        auto convert=[&](const Json& transform,bool compress,bool source_linear = false)->bool {
        const bool identity=transform.at("source_color_space").as_string()==transform.at("target_color_space").as_string();
        const bool apply_gamut=compress&&transform.at("gamut_compress").at("algorithm").as_string()=="cam16ucs";
        encode_mode=4;
"""
VIEW_CONVERT_HEAD_AFTER = """        auto stats=gpu->alloc_zeroed(12,error);if(!stats)return false;
        uint32_t encode_mode=4;
        bool raw03a_identity=false, raw03a_apply_gamut=false, raw03a_source_linear=false;
        std::string raw03a_prepack_stage="grade";
        auto convert=[&](const Json& transform,bool compress,bool source_linear = false)->bool {
        const bool identity=transform.at("source_color_space").as_string()==transform.at("target_color_space").as_string();
        const bool apply_gamut=compress&&transform.at("gamut_compress").at("algorithm").as_string()=="cam16ucs";
        raw03a_identity=identity; raw03a_apply_gamut=apply_gamut; raw03a_source_linear=source_linear;
        encode_mode=4;
"""

VIEW_MATRIX_BEFORE = """            const Json& gc=transform.at("gamut_compress");
"""
VIEW_MATRIX_AFTER = """            if(!identity){if(!raw03a::dump_image(gpu,current,"matrix","",error))return false;raw03a_prepack_stage="matrix";}
            const Json& gc=transform.at("gamut_compress");
"""

VIEW_CAM16_BEFORE = """                if(!gpu->dispatch(req.proof_long_edge?"spk_view_cam16":"spk_cam16ucs_compress",args,count,error)||!gpu->node_barrier(error))return false;
                current=std::move(next);
"""
VIEW_CAM16_AFTER = VIEW_CAM16_BEFORE + """                if(!raw03a::dump_image(gpu,current,"cam16","",error))return false;
                raw03a_prepack_stage="cam16";
"""

VIEW_PACK_META_BEFORE = """        const auto pack_started = Clock::now();
"""
VIEW_PACK_META_AFTER = """        {
            static std::atomic<unsigned> raw03a_calls{0};
            const unsigned raw03a_call=++raw03a_calls;
            const char* raw03a_demosaic_env=std::getenv("RAW03A_DEMOSAIC");
            const char* raw03a_output_env=std::getenv("RAW03A_OUTPUT");
            const std::string raw03a_demosaic_arm=(raw03a_demosaic_env&&*raw03a_demosaic_env)?raw03a_demosaic_env:"default";
            const std::string raw03a_output_arm=(raw03a_output_env&&*raw03a_output_env)?raw03a_output_env:"default";
            auto raw03a_adj=[&](const char* key,double fallback){const Json& v=req.adjustments.at(key);return v.is_number()?v.as_double():fallback;};
            std::ostringstream raw03a_path;
            raw03a_path << std::setprecision(9);
            raw03a_path << "{\\"stage\\":\\"path\\",\\"call\\":" << raw03a_call
                << ",\\"process_version\\":" << static_cast<int>(req.process_version)
                << ",\\"working_linear\\":" << (working_linear?"true":"false")
                << ",\\"export_intent\\":" << (req.export_intent?"true":"false")
                << ",\\"no_film\\":" << (req.no_film?"true":"false")
                << ",\\"rgba16\\":" << (req.rgba16?"true":"false")
                << ",\\"linear_output\\":" << (req.linear_output?"true":"false")
                << ",\\"proof_long_edge\\":" << req.proof_long_edge
                << ",\\"target_space\\":\\"" << req.target_space << "\\""
                << ",\\"source_color_space\\":\\"" << transform.at("source_color_space").as_string() << "\\""
                << ",\\"target_color_space\\":\\"" << transform.at("target_color_space").as_string() << "\\""
                << ",\\"grade_kernel\\":\\"" << raw03a_grade_kernel << "\\""
                << ",\\"matrix_applied\\":" << ((!raw03a_identity)?"true":"false")
                << ",\\"gamut_applied\\":" << (raw03a_apply_gamut?"true":"false")
                << ",\\"source_linear\\":" << (raw03a_source_linear?"true":"false")
                << ",\\"gamut_algorithm\\":\\"" << transform.at("gamut_compress").at("algorithm").as_string() << "\\""
                << ",\\"lightness_compression_active\\":" << (transform.at("gamut_compress").at("lightness_compression_active").as_bool(false)?"true":"false")
                << ",\\"adjustments_enabled\\":" << (req.adjustments.at("enabled").as_bool(true)?"true":"false")
                << ",\\"adjustments\\":{\\"enabled\\":" << (req.adjustments.at("enabled").as_bool(true)?"true":"false")
                << ",\\"exposure\\":" << raw03a_adj("exposure",0.0)
                << ",\\"contrast\\":" << raw03a_adj("contrast",0.0)
                << ",\\"brightness\\":" << raw03a_adj("brightness",0.0)
                << ",\\"highlights\\":" << raw03a_adj("highlights",0.0)
                << ",\\"shadows\\":" << raw03a_adj("shadows",0.0)
                << ",\\"blackPoint\\":" << raw03a_adj("blackPoint",0.0)
                << ",\\"whitePoint\\":" << raw03a_adj("whitePoint",0.0)
                << ",\\"saturation\\":" << raw03a_adj("saturation",0.0)
                << ",\\"temperature\\":" << raw03a_adj("temperature",0.0)
                << ",\\"tint\\":" << raw03a_adj("tint",0.0) << "}"
                << ",\\"demosaic_arm\\":\\"" << raw03a_demosaic_arm << "\\""
                << ",\\"output_arm\\":\\"" << raw03a_output_arm << "\\""
                << ",\\"prepack_stage\\":\\"" << raw03a_prepack_stage << "\\""
                << ",\\"local_layers\\":" << req.local_layers.size()
                << ",\\"look_lut\\":" << (req.look ? "true" : "false")
                << ",\\"geometry_steps\\":" << geometry.steps.size()
                << ",\\"print_w\\":" << print.w << ",\\"print_h\\":" << print.h << ",\\"print_c\\":" << print.c
                << ",\\"w\\":" << w << ",\\"h\\":" << h
                << ",\\"output_channels\\":" << output_channels << ",\\"bits\\":" << bits
                << ",\\"encode_mode\\":" << encode_mode << "}";
            if(!raw03a::write_text("path",raw03a_path.str(),error))return false;
            if(!raw03a::append_receipt(raw03a_path.str(),error))return false;
        }
        const auto pack_started = Clock::now();
"""

VIEW_PACK_BEFORE = """        if(!gpu->flush(error))return false;
        // Only the packed result is needed from here. Drop the final float
"""
VIEW_PACK_AFTER = """        if(!gpu->flush(error))return false;
        if(!raw03a::dump_packed(gpu,packed.get(),bytes,w,h,output_channels,bits,encode_mode,req.target_space,raw03a_prepack_stage,error))return false;
        // Only the packed result is needed from here. Drop the final float
"""


def instrument_view(text: str) -> str:
    text = once(text, VIEW_INCLUDE_BEFORE, VIEW_INCLUDE_AFTER)
    text = once(text, VIEW_GRADE_BEFORE, VIEW_GRADE_AFTER)
    text = once(text, VIEW_CONVERT_HEAD_BEFORE, VIEW_CONVERT_HEAD_AFTER)
    text = once(text, VIEW_MATRIX_BEFORE, VIEW_MATRIX_AFTER)
    text = once(text, VIEW_CAM16_BEFORE, VIEW_CAM16_AFTER)
    text = once(text, VIEW_PACK_META_BEFORE, VIEW_PACK_META_AFTER)
    return once(text, VIEW_PACK_BEFORE, VIEW_PACK_AFTER)


# --------------------------------------------------------------------------
# vulkan_gpu.cpp: binding counts for the flagged kernels.
# --------------------------------------------------------------------------

GPU_KERNEL_COUNTS = (
    ('    {"spk_view_grade", 5, kWorkgroup},', '    {"spk_view_grade", 6, kWorkgroup},'),
    ('    {"spk_view_grade_float", 5, kWorkgroup},', '    {"spk_view_grade_float", 6, kWorkgroup},'),
    ('    {"spk_bayer_demosaic", 4, kWorkgroup},', '    {"spk_bayer_demosaic", 5, kWorkgroup},'),
    ('    {"spk_bayer_rcd_finish", 7, kWorkgroup},', '    {"spk_bayer_rcd_finish", 8, kWorkgroup},'),
    ('    {"spk_bayer_rcd_rgb_strip", 7, kWorkgroup},', '    {"spk_bayer_rcd_rgb_strip", 8, kWorkgroup},'),
)


def instrument_gpu(text: str) -> str:
    for before, after in GPU_KERNEL_COUNTS:
        text = once(text, before, after)
    return text


# --------------------------------------------------------------------------
# Shaders: per-pixel clamp flags only; arithmetic and output stay identical.
# --------------------------------------------------------------------------

DEMOSAIC_FLAG_BINDING_BEFORE = (
    "layout(set = 0, binding = 3, std430) writeonly buffer Output { float value[]; } output_data;\n"
)
DEMOSAIC_FLAG_BINDING_AFTER = DEMOSAIC_FLAG_BINDING_BEFORE + (
    "layout(set = 0, binding = 4, std430) buffer Flags { uint v[]; } raw03a_flags;\n"
)

DEMOSAIC_CAMERA_BEFORE = """    R = headroom ? max(R, 0.0) : clamp(R, 0.0, 1.0);
    G = headroom ? max(G, 0.0) : clamp(G, 0.0, 1.0);
    B = headroom ? max(B, 0.0) : clamp(B, 0.0, 1.0);
"""
DEMOSAIC_CAMERA_AFTER = """    uint r03_f = 0u;
    if (isnan(R) || isnan(G) || isnan(B)) r03_f |= 1u << 18;
    if (R < 0.0) r03_f |= 1u;
    if (G < 0.0) r03_f |= 2u;
    if (B < 0.0) r03_f |= 4u;
    if (R > 1.0) r03_f |= 8u;
    if (G > 1.0) r03_f |= 16u;
    if (B > 1.0) r03_f |= 32u;
    if ((r03_f & 7u) != 0u) r03_f |= 64u;
    if (!headroom && (r03_f & 56u) != 0u) r03_f |= 128u;
""" + DEMOSAIC_CAMERA_BEFORE

DEMOSAIC_MATRIX_BEFORE = """    if (!headroom) {
        o0 = clamp(o0, 0.0, 1.0);
        o1 = clamp(o1, 0.0, 1.0);
        o2 = clamp(o2, 0.0, 1.0);
    }

    output_data.value[3u * idx]      = o0;
"""
DEMOSAIC_MATRIX_AFTER = """    if (isnan(o0) || isnan(o1) || isnan(o2)) r03_f |= 1u << 18;
    if (o0 < 0.0) r03_f |= 1u << 8;
    if (o1 < 0.0) r03_f |= 1u << 9;
    if (o2 < 0.0) r03_f |= 1u << 10;
    if (o0 > 1.0) r03_f |= 1u << 11;
    if (o1 > 1.0) r03_f |= 1u << 12;
    if (o2 > 1.0) r03_f |= 1u << 13;
    if ((r03_f & (7u << 8)) != 0u) r03_f |= 1u << 14;
    if (!headroom && (r03_f & (7u << 11)) != 0u) r03_f |= 1u << 15;
    raw03a_flags.v[idx] = r03_f;

    if (!headroom) {
        o0 = clamp(o0, 0.0, 1.0);
        o1 = clamp(o1, 0.0, 1.0);
        o2 = clamp(o2, 0.0, 1.0);
    }

    output_data.value[3u * idx]      = o0;
"""


def instrument_demosaic_shader(text: str) -> str:
    text = once(text, DEMOSAIC_FLAG_BINDING_BEFORE, DEMOSAIC_FLAG_BINDING_AFTER)
    text = once(text, DEMOSAIC_CAMERA_BEFORE, DEMOSAIC_CAMERA_AFTER)
    return once(text, DEMOSAIC_MATRIX_BEFORE, DEMOSAIC_MATRIX_AFTER)


RCD_FLAG_BINDING_BEFORE = (
    "layout(set = 0, binding = 6, std430) writeonly buffer Output { float values[]; } output_data;\n"
)
RCD_FLAG_BINDING_AFTER = RCD_FLAG_BINDING_BEFORE + (
    "layout(set = 0, binding = 7, std430) buffer Flags { uint values[]; } raw03a_flags;\n"
)

RCD_CLAMP_BEFORE = """    rgb = max(rgb, vec3(0.0));
    if (meta.headroom == 0u) rgb = min(rgb, vec3(1.0));
    vec3 output_rgb = vec3(output_primary(rgb, 0u), output_primary(rgb, 1u), output_primary(rgb, 2u));
    if (meta.headroom == 0u) output_rgb = clamp(output_rgb, vec3(0.0), vec3(1.0));
"""
RCD_CLAMP_AFTER = """    uint r03_f = 0u;
    if (isnan(rgb.r) || isnan(rgb.g) || isnan(rgb.b)) r03_f |= 1u << 18;
    if (rgb.r < 0.0) r03_f |= 1u;
    if (rgb.g < 0.0) r03_f |= 2u;
    if (rgb.b < 0.0) r03_f |= 4u;
    if (rgb.r > 1.0) r03_f |= 8u;
    if (rgb.g > 1.0) r03_f |= 16u;
    if (rgb.b > 1.0) r03_f |= 32u;
    if ((r03_f & 7u) != 0u) r03_f |= 64u;
    if (meta.headroom == 0u && (r03_f & 56u) != 0u) r03_f |= 128u;
    rgb = max(rgb, vec3(0.0));
    if (meta.headroom == 0u) rgb = min(rgb, vec3(1.0));
    vec3 output_rgb = vec3(output_primary(rgb, 0u), output_primary(rgb, 1u), output_primary(rgb, 2u));
    if (isnan(output_rgb.r) || isnan(output_rgb.g) || isnan(output_rgb.b)) r03_f |= 1u << 18;
    if (output_rgb.r < 0.0) r03_f |= 1u << 8;
    if (output_rgb.g < 0.0) r03_f |= 1u << 9;
    if (output_rgb.b < 0.0) r03_f |= 1u << 10;
    if (output_rgb.r > 1.0) r03_f |= 1u << 11;
    if (output_rgb.g > 1.0) r03_f |= 1u << 12;
    if (output_rgb.b > 1.0) r03_f |= 1u << 13;
    if ((r03_f & (7u << 8)) != 0u) r03_f |= 1u << 14;
    if (meta.headroom == 0u && (r03_f & (7u << 11)) != 0u) r03_f |= 1u << 15;
    {
        uint r03_slot = channel(p);
        float r03_white = params.values[18u + r03_slot];
        uint r03_index = uint(p.y) * meta.width + uint(p.x);
        uint r03_raw = (bayer.values[r03_index >> 1u] >> (16u * (r03_index & 1u))) & 65535u;
        if (float(r03_raw) >= r03_white) {
            r03_f |= 1u << 17;
            float r03_base = max(float(r03_raw) - params.values[r03_slot], 0.0) * params.values[4u + r03_slot];
            if (meta.recovered_start_plus_one != 0u && signal(p) > r03_base + 1e-7) r03_f |= 1u << 16;
        }
    }
    if (meta.headroom == 0u) output_rgb = clamp(output_rgb, vec3(0.0), vec3(1.0));
    {
        uvec2 r03_pixel = uvec2(p);
        if ((meta.flip & 1u) != 0u) r03_pixel.x = meta.width - 1u - r03_pixel.x;
        if ((meta.flip & 2u) != 0u) r03_pixel.y = meta.height - 1u - r03_pixel.y;
        if ((meta.flip & 4u) != 0u) r03_pixel = r03_pixel.yx;
        raw03a_flags.values[r03_pixel.y * meta.output_width + r03_pixel.x] = r03_f;
    }
"""


def instrument_rcd_shader(text: str) -> str:
    text = once(text, RCD_FLAG_BINDING_BEFORE, RCD_FLAG_BINDING_AFTER)
    return once(text, RCD_CLAMP_BEFORE, RCD_CLAMP_AFTER)


GRADE_FLAG_BINDING_BEFORE = (
    "layout(binding=4,std430) writeonly buffer Output { float v[]; } dst;\n"
)
GRADE_FLAG_BINDING_AFTER = GRADE_FLAG_BINDING_BEFORE + """#ifndef SPK_DI_VIEW
layout(binding=5,std430) buffer Flags { uint v[]; } raw03a_flags;
#endif
"""

GRADE_CLAMP_BEFORE = """    c=floor(clamp(c,0.0,1.0)*65535.0+0.5)/65535.0;
    dst.v[3u*i]=c.r; dst.v[3u*i+1u]=c.g; dst.v[3u*i+2u]=c.b;
"""
GRADE_CLAMP_AFTER = """#ifndef SPK_DI_VIEW
    uint r03_f=0u;
    if(isnan(c.r)||isnan(c.g)||isnan(c.b)) r03_f|=1u<<12;
    if(c.r<0.0) r03_f|=1u;
    if(c.g<0.0) r03_f|=2u;
    if(c.b<0.0) r03_f|=4u;
    if(c.r>1.0) r03_f|=1u<<3;
    if(c.g>1.0) r03_f|=1u<<4;
    if(c.b>1.0) r03_f|=1u<<5;
    if((r03_f&7u)!=0u) r03_f|=1u<<6;
    if((r03_f&(7u<<3))!=0u) r03_f|=1u<<7;
    r03_f|=1u<<8;
#endif
    c=floor(clamp(c,0.0,1.0)*65535.0+0.5)/65535.0;
#ifndef SPK_DI_VIEW
    if(c.r==0.0||c.g==0.0||c.b==0.0) r03_f|=1u<<9;
    if(c.r==0.0&&c.g==0.0&&c.b==0.0) r03_f|=1u<<10;
    if(c.r==1.0||c.g==1.0||c.b==1.0) r03_f|=1u<<11;
    raw03a_flags.v[i]=r03_f;
#endif
    dst.v[3u*i]=c.r; dst.v[3u*i+1u]=c.g; dst.v[3u*i+2u]=c.b;
"""


def instrument_grade_shader(text: str) -> str:
    text = once(text, GRADE_FLAG_BINDING_BEFORE, GRADE_FLAG_BINDING_AFTER)
    return once(text, GRADE_CLAMP_BEFORE, GRADE_CLAMP_AFTER)


INSTRUMENTERS = {
    "engine/src/io/raw_decoder.cpp": instrument_raw_decoder,
    "engine/src/pipeline/engine.cpp": instrument_engine,
    "engine/src/pipeline/view_process.cpp": instrument_view,
    "engine/src/gpu/vulkan_gpu.cpp": instrument_gpu,
    "engine/src/shaders/vulkan/spk_bayer_demosaic.comp": instrument_demosaic_shader,
    "engine/src/shaders/vulkan/spk_bayer_rcd.comp": instrument_rcd_shader,
    "engine/src/shaders/vulkan/spk_view_grade_body.glsl": instrument_grade_shader,
}


def _heap_probe():
    path = HERE.parent / "raw01d_probe" / "heap_probe.py"
    spec = importlib.util.spec_from_file_location("raw03a_heap_probe", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def instrument_sources(sources: dict[str, str], *, rheap: bool = True) -> dict[str, str]:
    """Pure in-memory transform used by tests and by the tree writer."""
    if set(sources) != set(INSTRUMENTERS):
        raise ValueError("unexpected research source set")
    out = {}
    for name, transform in INSTRUMENTERS.items():
        out[name] = transform(sources[name])
    if rheap:
        heap = _heap_probe()
        gpu = heap.bounded(out["engine/src/gpu/vulkan_gpu.cpp"])
        gpu, engine = heap.ledger(gpu, out["engine/src/pipeline/engine.cpp"])
        out["engine/src/gpu/vulkan_gpu.cpp"] = gpu
        out["engine/src/pipeline/engine.cpp"] = engine
    return out


def bounded_only_sources(sources: dict[str, str]) -> dict[str, str]:
    """Same baseline with only RAW01D R-HEAP bounded; no probe and no ledger."""
    key = "engine/src/gpu/vulkan_gpu.cpp"
    if set(sources) != {key}:
        raise ValueError("unexpected bounded-only source set")
    if "pHeapSizeLimit" in sources[key]:
        raise ValueError("target is already bounded")
    return {key: _heap_probe().bounded(sources[key])}


def _is_reparse(st) -> bool:
    return bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT) or stat.S_ISLNK(st.st_mode)


def _reject_reparse_ancestors(path: Path) -> None:
    absolute = Path(os.path.abspath(str(path)))
    parts = absolute.parts
    current = Path(parts[0])
    for part in parts[1:]:
        current = current / part
        try:
            st = os.lstat(current)
        except FileNotFoundError:
            continue
        if _is_reparse(st):
            raise ValueError(f"refusing reparse-point path component: {current.name}")
    if hasattr(os.path, "isjunction") and os.path.isjunction(absolute):
        raise ValueError("refusing junction target")


def _reject_git_worktree(path: Path) -> None:
    absolute = Path(os.path.abspath(str(path)))
    for current in (absolute, *absolute.parents):
        if os.path.lexists(current / ".git"):
            raise ValueError("refusing git worktree or a copy inside one")


def _preflight_target(fresh: Path, *, bounded_only: bool) -> tuple[Path, tuple[str, ...]]:
    raw = Path(os.path.abspath(str(fresh)))
    _reject_reparse_ancestors(raw)
    _reject_git_worktree(raw)
    if not (raw / "engine/src").is_dir():
        raise ValueError("target is not a ClearRoll source tree")
    if REPO_ROOT is not None and raw.resolve() == REPO_ROOT.resolve():
        raise ValueError("refusing to instrument the repository worktree itself")
    for dest in HEADERS:
        if os.path.lexists(raw / dest):
            raise ValueError(f"target already has probe header: {dest}")
    rels = ("engine/src/gpu/vulkan_gpu.cpp",) if bounded_only else SOURCES
    for rel in rels:
        path = raw / rel
        _reject_reparse_ancestors(path)
        if not os.path.lexists(path):
            raise ValueError(f"target is missing {rel}")
        st = os.lstat(path)
        if _is_reparse(st) or not stat.S_ISREG(st.st_mode):
            raise ValueError(f"target source is not a regular file: {rel}")
        if getattr(st, "st_nlink", 1) > 1:
            raise ValueError(f"target source has multiple hard links: {rel}")
    return raw, rels


def apply_to_tree(fresh: Path, *, bounded_only: bool = False) -> list[str]:
    fresh, rels = _preflight_target(fresh, bounded_only=bounded_only)
    if bounded_only:
        key = rels[0]
        text = (fresh / key).read_text(encoding="utf-8")
        modified = bounded_only_sources({key: text})[key]
        (fresh / key).write_text(modified, encoding="utf-8", newline="\n")
        return [key]
    texts = {rel: (fresh / rel).read_text(encoding="utf-8") for rel in rels}
    for rel, text in texts.items():
        if "raw03a::" in text or "raw03a_flags" in text:
            raise ValueError(f"target is already instrumented: {rel}")
    modified = instrument_sources(texts)
    for rel, text in modified.items():
        if text == texts[rel]:
            raise ValueError(f"instrumentation did not apply to {rel}")
    headers = {dest: (HERE / name).read_text(encoding="utf-8") for dest, name in HEADERS.items()}
    for dest, header in headers.items():
        (fresh / dest).write_text(header, encoding="utf-8", newline="\n")
    for rel, text in modified.items():
        (fresh / rel).write_text(text, encoding="utf-8", newline="\n")
    return [*HEADERS, *SOURCES]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fresh_tree", type=Path)
    parser.add_argument("--bounded-only", action="store_true",
                        help="apply only RAW01D R-HEAP bounded for the no-probe control")
    args = parser.parse_args()
    written = apply_to_tree(args.fresh_tree, bounded_only=args.bounded_only)
    for rel in written:
        print(f"instrumented {rel}")


if __name__ == "__main__":
    main()
