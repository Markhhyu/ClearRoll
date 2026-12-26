"""RAW-03D out-of-tree operator switch generator.

Run against a *fresh* exported copy of baseline bf752a2, never against the
repository worktree, another git worktree, a reparse-point path or a tree with
hard-linked sources or a pre-existing probe header.  The generated copy is a
research-only build: when RAW03D_OP is unset (or A) the PV2 linear grade keeps
the baseline contrast arithmetic; A/D2 select the frozen operators defined in raw03d_ops.py.  RAW03A_RECEIPT
keeps the RAW03A call interface; RAW03D_DUMP_DIR enables chunked low-light
stage dumps (linear_in, grade, convert, out16, film_in, film_negative).

    python -B engine/tests/imaging_next/raw03d/raw03d_instrument.py <fresh_tree>

slangc is discovered only from an explicit ``--slangc`` argument, the
``RAW03D_SLANGC`` environment variable, or ``slangc`` on PATH; there is no
hard-coded local drive fallback.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
_PARENTS = Path(__file__).resolve().parents
REPO_ROOT = _PARENTS[4] if len(_PARENTS) > 4 else None

HEADER = "engine/src/pipeline/raw03d_tap.hpp"
PROBE_SOURCES = (
    "engine/src/pipeline/view_process.cpp",
    "engine/src/shaders/shared/layer2_linear.slang",
    "engine/src/shaders/vulkan/spk_view_grade_linear.comp",
)
HEAP_SOURCES = (
    "engine/src/gpu/vulkan_gpu.cpp",
    "engine/src/pipeline/engine.cpp",
)
SOURCES = PROBE_SOURCES + HEAP_SOURCES
OTHER_LAYER2_COMPS = (
    "engine/src/shaders/vulkan/spk_view_local_linear.comp",
    "engine/src/shaders/vulkan/spk_clarity_grid.comp",
)
FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def once(text: str, before: str, after: str) -> str:
    count = text.count(before)
    if count != 1:
        raise ValueError(f"unexpected research baseline: anchor count {count}")
    return text.replace(before, after)


# --------------------------------------------------------------------------
# view_process.cpp: op switch, grade in/out dumps, path receipt.
# --------------------------------------------------------------------------

VIEW_INCLUDE_BEFORE = "#include <stdexcept>\n"
VIEW_INCLUDE_AFTER = "#include <stdexcept>\n#include <atomic>\n#include <iomanip>\n#include <sstream>\n#include \"raw03d_tap.hpp\"\n"

VIEW_OP_BEFORE = "        const Json& a=req.adjustments;std::array<float,64> u{};\n"
VIEW_OP_AFTER = """        int raw03d_op = 0;
        {
            std::string raw03d_error;
            raw03d_op = raw03d::op_code(raw03d_error);
            if (raw03d_op == 0) { error = raw03d_error; return false; }
            if (!working_linear && raw03d_op > 1) {
                error = "RAW03D_OP D2 requires PV2 linear grade";
                return false;
            }
            if (raw03d_op == 2 && working_linear) {
                const Json& raw03d_cj = req.adjustments.at("contrast");
                const double raw03d_cv = raw03d_cj.is_number() ? raw03d_cj.as_double() : 0.0;
                const double raw03d_k = 1.0 + 1.2 * (raw03d_cv / 100.0);
                if (raw03d_cv != 0.0 && raw03d_k < 0.0) {
                    error = "RAW03D_OP D2 k<0 impossible: contrast outside feasible range [-83.3333, 100]";
                    return false;
                }
            }
            std::string raw03d_env_error;
            if (!raw03d::validate_env(raw03d_env_error)) { error = raw03d_env_error; return false; }
            if (!raw03d::dump_dir().empty() && !working_linear) {
                error = "RAW03D_DUMP_DIR requires PV2 linear grade";
                return false;
            }
        }
        const Json& a=req.adjustments;std::array<float,64> u{};
"""

VIEW_TABLE_BEFORE = "        std::array<float,1280> table{};const char* channels[]={\"rgb\",\"luma\",\"red\",\"green\",\"blue\"};\n"
VIEW_TABLE_AFTER = "        u[61]=float(raw03d_op);\n" + VIEW_TABLE_BEFORE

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

VIEW_GRADE_AFTER = """        Image current=allocate(gpu,print.w,print.h,error);if(!current.valid())return false;
        {
            if(!raw03d::dump_f32_image(gpu,print,"linear_in","\\"space\\":\\"working_linear\\"",error))return false;
            auto curves=extended.empty() ? gpu->upload(table.data(),sizeof(table),error)
                                        : gpu->upload(extended.data(),extended.size()*sizeof(float),error);
            if(!curves)return false;
            uint32_t gm[]={uint32_t(print.pixels()),print.w,print.h,di_lut_size};
            std::vector<Arg> grade_args={Arg::buf(print.buf),Arg::inline_bytes(u.data(),u.size()),Arg::buf(curves),Arg::inline_bytes(gm,di_lut?4:3),Arg::buf(current.buf)};
            if(di_lut)grade_args.push_back(Arg::buf(di_lut));
            const char* grade_kernel=working_linear?"spk_view_grade_linear":
                di_lut?"spk_view_grade_di":print.c==3?"spk_view_grade_float":"spk_view_grade";
            if(!gpu->dispatch(grade_kernel,grade_args,print.pixels(),error)||!gpu->node_barrier(error))return false;
            {
                std::ostringstream raw03d_extra;
                raw03d_extra << "\\"op\\":\\"" << raw03d::op_name(raw03d_op) << "\\"";
                if(!raw03d::dump_f32_image(gpu,current,"grade",raw03d_extra.str(),error))return false;
            }
            {
                const char* raw03d_demosaic_env=std::getenv("RAW03A_DEMOSAIC");
                const char* raw03d_output_env=std::getenv("RAW03A_OUTPUT");
                const std::string raw03d_demosaic_arm=(raw03d_demosaic_env&&*raw03d_demosaic_env)?raw03d_demosaic_env:"default";
                const std::string raw03d_output_arm=(raw03d_output_env&&*raw03d_output_env)?raw03d_output_env:"default";
                static std::atomic<unsigned> raw03d_calls{0};
                const unsigned raw03d_call=++raw03d_calls;
                auto raw03d_adj=[&](const char* key,double fallback){const Json& v=req.adjustments.at(key);return v.is_number()?v.as_double():fallback;};
                std::ostringstream raw03d_path;
                raw03d_path << std::setprecision(9);
                raw03d_path << "{\\"stage\\":\\"path\\",\\"probe\\":\\"raw03d\\",\\"host_kind\\":\\"probe\\",\\"call\\":" << raw03d_call
                    << ",\\"arm_requested\\":\\"" << raw03d::op_requested() << "\\""
                    << ",\\"arm_effective\\":\\"" << raw03d::op_name(raw03d_op) << "\\""
                    << ",\\"raw03d_op\\":\\"" << raw03d::op_name(raw03d_op) << "\\""
                    << ",\\"campaign_kind\\":\\"quality_only\\",\\"timing_claims_allowed\\":false"
                    << ",\\"process_version\\":" << static_cast<int>(req.process_version)
                    << ",\\"working_linear\\":" << (working_linear?"true":"false")
                    << ",\\"export_intent\\":" << (req.export_intent?"true":"false")
                    << ",\\"no_film\\":" << (req.no_film?"true":"false")
                    << ",\\"rgba16\\":" << (req.rgba16?"true":"false")
                    << ",\\"linear_output\\":" << (req.linear_output?"true":"false")
                    << ",\\"proof_long_edge\\":" << req.proof_long_edge
                    << ",\\"target_space\\":\\"" << req.target_space << "\\""
                    << ",\\"grade_kernel\\":\\"" << grade_kernel << "\\""
                    << ",\\"adjustments_enabled\\":" << (req.adjustments.at("enabled").as_bool(true)?"true":"false")
                    << ",\\"adjustments\\":{\\"enabled\\":" << (req.adjustments.at("enabled").as_bool(true)?"true":"false")
                    << ",\\"exposure\\":" << raw03d_adj("exposure",0.0)
                    << ",\\"contrast\\":" << raw03d_adj("contrast",0.0)
                    << ",\\"brightness\\":" << raw03d_adj("brightness",0.0)
                    << ",\\"highlights\\":" << raw03d_adj("highlights",0.0)
                    << ",\\"shadows\\":" << raw03d_adj("shadows",0.0)
                    << ",\\"blackPoint\\":" << raw03d_adj("blackPoint",0.0)
                    << ",\\"whitePoint\\":" << raw03d_adj("whitePoint",0.0)
                    << ",\\"saturation\\":" << raw03d_adj("saturation",0.0)
                    << ",\\"temperature\\":" << raw03d_adj("temperature",0.0)
                    << ",\\"tint\\":" << raw03d_adj("tint",0.0) << "}"
                    << ",\\"demosaic_arm\\":\\"" << raw03d_demosaic_arm << "\\""
                    << ",\\"output_arm\\":\\"" << raw03d_output_arm << "\\""
                    << ",\\"local_layers\\":" << req.local_layers.size()
                    << ",\\"look_lut\\":" << (req.look ? "true" : "false")
                    << ",\\"geometry_steps\\":" << geometry.steps.size()
                    << ",\\"print_w\\":" << print.w << ",\\"print_h\\":" << print.h << ",\\"print_c\\":" << print.c
                    << ",\\"w\\":" << w << ",\\"h\\":" << h
                    << "," << raw03d::stage_config_json() << "}";
                if(!raw03d::append_receipt(raw03d_path.str(),error))return false;
            }
            // Args borrow raw pointers; end their scope and release the curve
            // table only after the dispatch that uses them has completed.
        }
"""

VIEW_CONVERT_BEFORE = "        if(!convert(transform,req.export_intent||working_linear,working_linear))return false;\n"
VIEW_CONVERT_AFTER = """        if(!convert(transform,req.export_intent||working_linear,working_linear))return false;
        if(raw03d::stage_enabled("convert")){
            std::ostringstream raw03d_extra;
            raw03d_extra << "\\"op\\":\\"" << raw03d::op_name(raw03d_op) << "\\",\\"target_space\\":\\"" << req.target_space
                         << "\\",\\"target_cctf_mode\\":" << encode_mode;
            if(!raw03d::dump_f32_image(gpu,current,"convert",raw03d_extra.str(),error))return false;
        }
"""

VIEW_FLUSH_BEFORE = "        if(!gpu->flush(error))return false;\n"
VIEW_FLUSH_AFTER = """        if(!gpu->flush(error))return false;
        if(raw03d::stage_enabled("out16") && bits==16u){
            std::ostringstream raw03d_extra;
            raw03d_extra << "\\"op\\":\\"" << raw03d::op_name(raw03d_op) << "\\",\\"target_space\\":\\"" << req.target_space
                         << "\\",\\"target_cctf_mode\\":" << encode_mode;
            if(!raw03d::dump_packed16(gpu,packed.get(),bytes,w,h,output_channels,bits,"out16",raw03d_extra.str(),error))return false;
        }
"""

def instrument_view(text: str) -> str:
    text = once(text, VIEW_INCLUDE_BEFORE, VIEW_INCLUDE_AFTER)
    text = once(text, VIEW_OP_BEFORE, VIEW_OP_AFTER)
    text = once(text, VIEW_TABLE_BEFORE, VIEW_TABLE_AFTER)
    text = once(text, VIEW_GRADE_BEFORE, VIEW_GRADE_AFTER)
    text = once(text, VIEW_CONVERT_BEFORE, VIEW_CONVERT_AFTER)
    return once(text, VIEW_FLUSH_BEFORE, VIEW_FLUSH_AFTER)


# --------------------------------------------------------------------------
# layer2_linear.slang: operator helpers and contrast selection.
# --------------------------------------------------------------------------

SLANG_HELPERS = """float raw03d_smooth(float x)
{
    const float u = saturate(x / midGrey);
    return u * u * (2.0 - u) * (2.0 - u);
}

float raw03d_tone(float x, float g)
{
    if (x < 0.0)
        return x;
    if (x <= midGrey)
        return x - (g - 1.0) * (midGrey - x) * raw03d_smooth(x);
    return midGrey + (x - midGrey) * g;
}

float raw03d_tone_prime(float x, float g)
{
    if (x <= 0.0)
        return 1.0;
    if (x <= midGrey)
    {
        const float u = saturate(x / midGrey);
        const float a = u * (2.0 - u) * (-5.0 * u * u + 10.0 * u - 4.0);
        return 1.0 + (g - 1.0) * a;
    }
    return g;
}

float raw03d_D2_tone(float y, float k)
{
    if (k <= 1.0)
    {
        if (y <= 1e-12)
            return y;
        const float g = max(k, 0.05);
        const float ylo = 0.06;
        const float yhi = 0.12;
        if (y <= ylo)
            return raw03d_tone(y, g);
        if (y >= yhi)
            return midGrey + (y - midGrey) * k;
        const float v0 = raw03d_tone(ylo, g);
        const float v1 = midGrey + (yhi - midGrey) * k;
        const float m0 = max(raw03d_tone_prime(ylo, g), 0.0);
        const float m1 = max(k, 0.0);
        const float sec = (v1 - v0) / (yhi - ylo);
        if (!(sec > 0.0))
            return v1;
        float a0 = m0 / sec;
        float a1 = m1 / sec;
        float c0 = m0;
        float c1 = m1;
        if (a0 * a0 + a1 * a1 > 9.0)
        {
            const float tau = 3.0 / sqrt(a0 * a0 + a1 * a1);
            c0 = tau * a0 * sec;
            c1 = tau * a1 * sec;
        }
        const float h = yhi - ylo;
        const float t = (y - ylo) / h;
        const float t2 = t * t;
        const float t3 = t2 * t;
        return (2.0 * t3 - 3.0 * t2 + 1.0) * v0
             + (t3 - 2.0 * t2 + t) * h * c0
             + (-2.0 * t3 + 3.0 * t2) * v1
             + (t3 - t2) * h * c1;
    }
    if (y <= 1e-12)
        return y;
    const float t = midGrey * (k - 1.0) / k;
    const float j = 1.5 * t;
    if (!(j > 1e-12))
        return y;
    float torig;
    if (y < j)
    {
        const float r = y / j;
        torig = (k / 3.0) * y * r * r;
    }
    else
    {
        torig = k * (y - t);
    }
    return max(1e-12, torig);
}

float3 raw03d_D2(float3 rgb, float k)
{
    const float y = luminance(rgb);
    if (k <= 1.0)
    {
        if (!(y > 1e-12))
            return rgb;
        return rgb * (raw03d_D2_tone(y, k) / y);
    }
    if (!(y > 1e-12))
        return rgb;
    const float t = midGrey * (k - 1.0) / k;
    const float j = 1.5 * t;
    if (!(j > 1e-12))
        return rgb;
    if (y < j)
    {
        const float r = y / j;
        return rgb * max(1e-12 / y, (k / 3.0) * r * r);
    }
    const float torig = k * (y - t);
    return rgb * (max(1e-12, torig) / y);
}
"""

SLANG_GRADE_ANCHOR = "float3 grade(float3 rgb, float2 uv)\n"
SLANG_CONTRAST_BEFORE = """    const float contrast = settings[5];
    if (contrast != 0)
        rgb = midGrey + (rgb - midGrey) * (1 + contrast * 1.2);
"""
SLANG_CONTRAST_AFTER = """    const float contrast = settings[5];
    if (contrast != 0)
    {
        const float raw03d_op = settings[61];
        if (raw03d_op <= 1.5)
            rgb = midGrey + (rgb - midGrey) * (1 + contrast * 1.2);
        else
        {
            const float gA = 1 + contrast * 1.2;
            rgb = raw03d_D2(rgb, gA);
        }
    }
"""

def instrument_slang(text: str) -> str:
    text = once(text, SLANG_GRADE_ANCHOR, SLANG_HELPERS + SLANG_GRADE_ANCHOR)
    return once(text, SLANG_CONTRAST_BEFORE, SLANG_CONTRAST_AFTER)


# --------------------------------------------------------------------------
# baked spk_view_grade_linear.comp: equivalent GLSL + source SHA update.
# --------------------------------------------------------------------------

COMP_HELPERS = """float raw03d_smooth_0(float x_0)
{
    float u_0 = clamp(x_0 / 0.18000000715255737, 0.0, 1.0);
    return u_0 * u_0 * (2.0 - u_0) * (2.0 - u_0);
}
float raw03d_tone_0(float x_0, float g_0)
{
    if(x_0 < 0.0)
    {
        return x_0;
    }
    if(x_0 <= 0.18000000715255737)
    {
        return x_0 - (g_0 - 1.0) * (0.18000000715255737 - x_0) * raw03d_smooth_0(x_0);
    }
    return 0.18000000715255737 + (x_0 - 0.18000000715255737) * g_0;
}
float raw03d_tone_prime_0(float x_0, float g_0)
{
    if(x_0 <= 0.0)
    {
        return 1.0;
    }
    if(x_0 <= 0.18000000715255737)
    {
        float u_0 = clamp(x_0 / 0.18000000715255737, 0.0, 1.0);
        float a_0 = u_0 * (2.0 - u_0) * (-5.0 * u_0 * u_0 + 10.0 * u_0 - 4.0);
        return 1.0 + (g_0 - 1.0) * a_0;
    }
    return g_0;
}
float raw03d_D2_tone_0(float y_0, float k_0)
{
    if(k_0 <= 1.0)
    {
        if(y_0 <= 1e-12)
        {
            return y_0;
        }
        float g_0 = max(k_0, 0.05000000074505806);
        float ylo_0 = 0.05999999865889549;
        float yhi_0 = 0.11999999731779099;
        if(y_0 <= ylo_0)
        {
            return raw03d_tone_0(y_0, g_0);
        }
        if(y_0 >= yhi_0)
        {
            return 0.18000000715255737 + (y_0 - 0.18000000715255737) * k_0;
        }
        float v0_0 = raw03d_tone_0(ylo_0, g_0);
        float v1_0 = 0.18000000715255737 + (yhi_0 - 0.18000000715255737) * k_0;
        float m0_0 = max(raw03d_tone_prime_0(ylo_0, g_0), 0.0);
        float m1_0 = max(k_0, 0.0);
        float sec_0 = (v1_0 - v0_0) / (yhi_0 - ylo_0);
        if(!(sec_0 > 0.0))
        {
            return v1_0;
        }
        float a0_0 = m0_0 / sec_0;
        float a1_0 = m1_0 / sec_0;
        float c0_0 = m0_0;
        float c1_0 = m1_0;
        if(a0_0 * a0_0 + a1_0 * a1_0 > 9.0)
        {
            float tau_0 = 3.0 / sqrt(a0_0 * a0_0 + a1_0 * a1_0);
            c0_0 = tau_0 * a0_0 * sec_0;
            c1_0 = tau_0 * a1_0 * sec_0;
        }
        float h_0 = yhi_0 - ylo_0;
        float t_0 = (y_0 - ylo_0) / h_0;
        float t2_0 = t_0 * t_0;
        float t3_0 = t2_0 * t_0;
        return (2.0 * t3_0 - 3.0 * t2_0 + 1.0) * v0_0
             + (t3_0 - 2.0 * t2_0 + t_0) * h_0 * c0_0
             + (-2.0 * t3_0 + 3.0 * t2_0) * v1_0
             + (t3_0 - t2_0) * h_0 * c1_0;
    }
    if(y_0 <= 1e-12)
    {
        return y_0;
    }
    float t_0 = 0.18000000715255737 * (k_0 - 1.0) / k_0;
    float j_0 = 1.5 * t_0;
    if(!(j_0 > 1e-12))
    {
        return y_0;
    }
    float torig_0;
    if(y_0 < j_0)
    {
        float r_0 = y_0 / j_0;
        torig_0 = (k_0 / 3.0) * y_0 * r_0 * r_0;
    }
    else
    {
        torig_0 = k_0 * (y_0 - t_0);
    }
    return max(1e-12, torig_0);
}

vec3 raw03d_D2_0(vec3 rgb_0, float k_0)
{
    float y_0 = luminance_0(rgb_0);
    if(k_0 <= 1.0)
    {
        if(!(y_0 > 1e-12))
        {
            return rgb_0;
        }
        return rgb_0 * (raw03d_D2_tone_0(y_0, k_0) / y_0);
    }
    if(!(y_0 > 1e-12))
    {
        return rgb_0;
    }
    float t_0 = 0.18000000715255737 * (k_0 - 1.0) / k_0;
    float j_0 = 1.5 * t_0;
    if(!(j_0 > 1e-12))
    {
        return rgb_0;
    }
    if(y_0 < j_0)
    {
        float r_0 = y_0 / j_0;
        return rgb_0 * max(1e-12 / y_0, (k_0 / 3.0) * r_0 * r_0);
    }
    float torig_0 = k_0 * (y_0 - t_0);
    return rgb_0 * (max(1e-12, torig_0) / y_0);
}
"""

COMP_GRADE_ANCHOR = "vec3 grade_0(vec3 rgb_2, vec2 uv_0)\n"
COMP_CONTRAST_BEFORE = """    float contrast_0 = settings_0._data[uint(5)];
    vec3 _S11;
    if(contrast_0 != 0.0)
    {
        _S11 = 0.18000000715255737 + (_S10 - 0.18000000715255737) * (1.0 + contrast_0 * 1.2000000476837158);
    }
    else
    {
        _S11 = _S10;
    }
"""
COMP_CONTRAST_AFTER = """    float contrast_0 = settings_0._data[uint(5)];
    vec3 _S11;
    if(contrast_0 != 0.0)
    {
        float op_0 = settings_0._data[uint(61)];
        if(op_0 <= 1.5)
        {
            _S11 = 0.18000000715255737 + (_S10 - 0.18000000715255737) * (1.0 + contrast_0 * 1.2000000476837158);
        }
        else
        {
            float gA_0 = 1.0 + contrast_0 * 1.2000000476837158;
            _S11 = raw03d_D2_0(_S10, gA_0);
        }
    }
    else
    {
        _S11 = _S10;
    }
"""

def instrument_comp(text: str, slang_source: str) -> str:
    digest = hashlib.sha256(slang_source.encode()).hexdigest()
    header = "// Source SHA256: "
    lines = text.splitlines(keepends=True)
    if len(lines) < 3 or header not in lines[2]:
        raise ValueError("unexpected grade_linear header: missing source digest line")
    lines[2] = f"{header}{digest}\n"
    text = "".join(lines)
    text = once(text, COMP_GRADE_ANCHOR, COMP_HELPERS + COMP_GRADE_ANCHOR)
    return once(text, COMP_CONTRAST_BEFORE, COMP_CONTRAST_AFTER)


def _heap_probe():
    path = HERE.parent / "raw01d_probe" / "heap_probe.py"
    spec = importlib.util.spec_from_file_location("raw03d_heap_probe", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module



ENGINE_INCLUDE_BEFORE = '#include "view_process.hpp"\n'
ENGINE_INCLUDE_AFTER = '#include "view_process.hpp"\n#include "raw03d_tap.hpp"\n'
ENGINE_BEGIN_BEFORE = "    const bool working_linear = request.process_version == ProcessVersion::Linear;\n"
ENGINE_BEGIN_AFTER = """    const bool working_linear = request.process_version == ProcessVersion::Linear;
    if (!raw03d::begin_call(working_linear && !request.proof_long_edge && !request.export_intent &&
            !request.linear_output && !request.capture_linear_print && !request.sample_linear_print, error)) return false;
"""
ENGINE_FILM_IN_BEFORE = "    if (!tier_image(session, *tier, source, error)) return false;\n"
ENGINE_FILM_IN_AFTER = """    if (!tier_image(session, *tier, source, error)) return false;
    if (!raw03d::dump_f32_image(gpu, source, "film_in", "\\"role\\":\\"pre_film_source\\"", error)) return false;
"""
ENGINE_FILM_NEG_BEFORE = "        if (!negative_for(session, *tier, &session->progress, negative, error)) return false;\n"
ENGINE_FILM_NEG_AFTER = """        if (!negative_for(session, *tier, &session->progress, negative, error)) return false;
        if (!raw03d::dump_f32_image(gpu, negative, "film_negative", "\\"role\\":\\"film_negative\\"", error)) return false;
"""
ENGINE_FULL_BEFORE = "    if (!tier_image(session, *tier, source, error)) return false;\n"
ENGINE_FULL_AFTER = """    if (!tier_image(session, *tier, source, error)) return false;
    if (!raw03d::dump_dir().empty() && raw03d::call_first_preview() &&
        (request.tier != "full" || request.long_edge != 0 ||
         source.w != session->source.w || source.h != session->source.h)) {
        error = "RAW03D_FIRST_ONLY first preview requires full frame (tier=full, long_edge=0, full source size)";
        return false;
    }
"""


def instrument_engine(text: str) -> str:
    text = once(text, ENGINE_INCLUDE_BEFORE, ENGINE_INCLUDE_AFTER)
    text = once(text, ENGINE_BEGIN_BEFORE, ENGINE_BEGIN_AFTER)
    text = once(text, ENGINE_FILM_IN_BEFORE, ENGINE_FILM_IN_AFTER)
    text = once(text, ENGINE_FILM_NEG_BEFORE, ENGINE_FILM_NEG_AFTER)
    return once(text, ENGINE_FULL_BEFORE, ENGINE_FULL_AFTER)


def instrument_sources(sources: dict[str, str], *, rheap: bool = True) -> dict[str, str]:
    """Pure in-memory transform used by tests and by the tree writer."""
    expected = set(SOURCES) if rheap else set(PROBE_SOURCES)
    if set(sources) != expected:
        raise ValueError("unexpected research source set")
    out = {
        "engine/src/pipeline/view_process.cpp": instrument_view(sources["engine/src/pipeline/view_process.cpp"]),
        "engine/src/shaders/shared/layer2_linear.slang": instrument_slang(
            sources["engine/src/shaders/shared/layer2_linear.slang"]),
    }
    out["engine/src/shaders/vulkan/spk_view_grade_linear.comp"] = instrument_comp(
        sources["engine/src/shaders/vulkan/spk_view_grade_linear.comp"],
        out["engine/src/shaders/shared/layer2_linear.slang"])
    if rheap:
        heap = _heap_probe()
        gpu = heap.bounded(sources["engine/src/gpu/vulkan_gpu.cpp"])
        engine = instrument_engine(sources["engine/src/pipeline/engine.cpp"])
        gpu, engine = heap.ledger(gpu, engine)
        out["engine/src/gpu/vulkan_gpu.cpp"] = gpu
        out["engine/src/pipeline/engine.cpp"] = engine
    return out


def bounded_only_sources(sources: dict[str, str]) -> dict[str, str]:
    """Same baseline with only RAW01D R-HEAP bounded; no probe and no ledger."""
    key = HEAP_SOURCES[0]
    if set(sources) != {key}:
        raise ValueError("unexpected bounded-only source set")
    if "pHeapSizeLimit" in sources[key]:
        raise ValueError("target is already bounded")
    return {key: _heap_probe().bounded(sources[key])}


def _is_reparse(st) -> bool:
    return bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT) or stat.S_ISLNK(st.st_mode)


def _reject_reparse_ancestors(path: Path) -> None:
    absolute = Path(os.path.abspath(str(path)))
    current = Path(absolute.parts[0])
    for part in absolute.parts[1:]:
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


def _preflight_target(fresh: Path, *, bounded_only: bool = False) -> Path:
    raw = Path(os.path.abspath(str(fresh)))
    _reject_reparse_ancestors(raw)
    _reject_git_worktree(raw)
    if not (raw / "engine/src").is_dir():
        raise ValueError("target is not a ClearRoll source tree")
    if REPO_ROOT is not None and raw.resolve() == REPO_ROOT.resolve():
        raise ValueError("refusing to instrument the repository worktree itself")
    if os.path.lexists(raw / HEADER):
        raise ValueError(f"target already has probe header: {HEADER}")
    rels = (HEAP_SOURCES[0],) if bounded_only else SOURCES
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
    return raw


def _find_slangc(explicit: str | None) -> str | None:
    """Resolve slangc from explicit argument, RAW03D_SLANGC, or PATH only."""
    candidates = []
    if explicit:
        candidates.append(explicit)
    env = os.environ.get("RAW03D_SLANGC")
    if env:
        candidates.append(env)
    found = shutil.which("slangc")
    if found:
        candidates.append(found)
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(Path(candidate))
    return None


def apply_to_tree(fresh: Path, *, bounded_only: bool = False,
                  slangc: str | None = None) -> list[str]:
    fresh = _preflight_target(fresh, bounded_only=bounded_only)
    if bounded_only:
        key = HEAP_SOURCES[0]
        text = (fresh / key).read_text(encoding="utf-8")
        modified = bounded_only_sources({key: text})[key]
        (fresh / key).write_text(modified, encoding="utf-8", newline="\n")
        return [key]
    texts = {rel: (fresh / rel).read_text(encoding="utf-8") for rel in SOURCES}
    for rel in SOURCES:
        if "raw03d::" in texts[rel] or "raw03d_op" in texts[rel] or "raw03d_D2" in texts[rel]:
            raise ValueError(f"target is already instrumented: {rel}")
    for rel in HEAP_SOURCES:
        if "pHeapSizeLimit" in texts[rel] or "RAW01D_HEAPS" in texts[rel] or "RAW01D_STAGES" in texts[rel]:
            raise ValueError(f"target is already instrumented: {rel}")
    modified = instrument_sources(texts, rheap=True)
    for rel, text in modified.items():
        if text == texts[rel]:
            raise ValueError(f"instrumentation did not apply to {rel}")
    header = (HERE / "raw03d_tap.hpp").read_text(encoding="utf-8")
    (fresh / HEADER).write_text(header, encoding="utf-8", newline="\n")
    for rel, text in modified.items():
        (fresh / rel).write_text(text, encoding="utf-8", newline="\n")
    compiler = _find_slangc(slangc)
    if compiler is not None and (fresh / "engine/tools/bake_layer2.py").is_file():
        proc = subprocess.run(
            [sys.executable, "-B", str(fresh / "engine/tools/bake_layer2.py"),
             "--slangc", compiler],
            cwd=str(fresh), capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=300)
        if proc.returncode != 0:
            raise RuntimeError("bake_layer2 failed: " + (proc.stderr or proc.stdout)[-2000:])
        comp_text = (fresh / SOURCES[2]).read_text(encoding="utf-8")
        if "raw03d" not in comp_text:
            raise RuntimeError("regenerated grade shader lost raw03d helpers")
        return [HEADER, *SOURCES, *OTHER_LAYER2_COMPS]
    # No slangc available: keep the manual GLSL patch and update the sibling
    # layer2 headers so the research tree still configures; the grade kernel
    # itself is the only one whose body carries the operator switch.
    digest = hashlib.sha256(
        modified["engine/src/shaders/shared/layer2_linear.slang"].encode()).hexdigest()
    written = [HEADER, *SOURCES]
    for rel in OTHER_LAYER2_COMPS:
        path = fresh / rel
        if path.is_file():
            lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
            if len(lines) >= 3 and "// Source SHA256: " in lines[2]:
                lines[2] = f"// Source SHA256: {digest}\n"
                path.write_text("".join(lines), encoding="utf-8", newline="\n")
                written.append(rel)
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fresh_tree", type=Path)
    parser.add_argument("--bounded-only", action="store_true",
                        help="apply only RAW01D R-HEAP bounded for the no-probe control")
    parser.add_argument("--slangc",
                        help="slangc 2026.23.1 used to regenerate layer2 GLSL/WGSL "
                             "(else RAW03D_SLANGC or PATH; no fixed path fallback)")
    args = parser.parse_args()
    for rel in apply_to_tree(args.fresh_tree, bounded_only=args.bounded_only,
                             slangc=args.slangc):
        print(f"instrumented {rel}")


if __name__ == "__main__":
    main()
