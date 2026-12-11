#include "host_context.hpp"

#include "rpc_common.hpp"

namespace spkhost::app {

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

} // namespace spkhost::app
