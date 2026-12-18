// probe_observer.hpp -- observation hooks shared by the generated product copies
// and the standalone ISNet probe. No product file is modified; build.mjs writes
// generated copies under the caller-supplied fresh out-of-repo build directory.
#pragma once

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <string>
#include <utility>
#include <vector>

namespace probe_obs {

struct SetterRecord {
    bool called = false;
    bool ok = false;
    int value = 0;
    std::string error;
};

struct RawCapture {
    bool valid = false;
    long long count = 0;
    std::vector<long long> dims;
    float min = 0.0f;
    float max = 0.0f;
};

struct State {
    SetterRecord intra;
    SetterRecord inter;
    SetterRecord graph;
    bool openRecorded = false;
    long long openSuccesses = 0;
    std::string provider;
    int threads = 0;
    long long runSuccesses = 0;
    bool fallbackUsed = false;
    std::string fallbackProvider;
    RawCapture raw;
    bool captureRaw = false;
    bool maskCaptured = false;
    uint32_t maskW = 0;
    uint32_t maskH = 0;
    std::vector<uint8_t> mask;
    bool captureMask = false;
    std::string injectSetter;
    std::string injectError;
    bool injectActive = false;
};

inline State& state() {
    static State s;
    return s;
}

inline void begin_session() {
    State& s = state();
    s.intra = SetterRecord{};
    s.inter = SetterRecord{};
    s.graph = SetterRecord{};
    s.openRecorded = false;
    s.openSuccesses = 0;
    s.provider.clear();
    s.threads = 0;
    s.runSuccesses = 0;
    s.fallbackUsed = false;
    s.fallbackProvider.clear();
    s.raw = RawCapture{};
    s.captureRaw = false;
    s.maskCaptured = false;
    s.maskW = 0;
    s.maskH = 0;
    s.mask.clear();
    s.captureMask = false;
    s.injectSetter.clear();
    s.injectError.clear();
    s.injectActive = false;
}

inline void set_injected_failure(const char* setter, const std::string& error) {
    State& s = state();
    s.injectSetter = setter ? setter : "";
    s.injectError = error;
    s.injectActive = true;
}

// Returns true only for the check-mode fault-injection self-test. Normal runs
// never arm this hook.
inline bool take_injected_failure(const char* name, std::string& message) {
    State& s = state();
    if (s.injectActive && s.injectSetter == name) {
        message = s.injectError;
        s.injectActive = false;
        return true;
    }
    return false;
}

inline void record_setter(const char* name, int value, bool ok, const std::string& error) {
    State& s = state();
    SetterRecord* rec = nullptr;
    if (name && std::strcmp(name, "intraOp") == 0) rec = &s.intra;
    else if (name && std::strcmp(name, "interOp") == 0) rec = &s.inter;
    else if (name && std::strcmp(name, "graphOpt") == 0) rec = &s.graph;
    if (!rec) return;
    rec->called = true;
    rec->ok = ok;
    rec->value = value;
    rec->error = error;
}

inline void record_open(const std::string& provider, int threads) {
    State& s = state();
    s.openRecorded = true;
    ++s.openSuccesses;
    s.provider = provider;
    s.threads = threads;
}

inline void record_run_success() {
    State& s = state();
    ++s.runSuccesses;
}

inline void record_fallback_attempt(const std::string& provider) {
    State& s = state();
    s.fallbackUsed = true;
    s.fallbackProvider = provider;
}

inline void begin_call_capture(bool captureRaw) {
    State& s = state();
    s.captureRaw = captureRaw;
    s.raw = RawCapture{};
}

inline void observe_run_output(const float* values, size_t count, const std::vector<int64_t>& dims) {
    State& s = state();
    if (!s.captureRaw || !values || count == 0) return;
    float mn = values[0];
    float mx = values[0];
    for (size_t i = 1; i < count; ++i) {
        const float v = values[i];
        if (v < mn) mn = v;
        if (v > mx) mx = v;
    }
    s.raw.valid = true;
    s.raw.count = static_cast<long long>(count);
    s.raw.dims.assign(dims.begin(), dims.end());
    s.raw.min = mn;
    s.raw.max = mx;
}

inline void begin_mask_capture() {
    State& s = state();
    s.maskCaptured = false;
    s.maskW = 0;
    s.maskH = 0;
    s.mask.clear();
    s.captureMask = true;
}

inline void capture_threshold_mask(const std::vector<uint8_t>& mask, uint32_t w, uint32_t h) {
    State& s = state();
    if (!s.captureMask) return;
    s.mask = mask;
    s.maskW = w;
    s.maskH = h;
    s.maskCaptured = true;
}

inline bool take_captured_mask(std::vector<uint8_t>& out, uint32_t& w, uint32_t& h) {
    State& s = state();
    s.captureMask = false;
    if (!s.maskCaptured) return false;
    out = std::move(s.mask);
    w = s.maskW;
    h = s.maskH;
    s.maskCaptured = false;
    s.mask.clear();
    return true;
}

}  // namespace probe_obs
