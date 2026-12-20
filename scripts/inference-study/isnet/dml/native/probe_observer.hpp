// probe_observer.hpp -- observation hooks shared by the generated product copies
// and the standalone ISNet DirectML probe. Product sources are never modified;
// build.mjs writes generated copies under a caller-supplied fresh out-of-repo
// build directory. Hooks only observe (plus the strict-mode session config entry
// and profile prefix arming used by dedicated probe modes).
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

struct OptionRecord {
    bool called = false;
    bool ok = false;
    std::string error;
};

struct ProviderAttempt {
    std::string name;
    bool ok = false;
    std::string detail;
};

struct SessionCreateRecord {
    std::string provider;
    bool ok = false;
    std::string error;
};

struct RunRecord {
    std::string providerBefore;
    bool reusedOutput = false;
    bool success = false;
};

struct State {
    SetterRecord intra;
    SetterRecord inter;
    SetterRecord graph;

    bool openRecorded = false;
    long long openSuccesses = 0;
    std::string provider;
    std::string wantEp;
    int threads = 0;
    int deviceId = 0;
    bool allowFallback = true;

    OptionRecord disableMemPattern;
    OptionRecord executionSequential;
    OptionRecord appendDml;
    std::vector<ProviderAttempt> providerAttempts;
    std::vector<SessionCreateRecord> sessionCreates;

    long long runAttempts = 0;
    long long runSuccesses = 0;
    std::vector<RunRecord> runs;

    long long fallbackAttempts = 0;
    bool fallbackUsed = false;
    std::string fallbackProvider;

    bool strictNodeNoCpu = false;
    bool strictConfigAttempted = false;
    bool strictConfigSetOk = false;
    std::string strictConfigSetError;
    bool strictConfigReadbackAttempted = false;
    bool strictConfigReadbackOk = false;
    std::string strictConfigReadback;

    long long ellipseFallbacks = 0;

    bool captureMask = false;
    bool maskCaptured = false;
    uint32_t maskW = 0;
    uint32_t maskH = 0;
    std::vector<uint8_t> mask;

    // Profiling is armed only by probe MODE=profile. Raw profile data is
    // written by ORT into the caller-supplied synthetic output directory.
    bool profileArmed = false;
    std::wstring profilePrefixWide;
    bool profileEnableAttempted = false;
    bool profileEnableOk = false;
    std::string profileEnableError;
    bool profileEndAttempted = false;
    bool profileEndOk = false;
    std::string profileEndError;
    std::string profilePathInternal;  // never serialized to report or console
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
    s.wantEp.clear();
    s.threads = 0;
    s.deviceId = 0;
    s.allowFallback = true;
    s.disableMemPattern = OptionRecord{};
    s.executionSequential = OptionRecord{};
    s.appendDml = OptionRecord{};
    s.providerAttempts.clear();
    s.sessionCreates.clear();
    s.runAttempts = 0;
    s.runSuccesses = 0;
    s.runs.clear();
    s.fallbackAttempts = 0;
    s.fallbackUsed = false;
    s.fallbackProvider.clear();
    s.strictNodeNoCpu = false;
    s.strictConfigAttempted = false;
    s.strictConfigSetOk = false;
    s.strictConfigSetError.clear();
    s.strictConfigReadbackAttempted = false;
    s.strictConfigReadbackOk = false;
    s.strictConfigReadback.clear();
    s.ellipseFallbacks = 0;
    s.captureMask = false;
    s.maskCaptured = false;
    s.maskW = 0;
    s.maskH = 0;
    s.mask.clear();
    s.profileArmed = false;
    s.profilePrefixWide.clear();
    s.profileEnableAttempted = false;
    s.profileEnableOk = false;
    s.profileEnableError.clear();
    s.profileEndAttempted = false;
    s.profileEndOk = false;
    s.profileEndError.clear();
    s.profilePathInternal.clear();
}

inline std::string null_safe(const char* text) {
    return text ? std::string(text) : std::string();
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

inline void record_open(const std::string& provider, int threads, const std::string& want,
                        int device_id, bool allow_fallback) {
    State& s = state();
    s.openRecorded = true;
    ++s.openSuccesses;
    s.provider = provider;
    s.threads = threads;
    s.wantEp = want;
    s.deviceId = device_id;
    s.allowFallback = allow_fallback;
}

inline void record_dml_option(const char* name, bool ok, const char* message) {
    State& s = state();
    OptionRecord* rec = nullptr;
    if (name && std::strcmp(name, "disable_mem_pattern") == 0) rec = &s.disableMemPattern;
    else if (name && std::strcmp(name, "execution_sequential") == 0) rec = &s.executionSequential;
    if (!rec) return;
    rec->called = true;
    rec->ok = ok;
    rec->error = ok ? std::string() : null_safe(message);
}

inline void record_dml_append(bool ok, const char* message) {
    State& s = state();
    s.appendDml.called = true;
    s.appendDml.ok = ok;
    s.appendDml.error = ok ? std::string() : null_safe(message);
}

inline void record_provider_attempt(const std::string& name, const std::string& detail, bool ok) {
    State& s = state();
    ProviderAttempt a;
    a.name = name;
    a.ok = ok;
    a.detail = detail;
    s.providerAttempts.push_back(std::move(a));
}

inline void record_session_create(const std::string& provider, bool ok, const char* error) {
    State& s = state();
    SessionCreateRecord r;
    r.provider = provider;
    r.ok = ok;
    r.error = ok ? std::string() : null_safe(error);
    s.sessionCreates.push_back(std::move(r));
}

inline void record_run(const std::string& provider_before, bool reused_output, bool success) {
    State& s = state();
    ++s.runAttempts;
    if (success) ++s.runSuccesses;
    RunRecord r;
    r.providerBefore = provider_before;
    r.reusedOutput = reused_output;
    r.success = success;
    s.runs.push_back(std::move(r));
}

inline void record_fallback_attempt(const std::string& provider) {
    State& s = state();
    ++s.fallbackAttempts;
    s.fallbackUsed = true;
    s.fallbackProvider = provider;
}

inline bool strict_node_no_cpu_armed() {
    return state().strictNodeNoCpu;
}

inline void arm_strict_node_no_cpu() {
    state().strictNodeNoCpu = true;
}

inline void record_strict_config_attempt() {
    state().strictConfigAttempted = true;
}

inline void record_strict_config_set(bool ok, const char* error) {
    State& s = state();
    s.strictConfigSetOk = ok;
    s.strictConfigSetError = ok ? std::string() : null_safe(error);
}

inline void record_strict_config_readback(bool ok, const char* value) {
    State& s = state();
    s.strictConfigReadbackAttempted = true;
    s.strictConfigReadbackOk = ok;
    s.strictConfigReadback = ok ? null_safe(value) : std::string();
}

inline void arm_profiling(const std::wstring& prefix) {
    State& s = state();
    s.profileArmed = true;
    s.profilePrefixWide = prefix;
}

inline bool profiling_armed() {
    return state().profileArmed;
}

inline const std::wstring& profile_prefix_wide() {
    return state().profilePrefixWide;
}

inline void record_profile_enable(bool ok, const char* error) {
    State& s = state();
    s.profileEnableAttempted = true;
    s.profileEnableOk = ok;
    s.profileEnableError = ok ? std::string() : null_safe(error);
}

inline void record_profile_begin_end() {
    state().profileEndAttempted = true;
}

inline void record_profile_file(const char* path) {
    State& s = state();
    s.profileEndOk = path && *path;
    s.profilePathInternal = null_safe(path);
    if (!s.profileEndOk) s.profileEndError = "empty profile filename";
}

inline void record_profile_end_error(const char* error) {
    State& s = state();
    s.profileEndAttempted = true;
    s.profileEndOk = false;
    s.profileEndError = null_safe(error);
}

inline void record_ellipse_fallback() {
    ++state().ellipseFallbacks;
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
