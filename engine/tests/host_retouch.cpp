// host_retouch.cpp -- unit tests for pre-film retouch ROI planning, HDR color
// round-trip, zero-collateral-damage mask boundary, and disk patch cache.

#include "retouch_pipeline.hpp"

#include <algorithm>
#include <cmath>
#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

void require(bool ok, const char* msg) {
    if (!ok) throw std::runtime_error(msg);
}

void test_prophoto_hdr_round_trip() {
    // Include midtones, deep shadows, and HDR highlights (> 1.0 up to 6.0).
    const std::vector<float> orig = {
        0.10f, 0.12f, 0.08f,
        0.45f, 0.45f, 0.45f,
        0.90f, 0.90f, 0.90f,
        2.50f, 2.50f, 2.50f,
        6.00f, 5.50f, 5.00f,
    };
    const size_t n = orig.size() / 3u;
    std::vector<float> srgb(orig.size());
    std::vector<float> back(orig.size());
    spkhost::prophoto_linear_to_srgb(orig.data(), n, srgb.data());
    for (float v : srgb) require(v >= 0.0f && v <= 1.0f && std::isfinite(v), "srgb within [0, 1]");
    spkhost::srgb_to_prophoto_linear(srgb.data(), n, back.data());
    for (size_t i = 0; i < orig.size(); ++i) {
        const float rel = std::abs(orig[i] - back[i]) / std::max(0.1f, orig[i]);
        require(rel < 0.02f, "HDR round-trip relative error within tolerance");
    }
}

void test_roi_rasterization_and_zero_collateral_damage() {
    spkhost::RetouchOp op;
    op.id = "r1";
    op.mode = "fast";
    op.feather = 0.25;
    op.strokes.push_back({{{0.5, 0.5}, {0.55, 0.5}}, 0.02, false});
    op.strokes.push_back({{{0.55, 0.5}}, 0.015, true});

    uint32_t rx = 0, ry = 0, rw = 0, rh = 0;
    std::vector<uint8_t> hard;
    std::vector<float> alpha;
    std::string err;
    require(spkhost::compute_retouch_roi(op, 2000, 1500, rx, ry, rw, rh, hard, alpha, err),
            "compute_retouch_roi succeeds");
    require(rw >= 512 && rh >= 512 && rx + rw <= 2000 && ry + rh <= 1500, "ROI context bounds valid");

    // Border corners of the ROI must strictly stay zero alpha (zero collateral damage).
    require(alpha[0] == 0.0f, "ROI top-left corner alpha is zero");
    require(alpha[size_t(rh - 1) * rw + (rw - 1)] == 0.0f, "ROI bottom-right corner alpha is zero");
    require(hard[0] == 0 && hard[size_t(rh - 1) * rw + (rw - 1)] == 0, "hard mask corners zero");

    // Paint core near (0.5, 0.5) must be 1.0f, and where hard == 0 beyond feather halo must be 0.0f.
    const uint32_t cx = uint32_t(0.5 * 2000.0) - rx;
    const uint32_t cy = uint32_t(0.5 * 1500.0) - ry;
    require(alpha[size_t(cy) * rw + cx] == 1.0f, "paint core alpha is 1.0");
}

void test_cache_and_evaluation(const std::filesystem::path& tmp_root) {
    std::filesystem::remove_all(tmp_root);
    spkhost::RetouchDiskCache cache(tmp_root.string());

    spkhost::RetouchOp op;
    op.id = "op-1";
    op.mode = "fast";
    op.feather = 0.2;
    op.strokes.push_back({{{0.5, 0.5}}, 0.03, false});

    int reader_calls = 0;
    auto reader = [&](uint32_t, uint32_t, uint32_t w, uint32_t h,
                      std::vector<float>& rgb, std::string&) -> bool {
        ++reader_calls;
        rgb.assign(size_t(w) * size_t(h) * 3u, 0.35f);
        return true;
    };
    auto inpainter = [&](const spkhost::RetouchOp&, uint32_t w, uint32_t h,
                         const std::vector<float>&, const std::vector<uint8_t>&,
                         std::vector<float>& out, std::string& backend, std::string&) -> bool {
        backend = "mock-lama";
        out.assign(size_t(w) * size_t(h) * 3u, 0.5f);
        return true;
    };

    spkhost::RetouchEvalOutcome o1, o2;
    std::string err;
    require(spkhost::evaluate_retouch_op(
        op, "photo.dng", 1, 800, 600, "", "lama-v1", &cache, reader, inpainter, {}, o1, err),
        "first eval succeeds");
    require(!o1.cache_hit && reader_calls == 1 && o1.backend_used == "mock-lama", "first eval ran inpainter");
    require(o1.patch.rgba.size() == size_t(o1.patch.w) * o1.patch.h * 4u, "patch size matches");
    // Unmasked pixel (corner) in patch must have alpha == 0.0f.
    require(o1.patch.rgba[3] == 0.0f, "patch corner preserves zero alpha");

    require(spkhost::evaluate_retouch_op(
        op, "photo.dng", 1, 800, 600, "", "lama-v1", &cache, reader, inpainter, {}, o2, err),
        "second eval hits disk cache");
    require(o2.cache_hit && reader_calls == 1 && o2.patch.rgba == o1.patch.rgba, "exact disk cache hit");
    std::filesystem::remove_all(tmp_root);
}

void test_parse_validation() {
    spk::Json good;
    std::string err;
    require(spk::Json::parse(
        R"([{"id":"r1","enabled":true,"mode":"fast","seed":42,"feather":0.25,"protectSubject":false,"strokes":[{"points":[[0.1,0.2],[0.2,0.2]],"radius":0.03}]}])",
        good, err), "valid json parses");
    std::vector<spkhost::RetouchOp> ops;
    require(spkhost::parse_retouch_ops(good, ops, err) && ops.size() == 1, "parse_retouch_ops succeeds");

    spk::Json bad;
    require(spk::Json::parse(R"([{"id":"r1","mode":"magic","strokes":[{"points":[[0.1,0.2]]}]}])", bad, err), "bad json");
    require(!spkhost::parse_retouch_ops(bad, ops, err), "rejects unknown mode");
}

}  // namespace

int main(int argc, char** argv) {
    try {
        const std::filesystem::path tmp = argc > 1
            ? std::filesystem::path(argv[1])
            : (std::filesystem::temp_directory_path() / "clearroll-host-retouch-test");
        test_prophoto_hdr_round_trip();
        test_roi_rasterization_and_zero_collateral_damage();
        test_cache_and_evaluation(tmp);
        test_parse_validation();
        std::cout << "host_retouch tests passed\n";
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << "host_retouch test failed: " << ex.what() << "\n";
        return 1;
    }
}
