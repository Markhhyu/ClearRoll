// host_retouch.cpp -- unit tests for pre-film retouch ROI planning, HDR color
// round-trip, zero-collateral-damage mask boundary, and disk patch cache.

#include "retouch_pipeline.hpp"
#include "subject_prediction_cache.hpp"

#include <algorithm>
#include <cmath>
#include <chrono>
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

void test_dense_strokes_match_sparse() {
    spkhost::RetouchOp op;
    op.strokes = {
        {{{0.0, 0.25}, {0.5, 0.75}, {1.0, 0.25}}, 0.04, false},
        {{{0.5, 0.5}, {0.5, 1.0}}, 0.08, true},
        {{{0.5, 0.75}}, 0.025, false},
    };
    uint32_t x, y, w, h;
    std::vector<uint8_t> hard, dense_hard;
    std::vector<float> soft, dense_soft;
    std::string err;
    require(spkhost::compute_retouch_roi(op, 512, 256, x, y, w, h, hard, soft, err), "sparse stroke");
    auto& points = op.strokes.front().points;
    points.clear();
    for (int i = 0; i <= 1024; ++i) {
        const double t = i / 1024.0;
        points.emplace_back(t, 0.75 - std::abs(t - 0.5));
    }
    points.push_back(points.back());
    require(spkhost::compute_retouch_roi(op, 512, 256, x, y, w, h, dense_hard, dense_soft, err), "dense stroke");
    require(hard == dense_hard && soft == dense_soft, "sampling density preserves hard and feathered masks");
}

void test_prediction_cache(const std::filesystem::path& root) {
    namespace cache = spkhost::prediction_cache;
    namespace fs = std::filesystem;
    const auto dir = root / "subjects-v1";
    fs::create_directories(dir);
    const auto model = root / "test.onnx";
    std::ofstream(model, std::ios::binary) << "weights-a";
    const std::vector<float> grid{0, 0.2f, 0.6f, 1};
    const auto id = cache::key(model, 42, grid);
    require(!id.empty() && id != cache::key(model, 43, grid) && id != cache::key(model, 42, {0, 0, 0.6f, 1}),
            "prediction key includes configuration and exact model input");
    std::ofstream(model, std::ios::binary) << "weights-b";
    const auto next = cache::key(model, 42, grid);
    require(id != next, "replacement at same path and size invalidates prediction");
    std::vector<float> result;
    require(!cache::load(dir, id, 4, result), "cold prediction");
    require(!cache::store(dir, id, {0, NAN, 1, 1}), "reject invalid probabilities");
    require(cache::store(dir, id, grid) && cache::load(dir, id, 4, result) && result == grid,
            "prediction roundtrip is lossless");
    require(!cache::load(dir, id, 3, result), "reject wrong dimensions");
    const auto path = dir / (id + ".crsp");
    std::fstream(path, std::ios::in | std::ios::out | std::ios::binary).write("damaged!", 8);
    require(!cache::load(dir, id, 4, result), "reject same-length corruption");
    fs::resize_file(path, 3);
    require(!cache::load(dir, id, 4, result), "reject truncated prediction");
    require(cache::store(dir, id, grid), "replace corrupt prediction");
    std::ofstream(dir / "keep.crsp") << "unrelated";
    require(cache::store(dir, next, grid, 24) && !fs::exists(path) && fs::exists(dir / "keep.crsp"),
            "evict only owned entries within the byte budget");
    require(cache::load(dir, next, 4, result) && result == grid, "newest prediction retained");
    for (size_t i = 0; i <= cache::max_entries; ++i)
        require(cache::store(dir, cache::key(model, i, grid), grid), "populate bounded cache");
    size_t entries = 0;
    for (const auto& file : fs::directory_iterator(dir)) {
        if (file.path().extension() == ".crsp" && file.path().stem().string().size() == 32) ++entries;
    }
    require(entries == cache::max_entries, "small prediction grids obey the entry cap");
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
    const std::atomic<bool> cancelled{true};
    require(!spkhost::evaluate_retouch_op(
        op, "photo.dng", 1, 800, 600, "", "lama-v1", &cache, reader, inpainter, {}, o1, err, &cancelled)
        && !reader_calls && err.find("cancelled") != std::string::npos,
        "cancelled replay must stop before reading pixels, inpainting or caching a patch");
    err.clear();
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

void test_clone_sampling(const std::filesystem::path& tmp_root) {
    spkhost::RetouchDiskCache cache((tmp_root / "clone-cache").string());
    spkhost::RetouchOp op;
    op.id = "clone-edge";
    op.mode = "clone";
    op.source.emplace(0.0, 0.25);
    op.strokes.push_back({{{0.5, 0.5}, {0.7, 0.5}}, 0.07, false});
    op.strokes.push_back({{{0.1, 0.1}}, 0.01, true});

    int reads = 0;
    const spkhost::RetouchRoiReader reader = [&](uint32_t x, uint32_t y, uint32_t w, uint32_t h,
                                                 std::vector<float>& rgb, std::string&) {
        ++reads;
        rgb.resize(size_t(w) * h * 3u);
        for (uint32_t row = 0; row < h; ++row) {
            for (uint32_t col = 0; col < w; ++col) {
                const size_t i = (size_t(row) * w + col) * 3u;
                rgb[i] = float(x + col);
                rgb[i + 1] = -float(y + row);
                rgb[i + 2] = 4.0f;
            }
        }
        return true;
    };

    spkhost::RetouchEvalOutcome result, cached, smaller, moved;
    std::string error;
    auto run = [&](uint32_t edge, spkhost::RetouchEvalOutcome& out) {
        return spkhost::evaluate_retouch_op(op, "art", 1, edge, edge, "", "clone-v1",
                                          &cache, reader, {}, {}, out, error);
    };
    require(run(256, result) && result.backend_used == "clone", "clone works without an inpainter");
    const auto& patch = result.patch;
    require(patch.x == 128 && patch.y <= 128, "source boundary clips the destination");
    const size_t anchor = size_t(128 - patch.y) * patch.w * 4u;
    require(patch.rgba[anchor] == 0.0f && patch.rgba[anchor + 1] == -64.0f &&
            patch.rgba[anchor + 2] == 4.0f && patch.rgba[anchor + 3] == 1.0f,
            "clone keeps signed and HDR donor RGB at the aligned anchor");
    require(patch.rgba[3] == 0.0f, "mask leaves the feather exterior untouched");
    require(run(256, cached) && cached.cache_hit && reads == 1, "clone reuses its exact cached patch");
    require(run(128, smaller) && !smaller.cache_hit && reads == 2, "other resolutions read the real donor");
    op.source->first = 0.125;
    require(run(256, moved) && !moved.cache_hit && moved.chain_hash != result.chain_hash && reads == 3,
            "moving the donor invalidates the cache key");
}

void test_poisson_healing() {
    spkhost::RetouchOp op;
    op.id = "heal-gradient";
    op.mode = "heal";
    op.source.emplace(0.25, 0.5);
    op.strokes.push_back({{{0.75, 0.5}}, 0.12, false});
    constexpr uint32_t edge = 128;
    const auto target = [](int x, int y) {
        return 1.5f + 0.004f * float(x - 96) + 0.002f * float(y - 64);
    };
    const spkhost::RetouchRoiReader reader = [&](uint32_t x, uint32_t y, uint32_t w, uint32_t h,
                                                 std::vector<float>& rgb, std::string&) {
        rgb.resize(size_t(w) * h * 3u);
        for (uint32_t row = 0; row < h; ++row) {
            for (uint32_t col = 0; col < w; ++col) {
                const int px = int(x + col), py = int(y + row);
                const float detail = px == 32 && py == 64 ? 0.35f : 0.0f;
                const float value = px < 64 ? 0.25f - 0.003f * float(py - 64) + detail : target(px, py);
                const size_t i = (size_t(row) * w + col) * 3u;
                rgb[i] = value;
                rgb[i + 1] = -value;
                rgb[i + 2] = 0.5f * value;
            }
        }
        return true;
    };

    spkhost::RetouchEvalOutcome result;
    std::string error;
    std::atomic<bool> cancelled{false};
    auto run = [&] {
        return spkhost::evaluate_retouch_op(op, "art", 1, edge, edge, "", "heal-v1",
                                          nullptr, reader, {}, {}, result, error, &cancelled);
    };
    require(run() && result.backend_used == "heal-poisson", "healing works without an inpainter");
    const auto& patch = result.patch;
    const auto pixel = [&](uint32_t x, uint32_t y, size_t c) {
        return patch.rgba[(size_t(y - patch.y) * patch.w + x - patch.x) * 4u + c];
    };
    require(pixel(96, 64, 3) == 1.0f && pixel(96, 65, 3) == 1.0f, "test points are inside the painted core");
    require(std::abs(pixel(96, 64, 0) - (target(96, 64) + 0.35f)) < 0.002f,
            "Poisson healing transfers donor detail onto the destination's HDR tone");
    require(std::abs(pixel(96, 65, 0) - target(96, 65)) < 0.002f &&
            std::abs(pixel(96, 65, 1) + target(96, 65)) < 0.002f,
            "the destination's gradient and signed values are preserved");
    require(patch.rgba[3] == 0.0f, "the exterior remains untouched");
    cancelled = true;
    require(!run(), "healing honors cancellation");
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
    spkhost::RetouchOp clone;
    require(spk::Json::parse(
        R"({"id":"c1","mode":"clone","source":[0,0.5],"strokes":[{"points":[[1,0.5]]}]})",
        good, err) && spkhost::parse_retouch_op(good, clone, err) && clone.source &&
        clone.source->first == 0.0, "parses a normalized donor anchor");
    require(spk::Json::parse(
        R"({"id":"c1","mode":"clone","source":[1.1,0.5],"strokes":[{"points":[[0,0.5]]}]})",
        bad, err) && !spkhost::parse_retouch_op(bad, clone, err), "rejects an invalid donor anchor");
}

void test_recent_retouch_survives_pruning(const std::filesystem::path& root) {
    namespace fs = std::filesystem;
    const auto dir = root / "recent";
    spkhost::RetouchDiskCache cache(dir.string());
    spk::view::RetouchPatch patch{0, 0, 8, 8, std::vector<float>(8 * 8 * 4, 0.5f)};
    require(cache.store("hot", patch) && cache.store("cold", patch), "prime recent cache");
    const auto hot = dir / "hot.crrp", cold = dir / "cold.crrp";
    const auto now = fs::file_time_type::clock::now();
    fs::last_write_time(hot, now - std::chrono::hours(2));
    fs::last_write_time(cold, now - std::chrono::hours(1));
    cache.set_max_bytes(2 * fs::file_size(hot));
    spk::view::RetouchPatch hit;
    require(cache.load("hot", hit) && hit.rgba == patch.rgba, "load recently used patch");
    require(cache.store("incoming", patch), "write third patch");
    require(fs::exists(hot) && !fs::exists(cold) && fs::exists(dir / "incoming.crrp"),
        "prune the least recently used patch, not the oldest creation");
}

void test_scaled_disk_cache(const std::filesystem::path& tmp_root) {
    const std::filesystem::path cache_dir = tmp_root / "scaled-cache";
    std::filesystem::remove_all(cache_dir);
    spkhost::RetouchDiskCache cache(cache_dir.string());

    spkhost::RetouchOp op;
    op.id = "op-scaled";
    op.mode = "smart";
    op.seed = 99;
    op.feather = 0.25;
    op.strokes.push_back({{{0.5, 0.5}}, 0.03, false});

    int reader_calls = 0;
    auto reader = [&](uint32_t, uint32_t, uint32_t w, uint32_t h,
                      std::vector<float>& rgb, std::string&) -> bool {
        ++reader_calls;
        rgb.assign(size_t(w) * size_t(h) * 3u, 0.4f);
        return true;
    };
    auto inpainter = [&](const spkhost::RetouchOp&, uint32_t w, uint32_t h,
                         const std::vector<float>&, const std::vector<uint8_t>&,
                         std::vector<float>& out, std::string& backend, std::string&) -> bool {
        backend = "sd-worker";
        out.assign(size_t(w) * size_t(h) * 3u, 0.6f);
        return true;
    };

    spkhost::RetouchEvalOutcome full_res, half_res, up_res, other_wb;
    std::string err;
    require(spkhost::evaluate_retouch_op(
        op, "DSC06313.arw", 0x1234ull, 1600, 1200, "", "sd15-q8", &cache, reader, inpainter, {}, full_res, err),
        "full-res eval succeeds");
    require(!full_res.cache_hit && reader_calls == 1 && std::string(full_res.cache_lookup) == "no_match" &&
        std::string(full_res.cache_store) == "written", "full-res ran inpainter once");

    const auto exact = spkhost::retouch_op_cache_key(
        "DSC06313.arw", 0x1234ull, 1600, 1200, "", op, "sd15-q8");
    const auto full_path = cache_dir / (full_res.chain_hash + ".crrp");
    // The worker sees a large context, but only a small brush contributes to
    // the output. Its transparent margin must not evict other edits.
    require(std::filesystem::file_size(full_path) < 192u * 192u * 4u * sizeof(float),
            "smart cache still stores the full inference context");
    const auto& patch = full_res.patch;
    require(patch.x + patch.w / 2 == 800 && patch.y + patch.h / 2 == 600,
            "trimming preserves the brush position");
    const auto alpha = [&](uint32_t x, uint32_t y) {
        return patch.rgba[(size_t(y) * patch.w + x) * 4u + 3u];
    };
    require(alpha(800 - patch.x, 600 - patch.y) == 1.0f, "brush center retained");
    for (uint32_t x = 0; x < patch.w; ++x)
        require(alpha(x, 0) == 0 && alpha(x, patch.h - 1) == 0, "vertical interpolation margin");
    for (uint32_t y = 0; y < patch.h; ++y)
        require(alpha(0, y) == 0 && alpha(patch.w - 1, y) == 0, "horizontal interpolation margin");
    const auto exact_path = cache_dir / (exact + ".crrp");
    require(std::filesystem::exists(full_path) && !std::filesystem::exists(exact_path),
        "one full-resolution result occupies one cache file");
    spkhost::RetouchEvalOutcome reopened;
    require(spkhost::evaluate_retouch_op(
        op, "DSC06313.arw", 0x1234ull, 1600, 1200, "", "sd15-q8", &cache, reader, inpainter, {}, reopened, err) &&
        reopened.cache_hit && reopened.backend_used == "cache" && reopened.patch.rgba == full_res.patch.rgba &&
        reader_calls == 1, "same-size canonical hit is byte-exact and skips inference");

    // Half-res decode of same file & decode fingerprint must reuse and downsample cached full-res patch.
    require(spkhost::evaluate_retouch_op(
        op, "DSC06313.arw", 0x1234ull, 800, 600, "", "sd15-q8", &cache, reader, inpainter, {}, half_res, err),
        "half-res reuses canonical full-res cache");
    require(half_res.cache_hit && half_res.backend_used == "cache-scaled" && reader_calls == 1,
        "half-res hits scaled disk cache without running inpainter");
    require(half_res.patch.x + half_res.patch.w <= 800 && half_res.patch.y + half_res.patch.h <= 600,
        "downsampled patch stays inside target bounds");
    require(half_res.patch.rgba.size() == size_t(half_res.patch.w) * half_res.patch.h * 4u,
        "downsampled patch size valid");
    require(half_res.patch.rgba[3] == 0.0f, "downsampled corner preserves zero alpha");

    // Even an old exact-only cache (its second copy got pruned) is usable.
    std::filesystem::rename(full_path, exact_path);
    spkhost::RetouchEvalOutcome legacy;
    require(spkhost::evaluate_retouch_op(
        op, "DSC06313.arw", 0x1234ull, 1600, 1200, "", "sd15-q8", &cache, reader, inpainter, {}, legacy, err) &&
        legacy.cache_hit && legacy.patch.rgba == full_res.patch.rgba && reader_calls == 1, "legacy exact hit");
    std::filesystem::rename(exact_path, full_path);

    // Larger source resolution must NOT upscale smaller cached patches.
    require(spkhost::evaluate_retouch_op(
        op, "DSC06313.arw", 0x1234ull, 3200, 2400, "", "sd15-q8", &cache, reader, inpainter, {}, up_res, err),
        "higher-res eval runs cleanly");
    require(!up_res.cache_hit && reader_calls == 2 && std::string(up_res.cache_lookup) == "smaller",
        "does not upscale cached smaller patch");
    const auto half_key = spkhost::retouch_op_cache_key(
        "DSC06313.arw", 0x1234ull, 800, 600, "", op, "sd15-q8");
    require(!std::filesystem::exists(cache_dir / (half_key + ".crrp")),
        "preview downsampling does not consume a second cache entry");

    // Changing decode fingerprint invalidates the cache as required.
    require(spkhost::evaluate_retouch_op(
        op, "DSC06313.arw", 0x5678ull, 1600, 1200, "", "sd15-q8", &cache, reader, inpainter, {}, other_wb, err),
        "different decode fingerprint eval succeeds");
    require(!other_wb.cache_hit && reader_calls == 3, "different decode fingerprint misses cache");

    // Keep the source header intact but truncate the actual payload.
    std::filesystem::resize_file(full_path, 32);
    spkhost::RetouchEvalOutcome repaired, warm;
    require(spkhost::evaluate_retouch_op(
        op, "DSC06313.arw", 0x1234ull, 3200, 2400, "", "sd15-q8", &cache, reader, inpainter, {}, repaired, err) &&
        !repaired.cache_hit && std::string(repaired.cache_lookup) == "read_failed" &&
        std::string(repaired.cache_store) == "written" && reader_calls == 4, "repair truncated patch");
    require(spkhost::evaluate_retouch_op(
        op, "DSC06313.arw", 0x1234ull, 3200, 2400, "", "sd15-q8", &cache, reader, inpainter, {}, warm, err) &&
        warm.cache_hit && warm.patch.rgba == repaired.patch.rgba && reader_calls == 4, "reuse repaired patch");

    std::filesystem::remove_all(cache_dir);
}

void test_protect_subject_degraded_skips_cache(const std::filesystem::path& tmp) {
    const auto cache_dir = tmp / "retouch-protect-degraded";
    std::filesystem::remove_all(cache_dir);
    spkhost::RetouchDiskCache cache(cache_dir.string());

    spkhost::RetouchOp op;
    op.id = "op-protect";
    op.mode = "fast";
    op.seed = 7;
    op.feather = 0.25;
    op.protect_subject = true;
    op.strokes.push_back({{{0.5, 0.5}}, 0.03, false});

    int inpainter_calls = 0;
    auto reader = [&](uint32_t, uint32_t, uint32_t w, uint32_t h,
                      std::vector<float>& rgb, std::string&) -> bool {
        rgb.assign(size_t(w) * size_t(h) * 3u, 0.4f);
        return true;
    };
    auto inpainter = [&](const spkhost::RetouchOp&, uint32_t w, uint32_t h,
                         const std::vector<float>&, const std::vector<uint8_t>&,
                         std::vector<float>& out, std::string& backend, std::string&) -> bool {
        ++inpainter_calls;
        backend = "fast-test";
        out.assign(size_t(w) * size_t(h) * 3u, 0.6f);
        return true;
    };
    auto failing_subject = [](uint32_t, uint32_t, uint32_t, uint32_t, std::vector<float>&) -> bool {
        return false;
    };
    auto working_subject = [](uint32_t, uint32_t, uint32_t rw, uint32_t rh, std::vector<float>& prob) -> bool {
        prob.assign(size_t(rw) * size_t(rh), 0.2f);
        return true;
    };

    spkhost::RetouchEvalOutcome first, second, third;
    std::string err;
    require(spkhost::evaluate_retouch_op(
        op, "DSC00001.arw", 0x99ull, 800, 600, "", "lama|seg:birefnet", &cache,
        reader, inpainter, failing_subject, first, err),
        "degraded protect_subject still succeeds");
    require(!first.cache_hit && inpainter_calls == 1, "first run invokes inpainter");

    // Because subject protection degraded, the unprotected fallback must NOT have been cached.
    require(spkhost::evaluate_retouch_op(
        op, "DSC00001.arw", 0x99ull, 800, 600, "", "lama|seg:birefnet", &cache,
        reader, inpainter, working_subject, second, err),
        "protected eval succeeds once segmentation works");
    require(!second.cache_hit && inpainter_calls == 2, "degraded fallback was not persisted to disk cache");

    // Once computed with real subject protection, the third eval hits the disk cache.
    require(spkhost::evaluate_retouch_op(
        op, "DSC00001.arw", 0x99ull, 800, 600, "", "lama|seg:birefnet", &cache,
        reader, inpainter, working_subject, third, err),
        "third eval hits protected disk cache");
    require(third.cache_hit && inpainter_calls == 2, "protected result is cached");

    std::filesystem::remove_all(cache_dir);
}

}  // namespace

int main(int argc, char** argv) {
    try {
        const std::filesystem::path tmp = argc > 1
            ? std::filesystem::path(argv[1])
            : (std::filesystem::temp_directory_path() / "clearroll-host-retouch-test");
        test_prophoto_hdr_round_trip();
        test_roi_rasterization_and_zero_collateral_damage();
        test_dense_strokes_match_sparse();
        test_prediction_cache(tmp / "predictions");
        test_cache_and_evaluation(tmp);
        test_parse_validation();
        test_clone_sampling(tmp);
        test_poisson_healing();
        test_recent_retouch_survives_pruning(tmp);
        test_scaled_disk_cache(tmp);
        test_protect_subject_degraded_skips_cache(tmp);
        std::cout << "host_retouch tests passed\n";
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << "host_retouch test failed: " << ex.what() << "\n";
        return 1;
    }
}
