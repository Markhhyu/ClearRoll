// segmentation_model.cpp -- optional ISNet subject segmentation built on AiRuntime.
#include "segmentation_model.hpp"
#include "subject_prediction_cache.hpp"
#include "subject_outcome.hpp"
#include "local_adjust.hpp"
#include "ai/ai_runtime.hpp"
#include "ai/ort_compat.hpp"
#include "ai/ort_session.hpp"

#include <algorithm>
#include <array>
#include <cctype>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace spkhost {
namespace {

constexpr int kModelEdge = 1024;
constexpr const char* kSubjectTask = "subject-segmentation";

struct StagedPrediction {
    std::vector<float> grid;
    SubjectOutcome origin;
};

void fill_requested(SubjectOutcome& out) {
    auto& runtime = ai::AiRuntime::instance();
    out.requested_ep = runtime.effective_ep_preference();
    out.requested_device = runtime.effective_device_id();
}

std::string classify_failure_text(const std::string& error, const std::string& model_path) {
    auto has = [&](const char* needle) { return error.find(needle) != std::string::npos; };
    if (has("ONNX model not found") || has("ONNX model path is empty") ||
        has("no model configured") || has("model not configured"))
        return "model_missing";
    if (has("onnxruntime") || has("OrtGetApiBase") || has("could not load") ||
        has("API version") || has("dynamic ONNX Runtime") ||
        has("execution provider is unavailable") || has("is only available") ||
        has("not found in the L1"))
        return "runtime_unavailable";
    if (has("unexpected tensor size") || has("non-finite") || has("empty tensor") ||
        has("invalid ONNX input"))
        return "invalid_output";
    if (has("AppendExecutionProvider") || has("not exported") || has("provider"))
        return "provider_unavailable";
    if (has("session failed") || has("CreateSession") || has("ONNX model") || has("bind"))
        return "model_load_failed";
    if (model_path.empty()) return "model_missing";
    return "unknown";
}

std::string resolve_fallback_model(const std::string& resources) {
#ifdef _WIN32
    namespace fs = std::filesystem;
    const wchar_t* env = _wgetenv(L"CLEARROLL_SEGMENTATION_MODEL");
    if (!env || !*env) env = _wgetenv(L"SPEKTRALAB_SEGMENTATION_MODEL");
    if (env && *env) {
        const fs::path from_env(env);
        std::error_code ec;
        if (fs::is_regular_file(from_env, ec)) return ai::detail::narrow(from_env.wstring());
    }
    if (!resources.empty()) {
        const fs::path root = ai::detail::utf8_fs(resources);
        const fs::path candidates[] = {
            root / "segmentation" / "isnet-general-use-fp16.onnx",
            root / "segmentation" / "isnet-general-use.onnx",
            root.parent_path() / "segmentation" / "isnet-general-use-fp16.onnx",
            root.parent_path() / "segmentation" / "isnet-general-use.onnx",
            root.parent_path().parent_path() / "segmentation" / "isnet-general-use-fp16.onnx",
            root.parent_path().parent_path() / "segmentation" / "isnet-general-use.onnx",
        };
        std::error_code ec;
        for (const auto& candidate : candidates) {
            if (fs::is_regular_file(candidate, ec)) return ai::detail::narrow(candidate.wstring());
        }
    }
#else
    (void)resources;
#endif
    return {};
}

std::string& cached_status_storage() {
    static std::string status = "not configured";
    return status;
}

std::mutex& cached_status_mutex() {
    static std::mutex mu;
    return mu;
}

void update_cached_status(const std::string& text) {
    std::lock_guard<std::mutex> lock(cached_status_mutex());
    cached_status_storage() = text;
}

float srgb(float linear) {
    if (!(linear > 0.0f)) return 0.0f;
    if (linear >= 1.0f) return 1.0f;
    return linear <= 0.0031308f ? 12.92f * linear : 1.055f * std::pow(linear, 1.0f / 2.4f) - 0.055f;
}

struct SegmentPreprocess {
    int edge = kModelEdge;
    std::array<float, 3> mean = {0.5f, 0.5f, 0.5f};
    std::array<float, 3> inv_std = {1.0f, 1.0f, 1.0f};
    bool use_sigmoid = false;
};

bool looks_like_birefnet(const std::string& path) {
    std::string lower = path;
    for (char& c : lower) c = char(std::tolower(static_cast<unsigned char>(c)));
    return lower.find("birefnet") != std::string::npos;
}

SegmentPreprocess resolve_preprocess(const ai::AiModelSpec* spec, const std::string& resolved_path) {
    SegmentPreprocess cfg;
    const bool biref = looks_like_birefnet(resolved_path);
    if (biref) {
        cfg.mean = {0.485f, 0.456f, 0.406f};
        cfg.inv_std = {1.0f / 0.229f, 1.0f / 0.224f, 1.0f / 0.225f};
        cfg.use_sigmoid = true;
    }
    if (spec) {
        if (spec->input_size >= 64 && spec->input_size <= 4096) cfg.edge = spec->input_size;
        if (spec->has_norm) {
            cfg.mean = spec->mean;
            for (int c = 0; c < 3; ++c) {
                cfg.inv_std[size_t(c)] = spec->std[size_t(c)] > 1e-6f ? (1.0f / spec->std[size_t(c)]) : 1.0f;
            }
        }
        if (spec->activation == "sigmoid") cfg.use_sigmoid = true;
        else if (spec->activation == "minmax") cfg.use_sigmoid = false;
    }
    return cfg;
}

std::filesystem::path prediction_dir() {
#ifdef _WIN32
    const auto* root = _wgetenv(L"CLEARROLL_RETOUCH_CACHE_DIR");
#else
    const auto* root = std::getenv("CLEARROLL_RETOUCH_CACHE_DIR");
#endif
    if (!root || !*root) return {};
    return std::filesystem::path(root) / "subjects-v1";
}

std::string prediction_key(const ai::AiModelSpec& spec, const SegmentPreprocess& prep,
                           const std::vector<float>& prepared) {
    auto& runtime = ai::AiRuntime::instance();
    uint64_t config = prediction_cache::basis;
    const char* level = std::getenv("CLEARROLL_ORT_OPT_LEVEL");
    cache_hash::fnv1a_str(config, level && *level ? level : "default-v2");
    for (const auto& field : {spec.model_path, spec.pack_id, spec.backend, spec.precision, spec.runtime_dir,
                              spec.activation, runtime.effective_ep_preference(),
                              std::to_string(runtime.effective_device_id()), std::to_string(runtime.effective_intra_threads())})
        cache_hash::fnv1a_str(config, field);
    cache_hash::fnv1a_update(config, &prep.edge, sizeof(prep.edge));
    cache_hash::fnv1a_update(config, &prep.use_sigmoid, sizeof(prep.use_sigmoid));
    cache_hash::fnv1a_update(config, prep.mean.data(), sizeof(prep.mean));
    cache_hash::fnv1a_update(config, prep.inv_std.data(), sizeof(prep.inv_std));
    return prediction_cache::key(ai::detail::utf8_fs(spec.model_path), config, prepared);
}

bool keep_segmenter_resident() {
    const char* env = std::getenv("CLEARROLL_AI_KEEP_SEGMENTER");
    return env && std::strcmp(env, "1") == 0;
}

void log_segmenter_ready_once(const std::string& model_path, const std::string& status) {
    static std::mutex mu;
    static std::string last_sig;
    const std::string sig = model_path + "|" + status;
    std::lock_guard<std::mutex> lock(mu);
    if (sig == last_sig || status.empty()) return;
    last_sig = sig;
    std::string name = model_path;
    const size_t slash = name.find_last_of("/\\");
    if (slash != std::string::npos) name = name.substr(slash + 1);
    if (name.empty()) name = "subject-segmentation";
    std::fprintf(stderr, "clearroll-host info: subject segmenter: %s %s\n",
                 name.c_str(), status.c_str());
    std::fflush(stderr);
}

bool to_square_input(const float* rgb, uint32_t width, uint32_t height, bool encoded,
                     const SegmentPreprocess& prep, std::vector<float>& input) {
    if (!rgb || width == 0 || height == 0 || prep.edge < 64) return false;
    const uint32_t edge = uint32_t(prep.edge);
    input.resize(size_t(edge) * edge * 3);
    const double sx = double(width) / edge;
    const double sy = double(height) / edge;
    const unsigned threads = local_worker_count(edge, edge);
    auto fill = [&](uint32_t y_begin, uint32_t y_end) {
        for (uint32_t y = y_begin; y < y_end; ++y) {
            double fy = (double(y) + 0.5) * sy - 0.5;
            int y0 = int(std::floor(fy));
            double wy = fy - double(y0);
            if (y0 < 0) { y0 = 0; wy = 0.0; }
            const int y1 = std::min<int>(int(height) - 1, y0 + 1);
            for (uint32_t x = 0; x < edge; ++x) {
                double fx = (double(x) + 0.5) * sx - 0.5;
                int x0 = int(std::floor(fx));
                double wx = fx - double(x0);
                if (x0 < 0) { x0 = 0; wx = 0.0; }
                const int x1 = std::min<int>(int(width) - 1, x0 + 1);
                const float* p00 = rgb + (size_t(y0) * width + x0) * 3;
                const float* p10 = rgb + (size_t(y0) * width + x1) * 3;
                const float* p01 = rgb + (size_t(y1) * width + x0) * 3;
                const float* p11 = rgb + (size_t(y1) * width + x1) * 3;
                float channels[3];
                for (int c = 0; c < 3; ++c) {
                    const double top = double(p00[c]) * (1.0 - wx) + double(p10[c]) * wx;
                    const double bottom = double(p01[c]) * (1.0 - wx) + double(p11[c]) * wx;
                    const double linear = top * (1.0 - wy) + bottom * wy;
                    channels[c] = encoded ? std::clamp(float(linear), 0.0f, 1.0f) : srgb(float(linear));
                }
                const size_t at = size_t(y) * edge + x;
                input[at] = (channels[0] - prep.mean[0]) * prep.inv_std[0];
                input[size_t(edge) * edge + at] = (channels[1] - prep.mean[1]) * prep.inv_std[1];
                input[size_t(edge) * edge * 2 + at] = (channels[2] - prep.mean[2]) * prep.inv_std[2];
            }
        }
    };
    if (threads <= 1) {
        fill(0, edge);
    } else {
        std::vector<std::thread> pool;
        const uint32_t step = (edge + threads - 1) / threads;
        for (unsigned t = 0; t < threads; ++t) {
            const uint32_t y0 = t * step, y1 = std::min(edge, y0 + step);
            if (y0 >= y1) break;
            pool.emplace_back(fill, y0, y1);
        }
        for (std::thread& th : pool) th.join();
    }
    return true;
}

bool normalize_probability(const std::vector<float>& raw, int edge, bool use_sigmoid,
                           std::vector<float>& probability, std::string& error) {
    const size_t expected = size_t(edge) * size_t(edge);
    if (raw.size() < expected) {
        error = "subject model returned an unexpected tensor size";
        return false;
    }
    const size_t pixels = expected;
    float low = raw[0], high = raw[0];
    for (size_t i = 1; i < pixels; ++i) {
        low = std::min(low, raw[i]);
        high = std::max(high, raw[i]);
    }
    probability.resize(pixels);
    if (use_sigmoid) {
        const bool is_logits = (low < -0.05f || high > 1.05f);
        if (is_logits) {
            for (size_t i = 0; i < pixels; ++i) {
                const float x = std::clamp(raw[i], -40.0f, 40.0f);
                probability[i] = 1.0f / (1.0f + std::exp(-x));
            }
        } else {
            for (size_t i = 0; i < pixels; ++i) {
                probability[i] = std::clamp(raw[i], 0.0f, 1.0f);
            }
        }
        return true;
    }
    const float span = high - low;
    if (span > 1e-6f) {
        const float inv = 1.0f / span;
        for (size_t i = 0; i < pixels; ++i) {
            probability[i] = std::clamp((raw[i] - low) * inv, 0.0f, 1.0f);
        }
    } else {
        std::fill(probability.begin(), probability.end(), 0.0f);
    }
    return true;
}

bool execute_segmenter(ai::OrtSessionWrapper& session,
                       const std::vector<float>& prepared,
                       const SegmentPreprocess& prep,
                       std::vector<float>& probability,
                       std::string& error) {
    if (prepared.size() != size_t(prep.edge) * size_t(prep.edge) * 3) {
        error = "subject model input has the wrong size";
        return false;
    }
    const int64_t dims[4] = {1, 3, prep.edge, prep.edge};
    std::vector<float> raw_out;
    if (!session.run_single_float(prepared.data(), prepared.size(), dims, 4, raw_out, nullptr, error)) {
        return false;
    }
    return normalize_probability(raw_out, prep.edge, prep.use_sigmoid, probability, error);
}

}  // namespace

struct SubjectEpSession {
    ai::OrtSessionWrapper wrapper;
    std::string status_cache;
};

void configure_subject_segmenter(const std::string& resources_dir) {
    ai::AiRuntime::instance().configure_resources(resources_dir);
}

void configure_subject_segmenter_model(const std::string& model_path) {
    auto& runtime = ai::AiRuntime::instance();
    if (model_path.empty()) {
        runtime.clear_task_model(kSubjectTask);
        update_cached_status("segmentation model cleared");
        return;
    }
    ai::AiModelSpec spec;
    spec.task = kSubjectTask;
    spec.model_path = model_path;
    spec.backend = "onnx";
    runtime.set_task_model(spec);
    update_cached_status("segmentation model updated");
}

bool subject_segmenter_available() {
    std::string error;
    const bool ok = ai::AiRuntime::instance().ensure_ort_session(kSubjectTask, resolve_fallback_model, error);
    update_cached_status(ai::AiRuntime::instance().task_status(kSubjectTask));
    return ok;
}

const std::string& subject_segmenter_status() {
    update_cached_status(ai::AiRuntime::instance().task_status(kSubjectTask));
    return cached_status_storage();
}

namespace {

bool predict_subject_probability_impl(const float* linear_rgb, uint32_t width, uint32_t height,
                                      std::vector<float>& probability, uint32_t& pw, uint32_t& ph,
                                      std::string& error, bool encoded_srgb, SubjectOutcome& outcome) {
    outcome = SubjectOutcome{};
    outcome.cache = "none";
    fill_requested(outcome);
    auto& runtime = ai::AiRuntime::instance();
    ai::AiModelSpec spec;
    const bool has_spec = runtime.task_model_spec(kSubjectTask, spec);
    const std::string expected_path = has_spec
        ? spec.model_path
        : resolve_fallback_model(runtime.resources_dir());
    outcome.model = subject_detail::model_kind_from_path(expected_path);
    const SegmentPreprocess prep = resolve_preprocess(has_spec ? &spec : nullptr, expected_path);
    std::vector<float> prepared;
    if (!to_square_input(linear_rgb, width, height, encoded_srgb, prep, prepared)) {
        error = "invalid frame for subject segmentation";
        outcome.source = "failed";
        outcome.reason = "invalid_input";
        subject_detail::record_observation(outcome);
        return false;
    }
    // Key the exact normalized input before loading ONNX. Geometry, source
    // edits and retouch affect this tensor. The editable mask is still rebuilt.
    std::filesystem::path dir;
    std::string id;
    try {
        if (has_spec && spec.backend == "onnx") dir = prediction_dir();
        if (!dir.empty() && !std::filesystem::is_symlink(dir)) {
            id = prediction_key(spec, prep, prepared);
            // Read-your-writes: a fresh prediction staged earlier in this same
            // request must not trigger a second Run.
            if (auto staged = subject_detail::find_staged("prediction", id,
                                                          subject_detail::current_generation())) {
                auto saved = std::static_pointer_cast<StagedPrediction>(staged);
                if (saved && saved->grid.size() == size_t(prep.edge) * prep.edge) {
                    probability = saved->grid;
                    pw = ph = uint32_t(prep.edge);
                    outcome = saved->origin;
                    outcome.cache = "prediction";
                    outcome.inferred = false;
                    std::fprintf(stderr, "clearroll-host info: subject prediction cache hit\n");
                    subject_detail::record_observation(outcome);
                    return true;
                }
            }
            SubjectOutcome stored;
            if (prediction_cache::load_with_origin(dir, id, size_t(prep.edge) * prep.edge,
                                                   probability, stored)) {
                pw = ph = uint32_t(prep.edge);
                outcome = stored;
                outcome.cache = "prediction";
                outcome.inferred = false;
                std::fprintf(stderr, "clearroll-host info: subject prediction cache hit\n");
                subject_detail::record_observation(outcome);
                return true;
            }
            // Legacy v1 entries (no provenance) and corrupt files miss and are
            // recomputed; nothing unknown is ever reported as neural origin.
        }
    } catch (const std::exception&) {
        id.clear();  // Cache I/O is optional. Infer normally.
    }
    std::string used_provider;
    std::string run_failure;
    using Clock = std::chrono::steady_clock;
    const auto started = Clock::now();
    auto ready = started, inferred = started;
    const bool ok = runtime.with_ort_session(
        kSubjectTask,
        resolve_fallback_model,
        [&](ai::OrtSessionWrapper& session, std::string& run_error) {
            log_segmenter_ready_once(session.model_path(), session.status());
            ready = Clock::now();
            const bool ran = execute_segmenter(session, prepared, prep, probability, run_error);
            inferred = Clock::now();
            if (ran) {
                used_provider = session.provider();
                log_segmenter_ready_once(session.model_path(), session.status());
                outcome.source = "ai";
                outcome.cache = "none";
                outcome.inferred = true;
                outcome.model = session.model_kind();
                outcome.provider = session.provider();
                outcome.requested_ep = session.requested_ep();
                outcome.requested_device = session.requested_device();
                outcome.device = session.actual_device();
                outcome.cpu_fallback = session.cpu_fallback();
                outcome.reason = outcome.cpu_fallback ? session.fallback_reason() : "none";
            } else {
                const std::string wrapper_reason = session.failure_reason();
                run_failure = (wrapper_reason.empty() || wrapper_reason == "none")
                    ? classify_failure_text(run_error + " " + session.status(), expected_path)
                    : wrapper_reason;
                if (run_failure.empty() || run_failure == "none") run_failure = "run_failed";
                outcome.source = "failed";
                outcome.cache = "none";
                outcome.inferred = false;
                outcome.model = session.model_kind();
                outcome.provider.clear();
                outcome.requested_ep = session.requested_ep();
                outcome.requested_device = session.requested_device();
                outcome.device = -1;
                outcome.cpu_fallback = false;
                outcome.reason = run_failure;
            }
            return ran;
        },
        error);
    update_cached_status(runtime.task_status(kSubjectTask));
    if (!ok) {
        std::string reason = runtime.task_failure_reason(kSubjectTask);
        if (reason.empty() || reason == "none") {
            if (!run_failure.empty() && run_failure != "none") reason = run_failure;
            else reason = classify_failure_text(error, expected_path);
        }
        outcome.source = "failed";
        outcome.cache = "none";
        outcome.inferred = false;
        if (outcome.model.empty()) outcome.model = subject_detail::model_kind_from_path(expected_path);
        outcome.provider.clear();
        outcome.device = -1;
        outcome.cpu_fallback = false;
        outcome.reason = reason.empty() ? std::string("unknown") : reason;
        subject_detail::record_observation(outcome);
        return false;
    }
    subject_detail::record_observation(outcome);
    // The resulting mask is cached on CPU (~384 KB) per frame/geometry, while
    // DirectML/GPU segmentation sessions (especially BiRefNet at ~2.5 GB) hold
    // large VRAM arenas that starve Vulkan full-res RAW renders on 8 GB GPUs.
    // Release GPU VRAM immediately before Vulkan renders the frame.
    if (!used_provider.empty() && used_provider != "CPU" && !keep_segmenter_resident()) {
        runtime.unload_task(kSubjectTask);
    }
    const auto ms = [](auto d) { return std::chrono::duration<double, std::milli>(d).count(); };
    std::fprintf(stderr, "clearroll-host info: subject provider=%s prepare_ms=%.1f inference_ms=%.1f release_ms=%.1f\n",
                 used_provider.c_str(), ms(ready - started), ms(inferred - ready), ms(Clock::now() - inferred));
    if (!id.empty() && outcome.inferred && outcome.source == "ai" && !outcome.cpu_fallback) {
        try {
            // Only a fresh Run writes a prediction entry, and only after the
            // request commits and the caller has validated the mask.
            auto payload = std::make_shared<StagedPrediction>();
            payload->grid = probability;
            payload->origin = outcome;
            const uint64_t gen = subject_detail::current_generation();
            subject_detail::stage_write(
                "prediction", id, payload,
                [dir, id, payload, gen]() {
                    if (subject_detail::current_generation() != gen) return;
                    try {
                        if (prediction_cache::store_with_origin(dir, id, payload->grid, payload->origin))
                            std::fprintf(stderr, "clearroll-host info: subject prediction cache stored\n");
                    } catch (const std::exception&) {
                        // Read-only directories and eviction races cannot invalidate a good prediction.
                    }
                });
        } catch (const std::exception&) {
        }
    }
    pw = uint32_t(prep.edge);
    ph = uint32_t(prep.edge);
    subject_detail::maybe_flush_legacy();
    return true;
}

}  // namespace

bool predict_subject_probability_with_outcome(const float* linear_rgb, uint32_t width, uint32_t height,
                                              std::vector<float>& probability, uint32_t& pw, uint32_t& ph,
                                              std::string& error, bool encoded_srgb,
                                              SubjectOutcome& outcome) {
    return predict_subject_probability_impl(linear_rgb, width, height, probability, pw, ph, error,
                                            encoded_srgb, outcome);
}

bool predict_subject_probability(const float* linear_rgb, uint32_t width, uint32_t height,
                                 std::vector<float>& probability, uint32_t& pw, uint32_t& ph,
                                 std::string& error, bool encoded_srgb) {
    SubjectOutcome outcome;
    return predict_subject_probability_impl(linear_rgb, width, height, probability, pw, ph, error,
                                            encoded_srgb, outcome);
}

bool subject_ep_open(SubjectEpSession** session, const std::string& resources_dir,
                     const std::string& runtime_dir, const std::string& ep, bool fallback,
                     std::string& error) {
    if (!session) {
        error = "no session";
        return false;
    }
    *session = nullptr;
    const std::string model_path = resolve_fallback_model(resources_dir);
    if (model_path.empty()) {
        error = "segmentation/isnet-general-use.onnx not found";
        return false;
    }

    auto* box = new SubjectEpSession();
    ai::OrtSessionConfig cfg;
    cfg.model_path = model_path;
    cfg.resources_dir = resources_dir;
    cfg.runtime_dir = runtime_dir;
    cfg.ep_request = ai::OrtSessionWrapper::normalize_ep(ep.empty() ? std::string("auto") : ep);
    cfg.allow_fallback = fallback;
    cfg.log_tag = "clearroll-subject-bench";
    if (!box->wrapper.open(cfg, error)) {
        if (error.empty()) error = box->wrapper.status();
        delete box;
        return false;
    }
    box->status_cache = box->wrapper.status();
    *session = box;
    return true;
}

void subject_ep_close(SubjectEpSession* session) {
    if (!session) return;
    session->wrapper.release();
    delete session;
}

const char* subject_ep_provider(const SubjectEpSession* session) {
    return session ? session->wrapper.provider().c_str() : "";
}

const char* subject_ep_status(const SubjectEpSession* session) {
    return session ? session->status_cache.c_str() : "";
}

const char* subject_ep_runtime(const SubjectEpSession* session) {
    return session ? session->wrapper.dll_path().c_str() : "";
}

bool subject_ep_prepare(const float* rgb, uint32_t width, uint32_t height, bool encoded_srgb,
                        std::vector<float>& prepared, std::string& error) {
    if (!to_square_input(rgb, width, height, encoded_srgb, SegmentPreprocess{}, prepared)) {
        error = "invalid frame for subject segmentation";
        return false;
    }
    return true;
}

bool subject_ep_execute(SubjectEpSession* session, std::vector<float>& prepared,
                        std::vector<float>& probability, std::string& error) {
    if (!session || !session->wrapper.is_open()) {
        error = session ? session->wrapper.status() : "no session";
        return false;
    }
    const SegmentPreprocess prep = resolve_preprocess(nullptr, session->wrapper.model_path());
    const bool ok = execute_segmenter(session->wrapper, prepared, prep, probability, error);
    session->status_cache = session->wrapper.status();
    return ok;
}

}  // namespace spkhost
