"""Produce a one-shot C1 probe as text. Never modify a checkout or the archived build."""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from c1_cases import ORDER

# The witness is local to the compiled test translation unit. Its address key is
# used only in process. Do not store pointers in an on-disk receipt.
PREAMBLE = r"""
#include <map>
#include <mutex>
#include <string>
#include <cstdint>

namespace {
struct ResponseRecord {
    std::string requested;
    std::string selected;
    uint32_t attempted = 0, ok = 0, original = 0, given = 0;
    double response[9]{};
};
std::mutex response_lock;
std::map<const void*, ResponseRecord> responses;
} // namespace
"""

BEGIN = r"""
        ResponseRecord c1;
        c1.requested = params_.camera.ssf_profile;
        c1.selected = ssf_id;
        c1.original = uint32_t(film_sensitivity_.size());
"""

INJECT = r"""
            Vec short_input;
            const char* short_probe = std::getenv("CR_C1_SHORT");
            if (short_probe) {
                if (std::string(short_probe) != "02" ||
                    params_.camera.camera_model_hint != "Sony ILCE-7M4" ||
                    c1.requested != "auto" || c1.selected != "sony_a7m4" || c1.original != 243) {
                    error = "unregistered short table"; return false;
                }
                short_input.assign(film_sensitivity_.begin(), film_sensitivity_.begin()+242);
            }
            const Vec& passed = short_probe ? short_input : film_sensitivity_;
            c1.given = uint32_t(passed.size());
            ++c1.attempted;
"""

END = r"""
        {
            std::lock_guard<std::mutex> hold(response_lock);
            responses[this] = c1;
        }
"""

APPEND = r"""
    {
        std::lock_guard<std::mutex> hold(response_lock);
        auto p = responses.find(this);
        if (p == responses.end()) { error = "C1 missing response"; return false; }
        const auto& r = p->second;
        const uint32_t fields[] = {r.attempted, r.ok, r.original, r.given,
           uint32_t(r.requested.size()), uint32_t(r.selected.size())};
        write("CR01",4);
        write(fields,sizeof fields);
        write(r.requested.data(),r.requested.size());
        write(r.selected.data(),r.selected.size());
        write(r.response,sizeof r.response);
        responses.erase(p);
    }
"""


def replace(text, left, right):
    if text.count(left) != 1:
        raise ValueError("source changed: " + left[:40])
    return text.replace(left, right)


def probe(text):
    """Only takes the T source produced by the prior, separately bound B1 recipe."""
    gate = """        if (params_.camera.ssf_profile != "off") {
            error = "B1 requires explicit off";
            return false;
        }
"""
    text = replace(text, gate, "")
    for anchor, extra in [
        ("        if (!ssf_id.empty() && !film.info.is_bw()) {", BEGIN),
        ("            if (!compute_camera_ssf_adaptation(", INJECT),
        (
            "            m = m * m_ssf;",
            "            ++c1.ok;\n            row_major(m_ssf, c1.response);\n",
        ),
        ("        tc_b_host_ = m;", END),
        ("    out.close();", APPEND),
    ]:
        text = replace(text, anchor, extra + anchor)
    text = replace(text, "film_sensitivity_, m_ssf, error))", "passed, m_ssf, error))")
    return PREAMBLE + text


def driver(text, params):
    """Specialize only the allowable case selector of the cold linear driver."""
    begin = text.index("constexpr const char* hints[]")
    end = text.index("std::vector<float> ramp()")
    lines = ["std::string request(const std::string& stage, const std::string& code) {"]
    for case in ORDER:
        recipe = {**params, "camera_model_hint": case.hint, "camera_ssf_profile": case.recipe}
        if not case.colour:
            recipe.update(film_stock="ilford_hp5_plus_400", print_stock="ilford_multigrade_iv_rc")
        value = json.dumps(recipe, allow_nan=False, sort_keys=True, separators=(",", ":"))
        if ')c1"' in value:
            raise ValueError("invalid recipe")
        lines.append(f'    if (stage=="{case.stage}" && code=="{case.code}") return R"c1({value})c1";')
    lines.extend(['    throw std::runtime_error("unregistered stage");', "}", "", ""])
    text = replace(text, text[begin:end], "\n".join(lines))
    start = text.index("    if (code.size()")
    stop = text.index("    const char* timing", start)
    text = replace(text, text[start:stop], "")
    text = replace(
        text, "void run(const char* resources,", "void run(const std::string& stage, const char* resources,"
    )
    text = replace(text, "request(unsigned(code[1] - '1'))", "request(stage, code)")
    text = replace(text, "argc != 4", "argc != 5")
    text = replace(text, "linear_driver <resources> <01..07>", "c1_driver <stage> <resources> <code>")
    text = replace(text, "run(argv[1], argv[2], argv[3]);", "run(argv[1], argv[2], argv[3], argv[4]);")
    return replace(text, "C-B1 linear ", "C1 linear ")
