// test_core.cpp -- synthetic, GPU/runtime-free negative tests for the subject
// segmentation provenance core (CR-65F-AI-FALLBACK-80D7).
//
// Covers: prediction-cache v2 provenance/legacy-miss/corruption rejection,
// SubjectRequest commit/rollback/staging/merge semantics, fallback
// observations and no-cache-pollution through the real build_subject_mask
// path with a missing model, post-neural ellipse reporting, and clearing the
// attempted() latch on an explicit same-path reconfigure.
#include "ai/ai_runtime.hpp"
#include "segmentation_model.hpp"
#include "subject_mask.hpp"
#include "subject_outcome.hpp"
#include "subject_prediction_cache.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>

#ifdef _WIN32
#include <windows.h>
#endif

namespace fs = std::filesystem;

namespace {

int g_checks = 0;
int g_failures = 0;

void check(bool ok, const std::string& what) {
    ++g_checks;
    if (ok) return;
    ++g_failures;
    std::cout << "FAIL: " << what << "\n";
}

void require(bool ok, const std::string& what) {
    if (!ok) throw std::runtime_error(what);
}

void set_env(const char* name, const std::string& value) {
#ifdef _WIN32
    std::wstring wide(value.begin(), value.end());
    std::wstring wname(name, name + std::strlen(name));
    SetEnvironmentVariableW(wname.c_str(), value.empty() ? nullptr : wide.c_str());
#else
    if (value.empty()) unsetenv(name);
    else setenv(name, value.c_str(), 1);
#endif
}

double srgb_encode(double linear) {
    if (!(linear > 0.0)) return 0.0;
    if (linear >= 1.0) return 1.0;
    return linear <= 0.0031308 ? 12.92 * linear : 1.055 * std::pow(linear, 1.0 / 2.4) - 0.055;
}

std::vector<float> make_scene(uint32_t w, uint32_t h) {
    std::vector<float> rgb(size_t(w) * h * 3);
    for (uint32_t y = 0; y < h; ++y) {
        for (uint32_t x = 0; x < w; ++x) {
            const double nx = (double(x) + 0.5) / double(w) - 0.5;
            const double ny = (double(y) + 0.5) / double(h) - 0.5;
            const double r = nx / 0.22, s = ny / 0.29;
            const bool subject = r * r + s * s < 1.0;
            const float* color = nullptr;
            float bg[3], fg[3];
            if (subject) {
                fg[0] = float(0.72 + 0.04 * std::sin(x * 0.21));
                fg[1] = float(0.24 + 0.02 * std::cos(y * 0.17));
                fg[2] = float(0.14);
                color = fg;
            } else {
                const double stripe = ((x / 7 + y / 5) % 2) ? 0.06 : 0.0;
                bg[0] = float(0.04 + stripe);
                bg[1] = float(0.22 + 0.5 * (double(x) / w) + stripe * 0.5);
                bg[2] = float(0.48 + 0.3 * (double(y) / h) - stripe * 0.4);
                color = bg;
            }
            const size_t at = (size_t(y) * w + x) * 3;
            rgb[at] = color[0];
            rgb[at + 1] = color[1];
            rgb[at + 2] = color[2];
        }
    }
    return rgb;
}

spkhost::SubjectOutcome fresh_ai(const std::string& provider = "DirectML", int device = 0) {
    spkhost::SubjectOutcome o;
    o.source = "ai";
    o.cache = "none";
    o.model = "isnet";
    o.provider = provider;
    o.requested_ep = provider == "CPU" ? "cpu" : "auto";
    o.requested_device = device >= 0 ? device : 0;
    o.device = device;
    o.inferred = true;
    o.cpu_fallback = false;
    o.reason = "none";
    return o;
}

void test_prediction_cache(const fs::path& root) {
    namespace cache = spkhost::prediction_cache;
    using spkhost::SubjectOutcome;
    using spkhost::subject_detail::model_kind_from_path;
    check(model_kind_from_path("") == "unknown", "empty model path -> unknown");
    check(model_kind_from_path("C:/x/ISNet-general.onnx") == "isnet", "ISNet path -> isnet");
    check(model_kind_from_path("/opt/models/birefnet-lite.onnx") == "birefnet",
          "BiRefNet path -> birefnet");
    check(model_kind_from_path("/tmp/private-name.onnx") == "custom",
          "other path -> custom without echo");
    const fs::path dir = root / "predcache";
    const fs::path legacy_dir = root / "predcache-legacy";
    const fs::path model = root / "model.onnx";
    std::ofstream(model, std::ios::binary) << "weights-a";
    const std::vector<float> grid{0.1f, 0.2f, 0.3f, 0.4f};
    const std::string id = cache::key(model, 42, grid);
    require(id.size() == 32, "prediction key format");
    SubjectOutcome origin = fresh_ai("DirectML", 1);
    origin.requested_ep = "auto";
    std::vector<float> loaded;
    SubjectOutcome parsed;
    cache::LoadStatus st = cache::LoadStatus::Miss;
    check(!cache::load_with_origin(dir, id, 4, loaded, parsed, &st) && st == cache::LoadStatus::Miss,
          "cold v2 prediction misses");
    check(cache::store_with_origin(dir, id, grid, origin), "store v2 prediction with DirectML origin");
    st = cache::LoadStatus::Miss;
    parsed = SubjectOutcome{};
    check(cache::load_with_origin(dir, id, 4, loaded, parsed, &st) && st == cache::LoadStatus::Hit &&
              loaded == grid && parsed.source == "ai" && parsed.model == "isnet" &&
              parsed.provider == "DirectML" && parsed.requested_ep == "auto" &&
              parsed.requested_device == 1 && parsed.device == 1 && parsed.inferred,
          "v2 prediction hit preserves DirectML origin");

    SubjectOutcome explicit_cpu = fresh_ai("CPU", -1);
    explicit_cpu.model = "birefnet";
    explicit_cpu.requested_ep = "cpu";
    explicit_cpu.requested_device = 0;
    check(cache::store_with_origin(dir, id, grid, explicit_cpu),
          "store v2 prediction with non-degraded explicit CPU origin");
    st = cache::LoadStatus::Miss;
    parsed = SubjectOutcome{};
    check(cache::load_with_origin(dir, id, 4, loaded, parsed, &st) && st == cache::LoadStatus::Hit &&
              loaded == grid && parsed.model == "birefnet" && parsed.provider == "CPU" &&
              parsed.device == -1 && !parsed.cpu_fallback && parsed.reason == "none" &&
              parsed.requested_ep == "cpu" && parsed.requested_device == 0 && parsed.inferred,
          "v2 hit preserves non-degraded explicit CPU origin");

    // No fallback/failure prediction may ever be written to disk.
    const std::string other_id = cache::key(model, 43, grid);
    SubjectOutcome degraded = fresh_ai("CPU", -1);
    degraded.model = "birefnet";
    degraded.requested_ep = "dml";
    degraded.requested_device = 2;
    degraded.cpu_fallback = true;
    degraded.reason = "provider_unavailable";
    check(!cache::store_with_origin(dir, other_id, grid, degraded),
          "reject degraded GPU-to-CPU fallback prediction");
    SubjectOutcome degraded_run = degraded;
    degraded_run.reason = "run_failed";
    check(!cache::store_with_origin(dir, other_id, grid, degraded_run),
          "reject degraded Run-retry CPU prediction");
    SubjectOutcome stale_meta = degraded;
    stale_meta.cpu_fallback = false;
    check(!cache::store_with_origin(dir, other_id, grid, stale_meta),
          "reject fallback reason metadata even without cpu_fallback flag");
    SubjectOutcome colour = stale_meta;
    colour.source = "colour";
    check(!cache::store_with_origin(dir, other_id, grid, colour), "reject colour fallback disk entry");
    SubjectOutcome ellipse = stale_meta;
    ellipse.source = "ellipse";
    ellipse.cache = "none";
    check(!cache::store_with_origin(dir, other_id, grid, ellipse), "reject ellipse fallback disk entry");
    SubjectOutcome not_inferred = origin;
    not_inferred.inferred = false;
    check(!cache::store_with_origin(dir, other_id, grid, not_inferred),
          "reject non-inferred origin disk entry");
    SubjectOutcome bad_device = origin;
    bad_device.device = 16;
    check(!cache::store_with_origin(dir, other_id, grid, bad_device),
          "reject out-of-range GPU device in disk origin");
    SubjectOutcome cpu_with_gpu_device = explicit_cpu;
    cpu_with_gpu_device.device = 0;
    check(!cache::store_with_origin(dir, other_id, grid, cpu_with_gpu_device),
          "reject CPU origin with GPU device index");
    check(!fs::exists(dir / (other_id + ".crsp")), "no fallback cache file created");
    {
        // Simulate an older degraded v2 entry with valid checksums: it must
        // miss as corrupt instead of being served with stale fallback origin.
        const std::string old_id = cache::key(model, 44, grid);
        std::array<char, cache::meta_header_bytes> header{};
        cache::encode_meta_header(old_id, grid.size(), degraded, header);
        cache::put_u64(header.data(), cache::off_payload_checksum, cache::checksum(old_id, grid));
        cache::put_u64(header.data(), cache::off_header_checksum, cache::header_digest(header.data()));
        std::ofstream file(dir / (old_id + ".crsp"), std::ios::binary | std::ios::trunc);
        file.write(header.data(), header.size());
        file.write(reinterpret_cast<const char*>(grid.data()),
                   static_cast<std::streamsize>(grid.size() * sizeof(float)));
        file.close();
        st = cache::LoadStatus::Miss;
        check(!cache::load_with_origin(dir, old_id, 4, loaded, parsed, &st) &&
                  st == cache::LoadStatus::Corrupt,
              "old degraded CPU fallback source metadata cannot be hit");
    }

    // Same-length corruption and truncation must miss, never be served.
    const fs::path entry = dir / (id + ".crsp");
    {
        std::fstream f(entry, std::ios::in | std::ios::out | std::ios::binary);
        f.seekp(20);
        char bad = 0x7f;
        f.write(&bad, 1);
    }
    st = cache::LoadStatus::Miss;
    check(!cache::load_with_origin(dir, id, 4, loaded, parsed, &st) &&
              st == cache::LoadStatus::Corrupt,
          "same-length corrupt v2 header misses as corrupt");
    check(cache::store_with_origin(dir, id, grid, origin), "rewrite corrupt v2 entry");
    fs::resize_file(entry, 12);
    st = cache::LoadStatus::Miss;
    check(!cache::load_with_origin(dir, id, 4, loaded, parsed, &st) &&
              st == cache::LoadStatus::Corrupt,
          "truncated v2 payload misses as corrupt");
    // Payload byte damage (header intact) must miss too.
    check(cache::store_with_origin(dir, id, grid, origin), "rewrite v2 entry for payload test");
    {
        std::fstream f(entry, std::ios::in | std::ios::out | std::ios::binary);
        f.seekp(std::streamoff(cache::meta_header_bytes + 2));
        char bad = 0x00;
        f.write(&bad, 1);
    }
    st = cache::LoadStatus::Miss;
    check(!cache::load_with_origin(dir, id, 4, loaded, parsed, &st) &&
              st == cache::LoadStatus::Corrupt,
          "corrupt v2 payload misses as corrupt");

    // Legacy 8-byte-header entries have no origin: direct miss and recompute.
    check(cache::store(legacy_dir, id, grid), "write legacy v1 prediction");
    st = cache::LoadStatus::Miss;
    check(!cache::load_with_origin(legacy_dir, id, 4, loaded, parsed, &st) &&
              st == cache::LoadStatus::Legacy,
          "legacy v1 .crsp reports Legacy miss");
    std::vector<float> legacy_loaded;
    check(cache::load(legacy_dir, id, 4, legacy_loaded) && legacy_loaded == grid,
          "legacy v1 API still loads legacy entry");
    check(cache::store_with_origin(legacy_dir, id, grid, origin) &&
              cache::load_with_origin(legacy_dir, id, 4, loaded, parsed, &st) &&
              st == cache::LoadStatus::Hit,
          "recomputed v2 entry replaces legacy entry");
    // Legacy small-budget API compatibility (host_retouch.cpp expectation).
    const fs::path budget_dir = root / "predcache-budget";
    check(cache::store(budget_dir, id, grid, 24) && cache::load(budget_dir, id, 4, loaded),
          "legacy store/load keeps 24-byte budget compatibility");
}

void test_request_transaction() {
    using spkhost::SubjectOutcome;
    using spkhost::SubjectRequest;
    const SubjectOutcome ai = fresh_ai("DirectML", 0);

    int applied = 0;
    {
        SubjectRequest req;
        check(SubjectRequest::current() == &req.outcome(), "current() points at active request");
        check(req.outcome().source.empty(), "default request has empty source (not called)");
        spkhost::subject_detail::record_observation(ai);
        check(req.outcome().source == "ai" && req.outcome().inferred, "observation captured");
        spkhost::subject_detail::stage_write("mask", "k1", nullptr, [&]() { ++applied; });
        // destructor without commit
    }
    check(applied == 0, "uncommitted request discards staged mask write");
    check(SubjectRequest::current() == nullptr, "current() is null after request scope");

    {
        SubjectRequest req;
        spkhost::subject_detail::record_observation(ai);
        spkhost::subject_detail::stage_write("mask", "k2", nullptr, [&]() { ++applied; });
        req.commit();
        req.commit();
    }
    check(applied == 1, "commit applies staged mask write once (idempotent commit)");

    {
        SubjectRequest req;
        SubjectOutcome colour;
        colour.source = "colour";
        colour.cache = "none";
        colour.model = "isnet";
        colour.reason = "model_missing";
        spkhost::subject_detail::record_observation(colour);
        int n = 0;
        spkhost::subject_detail::stage_write("mask", "k", nullptr, [&]() { ++n; });
        spkhost::subject_detail::stage_write("prediction", "p", nullptr, [&]() { ++n; });
        req.commit();
        check(n == 0, "committed fallback request never publishes staged cache writes");
    }

    {
        SubjectRequest req;
        spkhost::subject_detail::record_observation(ai);
        int pred = 0, mask = 0;
        spkhost::subject_detail::stage_write("prediction", "p", nullptr, [&]() { ++pred; });
        spkhost::subject_detail::stage_write("mask", "k", nullptr, [&]() { ++mask; });
        req.commit();
        check(pred == 1 && mask == 1,
              "fresh committed inference publishes prediction and mask");
    }

    {
        SubjectRequest req;
        SubjectOutcome degraded = fresh_ai("CPU", -1);
        degraded.cpu_fallback = true;
        degraded.reason = "provider_unavailable";
        degraded.requested_ep = "auto";
        degraded.requested_device = 0;
        spkhost::subject_detail::record_observation(degraded);
        check(req.outcome().source == "ai" && req.outcome().inferred &&
                  req.outcome().cpu_fallback && req.outcome().reason == "provider_unavailable" &&
                  req.outcome().provider == "CPU" && req.outcome().device == -1,
              "GPU-to-CPU fallback remains a real inference with reason");
        int pred = 0, mask = 0;
        spkhost::subject_detail::stage_write("prediction", "p", nullptr, [&]() { ++pred; });
        spkhost::subject_detail::stage_write("mask", "k", nullptr, [&]() { ++mask; });
        req.commit();
        check(pred == 0 && mask == 0,
              "degraded GPU-to-CPU fallback never publishes mask or prediction cache");
    }

    {
        SubjectRequest req;
        SubjectOutcome explicit_cpu = fresh_ai("CPU", -1);
        explicit_cpu.requested_ep = "cpu";
        explicit_cpu.requested_device = 0;
        spkhost::subject_detail::record_observation(explicit_cpu);
        int pred = 0, mask = 0;
        spkhost::subject_detail::stage_write("prediction", "p", nullptr, [&]() { ++pred; });
        spkhost::subject_detail::stage_write("mask", "k", nullptr, [&]() { ++mask; });
        req.commit();
        check(pred == 1 && mask == 1 && !req.outcome().cpu_fallback,
              "non-degraded explicit CPU keeps mask and prediction caching");
    }

    {
        SubjectRequest req;
        SubjectOutcome cached = ai;
        cached.cache = "prediction";
        cached.inferred = false;
        spkhost::subject_detail::record_observation(cached);
        int pred = 0, mask = 0;
        spkhost::subject_detail::stage_write("prediction", "p", nullptr, [&]() { ++pred; });
        spkhost::subject_detail::stage_write("mask", "k", nullptr, [&]() { ++mask; });
        req.commit();
        check(pred == 0 && mask == 1,
              "cache-hit request never republishes prediction");
    }

    {
        SubjectRequest req;
        spkhost::subject_detail::record_observation(ai);
        int n = 0;
        spkhost::subject_detail::stage_write("mask", "k", nullptr, [&]() { ++n; });
        spkhost::clear_subject_mask_cache();
        req.commit();
        check(n == 0, "generation bump (mask cache clear) drops stale staged writes");
    }

    {
        int outer = 0, inner = 0;
        SubjectRequest o;
        spkhost::subject_detail::record_observation(ai);
        spkhost::subject_detail::stage_write("mask", "outer", nullptr, [&]() { ++outer; });
        {
            SubjectRequest i;
            check(SubjectRequest::current() == &i.outcome(), "nested current() is inner request");
            spkhost::subject_detail::record_observation(SubjectOutcome{});
            spkhost::subject_detail::stage_write("mask", "inner", nullptr, [&]() { ++inner; });
        }
        check(o.outcome().source == "ai", "inner request does not mutate outer outcome");
        o.commit();
        check(outer == 1 && inner == 0, "nested uncommitted write discarded, outer published");
    }

    {
        using namespace spkhost::subject_detail;
        SubjectRequest req;
        record_observation(ai);
        SubjectOutcome hit = ai;
        hit.cache = "mask";
        hit.inferred = false;
        record_observation(hit);
        check(req.outcome().inferred && req.outcome().cache == "none",
              "mask hit in same request does not misreport fresh inference as cache");

        SubjectRequest disk_hit;
        SubjectOutcome disk = ai;
        disk.cache = "prediction";
        disk.inferred = false;
        record_observation(disk);
        SubjectOutcome mask_hit = disk;
        mask_hit.cache = "mask";
        record_observation(mask_hit);
        check(disk_hit.outcome().cache == "prediction" && !disk_hit.outcome().inferred,
              "disk prediction hit keeps provenance over later mask hit");

        SubjectRequest cached_degenerate;
        SubjectOutcome cached_disk = disk;
        record_observation(cached_disk);
        SubjectOutcome cached_ellipse = cached_disk;
        cached_ellipse.source = "ellipse";
        cached_ellipse.reason = "degenerate_mask";
        record_observation(cached_ellipse);
        check(cached_degenerate.outcome().source == "ellipse" &&
                  cached_degenerate.outcome().reason == "degenerate_mask" &&
                  cached_degenerate.outcome().cache == "prediction" &&
                  !cached_degenerate.outcome().inferred &&
                  cached_degenerate.outcome().provider == "DirectML" &&
                  cached_degenerate.outcome().device == 0 &&
                  cached_degenerate.outcome().model == "isnet",
              "cached prediction degenerate cleanup reports ellipse/degenerate_mask/cache=prediction");
        int cpred = 0, cmask = 0;
        stage_write("prediction", "cp", nullptr, [&]() { ++cpred; });
        stage_write("mask", "ck", nullptr, [&]() { ++cmask; });
        cached_degenerate.commit();
        check(cpred == 0 && cmask == 0,
              "cached degenerate ellipse publishes no mask or prediction cache");

        SubjectRequest cached_normal;
        record_observation(cached_disk);
        record_observation(cached_disk);
        check(cached_normal.outcome().source == "ai" &&
                  cached_normal.outcome().cache == "prediction" &&
                  !cached_normal.outcome().inferred &&
                  cached_normal.outcome().reason == "none" &&
                  cached_normal.outcome().provider == "DirectML",
              "cached normal mask keeps ai/prediction provenance");

        SubjectRequest cached_public;
        record_observation(cached_disk);
        SubjectOutcome public_cleanup;
        public_cleanup.source = "ellipse";
        public_cleanup.cache = "none";
        public_cleanup.reason = "degenerate_mask";
        record_observation(public_cleanup);
        check(cached_public.outcome().source == "ellipse" &&
                  cached_public.outcome().reason == "degenerate_mask" &&
                  cached_public.outcome().cache == "prediction" &&
                  !cached_public.outcome().inferred &&
                  cached_public.outcome().provider == "DirectML" &&
                  cached_public.outcome().device == 0,
              "cached prediction with public cleanup keeps cache and reports ellipse");

        SubjectRequest pv1;
        SubjectOutcome failed;
        failed.source = "failed";
        failed.cache = "none";
        failed.model = "isnet";
        failed.reason = "model_missing";
        failed.requested_ep = "cpu";
        record_observation(failed);
        SubjectOutcome colour = failed;
        colour.source = "colour";
        record_observation(colour);
        check(pv1.outcome().source == "colour" && pv1.outcome().reason == "model_missing",
              "PV1 two-attempt merge ends at colour fallback");

        SubjectRequest post;
        SubjectOutcome ellipse = ai;
        ellipse.source = "ellipse";
        ellipse.reason = "degenerate_mask";
        record_observation(ellipse);
        check(post.outcome().source == "ellipse" && post.outcome().inferred &&
                  post.outcome().reason == "degenerate_mask",
              "post-neural ellipse keeps inferred=true and degenerate_mask reason");
        int pred = 0, mask = 0;
        stage_write("prediction", "p", nullptr, [&]() { ++pred; });
        stage_write("mask", "k", nullptr, [&]() { ++mask; });
        post.commit();
        check(pred == 0 && mask == 0,
              "post-neural ellipse publishes no cache writes");

        SubjectRequest post_public;
        record_observation(ai);
        SubjectOutcome cleanup;
        cleanup.source = "ellipse";
        cleanup.cache = "none";
        cleanup.reason = "degenerate_mask";
        record_observation(cleanup);
        check(post_public.outcome().source == "ellipse" &&
                  post_public.outcome().reason == "degenerate_mask" &&
                  post_public.outcome().inferred &&
                  post_public.outcome().provider == "DirectML" &&
                  post_public.outcome().device == 0,
              "public mask cleanup after fresh Run discloses ellipse but keeps fresh identity");

        SubjectRequest cache_first;
        record_observation(disk);
        record_observation(ai);
        check(cache_first.outcome().inferred && cache_first.outcome().cache == "none",
              "fresh Run after cached observation wins");
    }

    {
        const uint64_t before = spkhost::subject_detail::current_generation();
        spkhost::clear_subject_mask_cache();
        check(spkhost::subject_detail::current_generation() > before,
              "clear_subject_mask_cache bumps cache generation");
        spkhost::ai::AiRuntimeConfig ep_change;
        ep_change.ep_preference = "dml";
        spkhost::ai::AiRuntime::instance().configure_runtime(ep_change);
        check(spkhost::subject_detail::current_generation() > before + 1,
              "EP runtime reconfiguration bumps cache generation");
        spkhost::ai::AiRuntimeConfig ep_reset;
        ep_reset.ep_preference = "cpu";
        ep_reset.device_id = 0;
        spkhost::ai::AiRuntime::instance().configure_runtime(ep_reset);
    }
}

void require_no_cache_files(const fs::path& dir, const std::string& what) {
    if (!fs::exists(dir)) return;
    size_t files = 0;
    for (const auto& entry : fs::recursive_directory_iterator(dir)) {
        if (entry.is_regular_file()) {
            ++files;
            std::cout << "unexpected cache file: " << entry.path().filename().string() << "\n";
        }
    }
    check(files == 0, what);
}

void test_subject_mask_fallbacks(const fs::path& root) {
    using namespace spkhost;
    const fs::path cache_dir = root / "subjects-cache";
    check(!fs::exists(cache_dir), "fresh test cache directory is unused");
    set_env("CLEARROLL_RETOUCH_CACHE_DIR", cache_dir.string());
    ai::AiRuntime::instance().configure_resources("");
    ai::AiRuntimeConfig cfg;
    cfg.ep_preference = "cpu";
    cfg.device_id = 0;
    ai::AiRuntime::instance().configure_runtime(cfg);

    const uint32_t W = 96, H = 96;
    const std::vector<float> scene = make_scene(W, H);
    const fs::path missing_model = root / "missing-isnet.onnx";
    check(!fs::exists(missing_model), "missing-model fixture path is unused");
    configure_subject_segmenter_model(missing_model.string());

    // PV2: missing model -> colour matte fallback, honestly reported, uncached.
    {
        SubjectRequest req;
        SubjectMask mask = build_subject_mask(scene.data(), W, H, "key-colour", nullptr, true);
        const SubjectOutcome& o = req.outcome();
        check(!mask.sdf.empty(), "rich synthetic frame builds colour matte");
        check(o.source == "colour", "missing model reports heuristic colour source");
        check(o.cache == "none" && !o.inferred, "colour fallback is not inference/cache");
        check(o.model == "isnet", "model kind is safe enum isnet");
        check(o.provider.empty() && o.device == -1 && !o.cpu_fallback,
              "colour fallback reports no ORT provider/device");
        check(o.reason == "model_missing", "colour fallback keeps model_missing reason");
        check(o.requested_ep == "cpu" && o.requested_device == 0,
              "requested ep/device reflect effective config");
        for (const std::string& field : {o.model, o.provider, o.requested_ep, o.reason}) {
            check(field.find(root.string()) == std::string::npos &&
                      field.find("missing-isnet") == std::string::npos &&
                      field.find('/') == std::string::npos && field.find('\\') == std::string::npos,
                  "outcome never echoes a filesystem path");
        }
        // Same request second call must also not report cache hit.
        SubjectMask again = build_subject_mask(scene.data(), W, H, "key-colour", nullptr, true);
        check(!again.sdf.empty() && req.outcome().source == "colour" &&
                  req.outcome().cache == "none" && !req.outcome().inferred,
              "repeated fallback in one request stays uncached colour");
        req.commit();
        require_no_cache_files(cache_dir, "colour fallback never writes prediction cache");
    }
    {
        SubjectRequest req;
        SubjectMask mask = build_subject_mask(scene.data(), W, H, "key-colour", nullptr, true);
        check(!mask.sdf.empty() && req.outcome().source == "colour" &&
                  req.outcome().cache == "none" &&
                  req.outcome().reason == "model_missing",
              "fallback mask was not written into g_mask_cache");
        req.commit();
    }

    // PV1: encoded source without model and allow_source_matte=false -> empty/failed.
    std::vector<float> pv1_encoded(size_t(W) * H * 3);
    for (size_t i = 0; i < pv1_encoded.size(); ++i)
        pv1_encoded[i] = float(srgb_encode(double(scene[i])));
    SubjectSource pv1_source;
    pv1_source.rgb = pv1_encoded.data();
    pv1_source.width = W;
    pv1_source.height = H;
    {
        SubjectRequest req;
        SubjectMask empty = build_subject_mask(nullptr, W, H, "key-pv1", &pv1_source, false);
        const SubjectOutcome& o = req.outcome();
        check(empty.sdf.empty(), "PV1 missing model returns empty matte (engine_error path)");
        check(o.source == "failed" && o.cache == "none" && !o.inferred &&
                  o.provider.empty() && o.device == -1 && o.reason == "model_missing",
              "PV1 missing model reports failed/model_missing without false matte");
        req.commit();
        require_no_cache_files(cache_dir, "PV1 failure writes no prediction cache");
    }
    {
        SubjectRequest req;
        SubjectMask empty = build_subject_mask(nullptr, W, H, "key-pv1", &pv1_source, false);
        check(empty.sdf.empty() && req.outcome().source == "failed" &&
                  req.outcome().cache == "none",
              "failed PV1 matte not cached in g_mask_cache");
        req.commit();
    }

    // Flat frame -> centre ellipse fallback, uncached.
    const std::vector<float> flat(size_t(W) * H * 3, 0.0f);
    {
        SubjectRequest req;
        SubjectMask mask = build_subject_mask(flat.data(), W, H, "key-flat", nullptr, true);
        const SubjectOutcome& o = req.outcome();
        check(!mask.sdf.empty(), "flat frame still yields centre ellipse");
        check(o.source == "ellipse" && o.cache == "none" && !o.inferred &&
                  !o.reason.empty() && o.provider.empty() && o.device == -1,
              "flat frame reports ellipse fallback without provider/inference");
        req.commit();
        require_no_cache_files(cache_dir, "degenerate ellipse writes no prediction cache");
    }
    {
        SubjectRequest req;
        SubjectMask mask = build_subject_mask(flat.data(), W, H, "key-flat", nullptr, true);
        check(!mask.sdf.empty() && req.outcome().source == "ellipse" &&
                  req.outcome().cache == "none",
              "degenerate ellipse not cached in g_mask_cache");
        req.commit();
    }

    // Public mask_from_probability empty cleanup -> ellipse observation.
    {
        SubjectRequest req;
        std::vector<float> zeros(16 * 16, 0.0f);
        SubjectMask mask = subject_mask_from_probability(zeros, 16, 16, 16, 16);
        check(!mask.sdf.empty() && req.outcome().source == "ellipse" &&
                  req.outcome().reason == "degenerate_mask" && !req.outcome().inferred &&
                  req.outcome().cache == "none",
              "mask_from_probability degenerate cleanup reports ellipse/degenerate_mask");
    }

    // Direct prediction failure observation (retouch path).
    {
        SubjectRequest req;
        std::vector<float> prob;
        uint32_t pw = 0, ph = 0;
        std::string err;
        SubjectOutcome o;
        bool ok = predict_subject_probability_with_outcome(scene.data(), W, H, prob, pw, ph, err,
                                                           false, o);
        check(!ok && o.source == "failed" && o.cache == "none" && !o.inferred &&
                  o.reason == "model_missing" && o.model == "isnet" && o.provider.empty() &&
                  o.device == -1 && req.outcome().source == "failed",
              "direct predict missing model reports failed/model_missing");
        check(err.find("ONNX model not found") != std::string::npos,
              "legacy error string preserved for diagnosis");
        req.commit();
    }

    // Invalid frame observation.
    {
        SubjectRequest req;
        std::vector<float> prob;
        uint32_t pw = 0, ph = 0;
        std::string err;
        SubjectOutcome o;
        bool ok = predict_subject_probability_with_outcome(nullptr, 8, 8, prob, pw, ph, err, false, o);
        check(!ok && o.source == "failed" && o.reason == "invalid_input" && !o.inferred,
              "invalid frame reports failed/invalid_input");
    }

    // Same-path failure latch: explicit reconfigure retries after file fix.
    {
        const fs::path repairable = root / "repairable-isnet.onnx";
        check(!fs::exists(repairable), "repairable fixture path is unused");
        configure_subject_segmenter_model(repairable.string());
        SubjectOutcome first;
        std::vector<float> prob;
        uint32_t pw = 0, ph = 0;
        std::string err;
        {
            SubjectRequest req;
            bool ok = predict_subject_probability_with_outcome(scene.data(), W, H, prob, pw, ph,
                                                               err, false, first);
            check(!ok && first.source == "failed" && first.reason == "model_missing",
                  "missing model first attempt fails with model_missing");
            req.commit();
        }
        std::ofstream(repairable, std::ios::binary) << "synthetic-not-valid-onnx";
        configure_subject_segmenter_model(repairable.string());  // same path reconfigure
        SubjectOutcome second;
        {
            SubjectRequest req;
            bool ok = predict_subject_probability_with_outcome(scene.data(), W, H, prob, pw, ph,
                                                               err, false, second);
            check(!ok && second.source == "failed",
                  "invalid fixed file still fails without crashing");
            check(second.reason != "model_missing" && !second.reason.empty(),
                  "explicit same-path reconfigure clears attempted() latch and retries");
            check(second.reason == "runtime_unavailable" || second.reason == "model_load_failed",
                  "retry reports runtime/model failure rather than stuck old error");
            req.commit();
        }
        check(fs::exists(repairable), "repaired fixture remains in isolated work dir");
        require_no_cache_files(cache_dir, "failed same-path retries write no prediction cache");
    }
    set_env("CLEARROLL_RETOUCH_CACHE_DIR", "");
}

}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc < 2) {
            std::cerr << "usage: core_selftest <fresh-empty-temp-root>\n";
            return 2;
        }
        std::error_code ec;
        const fs::path raw_root = fs::absolute(fs::path(argv[1]), ec);
        if (ec) throw std::runtime_error("invalid test root path");
        const auto root_status = fs::symlink_status(raw_root, ec);
        if (ec || fs::is_symlink(root_status) || !fs::is_directory(root_status))
            throw std::runtime_error("test root must be an existing real directory (no symlinks)");
        if (!fs::is_empty(raw_root, ec) || ec)
            throw std::runtime_error("test root must be empty (refuse reuse)");
        const fs::path root = fs::canonical(raw_root, ec);
        if (ec) throw std::runtime_error("cannot resolve test root");
        // Exclusive directory creation; refuse to reuse any existing path.
        fs::path work;
        std::random_device rd;
        for (int attempt = 0; attempt < 32 && work.empty(); ++attempt) {
            char name[64]{};
            std::snprintf(name, sizeof(name), "core-%08x%08x", unsigned(rd()), unsigned(rd()));
            const fs::path candidate = root / name;
            ec.clear();
            if (!fs::create_directory(candidate, ec) || ec) continue;
            const auto status = fs::symlink_status(candidate, ec);
            const fs::path real = fs::canonical(candidate, ec);
            if (!ec && !fs::is_symlink(status) && fs::is_directory(status) &&
                real.parent_path() == root && real == candidate)
                work = candidate;
        }
        if (work.empty()) throw std::runtime_error("could not create exclusive test directory");
        test_prediction_cache(work);
        test_request_transaction();
        test_subject_mask_fallbacks(work);
        if (g_failures != 0) {
            std::cout << "core selftest: " << g_failures << "/" << g_checks << " checks failed\n";
            return 1;
        }
        std::cout << "core selftest: " << g_checks << " checks passed\n";
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << "core selftest exception: " << ex.what() << "\n";
        return 2;
    }
}
