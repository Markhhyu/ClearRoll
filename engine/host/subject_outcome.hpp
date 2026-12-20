// subject_outcome.hpp -- per-request provenance for subject segmentation.
//
// The host records what actually produced a subject matte (neural inference,
// a memory/disk cache hit, a colour matte, or the centre-ellipse fallback) so
// an RPC response can distinguish a real Run from a fallback or a cache hit.
//
// A SubjectRequest is a thread-local RAII transaction: observations made while
// it is alive accumulate in its own outcome, cache writes are staged until
// commit(), and an uncommitted destructor discards both.  Code called without
// an active SubjectRequest keeps its legacy behaviour (writes flush at the end
// of the top-level call).
#pragma once

#include <algorithm>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <memory>
#include <string>
#include <utility>
#include <vector>

namespace spkhost {

struct SubjectOutcome {
    std::string source, cache, model, provider, requested_ep, reason;
    int requested_device = -1, device = -1;
    bool inferred = false, cpu_fallback = false;
};

class SubjectRequest;

namespace subject_detail {

struct PendingWrite {
    std::string kind;
    std::string key;
    uint64_t generation = 0;
    uint64_t seq = 0;
    std::shared_ptr<void> payload;
    std::function<void()> apply;
};

struct ThreadTrace {
    SubjectRequest* active = nullptr;
    uint64_t next_seq = 1;
    int legacy_batch = 0;
    std::vector<PendingWrite> legacy_staged;
};

inline ThreadTrace& trace() {
    thread_local ThreadTrace state;
    return state;
}

inline std::atomic<uint64_t>& generation_counter() {
    static std::atomic<uint64_t> counter{1};
    return counter;
}

// Incremented whenever a model/session configuration or mask-cache reset
// invalidates cached masks, sessions and staged cache writes.
inline uint64_t current_generation() {
    return generation_counter().load(std::memory_order_acquire);
}

inline uint64_t bump_generation() {
    return generation_counter().fetch_add(1, std::memory_order_acq_rel) + 1;
}

// Safe enum for logs/outcomes: never echo a caller-supplied filesystem path.
inline std::string model_kind_from_path(const std::string& path) {
    if (path.empty()) return "unknown";
    const size_t slash = path.find_last_of("/\\");
    std::string name = slash == std::string::npos ? path : path.substr(slash + 1);
    if (name.empty()) return "unknown";
    for (char& c : name) {
        if (c >= 'A' && c <= 'Z') c = char(c - 'A' + 'a');
    }
    if (name.find("isnet") != std::string::npos) return "isnet";
    if (name.find("birefnet") != std::string::npos) return "birefnet";
    return "custom";
}

struct Access;

}  // namespace subject_detail

class SubjectRequest {
public:
    SubjectRequest();
    ~SubjectRequest();
    SubjectRequest(const SubjectRequest&) = delete;
    SubjectRequest& operator=(const SubjectRequest&) = delete;
    SubjectRequest(SubjectRequest&&) = delete;
    SubjectRequest& operator=(SubjectRequest&&) = delete;

    const SubjectOutcome& outcome() const { return outcome_; }

    // Success only: publishes staged cache writes. Calling twice is a no-op;
    // an uncommitted destructor drops everything instead.
    void commit();

    // Observed outcome of the active request on this thread, or nullptr when
    // no SubjectRequest is active.
    static const SubjectOutcome* current();

private:
    friend struct subject_detail::Access;
    SubjectOutcome outcome_;
    bool has_outcome_ = false;
    bool committed_ = false;
    SubjectRequest* previous_ = nullptr;
    std::vector<subject_detail::PendingWrite> staged_;
};

namespace subject_detail {

struct Access {
    static SubjectOutcome& outcome(SubjectRequest& r) { return r.outcome_; }
    static bool& has_outcome(SubjectRequest& r) { return r.has_outcome_; }
    static std::vector<PendingWrite>& staged(SubjectRequest& r) { return r.staged_; }
    static void merge(SubjectRequest& r, const SubjectOutcome& obs);
};

}  // namespace subject_detail

inline SubjectRequest::SubjectRequest() {
    subject_detail::ThreadTrace& st = subject_detail::trace();
    previous_ = st.active;
    st.active = this;
}

inline SubjectRequest::~SubjectRequest() {
    subject_detail::ThreadTrace& st = subject_detail::trace();
    staged_.clear();  // discard staged writes without publishing them
    if (st.active == this) st.active = previous_;
}

inline void SubjectRequest::commit() {
    if (committed_) return;
    committed_ = true;
    const bool allow_caches = has_outcome_ && outcome_.source == "ai" && !outcome_.cpu_fallback;
    const bool allow_prediction = allow_caches && outcome_.inferred;
    const uint64_t gen = subject_detail::current_generation();
    std::vector<subject_detail::PendingWrite> pending = std::move(staged_);
    staged_.clear();
    for (subject_detail::PendingWrite& item : pending) {
        if (item.generation != gen || !item.apply) continue;
        bool allowed = false;
        if (item.kind == "mask") allowed = allow_caches;
        else if (item.kind == "prediction") allowed = allow_prediction;
        if (!allowed) continue;
        try {
            item.apply();
        } catch (...) {
            // Cache/status bookkeeping must never turn a successful request into a failure.
        }
    }
}

inline const SubjectOutcome* SubjectRequest::current() {
    subject_detail::ThreadTrace& st = subject_detail::trace();
    if (!st.active) return nullptr;
    return &subject_detail::Access::outcome(*st.active);
}

namespace subject_detail {

inline void Access::merge(SubjectRequest& r, const SubjectOutcome& obs) {
    if (!r.has_outcome_) {
        r.outcome_ = obs;
        r.has_outcome_ = true;
        return;
    }
    SubjectOutcome& cur = r.outcome_;
    if (obs.inferred) {
        // A fresh successful Run in this request is the strongest evidence.
        cur = obs;
        return;
    }
    if (cur.inferred) {
        // Never let a later cache hit (or non-fresh fallback) overwrite a Run
        // that already happened in this request.
        if (obs.cache != "none") return;
        if (obs.source == "ellipse" && obs.reason == "degenerate_mask" && cur.source == "ai") {
            // Post-neural centre ellipse must stay disclosed even when the
            // caller only records the mask_from_probability cleanup step.
            cur.source = "ellipse";
            cur.reason = "degenerate_mask";
            return;
        }
        if (cur.source == "ai") return;
        cur = obs;
        return;
    }
    if (obs.cache != "none") {
        // Cache hits: keep the first successful cached provenance, but a hit
        // replaces an earlier fallback/failure observation.
        if (obs.source == "ellipse" && obs.reason == "degenerate_mask") {
            // A cached probability that degenerates in mask_from_probability
            // must keep the cache-hit flag and identity but report the final
            // ellipse fallback honestly.
            cur = obs;
            return;
        }
        if (cur.cache != "none") return;
        cur = obs;
        return;
    }
    if (obs.source == "ellipse" && obs.reason == "degenerate_mask" &&
        cur.source == "ai" && cur.cache != "none") {
        cur.source = "ellipse";
        cur.reason = "degenerate_mask";
        return;
    }
    if (cur.source == "ai" && cur.cache != "none") return;
    cur = obs;
}

inline void record_observation(const SubjectOutcome& obs) {
    ThreadTrace& st = trace();
    if (st.active) Access::merge(*st.active, obs);
}

inline std::vector<PendingWrite>& pending_writes() {
    ThreadTrace& st = trace();
    if (st.active) return Access::staged(*st.active);
    return st.legacy_staged;
}

inline void stage_write(const std::string& kind, const std::string& key,
                        std::shared_ptr<void> payload, std::function<void()> apply) {
    if (kind.empty() || !apply) return;
    PendingWrite item;
    item.kind = kind;
    item.key = key;
    item.generation = current_generation();
    item.seq = trace().next_seq++;
    item.payload = std::move(payload);
    item.apply = std::move(apply);
    std::vector<PendingWrite>& list = pending_writes();
    if (!key.empty()) {
        for (PendingWrite& existing : list) {
            if (existing.kind == kind && existing.key == key) {
                existing = std::move(item);
                return;
            }
        }
    }
    list.push_back(std::move(item));
}

inline uint64_t staged_mark() { return trace().next_seq; }

inline std::shared_ptr<void> find_staged(const std::string& kind, const std::string& key,
                                         uint64_t generation) {
    if (generation != current_generation()) return {};
    std::vector<PendingWrite>& list = pending_writes();
    for (const PendingWrite& item : list) {
        if (item.kind == kind && item.key == key && item.generation == generation)
            return item.payload;
    }
    return {};
}

inline void discard_staged_since(uint64_t mark, const std::string& kind) {
    std::vector<PendingWrite>& list = pending_writes();
    list.erase(std::remove_if(list.begin(), list.end(), [&](const PendingWrite& item) {
        return item.seq >= mark && item.kind == kind;
    }), list.end());
}

inline void flush_legacy_pending() {
    ThreadTrace& st = trace();
    std::vector<PendingWrite> pending = std::move(st.legacy_staged);
    st.legacy_staged.clear();
    const uint64_t gen = current_generation();
    for (PendingWrite& item : pending) {
        if (item.generation != gen || !item.apply) continue;
        try {
            item.apply();
        } catch (...) {
        }
    }
}

inline void discard_legacy_pending() { trace().legacy_staged.clear(); }

// Legacy callers (no active SubjectRequest) flush or drop at the end of their
// top-level call.  Inside a SubjectRequest these are no-ops and commit() owns
// publication.
inline void finish_legacy(bool commit) {
    if (trace().active) return;
    if (commit) flush_legacy_pending();
    else discard_legacy_pending();
}

inline void maybe_flush_legacy() {
    ThreadTrace& st = trace();
    if (!st.active && st.legacy_batch <= 0) flush_legacy_pending();
}

struct LegacyBatch {
    bool armed = false;
    LegacyBatch() {
        ThreadTrace& st = trace();
        if (!st.active) {
            ++st.legacy_batch;
            armed = true;
        }
    }
    ~LegacyBatch() {
        if (armed) --trace().legacy_batch;
    }
    LegacyBatch(const LegacyBatch&) = delete;
    LegacyBatch& operator=(const LegacyBatch&) = delete;
};

}  // namespace subject_detail

}  // namespace spkhost
