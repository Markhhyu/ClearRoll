// Additive host protocol. The execution record belongs to this RPC only.
// A released session and a cache hit tell us nothing about a new ORT Run.
#pragma once

#include "rpc_common.hpp"
#include "subject_outcome.hpp"

namespace spkhost::app {

inline Json subject_contract() {
    Json info = Json::object();
    info.set("version", number(1));
    info.set("device_min", number(-1));
    info.set("device_max", number(15));
    info.set("allow_cpu_fallback", Json(true));
    info.set("pv2_allow_heuristic", Json(true));
    return info;
}

inline Json subject_result(const SubjectOutcome& o) {
    Json info = Json::object();
    info.set("source", str(o.source));
    info.set("inferred", Json(o.inferred));
    info.set("cache", str(o.cache.empty() ? "none" : o.cache));
    info.set("model", str(o.model.empty() ? "unknown" : o.model));
    info.set("provider", o.provider.empty() ? Json() : str(o.provider));
    info.set("requested_ep", str(o.requested_ep));
    info.set("requested_device", o.requested_device < 0 ? Json() : number(o.requested_device));
    info.set("device", o.device < 0 ? Json() : number(o.device));
    info.set("cpu_fallback", Json(o.cpu_fallback));
    info.set("reason", str(o.reason.empty() ? "none" : o.reason));
    return info;
}

// Batch export releases its GPU lane before encoding. Move just the data,
// never the active thread-local scope. A dropped job discards pending writes.
struct ExportSubject {
    SubjectOutcome outcome;
    std::vector<subject_detail::PendingWrite> writes;

    void capture(const SubjectRequest& request) {
        outcome = request.outcome();
        writes = std::move(subject_detail::pending_writes());
    }

    void resume() {
        if (!outcome.source.empty()) subject_detail::record_observation(outcome);
        subject_detail::pending_writes() = std::move(writes);
    }
};

inline bool reusable_subject(const SubjectOutcome* o) {
    return o && o->source == "ai" && !o->cpu_fallback;
}

} // namespace spkhost::app
