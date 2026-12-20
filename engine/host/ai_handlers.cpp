#include "rpc_handlers.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cctype>
#include <vector>

#include "ai/ai_runtime.hpp"
#include "host_context.hpp"
#include "rpc_common.hpp"
#include "segmentation_model.hpp"
#include "subject_mask.hpp"

namespace spkhost::app {
namespace {

void clear_session_subject_masks(HostContext& host) {
    spkhost::clear_subject_mask_cache();
    std::lock_guard<std::mutex> lock(host.sessions_mutex);
    for (auto& [_, sess] : host.sessions) {
        // The key includes the path, but a new pack may reuse the same path.
        for (auto& key : sess->print_exposure_map_key) key.clear();
    }
}

int integer_option(const Json& params, const char* key, int low, int high, int absent) {
    if (!params.has(key)) return absent;
    const Json& field = params.at(key);
    const double v = field.as_double();
    if (!field.is_number() || !std::isfinite(v) || v < low || v > high || v != std::trunc(v))
        throw HostError{"bad_request", std::string("invalid ") + key};
    return static_cast<int>(v);
}

} // namespace

Json m_set_segmentation_model(HostContext& host, const Request& q) {
    if (q.params.has("path") && !q.params.at("path").is_string())
        throw HostError{"bad_request", "invalid segmentation model path"};
    const std::string model_path = optional_string(q.params, "path", "");
    spkhost::configure_subject_segmenter_model(model_path);
    clear_session_subject_masks(host);
    return Json::object();
}

Json m_configure_ai_models(HostContext& host, const Request& q) {
    std::vector<spkhost::ai::AiModelSpec> specs;
    const Json& models = q.params.at("models");
    if (models.is_object()) {
        for (const auto& [task, val] : models.fields()) {
            spkhost::ai::AiModelSpec spec;
            spec.task = task;
            if (val.is_string()) {
                spec.model_path = val.as_string();
            } else if (val.is_object()) {
                spec.model_path = optional_string(val, "path", "");
                spec.backend = optional_string(val, "backend", "onnx");
                spec.precision = optional_string(val, "precision", "");
                spec.pack_id = optional_string(val, "pack_id", "");
                spec.runtime_dir = optional_string(val, "runtime_dir", "");
                spec.cli_path = optional_string(val, "cli_path", "");
                if (val.has("input_size") && val.at("input_size").is_number()) {
                    spec.input_size = std::clamp(val.at("input_size").as_int(1024), 64, 4096);
                } else if (val.has("inputSize") && val.at("inputSize").is_number()) {
                    spec.input_size = std::clamp(val.at("inputSize").as_int(1024), 64, 4096);
                }
                const auto read_triple = [&](const char* key, std::array<float, 3>& dst, bool positive) -> bool {
                    if (!val.has(key) || !val.at(key).is_array() || val.at(key).items().size() != 3) return false;
                    std::array<float, 3> tmp{};
                    for (size_t i = 0; i < 3; ++i) {
                        if (!val.at(key).items()[i].is_number()) return false;
                        const double v = val.at(key).items()[i].as_double(0.0);
                        if (!std::isfinite(v) || (positive && !(v > 1e-6))) return false;
                        tmp[i] = float(v);
                    }
                    dst = tmp;
                    return true;
                };
                std::array<float, 3> mean_v{}, std_v{};
                const bool got_mean = read_triple("mean", mean_v, false);
                const bool got_std = read_triple("std", std_v, true);
                if (got_mean || got_std) {
                    spec.has_norm = true;
                    if (got_mean) spec.mean = mean_v;
                    if (got_std) spec.std = std_v;
                }
                const std::string act = optional_string(val, "activation", "");
                if (act == "minmax" || act == "sigmoid") spec.activation = act;
            }
            if (task == "subject-segmentation" && spec.model_path.empty())
                throw HostError{"bad_request", "subject-segmentation requires a model path"};
            if (!spec.model_path.empty()) specs.push_back(std::move(spec));
        }
    } else if (!models.is_null()) {
        throw HostError{"bad_request", "models must be an object"};
    }
    const std::string runtime_dir = optional_string(q.params, "runtime_dir", "");
    const std::string worker_path = optional_string(q.params, "worker_path", "");
    spkhost::ai::AiRuntime::instance().apply_models_config(specs, runtime_dir, worker_path);
    clear_session_subject_masks(host);
    const Json caps = spkhost::ai::AiRuntime::instance().capabilities_json();
    log_line(1, "configure_ai_models: configured=" + std::to_string(specs.size()) +
                    " smart_worker=" + std::string(caps.at("smart_worker_configured").as_bool(false) ? "ready" : "none"));
    Json result = Json::object();
    result.set("ai_runtime", caps);
    return result;
}

Json m_configure_ai_runtime(HostContext& host, const Request& q) {
    // Validate the entire patch before touching any session. -1 explicitly
    // resets the device, while an omitted field preserves the previous one.
    spkhost::ai::AiRuntimeConfig cfg;
    if (q.params.has("ep_preference")) {
        cfg.ep_preference = require_string(q.params, "ep_preference");
        for (char& c : cfg.ep_preference) c = char(std::tolower(static_cast<unsigned char>(c)));
        if (cfg.ep_preference != "auto" &&
            ai::OrtSessionWrapper::normalize_ep(cfg.ep_preference) == "auto")
            throw HostError{"bad_request", "invalid ep_preference"};
    }
    cfg.idle_timeout_secs = integer_option(q.params, "idle_timeout_secs", 0, 86400, -1);
    cfg.device_id = integer_option(q.params, "device_id", -1, 15, -2);
    cfg.intra_threads = integer_option(q.params, "intra_threads", -1, 256, -2);
    for (const auto* key : {"smart_worker_path", "smart_cli_path", "smart_model_path"}) {
        if (q.params.has(key) && !q.params.at(key).is_string())
            throw HostError{"bad_request", std::string("invalid ") + key};
    }
    cfg.smart_worker_path = optional_string(q.params, "smart_worker_path", "");
    if (q.params.has("smart_cli_path") && q.params.at("smart_cli_path").is_string()) {
        cfg.update_smart_cli = true;
        cfg.smart_cli_path = q.params.at("smart_cli_path").as_string();
    }
    if (q.params.has("smart_model_path") && q.params.at("smart_model_path").is_string()) {
        cfg.update_smart_model = true;
        cfg.smart_model_path = q.params.at("smart_model_path").as_string();
    }
    auto& runtime = ai::AiRuntime::instance();
    const auto previous_ep = runtime.effective_ep_preference();
    const int previous_device = runtime.effective_device_id();
    const int previous_threads = runtime.effective_intra_threads();
    runtime.configure_runtime(cfg);
    if (runtime.effective_ep_preference() != previous_ep ||
        runtime.effective_device_id() != previous_device ||
        runtime.effective_intra_threads() != previous_threads)
        clear_session_subject_masks(host);
    Json result = Json::object();
    result.set("ai", spkhost::ai::AiRuntime::instance().status_json());
    result.set("ai_runtime", spkhost::ai::AiRuntime::instance().capabilities_json());
    return result;
}

Json m_ai_runtime_status(const Request&) {
    return spkhost::ai::AiRuntime::instance().status_json();
}

Json m_ai_unload(const Request& q) {
    const std::string task = optional_string(q.params, "task", "");
    size_t count = 0;
    if (task.empty()) count = spkhost::ai::AiRuntime::instance().unload_all();
    else if (spkhost::ai::AiRuntime::instance().unload_task(task)) count = 1;
    Json result = Json::object();
    result.set("unloaded", Json(double(count)));
    result.set("ai", spkhost::ai::AiRuntime::instance().status_json());
    return result;
}

} // namespace spkhost::app
