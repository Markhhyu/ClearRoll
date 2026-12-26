// Synthetic, CPU only. Link in place of the spk_host_optical_dodge_burn test main.
// Called with one fresh directory under an existing, isolated output root.
#include "local_adjust.hpp"
#include "optical_dodge_burn.hpp"
#include "subject_mask.hpp"

#include <algorithm>
#include <bit>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using namespace spkhost;
namespace fs = std::filesystem;
constexpr unsigned W = 256, H = 128, N = W * H;
constexpr auto matte_id = "synthetic-vertical-128";
static_assert(sizeof(float) == 4 && std::numeric_limits<float>::is_iec559);
static_assert(std::endian::native == std::endian::little);

void check(bool ok, const std::string& what) {
    if (!ok) throw std::runtime_error(what);
}

bool equal_ev(const std::vector<float>& a, const std::vector<float>& b) {
    return a.size() == N && b.size() == N && !std::memcmp(a.data(), b.data(), N * sizeof(float));
}

struct Recipe {
    std::vector<LocalLayer> layers;
    std::string wire;
};

Recipe decode(const std::string& array, bool legacy = false) {
    spk::Json object;
    const std::string field = legacy ? "localAdjustments" : "opticalDodgeBurn";
    std::string error;
    if (!spk::Json::parse("{\"" + field + "\":" + array + "}", object, error))
        throw std::runtime_error(error);
    Recipe result;
    if (!parse_dodge_burn_layers(object, result.layers, error)) throw std::runtime_error(error);
    if (legacy) {
        check(result.layers.empty(), "legacy layer activated optical map");
        if (!parse_local_layers(object, result.layers, error)) throw std::runtime_error(error);
    }
    result.wire = object.at(field).dump();
    return result;
}

struct Frame {
    std::vector<float> ev;
    std::vector<uint8_t> preview;
};

// The held vector models the last *accepted* plan. No engine setter runs here.
struct Tier {
    PrintExposureMapState state;
    std::vector<float> held;

    DodgeBurnMapPlan prepare(const Recipe& r, const SubjectMask& mask) const {
        DodgeBurnMapPlan plan;
        std::string error;
        if (!prepare_dodge_burn_map(r.layers, mask, W, H, r.wire,
                                    r.layers.empty() ? "" : matte_id, state, plan, error))
            throw std::runtime_error(error);
        return plan;
    }

    Frame visit(const Recipe& r, const SubjectMask& mask, bool upload, bool commit = true) {
        check(!r.layers.empty() && dodge_burn_has_subject(r.layers), "missing subject layer");
        const auto cold = Tier{}.prepare(r, mask);
        const auto plan = prepare(r, mask);
        check(cold.active && cold.upload && !cold.clear && cold.gw == W && cold.gh == H &&
              cold.ev.size() == N && !cold.key.empty(), "cold target");
        check(plan.active && !plan.clear && plan.upload == upload && plan.key == cold.key,
              "cache decision");
        if (upload) {
            check(plan.gw == W && plan.gh == H && state.key != plan.key &&
                  equal_ev(plan.ev, cold.ev), "stale upload");
        } else {
            check(plan.ev.empty() && !plan.gw && !plan.gh && state.active &&
                  state.key == plan.key && equal_ev(held, cold.ev), "stale cache hit");
        }
        if (commit) {
            commit_dodge_burn_map(plan, state);
            check(state.active && state.key == plan.key, "bad commit");
            if (upload) held = plan.ev;
        }
        return {upload ? plan.ev : held, mask_coverage(r.layers.back(), W, H, mask)};
    }

    void missing(const Recipe& r) const {
        std::string error;
        DodgeBurnMapPlan plan;
        check(!prepare_dodge_burn_map(r.layers, {}, W, H, r.wire, matte_id, state, plan, error) &&
              error == "subject mask is unavailable" && !plan.upload && plan.ev.empty(),
              "missing matte accepted or fallback supplied");
    }

    void remove(bool clear) {
        const auto plan = prepare(decode("[]"), {});
        check(!plan.active && plan.clear == clear && plan.upload == clear && plan.ev.empty(),
              "wrong clear count");
        commit_dodge_burn_map(plan, state);
        check(!state.active && state.key == plan.key, "bad clear commit");
        held.clear();
    }
};

enum class Target { plain, refined, separate };

double smooth(double t) {
    t = std::clamp(t, 0., 1.);
    return t * t * (3. - 2. * t);
}

// Independent image-space oracle for exactly two horizontal strokes.
// Radius 16 px, feather 8 px. Endpoints and samples are exactly representable.
double dab(double x, double y, double start) {
    const double dx = x - std::clamp(x, start, start + 32.);
    const double dy = y - 64.;
    return smooth((16. - std::sqrt(dx * dx + dy * dy)) / 8.);
}

bool conforms(const Frame& f, Target target) {
    if (f.ev.size() != N || f.preview.size() != N) return false;
    unsigned add = 0, erase = 0, soft = 0, untouched = 0;
    for (unsigned i = 0; i != N; ++i) {
        const double x = i % W + .5, y = i / W + .5;
        const double s = smooth(.5 + (x - 128.) / 16.);
        const double a = target == Target::plain ? 0. : dab(x, y, 48.);
        const double b = target == Target::refined ? dab(x, y, 176.) : 0.;
        const double coverage = target == Target::separate ? a : std::max(s, a) * (1. - b);
        const double ev = target == Target::separate ? -s + 1.5 * a : -coverage;
        if (!std::isfinite(f.ev[i]) || !(std::abs(f.ev[i] - ev) < 1e-6) ||
            f.preview[i] != std::lround(255. * coverage)) return false;
        if (a == 0 && b == 0) {
            const float original = s == 0. ? 0.f : float(-s);
            if (std::bit_cast<uint32_t>(f.ev[i]) != std::bit_cast<uint32_t>(original)) return false;
            ++untouched;
        }
        if (a == 1 && f.ev[i] == (target == Target::separate ? 1.5f : -1.f)) ++add;
        if (b == 1 && f.ev[i] == 0.f) ++erase;
        if ((a > 0 && a < 1) || (b > 0 && b < 1)) ++soft;
    }
    return untouched && (target == Target::plain || (add && soft)) &&
           (target != Target::refined || erase);
}

void mutations(const Frame& plain, const Frame& edited) {
    const auto rejected = [](const Frame& f) { return !conforms(f, Target::refined); };
    Frame bad = edited;
    bad.ev.back() = std::nextafter(-1.f, 0.f);
    check(rejected(bad), "missed far-field ULP");
    bad = edited;
    bad.ev[64 * W + 64] = 1.f;
    check(rejected(bad), "missed reversed near-field sign");
    bad = edited;
    bad.preview.back() ^= 1;
    check(rejected(bad), "missed preview bit");
    bad = edited;
    bad.ev = plain.ev;
    check(rejected(bad), "missed stale EV grid");
}

template<class T>
void write(const fs::path& p, const std::vector<T>& values) {
    std::ofstream stream(p, std::ios::binary);
    stream.exceptions(std::ios::badbit | std::ios::failbit);
    stream.write(reinterpret_cast<const char*>(values.data()), std::streamsize(values.size() * sizeof(T)));
    stream.close();
}

void save(const fs::path& dir, const std::string& name, const Frame& f) {
    write(dir / (name + ".ev.f32"), f.ev);
    write(dir / (name + ".mask.u8"), f.preview);
}

void run(const fs::path& dir) {
    check(fs::create_directory(dir), "expected a new output directory");
    SubjectMask mask;
    mask.w = W;
    mask.h = H;
    for (unsigned i = 0; i != N; ++i) mask.sdf.push_back(float((i % W + .5 - 128.) / 128.));
    const auto original = mask.sdf;

    const std::string left = R"({"points":[[0.1875,0.5],[0.3125,0.5]],"radius":0.0625,"feather":0.5,"erase":false})";
    const std::string right = R"({"points":[[0.6875,0.5],[0.8125,0.5]],"radius":0.0625,"feather":0.5,"erase":true})";
    const std::string pair = "[" + left + "," + right + "]";
    const std::string base = R"({"kind":"subject","ev":-1,"feather":0.25})";
    const auto plain = decode("[" + base + "]");
    const auto refined = decode(R"([{"kind":"subject","ev":-1,"feather":0.25,"strokes":)" + pair + "}]");
    const auto separate = decode("[" + base + R"(,{"kind":"brush","ev":1.5,"strokes":[)" + left + "]}]");
    const auto legacy = decode(R"([{"kind":"subject","exposure":-1,"feather":0.25,"strokes":)" + pair + "}]", true);

    Tier tier;
    const auto before = tier.visit(plain, mask, true);
    check(conforms(before, Target::plain), "unrefined subject");
    tier.visit(plain, mask, false);
    tier.visit(refined, mask, true, false);  // Abandon before caller commit.
    tier.visit(plain, mask, false);
    const auto edit = tier.visit(refined, mask, true);
    check(conforms(edit, Target::refined), "refinement");
    tier.visit(refined, mask, false);
    tier.missing(refined);
    tier.visit(refined, mask, false);
    const auto undo = tier.visit(decode(plain.wire), mask, true);
    check(equal_ev(before.ev, undo.ev) && before.preview == undo.preview, "undo mismatch");
    const auto brush = tier.visit(separate, mask, true);
    check(conforms(brush, Target::separate), "separate brush");
    check(legacy.layers.size() == 1 && legacy.layers.front().exposure_ev == -1 &&
          mask_coverage(legacy.layers.front(), W, H, mask) == edit.preview, "legacy layer");
    tier.remove(true);
    tier.remove(false);
    check(mask.w == W && mask.h == H && equal_ev(original, mask.sdf), "mutated SDF");
    mutations(before, edit);

    save(dir, "plain", before);
    save(dir, "refined", edit);
    save(dir, "undo", undo);
    save(dir, "separate", brush);
}
}  // namespace

int main(int argc, char** argv) {
    try {
        check(argc == 2, "usage: subject_control <new_output_dir>");
        run(argv[1]);
        std::cout << "PASS subject_control width=256 height=128 states=4 rejected=4\n";
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "FAIL subject_control " << e.what() << '\n';
        return 1;
    }
}
