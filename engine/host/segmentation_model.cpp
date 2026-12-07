// segmentation_model.cpp -- optional ISNet subject segmentation built on AiRuntime.
#include "segmentation_model.hpp"
#include "local_adjust.hpp"
#include "ai/ai_runtime.hpp"
#include "ai/ort_compat.hpp"
#include "ai/ort_session.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace spkhost {
namespace {

constexpr int kModelEdge = 1024;
constexpr const char* kSubjectTask = "subject-segmentation";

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

bool to_square_input(const float* rgb, uint32_t width, uint32_t height, bool encoded, std::vector<float>& input) {
    if (!rgb || width == 0 || height == 0) return false;
    constexpr uint32_t edge = uint32_t(kModelEdge);
    input.resize(size_t(edge) * edge * 3);
    const double sx = double(width) / edge;
    const double sy = double(height) / edge;
    const unsigned threads = local_worker_count(edge, edge);
    auto fill = [&](uint32_t y_begin, uint32_t y_end) {
        for (uint32_t y = y_begin; y < y_end; ++y) {
            double fy = (double(y) + 0.5) * sy - 0.5;
            int y0 = int(std::floor(fy));
            const double wy = fy - double(y0);
            if (y0 < 0) { y0 = 0; }
            const int y1 = std::min<int>(int(height) - 1, y0 + 1);
            for (uint32_t x = 0; x < edge; ++x) {
                double fx = (double(x) + 0.5) * sx - 0.5;
                int x0 = int(std::floor(fx));
                const double wx = fx - double(x0);
                if (x0 < 0) { x0 = 0; }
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
                input[at] = channels[0] - 0.5f;
                input[size_t(edge) * edge + at] = channels[1] - 0.5f;
                input[size_t(edge) * edge * 2 + at] = channels[2] - 0.5f;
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

bool normalize_probability(const std::vector<float>& raw, std::vector<float>& probability, std::string& error) {
    constexpr size_t expected = size_t(kModelEdge) * kModelEdge;
    if (raw.size() < expected) {
        error = "subject model returned an unexpected tensor size";
        return false;
    }
    const size_t pixels = raw.size();
    float low = raw[0], high = raw[0];
    for (size_t i = 1; i < pixels; ++i) {
        low = std::min(low, raw[i]);
        high = std::max(high, raw[i]);
    }
    const float span = high - low;
    probability.resize(pixels);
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

bool execute_isnet(ai::OrtSessionWrapper& session,
                   const std::vector<float>& prepared,
                   std::vector<float>& probability,
                   std::string& error) {
    if (prepared.size() != size_t(kModelEdge) * kModelEdge * 3) {
        error = "subject model input has the wrong size";
        return false;
    }
    const int64_t dims[4] = {1, 3, kModelEdge, kModelEdge};
    std::vector<float> raw_out;
    if (!session.run_single_float(prepared.data(), prepared.size(), dims, 4, raw_out, nullptr, error)) {
        return false;
    }
    return normalize_probability(raw_out, probability, error);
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

bool predict_subject_probability(const float* linear_rgb, uint32_t width, uint32_t height,
                                 std::vector<float>& probability, uint32_t& pw, uint32_t& ph,
                                 std::string& error, bool encoded_srgb) {
    std::vector<float> prepared;
    if (!to_square_input(linear_rgb, width, height, encoded_srgb, prepared)) {
        error = "invalid frame for subject segmentation";
        return false;
    }
    const bool ok = ai::AiRuntime::instance().with_ort_session(
        kSubjectTask,
        resolve_fallback_model,
        [&](ai::OrtSessionWrapper& session, std::string& run_error) {
            return execute_isnet(session, prepared, probability, run_error);
        },
        error);
    update_cached_status(ai::AiRuntime::instance().task_status(kSubjectTask));
    if (!ok) return false;
    pw = kModelEdge;
    ph = kModelEdge;
    return true;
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
    if (!to_square_input(rgb, width, height, encoded_srgb, prepared)) {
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
    const bool ok = execute_isnet(session->wrapper, prepared, probability, error);
    session->status_cache = session->wrapper.status();
    return ok;
}

}  // namespace spkhost
