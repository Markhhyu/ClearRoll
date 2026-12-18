// CR-65F-ISNET-80D7 native probe (see README.md).
// Modes: measure | reference | check. Output/report schema follows the frozen
// a8952c5 oracle fixtures (camelCase); the coordinator wraps arm/exit-code/
// wall/hash fields around report.json.
#include "probe_observer.hpp"
#include "ai/ai_runtime.hpp"
#include "ai/ort_compat.hpp"
#include "ai/ort_session.hpp"
#include "onnxruntime_c_api.h"
#include "segmentation_model.hpp"
#include "subject_mask.hpp"

#include <windows.h>
#include <psapi.h>
#include <shellapi.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <limits>
#include <memory>
#include <set>
#include <sstream>
#include <string>
#include <thread>
#include <utility>
#include <vector>

namespace fs = std::filesystem;
using Clock = std::chrono::steady_clock;
using spkhost::SubjectMask;

namespace spkhost {
bool probe_normalize_probability(const std::vector<float>& raw, int edge, bool use_sigmoid,
                                 std::vector<float>& probability, std::string& error);
}

namespace {

constexpr int kEdge = 1024;
constexpr int kWork = 384;
constexpr long long kInputFloats = 3LL * kEdge * kEdge;
constexpr long long kInputBytes = kInputFloats * 4;
constexpr double kEllipseMatchEps = 1e-4;
constexpr double kMinRawSpan = 1e-6;
constexpr double kMinDistinctProb = 0.05;
constexpr double kMinDistinctSdf = 0.01;
constexpr long long kPeakWorkingSetBudget = 6LL * 1024 * 1024 * 1024;

struct ModelInfo {
    std::string name;
    long long bytes = 0;
    bool isLfsPointer = false;
};

struct EnvEntry {
    std::string key;
    std::string value;  // empty => null
    bool set = false;
    bool pathValued = false;
};

struct Options {
    fs::path ortDir;
    fs::path modelPath;
    fs::path inputDir;
    fs::path outputDir;
    std::string order;
    std::string mode;
};

struct CallResult {
    int position = 0;
    int imageId = 0;
    bool runSucceeded = false;
    std::vector<int64_t> rawShape;
    float rawMin = 0.0f;
    float rawMax = 0.0f;
    double preprocessMs = 0.0;
    double runMs = 0.0;
    double normalizeMs = 0.0;
    double maskMs = 0.0;
    double postprocessMs = 0.0;
    double fullCallMs = 0.0;
    double elapsedMs = 0.0;
    double cpuMs = 0.0;
    unsigned long long workingSetBytes = 0;
    bool ellipseSubstituted = false;
    double ellipseMaxAbs = 0.0;
    std::vector<float> raw;
    std::vector<float> prob;
    std::vector<uint8_t> mask;
    std::vector<float> sdf;
    std::vector<int64_t> capturedShape;
    float capturedMin = 0.0f;
    float capturedMax = 0.0f;
    bool rawCaptured = false;
};

struct RunReport {
    std::string mode;
    std::string order;
    unsigned hardwareConcurrency = 0;
    std::vector<EnvEntry> env;
    int effectiveIntraThreads = 0;
    std::string ortVersion;
    int ortApiVersion = ORT_API_VERSION;
    bool loadedFromOrtDir = false;
    ModelInfo model;
    std::string provider;
    bool fallbackUsed = false;
    double sessionOpenMs = 0.0;
    double primaryMs = 0.0;
    double p95FullCallMs = 0.0;
    unsigned long long peakWorkingSetBytes = 0;
    long long actualRunSuccesses = 0;
    int ellipseSubstitutions = 0;
    double processCpuMs = 0.0;
    bool selfChecksOk = true;
    std::vector<std::string> failures;
    std::vector<CallResult> calls;
};

// ---------------------------------------------------------------------------
// Basic helpers
// ---------------------------------------------------------------------------
std::string wide_to_utf8(const wchar_t* text) {
    if (!text || !*text) return {};
    const int n = WideCharToMultiByte(CP_UTF8, 0, text, -1, nullptr, 0, nullptr, nullptr);
    if (n <= 1) return {};
    std::string out(size_t(n - 1), '\0');
    WideCharToMultiByte(CP_UTF8, 0, text, -1, out.data(), n, nullptr, nullptr);
    return out;
}

std::vector<std::string> command_args() {
    std::vector<std::string> out;
    int argc = 0;
    LPWSTR* argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!argv) return out;
    for (int i = 0; i < argc; ++i) out.push_back(wide_to_utf8(argv[i]));
    LocalFree(argv);
    return out;
}

fs::path path_from_utf8(const std::string& text) {
    return fs::path(std::u8string(reinterpret_cast<const char8_t*>(text.data()), text.size()));
}

std::string path_to_utf8(const fs::path& path) {
    const std::u8string u = path.u8string();
    return std::string(reinterpret_cast<const char*>(u.data()), u.size());
}

std::string base_name(const fs::path& path) {
    return path_to_utf8(path.filename());
}

std::string lower_ascii(std::string text) {
    for (char& c : text) {
        if (c >= 'A' && c <= 'Z') c = char(c - 'A' + 'a');
    }
    return text;
}

std::string get_env(const char* name) {
    const char* value = std::getenv(name);
    return value ? std::string(value) : std::string();
}

EnvEntry read_env(const char* key, bool pathValued) {
    EnvEntry e;
    e.key = key;
    e.pathValued = pathValued;
    const std::string v = get_env(key);
    e.set = !v.empty();
    e.value = e.set ? (pathValued ? "<set>" : v) : std::string();
    return e;
}

std::vector<EnvEntry> snapshot_env() {
    return {
        read_env("CLEARROLL_ORT_THREADS", false),
        read_env("SPEKTRALAB_ORT_THREADS", false),
        read_env("CLEARROLL_ORT_OPT_LEVEL", false),
        read_env("CLEARROLL_ORT_EP", false),
        read_env("SPEKTRALAB_ORT_EP", false),
        read_env("CLEARROLL_ORT_DEVICE", false),
        read_env("SPEKTRALAB_ORT_DEVICE", false),
        read_env("CLEARROLL_ORT_DIR", true),
        read_env("SPEKTRALAB_ORT_DIR", true),
        read_env("CLEARROLL_SEGMENTATION_MODEL", true),
        read_env("SPEKTRALAB_SEGMENTATION_MODEL", true),
        read_env("CLEARROLL_RETOUCH_CACHE_DIR", true),
        read_env("CLEARROLL_AI_IDLE_SECS", false),
        read_env("CLEARROLL_AI_KEEP_SEGMENTER", false),
    };
}

double since_ms(Clock::time_point start) {
    return std::chrono::duration<double, std::milli>(Clock::now() - start).count();
}

double elapsed_between_ms(Clock::time_point a, Clock::time_point b) {
    return std::chrono::duration<double, std::milli>(b - a).count();
}

double process_cpu_ms() {
    FILETIME creation{}, exit{}, kernel{}, user{};
    if (!GetProcessTimes(GetCurrentProcess(), &creation, &exit, &kernel, &user)) return 0.0;
    ULARGE_INTEGER k{}, u{};
    k.LowPart = kernel.dwLowDateTime;
    k.HighPart = kernel.dwHighDateTime;
    u.LowPart = user.dwLowDateTime;
    u.HighPart = user.dwHighDateTime;
    return double(k.QuadPart + u.QuadPart) / 10000.0;
}

unsigned long long current_working_set_bytes() {
    PROCESS_MEMORY_COUNTERS pmc{};
    if (!GetProcessMemoryInfo(GetCurrentProcess(), &pmc, sizeof(pmc))) return 0;
    return static_cast<unsigned long long>(pmc.WorkingSetSize);
}

unsigned long long peak_working_set_bytes() {
    PROCESS_MEMORY_COUNTERS pmc{};
    if (!GetProcessMemoryInfo(GetCurrentProcess(), &pmc, sizeof(pmc))) return 0;
    return static_cast<unsigned long long>(pmc.PeakWorkingSetSize);
}

std::string json_escape(const std::string& text) {
    std::string out;
    out.reserve(text.size() + 8);
    for (unsigned char c : text) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof(buf), "\\u%04x", unsigned(c));
                    out += buf;
                } else {
                    out += char(c);
                }
        }
    }
    return out;
}

std::string jstr(const std::string& s) {
    return "\"" + json_escape(s) + "\"";
}

std::string ms6(double v) {
    char buf[64];
    std::snprintf(buf, sizeof(buf), "%.6f", v);
    return buf;
}

std::string num(double v) {
    if (!std::isfinite(v)) return "0";
    char buf[64];
    std::snprintf(buf, sizeof(buf), "%.12g", v);
    return buf;
}

bool write_text_file(const fs::path& path, const std::string& text, std::string& error) {
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) {
        error = "could not open output file: " + base_name(path);
        return false;
    }
    out.write(text.data(), std::streamsize(text.size()));
    out.flush();
    if (!out) {
        error = "write failed: " + base_name(path);
        return false;
    }
    return true;
}

bool write_binary_file(const fs::path& path, const void* data, size_t bytes, std::string& error) {
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) {
        error = "could not open output file: " + base_name(path);
        return false;
    }
    if (bytes) out.write(reinterpret_cast<const char*>(data), std::streamsize(bytes));
    out.flush();
    if (!out) {
        error = "write failed: " + base_name(path);
        return false;
    }
    return true;
}

std::string sanitize_error(std::string text, const fs::path& outputDir) {
    const std::string abs = path_to_utf8(fs::absolute(outputDir));
    const std::string rel = path_to_utf8(outputDir);
    for (const std::string& token : {abs, rel}) {
        if (token.empty()) continue;
        size_t at = 0;
        while ((at = text.find(token, at)) != std::string::npos) {
            text.replace(at, token.size(), "<output>");
            at += 8;
        }
        std::string alt = token;
        std::replace(alt.begin(), alt.end(), '\\', '/');
        at = 0;
        while ((at = text.find(alt, at)) != std::string::npos) {
            text.replace(at, alt.size(), "<output>");
            at += 8;
        }
    }
    return text;
}

// ---------------------------------------------------------------------------
// Preflight validation
// ---------------------------------------------------------------------------
bool parse_order(const std::string& order, std::string& error) {
    if (order.empty() || order.size() > 64) {
        error = "ORDER must have 1..64 characters";
        return false;
    }
    for (char c : order) {
        if (c != '0' && c != '1') {
            error = "ORDER characters must be 0 or 1";
            return false;
        }
    }
    return true;
}

bool validate_input_buffer(const float* data, size_t count, std::string& error) {
    if (!data || count != size_t(kInputFloats)) {
        error = "input buffer must contain 1024*1024*3 float32 values";
        return false;
    }
    for (size_t i = 0; i < count; ++i) {
        if (!std::isfinite(data[i])) {
            error = "non-finite input value at element " + std::to_string(i);
            return false;
        }
    }
    return true;
}

bool require_empty_directory(const fs::path& dir, std::string& error) {
    std::error_code ec;
    if (!fs::is_directory(dir, ec) || ec) {
        error = "OUTPUT_DIR must be an existing directory";
        return false;
    }
    fs::directory_iterator it(dir, ec);
    if (ec) {
        error = "OUTPUT_DIR cannot be read";
        return false;
    }
    if (it != fs::directory_iterator()) {
        error = "OUTPUT_DIR must be empty; refusing to overwrite or clean existing output";
        return false;
    }
    return true;
}

bool load_input_file(const fs::path& file, std::vector<float>& out, std::string& error) {
    std::error_code ec;
    if (!fs::is_regular_file(file, ec)) {
        error = "input file missing: " + base_name(file);
        return false;
    }
    const auto bytes = fs::file_size(file, ec);
    if (ec || bytes != uintmax_t(kInputBytes)) {
        error = "input size mismatch for " + base_name(file) + ": expected 12582912 bytes";
        return false;
    }
    std::ifstream in(file, std::ios::binary);
    if (!in) {
        error = "could not open input file: " + base_name(file);
        return false;
    }
    out.resize(size_t(kInputFloats));
    in.read(reinterpret_cast<char*>(out.data()), kInputBytes);
    if (!in || in.gcount() != kInputBytes) {
        error = "could not read full input file: " + base_name(file);
        return false;
    }
    return validate_input_buffer(out.data(), out.size(), error);
}

bool inspect_model_file(const fs::path& file, ModelInfo& out, std::string& error) {
    std::error_code ec;
    if (!fs::is_regular_file(file, ec)) {
        error = "ONNX model not found";
        return false;
    }
    out.name = base_name(file);
    const auto bytes = fs::file_size(file, ec);
    out.bytes = ec ? 0 : static_cast<long long>(bytes);
    char head[2048]{};
    std::ifstream in(file, std::ios::binary);
    if (in) {
        in.read(head, sizeof(head) - 1);
    }
    out.isLfsPointer = std::string(head).find("git-lfs.github.com") != std::string::npos;
    if (out.isLfsPointer) {
        error = "model is a Git LFS pointer, not real weights";
        return false;
    }
    const std::string low = lower_ascii(out.name);
    if (low.find("isnet") == std::string::npos || low.find("birefnet") != std::string::npos) {
        error = "model identity must be ISNet (not BiRefNet): " + out.name;
        return false;
    }
    if (out.bytes <= 1024) {
        error = "model file is too small to be real weights";
        return false;
    }
    return true;
}

bool check_common_env(const std::vector<EnvEntry>& env, std::string& error) {
    for (const EnvEntry& e : env) {
        if (e.key == "CLEARROLL_ORT_OPT_LEVEL" && e.set && e.value != "basic") {
            error = "CLEARROLL_ORT_OPT_LEVEL must be unset or basic, got " + e.value;
            return false;
        }
    }
    return true;
}

std::string effective_ep_request() {
    std::string ep = get_env("CLEARROLL_ORT_EP");
    if (ep.empty()) ep = get_env("SPEKTRALAB_ORT_EP");
    if (ep.empty()) ep = "auto";
    return spkhost::ai::OrtSessionWrapper::normalize_ep(ep);
}

std::string graph_level_name(int value) {
    switch (value) {
        case 0: return "ORT_DISABLE_ALL";
        case 1: return "ORT_ENABLE_BASIC";
        case 2: return "ORT_ENABLE_EXTENDED";
        case 3: return "ORT_ENABLE_ALL";
        default: return "UNKNOWN";
    }
}

std::vector<float> build_ellipse_reference() {
    std::vector<float> sdf(size_t(kWork) * kWork, 0.0f);
    const double ax = 0.30 * double(kWork);
    const double ay = 0.38 * double(kWork);
    const double min_axis = std::min(ax, ay);
    const double normalise = 1.0 / double(std::min(kWork, kWork));
    for (int y = 0; y < kWork; ++y) {
        for (int x = 0; x < kWork; ++x) {
            const double nx = (double(x) + 0.5) / double(kWork);
            const double ny = (double(y) + 0.5) / double(kWork);
            const double qx = (nx - 0.5) * double(kWork) / ax;
            const double qy = (ny - 0.5) * double(kWork) / ay;
            const double r = std::sqrt(qx * qx + qy * qy);
            sdf[size_t(y) * kWork + x] = float((1.0 - r) * min_axis * normalise);
        }
    }
    return sdf;
}

bool configure_strict_cpu(const Options& o, const fs::path& modelPath, const fs::path& runtimeDir,
                          int intraThreads, bool allowFallback, spkhost::ai::OrtSessionConfig& cfg,
                          std::string& error) {
    if (!fs::is_regular_file(modelPath)) {
        error = "ONNX model not found";
        return false;
    }
    cfg.model_path = path_to_utf8(modelPath);
    cfg.resources_dir = "";
    cfg.runtime_dir = path_to_utf8(runtimeDir);
    cfg.ep_request = "cpu";
    cfg.allow_fallback = allowFallback;
    cfg.intra_threads = intraThreads;
    cfg.device_id = -1;
    cfg.log_tag = "clearroll-probe";
    (void)o;
    return true;
}

bool verify_runtime_identity(const Options& o, std::string& version, bool& loadedFromOrtDir,
                             std::string& error) {
    const auto info = spkhost::ai::OrtDllLoader::instance().info();
    if (!info.loaded) {
        error = "onnxruntime.dll is not loaded";
        return false;
    }
    version = info.version;
    if (version != "1.24.4") {
        error = "ORT version mismatch: " + version + ", expected 1.24.4";
        return false;
    }
    if (!spkhost::ai::OrtDllLoader::instance().api()) {
        error = "ORT API 24 handle is missing";
        return false;
    }
    std::error_code ec;
    const fs::path actual = fs::absolute(path_from_utf8(info.path), ec);
    const fs::path expected = fs::absolute(o.ortDir / "onnxruntime.dll", ec);
    loadedFromOrtDir = !ec && fs::equivalent(actual, expected, ec) && !ec;
    if (!loadedFromOrtDir) {
        error = "loaded ORT DLL is not ORT_DIR/onnxruntime.dll";
        return false;
    }
    return true;
}

bool setters_all_ok(const probe_obs::State& obs, std::string& error) {
    if (!obs.intra.called || !obs.intra.ok || !obs.inter.called || !obs.inter.ok ||
        !obs.graph.called || !obs.graph.ok) {
        error = "setter observation not ok: intra=" + std::to_string(obs.intra.ok) +
                " inter=" + std::to_string(obs.inter.ok) + " graph=" + std::to_string(obs.graph.ok);
        return false;
    }
    if (obs.inter.value != 1) {
        error = "inter_op_num_threads must be 1";
        return false;
    }
    if (obs.graph.value != int(ORT_ENABLE_BASIC)) {
        error = "graph optimization must be ORT_ENABLE_BASIC";
        return false;
    }
    return true;
}

// ---------------------------------------------------------------------------
// Report serialization
// ---------------------------------------------------------------------------
void write_env_object(std::ostream& out, const std::vector<EnvEntry>& env) {
    out << "{";
    for (size_t i = 0; i < env.size(); ++i) {
        if (i) out << ",";
        out << "\n    " << jstr(env[i].key) << ": ";
        if (!env[i].set) out << "null";
        else out << jstr(env[i].value);
    }
    out << "\n  }";
}

void write_build_object(std::ostream& out) {
    out << "{\"arch\":\"x64\",\"compiler\":" << jstr("g++ " + std::string(__VERSION__))
        << ",\"flags\":[\"-O2\",\"-DNDEBUG\"]}";
}

void write_runtime_object(std::ostream& out, const RunReport& r) {
    out << "{\"ortVersion\":" << jstr(r.ortVersion)
        << ",\"ortApiVersion\":" << r.ortApiVersion
        << ",\"loadedFromOrtDir\":" << (r.loadedFromOrtDir ? "true" : "false") << "}";
}

void write_model_object(std::ostream& out, const ModelInfo& model) {
    out << "{\"name\":" << jstr(model.name) << ",\"bytes\":" << model.bytes
        << ",\"isLfsPointer\":" << (model.isLfsPointer ? "true" : "false") << "}";
}

void write_setters_object(std::ostream& out, const probe_obs::State& obs) {
    out << "{\n"
        << "    \"intraOp\":{\"called\":" << (obs.intra.called ? "true" : "false")
        << ",\"ok\":" << (obs.intra.ok ? "true" : "false") << ",\"value\":" << obs.intra.value
        << ",\"error\":" << jstr(obs.intra.error) << "},\n"
        << "    \"interOp\":{\"called\":" << (obs.inter.called ? "true" : "false")
        << ",\"ok\":" << (obs.inter.ok ? "true" : "false") << ",\"value\":" << obs.inter.value
        << ",\"error\":" << jstr(obs.inter.error) << "},\n"
        << "    \"graphOpt\":{\"called\":" << (obs.graph.called ? "true" : "false")
        << ",\"ok\":" << (obs.graph.ok ? "true" : "false") << ",\"value\":" << obs.graph.value
        << ",\"level\":" << jstr(graph_level_name(obs.graph.value))
        << ",\"error\":" << jstr(obs.graph.error) << "}\n  }";
}

std::string build_run_report_json(const RunReport& r, const probe_obs::State& obs,
                                  const std::vector<EnvEntry>& env) {
    std::ostringstream out;
    out << "{\n";
    out << "  \"schema\": 1,\n";
    out << "  \"mode\": " << jstr(r.mode) << ",\n";
    out << "  \"order\": " << jstr(r.order) << ",\n";
    out << "  \"hardwareConcurrency\": " << r.hardwareConcurrency << ",\n";
    out << "  \"env\": ";
    write_env_object(out, env);
    out << ",\n";
    out << "  \"configOverride\": false,\n";
    out << "  \"effectiveIntraThreads\": " << r.effectiveIntraThreads << ",\n";
    out << "  \"runtime\": ";
    write_runtime_object(out, r);
    out << ",\n";
    out << "  \"model\": ";
    write_model_object(out, r.model);
    out << ",\n";
    out << "  \"build\": ";
    write_build_object(out);
    out << ",\n";
    out << "  \"execution\": {\"epRequest\":\"cpu\",\"allowFallback\":false,\"provider\":"
        << jstr(r.provider) << ",\"fallbackUsed\":" << (r.fallbackUsed ? "true" : "false")
        << ",\"vramBytes\":0,\"freshSessionPerProcess\":true,"
           "\"vramMeasured\":false,\"vramBasis\":\"cpu-only probe; no GPU session created\"},\n";
    out << "  \"setters\": ";
    write_setters_object(out, obs);
    out << ",\n";
    out << "  \"diskCacheEnabled\": false,\n";
    out << "  \"maskCacheEnabled\": false,\n";
    out << "  \"cacheHits\": 0,\n";
    out << "  \"actualRunSuccesses\": " << r.actualRunSuccesses << ",\n";
    out << "  \"ellipseSubstitutions\": " << r.ellipseSubstitutions << ",\n";
    out << "  \"droppedCalls\": 0,\n";
    out << "  \"timing\": {\"sessionOpenMs\":" << ms6(r.sessionOpenMs)
        << ",\"primaryMs\":" << ms6(r.primaryMs) << ",\"p95FullCallMs\":" << ms6(r.p95FullCallMs)
        << "},\n";
    out << "  \"peakWorkingSetBytes\": " << r.peakWorkingSetBytes << ",\n";
    out << "  \"processCpuMs\": " << ms6(r.processCpuMs) << ",\n";
    out << "  \"selfChecks\": {\"ok\":" << (r.selfChecksOk ? "true" : "false") << ",\"failures\":[";
    for (size_t i = 0; i < r.failures.size(); ++i) {
        if (i) out << ",";
        out << jstr(r.failures[i]);
    }
    out << "]},\n";
    if (r.mode == "reference") {
        out << "  \"referenceInfo\": {\"entry\":\"predict_subject_probability\","
               "\"images\":[0,1],"
               "\"phaseMeasurement\":\"preprocessMs and normalizeMs are 0 (bundled into runMs); "
               "runMs is wall time of the unaltered public entry predict_subject_probability "
               "(linear preprocess + ORT Run + minmax normalize); maskMs is wall time of "
               "subject_mask_from_probability (includes SDF); postprocessMs=normalizeMs+maskMs\","
               "\"allowFallbackPin\":\"generated ai_runtime.cpp copy sets cfg.allow_fallback=false; "
               "CPU success path and outputs unchanged\","
               "\"rawObservation\":\"rawShape/rawMin/rawMax observed in generated "
               "ort_session.cpp at run_single_once output\","
               "\"internalCounts\":\"actualRunSuccesses is counted by the generated ort_session "
               "observer; cacheHits=0 follows from the enforced CLEARROLL_RETOUCH_CACHE_DIR unset "
               "preflight (prediction cache branch unreachable) and is not separately counted\"},"
               "\n";
    }
    out << "  \"calls\": [\n";
    for (size_t i = 0; i < r.calls.size(); ++i) {
        const CallResult& c = r.calls[i];
        if (i) out << ",\n";
        out << "    {\"position\":" << c.position << ",\"imageId\":" << c.imageId
            << ",\"runSucceeded\":" << (c.runSucceeded ? "true" : "false")
            << ",\"provider\":" << jstr(r.provider)
            << ",\"cacheHit\":false," << "\"ellipseSubstituted\":"
            << (c.ellipseSubstituted ? "true" : "false") << ",\"rawShape\":[";
        for (size_t k = 0; k < c.rawShape.size(); ++k) {
            if (k) out << ",";
            out << c.rawShape[k];
        }
        out << "],\"rawMin\":" << num(double(c.rawMin)) << ",\"rawMax\":" << num(double(c.rawMax))
            << ",\"preprocessMs\":" << ms6(c.preprocessMs) << ",\"runMs\":" << ms6(c.runMs)
            << ",\"normalizeMs\":" << ms6(c.normalizeMs) << ",\"maskMs\":" << ms6(c.maskMs)
            << ",\"postprocessMs\":" << ms6(c.postprocessMs)
            << ",\"fullCallMs\":" << ms6(c.fullCallMs) << ",\"elapsedMs\":" << ms6(c.elapsedMs)
            << ",\"cpuMs\":" << ms6(c.cpuMs) << ",\"workingSetBytes\":" << c.workingSetBytes
            << "}";
    }
    out << "\n  ]\n}\n";
    return out.str();
}

// ---------------------------------------------------------------------------
// Shared scanning / outputs
// ---------------------------------------------------------------------------
void compute_ellipse_and_checks(RunReport& r) {
    const std::vector<float> ellipse = build_ellipse_reference();
    r.ellipseSubstitutions = 0;
    std::set<int> images;
    for (CallResult& c : r.calls) {
        // raw min/max (measure keeps raw; reference came from observer)
        if (!c.raw.empty()) {
            float mn = c.raw[0];
            float mx = c.raw[0];
            for (float v : c.raw) {
                if (v < mn) mn = v;
                if (v > mx) mx = v;
            }
            c.rawMin = mn;
            c.rawMax = mx;
        } else if (c.rawCaptured) {
            c.rawMin = c.capturedMin;
            c.rawMax = c.capturedMax;
        }
        bool shapeOk = c.rawShape.size() == 4 && c.rawShape[0] == 1 && c.rawShape[1] == 1 &&
                       c.rawShape[2] == kEdge && c.rawShape[3] == kEdge;
        if (!shapeOk) r.failures.push_back("call:" + std::to_string(c.position) + ":raw_shape");
        if (!std::isfinite(c.rawMin) || !std::isfinite(c.rawMax) ||
            !((c.rawMax - c.rawMin) > kMinRawSpan)) {
            r.failures.push_back("call:" + std::to_string(c.position) + ":raw_span");
        }
        // probability
        if (c.prob.size() != size_t(kEdge) * kEdge) {
            r.failures.push_back("call:" + std::to_string(c.position) + ":prob_size");
        } else {
            float mn = c.prob[0], mx = c.prob[0];
            long long fg = 0;
            bool ok = true;
            for (float v : c.prob) {
                if (!std::isfinite(v) || v < 0.0f || v > 1.0f) ok = false;
                if (v < mn) mn = v;
                if (v > mx) mx = v;
                if (v >= 0.5f) ++fg;
            }
            if (!ok) r.failures.push_back("call:" + std::to_string(c.position) + ":prob_range");
            if (!((mx - mn) > kMinRawSpan)) {
                r.failures.push_back("call:" + std::to_string(c.position) + ":prob_span");
            }
            if (fg == 0 || fg == (long long)c.prob.size()) {
                r.failures.push_back("call:" + std::to_string(c.position) + ":prob_split");
            }
        }
        // mask
        if (c.mask.size() != size_t(kWork) * kWork) {
            r.failures.push_back("call:" + std::to_string(c.position) + ":mask_size");
        } else {
            long long fg = 0;
            bool ok = true;
            for (uint8_t v : c.mask) {
                if (v != 0 && v != 1) ok = false;
                fg += v;
            }
            if (!ok) r.failures.push_back("call:" + std::to_string(c.position) + ":mask_value");
            if (fg == 0 || fg == (long long)c.mask.size()) {
                r.failures.push_back("call:" + std::to_string(c.position) + ":mask_split");
            }
        }
        // sdf
        if (c.sdf.size() != size_t(kWork) * kWork) {
            r.failures.push_back("call:" + std::to_string(c.position) + ":sdf_size");
        } else {
            long long pos = 0, neg = 0;
            bool ok = true;
            double emax = 0.0;
            for (size_t i = 0; i < c.sdf.size(); ++i) {
                const float v = c.sdf[i];
                if (!std::isfinite(v)) ok = false;
                if (v > 0) ++pos;
                else if (v < 0) ++neg;
                const double d = std::fabs(double(v) - double(ellipse[i]));
                if (d > emax) emax = d;
            }
            c.ellipseMaxAbs = emax;
            c.ellipseSubstituted = emax <= kEllipseMatchEps;
            if (c.ellipseSubstituted) ++r.ellipseSubstitutions;
            if (!ok) r.failures.push_back("call:" + std::to_string(c.position) + ":sdf_finite");
            if (pos == 0 || neg == 0) {
                r.failures.push_back("call:" + std::to_string(c.position) + ":sdf_signs");
            }
            if (c.ellipseSubstituted) {
                r.failures.push_back("call:" + std::to_string(c.position) + ":ellipse_substituted");
            }
        }
        images.insert(c.imageId);
    }

    // within-arm repeat exactness (bytewise) and between-image sensitivity
    for (int imageId : {0, 1}) {
        const CallResult* first = nullptr;
        for (const CallResult& c : r.calls) {
            if (c.imageId != imageId) continue;
            if (!first) {
                first = &c;
                continue;
            }
            const bool sameProb = first->prob.size() == c.prob.size() &&
                                  std::memcmp(first->prob.data(), c.prob.data(),
                                              c.prob.size() * sizeof(float)) == 0;
            const bool sameMask = first->mask == c.mask;
            const bool sameSdf = first->sdf.size() == c.sdf.size() &&
                                 std::memcmp(first->sdf.data(), c.sdf.data(),
                                             c.sdf.size() * sizeof(float)) == 0;
            if (!sameProb) r.failures.push_back("repeat:image" + std::to_string(imageId) + ":prob");
            if (!sameMask) r.failures.push_back("repeat:image" + std::to_string(imageId) + ":mask");
            if (!sameSdf) r.failures.push_back("repeat:image" + std::to_string(imageId) + ":sdf");
        }
    }
    const CallResult* c0 = nullptr;
    const CallResult* c1 = nullptr;
    for (const CallResult& c : r.calls) {
        if (c.imageId == 0 && !c0) c0 = &c;
        if (c.imageId == 1 && !c1) c1 = &c;
    }
    if (c0 && c1) {
        double maxProb = 0.0, maxSdf = 0.0;
        long long maskFlips = 0;
        if (c0->prob.size() == c1->prob.size()) {
            for (size_t i = 0; i < c0->prob.size(); ++i) {
                maxProb = std::max(maxProb, std::fabs(double(c0->prob[i]) - double(c1->prob[i])));
            }
        }
        if (c0->mask.size() == c1->mask.size()) {
            for (size_t i = 0; i < c0->mask.size(); ++i) {
                if (c0->mask[i] != c1->mask[i]) ++maskFlips;
            }
        }
        if (c0->sdf.size() == c1->sdf.size()) {
            for (size_t i = 0; i < c0->sdf.size(); ++i) {
                maxSdf = std::max(maxSdf, std::fabs(double(c0->sdf[i]) - double(c1->sdf[i])));
            }
        }
        if (!(maxProb >= kMinDistinctProb)) r.failures.push_back("distinct:prob");
        if (maskFlips <= 0) r.failures.push_back("distinct:mask");
        if (!(maxSdf >= kMinDistinctSdf)) r.failures.push_back("distinct:sdf");
    } else if (!images.empty()) {
        r.failures.push_back("distinct:missing_image");
    }
    r.selfChecksOk = r.failures.empty();
}

bool dump_run_outputs(const Options& o, const std::vector<CallResult>& calls, std::string& error) {
    for (const CallResult& c : calls) {
        const std::string prefix = std::to_string(c.position);
        if (!write_binary_file(o.outputDir / (prefix + ".prob"), c.prob.data(),
                               c.prob.size() * sizeof(float), error))
            return false;
        if (!write_binary_file(o.outputDir / (prefix + ".mask"), c.mask.data(), c.mask.size(),
                               error))
            return false;
        if (!write_binary_file(o.outputDir / (prefix + ".sdf"), c.sdf.data(),
                               c.sdf.size() * sizeof(float), error))
            return false;
    }
    return true;
}

// ---------------------------------------------------------------------------
// measure / reference
// ---------------------------------------------------------------------------
int run_measure_or_reference(const Options& o, bool reference) {
    std::string error;
    const std::vector<EnvEntry> env = snapshot_env();
    if (!check_common_env(env, error)) {
        std::fprintf(stderr, "probe: preflight: %s\n", error.c_str());
        return 2;
    }
    if (reference) {
        if (effective_ep_request() != "cpu") {
            std::fprintf(stderr,
                         "probe: preflight: reference requires CLEARROLL_ORT_EP=cpu (effective %s)\n",
                         effective_ep_request().c_str());
            return 2;
        }
        if (!get_env("CLEARROLL_RETOUCH_CACHE_DIR").empty()) {
            std::fprintf(stderr,
                         "probe: preflight: reference requires CLEARROLL_RETOUCH_CACHE_DIR unset\n");
            return 2;
        }
    }
    std::error_code ec;
    if (!require_empty_directory(o.outputDir, error)) {
        std::fprintf(stderr, "probe: preflight: %s\n", error.c_str());
        return 2;
    }
    if (!fs::is_regular_file(o.ortDir / "onnxruntime.dll", ec)) {
        std::fprintf(stderr, "probe: preflight: ORT_DIR/onnxruntime.dll not found\n");
        return 2;
    }
    ModelInfo model;
    if (!inspect_model_file(o.modelPath, model, error)) {
        std::fprintf(stderr, "probe: preflight: %s\n", error.c_str());
        return 2;
    }

    // Preload only the input images referenced by ORDER.
    std::vector<std::vector<float>> images(2);
    bool loaded[2] = {false, false};
    for (char c : o.order) {
        const int id = c - '0';
        if (loaded[id]) continue;
        if (!load_input_file(o.inputDir / (std::to_string(id) + ".f32"), images[id], error)) {
            std::fprintf(stderr, "probe: preflight: %s\n", error.c_str());
            return 2;
        }
        loaded[id] = true;
    }

    RunReport r;
    r.mode = reference ? "reference" : "measure";
    r.order = o.order;
    r.hardwareConcurrency = std::thread::hardware_concurrency();
    r.env = env;
    r.model = model;
    r.provider = "CPU";

    Clock::time_point openStart = Clock::now();
    double openMs = 0.0;
    spkhost::ai::OrtSessionWrapper* sessionPtr = nullptr;
    std::unique_ptr<spkhost::ai::OrtSessionWrapper> session;
    if (!reference) {
        session = std::make_unique<spkhost::ai::OrtSessionWrapper>();
        sessionPtr = session.get();
        spkhost::ai::OrtSessionConfig cfg;
        if (!configure_strict_cpu(o, o.modelPath, o.ortDir, 0, false, cfg, error)) {
            std::fprintf(stderr, "probe: preflight: %s\n", error.c_str());
            return 2;
        }
        probe_obs::begin_session();
        openStart = Clock::now();
        const bool opened = session->open(cfg, error);
        openMs = since_ms(openStart);
        if (!opened) {
            std::fprintf(stderr, "probe: open: %s\n",
                         error.empty() ? session->status().c_str() : error.c_str());
            return 3;
        }
        if (session->provider() != "CPU") {
            std::fprintf(stderr, "probe: open: provider must be CPU\n");
            return 3;
        }
    } else {
        spkhost::ai::AiRuntime::instance().configure_runtime_dir(path_to_utf8(o.ortDir));
        spkhost::configure_subject_segmenter_model(path_to_utf8(o.modelPath));
        probe_obs::begin_session();
        openStart = Clock::now();
        const bool opened = spkhost::subject_segmenter_available();
        openMs = since_ms(openStart);
        if (!opened) {
            const std::string status = spkhost::subject_segmenter_status();
            std::fprintf(stderr, "probe: reference open: %s\n", status.c_str());
            return 3;
        }
    }
    const probe_obs::State openObs = probe_obs::state();
    if (!verify_runtime_identity(o, r.ortVersion, r.loadedFromOrtDir, error)) {
        std::fprintf(stderr, "probe: runtime: %s\n", error.c_str());
        return 3;
    }
    if (!setters_all_ok(openObs, error)) {
        std::fprintf(stderr, "probe: setters: %s\n", error.c_str());
        return 3;
    }
    if (openObs.openSuccesses != 1 || !openObs.openRecorded || openObs.provider != "CPU" ||
        openObs.threads < 1 || openObs.threads > 256) {
        std::fprintf(stderr,
                     "probe: open observation invalid (opens=%lld provider=%s threads=%d)\n",
                     openObs.openSuccesses, openObs.provider.c_str(), openObs.threads);
        return 3;
    }
    if (openObs.intra.value != openObs.threads) {
        std::fprintf(stderr, "probe: intra setter value %d != open threads %d\n",
                     openObs.intra.value, openObs.threads);
        return 3;
    }
    r.sessionOpenMs = openMs;
    r.effectiveIntraThreads = openObs.threads;
    r.fallbackUsed = openObs.fallbackUsed;
    if (r.sessionOpenMs <= 0) {
        std::fprintf(stderr, "probe: session open time is not positive\n");
        return 3;
    }

    const int64_t dims[4] = {1, 3, kEdge, kEdge};
    for (size_t i = 0; i < o.order.size(); ++i) {
        const int imageId = o.order[i] - '0';
        const std::vector<float>& img = images[imageId];
        const long long runsBefore = probe_obs::state().runSuccesses;
        CallResult c;
        c.position = int(i + 1);
        c.imageId = imageId;
        const double cpuStart = process_cpu_ms();
        const Clock::time_point tCallStart = Clock::now();
        if (!reference) {
            std::vector<float> prepared;
            const Clock::time_point tPre = Clock::now();
            if (!spkhost::subject_ep_prepare(img.data(), kEdge, kEdge, false, prepared, error)) {
                std::fprintf(stderr, "probe: prepare call %zu: %s\n", i + 1, error.c_str());
                return 3;
            }
            const Clock::time_point tRun = Clock::now();
            std::vector<float> raw;
            std::vector<int64_t> outDims;
            if (!sessionPtr->run_single_float(prepared.data(), prepared.size(), dims, 4, raw,
                                              &outDims, error)) {
                std::fprintf(stderr, "probe: run call %zu: %s\n", i + 1, error.c_str());
                return 3;
            }
            const Clock::time_point tNorm = Clock::now();
            std::vector<float> prob;
            if (!spkhost::probe_normalize_probability(raw, kEdge, false, prob, error)) {
                std::fprintf(stderr, "probe: normalize call %zu: %s\n", i + 1, error.c_str());
                return 3;
            }
            probe_obs::begin_mask_capture();
            const Clock::time_point tMask = Clock::now();
            const SubjectMask mask = spkhost::subject_mask_from_probability(prob, kEdge, kEdge,
                                                                            kWork, kWork);
            const Clock::time_point tEnd = Clock::now();
            const double cpuEnd = process_cpu_ms();
            c.workingSetBytes = current_working_set_bytes();
            c.preprocessMs = elapsed_between_ms(tPre, tRun);
            c.runMs = elapsed_between_ms(tRun, tNorm);
            c.normalizeMs = elapsed_between_ms(tNorm, tMask);
            c.maskMs = elapsed_between_ms(tMask, tEnd);
            c.postprocessMs = c.normalizeMs + c.maskMs;
            c.fullCallMs = elapsed_between_ms(tCallStart, tEnd);
            c.elapsedMs = elapsed_between_ms(openStart, tEnd);
            c.cpuMs = cpuEnd - cpuStart;
            c.raw = std::move(raw);
            c.rawShape = std::move(outDims);
            c.prob = std::move(prob);
            c.sdf = mask.sdf;
            if (mask.w != uint32_t(kWork) || mask.h != uint32_t(kWork) ||
                mask.sdf.size() != size_t(kWork) * kWork) {
                std::fprintf(stderr, "probe: sdf shape mismatch on call %zu\n", i + 1);
                return 3;
            }
            uint32_t mw = 0, mh = 0;
            if (!probe_obs::take_captured_mask(c.mask, mw, mh) || mw != uint32_t(kWork) ||
                mh != uint32_t(kWork)) {
                std::fprintf(stderr, "probe: smoothed threshold mask capture failed on call %zu\n",
                             i + 1);
                return 3;
            }
            c.runSucceeded = true;
        } else {
            probe_obs::begin_call_capture(true);
            const Clock::time_point pStart = Clock::now();
            std::vector<float> prob;
            uint32_t pw = 0, ph = 0;
            if (!spkhost::predict_subject_probability(img.data(), kEdge, kEdge, prob, pw, ph,
                                                      error, false)) {
                std::fprintf(stderr, "probe: reference predict call %zu: %s\n", i + 1,
                             error.c_str());
                return 3;
            }
            const Clock::time_point pEnd = Clock::now();
            const probe_obs::RawCapture rawCap = probe_obs::state().raw;
            probe_obs::state().captureRaw = false;
            if (pw != uint32_t(kEdge) || ph != uint32_t(kEdge) ||
                prob.size() != size_t(kEdge) * kEdge) {
                std::fprintf(stderr, "probe: reference probability shape mismatch on call %zu\n",
                             i + 1);
                return 3;
            }
            if (!rawCap.valid || rawCap.dims.size() != 4) {
                std::fprintf(stderr, "probe: reference raw observation missing on call %zu\n",
                             i + 1);
                return 3;
            }
            for (long long d : rawCap.dims) c.rawShape.push_back(d);
            c.rawCaptured = true;
            c.capturedMin = rawCap.min;
            c.capturedMax = rawCap.max;
            probe_obs::begin_mask_capture();
            const Clock::time_point mStart = Clock::now();
            const SubjectMask mask = spkhost::subject_mask_from_probability(prob, pw, ph, kWork,
                                                                            kWork);
            const Clock::time_point mEnd = Clock::now();
            uint32_t mw = 0, mh = 0;
            if (!probe_obs::take_captured_mask(c.mask, mw, mh) || mw != uint32_t(kWork) ||
                mh != uint32_t(kWork)) {
                std::fprintf(stderr,
                             "probe: reference smoothed threshold mask capture failed on call %zu\n",
                             i + 1);
                return 3;
            }
            const double cpuEnd = process_cpu_ms();
            c.workingSetBytes = current_working_set_bytes();
            const Clock::time_point tEnd = Clock::now();
            c.preprocessMs = 0.0;
            c.runMs = elapsed_between_ms(pStart, pEnd);
            c.normalizeMs = 0.0;
            c.maskMs = elapsed_between_ms(mStart, mEnd);
            c.postprocessMs = c.normalizeMs + c.maskMs;
            c.fullCallMs = elapsed_between_ms(tCallStart, tEnd);
            c.elapsedMs = elapsed_between_ms(openStart, tEnd);
            c.cpuMs = cpuEnd - cpuStart;
            c.prob = std::move(prob);
            c.sdf = mask.sdf;
            if (mask.w != uint32_t(kWork) || mask.h != uint32_t(kWork) ||
                mask.sdf.size() != size_t(kWork) * kWork) {
                std::fprintf(stderr, "probe: reference sdf shape mismatch on call %zu\n", i + 1);
                return 3;
            }
            c.runSucceeded = true;
        }
        if (probe_obs::state().runSuccesses - runsBefore != 1) {
            r.failures.push_back("call:" + std::to_string(i + 1) + ":run_success_increment");
        }
        r.calls.push_back(std::move(c));
    }

    const probe_obs::State endObs = probe_obs::state();
    r.actualRunSuccesses = endObs.runSuccesses;
    r.fallbackUsed = endObs.fallbackUsed;
    r.provider = endObs.provider.empty() ? "CPU" : endObs.provider;
    if (r.actualRunSuccesses != (long long)o.order.size()) {
        r.failures.push_back("actual_run_successes_mismatch");
    }
    if (r.fallbackUsed) r.failures.push_back("fallback_used");
    if (r.provider != "CPU") r.failures.push_back("provider_not_cpu");
    compute_ellipse_and_checks(r);

    if (!dump_run_outputs(o, r.calls, error)) {
        std::fprintf(stderr, "probe: dump: %s\n", error.c_str());
        return 4;
    }
    double sum = 0.0;
    std::vector<double> fulls;
    for (const CallResult& c : r.calls) {
        sum += c.fullCallMs;
        fulls.push_back(c.fullCallMs);
    }
    r.primaryMs = r.sessionOpenMs + sum;
    std::vector<double> sorted = fulls;
    std::sort(sorted.begin(), sorted.end());
    if (!sorted.empty()) {
        const size_t rank = size_t(std::ceil(0.95 * double(sorted.size())));
        const size_t idx = rank == 0 ? 0 : std::min(sorted.size() - 1, rank - 1);
        r.p95FullCallMs = sorted[idx];
    }
    r.peakWorkingSetBytes = peak_working_set_bytes();
    r.processCpuMs = process_cpu_ms();
    if (r.peakWorkingSetBytes == 0 || r.peakWorkingSetBytes > (unsigned long long)kPeakWorkingSetBudget) {
        r.failures.push_back("peak_working_set_out_of_range");
        r.selfChecksOk = r.failures.empty();
    }
    const std::string report = build_run_report_json(r, openObs, env);
    if (!write_text_file(o.outputDir / "report.json", report, error)) {
        std::fprintf(stderr, "probe: report: %s\n", error.c_str());
        return 4;
    }
    if (!r.selfChecksOk) {
        std::fprintf(stderr, "probe: self-check failed (%zu issues)\n", r.failures.size());
        return 1;
    }
    return 0;
}

// ---------------------------------------------------------------------------
// check mode
// ---------------------------------------------------------------------------
struct CaseRec {
    bool rejected = false;
    std::string error;
    bool fallbackUsed = false;
    std::vector<std::pair<std::string, std::string>> extra;  // raw JSON fragments
};

std::string substr_after(const std::string& text, const std::string& marker) {
    const size_t at = text.find(marker);
    return at == std::string::npos ? std::string() : text.substr(at + marker.size());
}

int run_check(const Options& o) {
    std::string error;
    const std::vector<EnvEntry> env = snapshot_env();
    if (!check_common_env(env, error)) {
        std::fprintf(stderr, "probe: check preflight: %s\n", error.c_str());
        return 2;
    }
    std::error_code ec;
    if (!require_empty_directory(o.outputDir, error)) {
        std::fprintf(stderr, "probe: check preflight: %s\n", error.c_str());
        return 2;
    }
    if (!fs::is_regular_file(o.ortDir / "onnxruntime.dll", ec)) {
        std::fprintf(stderr, "probe: check preflight: ORT_DIR/onnxruntime.dll not found\n");
        return 2;
    }
    ModelInfo model;
    if (!inspect_model_file(o.modelPath, model, error)) {
        std::fprintf(stderr, "probe: check preflight: %s\n", error.c_str());
        return 2;
    }
    std::vector<float> image0;
    if (!load_input_file(o.inputDir / "0.f32", image0, error)) {
        std::fprintf(stderr, "probe: check preflight: %s\n", error.c_str());
        return 2;
    }

    // Atomic fresh creation; refuse existing check-tmp and never remove temp evidence.
    const fs::path tmp = o.outputDir / "check-tmp";
    if (!fs::create_directory(tmp, ec) || ec) {
        std::fprintf(stderr,
                     "probe: check preflight: check-tmp must be newly created atomically "
                     "(it already exists or cannot be created)\n");
        return 2;
    }
    if (!fs::create_directory(tmp / "bad-ort", ec) || ec) {
        std::fprintf(stderr, "probe: check preflight: check-tmp/bad-ort cannot be created new\n");
        return 2;
    }

    CaseRec missing, corrupt, wrongOrt, badShape, nonfinite, setterCheck;

    // 1) missing_model: production open path rejects a missing model before DLL load.
    {
        spkhost::ai::OrtSessionConfig cfg;
        fs::path missingModel = tmp / "missing.onnx";
        configure_strict_cpu(o, o.modelPath, o.ortDir, 0, false, cfg, error);
        cfg.model_path = path_to_utf8(missingModel);
        spkhost::ai::OrtSessionWrapper s;
        probe_obs::begin_session();
        const bool opened = s.open(cfg, error);
        missing.rejected = !opened && !error.empty();
        missing.error = sanitize_error(error.empty() ? "missing model open did not report an error"
                                                     : error,
                                       o.outputDir);
        missing.fallbackUsed = probe_obs::state().fallbackUsed;
        missing.extra.push_back({"ortLoaderLoaded",
                                 spkhost::ai::OrtDllLoader::instance().info().loaded ? "true"
                                                                                    : "false"});
    }

    // 2a) corrupt_or_lfs_model: LFS pointer rejected by probe model preflight.
    bool lfsRejected = false;
    std::string lfsError;
    {
        const fs::path lfs = tmp / "lfs.onnx";
        const std::string pointer =
            "version https://git-lfs.github.com/spec/v1\noid sha256:" +
            std::string(64, '0') + "\nsize 178648008\n";
        std::error_code ec2;
        std::ofstream f(lfs, std::ios::binary | std::ios::trunc);
        f << pointer;
        f.close();
        ModelInfo ignored;
        lfsRejected = !inspect_model_file(lfs, ignored, lfsError);
        lfsError = sanitize_error(lfsError, o.outputDir);
    }

    // 3) wrong_ort_or_api: a non-PE onnxruntime.dll must be rejected by the loader.
    {
        const fs::path badDll = tmp / "bad-ort" / "onnxruntime.dll";
        std::ofstream f(badDll, std::ios::binary | std::ios::trunc);
        const std::string junk = "not a valid onnxruntime.dll image";
        f.write(junk.data(), std::streamsize(junk.size()));
        f.close();
        spkhost::ai::OrtSessionConfig cfg;
        configure_strict_cpu(o, o.modelPath, o.ortDir, 0, false, cfg, error);
        cfg.runtime_dir = path_to_utf8(tmp / "bad-ort");
        spkhost::ai::OrtSessionWrapper s;
        probe_obs::begin_session();
        error.clear();
        const bool opened = s.open(cfg, error);
        wrongOrt.rejected = !opened && !error.empty();
        wrongOrt.error = sanitize_error(error.empty() ? "wrong runtime open did not report an error"
                                                      : error,
                                        o.outputDir);
        wrongOrt.fallbackUsed = probe_obs::state().fallbackUsed;
        wrongOrt.extra.push_back({"loaderStillUnloaded",
                                  spkhost::ai::OrtDllLoader::instance().info().loaded ? "false"
                                                                                      : "true"});
        wrongOrt.extra.push_back({"subcase", jstr("invalid onnxruntime.dll load rejected")});
    }

    // 4) thread_setter_check: inject a failing setter status through the
    // generated-copy hook so the wrapper's rejection path is genuinely exercised.
    {
        probe_obs::begin_session();
        probe_obs::set_injected_failure(
            "intraOp",
            "invalid thread count rejected by setter check (simulated failing setter status "
            "injected by generated-copy test hook; real ORT 1.24.4 accepted only the tested "
            "integer values, not a claim for all integers)");
        spkhost::ai::OrtSessionConfig cfg;
        configure_strict_cpu(o, o.modelPath, o.ortDir, 0, false, cfg, error);
        spkhost::ai::OrtSessionWrapper s;
        error.clear();
        const bool opened = s.open(cfg, error);
        const probe_obs::State obs = probe_obs::state();
        setterCheck.rejected = !opened && !error.empty() && obs.intra.called && !obs.intra.ok;
        setterCheck.error = sanitize_error(error.empty() ? "injected setter failure not rejected"
                                                         : error,
                                           o.outputDir);
        setterCheck.fallbackUsed = obs.fallbackUsed;
        setterCheck.extra.push_back({"injected", "true"});
        setterCheck.extra.push_back(
            {"note",
             jstr("simulated fault-injected setter status exercises wrapper rejection; real ORT "
                  "1.24.4 accepted tested integer values only (intra: -1,0,1,24,256,257,65536,"
                  "1000000,INT_MIN,INT_MAX; inter: -1,0,1,256,100000)")});
        // Real ORT setter rejection observed on a throwaway options object.
        if (const OrtApi* api = spkhost::ai::OrtDllLoader::instance().api()) {
            OrtSessionOptions* options = nullptr;
            OrtStatus* st = api->CreateSessionOptions(&options);
            if (!st && options) {
                OrtStatus* bad = api->SetSessionGraphOptimizationLevel(
                    options, static_cast<GraphOptimizationLevel>(4));
                const bool rejected = bad != nullptr;
                std::string msg = rejected ? std::string(api->GetErrorMessage(bad)) : "accepted";
                if (bad) api->ReleaseStatus(bad);
                api->ReleaseSessionOptions(options);
                setterCheck.extra.push_back(
                    {"realOrtInvalidGraphEnumRejected", rejected ? "true" : "false"});
                setterCheck.extra.push_back(
                    {"realOrtInvalidGraphEnumError", jstr(sanitize_error(msg, o.outputDir))});
            } else if (st) {
                api->ReleaseStatus(st);
            }
        }
    }

    // 5) positive strict CPU session + bad shape / nonfinite / recovery.
    spkhost::ai::OrtSessionWrapper session;
    bool positiveOpen = false;
    bool positiveSettersOk = false;
    std::string positiveOpenError;
    {
        spkhost::ai::OrtSessionConfig cfg;
        configure_strict_cpu(o, o.modelPath, o.ortDir, 0, false, cfg, error);
        probe_obs::begin_session();
        positiveOpen = session.open(cfg, positiveOpenError);
        const probe_obs::State obs = probe_obs::state();
        positiveSettersOk =
            positiveOpen && obs.openSuccesses == 1 && setters_all_ok(obs, error);
    }
    bool recovered = false;
    bool recoveryProviderCpu = false;
    bool recoveryFallbackUsed = false;
    bool recoveryEllipse = false;
    std::vector<int64_t> recoveryRawShape;
    std::vector<float> recoveryProb, recoverySdf;
    std::vector<uint8_t> recoveryMask;
    bool badShapeTriggerRejected = false;
    bool nonfiniteValidatorRejected = false;
    bool nonfiniteRuntimeRejected = false;

    if (positiveOpen) {
        // 5a) bad_input_shape
        {
            std::vector<float> prepared;
            if (spkhost::subject_ep_prepare(image0.data(), kEdge, kEdge, false, prepared, error)) {
                const int64_t dims[4] = {1, 2, kEdge, kEdge};
                std::vector<float> out;
                std::vector<int64_t> outDims;
                std::string runError;
                const bool ran = session.run_single_float(prepared.data(), prepared.size(), dims, 4,
                                                          out, &outDims, runError);
                badShapeTriggerRejected = !ran && !runError.empty();
                badShape.rejected = badShapeTriggerRejected;
                badShape.error = sanitize_error(
                    runError.empty() ? (ran ? "bad input shape was accepted" : "bad input shape error missing")
                                     : runError,
                    o.outputDir);
                badShape.fallbackUsed = probe_obs::state().fallbackUsed;
                badShape.extra.push_back({"sessionStillOpen", session.is_open() ? "true" : "false"});
                badShape.extra.push_back({"provider", jstr(session.provider())});
            } else {
                badShape.error = "could not prepare synthetic input";
            }
        }
        // 5b) nonfinite_input: probe input validator + production Run rejection
        {
            std::vector<float> bad(size_t(kInputFloats), 0.25f);
            bad[12345] = std::numeric_limits<float>::quiet_NaN();
            std::string verr;
            nonfiniteValidatorRejected = !validate_input_buffer(bad.data(), bad.size(), verr);
            const std::string valErr = verr;

            std::vector<float> prepared;
            std::string runtimeError;
            if (spkhost::subject_ep_prepare(image0.data(), kEdge, kEdge, false, prepared, error)) {
                prepared[12345] = std::numeric_limits<float>::quiet_NaN();
                const int64_t dims[4] = {1, 3, kEdge, kEdge};
                std::vector<float> out;
                std::vector<int64_t> outDims;
                const bool ran = session.run_single_float(prepared.data(), prepared.size(), dims, 4,
                                                          out, &outDims, runtimeError);
                nonfiniteRuntimeRejected = !ran && !runtimeError.empty();
                nonfinite.rejected = nonfiniteValidatorRejected || nonfiniteRuntimeRejected;
                if (!nonfinite.rejected) {
                    nonfinite.error = "non-finite input was not rejected";
                } else {
                    nonfinite.error = sanitize_error(
                        nonfiniteValidatorRejected
                            ? valErr
                            : (runtimeError.empty() ? "non-finite input rejected" : runtimeError),
                        o.outputDir);
                }
                nonfinite.fallbackUsed = probe_obs::state().fallbackUsed;
                nonfinite.extra.push_back(
                    {"validatorRejected", nonfiniteValidatorRejected ? "true" : "false"});
                nonfinite.extra.push_back(
                    {"validatorError", jstr(sanitize_error(valErr, o.outputDir)) });
                nonfinite.extra.push_back(
                    {"runtimeRejected", nonfiniteRuntimeRejected ? "true" : "false"});
                nonfinite.extra.push_back(
                    {"runtimeError", jstr(sanitize_error(runtimeError, o.outputDir))});
                nonfinite.extra.push_back(
                    {"note", jstr("validator rejects raw non-finite input before ORT; the runtime "
                                  "subcase feeds NaN in the prepared tensor to the real ORT Run")});
            } else {
                nonfinite.rejected = nonfiniteValidatorRejected;
                nonfinite.error = sanitize_error(valErr, o.outputDir);
                nonfinite.fallbackUsed = false;
                nonfinite.extra.push_back(
                    {"validatorRejected", nonfiniteValidatorRejected ? "true" : "false"});
            }
        }
        // 5c) corrupt ONNX model (real ORT CreateSession rejection after DLL load)
        bool corruptRejected = false;
        std::string corruptError;
        {
            const fs::path corruptFile = tmp / "isnet-corrupt.onnx";
            std::ofstream f(corruptFile, std::ios::binary | std::ios::trunc);
            for (int i = 0; i < 64; ++i) {
                const unsigned char b = static_cast<unsigned char>(i * 37 + 11);
                f.write(reinterpret_cast<const char*>(&b), 1);
            }
            f.close();
            spkhost::ai::OrtSessionConfig cfg;
            configure_strict_cpu(o, o.modelPath, o.ortDir, 0, false, cfg, error);
            cfg.model_path = path_to_utf8(corruptFile);
            spkhost::ai::OrtSessionWrapper s;
            error.clear();
            const bool opened = s.open(cfg, error);
            corruptRejected = !opened && !error.empty();
            corruptError = sanitize_error(error.empty() ? "corrupt model open did not report an error"
                                                        : error,
                                          o.outputDir);
        }
        corrupt.rejected = lfsRejected && corruptRejected;
        corrupt.error = sanitize_error(lfsRejected ? lfsError : corruptError, o.outputDir);
        if (corrupt.error.empty()) corrupt.error = "corrupt/LFS model was not rejected";
        corrupt.fallbackUsed = false;
        corrupt.extra.push_back({"lfsRejected", lfsRejected ? "true" : "false"});
        corrupt.extra.push_back({"lfsError", jstr(lfsError)});
        corrupt.extra.push_back({"corruptOnnxRejected", corruptRejected ? "true" : "false"});
        corrupt.extra.push_back({"corruptOnnxError", jstr(corruptError)});

        // 5d) recovery: same session, valid image 0 after the rejected calls.
        {
            probe_obs::begin_call_capture(false);
            probe_obs::begin_mask_capture();
            const long long runsBefore = probe_obs::state().runSuccesses;
            const int64_t dims[4] = {1, 3, kEdge, kEdge};
            std::vector<float> prepared;
            std::vector<float> raw, prob;
            std::string rerr;
            bool ok = spkhost::subject_ep_prepare(image0.data(), kEdge, kEdge, false, prepared, rerr) &&
                      session.run_single_float(prepared.data(), prepared.size(), dims, 4, raw,
                                               &recoveryRawShape, rerr) &&
                      spkhost::probe_normalize_probability(raw, kEdge, false, prob, rerr);
            if (ok) {
                const SubjectMask mask =
                    spkhost::subject_mask_from_probability(prob, kEdge, kEdge, kWork, kWork);
                recoveryProb = std::move(prob);
                recoverySdf = mask.sdf;
                uint32_t mw = 0, mh = 0;
                ok = probe_obs::take_captured_mask(recoveryMask, mw, mh) &&
                     mw == uint32_t(kWork) && mh == uint32_t(kWork) &&
                     mask.sdf.size() == size_t(kWork) * kWork;
            }
            if (ok) {
                const std::vector<float> ellipse = build_ellipse_reference();
                double emax = 0.0;
                long long pos = 0, neg = 0;
                for (size_t i = 0; i < recoverySdf.size(); ++i) {
                    if (!std::isfinite(recoverySdf[i])) ok = false;
                    if (recoverySdf[i] > 0) ++pos;
                    else if (recoverySdf[i] < 0) ++neg;
                    emax = std::max(emax, std::fabs(double(recoverySdf[i]) - double(ellipse[i])));
                }
                recoveryEllipse = emax <= kEllipseMatchEps;
                if (!ok || pos == 0 || neg == 0 || recoveryEllipse) ok = false;
            }
            if (probe_obs::state().runSuccesses - runsBefore != 1) ok = false;
            if (ok) {
                const std::string prefix = "1";
                ok = write_binary_file(o.outputDir / (prefix + ".prob"), recoveryProb.data(),
                                       recoveryProb.size() * sizeof(float), rerr) &&
                     write_binary_file(o.outputDir / (prefix + ".mask"), recoveryMask.data(),
                                       recoveryMask.size(), rerr) &&
                     write_binary_file(o.outputDir / (prefix + ".sdf"), recoverySdf.data(),
                                       recoverySdf.size() * sizeof(float), rerr);
            }
            recovered = ok;
            recoveryProviderCpu = session.provider() == "CPU";
            recoveryFallbackUsed = probe_obs::state().fallbackUsed;
            if (!ok) {
                std::fprintf(stderr, "probe: check recovery failed: %s\n", rerr.c_str());
            }
        }
    } else {
        std::fprintf(stderr, "probe: check positive open failed: %s\n", positiveOpenError.c_str());
        badShape.error = "positive session did not open";
        nonfinite.error = "positive session did not open";
        corrupt.rejected = lfsRejected;
        corrupt.error = sanitize_error(lfsError, o.outputDir);
        corrupt.fallbackUsed = false;
        corrupt.extra.push_back({"lfsRejected", lfsRejected ? "true" : "false"});
        corrupt.extra.push_back({"corruptOnnxRejected", "false"});
        badShape.rejected = false;
        nonfinite.rejected = false;
        setterCheck.extra.push_back({"positiveOpen", "false"});
    }

    bool loadedFromOrtDir = false;
    bool runtimeIdentityOk = false;
    std::string runtimeVersion = "unknown";
    if (spkhost::ai::OrtDllLoader::instance().info().loaded) {
        std::string rerr;
        runtimeIdentityOk = verify_runtime_identity(o, runtimeVersion, loadedFromOrtDir, rerr);
    }
    const bool runtimeOk = runtimeIdentityOk && loadedFromOrtDir;
    auto extra_json = [](const std::vector<std::pair<std::string, std::string>>& extras) {
        std::ostringstream s;
        for (const auto& kv : extras) {
            s << ",\"" << kv.first << "\":" << kv.second;
        }
        return s.str();
    };
    auto case_json = [&](const CaseRec& c) {
        std::ostringstream s;
        s << "{\"rejected\":" << (c.rejected ? "true" : "false") << ",\"error\":"
          << jstr(c.error) << ",\"fallbackUsed\":" << (c.fallbackUsed ? "true" : "false")
          << extra_json(c.extra) << "}";
        return s.str();
    };

    const bool allRejected = missing.rejected && corrupt.rejected && wrongOrt.rejected &&
                             badShape.rejected && nonfinite.rejected && setterCheck.rejected;
    const bool recoveryOk = recovered && badShape.rejected && recoveryProviderCpu &&
                            !recoveryFallbackUsed;
    std::ostringstream out;
    out << "{\n";
    out << "  \"schema\": 1,\n";
    out << "  \"mode\": \"check\",\n";
    out << "  \"separateProcess\": true,\n";
    out << "  \"separateProcessNote\": \"true declares the required check-mode process contract; "
           "the launcher runs check in its own process\",\n";
    out << "  \"hardwareConcurrency\": " << std::thread::hardware_concurrency() << ",\n";
    out << "  \"env\": ";
    write_env_object(out, env);
    out << ",\n";
    out << "  \"runtime\": {\"ortVersion\":" << jstr(runtimeVersion)
        << ",\"ortApiVersion\":24,\"loadedFromOrtDir\":" << (loadedFromOrtDir ? "true" : "false")
        << "},\n";
    out << "  \"model\": ";
    write_model_object(out, model);
    out << ",\n";
    out << "  \"build\": ";
    write_build_object(out);
    out << ",\n";
    out << "  \"cases\": {\n";
    out << "    \"missing_model\": " << case_json(missing) << ",\n";
    out << "    \"corrupt_or_lfs_model\": " << case_json(corrupt) << ",\n";
    out << "    \"wrong_ort_or_api\": " << case_json(wrongOrt) << ",\n";
    out << "    \"bad_input_shape\": " << case_json(badShape) << ",\n";
    out << "    \"nonfinite_input\": " << case_json(nonfinite) << ",\n";
    out << "    \"thread_setter_check\": " << case_json(setterCheck) << "\n";
    out << "  },\n";
    out << "  \"recovery\": {\"triggerCaseRejected\":" << (badShape.rejected ? "true" : "false")
        << ",\"subsequentValidSucceeded\":" << (recovered ? "true" : "false")
        << ",\"provider\":" << jstr(recoveryProviderCpu ? "CPU" : session.provider())
        << ",\"fallbackUsed\":" << (recoveryFallbackUsed ? "true" : "false")
        << ",\"imageId\":0,\"outputsFiles\":{\"prob\":\"1.prob\",\"mask\":\"1.mask\",\"sdf\":"
           "\"1.sdf\"},\"rawShape\":[";
    for (size_t i = 0; i < recoveryRawShape.size(); ++i) {
        if (i) out << ",";
        out << recoveryRawShape[i];
    }
    out << "],\"ellipseSubstituted\":" << (recoveryEllipse ? "true" : "false")
        << ",\"selfChecksOk\":" << (recoveryOk ? "true" : "false") << "},\n";
    out << "  \"recoveryOutputsNote\": \"binary outputs 1.prob/1.mask/1.sdf exported for oracle "
           "recovery comparison; verifyCheckModeReport expects recovery.outputs attached by the "
           "outer harness\",\n";
    out << "  \"positiveOpen\": " << (positiveOpen ? "true" : "false") << ",\n";
    out << "  \"positiveSettersOk\": " << (positiveSettersOk ? "true" : "false") << ",\n";
    out << "  \"processCpuMs\": " << ms6(process_cpu_ms()) << ",\n";
    out << "  \"selfChecks\": {\"ok\":" << ((allRejected && recoveryOk && runtimeOk) ? "true" : "false")
        << ",\"allNegativeCasesRejected\":" << (allRejected ? "true" : "false")
        << ",\"recoveryOk\":" << (recoveryOk ? "true" : "false") << ",\"runtimeOk\":"
        << (runtimeOk ? "true" : "false") << "}\n";
    out << "}\n";
    if (!write_text_file(o.outputDir / "report.json", out.str(), error)) {
        std::fprintf(stderr, "probe: check report: %s\n", error.c_str());
        return 4;
    }
    return (allRejected && recoveryOk && runtimeOk) ? 0 : 1;
}

}  // namespace

int main() {
    const std::vector<std::string> args = command_args();
    if (args.size() != 7) {
        std::fprintf(stderr, "usage: probe.exe ORT_DIR MODEL INPUT_DIR OUTPUT_DIR ORDER MODE\n");
        return 2;
    }
    Options o;
    o.ortDir = path_from_utf8(args[1]);
    o.modelPath = path_from_utf8(args[2]);
    o.inputDir = path_from_utf8(args[3]);
    o.outputDir = path_from_utf8(args[4]);
    o.order = args[5];
    o.mode = args[6];
    std::string error;
    if (!parse_order(o.order, error) || (o.mode != "measure" && o.mode != "reference" &&
                                         o.mode != "check")) {
        std::fprintf(stderr, "probe: %s\n",
                     error.empty() ? "MODE must be measure, reference or check" : error.c_str());
        return 2;
    }
    if (o.mode == "check") return run_check(o);
    return run_measure_or_reference(o, o.mode == "reference");
}
