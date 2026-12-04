// Native C++20 lens calibration database parser, matcher, and geometric/vignetting
// modifier. See lens_db.hpp for provenance and licensing details (algorithms ported
// from Lensfun, LGPL-3.0-or-later, Copyright (C) 2007 Andrew Zabolotny and
// contributors, into this GPL-3.0-or-later project).

#include "lens_db.hpp"

#include <algorithm>
#include <cctype>
#include <charconv>
#include <cmath>
#include <cstring>
#include <fstream>
#include <limits>
#include <stdexcept>

namespace spkhost::lensdb {
namespace {

constexpr double kNewtonEps = 0.00001;
constexpr double kPi = 3.14159265358979323846;

bool is_xml_ws(char c) {
    return c == ' ' || c == '\t' || c == '\n' || c == '\r';
}

bool is_unicode_ws(uint32_t cp) {
    return cp == ' ' || cp == '\t' || cp == '\n' || cp == '\r' || cp == '\v' || cp == '\f' ||
           cp == 0x00A0u || (cp >= 0x2000u && cp <= 0x200Bu) || cp == 0xFEFFu;
}

uint32_t next_utf8(std::string_view s, size_t& pos) {
    if (pos >= s.size()) return 0;
    const uint8_t b0 = static_cast<uint8_t>(s[pos]);
    if (b0 < 0x80u) {
        ++pos;
        return b0;
    }
    if ((b0 & 0xE0u) == 0xC0u && pos + 1 < s.size()) {
        const uint8_t b1 = static_cast<uint8_t>(s[pos + 1]);
        if ((b1 & 0xC0u) == 0x80u) {
            pos += 2;
            return ((uint32_t(b0 & 0x1Fu) << 6u) | uint32_t(b1 & 0x3Fu));
        }
    }
    if ((b0 & 0xF0u) == 0xE0u && pos + 2 < s.size()) {
        const uint8_t b1 = static_cast<uint8_t>(s[pos + 1]);
        const uint8_t b2 = static_cast<uint8_t>(s[pos + 2]);
        if ((b1 & 0xC0u) == 0x80u && (b2 & 0xC0u) == 0x80u) {
            pos += 3;
            return ((uint32_t(b0 & 0x0Fu) << 12u) | (uint32_t(b1 & 0x3Fu) << 6u) | uint32_t(b2 & 0x3Fu));
        }
    }
    if ((b0 & 0xF8u) == 0xF0u && pos + 3 < s.size()) {
        const uint8_t b1 = static_cast<uint8_t>(s[pos + 1]);
        const uint8_t b2 = static_cast<uint8_t>(s[pos + 2]);
        const uint8_t b3 = static_cast<uint8_t>(s[pos + 3]);
        if ((b1 & 0xC0u) == 0x80u && (b2 & 0xC0u) == 0x80u && (b3 & 0xC0u) == 0x80u) {
            pos += 4;
            return ((uint32_t(b0 & 0x07u) << 18u) | (uint32_t(b1 & 0x3Fu) << 12u) |
                    (uint32_t(b2 & 0x3Fu) << 6u) | uint32_t(b3 & 0x3Fu));
        }
    }
    ++pos;
    return b0;
}

uint32_t fold_codepoint(uint32_t cp) {
    if (cp >= 'A' && cp <= 'Z') return cp + ('a' - 'A');
    if ((cp >= 0x00C0u && cp <= 0x00D6u) || (cp >= 0x00D8u && cp <= 0x00DEu)) return cp + 0x20u;
    if (cp >= 0x0391u && cp <= 0x03ABu && cp != 0x03A2u) return cp + 0x20u;
    if (cp == 0x00B5u) return 0x03BCu;
    return cp;
}

void append_utf8(std::string& out, uint32_t cp) {
    if (cp < 0x80u) {
        out.push_back(static_cast<char>(cp));
    } else if (cp < 0x800u) {
        out.push_back(static_cast<char>(0xC0u | (cp >> 6u)));
        out.push_back(static_cast<char>(0x80u | (cp & 0x3Fu)));
    } else if (cp < 0x10000u) {
        out.push_back(static_cast<char>(0xE0u | (cp >> 12u)));
        out.push_back(static_cast<char>(0x80u | ((cp >> 6u) & 0x3Fu)));
        out.push_back(static_cast<char>(0x80u | (cp & 0x3Fu)));
    } else {
        out.push_back(static_cast<char>(0xF0u | (cp >> 18u)));
        out.push_back(static_cast<char>(0x80u | ((cp >> 12u) & 0x3Fu)));
        out.push_back(static_cast<char>(0x80u | ((cp >> 6u) & 0x3Fu)));
        out.push_back(static_cast<char>(0x80u | (cp & 0x3Fu)));
    }
}

std::string utf8_casefold(std::string_view sv) {
    std::string out;
    out.reserve(sv.size());
    size_t pos = 0;
    while (pos < sv.size()) {
        append_utf8(out, fold_codepoint(next_utf8(sv, pos)));
    }
    return out;
}

double c_atof(std::string_view sv) {
    while (!sv.empty() && is_xml_ws(sv.front())) sv.remove_prefix(1);
    while (!sv.empty() && is_xml_ws(sv.back())) sv.remove_suffix(1);
    if (!sv.empty() && sv.front() == '+') sv.remove_prefix(1);
    double val = 0.0;
    if (sv.empty()) return 0.0;
    auto [ptr, ec] = std::from_chars(sv.data(), sv.data() + sv.size(), val);
    (void)ptr;
    return ec == std::errc{} ? val : 0.0;
}

int c_atoi(std::string_view sv) {
    return static_cast<int>(c_atof(sv));
}

std::string decode_entities(std::string_view sv) {
    std::string out;
    out.reserve(sv.size());
    size_t i = 0;
    while (i < sv.size()) {
        if (sv[i] == '&') {
            const size_t semi = sv.find(';', i + 1);
            if (semi != std::string_view::npos && semi - i <= 12) {
                const std::string_view ent = sv.substr(i + 1, semi - i - 1);
                if (ent == "amp") { out.push_back('&'); i = semi + 1; continue; }
                if (ent == "lt") { out.push_back('<'); i = semi + 1; continue; }
                if (ent == "gt") { out.push_back('>'); i = semi + 1; continue; }
                if (ent == "quot") { out.push_back('"'); i = semi + 1; continue; }
                if (ent == "apos") { out.push_back('\''); i = semi + 1; continue; }
                if (!ent.empty() && ent[0] == '#') {
                    uint32_t cp = 0;
                    bool ok = false;
                    if (ent.size() > 2 && (ent[1] == 'x' || ent[1] == 'X')) {
                        auto [p, ec] = std::from_chars(ent.data() + 2, ent.data() + ent.size(), cp, 16);
                        ok = (ec == std::errc{} && p == ent.data() + ent.size());
                    } else if (ent.size() > 1) {
                        auto [p, ec] = std::from_chars(ent.data() + 1, ent.data() + ent.size(), cp, 10);
                        ok = (ec == std::errc{} && p == ent.data() + ent.size());
                    }
                    if (ok && cp > 0) {
                        append_utf8(out, cp);
                        i = semi + 1;
                        continue;
                    }
                }
            }
        }
        out.push_back(sv[i++]);
    }
    return out;
}

int mlstr_cmp(std::string_view s1, const MlString& s2) {
    if (s1.empty()) return s2.empty() ? 0 : -1;
    if (s2.empty()) return +1;
    int first_res = 0;
    bool have_first = false;
    auto check_str = [&](std::string_view cand) -> bool {
        if (cand.empty()) return false;
        const int res = lf_strcmp(s1, cand);
        if (res == 0) return true;
        if (!have_first) {
            first_res = res;
            have_first = true;
        }
        return false;
    };
    if (!s2.def.empty() && check_str(s2.def)) return 0;
    for (const auto& [lang, val] : s2.langs) {
        (void)lang;
        if (check_str(val)) return 0;
    }
    return first_res;
}

class FuzzyStrCmp {
public:
    explicit FuzzyStrCmp(std::string_view pattern) { split(pattern, pattern_words_); }

    int compare(std::string_view match) const {
        if (match.empty() || pattern_words_.empty()) return 0;
        std::vector<std::string> match_words;
        split(match, match_words);
        return compare_words(match_words);
    }

    int compare(const MlString& match) const {
        if (match.empty()) return 0;
        int best = 0;
        if (!match.def.empty()) {
            best = compare(match.def);
            if (best >= 100) return best;
        }
        for (const auto& [lang, val] : match.langs) {
            (void)lang;
            const int res = compare(val);
            if (res > best) {
                best = res;
                if (best >= 100) break;
            }
        }
        return best;
    }

private:
    std::vector<std::string> pattern_words_;

    static void split(std::string_view sv, std::vector<std::string>& dest) {
        size_t i = 0;
        const size_t n = sv.size();
        while (i < n) {
            while (i < n && std::isspace(static_cast<unsigned char>(sv[i]))) ++i;
            if (i >= n) break;
            const size_t word = i++;
            size_t strip_suffix = 0;
            const unsigned char ch = static_cast<unsigned char>(sv[word]);
            if (std::isdigit(ch)) {
                while (i < n && (std::isdigit(static_cast<unsigned char>(sv[i])) || sv[i] == '.')) ++i;
                if (i - word >= 2 && sv[i - 2] == '.' && sv[i - 1] == '0') strip_suffix = 2;
            } else if (std::ispunct(ch)) {
                while (i < n && std::ispunct(static_cast<unsigned char>(sv[i]))) ++i;
            } else {
                while (i < n && !std::isspace(static_cast<unsigned char>(sv[i])) &&
                       !std::isdigit(static_cast<unsigned char>(sv[i])) &&
                       !std::ispunct(static_cast<unsigned char>(sv[i]))) {
                    ++i;
                }
            }
            if (i - word == 1 &&
                (std::ispunct(ch) || std::tolower(ch) == 'f') &&
                ch != '*' && ch != '+') {
                continue;
            }
            dest.push_back(utf8_casefold(sv.substr(word, i - word - strip_suffix)));
        }
        std::sort(dest.begin(), dest.end());
    }

    int compare_words(const std::vector<std::string>& match_words) const {
        if (match_words.empty() || pattern_words_.empty()) return 0;
        size_t mi = 0;
        int score = 0;
        for (const std::string& pword : pattern_words_) {
            for (; mi < match_words.size(); ++mi) {
                const int r = pword.compare(match_words[mi]);
                if (r == 0) {
                    ++score;
                    break;
                }
                if (r < 0) {
                    return 0;
                }
            }
            if (mi >= match_words.size()) return 0;
            ++mi;
        }
        return (score * 200) / static_cast<int>(pattern_words_.size() + match_words.size());
    }
};

// Fast linear-time equivalent of Lensfun's `lens_name_regexes[0..2]` + `extender_magnification_regex`.
bool has_extender_magnification(std::string_view s) {
    for (size_t i = 0; i < s.size(); ++i) {
        if (std::isdigit(static_cast<unsigned char>(s[i]))) {
            size_t j = i + 1;
            if (j < s.size() && s[j] == '.') {
                ++j;
                const size_t dstart = j;
                while (j < s.size() && (s[j] == '0' || s[j] == '9')) ++j;
                if (j == dstart) j = i + 1;
            }
            if (j < s.size() && s[j] == 'x') return true;
        }
    }
    return false;
}

bool match_num_dot(std::string_view s, size_t& pos, std::string_view& out, bool require_leading_digit) {
    const size_t start = pos;
    if (require_leading_digit) {
        if (pos >= s.size() || !std::isdigit(static_cast<unsigned char>(s[pos]))) return false;
    }
    while (pos < s.size() && (std::isdigit(static_cast<unsigned char>(s[pos])) || s[pos] == '.')) ++pos;
    if (pos == start) return false;
    out = s.substr(start, pos - start);
    return true;
}

bool try_pattern_1(std::string_view s, float& minf, float& maxf, float& mina) {
    // Equivalent to: [^:]*?([0-9]+[0-9.]*)[-]?([0-9]+[0-9.]*)?(mm)[[:space:]]+(f/|f|1/|1:)?([0-9.]+)(-[0-9.]+)?.*
    for (size_t i = 0; i < s.size(); ++i) {
        if (s.substr(0, i).find(':') != std::string_view::npos) break;
        if (!std::isdigit(static_cast<unsigned char>(s[i]))) continue;
        size_t p = i;
        std::string_view fmin_s, fmax_s, amin_s;
        if (!match_num_dot(s, p, fmin_s, true)) continue;
        if (p < s.size() && s[p] == '-') {
            const size_t save = p++;
            if (!match_num_dot(s, p, fmax_s, true)) p = save;
        }
        if (p + 2 > s.size() || s.substr(p, 2) != "mm") continue;
        p += 2;
        if (p >= s.size() || !std::isspace(static_cast<unsigned char>(s[p]))) continue;
        while (p < s.size() && std::isspace(static_cast<unsigned char>(s[p]))) ++p;
        if (p + 2 <= s.size() && (s.substr(p, 2) == "f/" || s.substr(p, 2) == "1/" || s.substr(p, 2) == "1:")) {
            p += 2;
        } else if (p < s.size() && s[p] == 'f') {
            ++p;
        }
        if (!match_num_dot(s, p, amin_s, false)) continue;
        minf = static_cast<float>(c_atof(fmin_s));
        if (!fmax_s.empty()) maxf = static_cast<float>(c_atof(fmax_s));
        mina = static_cast<float>(c_atof(amin_s));
        return true;
    }
    return false;
}

bool try_pattern_2(std::string_view s, float& minf, float& maxf, float& mina) {
    // Equivalent to: .*?1:([0-9.]+)[-]?([0-9.]+)?[[:space:]]+([0-9.]+)[-]?([0-9.]+)?(mm)?.*
    for (size_t i = 0; i + 2 < s.size(); ++i) {
        if (s[i] != '1' || s[i + 1] != ':') continue;
        size_t p = i + 2;
        std::string_view amin_s, dummy_s, fmin_s, fmax_s;
        if (!match_num_dot(s, p, amin_s, false)) continue;
        if (p < s.size() && s[p] == '-') {
            const size_t save = p++;
            if (!match_num_dot(s, p, dummy_s, false)) p = save;
        }
        if (p >= s.size() || !std::isspace(static_cast<unsigned char>(s[p]))) continue;
        while (p < s.size() && std::isspace(static_cast<unsigned char>(s[p]))) ++p;
        if (!match_num_dot(s, p, fmin_s, false)) continue;
        if (p < s.size() && s[p] == '-') {
            const size_t save = p++;
            if (!match_num_dot(s, p, fmax_s, false)) p = save;
        }
        minf = static_cast<float>(c_atof(fmin_s));
        if (!fmax_s.empty()) maxf = static_cast<float>(c_atof(fmax_s));
        mina = static_cast<float>(c_atof(amin_s));
        return true;
    }
    return false;
}

bool try_pattern_3(std::string_view s, float& minf, float& maxf, float& mina) {
    // Equivalent to: .*?([0-9.]+)[-]?([0-9.]+)?[\s]*/[\s]*([0-9.]+)[-]?([0-9.]+)?.*
    for (size_t i = 0; i < s.size(); ++i) {
        if (!std::isdigit(static_cast<unsigned char>(s[i])) && s[i] != '.') continue;
        size_t p = i;
        std::string_view amin_s, dummy_s, fmin_s, fmax_s;
        if (!match_num_dot(s, p, amin_s, false)) continue;
        if (p < s.size() && s[p] == '-') {
            const size_t save = p++;
            if (!match_num_dot(s, p, dummy_s, false)) p = save;
        }
        while (p < s.size() && std::isspace(static_cast<unsigned char>(s[p]))) ++p;
        if (p >= s.size() || s[p] != '/') continue;
        ++p;
        while (p < s.size() && std::isspace(static_cast<unsigned char>(s[p]))) ++p;
        if (!match_num_dot(s, p, fmin_s, false)) continue;
        if (p < s.size() && s[p] == '-') {
            const size_t save = p++;
            if (!match_num_dot(s, p, fmax_s, false)) p = save;
        }
        minf = static_cast<float>(c_atof(fmin_s));
        if (!fmax_s.empty()) maxf = static_cast<float>(c_atof(fmax_s));
        mina = static_cast<float>(c_atof(amin_s));
        return true;
    }
    return false;
}

template <typename T>
void insert_spline(const T* spline[4], float spline_dist[4], float dist, const T* val) {
    if (dist < 0.0f) {
        if (dist > spline_dist[1]) {
            spline_dist[0] = spline_dist[1];
            spline_dist[1] = dist;
            spline[0] = spline[1];
            spline[1] = val;
        } else if (dist > spline_dist[0]) {
            spline_dist[0] = dist;
            spline[0] = val;
        }
    } else {
        if (dist < spline_dist[2]) {
            spline_dist[3] = spline_dist[2];
            spline_dist[2] = dist;
            spline[3] = spline[2];
            spline[2] = val;
        } else if (dist < spline_dist[3]) {
            spline_dist[3] = dist;
            spline[3] = val;
        }
    }
}

float lf_hermite_interpolate(float y1, float y2, float y3, float y4, float t) {
    constexpr float kSentinel = std::numeric_limits<float>::max();
    const float tg2 = (y1 == kSentinel) ? (y3 - y2) : (y3 - y1) * 0.5f;
    const float tg3 = (y4 == kSentinel) ? (y3 - y2) : (y4 - y2) * 0.5f;
    const float t2 = t * t;
    const float t3 = t2 * t;
    return (2.0f * t3 - 3.0f * t2 + 1.0f) * y2 +
           (t3 - 2.0f * t2 + t) * tg2 +
           (-2.0f * t3 + 3.0f * t2) * y3 +
           (t3 - t2) * tg3;
}

enum class ModKind { Distortion, Tca, Vignetting };

void parameter_scales(float values[], int n, ModKind kind, int model, size_t index) {
    switch (kind) {
        case ModKind::Distortion:
            if (static_cast<DistortionModel>(model) == DistortionModel::Acm) {
                const float exp = index < 3 ? float(2 * (index + 1)) : 1.0f;
                for (int i = 0; i < n; ++i) values[i] /= std::pow(values[i], exp);
            }
            break;
        case ModKind::Tca:
            if (static_cast<TcaModel>(model) == TcaModel::Acm) {
                const float exp = (index > 1 && index < 8) ? float((index / 2) * 2) : 1.0f;
                for (int i = 0; i < n; ++i) values[i] /= std::pow(values[i], exp);
            } else if (index < 2) {
                for (int i = 0; i < n; ++i) values[i] = 1.0f;
            }
            break;
        case ModKind::Vignetting:
            if (static_cast<VignettingModel>(model) == VignettingModel::Acm) {
                const float exp = float(2 * (index + 1));
                for (int i = 0; i < n; ++i) values[i] = 1.0f / std::pow(values[i], exp);
            } else {
                for (int i = 0; i < n; ++i) values[i] = 1.0f;
            }
            break;
    }
}

float vignetting_distance(const Lens& l, const CalibVignetting& x,
                          float focal, float aperture, float distance) {
    float f1 = focal - l.min_focal;
    float f2 = x.focal - l.min_focal;
    const float df = l.max_focal - l.min_focal;
    if (df != 0.0f) {
        f1 /= df;
        f2 /= df;
    }
    const float a1 = 4.0f / aperture;
    const float a2 = 4.0f / x.aperture;
    const float d1 = 0.1f / distance;
    const float d2 = 0.1f / x.distance;
    const float dfv = f2 - f1;
    const float dav = a2 - a1;
    const float ddv = d2 - d1;
    return std::sqrt(dfv * dfv + dav * dav + ddv * ddv);
}

int compare_num(float a, float b) {
    if (a == 0.0f || b == 0.0f) return 0;
    const float r = a / b;
    return (r <= 0.99f || r >= 1.01f) ? -1 : +1;
}

int match_score(const Lens& pattern, const Lens& match, const Camera* camera,
                const FuzzyStrCmp& fuzzy, const std::vector<std::string>* compat_mounts) {
    int score = 0;
    if (camera != nullptr && match.has_calibrations) {
        int crop_score = 0;
        const float cf = camera->crop_factor;
        const float mcf = match.crop_factor;
        if (!(cf > 0.01f && cf < mcf * 0.96f)) {
            if (cf >= mcf * 1.41f) crop_score = 2;
            else if (cf >= mcf * 1.31f) crop_score = 4;
            else if (cf >= mcf * 1.21f) crop_score = 6;
            else if (cf >= mcf * 1.11f) crop_score = 8;
            else if (cf >= mcf * 1.01f) crop_score = 10;
            else if (cf >= mcf) crop_score = 5;
            else if (cf >= mcf * 0.96f) crop_score = 3;
        }
        if (crop_score == 0) return 0;
        score += crop_score;
    }

    auto check_range = [&](float p, float m) -> bool {
        const int r = compare_num(p, m);
        if (r < 0) return false;
        if (r > 0) score += 10;
        return true;
    };
    if (!check_range(pattern.min_focal, match.min_focal)) return 0;
    if (!check_range(pattern.max_focal, match.max_focal)) return 0;
    if (!check_range(pattern.min_aperture, match.min_aperture)) return 0;
    if (!check_range(pattern.max_aperture, match.max_aperture)) return 0;

    if (!match.mounts.empty() && (camera != nullptr || (compat_mounts && !compat_mounts->empty()))) {
        bool mount_ok = false;
        if (camera && !camera->mount.empty()) {
            for (const auto& lm : match.mounts) {
                if (lf_strcmp(camera->mount, lm) == 0) {
                    mount_ok = true;
                    score += 10;
                    break;
                }
            }
        }
        if (!mount_ok && compat_mounts) {
            for (const auto& cm : *compat_mounts) {
                for (const auto& lm : match.mounts) {
                    if (lf_strcmp(cm, lm) == 0) {
                        mount_ok = true;
                        score += 9;
                        break;
                    }
                }
                if (mount_ok) break;
            }
        }
        if (!mount_ok) return 0;
    }

    if (!pattern.maker.empty() && !match.maker.empty()) {
        if (mlstr_cmp(pattern.maker.primary(), match.maker) != 0) return 0;
        score += 10;
    }

    if (!pattern.model.empty() && !match.model.empty()) {
        int s = fuzzy.compare(match.model);
        if (s == 0) return 0;
        s = (s * 4) / 10;
        if (s == 0) s = 1;
        score += s;
    }
    return score;
}

CalibDistortion rescale_distortion(CalibDistortion lcd, double real_focal) {
    const float hugin_scale_in_mm =
        float(std::hypot(36.0, 24.0) / double(lcd.attr.crop_factor) /
              std::hypot(double(lcd.attr.aspect_ratio), 1.0) / 2.0);
    const float hugin_scaling = float(real_focal) / hugin_scale_in_mm;
    switch (lcd.model) {
        case DistortionModel::Poly3: {
            const float d = 1.0f - lcd.terms[0];
            lcd.terms[0] *= std::pow(hugin_scaling, 2.0f) / std::pow(d, 3.0f);
            break;
        }
        case DistortionModel::Poly5:
            lcd.terms[0] *= std::pow(hugin_scaling, 2.0f);
            lcd.terms[1] *= std::pow(hugin_scaling, 4.0f);
            break;
        case DistortionModel::PtLens: {
            const float d = 1.0f - lcd.terms[0] - lcd.terms[1] - lcd.terms[2];
            lcd.terms[0] *= std::pow(hugin_scaling, 3.0f) / std::pow(d, 4.0f);
            lcd.terms[1] *= std::pow(hugin_scaling, 2.0f) / std::pow(d, 3.0f);
            lcd.terms[2] *= hugin_scaling / std::pow(d, 2.0f);
            break;
        }
        default:
            break;
    }
    return lcd;
}

CalibTca rescale_tca(CalibTca lctca, double real_focal) {
    const float hugin_scale_in_mm =
        float(std::hypot(36.0, 24.0) / double(lctca.attr.crop_factor) /
              std::hypot(double(lctca.attr.aspect_ratio), 1.0) / 2.0);
    const float hugin_scaling = float(real_focal) / hugin_scale_in_mm;
    if (lctca.model == TcaModel::Poly3) {
        lctca.terms[2] *= hugin_scaling;
        lctca.terms[3] *= hugin_scaling;
        lctca.terms[4] *= hugin_scaling * hugin_scaling;
        lctca.terms[5] *= hugin_scaling * hugin_scaling;
    }
    return lctca;
}

CalibVignetting rescale_vignetting(CalibVignetting lcv, double real_focal) {
    const float hugin_scale_in_mm =
        float(std::hypot(36.0, 24.0) / double(lcv.attr.crop_factor) / 2.0);
    const float hugin_scaling = float(real_focal) / hugin_scale_in_mm;
    if (lcv.model == VignettingModel::Pa) {
        lcv.terms[0] *= std::pow(hugin_scaling, 2.0f);
        lcv.terms[1] *= std::pow(hugin_scaling, 4.0f);
        lcv.terms[2] *= std::pow(hugin_scaling, 6.0f);
    }
    return lcv;
}

// Streaming parser matching Lensfun's database.cpp XML schema (versions 0..2).
struct XmlParser {
    Database* db = nullptr;
    std::vector<Mount> local_mounts;
    std::vector<Camera> local_cameras;
    std::vector<Lens> local_lenses;

    bool has_mount = false;
    Mount cur_mount;
    bool has_camera = false;
    Camera cur_camera;
    bool has_lens = false;
    Lens cur_lens;
    CalibAttributes calib_attr{};
    std::string cur_lang;
    std::vector<std::string> stack;
    std::string error;

    using AttrList = std::vector<std::pair<std::string, std::string>>;

    bool fail(std::string msg) {
        error = std::move(msg);
        return false;
    }

    bool start_element(std::string_view name, const AttrList& attrs) {
        if (stack.size() >= 16) return fail("deeply nested XML element");
        const std::string ctx = stack.empty() ? std::string{} : stack.back();
        stack.emplace_back(name);

        auto no_attrs = [&]() -> bool {
            if (!attrs.empty()) return fail("unexpected attribute on <" + std::string(name) + ">");
            return true;
        };

        if (name == "lensdatabase") {
            if (!ctx.empty()) return fail("inappropriate context for <lensdatabase>");
            int version = 0;
            for (const auto& [k, v] : attrs) {
                if (k == "version") version = c_atoi(v);
                else return fail("unknown attribute on <lensdatabase>: " + k);
            }
            if (version < 0 || version > 2) {
                return fail("unsupported lensdatabase version: " + std::to_string(version));
            }
            return true;
        }
        if (name == "mount") {
            if (ctx == "lensdatabase") {
                has_mount = true;
                cur_mount = Mount{};
                return no_attrs();
            }
            if (ctx == "camera" || ctx == "lens") return no_attrs();
            return fail("inappropriate context for <mount>");
        }
        if (name == "camera") {
            if (ctx != "lensdatabase") return fail("inappropriate context for <camera>");
            has_camera = true;
            cur_camera = Camera{};
            return no_attrs();
        }
        if (name == "lens") {
            if (ctx != "lensdatabase") return fail("inappropriate context for <lens>");
            has_lens = true;
            cur_lens = Lens{};
            calib_attr = CalibAttributes{};
            return no_attrs();
        }
        if (name == "focal") {
            if (ctx != "lens" || !has_lens) return fail("inappropriate context for <focal>");
            for (const auto& [k, v] : attrs) {
                const float fv = static_cast<float>(c_atof(v));
                if (k == "min") cur_lens.min_focal = fv;
                else if (k == "max") cur_lens.max_focal = fv;
                else if (k == "value") cur_lens.min_focal = cur_lens.max_focal = fv;
                else return fail("unknown attribute on <focal>: " + k);
            }
            return true;
        }
        if (name == "aperture") {
            if (ctx != "lens" || !has_lens) return fail("inappropriate context for <aperture>");
            for (const auto& [k, v] : attrs) {
                const float fv = static_cast<float>(c_atof(v));
                if (k == "min") cur_lens.min_aperture = fv;
                else if (k == "max") cur_lens.max_aperture = fv;
                else if (k == "value") cur_lens.min_aperture = cur_lens.max_aperture = fv;
                else return fail("unknown attribute on <aperture>: " + k);
            }
            return true;
        }
        if (name == "center") {
            if (ctx != "lens" || !has_lens) return fail("inappropriate context for <center>");
            for (const auto& [k, v] : attrs) {
                const float fv = static_cast<float>(c_atof(v));
                if (k == "x") cur_lens.center_x = fv;
                else if (k == "y") cur_lens.center_y = fv;
                else return fail("unknown attribute on <center>: " + k);
            }
            return true;
        }
        if (name == "type") {
            if (ctx != "lens" || !has_lens) return fail("inappropriate context for <type>");
            return no_attrs();
        }
        if (name == "calibration") {
            if (ctx != "lens" || !has_lens) return fail("inappropriate context for <calibration>");
            for (const auto& [k, v] : attrs) {
                if (k == "cropfactor") calib_attr.crop_factor = static_cast<float>(c_atof(v));
                else if (k == "aspect-ratio") calib_attr.aspect_ratio = static_cast<float>(c_atof(v));
                else return fail("unknown attribute on <calibration>: " + k);
            }
            return true;
        }
        if (name == "distortion") {
            if (ctx != "calibration" || !has_lens) return fail("inappropriate context for <distortion>");
            CalibDistortion dc;
            dc.attr = calib_attr;
            for (const auto& [k, v] : attrs) {
                if (k == "model") {
                    if (v == "none") dc.model = DistortionModel::None;
                    else if (v == "poly3") dc.model = DistortionModel::Poly3;
                    else if (v == "poly5") dc.model = DistortionModel::Poly5;
                    else if (v == "ptlens") dc.model = DistortionModel::PtLens;
                    else if (v == "acm") dc.model = DistortionModel::Acm;
                    else return fail("bad distortion model: " + v);
                } else {
                    const float fv = static_cast<float>(c_atof(v));
                    if (k == "focal") dc.focal = fv;
                    else if (k == "real-focal") dc.real_focal = fv;
                    else if (k == "a" || k == "k1") dc.terms[0] = fv;
                    else if (k == "b" || k == "k2") dc.terms[1] = fv;
                    else if (k == "c" || k == "k3") dc.terms[2] = fv;
                    else if (k == "k4") dc.terms[3] = fv;
                    else if (k == "k5") dc.terms[4] = fv;
                    else return fail("unknown attribute on <distortion>: " + k);
                }
            }
            if (dc.real_focal > 0.0f) {
                dc.real_focal_measured = true;
            } else if (dc.model == DistortionModel::PtLens) {
                dc.real_focal = dc.focal * (1.0f - dc.terms[0] - dc.terms[1] - dc.terms[2]);
            } else if (dc.model == DistortionModel::Poly3) {
                dc.real_focal = dc.focal * (1.0f - dc.terms[0]);
            } else {
                dc.real_focal = dc.focal;
            }
            cur_lens.has_calibrations = true;
            cur_lens.calib_distortion.push_back(dc);
            return true;
        }
        if (name == "tca") {
            if (ctx != "calibration" || !has_lens) return fail("inappropriate context for <tca>");
            CalibTca tc;
            tc.attr = calib_attr;
            for (const auto& [k, v] : attrs) {
                if (k == "model") {
                    if (v == "none") tc.model = TcaModel::None;
                    else if (v == "linear") tc.model = TcaModel::Linear;
                    else if (v == "poly3") tc.model = TcaModel::Poly3;
                    else if (v == "acm") tc.model = TcaModel::Acm;
                    else return fail("bad tca model: " + v);
                } else {
                    const float fv = static_cast<float>(c_atof(v));
                    if (k == "focal") tc.focal = fv;
                    else if (k == "kr" || k == "vr" || k == "alpha0") tc.terms[0] = fv;
                    else if (k == "kb" || k == "vb" || k == "beta0") tc.terms[1] = fv;
                    else if (k == "cr" || k == "alpha1") tc.terms[2] = fv;
                    else if (k == "cb" || k == "beta1") tc.terms[3] = fv;
                    else if (k == "br" || k == "alpha2") tc.terms[4] = fv;
                    else if (k == "bb" || k == "beta2") tc.terms[5] = fv;
                    else if (k == "alpha3") tc.terms[6] = fv;
                    else if (k == "beta3") tc.terms[7] = fv;
                    else if (k == "alpha4") tc.terms[8] = fv;
                    else if (k == "beta4") tc.terms[9] = fv;
                    else if (k == "alpha5") tc.terms[10] = fv;
                    else if (k == "beta5") tc.terms[11] = fv;
                    else return fail("unknown attribute on <tca>: " + k);
                }
            }
            cur_lens.has_calibrations = true;
            cur_lens.calib_tca.push_back(tc);
            return true;
        }
        if (name == "vignetting") {
            if (ctx != "calibration" || !has_lens) return fail("inappropriate context for <vignetting>");
            CalibVignetting vc;
            vc.attr = calib_attr;
            for (const auto& [k, v] : attrs) {
                if (k == "model") {
                    if (v == "none") vc.model = VignettingModel::None;
                    else if (v == "pa") vc.model = VignettingModel::Pa;
                    else if (v == "acm") vc.model = VignettingModel::Acm;
                    else return fail("bad vignetting model: " + v);
                } else {
                    const float fv = static_cast<float>(c_atof(v));
                    if (k == "focal") vc.focal = fv;
                    else if (k == "aperture") vc.aperture = fv;
                    else if (k == "distance") vc.distance = fv;
                    else if (k == "k1" || k == "alpha1") vc.terms[0] = fv;
                    else if (k == "k2" || k == "alpha2") vc.terms[1] = fv;
                    else if (k == "k3" || k == "alpha3") vc.terms[2] = fv;
                    else return fail("unknown attribute on <vignetting>: " + k);
                }
            }
            cur_lens.has_calibrations = true;
            cur_lens.calib_vignetting.push_back(vc);
            return true;
        }
        if (name == "crop") {
            if (ctx != "calibration" || !has_lens) return fail("inappropriate context for <crop>");
            float focal = 0.0f;
            for (const auto& [k, v] : attrs) {
                if (k == "focal") focal = static_cast<float>(c_atof(v));
                else if (k == "mode") {
                    if (v != "no_crop" && v != "crop_rectangle" && v != "crop_circle") {
                        return fail("bad crop mode: " + v);
                    }
                } else if (k != "left" && k != "right" && k != "top" && k != "bottom") {
                    return fail("unknown attribute on <crop>: " + k);
                }
            }
            cur_lens.has_calibrations = true;
            if (focal > 0.0f) cur_lens.extra_calib_focals.push_back(focal);
            return true;
        }
        if (name == "field_of_view") {
            if (ctx != "calibration" || !has_lens) return fail("inappropriate context for <field_of_view>");
            float focal = 0.0f;
            for (const auto& [k, v] : attrs) {
                if (k == "focal") focal = static_cast<float>(c_atof(v));
                else if (k != "fov") return fail("unknown attribute on <field_of_view>: " + k);
            }
            cur_lens.has_calibrations = true;
            if (focal > 0.0f) cur_lens.extra_calib_focals.push_back(focal);
            return true;
        }
        if (name == "maker" || name == "model" || name == "variant" || name == "name") {
            cur_lang.clear();
            for (const auto& [k, v] : attrs) {
                if (k == "lang") cur_lang = v;
                else return fail("unknown attribute on <" + std::string(name) + ">: " + k);
            }
            return true;
        }
        if (name == "compat" || name == "cropfactor" || name == "aspect-ratio") {
            return no_attrs();
        }
        return fail("unknown XML element <" + std::string(name) + ">");
    }

    bool handle_text(std::string_view raw_text) {
        if (stack.empty()) return true;
        while (!raw_text.empty() && is_xml_ws(raw_text.front())) raw_text.remove_prefix(1);
        while (!raw_text.empty() && is_xml_ws(raw_text.back())) raw_text.remove_suffix(1);
        if (raw_text.empty()) {
            cur_lang.clear();
            return true;
        }
        const std::string text = decode_entities(raw_text);
        const std::string& ctx = stack.back();

        if (ctx == "name") {
            if (!has_mount) return fail("wrong context for <name>");
            cur_mount.name.set(text, cur_lang);
        } else if (ctx == "maker") {
            if (has_camera) cur_camera.maker.set(text, cur_lang);
            else if (has_lens) cur_lens.maker.set(text, cur_lang);
            else return fail("wrong context for <maker>");
        } else if (ctx == "model") {
            if (has_camera) cur_camera.model.set(text, cur_lang);
            else if (has_lens) cur_lens.model.set(text, cur_lang);
            else return fail("wrong context for <model>");
        } else if (ctx == "variant") {
            if (!has_camera) return fail("wrong context for <variant>");
            cur_camera.variant.set(text, cur_lang);
        } else if (ctx == "mount") {
            if (has_camera) cur_camera.mount = text;
            else if (has_lens) cur_lens.mounts.push_back(text);
            else return fail("wrong context for <mount>");
        } else if (ctx == "compat") {
            if (!has_mount) return fail("wrong context for <compat>");
            cur_mount.compats.push_back(text);
        } else if (ctx == "cropfactor") {
            const float cf = static_cast<float>(c_atof(text));
            if (has_camera) cur_camera.crop_factor = cf;
            else if (has_lens) {
                calib_attr.crop_factor = cf;
                cur_lens.crop_factor = cf;
            } else {
                return fail("wrong context for <cropfactor>");
            }
        } else if (ctx == "aspect-ratio") {
            if (!has_lens) return fail("wrong context for <aspect-ratio>");
            const size_t colon = text.find(':');
            float ar = 1.5f;
            if (colon != std::string::npos) {
                const double num = c_atof(std::string_view(text).substr(0, colon));
                const double den = c_atof(std::string_view(text).substr(colon + 1));
                ar = den > 0.0 ? static_cast<float>(num / den) : 0.0f;
            } else {
                ar = static_cast<float>(c_atof(text));
            }
            calib_attr.aspect_ratio = ar;
            cur_lens.aspect_ratio = ar;
        } else if (ctx == "type") {
            if (!has_lens) return fail("wrong context for <type>");
            if (lf_strcmp(text, "rectilinear") == 0) cur_lens.type = LensType::Rectilinear;
            else if (lf_strcmp(text, "fisheye") == 0) cur_lens.type = LensType::Fisheye;
            else if (lf_strcmp(text, "panoramic") == 0) cur_lens.type = LensType::Panoramic;
            else if (lf_strcmp(text, "equirectangular") == 0) cur_lens.type = LensType::Equirectangular;
            else if (lf_strcmp(text, "orthographic") == 0) cur_lens.type = LensType::FisheyeOrthographic;
            else if (lf_strcmp(text, "stereographic") == 0) cur_lens.type = LensType::FisheyeStereographic;
            else if (lf_strcmp(text, "equisolid") == 0) cur_lens.type = LensType::FisheyeEquisolid;
            else if (lf_strcmp(text, "fisheye_thoby") == 0) cur_lens.type = LensType::FisheyeThoby;
            else return fail("invalid lens type: " + text);
        }
        cur_lang.clear();
        return true;
    }

    bool end_element(std::string_view name) {
        if (stack.empty() || stack.back() != name) return fail("mismatched closing tag </" + std::string(name) + ">");
        stack.pop_back();
        if (name == "mount" && has_mount) {
            if (cur_mount.name.empty()) return fail("invalid mount definition");
            local_mounts.push_back(std::move(cur_mount));
            has_mount = false;
        } else if (name == "camera") {
            if (!has_camera || cur_camera.maker.empty() || cur_camera.model.empty() ||
                cur_camera.mount.empty() || !(cur_camera.crop_factor > 0.0f)) {
                return fail("invalid camera definition");
            }
            local_cameras.push_back(std::move(cur_camera));
            has_camera = false;
        } else if (name == "lens") {
            if (!has_lens) return fail("unexpected </lens>");
            cur_lens.guess_parameters();
            if (cur_lens.model.empty() || cur_lens.mounts.empty() ||
                cur_lens.min_focal > cur_lens.max_focal ||
                (cur_lens.max_aperture > 0.0f && cur_lens.min_aperture > cur_lens.max_aperture) ||
                !(cur_lens.crop_factor > 0.0f) || cur_lens.aspect_ratio < 1.0f) {
                return fail("invalid lens definition");
            }
            for (auto& d : cur_lens.calib_distortion) {
                d.attr.crop_factor = cur_lens.crop_factor;
                d.attr.aspect_ratio = cur_lens.aspect_ratio;
            }
            for (auto& t : cur_lens.calib_tca) {
                t.attr.crop_factor = cur_lens.crop_factor;
                t.attr.aspect_ratio = cur_lens.aspect_ratio;
            }
            for (auto& v : cur_lens.calib_vignetting) {
                v.attr.crop_factor = cur_lens.crop_factor;
                v.attr.aspect_ratio = cur_lens.aspect_ratio;
            }
            local_lenses.push_back(std::move(cur_lens));
            has_lens = false;
        }
        return true;
    }

    bool parse(std::string_view xml) {
        size_t pos = 0;
        if (xml.size() >= 3 && static_cast<uint8_t>(xml[0]) == 0xEF &&
            static_cast<uint8_t>(xml[1]) == 0xBB && static_cast<uint8_t>(xml[2]) == 0xBF) {
            pos = 3;
        }
        const size_t n = xml.size();
        while (pos < n) {
            const size_t lt = xml.find('<', pos);
            if (lt == std::string_view::npos) {
                if (!handle_text(xml.substr(pos))) return false;
                break;
            }
            if (lt > pos && !handle_text(xml.substr(pos, lt - pos))) return false;

            pos = lt + 1;
            if (pos >= n) return fail("unterminated XML markup");
            if (xml.substr(pos, 3) == "!--") {
                const size_t end = xml.find("-->", pos + 3);
                if (end == std::string_view::npos) return fail("unterminated XML comment");
                pos = end + 3;
                continue;
            }
            if (xml[pos] == '?') {
                const size_t end = xml.find("?>", pos + 1);
                if (end == std::string_view::npos) return fail("unterminated XML processing instruction");
                pos = end + 2;
                continue;
            }
            if (xml.substr(pos, 8) == "![CDATA[") {
                const size_t end = xml.find("]]>", pos + 8);
                if (end == std::string_view::npos) return fail("unterminated CDATA");
                if (!handle_text(xml.substr(pos + 8, end - (pos + 8)))) return false;
                pos = end + 3;
                continue;
            }
            if (xml[pos] == '!') {
                size_t depth = 1;
                size_t p = pos + 1;
                while (p < n && depth > 0) {
                    if (xml[p] == '<') ++depth;
                    else if (xml[p] == '>') --depth;
                    ++p;
                }
                if (depth != 0) return fail("unterminated DOCTYPE/declaration");
                pos = p;
                continue;
            }
            if (xml[pos] == '/') {
                ++pos;
                while (pos < n && is_xml_ws(xml[pos])) ++pos;
                const size_t start = pos;
                while (pos < n && !is_xml_ws(xml[pos]) && xml[pos] != '>') ++pos;
                const std::string_view tag = xml.substr(start, pos - start);
                while (pos < n && is_xml_ws(xml[pos])) ++pos;
                if (pos >= n || xml[pos] != '>') return fail("malformed closing tag");
                ++pos;
                if (!end_element(tag)) return false;
                continue;
            }

            // Start tag
            const size_t tag_start = pos;
            while (pos < n && !is_xml_ws(xml[pos]) && xml[pos] != '>' && xml[pos] != '/') ++pos;
            const std::string_view tag = xml.substr(tag_start, pos - tag_start);
            if (tag.empty()) return fail("empty XML tag name");

            AttrList attrs;
            bool self_close = false;
            while (pos < n) {
                while (pos < n && is_xml_ws(xml[pos])) ++pos;
                if (pos >= n) return fail("unterminated start tag");
                if (xml[pos] == '>') { ++pos; break; }
                if (pos + 1 < n && xml[pos] == '/' && xml[pos + 1] == '>') {
                    self_close = true;
                    pos += 2;
                    break;
                }
                const size_t ak_start = pos;
                while (pos < n && !is_xml_ws(xml[pos]) && xml[pos] != '=' && xml[pos] != '>' && xml[pos] != '/') ++pos;
                const std::string_view ak = xml.substr(ak_start, pos - ak_start);
                while (pos < n && is_xml_ws(xml[pos])) ++pos;
                if (pos >= n || xml[pos] != '=') return fail("expected '=' in attribute");
                ++pos;
                while (pos < n && is_xml_ws(xml[pos])) ++pos;
                if (pos >= n || (xml[pos] != '"' && xml[pos] != '\'')) return fail("expected quoted attribute value");
                const char quote = xml[pos++];
                const size_t av_start = pos;
                const size_t av_end = xml.find(quote, pos);
                if (av_end == std::string_view::npos) return fail("unterminated attribute value");
                attrs.emplace_back(std::string(ak), decode_entities(xml.substr(av_start, av_end - av_start)));
                pos = av_end + 1;
            }
            if (!start_element(tag, attrs)) return false;
            if (self_close && !end_element(tag)) return false;
        }
        if (!stack.empty()) return fail("unclosed XML element <" + stack.back() + ">");
        return true;
    }
};

} // namespace

void MlString::set(std::string_view val, std::string_view lang) {
    if (val.empty() && lang.empty() && def.empty() && langs.empty()) return;
    if (lang.empty()) {
        def.assign(val);
        return;
    }
    for (auto& [k, v] : langs) {
        if (k == lang) {
            v.assign(val);
            return;
        }
    }
    langs.emplace_back(std::string(lang), std::string(val));
}

const std::string& MlString::get() const {
    static const std::string kEmpty;
    for (const auto& [k, v] : langs) {
        if (k == "en") return v;
    }
    if (!def.empty()) return def;
    if (!langs.empty()) return langs.front().second;
    return kEmpty;
}

const std::string& MlString::primary() const {
    static const std::string kEmpty;
    if (!def.empty()) return def;
    if (!langs.empty()) return langs.front().second;
    return kEmpty;
}

int lf_strcmp(std::string_view s1, std::string_view s2) {
    if (s1.empty() && s2.empty()) return 0;
    if (s1.empty()) return -1;
    if (s2.empty()) return +1;

    size_t p1 = 0, p2 = 0;
    bool begin = true;
    for (;;) {
        auto next_norm = [&](std::string_view sv, size_t& pos) -> uint32_t {
            for (;;) {
                if (pos >= sv.size()) return 0;
                uint32_t c = next_utf8(sv, pos);
                if (is_unicode_ws(c)) {
                    while (pos < sv.size()) {
                        const size_t save = pos;
                        if (!is_unicode_ws(next_utf8(sv, pos))) {
                            pos = save;
                            break;
                        }
                    }
                    if (begin) continue;
                    return ' ';
                }
                return fold_codepoint(c);
            }
        };

        const uint32_t c1 = next_norm(s1, p1);
        const uint32_t c2 = next_norm(s2, p2);
        begin = false;

        if (c1 == c2) {
            if (c1 == 0) return 0;
            continue;
        }
        auto rest_ws = [&](std::string_view sv, size_t pos) -> bool {
            while (pos < sv.size()) {
                if (!is_unicode_ws(next_utf8(sv, pos))) return false;
            }
            return true;
        };
        if (c2 == 0 && c1 == ' ') return rest_ws(s1, p1) ? 0 : +1;
        if (c1 == 0 && c2 == ' ') return rest_ws(s2, p2) ? 0 : -1;
        return static_cast<int>(c1) - static_cast<int>(c2);
    }
}

void Lens::guess_parameters() {
    float minf = std::numeric_limits<float>::max();
    float maxf = std::numeric_limits<float>::min();
    float mina = std::numeric_limits<float>::max();
    float maxa = std::numeric_limits<float>::min();

    const std::string& model_str = model.primary();
    if (!model_str.empty() && (min_aperture == 0.0f || min_focal == 0.0f) &&
        model_str.find("adapter") == std::string::npos &&
        model_str.find("reducer") == std::string::npos &&
        model_str.find("booster") == std::string::npos &&
        model_str.find("extender") == std::string::npos &&
        model_str.find("converter") == std::string::npos &&
        model_str.find("magnifier") == std::string::npos &&
        !has_extender_magnification(model_str)) {
        if (!try_pattern_1(model_str, minf, maxf, mina)) {
            if (!try_pattern_2(model_str, minf, maxf, mina)) {
                try_pattern_3(model_str, minf, maxf, mina);
            }
        }
    }

    if (min_aperture == 0.0f || min_focal == 0.0f) {
        auto update_f = [&](float f) {
            if (f < minf) minf = f;
            if (f > maxf) maxf = f;
        };
        for (const auto& c : calib_distortion) update_f(c.focal);
        for (const auto& c : calib_tca) update_f(c.focal);
        for (const auto& c : calib_vignetting) {
            update_f(c.focal);
            if (c.aperture < mina) mina = c.aperture;
            if (c.aperture > maxa) maxa = c.aperture;
        }
        for (float f : extra_calib_focals) update_f(f);
    }

    if (minf != std::numeric_limits<float>::max() && min_focal == 0.0f) min_focal = minf;
    if (maxf != std::numeric_limits<float>::min() && max_focal == 0.0f) max_focal = maxf;
    if (mina != std::numeric_limits<float>::max() && min_aperture == 0.0f) min_aperture = mina;
    if (maxa != std::numeric_limits<float>::min() && max_aperture == 0.0f) max_aperture = maxa;
    if (max_focal == 0.0f) max_focal = min_focal;
}

bool Lens::interpolate_distortion(float crop, float focal, CalibDistortion& out) const {
    if (calib_distortion.empty()) return false;
    const float r = crop / crop_factor;
    if (r < 0.96f) return false;

    const CalibDistortion* spline[4]{};
    float spline_dist[4] = {
        -std::numeric_limits<float>::max(), -std::numeric_limits<float>::max(),
        std::numeric_limits<float>::max(), std::numeric_limits<float>::max()
    };
    DistortionModel dm = DistortionModel::None;

    for (const auto& c : calib_distortion) {
        if (c.model == DistortionModel::None) continue;
        if (dm == DistortionModel::None) dm = c.model;
        else if (dm != c.model) continue;

        const float df = focal - c.focal;
        if (df == 0.0f) {
            out = c;
            return true;
        }
        insert_spline(spline, spline_dist, df, &c);
    }

    if (!spline[1] || !spline[2]) {
        if (spline[1]) out = *spline[1];
        else if (spline[2]) out = *spline[2];
        else return false;
        out.attr = {crop_factor, aspect_ratio};
        return true;
    }

    out.model = dm;
    out.focal = focal;
    out.attr = {crop_factor, aspect_ratio};
    const float t = (focal - spline[1]->focal) / (spline[2]->focal - spline[1]->focal);
    constexpr float kMax = std::numeric_limits<float>::max();
    out.real_focal = lf_hermite_interpolate(
        spline[0] ? spline[0]->real_focal : kMax,
        spline[1]->real_focal, spline[2]->real_focal,
        spline[3] ? spline[3]->real_focal : kMax, t);

    const float nanv = std::numeric_limits<float>::quiet_NaN();
    for (size_t i = 0; i < out.terms.size(); ++i) {
        float values[5] = {
            spline[0] ? spline[0]->focal : nanv,
            spline[1]->focal,
            spline[2]->focal,
            spline[3] ? spline[3]->focal : nanv,
            focal
        };
        parameter_scales(values, 5, ModKind::Distortion, static_cast<int>(dm), i);
        out.terms[i] = lf_hermite_interpolate(
            spline[0] ? spline[0]->terms[i] * values[0] : kMax,
            spline[1]->terms[i] * values[1],
            spline[2]->terms[i] * values[2],
            spline[3] ? spline[3]->terms[i] * values[3] : kMax, t) / values[4];
    }
    return true;
}

bool Lens::interpolate_tca(float crop, float focal, CalibTca& out) const {
    if (calib_tca.empty()) return false;
    const float r = crop / crop_factor;
    if (r < 0.96f) return false;

    const CalibTca* spline[4]{};
    float spline_dist[4] = {
        -std::numeric_limits<float>::max(), -std::numeric_limits<float>::max(),
        std::numeric_limits<float>::max(), std::numeric_limits<float>::max()
    };
    TcaModel tm = TcaModel::None;

    for (const auto& c : calib_tca) {
        if (c.model == TcaModel::None) continue;
        if (tm == TcaModel::None) tm = c.model;
        else if (tm != c.model) continue;

        const float df = focal - c.focal;
        if (df == 0.0f) {
            out = c;
            out.attr = {crop_factor, aspect_ratio};
            return true;
        }
        insert_spline(spline, spline_dist, df, &c);
    }

    if (!spline[1] || !spline[2]) {
        if (spline[1]) out = *spline[1];
        else if (spline[2]) out = *spline[2];
        else return false;
        out.attr = {crop_factor, aspect_ratio};
        return true;
    }

    out.model = tm;
    out.focal = focal;
    out.attr = {crop_factor, aspect_ratio};
    const float t = (focal - spline[1]->focal) / (spline[2]->focal - spline[1]->focal);
    constexpr float kMax = std::numeric_limits<float>::max();
    const float nanv = std::numeric_limits<float>::quiet_NaN();
    for (size_t i = 0; i < out.terms.size(); ++i) {
        float values[5] = {
            spline[0] ? spline[0]->focal : nanv,
            spline[1]->focal,
            spline[2]->focal,
            spline[3] ? spline[3]->focal : nanv,
            focal
        };
        parameter_scales(values, 5, ModKind::Tca, static_cast<int>(tm), i);
        out.terms[i] = lf_hermite_interpolate(
            spline[0] ? spline[0]->terms[i] * values[0] : kMax,
            spline[1]->terms[i] * values[1],
            spline[2]->terms[i] * values[2],
            spline[3] ? spline[3]->terms[i] * values[3] : kMax, t) / values[4];
    }
    return true;
}

bool Lens::interpolate_vignetting(float crop, float focal, float aperture, float distance,
                                  CalibVignetting& out) const {
    if (calib_vignetting.empty()) return false;
    const float r = crop / crop_factor;
    if (r < 0.96f) return false;

    VignettingModel vm = VignettingModel::None;
    out = CalibVignetting{};
    out.focal = focal;
    out.aperture = aperture;
    out.distance = distance;
    out.attr = {crop_factor, aspect_ratio};

    float total_weight = 0.0f;
    float smallest_dist = std::numeric_limits<float>::max();
    constexpr float kPower = 3.5f;

    for (const auto& c : calib_vignetting) {
        if (c.model == VignettingModel::None) continue;
        if (vm == VignettingModel::None) {
            vm = c.model;
            out.model = vm;
        } else if (vm != c.model) {
            continue;
        }
        const float dist = vignetting_distance(*this, c, focal, aperture, distance);
        if (dist < 0.0001f) {
            out = c;
            out.attr = {crop_factor, aspect_ratio};
            return true;
        }
        smallest_dist = std::min(smallest_dist, dist);
        const float weight = std::fabs(1.0f / std::pow(dist, kPower));
        for (size_t i = 0; i < out.terms.size(); ++i) {
            float values[1] = {c.focal};
            parameter_scales(values, 1, ModKind::Vignetting, static_cast<int>(vm), i);
            out.terms[i] += weight * c.terms[i] * values[0];
        }
        total_weight += weight;
    }

    if (smallest_dist > 1.0f || !(total_weight > 0.0f)) return false;

    for (size_t i = 0; i < out.terms.size(); ++i) {
        float values[1] = {focal};
        parameter_scales(values, 1, ModKind::Vignetting, static_cast<int>(vm), i);
        out.terms[i] /= total_weight * values[0];
    }
    return true;
}

bool Database::load_xml(std::string_view xml, std::string* error) {
    XmlParser parser;
    parser.db = this;
    if (!parser.parse(xml)) {
        if (error) *error = parser.error;
        return false;
    }
    mounts_.insert(mounts_.end(), std::make_move_iterator(parser.local_mounts.begin()),
                   std::make_move_iterator(parser.local_mounts.end()));
    cameras_.insert(cameras_.end(), std::make_move_iterator(parser.local_cameras.begin()),
                    std::make_move_iterator(parser.local_cameras.end()));
    lenses_.insert(lenses_.end(), std::make_move_iterator(parser.local_lenses.begin()),
                   std::make_move_iterator(parser.local_lenses.end()));
    return true;
}

bool Database::load_directory(const std::filesystem::path& dir, std::string* error) {
    std::error_code ec;
    if (!std::filesystem::is_directory(dir, ec)) {
        if (error) *error = "lens database directory not found";
        return false;
    }
    std::vector<std::filesystem::path> files;
    for (const auto& entry : std::filesystem::directory_iterator(dir, ec)) {
        if (!entry.is_regular_file()) continue;
        if (entry.path().extension() == ".xml") files.push_back(entry.path());
    }
    if (ec) {
        if (error) *error = ec.message();
        return false;
    }
    std::sort(files.begin(), files.end());
    bool loaded_any = false;
    std::string last_err;
    for (const auto& file : files) {
        std::ifstream in(file, std::ios::binary);
        if (!in) continue;
        std::string contents((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
        std::string err;
        if (load_xml(contents, &err)) loaded_any = true;
        else last_err = file.filename().string() + ": " + err;
    }
    if (!loaded_any && error) {
        *error = last_err.empty() ? "no valid XML lens database files loaded" : last_err;
    }
    return loaded_any;
}

const Mount* Database::find_mount(std::string_view name) const {
    for (const auto& m : mounts_) {
        if (lf_strcmp(m.name.primary(), name) == 0) return &m;
    }
    return nullptr;
}

std::vector<const Camera*> Database::find_cameras(const char* maker, const char* model) const {
    const std::string_view mk = maker ? std::string_view(maker) : std::string_view{};
    const std::string_view md = model ? std::string_view(model) : std::string_view{};
    std::vector<const Camera*> out;
    for (const auto& c : cameras_) {
        if (!mk.empty() && lf_strcmp(c.maker.primary(), mk) != 0) continue;
        if (!md.empty() && lf_strcmp(c.model.primary(), md) != 0) continue;
        out.push_back(&c);
    }
    std::sort(out.begin(), out.end(), [](const Camera* a, const Camera* b) {
        if (!a->maker.empty() && !b->maker.empty()) {
            const int cmp = lf_strcmp(a->maker.primary(), b->maker.primary());
            if (cmp != 0) return cmp < 0;
        }
        return lf_strcmp(a->model.primary(), b->model.primary()) < 0;
    });
    return out;
}

std::vector<LensMatch> Database::find_lenses(const Camera* camera, const char* maker, const char* model) const {
    Lens pattern;
    if (maker && *maker) pattern.maker.set(maker);
    if (model && *model) pattern.model.set(model);
    pattern.guess_parameters();

    FuzzyStrCmp fuzzy(pattern.model.primary());
    const std::vector<std::string>* compat_mounts = nullptr;
    if (camera && !camera->mount.empty()) {
        if (const Mount* m = find_mount(camera->mount)) compat_mounts = &m->compats;
    }

    std::vector<LensMatch> out;
    for (const auto& l : lenses_) {
        const int s = match_score(pattern, l, camera, fuzzy, compat_mounts);
        if (s > 0) out.push_back(LensMatch{&l, s});
    }
    std::stable_sort(out.begin(), out.end(), [](const LensMatch& a, const LensMatch& b) {
        return a.score > b.score;
    });
    return out;
}

Modifier::Modifier(const Lens& lens, float focal, float crop, int width, int height)
    : crop_(crop), focal_(focal), lens_(&lens) {
    width_ = double(width >= 2 ? width - 1 : 1);
    height_ = double(height >= 2 ? height - 1 : 1);

    CalibDistortion lcd;
    real_focal_ = lens.interpolate_distortion(crop, focal, lcd) ? double(lcd.real_focal) : double(focal);
    norm_scale_ = std::hypot(36.0, 24.0) / double(crop) /
                  std::hypot(width_ + 1.0, height_ + 1.0) / real_focal_;
    norm_unscale_ = 1.0 / norm_scale_;

    const double min_dim = std::min(width_, height_);
    center_x_ = (width_ / 2.0 + min_dim / 2.0 * double(lens.center_x)) * norm_scale_;
    center_y_ = (height_ / 2.0 + min_dim / 2.0 * double(lens.center_y)) * norm_scale_;
}

bool Modifier::enable_distortion() {
    CalibDistortion lcd;
    if (!lens_ || !lens_->interpolate_distortion(crop_, focal_, lcd)) return false;
    if (lcd.model == DistortionModel::None) return false;
    dist_ = rescale_distortion(lcd, real_focal_);
    has_distortion_ = true;
    return true;
}

bool Modifier::enable_tca() {
    CalibTca lctca;
    if (!lens_ || !lens_->interpolate_tca(crop_, focal_, lctca)) return false;
    if (lctca.model == TcaModel::None) return false;
    tca_ = rescale_tca(lctca, real_focal_);
    has_tca_ = true;
    return true;
}

bool Modifier::enable_vignetting(float aperture, float distance) {
    CalibVignetting lcv;
    if (!lens_ || !lens_->interpolate_vignetting(crop_, focal_, aperture, distance, lcv)) return false;
    if (lcv.model == VignettingModel::None) return false;
    vig_ = rescale_vignetting(lcv, real_focal_);
    has_vignetting_ = true;
    return true;
}

void Modifier::apply_distortion_only(float* xy) const {
    if (!has_distortion_) return;
    const float x = xy[0];
    const float y = xy[1];
    switch (dist_.model) {
        case DistortionModel::Poly3: {
            const float poly2 = dist_.terms[0] * (x * x + y * y) + 1.0f;
            xy[0] = x * poly2;
            xy[1] = y * poly2;
            break;
        }
        case DistortionModel::Poly5: {
            const float ru2 = x * x + y * y;
            const float poly4 = 1.0f + dist_.terms[0] * ru2 + dist_.terms[1] * ru2 * ru2;
            xy[0] = x * poly4;
            xy[1] = y * poly4;
            break;
        }
        case DistortionModel::PtLens: {
            const float ru2 = x * x + y * y;
            const float r = std::sqrt(ru2);
            const float poly3 = dist_.terms[0] * ru2 * r + dist_.terms[1] * ru2 + dist_.terms[2] * r + 1.0f;
            xy[0] = x * poly3;
            xy[1] = y * poly3;
            break;
        }
        case DistortionModel::Acm: {
            const float ru2 = x * x + y * y;
            const float ru4 = ru2 * ru2;
            const float common = 1.0f + dist_.terms[0] * ru2 + dist_.terms[1] * ru4 +
                                 dist_.terms[2] * ru4 * ru2 +
                                 2.0f * (dist_.terms[3] * y + dist_.terms[4] * x);
            xy[0] = x * common + dist_.terms[4] * ru2;
            xy[1] = y * common + dist_.terms[3] * ru2;
            break;
        }
        default:
            break;
    }
}

float Modifier::auto_scale() const {
    const float subpixel_scale = has_tca_ ? 1.001f : 1.0f;
    if (!has_distortion_) return subpixel_scale;

    const double max_x = width_ / 2.0 * norm_scale_;
    const double max_y = height_ / 2.0 * norm_scale_;
    auto residual = [&](const float coord[2]) -> double {
        double res = coord[0] - max_x;
        res = std::max(res, -max_x - coord[0]);
        res = std::max(res, coord[1] - max_y);
        res = std::max(res, -max_y - coord[1]);
        return res;
    };

    struct TestPoint { float angle, dist; } pts[8];
    pts[1].angle = float(std::atan2(height_, width_));
    pts[3].angle = float(kPi - double(pts[1].angle));
    pts[5].angle = float(kPi + double(pts[1].angle));
    pts[7].angle = float(2.0 * kPi - double(pts[1].angle));
    pts[0].angle = 0.0f;
    pts[2].angle = float(kPi / 2.0);
    pts[4].angle = float(kPi);
    pts[6].angle = float(kPi * 3.0 / 2.0);

    pts[1].dist = pts[3].dist = pts[5].dist = pts[7].dist =
        float(std::sqrt(width_ * width_ + height_ * height_) * 0.5 * norm_scale_);
    pts[0].dist = pts[4].dist = float(width_ * 0.5 * norm_scale_);
    pts[2].dist = pts[6].dist = float(height_ * 0.5 * norm_scale_);

    float scale = 0.01f;
    for (int i = 0; i < 8; ++i) {
        const double sa = std::sin(pts[i].angle);
        const double ca = std::cos(pts[i].angle);
        float ru = pts[i].dist;
        float dx = 0.0001f;
        float transformed_distance = -1.0f;
        for (int countdown = 50; ; --countdown) {
            float res[2] = { float(ca * ru), float(sa * ru) };
            apply_distortion_only(res);
            const double rd = residual(res);
            if (rd > -kNewtonEps * 100.0 && rd < kNewtonEps * 100.0) {
                transformed_distance = ru;
                break;
            }
            if (!countdown) {
                transformed_distance = -1.0f;
                break;
            }
            float res1[2] = { float(ca * (ru + dx)), float(sa * (ru + dx)) };
            apply_distortion_only(res1);
            const double rd1 = residual(res1);
            if (std::fabs(rd1 - rd) < 0.00001) {
                dx *= 2.0f;
                continue;
            }
            const double prime = (rd1 - rd) / double(dx);
            ru -= float(rd / prime);
        }
        const float point_scale = pts[i].dist / transformed_distance;
        if (point_scale > scale) scale = point_scale;
    }

    scale *= 1.001f;
    scale *= subpixel_scale;
    return scale;
}

void Modifier::enable_scaling(float scale) {
    if (scale == 1.0f) return;
    if (scale == 0.0f) {
        scale = auto_scale();
        if (scale == 0.0f) return;
    }
    scale_factor_ = 1.0f / scale;
    has_scale_ = true;
}

bool Modifier::apply_vignetting_row(float y_in, int width, float* gains_rgb) const {
    if (!has_vignetting_ || width <= 0) return false;
    float x = float(-center_x_);
    const float y = float(double(y_in) * norm_scale_ - center_y_);
    const float ns = float(norm_scale_);
    float r2 = x * x + y * y;
    const float d1 = 2.0f * ns;
    const float d2 = ns * ns;
    const float k1 = vig_.terms[0];
    const float k2 = vig_.terms[1];
    const float k3 = vig_.terms[2];

    for (int i = 0; i < width; ++i) {
        const float r4 = r2 * r2;
        const float r6 = r4 * r2;
        const float c = 1.0f + k1 * r2 + k2 * r4 + k3 * r6;
        const float g = std::max(0.0f, 1.0f / c);
        gains_rgb[3 * i + 0] *= g;
        gains_rgb[3 * i + 1] *= g;
        gains_rgb[3 * i + 2] *= g;
        r2 += d1 * x + d2;
        x += ns;
    }
    return true;
}

bool Modifier::apply_subpixel_geometry_row(float y_in, int width, float* coords6) const {
    if ((!has_distortion_ && !has_tca_ && !has_scale_) || width <= 0) return false;
    const float ns = float(norm_scale_);
    const float nus = float(norm_unscale_);
    const float cx = float(center_x_);
    const float cy = float(center_y_);
    float x = float(-center_x_);
    const float y = float(double(y_in) * norm_scale_ - center_y_);

    for (int i = 0; i < width; ++i, x += ns) {
        float* c = coords6 + size_t(i) * 6;
        float vx = x;
        float vy = y;
        if (has_scale_) {
            vx *= scale_factor_;
            vy *= scale_factor_;
        }
        float dxy[2] = {vx, vy};
        if (has_distortion_) apply_distortion_only(dxy);

        c[0] = c[2] = c[4] = dxy[0];
        c[1] = c[3] = c[5] = dxy[1];

        if (has_tca_) {
            switch (tca_.model) {
                case TcaModel::Linear:
                    c[0] *= tca_.terms[0];
                    c[1] *= tca_.terms[0];
                    c[4] *= tca_.terms[1];
                    c[5] *= tca_.terms[1];
                    break;
                case TcaModel::Poly3: {
                    const float vr = tca_.terms[0], vb = tca_.terms[1];
                    const float cr = tca_.terms[2], cb = tca_.terms[3];
                    const float br = tca_.terms[4], bb = tca_.terms[5];
                    if (cr == 0.0f && cb == 0.0f) {
                        const float ru2r = c[0] * c[0] + c[1] * c[1];
                        const float pr = br * ru2r + vr;
                        c[0] *= pr; c[1] *= pr;
                        const float ru2b = c[4] * c[4] + c[5] * c[5];
                        const float pb = bb * ru2b + vb;
                        c[4] *= pb; c[5] *= pb;
                    } else {
                        const float ru2r = c[0] * c[0] + c[1] * c[1];
                        const float pr = br * ru2r + cr * std::sqrt(ru2r) + vr;
                        c[0] *= pr; c[1] *= pr;
                        const float ru2b = c[4] * c[4] + c[5] * c[5];
                        const float pb = bb * ru2b + cb * std::sqrt(ru2b) + vb;
                        c[4] *= pb; c[5] *= pb;
                    }
                    break;
                }
                case TcaModel::Acm: {
                    const float ru2r = c[0] * c[0] + c[1] * c[1];
                    const float ru4r = ru2r * ru2r;
                    const float comr = 1.0f + tca_.terms[2] * ru2r + tca_.terms[4] * ru4r +
                                       tca_.terms[6] * ru4r * ru2r +
                                       2.0f * (tca_.terms[8] * c[1] + tca_.terms[10] * c[0]);
                    const float rx = tca_.terms[0] * (c[0] * comr + tca_.terms[10] * ru2r);
                    const float ry = tca_.terms[0] * (c[1] * comr + tca_.terms[8] * ru2r);
                    c[0] = rx; c[1] = ry;

                    const float ru2b = c[4] * c[4] + c[5] * c[5];
                    const float ru4b = ru2b * ru2b;
                    const float comb = 1.0f + tca_.terms[3] * ru2b + tca_.terms[5] * ru4b +
                                       tca_.terms[7] * ru4b * ru2b +
                                       2.0f * (tca_.terms[9] * c[5] + tca_.terms[11] * c[4]);
                    const float bx = tca_.terms[1] * (c[4] * comb + tca_.terms[11] * ru2b);
                    const float by = tca_.terms[1] * (c[5] * comb + tca_.terms[9] * ru2b);
                    c[4] = bx; c[5] = by;
                    break;
                }
                default:
                    break;
            }
        }

        for (int ch = 0; ch < 3; ++ch) {
            c[ch * 2 + 0] = (c[ch * 2 + 0] + cx) * nus;
            c[ch * 2 + 1] = (c[ch * 2 + 1] + cy) * nus;
        }
    }
    return true;
}

} // namespace spkhost::lensdb
