"""RAW-03B out-of-tree operator switch generator.

Run against a *fresh* exported copy of baseline bf752a2, never against the
repository worktree, another git worktree, a reparse-point path or a tree with
hard-linked sources or a pre-existing probe header.  The generated copy is a
research-only build: when RAW03B_OP is unset (or A) the PV2 linear grade keeps
the baseline contrast arithmetic; B/C/D select the alternative operators
defined in raw03b_ops.py.  RAW03A_STAGE_DIR / RAW03A_RECEIPT keep the RAW03A
call interface and additionally dump grade_in.f32, grade.f32 and path.json.

    python -B engine/tests/imaging_next/raw03b/raw03b_instrument.py <fresh_tree>

slangc is discovered only from an explicit ``--slangc`` argument, the
``RAW03B_SLANGC`` environment variable, or ``slangc`` on PATH; there is no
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

HEADER = "engine/src/pipeline/raw03b_tap.hpp"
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
VIEW_INCLUDE_AFTER = "#include <stdexcept>\n#include <atomic>\n#include <iomanip>\n#include <sstream>\n#include \"raw03b_tap.hpp\"\n"

VIEW_OP_BEFORE = "        const Json& a=req.adjustments;std::array<float,64> u{};\n"
VIEW_OP_AFTER = """        int raw03b_op = 0;
        {
            std::string raw03b_error;
            raw03b_op = raw03b::op_code(raw03b_error);
            if (raw03b_op == 0) { error = raw03b_error; return false; }
            if (!working_linear && raw03b_op > 1) {
                error = "RAW03B_OP B/C/D requires PV2 linear grade";
                return false;
            }
        }
        const Json& a=req.adjustments;std::array<float,64> u{};
"""

VIEW_TABLE_BEFORE = "        std::array<float,1280> table{};const char* channels[]={\"rgb\",\"luma\",\"red\",\"green\",\"blue\"};\n"
VIEW_TABLE_AFTER = "        u[61]=float(raw03b_op);\n" + VIEW_TABLE_BEFORE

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
            auto curves=extended.empty() ? gpu->upload(table.data(),sizeof(table),error)
                                        : gpu->upload(extended.data(),extended.size()*sizeof(float),error);
            if(!curves)return false;
            uint32_t gm[]={uint32_t(print.pixels()),print.w,print.h,di_lut_size};
            std::vector<Arg> grade_args={Arg::buf(print.buf),Arg::inline_bytes(u.data(),u.size()),Arg::buf(curves),Arg::inline_bytes(gm,di_lut?4:3),Arg::buf(current.buf)};
            if(di_lut)grade_args.push_back(Arg::buf(di_lut));
            const char* grade_kernel=working_linear?"spk_view_grade_linear":
                di_lut?"spk_view_grade_di":print.c==3?"spk_view_grade_float":"spk_view_grade";
            {
                std::ostringstream raw03b_extra;
                raw03b_extra << "\\"op\\":\\"" << raw03b::op_name(raw03b_op) << "\\"";
                if(!raw03b::dump_image(gpu,print,"grade_in",raw03b_extra.str(),error))return false;
            }
            if(!gpu->dispatch(grade_kernel,grade_args,print.pixels(),error)||!gpu->node_barrier(error))return false;
            {
                std::ostringstream raw03b_extra;
                raw03b_extra << "\\"op\\":\\"" << raw03b::op_name(raw03b_op) << "\\"";
                if(!raw03b::dump_image(gpu,current,"grade",raw03b_extra.str(),error))return false;
            }
            {
                const char* raw03b_demosaic_env=std::getenv("RAW03A_DEMOSAIC");
                const char* raw03b_output_env=std::getenv("RAW03A_OUTPUT");
                const std::string raw03b_demosaic_arm=(raw03b_demosaic_env&&*raw03b_demosaic_env)?raw03b_demosaic_env:"default";
                const std::string raw03b_output_arm=(raw03b_output_env&&*raw03b_output_env)?raw03b_output_env:"default";
                static std::atomic<unsigned> raw03b_calls{0};
                const unsigned raw03b_call=++raw03b_calls;
                auto raw03b_adj=[&](const char* key,double fallback){const Json& v=req.adjustments.at(key);return v.is_number()?v.as_double():fallback;};
                std::ostringstream raw03b_path;
                raw03b_path << std::setprecision(9);
                raw03b_path << "{\\"stage\\":\\"path\\",\\"probe\\":\\"raw03b\\",\\"host_kind\\":\\"probe\\",\\"call\\":" << raw03b_call
                    << ",\\"arm_requested\\":\\"" << raw03b::op_requested() << "\\""
                    << ",\\"arm_effective\\":\\"" << raw03b::op_name(raw03b_op) << "\\""
                    << ",\\"raw03b_op\\":\\"" << raw03b::op_name(raw03b_op) << "\\""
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
                    << ",\\"exposure\\":" << raw03b_adj("exposure",0.0)
                    << ",\\"contrast\\":" << raw03b_adj("contrast",0.0)
                    << ",\\"brightness\\":" << raw03b_adj("brightness",0.0)
                    << ",\\"highlights\\":" << raw03b_adj("highlights",0.0)
                    << ",\\"shadows\\":" << raw03b_adj("shadows",0.0)
                    << ",\\"blackPoint\\":" << raw03b_adj("blackPoint",0.0)
                    << ",\\"whitePoint\\":" << raw03b_adj("whitePoint",0.0)
                    << ",\\"saturation\\":" << raw03b_adj("saturation",0.0)
                    << ",\\"temperature\\":" << raw03b_adj("temperature",0.0)
                    << ",\\"tint\\":" << raw03b_adj("tint",0.0) << "}"
                    << ",\\"demosaic_arm\\":\\"" << raw03b_demosaic_arm << "\\""
                    << ",\\"output_arm\\":\\"" << raw03b_output_arm << "\\""
                    << ",\\"local_layers\\":" << req.local_layers.size()
                    << ",\\"look_lut\\":" << (req.look ? "true" : "false")
                    << ",\\"geometry_steps\\":" << geometry.steps.size()
                    << ",\\"print_w\\":" << print.w << ",\\"print_h\\":" << print.h << ",\\"print_c\\":" << print.c
                    << ",\\"w\\":" << w << ",\\"h\\":" << h << "}";
                if(!raw03b::write_text("path",raw03b_path.str(),error))return false;
                if(!raw03b::append_receipt(raw03b_path.str(),error))return false;
            }
            // Args borrow raw pointers; end their scope and release the curve
            // table only after the dispatch that uses them has completed.
        }
"""


def instrument_view(text: str) -> str:
    text = once(text, VIEW_INCLUDE_BEFORE, VIEW_INCLUDE_AFTER)
    text = once(text, VIEW_OP_BEFORE, VIEW_OP_AFTER)
    text = once(text, VIEW_TABLE_BEFORE, VIEW_TABLE_AFTER)
    return once(text, VIEW_GRADE_BEFORE, VIEW_GRADE_AFTER)


# --------------------------------------------------------------------------
# layer2_linear.slang: operator helpers and contrast selection.
# --------------------------------------------------------------------------

SLANG_HELPERS = """float raw03b_smooth(float x)
{
    const float u = saturate(x / midGrey);
    return u * u * (2.0 - u) * (2.0 - u);
}

float raw03b_tone(float x, float g)
{
    if (x < 0.0)
        return x;
    if (x <= midGrey)
        return x - (g - 1.0) * (midGrey - x) * raw03b_smooth(x);
    return midGrey + (x - midGrey) * g;
}

float3 raw03b_B(float3 rgb, float g)
{
    return float3(raw03b_tone(rgb.r, g), raw03b_tone(rgb.g, g), raw03b_tone(rgb.b, g));
}

float raw03b_C1(float x, float g)
{
    if (x < 0.0)
        return x;
    if (x == 0.0)
        return 0.0;
    if (g > 1.0)
    {
        const float xc = (g - 1.0 < 1e-6) ? 1e30 : midGrey * pow(4.0 / g, 1.0 / (g - 1.0));
        if (x <= xc)
            return midGrey * pow(x / midGrey, g);
        return midGrey * pow(xc / midGrey, g) + 4.0 * (x - xc);
    }
    if (g < 1.0)
    {
        const float xc = midGrey * pow(4.0, 1.0 / (g - 1.0));
        if (x <= xc)
            return 4.0 * x;
        return midGrey * pow(x / midGrey, g);
    }
    return x;
}

float3 raw03b_C(float3 rgb, float g)
{
    return float3(raw03b_C1(rgb.r, g), raw03b_C1(rgb.g, g), raw03b_C1(rgb.b, g));
}

float3 raw03b_D(float3 rgb, float g)
{
    const float y = luminance(rgb);
    if (!(y > 1e-12))
        return rgb;
    return rgb * (raw03b_tone(y, g) / y);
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
        const float raw03b_op = settings[61];
        if (raw03b_op <= 1.0)
            rgb = midGrey + (rgb - midGrey) * (1 + contrast * 1.2);
        else
        {
            const float gA = 1 + contrast * 1.2;
            const float k = max(gA, 0.05);
            if (raw03b_op < 2.5)
                rgb = raw03b_B(rgb, k);
            else if (raw03b_op < 3.5)
                rgb = raw03b_C(rgb, k);
            else
                rgb = raw03b_D(rgb, k);
        }
    }
"""


def instrument_slang(text: str) -> str:
    text = once(text, SLANG_GRADE_ANCHOR, SLANG_HELPERS + SLANG_GRADE_ANCHOR)
    return once(text, SLANG_CONTRAST_BEFORE, SLANG_CONTRAST_AFTER)


# --------------------------------------------------------------------------
# baked spk_view_grade_linear.comp: equivalent GLSL + source SHA update.
# --------------------------------------------------------------------------

COMP_HELPERS = """float raw03b_smooth_0(float x_0)
{
    float u_0 = clamp(x_0 / 0.18000000715255737, 0.0, 1.0);
    return u_0 * u_0 * (2.0 - u_0) * (2.0 - u_0);
}
float raw03b_tone_0(float x_0, float g_0)
{
    if(x_0 < 0.0)
    {
        return x_0;
    }
    if(x_0 <= 0.18000000715255737)
    {
        return x_0 - (g_0 - 1.0) * (0.18000000715255737 - x_0) * raw03b_smooth_0(x_0);
    }
    return 0.18000000715255737 + (x_0 - 0.18000000715255737) * g_0;
}
vec3 raw03b_B_0(vec3 x_0, float g_0)
{
    return vec3(raw03b_tone_0(x_0.x, g_0), raw03b_tone_0(x_0.y, g_0), raw03b_tone_0(x_0.z, g_0));
}
float raw03b_C1_0(float x_0, float g_0)
{
    if(x_0 < 0.0)
    {
        return x_0;
    }
    if(x_0 == 0.0)
    {
        return 0.0;
    }
    if(g_0 > 1.0)
    {
        float xc_0;
        if(g_0 - 1.0 < 9.9999999747524271e-07)
        {
            xc_0 = 1e30;
        }
        else
        {
            xc_0 = 0.18000000715255737 * pow(4.0 / g_0, 1.0 / (g_0 - 1.0));
        }
        if(x_0 <= xc_0)
        {
            return 0.18000000715255737 * pow(x_0 / 0.18000000715255737, g_0);
        }
        float cap_0 = 0.18000000715255737 * pow(xc_0 / 0.18000000715255737, g_0);
        return cap_0 + 4.0 * (x_0 - xc_0);
    }
    if(g_0 < 1.0)
    {
        float xc_0 = 0.18000000715255737 * pow(4.0, 1.0 / (g_0 - 1.0));
        if(x_0 <= xc_0)
        {
            return 4.0 * x_0;
        }
        return 0.18000000715255737 * pow(x_0 / 0.18000000715255737, g_0);
    }
    return x_0;
}
vec3 raw03b_C_0(vec3 x_0, float g_0)
{
    return vec3(raw03b_C1_0(x_0.x, g_0), raw03b_C1_0(x_0.y, g_0), raw03b_C1_0(x_0.z, g_0));
}
vec3 raw03b_D_0(vec3 rgb_0, float g_0)
{
    float y_0 = luminance_0(rgb_0);
    if(!(y_0 > 1e-12))
    {
        return rgb_0;
    }
    return rgb_0 * (raw03b_tone_0(y_0, g_0) / y_0);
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
        if(op_0 <= 1.0)
        {
            _S11 = 0.18000000715255737 + (_S10 - 0.18000000715255737) * (1.0 + contrast_0 * 1.2000000476837158);
        }
        else
        {
            float gA_0 = 1.0 + contrast_0 * 1.2000000476837158;
            float k_0 = max(gA_0, 0.05000000074505806);
            if(op_0 < 2.5)
            {
                _S11 = raw03b_B_0(_S10, k_0);
            }
            else if(op_0 < 3.5)
            {
                _S11 = raw03b_C_0(_S10, k_0);
            }
            else
            {
                _S11 = raw03b_D_0(_S10, k_0);
            }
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
    spec = importlib.util.spec_from_file_location("raw03b_heap_probe", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
        gpu, engine = heap.ledger(gpu, sources["engine/src/pipeline/engine.cpp"])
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
    """Resolve slangc from explicit argument, RAW03B_SLANGC, or PATH only."""
    candidates = []
    if explicit:
        candidates.append(explicit)
    env = os.environ.get("RAW03B_SLANGC")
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
    for rel in PROBE_SOURCES:
        if "raw03b::" in texts[rel] or "raw03b_op" in texts[rel] or "raw03b_tone" in texts[rel]:
            raise ValueError(f"target is already instrumented: {rel}")
    for rel in HEAP_SOURCES:
        if "pHeapSizeLimit" in texts[rel] or "RAW01D_HEAPS" in texts[rel] or "RAW01D_STAGES" in texts[rel]:
            raise ValueError(f"target is already instrumented: {rel}")
    modified = instrument_sources(texts, rheap=True)
    for rel, text in modified.items():
        if text == texts[rel]:
            raise ValueError(f"instrumentation did not apply to {rel}")
    header = (HERE / "raw03b_tap.hpp").read_text(encoding="utf-8")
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
        if "raw03b" not in comp_text:
            raise RuntimeError("regenerated grade shader lost raw03b helpers")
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
                             "(else RAW03B_SLANGC or PATH; no fixed path fallback)")
    args = parser.parse_args()
    for rel in apply_to_tree(args.fresh_tree, bounded_only=args.bounded_only,
                             slangc=args.slangc):
        print(f"instrumented {rel}")


if __name__ == "__main__":
    main()
