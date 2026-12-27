"""CR396-STAGE1: static audit of the actual source anchors and failure conditions.

Reads only repository source files at the current checkout.  It does not build,
run the engine, open RAW files or touch private paths.
"""

import hashlib
import re
from pathlib import Path

FORMAT = "cr396-stage1-source-audit-v1"
ROOT = Path(__file__).resolve().parents[4]

ANCHORS = (
    (
        "pv_default_1",
        "desktop/src/shared/sidecar.ts",
        r"export const DEFAULT_PROCESS_VERSION = 1;",
        False,
    ),
    (
        "desktop_decode_omits_raw_mode",
        "desktop/src/shared/whiteBalance.ts",
        r"raw_mode",
        True,
    ),
    (
        "desktop_decode_sends_white_balance",
        "desktop/src/shared/whiteBalance.ts",
        r"return \{ white_balance: \{ mode: 'as_shot' \}, \.\.\.lens \};",
        False,
    ),
    (
        "host_raw_mode_default",
        "engine/host/session_handlers.cpp",
        r'options\.raw_mode = optional_string\(decode, "raw_mode", "compatible16"\);',
        False,
    ),
    (
        "host_raw_mode_values",
        "engine/host/session_handlers.cpp",
        r'options\.raw_mode != "compatible16" && options\.raw_mode != "headroom"',
        False,
    ),
    (
        "decode_options_default",
        "engine/host/image_io.hpp",
        r'std::string raw_mode = "compatible16";',
        False,
    ),
    (
        "gpu_demosaic_env",
        "engine/host/session_handlers.cpp",
        r'const char\* v = std::getenv\("SPEKTRAFILM_GPU_DEMOSAIC"\);',
        False,
    ),
    (
        "gpu_bayer_condition",
        "engine/host/session_handlers.cpp",
        r"const bool try_gpu_bayer = gpu_demosaic_enabled\(\) && \(!options\.lens_correction \|\| want_gpu_lens\) &&\s*!options\.requires_cpu_decode\(\);",
        False,
    ),
    (
        "profile_changes_pixels",
        "engine/host/session_handlers.cpp",
        r"if \(raw && \(!prepared \|\| !prepared->changes_pixels\(\)\)\) \{",
        False,
    ),
    (
        "decode_mode_dispatch",
        "engine/host/image_io.cpp",
        r'options\.raw_mode == "headroom"\s*\?\s*spk::io::decode_raw_headroom',
        False,
    ),
    (
        "rcd_selection",
        "engine/src/pipeline/engine.cpp",
        r"const bool use_rcd = process_version >= view::ProcessVersion::Linear &&\s*!bayer\.half_size && bayer\.src_w >= 9 && bayer\.src_h >= 9;",
        False,
    ),
    (
        "rcd_clamp",
        "engine/src/shaders/vulkan/spk_bayer_rcd.comp",
        r"if \(meta\.headroom == 0u\) rgb = min\(rgb, vec3\(1\.0\)\);",
        False,
    ),
    (
        "rcd_output_clamp",
        "engine/src/shaders/vulkan/spk_bayer_rcd.comp",
        r"if \(meta\.headroom == 0u\) output_rgb = clamp\(output_rgb, vec3\(0\.0\), vec3\(1\.0\)\);",
        False,
    ),
    (
        "highlights_clamp",
        "engine/src/shaders/vulkan/spk_bayer_highlights.comp",
        r"recovered\.values\[i\] = meta\.headroom != 0u \? value : min\(value, 1\.0\);",
        False,
    ),
    (
        "demosaic_signal_clamp",
        "engine/src/shaders/vulkan/spk_bayer_demosaic.comp",
        r"return headroom \? v : min\(v, 1\.0\);",
        False,
    ),
    (
        "demosaic_rgb_clamp",
        "engine/src/shaders/vulkan/spk_bayer_demosaic.comp",
        r"R = headroom \? max\(R, 0\.0\) : clamp\(R, 0\.0, 1\.0\);",
        False,
    ),
    (
        "chroma_denoise_compat",
        "engine/src/shaders/vulkan/spk_bayer_chroma_denoise.comp",
        r"if \(meta\.headroom == 0u\) \{",
        False,
    ),
    (
        "headroom_source_colors",
        "engine/src/io/raw_decoder.cpp",
        r"if \(data\.idata\.colors != 3 \|\| data\.idata\.filters <= 1000 \|\|",
        False,
    ),
    (
        "headroom_source_as_shot",
        "engine/src/io/raw_decoder.cpp",
        r"data\.rawdata\.color\.as_shot_wb_applied \|\|",
        False,
    ),
    (
        "headroom_source_fuji_aspect",
        "engine/src/io/raw_decoder.cpp",
        r"raw\.is_fuji_rotated\(\) \|\| data\.sizes\.pixel_aspect != 1\.0 \|\|",
        False,
    ),
    (
        "headroom_source_cdesc",
        "engine/src/io/raw_decoder.cpp",
        r"data\.idata\.cdesc\[0\] != 'R' \|\| data\.idata\.cdesc\[1\] != 'G' \|\|",
        False,
    ),
    (
        "headroom_source_cdesc_b",
        "engine/src/io/raw_decoder.cpp",
        r"data\.idata\.cdesc\[2\] != 'B'\) \{",
        False,
    ),
    (
        "headroom_pattern_opposite_greens",
        "engine/src/io/raw_decoder.cpp",
        r"\(channel\(0, 0\) == 1\) != \(channel\(1, 1\) == 1\)",
        False,
    ),
    (
        "clipped_requires_all_four_sites",
        "engine/src/io/raw_decoder.cpp",
        r"if \(row\[x\] < white\[0\] \|\| row\[x\+1\] < white\[1\] \|\|\s*row\[stride\+x\] < white\[2\] \|\| row\[stride\+x\+1\] < white\[3\]\) continue;",
        False,
    ),
    (
        "clipped_single_channel_comment",
        "engine/src/io/raw_decoder.cpp",
        r"Single-channel clipping retains colour",
        False,
    ),
    (
        "bayer_cfa_slots_from_fc_00",
        "engine/src/io/raw_decoder.cpp",
        r"const int fc = raw->FC\(dy, dx\);",
        False,
    ),
    (
        "bayer_copy_from_active_margin",
        "engine/src/io/raw_decoder.cpp",
        r"data\.rawdata\.raw_image \+ std::size_t\(y \+ sizes\.top_margin\) \* stride \+ sizes\.left_margin;",
        False,
    ),
    (
        "bayer_unpack_passes_half_size",
        "engine/src/io/raw_decoder.cpp",
        r"auto raw = std::make_unique<detail::CameraLibRaw>\(\);\s*configure_compatible\(raw->imgdata\.params, half_size\);",
        False,
    ),
    (
        "bayer_scale_headroom",
        "engine/host/session_handlers.cpp",
        r"const double norm_div = headroom \? dmax : dmin;",
        False,
    ),
    (
        "bayer_exposure_restore",
        "engine/host/session_handlers.cpp",
        r"r\.exposure_restore = headroom \? \(dmax / dmin\) : 1\.0;",
        False,
    ),
    (
        "camera_ssf_a7r2_first",
        "engine/src/core/camera_ssf.cpp",
        r'if \(tag\.find\("ilce-7rm2"\) != std::string::npos \|\| tag\.find\("a7r ii"\) != std::string::npos \|\|',
        False,
    ),
    (
        "camera_ssf_broad_sony",
        "engine/src/core/camera_ssf.cpp",
        r'if \(tag\.find\("sony"\) != std::string::npos \|\| tag\.find\("ilce-"\) != std::string::npos \|\|',
        False,
    ),
    (
        "camera_ssf_default_off",
        "desktop/src/shared/params.generated.ts",
        r'"cameraSsfProfile": \{\s*"wire": "camera_ssf_profile",\s*"path": "camera\.ssf_profile",\s*"layer": "shoot",\s*"default": "off"\s*\}',
        False,
    ),
    (
        "camera_ssf_auto_path",
        "engine/src/pipeline/pipeline.cpp",
        r'if \(params_\.camera\.ssf_profile == "auto"\) \{',
        False,
    ),
    (
        "camera_ssf_off_path",
        "engine/src/pipeline/pipeline.cpp",
        r'else if \(params_\.camera\.ssf_profile != "off"\) \{',
        False,
    ),
    (
        "print_zero_grid_nonzero",
        "engine/src/pipeline/engine.cpp",
        r"any_coverage = any_coverage \|\| ev\[i\] != 0\.0f;",
        False,
    ),
    (
        "print_zero_grid_clears",
        "engine/src/pipeline/engine.cpp",
        r"if \(!any_coverage\) \{ drop\(\); return true; \}",
        False,
    ),
    (
        "print_zero_grid_comment",
        "engine/src/pipeline/engine.cpp",
        r"// it as a clear rather than as an active map",
        False,
    ),
    (
        "host_dodge_burn_active",
        "engine/host/optical_dodge_burn.cpp",
        r"const bool active = dodge_burn_active\(layers\);",
        False,
    ),
    (
        "host_zero_grid_clear_comment",
        "engine/host/optical_dodge_burn.cpp",
        r"// The engine treats an all-zero grid as a clear, so sending it would",
        False,
    ),
    (
        "host_dodge_any_zero",
        "engine/host/optical_dodge_burn.cpp",
        r"if \(!any\) \{",
        False,
    ),
    (
        "camera_profile_hue_enabled",
        "engine/host/camera_profile.cpp",
        r"const bool hue_enabled = profile\.hue_sat1\.valid\(\) && info\.hue_sat_encoding >= 0;",
        False,
    ),
    (
        "lens_effect_off",
        "engine/host/session_handlers.cpp",
        r"const bool want_gpu_lens = options\.lens_correction && gpu_lens_enabled\(\) &&\s*!options\.lens_effects_all_off\(\);",
        False,
    ),
    (
        "half_size_defers_opcodes",
        "engine/host/image_io.cpp",
        r"any && options\.half_size",
        False,
    ),
    (
        "headroom_source_error_text",
        "engine/src/io/raw_decoder.cpp",
        r'error = "RAW headroom: only conventional three-colour Bayer RAW with unapplied "',
        False,
    ),
    (
        "headroom_failure_returns",
        "engine/src/io/raw_decoder.cpp",
        r"!supported_headroom_source\(\*raw, error\)\) return false;",
        False,
    ),
    (
        "raw_scale_uniform_span",
        "engine/src/io/raw_decoder.cpp",
        r"const double max_span = double\(color\.maximum\) - double\(color\.black\);",
        False,
    ),
    (
        "raw_scale_uses_max_span",
        "engine/src/io/raw_decoder.cpp",
        r"result\.scale\[slot\] = float\(double\(result\.wb_norm\[size_t\(fc\)\]\) / max_span\);",
        False,
    ),
    (
        "raw_per_slot_black",
        "engine/src/io/raw_decoder.cpp",
        r"result\.black\[slot\] = float\(double\(color\.black\) \+ double\(color\.cblack\[fc\]\) \+ pat_off\);",
        False,
    ),
    (
        "raw_per_slot_white",
        "engine/src/io/raw_decoder.cpp",
        r"if \(white > result\.black\[slot\] && white <= 65535\.0f\) result\.white\[slot\] = white;",
        False,
    ),
    (
        "gpu_lens_plan_path",
        "engine/host/session_handlers.cpp",
        r"if \(want_gpu_lens\) \{",
        False,
    ),
    (
        "gpu_lens_prepare",
        "engine/host/session_handlers.cpp",
        r"if \(!spkhost::prepare_lens_gpu\(lens_probe, &\*staged\.decoded\.frame\.raw_metadata, plan, err\)\) \{",
        False,
    ),
    (
        "rcd_chroma_halo",
        "engine/src/pipeline/engine.cpp",
        r"const uint32_t chroma_halo = defringe \? 2u : uint32_t\(bayer\.chroma_mode != view::BayerChromaMode::Off\);",
        False,
    ),
    (
        "rcd_strip_halo",
        "engine/src/pipeline/engine.cpp",
        r"const uint32_t halo = 6 \+ chroma_halo;",
        False,
    ),
    (
        "rcd_mosaic_halo",
        "engine/src/pipeline/engine.cpp",
        r"const uint32_t mosaic_halo = halo \+ 4;",
        False,
    ),
    (
        "highlight_guided_dispatch",
        "engine/src/pipeline/engine.cpp",
        r'gpu->dispatch\(guide \? "spk_bayer_highlights_guided" : "spk_bayer_highlights",',
        False,
    ),
    (
        "raw_mode_headroom_flag",
        "engine/host/session_handlers.cpp",
        r'const bool headroom = \(options\.raw_mode == "headroom"\);',
        False,
    ),
    (
        "reference_optical_env",
        "engine/src/pipeline/pipeline.cpp",
        r'std::getenv\("SPK_V2_REFERENCE_OPTICAL"\)',
        False,
    ),
)


def audit(root=ROOT):
    root = Path(root)
    results = []
    cache = {}
    for key, rel, pattern, absent in ANCHORS:
        path = root / rel
        if not path.is_file():
            results.append(
                {
                    "key": key,
                    "path": rel,
                    "found": False,
                    "lines": [],
                    "absent": absent,
                    "error": "missing_file",
                }
            )
            continue
        if rel not in cache:
            text = path.read_text(encoding="utf8")
            cache[rel] = (text, hashlib.sha256(text.encode("utf8")).hexdigest())
        text, digest = cache[rel]
        regex = re.compile(pattern, re.MULTILINE)
        matches = list(regex.finditer(text))
        lines = sorted({text[: m.start()].count("\n") + 1 for m in matches})
        found = not matches if absent else bool(matches)
        results.append(
            {
                "key": key,
                "path": rel,
                "found": found,
                "lines": lines,
                "absent": absent,
                "file_sha256": digest,
            }
        )
    missing = [item["key"] for item in results if not item["found"]]
    return {
        "format": FORMAT,
        "anchors": results,
        "all_found": not missing,
        "missing": missing,
        "note": (
            "Static anchors only; they confirm file content and line positions, "
            "not runtime execution or real data."
        ),
    }


def anchor_lines(result=None):
    result = result or audit()
    return {item["key"]: item["lines"] for item in result["anchors"]}
