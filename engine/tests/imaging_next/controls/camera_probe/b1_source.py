"""Prepare T and N only in a fresh exported copy, with no repository edits."""

import os
from pathlib import Path
import stat
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE.parents[1] / "raw03a"))
from raw03a_instrument import _reject_git_worktree, _reject_reparse_ancestors, once

SOURCES = ("engine/src/pipeline/pipeline.hpp", "engine/src/pipeline/pipeline.cpp",
           "engine/host/session_handlers.cpp")

MEMBERS = """
    double b1_base_[9]{};
    uint32_t b1_applications_ = 0;
    std::vector<float> b1_linear_;
    bool b1_read(const Image& in, uint32_t node, std::string& error);
"""

SETUP = """
        if (params_.camera.ssf_profile != "off") {
            error = "B1 requires explicit off";
            return false;
        }
        row_major(m, b1_base_);
"""

# One cold process, one full render. A warm-up seed has no session progress.
# The two dispatch sites are sampled only after their actual dispatch succeeded.
TAP = r"""
bool Pipeline::b1_read(const Image& in, uint32_t node, std::string& error) {
    if (!progress_) return true;
    const char* path = std::getenv("CR_B1_TRACE");
    if (!path || !*path || in.w != 128 || in.h != 96 || in.c != 3) {
        error = "B1 invalid capture target";
        return false;
    }
    std::vector<float> rgb;
    if (!read_back(in, rgb, error)) return false;
    if (!node) {
        b1_linear_ = std::move(rgb);
        return true;
    }
    if (b1_linear_.size() != rgb.size() || std::filesystem::exists(path)) {
        error = "B1 absent input or repeated dispatch";
        return false;
    }
    float uploaded[9];
    if (!gpu_->read(baked_.tc_b_matrix.get(), 0, uploaded, sizeof uploaded, error))
        return false;
    double effective[9];
    row_major(tc_b_host_, effective);
    const auto& hint = params_.camera.camera_model_hint;
    const uint32_t info[] = {uint32_t(in.w), uint32_t(in.h), uint32_t(in.c), node,
        b1_applications_, uint32_t(!params_.film.info.is_bw()),
        uint32_t(params_.camera.ssf_profile == "off"), uint32_t(hint.size())};
    std::ofstream out(path, std::ios::binary);
    const auto write = [&](const void* p, size_t n) {
        out.write(static_cast<const char*>(p), std::streamsize(n));
    };
    write("CB1@ARM@", 4);
    write(info, sizeof info);
    write(hint.data(), hint.size());
    write(b1_base_, sizeof b1_base_);
    write(effective, sizeof effective);
    write(uploaded, sizeof uploaded);
    write(b1_linear_.data(), in.bytes());
    write(rgb.data(), in.bytes());
    out.close();
    if (!out) { error = "B1 write failed"; return false; }
    return true;
}
"""

READBACK = """
    if (!s->raw_metadata || !s->bayer_process_version)
        throw HostError{"unsupported", "B1 requires resident Bayer metadata"};
    const auto& raw = *s->raw_metadata;
    const auto& d = s->decode;
    Json b1 = Json::object();
    b1.set("decode", decode_options_wire(d));
    b1.set("color_calibration", str(d.color_calibration));
    b1.set("camera_profile_requested", Json(d.camera_profile_requested));
    b1.set("lens_opcodes", Json(d.apply_lens_opcodes));
    b1.set("custom_white_balance", Json(d.temperature_k.has_value() || d.tint.has_value()));
    b1.set("headroom", Json(raw.headroom_enabled));
    b1.set("bayer_version", number(int(*s->bayer_process_version)));
    b1.set("restore", number(raw.white_balance_exposure_restore));
    Json wb = Json::array(), matrix = Json::array();
    for (float x : raw.post_scale_pre_mul) wb.push(number(x));
    for (float x : raw.camera_to_output) matrix.push(number(x));
    b1.set("wb", std::move(wb));
    b1.set("camera_to_output", std::move(matrix));
    r.set("b1", std::move(b1));
"""


def _instrument(arm, header, pipe, host):
    header = once(header, "    Mat3 tc_b_host_;", "    Mat3 tc_b_host_;" + MEMBERS)
    first = pipe.index("        std::string ssf_id;\n")
    last = pipe.index("        tc_b_host_ = m;", first)
    original = pipe[first:last]
    if original.count("match_camera_ssf_from_exif(") != 1 or original.count("compute_camera_ssf_adaptation(") != 1:
        raise ValueError("selection block changed")
    traced = once(original, "m = m * m_ssf;", "m = m * m_ssf;\n            ++b1_applications_;")
    pipe = once(pipe, original, SETUP + (traced if arm == "T" else ""))
    pipe = '#include <filesystem>\n#include <fstream>\n' + pipe
    start = "bool Pipeline::run_film(const Image& in, Image& out, Progress* progress, std::string& error) {"
    anchor = start + '\n    if (!built_) { error = "pipeline was not built"; return false; }\n    progress_ = progress;'
    pipe = once(pipe, anchor, TAP.replace("@ARM@", arm) + anchor +
                "\n    if (!b1_read(in, 0, error)) return false;")
    for node, func in enumerate(("node_upsample", "node_upsample_expose"), 1):
        start = pipe.index(f"bool Pipeline::{func}(")
        end = pipe.index("\n}", start)
        block = pipe[start:end]
        site = "in.pixels(), error))" + (" " if node == 1 else "\n        ") + "return false;"
        pipe = once(pipe, block, once(block, site, site + f"\n    if (!b1_read(in, {node}, error)) return false;"))
    field = '    r.set("params", take_json(reply));'
    host = once(host, field, field + READBACK)
    return header, pipe, host


def build_source(arm, root):
    if arm not in ("T", "N"):
        raise ValueError("only T/N can be instrumented")
    root = Path(os.path.abspath(root))
    _reject_git_worktree(root)
    _reject_reparse_ancestors(root)
    texts = []
    for rel in SOURCES:
        path = root / rel
        _reject_reparse_ancestors(path)
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"unsafe export file {rel}")
        text = path.read_text(encoding="utf8")
        if text != (ROOT / rel).read_text(encoding="utf8"):
            raise ValueError(f"baseline mismatch {rel}")
        texts.append(text)
    modified = _instrument(arm, *texts)
    for rel, text in zip(SOURCES, modified, strict=True):
        (root / rel).write_text(text, encoding="utf8", newline="\n")


if __name__ == "__main__":
    build_source(*sys.argv[1:])
