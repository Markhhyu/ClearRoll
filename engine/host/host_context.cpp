#include "host_context.hpp"

#include "rpc_common.hpp"

#include "ai/ai_runtime.hpp"
#include "residency.hpp"

namespace spkhost::app {

Json parse_json(const char* text) {
    Json out;
    std::string error;
    if (!text || !Json::parse(text, out, error)) throw HostError{"internal", "engine returned unparsable JSON: " + error};
    return out;
}

Json take_json(char* text) {
    Json out;
    std::string error;
    const bool ok = text && Json::parse(text, out, error);
    if (text) spk_string_free(text);
    if (!ok) throw HostError{"internal", "engine returned unparsable JSON: " + error};
    return out;
}

std::string output_space_of(const Json& params) {
    const Json& nested = params.path("io.output_color_space");
    if (nested.is_string()) return nested.as_string();
    const Json& flat = params.at("output_color_space");
    if (flat.is_string()) return flat.as_string();
    return "ProPhoto RGB";
}

[[noreturn]] void HostContext::engine_fail(spk_status status, const std::string& what) const {
    const std::string message = what + ": " + spk_last_error(engine);
    if (status == SPK_ERR_CANCELLED) throw HostError{"cancelled", message};
    if (status == SPK_ERR_UNSUPPORTED) throw HostError{"unsupported", message};
    if (status == SPK_ERR_INVALID_ARG || status == SPK_ERR_USER) throw HostError{"bad_request", message};
    if (status == SPK_ERR_IO) throw HostError{"io_error", message};
    throw HostError{"engine_error", message};
}

void HostContext::need_engine() const {
    if (!engine) throw HostError{"engine_error", "the engine did not start: " + engine_error};
}

ProcessVersion HostContext::request_process_version(const Json& params,
                                       ProcessVersion fallback) const {
    if (!params.has("process_version")) return fallback;
    const auto& value = params.at("process_version");
    if (value.is_number()) {
        if (value.as_double() == int(ProcessVersion::Encoded)) return ProcessVersion::Encoded;
        if (linear_view_available && value.as_double() == int(ProcessVersion::Linear)) return ProcessVersion::Linear;
    }
    throw HostError{"bad_request", linear_view_available
        ? "unsupported process_version; this host supports versions 1 and 2"
        : "unsupported process_version; this host supports version 1"};
}

// P0-3: bound the resident editor caches. The policy lives in residency.hpp so
// it can be tested without a GPU; this is the part that needs the engine.
// `reserve` slots are left free for editors that are about to be opened: the
// policy runs before the new session exists, so asking it to keep the limit
// resident as-is would leave one extra cache behind on every open.
void HostContext::suspend_excess_editors(std::size_t reserve) {
    std::vector<std::shared_ptr<Session>> editors;
    {
        std::lock_guard<std::mutex> lock(sessions_mutex);
        editors.reserve(sessions.size());
        for (const auto& entry : sessions) editors.push_back(entry.second);
    }
    std::vector<spkhost::EditorResidency> residency;
    residency.reserve(editors.size());
    for (const auto& editor : editors)
        residency.push_back({editor->last_used, spk::view::suspended(editor->handle)});
    const std::size_t limit = spkhost::resident_editor_limit();
    const std::size_t keep = limit > reserve ? limit - reserve : 0;
    const std::vector<std::size_t> victims = spkhost::editors_to_suspend(residency, keep);
    if (victims.empty()) return;
    for (const std::size_t index : victims) {
        std::string why;
        if (!spk::view::suspend(editors[index]->handle, why))
            throw HostError{"io_error", "cannot suspend editor cache: " + why};
    }
    spk::view::trim_idle_memory(engine);
    spkhost::ai::AiRuntime::instance().unload_all();
}

std::shared_ptr<Session> HostContext::find_session(const Json& params, bool restore_pixels) {
    const std::string id = params.at("session").as_string();
    std::shared_ptr<Session> session;
    {
        std::lock_guard<std::mutex> lock(sessions_mutex);
        auto it = sessions.find(id);
        if (it == sessions.end()) throw HostError{"not_found", "no session '" + id + "'"};
        session = it->second;
    }
    // P0-3: every request that reaches an editor makes it the most recent
    // candidate to stay resident.
    session->last_used = ++use_clock;
    // Only the worker changes residency. Keep the registry available to the
    // cancellation reader while restoring a potentially large cached frame.
    std::string error;
    if (restore_pixels && !spk::view::resume(session->handle, error))
        throw HostError{"io_error", "cannot restore editor cache: " + error};
    return session;
}

Running::Running(HostContext& host, const std::string& session, const std::string& progress) : host_(host) {
    std::lock_guard<std::mutex> lock(host_.cancel_mutex);
    if (!progress.empty() && (host_.cancelled.erase({session, progress}) || host_.cancelled.erase({"", progress})))
        throw HostError{"cancelled", "cancelled before it started"};
    host_.running_session = session;
    host_.running_requested_session = session;
    host_.running_progress = progress;
    host_.running_active = true;
    host_.running_cancelled = false;
}

Running::~Running() {
    std::lock_guard<std::mutex> lock(host_.cancel_mutex);
    host_.running_session.clear();
    host_.running_requested_session.clear();
    host_.running_progress.clear();
    host_.running_active = false;
    host_.running_cancelled = false;
}

void Running::bind(const std::string& session) {
    std::lock_guard<std::mutex> lock(host_.cancel_mutex);
    host_.running_session = session;
}

void HostContext::check_cancelled() {
    std::lock_guard<std::mutex> lock(cancel_mutex);
    if (running_cancelled) throw HostError{"cancelled", "operation cancelled"};
}

const OutputTransform& HostContext::transform(const std::string& src, const std::string& dst) {
    const std::string key = src + "->" + dst;
    {
        std::lock_guard<std::mutex> lock(transforms_mutex);
        auto it = transforms.find(key);
        if (it != transforms.end()) return it->second;
    }
    OutputTransform t;
    std::string error;
    if (!t.fetch(engine, src, dst, error)) throw HostError{"engine_error", "output transform " + key + ": " + error};
    std::lock_guard<std::mutex> lock(transforms_mutex);
    return transforms.emplace(key, std::move(t)).first->second;
}

void HostContext::apply_profile_roots(const Json& params) {
    if (!engine) return;
    std::vector<std::string> owned;
    for (const auto& item : params.at("profile_roots").items()) {
        if (item.is_string()) owned.push_back(item.as_string());
    }
    std::vector<const char*> raw;
    raw.reserve(owned.size());
    for (const auto& s : owned) raw.push_back(s.c_str());
    spk_engine_set_profile_roots(engine, raw.data(), raw.size());
}

void HostContext::check_progress_cancelled(const std::string& progress) {
    if (progress.empty()) return;
    std::lock_guard<std::mutex> lock(cancel_mutex);
    if (cancelled.contains({"", progress})) throw HostError{"cancelled", "operation cancelled"};
}

} // namespace spkhost::app
