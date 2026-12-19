// CR-65F-DML-80D7 native DirectML/CPU ISNet probe (see README.md).
// Modes: measure | profile | strict | invalid.
// One fresh session per process; the same session runs the ORDER images in
// sequence (persistent-session residency). Outputs are written after timing.
#include "probe_observer.hpp"
#include "ai/ort_compat.hpp"
#include "ai/ort_session.hpp"
#include "onnxruntime_c_api.h"
#include "segmentation_model.hpp"
#include "subject_mask.hpp"

#include <windows.h>
#include <psapi.h>
#include <shellapi.h>
#include <winver.h>
#include <dxgi.h>

#include <algorithm>
#include <array>
#include <cctype>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <limits>
#include <map>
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
bool probe_to_square_input(const float* rgb, uint32_t width, uint32_t height, bool encoded,
                           const std::string& model_path, std::vector<float>& input);
}

namespace {

constexpr int kEdge = 1024;
constexpr int kWorkLongEdge = 384;
constexpr long long kExpectedModelBytes = 178648008LL;
constexpr unsigned long long kPeakWorkingSetBudget = 6ULL * 1024 * 1024 * 1024;
constexpr double kStageEpsMs = 0.01;

struct ModelInfo {
    long long bytes = 0;
    bool isLfsPointer = false;
};

struct EnvFlags {
    bool threadsEnvSet = false;
    bool epEnvSet = false;
    bool deviceEnvSet = false;
    bool retouchCacheDirSet = false;
    bool optLevelEnvSet = false;
    bool optLevelValid = true;
    std::string optLevelValue;
    bool keepSegmenterSet = false;
    bool segModelEnvSet = false;
    bool ortDirEnvSet = false;
};

struct InputSpec {
    int id = 0;
    uint32_t width = 0;
    uint32_t height = 0;
    int encoded = 0;
    uint32_t workingWidth = 0;
    uint32_t workingHeight = 0;
    std::vector<float> rgb;
};

struct Timeline {
    double preprocessMs = 0.0;
    double runSyncMs = 0.0;
    double normalizeMs = 0.0;
    double maskSdfMs = 0.0;
    double fullCallMs = 0.0;
    double stageSumMs = 0.0;
    double gapMs = 0.0;
    double elapsedSinceSessionOpenMs = 0.0;
    double callCpuMs = 0.0;
    unsigned long long workingSetBytes = 0;
};

struct RunAttemptObs {
    std::string providerBefore;
    bool reusedOutput = false;
    bool success = false;
};

struct CallResult {
    int position = 0;
    int imageId = 0;
    bool runSucceeded = false;
    std::string providerBefore;
    std::string providerAfterRun;
    std::string providerAfterCall;
    bool midRunFallbackOccurred = false;
    long long runAttemptsDelta = 0;
    long long runSuccessesDelta = 0;
    long long actualRunSuccessesTotal = 0;
    long long fallbackAttemptsDelta = 0;
    bool bufferReused = false;
    std::vector<RunAttemptObs> runAttempts;
    bool ellipseSubstituted = false;
    long long ellipseFallbacksTotal = 0;

    Timeline timing;
    std::vector<int64_t> rawShape;
    float rawMin = 0.0f;
    float rawMax = 0.0f;

    std::vector<float> prob;
    std::vector<uint8_t> mask;
    std::vector<float> sdf;
    uint32_t maskW = 0;
    uint32_t maskH = 0;
    uint32_t sdfW = 0;
    uint32_t sdfH = 0;
    std::string maskSource = "product smooth>=0.5f threshold before morphology";
};

struct AdapterInfo {
    int index = 0;
    std::string luid;
    uint32_t luidLow = 0;
    uint32_t luidHigh = 0;
    uint32_t vendorId = 0;
    uint32_t deviceId = 0;
    std::string description;
    unsigned long long dedicatedVideoMemoryBytes = 0;
    unsigned long long sharedSystemMemoryBytes = 0;
    double dedicatedVideoMemoryMiB = 0.0;
    double sharedSystemMemoryMiB = 0.0;
    bool isSoftware = false;
    std::string adapterClass;
};

struct NodePlacement {
    std::string name;
    std::string op;
    std::string provider;
    std::set<std::string> providers;
    long long executions = 0;
    double durUs = 0.0;
    bool fused = false;
};

struct ProfileAnalysis {
    bool enabled = false;
    bool rawFileWritten = false;
    bool rawFileInsideOutputDir = false;
    long long rawFileBytes = 0;
    bool parseOk = false;
    std::string parseError;
    long long eventCount = 0;
    long long nodeEventCount = 0;
    long long totalNodes = 0;
    long long dmlNodes = 0;
    long long cpuNodes = 0;
    long long otherNodes = 0;
    long long computeNodes = 0;
    long long dmlComputeNodes = 0;
    long long cpuComputeNodes = 0;
    long long fusedNodes = 0;
    long long dmlFusedNodes = 0;
    long long literalComputeOpNodes = 0;
    long long dmlNodeEvents = 0;
    double dmlNodeDurUs = 0.0;
    double runSyncSumMs = 0.0;
    bool fusedCoreOpsUnobservable = false;
    std::map<std::string, long long> providerCounts;
    bool dmlExecutionObserved = false;
    std::vector<std::string> mixedProviderNodes;
    std::vector<NodePlacement> nodes;
};

struct Report {
    std::string schema = "dml-native-probe/1";
    std::string status = "failed";
    std::string mode;
    std::string ep;
    std::string order;
    std::string error;
    DWORD processId = 0;
    long long startedAtUnixMs = 0;
    unsigned hardwareConcurrency = 0;
    EnvFlags env;
    std::string ortArg;
    std::string wantEpResolved;
    std::string epRequestConfig;
    bool loadedFromOrtDir = false;
    bool ortModuleVerified = false;
    std::string ortVersion;
    int ortApiVersion = ORT_API_VERSION;
    int ortApiRequested = ORT_API_VERSION;
    long long ortDllBytes = 0;
    long long directmlDllBytes = 0;
    std::string directmlVersion;
    bool directmlLoaded = false;
    bool directmlFromOrtDir = false;
    ModelInfo model;
    bool opened = false;
    bool allowFallback = false;
    int requestedDeviceId = -1;
    bool deviceDefault = true;
    std::string provider;
    std::string sessionStatus;
    bool sessionFallbackOccurred = false;
    bool autoCpuSelected = false;
    double sessionOpenMs = 0.0;
    double sessionReleaseMs = 0.0;
    probe_obs::State obs;
    std::vector<InputSpec> inputs;
    std::vector<CallResult> calls;
    ProfileAnalysis profile;
    bool dxgiOk = false;
    std::string dxgiError;
    std::vector<AdapterInfo> adapters;
    std::string requestedAdapterLuid;
    unsigned long long peakWorkingSetBytesBeforeAnalysis = 0;
    unsigned long long peakWorkingSetBytes = 0;
    double processCpuMs = 0.0;
    double processCpuAfterAnalysisMs = 0.0;
    long long startedAtMs = 0;
    std::vector<std::string> failures;
    std::vector<std::string> warnings;
    bool timingValidForPerformance = true;
    bool profilingEnabled = false;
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

std::string get_env(const char* name) {
    const char* value = std::getenv(name);
    return value ? std::string(value) : std::string();
}

double since_ms(Clock::time_point start) {
    return std::chrono::duration<double, std::milli>(Clock::now() - start).count();
}

double diff_ms(Clock::time_point a, Clock::time_point b) {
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

long long unix_ms_now() {
    using namespace std::chrono;
    return duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
}

// ---------------------------------------------------------------------------
// Error redaction: never emit filesystem paths, raw logs, input contents or hashes.
// ---------------------------------------------------------------------------
struct Redactor {
    std::vector<std::pair<std::string, std::string>> tokens;

    void add_path_tokens(const std::string& text, const std::string& placeholder) {
        if (text.empty()) return;
        auto push = [&](const std::string& t) {
            if (t.size() >= 3) tokens.emplace_back(t, placeholder);
        };
        push(text);
        std::string swapped = text;
        for (char& c : swapped) {
            if (c == '\\') c = '/';
            else if (c == '/') c = '\\';
        }
        push(swapped);
        try {
            const fs::path p = path_from_utf8(text);
            std::error_code ec;
            const fs::path abs = fs::absolute(p, ec);
            if (!ec) {
                push(path_to_utf8(abs));
                std::string a = path_to_utf8(abs);
                for (char& c : a) {
                    if (c == '\\') c = '/';
                    else if (c == '/') c = '\\';
                }
                push(a);
            }
            const fs::path weak = fs::weakly_canonical(p, ec);
            if (!ec) {
                push(path_to_utf8(weak));
                std::string w = path_to_utf8(weak);
                for (char& c : w) {
                    if (c == '\\') c = '/';
                    else if (c == '/') c = '\\';
                }
                push(w);
            }
        } catch (...) {
        }
        std::sort(tokens.begin(), tokens.end(), [](const auto& a, const auto& b) {
            return a.first.size() > b.first.size();
        });
    }

    std::string apply(std::string text) const {
        for (const auto& [token, placeholder] : tokens) {
            if (token.empty()) continue;
            size_t at = 0;
            while ((at = text.find(token, at)) != std::string::npos) {
                text.replace(at, token.size(), placeholder);
                at += placeholder.size();
            }
        }
        // Scrub any residual drive-letter or UNC path tokens. Paths may contain
        // spaces, so consume until a hard delimiter (quote/newline/end) instead
        // of stopping at the first whitespace character.
        std::string out;
        out.reserve(text.size());
        for (size_t i = 0; i < text.size();) {
            const bool drive = i + 2 < text.size() &&
                               ((text[i] >= 'A' && text[i] <= 'Z') || (text[i] >= 'a' && text[i] <= 'z')) &&
                               text[i + 1] == ':' && (text[i + 2] == '\\' || text[i + 2] == '/');
            const bool unc = i + 1 < text.size() && text[i] == '\\' && text[i + 1] == '\\';
            if (drive || unc) {
                size_t end = i;
                while (end < text.size() && text[end] != '"' && text[end] != '\'' &&
                       text[end] != '\n' && text[end] != '\r' && text[end] != '\t' &&
                       text[end] != '<' && text[end] != '>' && text[end] != '|') {
                    ++end;
                }
                out += "<path>";
                i = end;
            } else {
                out += text[i++];
            }
        }
        return out;
    }

};

std::string safe_provider_label(const std::string& text) {
    if (text == "DirectML" || text == "CPU" || text == "CUDA" || text == "TensorRT" || text == "OpenVINO")
        return text;
    return "provider";
}

// ---------------------------------------------------------------------------
// JSON helpers
// ---------------------------------------------------------------------------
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

std::string jnum(double v) {
    if (!std::isfinite(v)) return "null";
    char buf[64];
    std::snprintf(buf, sizeof(buf), "%.12g", v);
    return buf;
}

std::string jms(double v) {
    if (!std::isfinite(v)) return "null";
    char buf[64];
    std::snprintf(buf, sizeof(buf), "%.9f", v);
    return buf;
}

std::string jbool(bool v) { return v ? "true" : "false"; }

std::string jshape(uint32_t w, uint32_t h) {
    return "[" + std::to_string(h) + "," + std::to_string(w) + "]";
}

std::string jint_shape(const std::vector<int64_t>& dims) {
    std::string out = "[";
    for (size_t i = 0; i < dims.size(); ++i) {
        if (i) out += ",";
        out += std::to_string(dims[i]);
    }
    out += "]";
    return out;
}

bool write_text_file(const fs::path& path, const std::string& text, std::string& error) {
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) {
        error = "could not open output file";
        return false;
    }
    out.write(text.data(), std::streamsize(text.size()));
    out.flush();
    if (!out) {
        error = "write failed";
        return false;
    }
    return true;
}

bool write_binary_file(const fs::path& path, const void* data, size_t bytes, std::string& error) {
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) {
        error = "could not open output file";
        return false;
    }
    if (bytes) out.write(reinterpret_cast<const char*>(data), std::streamsize(bytes));
    out.flush();
    if (!out) {
        error = "write failed";
        return false;
    }
    return true;
}

// ---------------------------------------------------------------------------
// Preflight helpers
// ---------------------------------------------------------------------------
bool require_empty_directory(const fs::path& dir, std::string& error) {
    std::error_code ec;
    if (fs::is_symlink(fs::symlink_status(dir, ec))) {
        error = "OUTPUT_DIR must not be a symbolic link";
        return false;
    }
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

bool parse_order(const std::string& order, std::string& error) {
    if (order.empty() || order.size() > 64) {
        error = "ORDER must have 1..64 characters";
        return false;
    }
    for (char c : order) {
        if (c < '0' || c > '7') {
            error = "ORDER characters must be digits 0..7";
            return false;
        }
    }
    return true;
}

bool inspect_model_file(const fs::path& file, ModelInfo& out, std::string& error) {
    std::error_code ec;
    if (!fs::is_regular_file(file, ec) || ec) {
        error = "ONNX model file is missing or not a regular file";
        return false;
    }
    const auto bytes = fs::file_size(file, ec);
    if (ec) {
        error = "could not size ONNX model file";
        return false;
    }
    out.bytes = static_cast<long long>(bytes);
    char head[2048]{};
    std::ifstream in(file, std::ios::binary);
    if (in) in.read(head, sizeof(head) - 1);
    out.isLfsPointer = std::string(head).find("git-lfs.github.com") != std::string::npos;
    if (out.isLfsPointer) {
        error = "model is a Git LFS pointer, not real weights";
        return false;
    }
    std::string name = path_to_utf8(file.filename());
    for (char& c : name) {
        if (c >= 'A' && c <= 'Z') c = char(c - 'A' + 'a');
    }
    if (name.find("isnet") == std::string::npos || name.find("birefnet") != std::string::npos) {
        error = "model identity must be ISNet (not BiRefNet)";
        return false;
    }
    if (out.bytes != kExpectedModelBytes) {
        error = "unexpected ISNet model size: " + std::to_string(out.bytes) +
                ", expected " + std::to_string(kExpectedModelBytes);
        return false;
    }
    return true;
}

bool parse_input_sidecar(const fs::path& txt, uint32_t& w, uint32_t& h, int& encoded, std::string& error) {
    std::error_code ec;
    if (!fs::exists(txt, ec)) {
        w = kEdge;
        h = kEdge;
        encoded = 0;
        return true;
    }
    if (!fs::is_regular_file(txt, ec) || ec) {
        error = "N.txt sidecar is not a regular file";
        return false;
    }
    const auto bytes = fs::file_size(txt, ec);
    if (ec || bytes > 256) {
        error = "N.txt sidecar is too large or unreadable";
        return false;
    }
    std::ifstream in(txt, std::ios::binary);
    std::string text((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    std::istringstream iss(text);
    long long pw = 0, ph = 0, pe = 0;
    if (!(iss >> pw >> ph >> pe)) {
        error = "N.txt must contain three integers: width height encoded";
        return false;
    }
    std::string extra;
    if (iss >> extra) {
        error = "N.txt must contain exactly three integers: width height encoded";
        return false;
    }
    if (pw < 8 || pw > 1024 || ph < 8 || ph > 1024) {
        error = "N.txt width/height must be in 8..1024";
        return false;
    }
    if (pe != 0 && pe != 1) {
        error = "N.txt encoded must be 0 (linear RGB) or 1 (native sRGB)";
        return false;
    }
    w = uint32_t(pw);
    h = uint32_t(ph);
    encoded = int(pe);
    return true;
}

void compute_working_grid(uint32_t w, uint32_t h, uint32_t& mw, uint32_t& mh) {
    const double scale = std::min(1.0, double(kWorkLongEdge) / double(std::max(w, h)));
    mw = std::max(1u, uint32_t(std::lround(double(w) * scale)));
    mh = std::max(1u, uint32_t(std::lround(double(h) * scale)));
}

bool load_input(int id, const fs::path& inputDir, InputSpec& spec, std::string& error) {
    spec.id = id;
    const std::string base = std::to_string(id);
    const fs::path txt = inputDir / (base + ".txt");
    if (!parse_input_sidecar(txt, spec.width, spec.height, spec.encoded, error)) {
        error = "input " + base + ": " + error;
        return false;
    }
    compute_working_grid(spec.width, spec.height, spec.workingWidth, spec.workingHeight);
    if (spec.workingWidth < 8 || spec.workingHeight < 8) {
        error = "input " + base + ": working mask grid is smaller than 8x8";
        return false;
    }
    const fs::path f32 = inputDir / (base + ".f32");
    std::error_code ec;
    if (!fs::is_regular_file(f32, ec) || ec) {
        error = "input " + base + ": N.f32 file is missing or not a regular file";
        return false;
    }
    const uintmax_t expected_floats = uintmax_t(spec.width) * uintmax_t(spec.height) * 3;
    const auto bytes = fs::file_size(f32, ec);
    if (ec || bytes != expected_floats * 4) {
        error = "input " + base + ": N.f32 size does not match width*height*3 float32";
        return false;
    }
    spec.rgb.resize(size_t(expected_floats));
    std::ifstream in(f32, std::ios::binary);
    if (!in) {
        error = "input " + base + ": could not open N.f32";
        return false;
    }
    in.read(reinterpret_cast<char*>(spec.rgb.data()), std::streamsize(bytes));
    if (!in || in.gcount() != std::streamsize(bytes)) {
        error = "input " + base + ": could not read full N.f32";
        return false;
    }
    for (size_t i = 0; i < spec.rgb.size(); ++i) {
        if (!std::isfinite(spec.rgb[i])) {
            error = "input " + base + ": non-finite input value at element " + std::to_string(i);
            return false;
        }
    }
    return true;
}

EnvFlags read_env_flags() {
    EnvFlags f;
    f.threadsEnvSet = !get_env("CLEARROLL_ORT_THREADS").empty() || !get_env("SPEKTRALAB_ORT_THREADS").empty();
    f.epEnvSet = !get_env("CLEARROLL_ORT_EP").empty() || !get_env("SPEKTRALAB_ORT_EP").empty();
    f.deviceEnvSet = !get_env("CLEARROLL_ORT_DEVICE").empty() || !get_env("SPEKTRALAB_ORT_DEVICE").empty();
    f.retouchCacheDirSet = !get_env("CLEARROLL_RETOUCH_CACHE_DIR").empty();
    f.keepSegmenterSet = !get_env("CLEARROLL_AI_KEEP_SEGMENTER").empty();
    f.segModelEnvSet = !get_env("CLEARROLL_SEGMENTATION_MODEL").empty() ||
                      !get_env("SPEKTRALAB_SEGMENTATION_MODEL").empty();
    f.ortDirEnvSet = !get_env("CLEARROLL_ORT_DIR").empty() || !get_env("SPEKTRALAB_ORT_DIR").empty();
    const std::string opt = get_env("CLEARROLL_ORT_OPT_LEVEL");
    f.optLevelEnvSet = !opt.empty();
    f.optLevelValue = opt;
    f.optLevelValid = opt.empty() || opt == "basic";
    return f;
}

std::string dll_file_version(const fs::path& path) {
    const DWORD size = GetFileVersionInfoSizeW(path.c_str(), nullptr);
    if (size == 0) return {};
    std::vector<BYTE> buffer(size);
    if (!GetFileVersionInfoW(path.c_str(), 0, size, buffer.data())) return {};
    VS_FIXEDFILEINFO* info = nullptr;
    UINT length = 0;
    if (!VerQueryValueW(buffer.data(), L"\\", reinterpret_cast<LPVOID*>(&info), &length) || !info) return {};
    std::ostringstream out;
    out << HIWORD(info->dwFileVersionMS) << "." << LOWORD(info->dwFileVersionMS) << "."
        << HIWORD(info->dwFileVersionLS) << "." << LOWORD(info->dwFileVersionLS);
    return out.str();
}

std::wstring utf8_to_wide(const std::string& text) {
    if (text.empty()) return {};
    const int n = MultiByteToWideChar(CP_UTF8, 0, text.data(), int(text.size()), nullptr, 0);
    if (n <= 0) return {};
    std::wstring out(size_t(n), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, text.data(), int(text.size()), out.data(), n);
    return out;
}

bool module_path_equivalent(HMODULE mod, const fs::path& expected) {
    if (!mod) return false;
    wchar_t buf[32768]{};
    const DWORD n = GetModuleFileNameW(mod, buf, DWORD(std::size(buf)));
    if (n == 0 || n >= std::size(buf)) return false;
    std::error_code ec;
    return fs::equivalent(fs::path(std::wstring(buf, buf + n)), expected, ec) && !ec;
}

bool file_path_equivalent(const fs::path& a, const fs::path& b) {
    std::error_code ec;
    return fs::equivalent(a, b, ec) && !ec;
}

// ---------------------------------------------------------------------------
// Minimal JSON object traversal for ORT profiling data (diagnostic only)
// ---------------------------------------------------------------------------
struct JsonField {
    bool found = false;
    char type = 0;  // 's' string, 'n' number, 'o' object, 'a' array, 'b' bool, 'z' null
    std::string str;
    std::string raw;
    double num = 0.0;
};

size_t json_skip_ws(const std::string& s, size_t i) {
    while (i < s.size() && (s[i] == ' ' || s[i] == '\n' || s[i] == '\r' || s[i] == '\t')) ++i;
    return i;
}

bool json_parse_string(const std::string& s, size_t& i, std::string& out) {
    if (i >= s.size() || s[i] != '"') return false;
    ++i;
    out.clear();
    while (i < s.size()) {
        const char c = s[i++];
        if (c == '"') return true;
        if (c == '\\') {
            if (i >= s.size()) return false;
            const char e = s[i++];
            switch (e) {
                case '"': out += '"'; break;
                case '\\': out += '\\'; break;
                case '/': out += '/'; break;
                case 'b': out += '\b'; break;
                case 'f': out += '\f'; break;
                case 'n': out += '\n'; break;
                case 'r': out += '\r'; break;
                case 't': out += '\t'; break;
                case 'u': {
                    if (i + 4 > s.size()) return false;
                    unsigned code = 0;
                    for (int k = 0; k < 4; ++k) {
                        const char h = s[i++];
                        code <<= 4;
                        if (h >= '0' && h <= '9') code |= unsigned(h - '0');
                        else if (h >= 'a' && h <= 'f') code |= unsigned(h - 'a' + 10);
                        else if (h >= 'A' && h <= 'F') code |= unsigned(h - 'A' + 10);
                        else return false;
                    }
                    if (code < 0x80) out += char(code);
                    else if (code < 0x800) {
                        out += char(0xC0 | (code >> 6));
                        out += char(0x80 | (code & 0x3F));
                    } else {
                        out += char(0xE0 | (code >> 12));
                        out += char(0x80 | ((code >> 6) & 0x3F));
                        out += char(0x80 | (code & 0x3F));
                    }
                    break;
                }
                default: return false;
            }
        } else {
            out += c;
        }
    }
    return false;
}

// Returns index just after the matching close delimiter, or npos.
size_t json_match_container(const std::string& s, size_t start) {
    if (start >= s.size() || (s[start] != '{' && s[start] != '[')) return std::string::npos;
    int depth = 0;
    bool in_string = false;
    for (size_t i = start; i < s.size(); ++i) {
        const char c = s[i];
        if (in_string) {
            if (c == '\\') ++i;
            else if (c == '"') in_string = false;
            continue;
        }
        if (c == '"') { in_string = true; continue; }
        if (c == '{' || c == '[') ++depth;
        else if (c == '}' || c == ']') {
            --depth;
            if (depth == 0) return i + 1;
        }
    }
    return std::string::npos;
}

bool json_top_field(const std::string& obj, const std::string& key, JsonField& out) {
    out = JsonField{};
    size_t i = json_skip_ws(obj, 0);
    if (i >= obj.size() || obj[i] != '{') return false;
    ++i;
    while (i < obj.size()) {
        i = json_skip_ws(obj, i);
        if (i >= obj.size()) return false;
        if (obj[i] == '}') return false;
        if (obj[i] == ',') { ++i; continue; }
        std::string name;
        if (!json_parse_string(obj, i, name)) return false;
        i = json_skip_ws(obj, i);
        if (i >= obj.size() || obj[i] != ':') return false;
        ++i;
        i = json_skip_ws(obj, i);
        if (i >= obj.size()) return false;
        size_t vstart = i;
        char type = 0;
        std::string str;
        double num = 0.0;
        if (obj[i] == '"') {
            type = 's';
            if (!json_parse_string(obj, i, str)) return false;
        } else if (obj[i] == '{' || obj[i] == '[') {
            type = obj[i] == '{' ? 'o' : 'a';
            const size_t end = json_match_container(obj, i);
            if (end == std::string::npos) return false;
            i = end;
        } else if (obj.compare(i, 4, "true") == 0 || obj.compare(i, 4, "null") == 0) {
            type = obj[i] == 't' ? 'b' : 'z';
            i += 4;
        } else if (obj.compare(i, 5, "false") == 0) {
            type = 'b';
            i += 5;
        } else {
            type = 'n';
            size_t end = i;
            while (end < obj.size() && (std::isdigit(static_cast<unsigned char>(obj[end])) || obj[end] == '-' ||
                                        obj[end] == '+' || obj[end] == '.' || obj[end] == 'e' || obj[end] == 'E')) {
                ++end;
            }
            if (end == i) return false;
            num = std::strtod(obj.substr(i, end - i).c_str(), nullptr);
            i = end;
        }
        if (name == key) {
            out.found = true;
            out.type = type;
            out.str = str;
            out.raw = obj.substr(vstart, i - vstart);
            out.num = num;
            return true;
        }
        i = json_skip_ws(obj, i);
        if (i < obj.size() && obj[i] == ',') ++i;
    }
    return false;
}

std::vector<std::string> json_trace_events(const std::string& text, std::string& error) {
    std::vector<std::string> events;
    size_t open = std::string::npos;
    const size_t first = json_skip_ws(text, 0);
    if (first < text.size() && text[first] == '[') {
        open = first;
    } else {
        const size_t pos = text.find("\"traceEvents\"");
        if (pos != std::string::npos) open = text.find('[', pos + 13);
        if (pos == std::string::npos) {
            error = "traceEvents array not found";
            return events;
        }
    }
    if (open == std::string::npos) {
        error = "traceEvents '[' not found";
        return events;
    }
    size_t i = open + 1;
    while (i < text.size()) {
        i = json_skip_ws(text, i);
        if (i >= text.size()) break;
        if (text[i] == ']') return events;
        if (text[i] == ',') { ++i; continue; }
        if (text[i] != '{') {
            error = "unexpected token inside traceEvents";
            return {};
        }
        const size_t end = json_match_container(text, i);
        if (end == std::string::npos) {
            error = "unterminated traceEvents object";
            return {};
        }
        events.push_back(text.substr(i, end - i));
        i = end;
    }
    error = "unterminated traceEvents array";
    return {};
}

bool is_dml_provider(const std::string& p) {
    std::string lower = p;
    for (char& c : lower) c = char(std::tolower(static_cast<unsigned char>(c)));
    return lower.find("dml") != std::string::npos || lower.find("directml") != std::string::npos;
}

bool is_cpu_provider(const std::string& p) {
    std::string lower = p;
    for (char& c : lower) c = char(std::tolower(static_cast<unsigned char>(c)));
    return lower.find("cpu") != std::string::npos;
}

bool is_core_compute_op(const std::string& op) {
    return op == "Conv" || op == "MatMul" || op == "Gemm";
}

void analyze_profile_text(const std::string& text, ProfileAnalysis& a) {
    std::string err;
    const std::vector<std::string> events = json_trace_events(text, err);
    if (!err.empty()) {
        a.parseOk = false;
        a.parseError = err;
        return;
    }
    a.eventCount = static_cast<long long>(events.size());
    std::map<std::string, NodePlacement> placements;
    for (const std::string& ev : events) {
        JsonField cat, name, dur, args;
        json_top_field(ev, "cat", cat);
        json_top_field(ev, "name", name);
        json_top_field(ev, "dur", dur);
        json_top_field(ev, "args", args);
        if (!cat.found || cat.type != 's' || cat.str != "Node") continue;
        ++a.nodeEventCount;
        const std::string event_name =
            (name.found && name.type == 's' && !name.str.empty()) ? name.str : std::string("unnamed");
        std::string op_name;
        std::string node_index;
        JsonField provider;
        if (args.found && args.type == 'o') {
            JsonField p;
            if (json_top_field(args.raw, "provider", p) && p.type == 's') {
                provider = p;
            }
            JsonField op;
            if (json_top_field(args.raw, "op_name", op) && op.type == 's') op_name = op.str;
            JsonField idx;
            if (json_top_field(args.raw, "node_index", idx) && idx.type == 's') node_index = idx.str;
        }
        if (!provider.found || provider.type != 's') {
            JsonField p2;
            if (json_top_field(ev, "provider", p2) && p2.type == 's') provider = p2;
        }
        const std::string prov = provider.found && provider.type == 's' ? provider.str : std::string("unknown");
        // Unique key: never collapse distinct fused nodes that share op_name
        // (e.g. multiple "DmlFusedNode" entries). The key combines the ORT event
        // name, the node_index when present, and op_name; it is stable across
        // repeated executions of the same node within one profile.
        std::string node_key = event_name;
        if (!node_index.empty()) node_key += "#" + node_index;
        node_key += "|" + op_name;
        std::string display_name = event_name;
        const std::string kernel_suffix = "_kernel_time";
        if (display_name.size() > kernel_suffix.size() &&
            display_name.compare(display_name.size() - kernel_suffix.size(), kernel_suffix.size(),
                                 kernel_suffix) == 0) {
            display_name.resize(display_name.size() - kernel_suffix.size());
        }
        if (!node_index.empty()) display_name += "#" + node_index;
        if (display_name.empty()) display_name = op_name.empty() ? std::string("unnamed") : op_name;
        NodePlacement& np = placements[node_key];
        if (np.name.empty()) np.name = display_name;
        if (np.op.empty() || np.op == "unknown") {
            np.op = !op_name.empty() ? op_name : event_name;
        }
        if (np.providers.empty()) np.provider = prov;
        np.providers.insert(prov);
        if (is_dml_provider(prov) &&
            (np.op.rfind("DmlFused", 0) == 0 || event_name.find("DmlFused") != std::string::npos)) {
            np.fused = true;
        }
        ++np.executions;
        if (dur.found && dur.type == 'n') np.durUs += dur.num;
        if (is_dml_provider(prov)) {
            ++a.dmlNodeEvents;
            if (dur.found && dur.type == 'n') a.dmlNodeDurUs += dur.num;
        }
    }
    a.nodes.clear();
    a.nodes.reserve(placements.size());
    for (auto& [key, np] : placements) {
        if (np.providers.size() > 1) {
            a.mixedProviderNodes.push_back(key);
            np.provider = "MIXED";
        } else if (!np.providers.empty()) {
            np.provider = *np.providers.begin();
        }
        a.nodes.push_back(np);
    }
    a.totalNodes = static_cast<long long>(a.nodes.size());
    a.providerCounts.clear();
    for (const NodePlacement& np : a.nodes) {
        if (np.providers.size() == 1) ++a.providerCounts[*np.providers.begin()];
        else if (np.providers.size() > 1) ++a.providerCounts["MIXED"];
        bool dml = false, cpu = false, other = false;
        for (const std::string& p : np.providers) {
            if (is_dml_provider(p)) dml = true;
            else if (is_cpu_provider(p)) cpu = true;
            else other = true;
        }
        if (dml && !cpu && !other) ++a.dmlNodes;
        else if (cpu && !dml && !other) ++a.cpuNodes;
        else if (other && !dml && !cpu) ++a.otherNodes;
        else ++a.otherNodes;  // mixed provider families counted as other too
        const bool literal_compute = is_core_compute_op(np.op);
        // Core compute counts only observable Conv/MatMul/Gemm node events.
        // A DML fused node hides its interior ops: report it explicitly as
        // unknown rather than guessing that it covers core compute ops.
        if (np.fused) {
            ++a.fusedNodes;
            if (dml && !cpu && !other) ++a.dmlFusedNodes;
        }
        if (literal_compute) {
            ++a.literalComputeOpNodes;
            ++a.computeNodes;
            if (dml && !cpu && !other) ++a.dmlComputeNodes;
            else if (cpu && !dml && !other) ++a.cpuComputeNodes;
        }
    }
    a.fusedCoreOpsUnobservable = a.fusedNodes > 0;
    a.dmlExecutionObserved = a.dmlNodeEvents > 0 && a.dmlNodeDurUs > 0.0;
    a.parseOk = true;
}

// ---------------------------------------------------------------------------
// DXGI adapter enumeration (read-only, no device creation)
// ---------------------------------------------------------------------------
std::string luid_string(const LUID& luid) {
    char buf[40];
    std::snprintf(buf, sizeof(buf), "0x%08lx-0x%08lx", static_cast<unsigned long>(luid.HighPart),
                  static_cast<unsigned long>(luid.LowPart));
    return buf;
}

void enumerate_adapters(Report& r) {
    r.adapters.clear();
    r.dxgiOk = false;
    const HRESULT co = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    const bool co_ok = SUCCEEDED(co);
    IDXGIFactory1* factory = nullptr;
    const HRESULT hr = CreateDXGIFactory1(IID_IDXGIFactory1, reinterpret_cast<void**>(&factory));
    if (FAILED(hr) || !factory) {
        r.dxgiError = "CreateDXGIFactory1 failed";
        if (co_ok) CoUninitialize();
        return;
    }
    bool ok = true;
    for (UINT index = 0; index < 32; ++index) {
        IDXGIAdapter1* adapter = nullptr;
        const HRESULT eh = factory->EnumAdapters1(index, &adapter);
        if (eh == DXGI_ERROR_NOT_FOUND) break;
        if (FAILED(eh) || !adapter) {
            ok = false;
            r.dxgiError = "EnumAdapters1 failed";
            break;
        }
        DXGI_ADAPTER_DESC1 desc{};
        if (SUCCEEDED(adapter->GetDesc1(&desc))) {
            AdapterInfo a;
            a.index = int(index);
            a.luidLow = desc.AdapterLuid.LowPart;
            a.luidHigh = desc.AdapterLuid.HighPart;
            a.luid = luid_string(desc.AdapterLuid);
            a.vendorId = desc.VendorId;
            a.deviceId = desc.DeviceId;
            a.description = wide_to_utf8(desc.Description);
            a.dedicatedVideoMemoryBytes = static_cast<unsigned long long>(desc.DedicatedVideoMemory);
            a.sharedSystemMemoryBytes = static_cast<unsigned long long>(desc.SharedSystemMemory);
            a.dedicatedVideoMemoryMiB = double(a.dedicatedVideoMemoryBytes) / (1024.0 * 1024.0);
            a.sharedSystemMemoryMiB = double(a.sharedSystemMemoryBytes) / (1024.0 * 1024.0);
            a.isSoftware = (desc.Flags & DXGI_ADAPTER_FLAG_SOFTWARE) != 0 ||
                           (a.vendorId == 0x1414 && a.deviceId == 0x008c);
            if (a.isSoftware) a.adapterClass = "software";
            else if (a.dedicatedVideoMemoryBytes >= 512ULL * 1024 * 1024) a.adapterClass = "discrete";
            else a.adapterClass = "integrated";
            r.adapters.push_back(a);
        }
        adapter->Release();
    }
    factory->Release();
    r.dxgiOk = ok;
    if (ok) r.dxgiError.clear();
    if (co_ok) CoUninitialize();
}

// ---------------------------------------------------------------------------
// Stats
// ---------------------------------------------------------------------------
double median_of(std::vector<double> values) {
    if (values.empty()) return std::numeric_limits<double>::quiet_NaN();
    std::sort(values.begin(), values.end());
    const size_t n = values.size();
    if (n % 2 == 1) return values[n / 2];
    return 0.5 * (values[n / 2 - 1] + values[n / 2]);
}

double nearest_rank_p95(std::vector<double> values) {
    if (values.empty()) return std::numeric_limits<double>::quiet_NaN();
    std::sort(values.begin(), values.end());
    const size_t n = values.size();
    const size_t rank = size_t(std::ceil(0.95 * double(n)));
    const size_t index = std::min(n - 1, rank == 0 ? 0 : rank - 1);
    return values[index];
}

double max_of(const std::vector<double>& values) {
    if (values.empty()) return std::numeric_limits<double>::quiet_NaN();
    return *std::max_element(values.begin(), values.end());
}

// ---------------------------------------------------------------------------
// Report builder
// ---------------------------------------------------------------------------
void write_env(std::ostream& o, const EnvFlags& e) {
    o << "{\"threadsEnvSet\":" << jbool(e.threadsEnvSet)
      << ",\"epEnvSet\":" << jbool(e.epEnvSet)
      << ",\"deviceEnvSet\":" << jbool(e.deviceEnvSet)
      << ",\"retouchCacheDirSet\":" << jbool(e.retouchCacheDirSet)
      << ",\"optLevelEnvSet\":" << jbool(e.optLevelEnvSet)
      << ",\"optLevelValid\":" << jbool(e.optLevelValid)
      << ",\"optLevelValue\":" << (e.optLevelEnvSet ? jstr(e.optLevelValue) : "null")
      << ",\"keepSegmenterSet\":" << jbool(e.keepSegmenterSet)
      << ",\"segModelEnvSet\":" << jbool(e.segModelEnvSet)
      << ",\"ortDirEnvSet\":" << jbool(e.ortDirEnvSet) << "}";
}

void write_setter(std::ostream& o, const probe_obs::SetterRecord& s) {
    o << "{\"called\":" << jbool(s.called) << ",\"ok\":" << jbool(s.ok) << ",\"value\":" << s.value
      << ",\"error\":" << jstr(s.ok || !s.called ? std::string() : std::string("setter failed")) << "}";
}

void write_option(std::ostream& o, const probe_obs::OptionRecord& s) {
    o << "{\"called\":" << jbool(s.called) << ",\"ok\":" << jbool(s.ok)
      << ",\"error\":" << jstr(s.ok || !s.called ? std::string() : std::string("option call failed")) << "}";
}

std::string report_json(const Report& r, const Redactor& red) {
    std::ostringstream o;
    o << "{\n";
    o << "  \"schema\": " << jstr(r.schema) << ",\n";
    o << "  \"status\": " << jstr(r.status) << ",\n";
    o << "  \"mode\": " << jstr(r.mode) << ",\n";
    o << "  \"ep\": " << jstr(r.ep) << ",\n";
    o << "  \"residency\": \"persistent-session\",\n";
    o << "  \"singleShotUnload\": false,\n";
    o << "  \"order\": " << jstr(r.order) << ",\n";
    o << "  \"processId\": " << r.processId << ",\n";
    o << "  \"startedAtUnixMs\": " << r.startedAtUnixMs << ",\n";
    o << "  \"elapsedToReportMs\": " << jms(double(GetTickCount64() - r.startedAtMs)) << ",\n";
    o << "  \"hardwareConcurrency\": " << r.hardwareConcurrency << ",\n";
    o << "  \"env\": ";
    write_env(o, r.env);
    o << ",\n";
    o << "  \"inputs\": [";
    for (size_t i = 0; i < r.inputs.size(); ++i) {
        const InputSpec& in = r.inputs[i];
        if (i) o << ",";
        o << "\n    {\"id\":" << in.id << ",\"width\":" << in.width << ",\"height\":" << in.height
          << ",\"encoded\":" << in.encoded << ",\"workingWidth\":" << in.workingWidth
          << ",\"workingHeight\":" << in.workingHeight << ",\"elements\":"
          << (static_cast<unsigned long long>(in.width) * in.height * 3ULL) << "}";
    }
    if (!r.inputs.empty()) o << "\n  ";
    o << "],\n";
    o << "  \"runtime\": {\"ortVersion\":" << jstr(r.ortVersion) << ",\"ortApiVersion\":" << r.ortApiVersion
      << ",\"ortApiRequested\":" << r.ortApiRequested << ",\"ortDllBytes\":" << r.ortDllBytes
      << ",\"loadedFromOrtDir\":" << jbool(r.loadedFromOrtDir)
      << ",\"ortModuleVerified\":" << jbool(r.ortModuleVerified)
      << ",\"directmlDllBytes\":" << r.directmlDllBytes
      << ",\"directmlVersion\":" << jstr(r.directmlVersion)
      << ",\"directmlLoaded\":" << jbool(r.directmlLoaded)
      << ",\"directmlFromOrtDir\":" << jbool(r.directmlFromOrtDir) << "},\n";
    o << "  \"model\": {\"kind\":\"isnet\",\"bytes\":" << r.model.bytes
      << ",\"isLfsPointer\":" << jbool(r.model.isLfsPointer) << "},\n";
    o << "  \"build\": {\"compiler\":" << jstr("g++ " + std::string(__VERSION__))
      << ",\"flags\":[\"-O2\",\"-DNDEBUG\"],\"standard\":\"c++20\"},\n";
    o << "  \"session\": {\n";
    o << "    \"opened\":" << jbool(r.opened) << ",\"openMs\":" << jms(r.sessionOpenMs)
      << ",\"releaseMs\":" << jms(r.sessionReleaseMs)
      << ",\"openSuccesses\":" << r.obs.openSuccesses << ",\n";
    o << "    \"epArg\":" << jstr(r.ep) << ",\"epRequestConfig\":" << jstr(r.epRequestConfig)
      << ",\"wantEpResolved\":" << jstr(r.wantEpResolved) << ",\n";
    o << "    \"allowFallback\":" << jbool(r.allowFallback)
      << ",\"requestedDeviceId\":" << r.requestedDeviceId
      << ",\"deviceDefault\":" << jbool(r.deviceDefault) << ",\n";
    o << "    \"provider\":" << jstr(r.provider) << ",";
    o << "\"sessionFallbackOccurred\":" << jbool(r.sessionFallbackOccurred)
      << ",\"autoCpuSelected\":" << jbool(r.autoCpuSelected) << ",\n";
    o << "    \"effectiveIntraThreads\":" << r.obs.threads << ",\n";
    o << "    \"setters\":{\"intraOp\":";
    write_setter(o, r.obs.intra);
    o << ",\"interOp\":";
    write_setter(o, r.obs.inter);
    o << ",\"graphOpt\":";
    write_setter(o, r.obs.graph);
    o << "},\n";
    o << "    \"dmlOptions\":{\"disableMemPattern\":";
    write_option(o, r.obs.disableMemPattern);
    o << ",\"executionSequential\":";
    write_option(o, r.obs.executionSequential);
    o << ",\"appendDml\":";
    write_option(o, r.obs.appendDml);
    o << "},\n";
    o << "    \"strict\":{\"armed\":" << jbool(r.obs.strictNodeNoCpu)
      << ",\"nodeCpuFallbackDisabled\":" << jbool(r.obs.strictConfigSetOk && r.obs.strictConfigReadbackOk &&
                                                 r.obs.strictConfigReadback == "1")
      << ",\"configSetAttempted\":" << jbool(r.obs.strictConfigAttempted)
      << ",\"configSetOk\":" << jbool(r.obs.strictConfigSetOk)
      << ",\"configSetError\":"
      << jstr(r.obs.strictConfigSetError.empty() ? std::string() : std::string("config entry failed"))
      << ",\"configReadbackAttempted\":" << jbool(r.obs.strictConfigReadbackAttempted)
      << ",\"configReadbackOk\":" << jbool(r.obs.strictConfigReadbackOk)
      << ",\"configReadback\":"
      << jstr(r.obs.strictConfigReadback == "1" ? std::string("1")
               : (r.obs.strictConfigReadback.empty() ? std::string() : std::string("unexpected")))
      << "},\n";
    o << "    \"providerAttempts\": [";
    for (size_t i = 0; i < r.obs.providerAttempts.size(); ++i) {
        const auto& a = r.obs.providerAttempts[i];
        if (i) o << ",";
        o << "{\"name\":" << jstr(a.name) << ",\"ok\":" << jbool(a.ok)
          << ",\"detail\":"
          << jstr(a.ok ? safe_provider_label(a.detail) : std::string("provider append failed")) << "}";
    }
    o << "],\n";
    o << "    \"sessionCreates\": [";
    for (size_t i = 0; i < r.obs.sessionCreates.size(); ++i) {
        const auto& s = r.obs.sessionCreates[i];
        if (i) o << ",";
        o << "{\"provider\":" << jstr(s.provider) << ",\"ok\":" << jbool(s.ok)
          << ",\"error\":"
          << jstr(s.ok ? std::string() : std::string("CreateSession failed")) << "}";
    }
    o << "],\n";
    o << "    \"status\":" << jstr(r.sessionStatus) << "\n";
    o << "  },\n";
    o << "  \"timing\": {\"profilingEnabled\":" << jbool(r.profilingEnabled)
      << ",\"validForPerformance\":" << jbool(r.timingValidForPerformance) << "},\n";
    o << "  \"dxgi\": {\"ok\":" << jbool(r.dxgiOk) << ",\"error\":" << jstr(r.dxgiError)
      << ",\"adapterCount\":" << r.adapters.size() << ",\"requestedDeviceId\":" << r.requestedDeviceId
      << ",\"requestedAdapterLuid\":"
      << (r.requestedAdapterLuid.empty() ? "null" : jstr(r.requestedAdapterLuid)) << ",\"adapters\":[";
    for (size_t i = 0; i < r.adapters.size(); ++i) {
        const AdapterInfo& a = r.adapters[i];
        if (i) o << ",";
        o << "\n    {\"index\":" << a.index << ",\"luid\":" << jstr(a.luid) << ",\"luidLow\":" << a.luidLow
          << ",\"luidHigh\":" << a.luidHigh << ",\"vendorId\":" << a.vendorId << ",\"deviceId\":" << a.deviceId
          << ",\"description\":" << jstr(a.description) << ",\"dedicatedVideoMemoryBytes\":"
          << a.dedicatedVideoMemoryBytes << ",\"dedicatedVideoMemoryMiB\":"
          << jnum(a.dedicatedVideoMemoryMiB) << ",\"sharedSystemMemoryBytes\":" << a.sharedSystemMemoryBytes
          << ",\"sharedSystemMemoryMiB\":" << jnum(a.sharedSystemMemoryMiB)
          << ",\"isSoftware\":" << jbool(a.isSoftware) << ",\"adapterClass\":" << jstr(a.adapterClass) << "}";
    }
    if (!r.adapters.empty()) o << "\n  ";
    o << "]},\n";
    double profileRunSyncSumMs = 0.0;
    for (const CallResult& c : r.calls) profileRunSyncSumMs += c.timing.runSyncMs;
    const bool dmlProfileArm =
        (r.ep == "dml") || (r.ep == "auto" && r.provider == "DirectML");
    const double nodeRatio = r.profile.totalNodes > 0
                                 ? double(r.profile.dmlNodes) / double(r.profile.totalNodes)
                                 : 0.0;
    const double computeRatio = r.profile.computeNodes > 0
                                    ? double(r.profile.dmlComputeNodes) / double(r.profile.computeNodes)
                                    : 0.0;
    std::string nodeGateStatus = "not_applicable";
    if (dmlProfileArm && r.profile.enabled) {
        if (r.profile.totalNodes <= 0) nodeGateStatus = "unknown";
        else nodeGateStatus = nodeRatio >= 0.80 ? "passed" : "failed";
    }
    std::string computeGateStatus = "not_applicable";
    if (dmlProfileArm && r.profile.enabled) {
        if (r.profile.computeNodes > 0) computeGateStatus = computeRatio >= 0.90 ? "passed" : "failed";
        else if (r.profile.fusedNodes > 0) computeGateStatus = "unknown_fused";
        else computeGateStatus = "unknown_none";
    }
    const std::string computeObservation = r.profile.computeNodes > 0
                                               ? "observable"
                                               : (r.profile.fusedNodes > 0 ? "unknown_fused" : "none");
    const std::string fusedCorePlacement = r.profile.fusedNodes > 0 ? "unknown" : "none";
    o << "  \"profile\": {\"enabled\":" << jbool(r.profile.enabled)
      << ",\"rawFileWritten\":" << jbool(r.profile.rawFileWritten)
      << ",\"rawFileInsideOutputDir\":" << jbool(r.profile.rawFileInsideOutputDir)
      << ",\"rawFileBytes\":" << r.profile.rawFileBytes
      << ",\"parseOk\":" << jbool(r.profile.parseOk)
      << ",\"parseError\":" << jstr(r.profile.parseError)
      << ",\"eventCount\":" << r.profile.eventCount
      << ",\"nodeEventCount\":" << r.profile.nodeEventCount
      << ",\"totalNodes\":" << r.profile.totalNodes
      << ",\"dmlNodes\":" << r.profile.dmlNodes
      << ",\"cpuNodes\":" << r.profile.cpuNodes
      << ",\"otherNodes\":" << r.profile.otherNodes
      << ",\"dmlNodeRatio\":" << (r.profile.totalNodes > 0
                                      ? jnum(double(r.profile.dmlNodes) / double(r.profile.totalNodes))
                                      : "null")
      << ",\"computeNodes\":" << r.profile.computeNodes
      << ",\"dmlComputeNodes\":" << r.profile.dmlComputeNodes
      << ",\"cpuComputeNodes\":" << r.profile.cpuComputeNodes
      << ",\"fusedNodes\":" << r.profile.fusedNodes
      << ",\"dmlFusedNodes\":" << r.profile.dmlFusedNodes
      << ",\"literalComputeOpNodes\":" << r.profile.literalComputeOpNodes
      << ",\"fusedCoreOpsUnobservable\":" << jbool(r.profile.fusedCoreOpsUnobservable)
      << ",\"computeObservation\":" << jstr(computeObservation)
      << ",\"fusedCorePlacement\":" << jstr(fusedCorePlacement)
      << ",\"dmlComputeRatio\":" << (r.profile.computeNodes > 0 ? jnum(computeRatio) : "null")
      << ",\"nodePlacementGate\":{\"threshold\":0.8,\"ratio\":"
      << (r.profile.totalNodes > 0 ? jnum(nodeRatio) : "null") << ",\"status\":" << jstr(nodeGateStatus) << "}"
      << ",\"computePlacementGate\":{\"threshold\":0.9,\"ratio\":"
      << (r.profile.computeNodes > 0 ? jnum(computeRatio) : "null") << ",\"status\":" << jstr(computeGateStatus) << "}"
      << ",\"dmlNodeEvents\":" << r.profile.dmlNodeEvents
      << ",\"dmlNodeDurUs\":" << jnum(r.profile.dmlNodeDurUs)
      << ",\"dmlNodeDurMs\":" << jnum(r.profile.dmlNodeDurUs / 1000.0)
      << ",\"callRunSyncSumMs\":" << jms(profileRunSyncSumMs)
      << ",\"dmlExecutionObserved\":" << jbool(r.profile.dmlExecutionObserved)
      << ",\"providerCounts\":{";
    {
        bool first = true;
        for (const auto& [prov, cnt] : r.profile.providerCounts) {
            if (!first) o << ",";
            first = false;
            o << jstr(prov) << ":" << cnt;
        }
    }
    o << "}"
      << ",\"mixedProviderNodes\":[";
    for (size_t i = 0; i < r.profile.mixedProviderNodes.size(); ++i) {
        if (i) o << ",";
        o << jstr(r.profile.mixedProviderNodes[i]);
    }
    o << "],\"nodes\":[";
    for (size_t i = 0; i < r.profile.nodes.size(); ++i) {
        const NodePlacement& np = r.profile.nodes[i];
        if (i) o << ",";
        o << "\n    {\"name\":" << jstr(np.name) << ",\"op\":" << jstr(np.op) << ",\"provider\":"
          << jstr(np.provider) << ",\"executions\":" << np.executions << ",\"durUs\":" << jnum(np.durUs) << "}";
    }
    if (!r.profile.nodes.empty()) o << "\n  ";
    o << "]},\n";

    const auto& calls = r.calls;
    std::vector<double> full, warm, allFull, pre, run, norm, mask;
    for (size_t i = 0; i < calls.size(); ++i) {
        const CallResult& c = calls[i];
        full.push_back(c.timing.fullCallMs);
        pre.push_back(c.timing.preprocessMs);
        run.push_back(c.timing.runSyncMs);
        norm.push_back(c.timing.normalizeMs);
        mask.push_back(c.timing.maskSdfMs);
        if (i > 0 && c.runSucceeded) warm.push_back(c.timing.fullCallMs);
        if (c.runSucceeded) allFull.push_back(c.timing.fullCallMs);
    }
    const double firstCall = full.empty() ? std::numeric_limits<double>::quiet_NaN() : full.front();
    const double warmMed = median_of(warm);
    const double warmP95 = nearest_rank_p95(warm);
    const double allMed = median_of(allFull);
    const double allP95 = nearest_rank_p95(allFull);
    const double maxCall = max_of(allFull);
    double totalActive = r.sessionOpenMs;
    for (const CallResult& c : calls) totalActive += c.timing.fullCallMs;
    o << "  \"summary\": {\n";
    o << "    \"callCount\":" << calls.size() << ",\"warmCallCount\":" << warm.size() << ",\n";
    o << "    \"coldSessionCreateMs\":" << jms(r.sessionOpenMs)
      << ",\"firstCallMs\":" << jms(firstCall)
      << ",\"coldPlusFirstMs\":" << jms(r.sessionOpenMs + firstCall) << ",\n";
    o << "    \"warmMedianMs\":" << jms(warmMed) << ",\"warmP95Ms\":" << jms(warmP95)
      << ",\"allMedianMs\":" << jms(allMed) << ",\"allP95Ms\":" << jms(allP95)
      << ",\"maxCallMs\":" << jms(maxCall) << ",\n";
    o << "    \"preprocessMedianMs\":" << jms(median_of(pre))
      << ",\"runSyncMedianMs\":" << jms(median_of(run))
      << ",\"normalizeMedianMs\":" << jms(median_of(norm))
      << ",\"maskSdfMedianMs\":" << jms(median_of(mask)) << ",\n";
    o << "    \"sessionReleaseMs\":" << jms(r.sessionReleaseMs)
      << ",\"totalActiveMs\":" << jms(totalActive)
      << ",\"totalActiveWithReleaseMs\":" << jms(totalActive + r.sessionReleaseMs) << ",\n";
    o << "    \"actualRunSuccesses\":" << r.obs.runSuccesses
      << ",\"actualRunAttempts\":" << r.obs.runAttempts
      << ",\"fallbackAttempts\":" << r.obs.fallbackAttempts
      << ",\"ellipseFallbacks\":" << r.obs.ellipseFallbacks << ",\n";
    o << "    \"processPeakWorkingSetBytesBeforeAnalysis\":" << r.peakWorkingSetBytesBeforeAnalysis
      << ",\"processPeakWorkingSetBytes\":" << r.peakWorkingSetBytes
      << ",\"processCpuMs\":" << jms(r.processCpuMs)
      << ",\"processCpuAfterAnalysisMs\":" << jms(r.processCpuAfterAnalysisMs) << "\n";
    o << "  },\n";
    o << "  \"peakWorkingSetBytesBeforeAnalysis\":" << r.peakWorkingSetBytesBeforeAnalysis
      << ",\"peakWorkingSetBytes\":" << r.peakWorkingSetBytes
      << ",\"processCpuMs\":" << jms(r.processCpuMs)
      << ",\"processCpuAfterAnalysisMs\":" << jms(r.processCpuAfterAnalysisMs) << ",\n";
    o << "  \"selfChecks\": {\"ok\":" << jbool(r.failures.empty()) << ",\"failures\":[";
    for (size_t i = 0; i < r.failures.size(); ++i) {
        if (i) o << ",";
        o << jstr(red.apply(r.failures[i]));
    }
    o << "],\"warnings\":[";
    for (size_t i = 0; i < r.warnings.size(); ++i) {
        if (i) o << ",";
        o << jstr(red.apply(r.warnings[i]));
    }
    o << "]},\n";
    o << "  \"error\": " << jstr(red.apply(r.error)) << ",\n";
    o << "  \"calls\": [";
    for (size_t i = 0; i < calls.size(); ++i) {
        const CallResult& c = calls[i];
        if (i) o << ",";
        o << "\n    {\n";
        o << "      \"position\":" << c.position << ",\"imageId\":" << c.imageId
          << ",\"runSucceeded\":" << jbool(c.runSucceeded) << ",\n";
        o << "      \"providerBefore\":" << jstr(c.providerBefore)
          << ",\"providerAfterRun\":" << jstr(c.providerAfterRun)
          << ",\"providerAfterCall\":" << jstr(c.providerAfterCall)
          << ",\"midRunFallbackOccurred\":" << jbool(c.midRunFallbackOccurred) << ",\n";
        o << "      \"runAttemptsDelta\":" << c.runAttemptsDelta
          << ",\"runSuccessesDelta\":" << c.runSuccessesDelta
          << ",\"actualRunSuccessesTotal\":" << c.actualRunSuccessesTotal
          << ",\"fallbackAttemptsDelta\":" << c.fallbackAttemptsDelta
          << ",\"bufferReused\":" << jbool(c.bufferReused)
          << ",\"ellipseSubstituted\":" << jbool(c.ellipseSubstituted)
          << ",\"ellipseFallbacksTotal\":" << c.ellipseFallbacksTotal << ",\n";
        o << "      \"runAttempts\": [";
        for (size_t k = 0; k < c.runAttempts.size(); ++k) {
            if (k) o << ",";
            o << "{\"providerBefore\":" << jstr(c.runAttempts[k].providerBefore)
              << ",\"success\":" << jbool(c.runAttempts[k].success)
              << ",\"bufferReused\":" << jbool(c.runAttempts[k].reusedOutput) << "}";
        }
        o << "],\n";
        o << "      \"timing\": {\"preprocessMs\":" << jms(c.timing.preprocessMs)
          << ",\"runSyncMs\":" << jms(c.timing.runSyncMs)
          << ",\"normalizeMs\":" << jms(c.timing.normalizeMs)
          << ",\"maskSdfMs\":" << jms(c.timing.maskSdfMs)
          << ",\"stageSumMs\":" << jms(c.timing.stageSumMs)
          << ",\"gapMs\":" << jms(c.timing.gapMs)
          << ",\"fullCallMs\":" << jms(c.timing.fullCallMs)
          << ",\"elapsedSinceSessionOpenMs\":" << jms(c.timing.elapsedSinceSessionOpenMs)
          << ",\"callCpuMs\":" << jms(c.timing.callCpuMs)
          << ",\"workingSetBytes\":" << c.timing.workingSetBytes << "},\n";
        o << "      \"rawShape\":" << jint_shape(c.rawShape)
          << ",\"rawMin\":" << jnum(double(c.rawMin)) << ",\"rawMax\":" << jnum(double(c.rawMax)) << ",\n";
        double pmin = std::numeric_limits<double>::quiet_NaN();
        double pmax = std::numeric_limits<double>::quiet_NaN();
        long long pfg = 0;
        if (!c.prob.empty()) {
            pmin = pmax = c.prob[0];
            for (float v : c.prob) {
                if (double(v) < pmin) pmin = v;
                if (double(v) > pmax) pmax = v;
                if (v >= 0.5f) ++pfg;
            }
        }
        o << "      \"probShape\":[1024,1024],\"probMin\":" << jnum(pmin) << ",\"probMax\":" << jnum(pmax)
          << ",\"probForegroundFraction\":"
          << (c.prob.empty() ? "null" : jnum(double(pfg) / double(c.prob.size()))) << ",\n";
        long long mfg = 0;
        for (uint8_t v : c.mask) mfg += v;
        o << "      \"maskShape\":" << jshape(c.maskW, c.maskH) << ",\"maskForegroundPixels\":" << mfg
          << ",\"maskSource\":" << jstr(c.maskSource) << ",\n";
        long long spos = 0, sneg = 0;
        double smin = std::numeric_limits<double>::quiet_NaN();
        double smax = std::numeric_limits<double>::quiet_NaN();
        if (!c.sdf.empty()) {
            smin = smax = c.sdf[0];
            for (float v : c.sdf) {
                if (double(v) < smin) smin = v;
                if (double(v) > smax) smax = v;
                if (v > 0.0f) ++spos;
                else if (v < 0.0f) ++sneg;
            }
        }
        o << "      \"sdfShape\":" << jshape(c.sdfW, c.sdfH) << ",\"sdfPositivePixels\":" << spos
          << ",\"sdfNegativePixels\":" << sneg << ",\"sdfMin\":" << jnum(smin) << ",\"sdfMax\":" << jnum(smax)
          << ",\"finalMaskFromSdfSign\":true,\n";
        o << "      \"outputs\": {";
        o << "\"prob\":{\"suffix\":\".prob\",\"dtype\":\"float32\",\"shape\":[1024,1024],\"layout\":\"row-major\"},";
        o << "\"mask\":{\"suffix\":\".mask\",\"dtype\":\"uint8\",\"values\":[0,1],\"shape\":"
          << jshape(c.maskW, c.maskH)
          << ",\"layout\":\"row-major\",\"meaning\":\"product smooth>=0.5f threshold before morphology\"},";
        o << "\"sdf\":{\"suffix\":\".sdf\",\"dtype\":\"float32\",\"shape\":" << jshape(c.sdfW, c.sdfH)
          << ",\"layout\":\"row-major\",\"meaning\":\"product signed distance normalised by 1/min(mw,mh); "
             "positive inside final subject mask; final mask = sdf > 0\"}}\n";
        o << "    }";
    }
    if (!calls.empty()) o << "\n  ";
    o << "]\n}\n";
    return o.str();
}

void compute_requested_adapter_luid(Report& r) {
    r.requestedAdapterLuid.clear();
    if (r.requestedDeviceId >= 0 && size_t(r.requestedDeviceId) < r.adapters.size())
        r.requestedAdapterLuid = r.adapters[size_t(r.requestedDeviceId)].luid;
}

}  // namespace

int main() {
    const auto args = command_args();
    Report rep;
    rep.processId = GetCurrentProcessId();
    rep.startedAtUnixMs = unix_ms_now();
    rep.startedAtMs = static_cast<long long>(GetTickCount64());
    rep.hardwareConcurrency = std::thread::hardware_concurrency();

    if (args.size() != 8) {
        std::fprintf(stderr, "probe: usage: probe.exe ORT_DIR MODEL INPUT_DIR NEW_OUTPUT_DIR ORDER EP MODE\n");
        return 2;
    }
    const std::string ortArg = args[1];
    const std::string modelArg = args[2];
    const std::string inputArg = args[3];
    const std::string outputArg = args[4];
    const std::string orderArg = args[5];
    const std::string epArg = args[6];
    const std::string modeArg = args[7];

    Redactor red;
    red.add_path_tokens(ortArg, "<ort_dir>");
    red.add_path_tokens(modelArg, "<model>");
    red.add_path_tokens(inputArg, "<input_dir>");
    red.add_path_tokens(outputArg, "<output_dir>");
    {
        std::error_code ec;
        const fs::path mp = path_from_utf8(modelArg);
        const std::string base = path_to_utf8(mp.filename());
        if (base.size() >= 3) red.tokens.emplace_back(base, "<model_file>");
        std::sort(red.tokens.begin(), red.tokens.end(), [](const auto& a, const auto& b) {
            return a.first.size() > b.first.size();
        });
    }

    rep.ep = epArg;
    rep.mode = modeArg;
    rep.order = orderArg;
    rep.env = read_env_flags();

    const fs::path ortDir = path_from_utf8(ortArg);
    const fs::path modelPath = path_from_utf8(modelArg);
    const fs::path inputDir = path_from_utf8(inputArg);
    const fs::path outputDir = path_from_utf8(outputArg);

    auto finish_failed_early = [&](int code, const std::string& error) -> int {
        rep.status = "failed";
        rep.error = red.apply(error);
        rep.failures.push_back(rep.error);
        std::string write_err;
        const std::string text = report_json(rep, red);
        if (!write_text_file(outputDir / "report.json", text, write_err)) {
            std::fprintf(stderr, "probe: could not write report: %s\n", red.apply(write_err).c_str());
            return 4;
        }
        std::fprintf(stderr, "probe: %s\n", rep.error.c_str());
        return code;
    };

    // Output directory first: if it is not a fresh empty directory we cannot
    // write any evidence there, so exit without touching anything.
    {
        std::string err;
        if (!require_empty_directory(outputDir, err)) {
            std::fprintf(stderr, "probe: %s\n", red.apply(err).c_str());
            return 2;
        }
    }

    auto preflight_fail = [&](const std::string& error) -> int {
        return finish_failed_early(2, error);
    };

    if (!parse_order(orderArg, rep.error)) return preflight_fail(rep.error);
    if (epArg != "cpu" && epArg != "dml" && epArg != "auto")
        return preflight_fail("EP must be cpu, dml or auto");
    if (modeArg != "measure" && modeArg != "profile" && modeArg != "strict" && modeArg != "invalid")
        return preflight_fail("MODE must be measure, profile, strict or invalid");
    if (modeArg == "invalid" && epArg != "dml")
        return preflight_fail("MODE invalid requires EP=dml (device 15 fallback validation)");
    if (modeArg == "strict" && epArg != "dml")
        return preflight_fail("MODE strict requires EP=dml (whole-session and node CPU fallback disabled)");
    if (rep.env.threadsEnvSet) return preflight_fail("thread env override set; probe does not set threads");
    if (rep.env.epEnvSet) return preflight_fail("EP env override set; probe does not set EP via env");
    if (rep.env.deviceEnvSet) return preflight_fail("device env override set; probe does not set device via env");
    if (rep.env.retouchCacheDirSet)
        return preflight_fail("CLEARROLL_RETOUCH_CACHE_DIR must be unset/empty (prediction cache disabled)");
    if (!rep.env.optLevelValid)
        return preflight_fail("CLEARROLL_ORT_OPT_LEVEL must be unset/empty or basic");
    if (rep.env.keepSegmenterSet)
        return preflight_fail("CLEARROLL_AI_KEEP_SEGMENTER must be unset (probe uses its own session)");

    // Read-only dependency directory: onnxruntime.dll + DirectML.dll only.
    {
        std::error_code ec;
        if (!fs::is_directory(ortDir, ec) || ec) return preflight_fail("ORT_DIR must be an existing directory");
        const fs::path ortDll = ortDir / "onnxruntime.dll";
        const fs::path dmlDll = ortDir / "DirectML.dll";
        if (!fs::is_regular_file(ortDll, ec) || ec) return preflight_fail("ORT_DIR/onnxruntime.dll is missing");
        if (!fs::is_regular_file(dmlDll, ec) || ec) return preflight_fail("ORT_DIR/DirectML.dll is missing");
        rep.ortDllBytes = static_cast<long long>(fs::file_size(ortDll, ec));
        if (ec) return preflight_fail("could not size onnxruntime.dll");
        rep.directmlDllBytes = static_cast<long long>(fs::file_size(dmlDll, ec));
        if (ec) return preflight_fail("could not size DirectML.dll");
        rep.directmlVersion = dll_file_version(dmlDll);
    }
    if (!inspect_model_file(modelPath, rep.model, rep.error)) return preflight_fail(rep.error);

    {
        std::error_code ec;
        if (!fs::is_directory(inputDir, ec) || ec) return preflight_fail("INPUT_DIR must be an existing directory");
    }

    // Load every referenced synthetic input (rejecting bad sidecars, sizes,
    // non-finite values) before touching ORT or the model.
    {
        std::vector<int> referenced;
        for (char c : orderArg) {
            const int id = c - '0';
            if (std::find(referenced.begin(), referenced.end(), id) == referenced.end()) referenced.push_back(id);
        }
        std::sort(referenced.begin(), referenced.end());
        std::map<int, InputSpec> loaded;
        for (int id : referenced) {
            InputSpec spec;
            std::string err;
            if (!load_input(id, inputDir, spec, err)) return preflight_fail(err);
            loaded.emplace(id, std::move(spec));
        }
        for (int id : referenced) rep.inputs.push_back(loaded.at(id));
    }

    // Run.
    spkhost::ai::OrtSessionWrapper session;
    probe_obs::begin_session();
    if (modeArg == "strict") probe_obs::arm_strict_node_no_cpu();
    if (modeArg == "profile" || modeArg == "strict") {
        std::error_code ec;
        const fs::path profileDir = outputDir / "profile";
        if (!fs::create_directory(profileDir, ec) || ec) {
            return preflight_fail("could not create profile subdirectory inside fresh output directory");
        }
        const fs::path prefix = profileDir / "ort_profile";
        probe_obs::arm_profiling(prefix.wstring());
        rep.profilingEnabled = true;
        rep.timingValidForPerformance = false;
    }

    spkhost::ai::OrtSessionConfig cfg;
    cfg.model_path = modelArg;
    cfg.resources_dir = "";
    cfg.runtime_dir = ortArg;
    cfg.intra_threads = 0;
    cfg.log_tag = "clearroll-dml-probe";
    if (epArg == "auto") {
        cfg.ep_request = "";
        cfg.device_id = -1;
        cfg.allow_fallback = true;
        rep.epRequestConfig = "";
        rep.allowFallback = true;
        rep.deviceDefault = true;
    } else if (epArg == "cpu") {
        cfg.ep_request = "cpu";
        cfg.device_id = -1;
        cfg.allow_fallback = false;
        rep.epRequestConfig = "cpu";
        rep.allowFallback = false;
        rep.deviceDefault = true;
    } else {  // dml
        cfg.ep_request = "dml";
        rep.epRequestConfig = "dml";
        cfg.device_id = modeArg == "invalid" ? 15 : -1;
        cfg.allow_fallback = modeArg == "invalid";
        rep.allowFallback = cfg.allow_fallback;
        rep.deviceDefault = cfg.device_id < 0;
    }

    std::string openError;
    const auto openStart = Clock::now();
    const bool opened = session.open(cfg, openError);
    rep.sessionOpenMs = since_ms(openStart);
    rep.opened = opened;

    auto snapshot = probe_obs::state();
    rep.obs = snapshot;
    rep.provider = opened ? session.provider() : std::string();
    rep.sessionStatus = opened ? ("ready (" + safe_provider_label(rep.provider) + ")")
                               : std::string("open failed");
    rep.wantEpResolved = snapshot.wantEp.empty() ? std::string() : snapshot.wantEp;
    rep.requestedDeviceId = snapshot.openRecorded ? snapshot.deviceId : (modeArg == "invalid" ? 15 : 0);
    rep.allowFallback = snapshot.openRecorded ? snapshot.allowFallback : rep.allowFallback;
    rep.deviceDefault = rep.requestedDeviceId == 0;

    {
        const auto info = spkhost::ai::OrtDllLoader::instance().info();
        rep.ortVersion = info.version;
        rep.ortApiVersion = ORT_API_VERSION;
        rep.loadedFromOrtDir = info.loaded && !info.path.empty() && file_path_equivalent(path_from_utf8(info.path), ortDir / "onnxruntime.dll");
        const OrtApi* apiPtr = spkhost::ai::OrtDllLoader::instance().api();
        HMODULE ortMod = nullptr;
        if (apiPtr && GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS |
                                             GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                                         reinterpret_cast<LPCWSTR>(reinterpret_cast<const void*>(apiPtr)), &ortMod)) {
            rep.ortModuleVerified = module_path_equivalent(ortMod, ortDir / "onnxruntime.dll");
        }
        if (!rep.ortModuleVerified) {
            HMODULE fallbackMod = GetModuleHandleW(L"onnxruntime.dll");
            rep.ortModuleVerified = module_path_equivalent(fallbackMod, ortDir / "onnxruntime.dll");
        }
        HMODULE dmlMod = GetModuleHandleW(L"DirectML.dll");
        rep.directmlLoaded = dmlMod != nullptr;
        rep.directmlFromOrtDir = dmlMod && module_path_equivalent(dmlMod, ortDir / "DirectML.dll");
    }

    auto write_outputs_and_report = [&](int exitCode, const std::string& error) -> int {
        rep.error = error.empty() ? rep.error : red.apply(error);
        rep.status = exitCode == 0 && rep.failures.empty() ? "ok" : "failed";
        if (!rep.error.empty() && !rep.failures.empty()) {
            // keep error separate from self-check failure list
        } else if (!rep.error.empty() && rep.failures.empty()) {
            rep.failures.push_back(rep.error);
        }
        // Write call outputs after timing. Only successful calls have arrays.
        for (const CallResult& c : rep.calls) {
            if (!c.runSucceeded) continue;
            std::string werr;
            const std::string stem = std::to_string(c.position);
            if (!write_binary_file(outputDir / (stem + ".prob"), c.prob.data(),
                                   c.prob.size() * sizeof(float), werr) ||
                !write_binary_file(outputDir / (stem + ".mask"), c.mask.data(), c.mask.size(), werr) ||
                !write_binary_file(outputDir / (stem + ".sdf"), c.sdf.data(), c.sdf.size() * sizeof(float), werr)) {
                rep.status = "failed";
                rep.error = red.apply("output write failed: " + werr);
                rep.failures.push_back(rep.error);
                std::string rerr;
                write_text_file(outputDir / "report.json", report_json(rep, red), rerr);
                std::fprintf(stderr, "probe: %s\n", rep.error.c_str());
                return 4;
            }
        }
        std::string werr;
        if (!write_text_file(outputDir / "report.json", report_json(rep, red), werr)) {
            std::fprintf(stderr, "probe: could not write report: %s\n", red.apply(werr).c_str());
            return 4;
        }
        if (exitCode != 0) {
            const std::string why = !rep.error.empty() ? rep.error
                                   : (!rep.failures.empty() ? rep.failures.front() : std::string("failed"));
            std::fprintf(stderr, "probe: %s\n", why.c_str());
        }
        return exitCode;
    };

    if (!opened) {
        rep.sessionReleaseMs = 0.0;
        rep.sessionStatus = "open failed";
        rep.error = "session open failed";
        return write_outputs_and_report(3, rep.error);
    }

    // Identity guards.
    {
        std::string why;
        if (!rep.ortVersion.empty() && rep.ortVersion != "1.24.4")
            why = "ORT version mismatch: expected 1.24.4";
        else if (rep.ortVersion.empty())
            why = "ORT version string unavailable";
        else if (!rep.loadedFromOrtDir || !rep.ortModuleVerified)
            why = "loaded onnxruntime.dll is not ORT_DIR/onnxruntime.dll";
        else if (rep.provider == "DirectML" && !rep.directmlLoaded)
            why = "DirectML.dll is not loaded for DirectML session";
        else if (rep.provider == "DirectML" && !rep.directmlFromOrtDir)
            why = "loaded DirectML.dll is not ORT_DIR/DirectML.dll";
        else if (rep.provider == "DirectML" && rep.directmlVersion.rfind("1.15.4", 0) != 0)
            why = "DirectML version mismatch: expected 1.15.4";
        if (!why.empty()) {
            rep.sessionReleaseMs = 0.0;
            session.release();
            return write_outputs_and_report(3, why);
        }
    }
    if (!snapshot.intra.called || !snapshot.intra.ok || snapshot.inter.value != 1 || !snapshot.inter.ok ||
        !snapshot.graph.called || !snapshot.graph.ok || snapshot.graph.value != int(ORT_ENABLE_BASIC)) {
        session.release();
        return write_outputs_and_report(1, "session options setter observation failed");
    }
    if (snapshot.threads <= 0 || snapshot.threads != int(rep.hardwareConcurrency)) {
        // Product default threads = hardware_concurrency (env overrides rejected above).
        rep.warnings.push_back("effective intra threads differ from hardwareConcurrency");
    }
    rep.provider = session.provider();
    rep.obs = snapshot;
    rep.provider = session.provider();
    rep.obs.provider = rep.provider;

    const bool expectDml = (epArg == "dml");
    if (modeArg == "invalid") {
        if (rep.provider != "CPU") {
            rep.failures.push_back("invalid device fallback did not end on CPU provider");
            session.release();
            return write_outputs_and_report(1, "invalid device 15 did not fall back to CPU");
        }
        rep.sessionFallbackOccurred = true;
        if (snapshot.appendDml.ok) rep.failures.push_back("invalid device 15 append unexpectedly succeeded");
        if (snapshot.providerAttempts.empty()) rep.failures.push_back("provider attempt not observed");
    } else if (expectDml) {
        if (rep.provider != "DirectML") {
            rep.failures.push_back("DML arm opened non-DirectML provider");
            session.release();
            return write_outputs_and_report(1, "DML arm provider is not DirectML");
        }
    } else if (epArg == "cpu") {
        if (rep.provider != "CPU") {
            rep.failures.push_back("CPU arm opened non-CPU provider");
            session.release();
            return write_outputs_and_report(1, "CPU arm provider is not CPU");
        }
    } else {
        // auto follows product default: record the actual provider choice.
        if (rep.provider == "CPU") rep.autoCpuSelected = true;
        else if (rep.provider == "DirectML") rep.autoCpuSelected = false;
        else rep.failures.push_back("auto arm opened unexpected provider");
    }
    if (modeArg == "strict") {
        if (!snapshot.strictConfigAttempted || !snapshot.strictConfigSetOk ||
            !snapshot.strictConfigReadbackAttempted || !snapshot.strictConfigReadbackOk ||
            snapshot.strictConfigReadback != "1") {
            rep.failures.push_back("strict session.disable_cpu_ep_fallback=1 not confirmed");
        }
    }

    // Run calls in ORDER through the product pipeline pieces on the same session.
    std::map<int, InputSpec> byId;
    for (const InputSpec& in : rep.inputs) byId.emplace(in.id, in);
    std::string runError;
    int exitCode = 0;

    for (size_t pos = 0; pos < orderArg.size(); ++pos) {
        const int id = orderArg[pos] - '0';
        const InputSpec& in = byId.at(id);
        CallResult call;
        call.position = int(pos);
        call.imageId = id;
        call.providerBefore = session.provider();
        call.timing.workingSetBytes = 0;

        const auto callStart = Clock::now();
        const auto obsBefore = probe_obs::state();
        const long long runsBefore = obsBefore.runs.size();
        const long long runAttemptsBefore = obsBefore.runAttempts;
        const long long runSuccessesBefore = obsBefore.runSuccesses;
        const long long fallbackBefore = obsBefore.fallbackAttempts;
        const long long ellipseBefore = obsBefore.ellipseFallbacks;
        const auto cpuBefore = process_cpu_ms();

        // 1) preprocess (product to_square_input, exact ISNet preprocessing)
        std::vector<float> prepared;
        std::string stageError;
        const auto preStart = Clock::now();
        const bool preOk = spkhost::probe_to_square_input(in.rgb.data(), in.width, in.height,
                                                          in.encoded != 0, modelArg, prepared);
        const auto preEnd = Clock::now();
        call.timing.preprocessMs = diff_ms(preStart, preEnd);
        if (!preOk || prepared.size() != size_t(kEdge) * kEdge * 3) {
            call.runSucceeded = false;
            call.timing.fullCallMs = diff_ms(callStart, Clock::now());
            call.timing.stageSumMs = call.timing.preprocessMs;
            rep.calls.push_back(std::move(call));
            runError = "product to_square_input failed";
            exitCode = 3;
            break;
        }

        // 2) encapsulated inference: wrapper Run incl tensor creation, H2D,
        //    DML/CPU execution, sync copy to host, finite-output check.
        const int64_t dims[4] = {1, 3, kEdge, kEdge};
        std::vector<float> raw;
        std::vector<int64_t> rawDims;
        const auto runStart = Clock::now();
        const bool runOk = session.run_single_float(prepared.data(), prepared.size(), dims, 4, raw, &rawDims,
                                                    stageError);
        const auto runEnd = Clock::now();
        call.timing.runSyncMs = diff_ms(runStart, runEnd);
        call.runSucceeded = runOk;
        call.providerAfterRun = session.provider();
        call.providerAfterCall = call.providerAfterRun;
        call.rawShape = rawDims;
        if (!raw.empty()) {
            call.rawMin = call.rawMax = raw[0];
            for (float v : raw) {
                if (v < call.rawMin) call.rawMin = v;
                if (v > call.rawMax) call.rawMax = v;
            }
        }
        {
            const auto obsAfterRun = probe_obs::state();
            call.runAttemptsDelta = obsAfterRun.runAttempts - runAttemptsBefore;
            call.runSuccessesDelta = obsAfterRun.runSuccesses - runSuccessesBefore;
            call.actualRunSuccessesTotal = obsAfterRun.runSuccesses;
            call.fallbackAttemptsDelta = obsAfterRun.fallbackAttempts - fallbackBefore;
            call.midRunFallbackOccurred = call.providerBefore != call.providerAfterRun ||
                                          call.fallbackAttemptsDelta > 0;
            for (size_t k = size_t(runsBefore); k < obsAfterRun.runs.size(); ++k) {
                RunAttemptObs obs;
                obs.providerBefore = obsAfterRun.runs[k].providerBefore;
                obs.reusedOutput = obsAfterRun.runs[k].reusedOutput;
                obs.success = obsAfterRun.runs[k].success;
                if (obs.success) call.bufferReused = obs.reusedOutput;
                call.runAttempts.push_back(std::move(obs));
            }
        }
        if (!runOk) {
            call.timing.fullCallMs = diff_ms(callStart, Clock::now());
            call.timing.stageSumMs = call.timing.preprocessMs + call.timing.runSyncMs;
            call.timing.gapMs = call.timing.fullCallMs - call.timing.stageSumMs;
            call.timing.elapsedSinceSessionOpenMs = since_ms(openStart);
            call.timing.callCpuMs = process_cpu_ms() - cpuBefore;
            call.timing.workingSetBytes = current_working_set_bytes();
            rep.calls.push_back(std::move(call));
            runError = "run failed";
            exitCode = 3;
            break;
        }

        // 3) product normalize_probability (ISNet minmax, use_sigmoid=false)
        std::vector<float> probability;
        const auto normStart = Clock::now();
        const bool normOk = spkhost::probe_normalize_probability(raw, kEdge, false, probability, stageError);
        const auto normEnd = Clock::now();
        call.timing.normalizeMs = diff_ms(normStart, normEnd);
        if (!normOk || probability.size() != size_t(kEdge) * kEdge) {
            call.runSucceeded = false;
            call.timing.fullCallMs = diff_ms(callStart, Clock::now());
            call.timing.stageSumMs =
                call.timing.preprocessMs + call.timing.runSyncMs + call.timing.normalizeMs;
            call.timing.gapMs = call.timing.fullCallMs - call.timing.stageSumMs;
            call.timing.elapsedSinceSessionOpenMs = since_ms(openStart);
            call.timing.callCpuMs = process_cpu_ms() - cpuBefore;
            call.timing.workingSetBytes = current_working_set_bytes();
            rep.calls.push_back(std::move(call));
            runError = "product normalize_probability failed";
            exitCode = 3;
            break;
        }

        // 4) product subject_mask_from_probability (resample to working grid,
        //    3x3 smooth, threshold capture pre-morphology, morphology, CC, hole fill, Chamfer SDF)
        probe_obs::begin_mask_capture();
        const auto maskStart = Clock::now();
        SubjectMask sdf = spkhost::subject_mask_from_probability(probability, kEdge, kEdge,
                                                                 in.workingWidth, in.workingHeight);
        const auto maskEnd = Clock::now();
        const auto callEnd = Clock::now();
        call.timing.maskSdfMs = diff_ms(maskStart, maskEnd);
        probe_obs::take_captured_mask(call.mask, call.maskW, call.maskH);
        call.prob = std::move(probability);
        call.sdf = std::move(sdf.sdf);
        call.sdfW = sdf.w;
        call.sdfH = sdf.h;
        call.providerAfterCall = session.provider();
        call.timing.fullCallMs = diff_ms(callStart, callEnd);
        call.timing.stageSumMs = call.timing.preprocessMs + call.timing.runSyncMs +
                                 call.timing.normalizeMs + call.timing.maskSdfMs;
        call.timing.gapMs = call.timing.fullCallMs - call.timing.stageSumMs;
        call.timing.elapsedSinceSessionOpenMs = diff_ms(openStart, callEnd);
        call.timing.callCpuMs = process_cpu_ms() - cpuBefore;
        call.timing.workingSetBytes = current_working_set_bytes();
        {
            const auto obsAfter = probe_obs::state();
            call.ellipseFallbacksTotal = obsAfter.ellipseFallbacks;
            call.ellipseSubstituted = obsAfter.ellipseFallbacks > ellipseBefore;
        }
        rep.calls.push_back(std::move(call));
    }

    // Release the session once after the timed series (persistent-session
    // residency: no per-call unload between images).
    const auto relStart = Clock::now();
    session.release();
    rep.sessionReleaseMs = since_ms(relStart);
    rep.peakWorkingSetBytesBeforeAnalysis = peak_working_set_bytes();
    rep.processCpuMs = process_cpu_ms();

    // Collect observer snapshot after release (profile end state included).
    {
        const auto after = probe_obs::state();
        // Preserve session-time observation fields; update post-release ones.
        rep.obs.strictNodeNoCpu = after.strictNodeNoCpu;
        rep.obs.strictConfigAttempted = after.strictConfigAttempted;
        rep.obs.strictConfigSetOk = after.strictConfigSetOk;
        rep.obs.strictConfigSetError = after.strictConfigSetError;
        rep.obs.strictConfigReadbackAttempted = after.strictConfigReadbackAttempted;
        rep.obs.strictConfigReadbackOk = after.strictConfigReadbackOk;
        rep.obs.strictConfigReadback = after.strictConfigReadback;
        rep.obs.ellipseFallbacks = after.ellipseFallbacks;
        rep.obs.runSuccesses = after.runSuccesses;
        rep.obs.runAttempts = after.runAttempts;
        rep.obs.fallbackAttempts = after.fallbackAttempts;
        rep.obs.runs = after.runs;
    }

    // Profile raw file: only inside the synthetic output directory, never
    // reported as a path. Parse diagnostic events after timing.
    if (modeArg == "profile" || modeArg == "strict") {
        rep.profile.enabled = true;
        const auto after = probe_obs::state();
        rep.profile.rawFileWritten = after.profileEndOk && !after.profilePathInternal.empty();
        if (after.profileEnableError.size() || after.profileEndError.size()) {
            // Never echo external ORT error text; use a fixed probe-authored label.
            rep.profile.parseError = "profiling failed";
        }
        if (rep.profile.rawFileWritten) {
            std::error_code ec;
            fs::path rawPath = path_from_utf8(after.profilePathInternal);
            if (rawPath.is_relative()) rawPath = fs::absolute(rawPath, ec);
            const fs::path rawWeak = fs::weakly_canonical(rawPath, ec);
            const fs::path outWeak = fs::weakly_canonical(outputDir, ec);
            if (!ec) {
                const std::string rawStr = path_to_utf8(rawWeak);
                const std::string outStr = path_to_utf8(outWeak);
                rep.profile.rawFileInsideOutputDir =
                    rawStr == outStr || (rawStr.size() > outStr.size() && rawStr.compare(0, outStr.size(), outStr) == 0 &&
                                         (rawStr[outStr.size()] == '\\' || rawStr[outStr.size()] == '/'));
            }
            const auto size = fs::file_size(rawPath, ec);
            if (!ec) rep.profile.rawFileBytes = static_cast<long long>(size);
            if (rep.profile.rawFileInsideOutputDir && !ec) {
                std::ifstream in(rawPath, std::ios::binary);
                if (in) {
                    std::string text((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
                    analyze_profile_text(text, rep.profile);
                    if (!rep.profile.parseOk && rep.profile.parseError.empty())
                        rep.profile.parseError = "profile parse failed";
                } else {
                    rep.profile.parseOk = false;
                    rep.profile.parseError = "could not open raw profile file";
                }
            } else if (!rep.profile.rawFileInsideOutputDir) {
                rep.profile.parseOk = false;
                rep.profile.parseError = "profile file escaped output directory";
            }
        } else if (rep.profile.parseError.empty()) {
            rep.profile.parseOk = false;
            rep.profile.parseError = "profile file was not written";
        }
    }
    enumerate_adapters(rep);
    compute_requested_adapter_luid(rep);
    rep.peakWorkingSetBytes = peak_working_set_bytes();
    rep.processCpuAfterAnalysisMs = process_cpu_ms();

    // Self-checks over the recorded calls.
    if (!runError.empty() && exitCode == 0) exitCode = 3;
    if (exitCode != 0) rep.failures.push_back(red.apply(runError.empty() ? "run failed" : runError));

    if (rep.calls.size() != orderArg.size()) {
        if (exitCode == 0) exitCode = 1;
        rep.failures.push_back("not every ordered call executed");
    }
    if (rep.obs.runSuccesses != static_cast<long long>(rep.calls.size())) {
        if (exitCode == 0) exitCode = 1;
        rep.failures.push_back("actualRunSuccesses does not equal executed call count");
    }
    for (const CallResult& c : rep.calls) {
        const std::string tag = "call:" + std::to_string(c.position) + ":";
        if (!c.runSucceeded) {
            rep.failures.push_back(tag + "run_failed");
            continue;
        }
        if (c.runAttemptsDelta != 1 || c.runSuccessesDelta != 1)
            rep.failures.push_back(tag + "run_count_delta");
        if (c.midRunFallbackOccurred && epArg != "auto")
            rep.failures.push_back(tag + "unexpected_mid_run_fallback");
        if (c.ellipseSubstituted) rep.failures.push_back(tag + "ellipse_substituted");
        const bool expectProvider = (modeArg == "invalid") ? true : (epArg == "cpu" ? (c.providerBefore == "CPU")
                                                                                   : (epArg == "dml" ? (c.providerBefore == "DirectML")
                                                                                                     : (c.providerBefore == "CPU" || c.providerBefore == "DirectML")));
        if (!expectProvider) rep.failures.push_back(tag + "provider_before");
        if (c.providerAfterCall != c.providerBefore && epArg != "auto")
            rep.failures.push_back(tag + "provider_changed");
        if (!(c.rawShape.size() == 4 && c.rawShape[0] == 1 && c.rawShape[1] == 1 &&
              c.rawShape[2] == kEdge && c.rawShape[3] == kEdge))
            rep.failures.push_back(tag + "raw_shape");
        if (!std::isfinite(c.rawMin) || !std::isfinite(c.rawMax) || !((c.rawMax - c.rawMin) > 1e-6f))
            rep.failures.push_back(tag + "raw_span");
        if (c.prob.size() != size_t(kEdge) * kEdge) {
            rep.failures.push_back(tag + "prob_size");
        } else {
            bool ok = true;
            bool split = false;
            long long fg = 0;
            for (float v : c.prob) {
                if (!std::isfinite(v) || v < 0.0f || v > 1.0f) ok = false;
                if (v >= 0.5f) ++fg;
            }
            if (!ok) rep.failures.push_back(tag + "prob_range");
            if (fg == 0 || fg == static_cast<long long>(c.prob.size())) split = true;
            if (split) rep.failures.push_back(tag + "prob_split");
        }
        const InputSpec* inSpec = nullptr;
        for (const InputSpec& x : rep.inputs)
            if (x.id == c.imageId) inSpec = &x;
        const uint32_t ew = inSpec ? inSpec->workingWidth : 0;
        const uint32_t eh = inSpec ? inSpec->workingHeight : 0;
        if (c.mask.size() != size_t(ew) * size_t(eh) || c.maskW != ew || c.maskH != eh) {
            rep.failures.push_back(tag + "mask_shape_or_size");
        } else {
            bool ok = true;
            long long fg = 0;
            for (uint8_t v : c.mask) {
                if (v != 0 && v != 1) ok = false;
                fg += v;
            }
            if (!ok) rep.failures.push_back(tag + "mask_values");
            if (fg == 0 || fg == static_cast<long long>(c.mask.size()))
                rep.failures.push_back(tag + "mask_split");
        }
        if (c.sdf.size() != size_t(ew) * size_t(eh) || c.sdfW != ew || c.sdfH != eh) {
            rep.failures.push_back(tag + "sdf_shape_or_size");
        } else {
            bool finite = true;
            long long pos = 0, neg = 0;
            for (float v : c.sdf) {
                if (!std::isfinite(v)) finite = false;
                if (v > 0.0f) ++pos;
                else if (v < 0.0f) ++neg;
            }
            if (!finite) rep.failures.push_back(tag + "sdf_finite");
            if (pos == 0 || neg == 0) rep.failures.push_back(tag + "sdf_signs");
        }
        if (!(c.timing.preprocessMs >= 0.0 && c.timing.runSyncMs > 0.0 && c.timing.normalizeMs >= 0.0 &&
              c.timing.maskSdfMs >= 0.0 && c.timing.fullCallMs > 0.0))
            rep.failures.push_back(tag + "timing_positive");
        if (c.timing.stageSumMs > c.timing.fullCallMs + kStageEpsMs)
            rep.failures.push_back(tag + "stage_sum_exceeds_full_call");
    }

    if (modeArg == "profile" || modeArg == "strict") {
        if (!rep.profile.rawFileWritten) rep.failures.push_back("profile_raw_file_missing");
        if (!rep.profile.rawFileInsideOutputDir) rep.failures.push_back("profile_raw_file_outside_output");
        if (!rep.profile.parseOk) rep.failures.push_back("profile_parse_failed");
        if (rep.profile.nodeEventCount <= 0 || rep.profile.totalNodes <= 0)
            rep.failures.push_back("profile_no_node_events");
        rep.profile.runSyncSumMs = 0.0;
        for (const CallResult& c : rep.calls) rep.profile.runSyncSumMs += c.timing.runSyncMs;
        if (rep.profile.dmlNodeDurUs > 0.0 &&
            rep.profile.runSyncSumMs + 0.5 < rep.profile.dmlNodeDurUs / 1000.0)
            rep.failures.push_back("profile_run_sync_below_dml_node_duration");
        const bool requiresDml = (epArg == "dml") || (epArg == "auto" && rep.provider == "DirectML");
        if (requiresDml) {
            if (rep.profile.dmlNodeEvents <= 0 || rep.profile.dmlNodes <= 0)
                rep.failures.push_back("profile_no_dml_nodes");
            if (!(rep.profile.dmlNodeDurUs > 0.0))
                rep.failures.push_back("profile_no_dml_execution_duration");
            const double nodeRatio = rep.profile.totalNodes > 0
                                         ? double(rep.profile.dmlNodes) / double(rep.profile.totalNodes)
                                         : 0.0;
            if (!(nodeRatio >= 0.80))
                rep.failures.push_back("profile_dml_node_ratio_below_0.80");
            if (rep.profile.computeNodes > 0) {
                const double computeRatio = double(rep.profile.dmlComputeNodes) /
                                            double(rep.profile.computeNodes);
                if (!(computeRatio >= 0.90))
                    rep.failures.push_back("profile_dml_compute_ratio_below_0.90");
            } else if (rep.profile.fusedNodes > 0) {
                // Fused nodes hide their interior Conv/MatMul/Gemm ops. Do not
                // guess a compute ratio; record the observation as unknown.
                rep.warnings.push_back("core_compute_placement_unknown_inside_fused_nodes");
            } else {
                rep.failures.push_back("profile_no_observable_compute_nodes");
            }
            if (modeArg == "strict") {
                if (rep.profile.cpuNodes != 0 || rep.profile.otherNodes != 0)
                    rep.failures.push_back("strict_profile_non_dml_nodes");
            }
        }
    }
    if (rep.peakWorkingSetBytesBeforeAnalysis > kPeakWorkingSetBudget ||
        rep.peakWorkingSetBytes > kPeakWorkingSetBudget)
        rep.failures.push_back("peak_working_set_budget_exceeded");
    if (!rep.dxgiOk) rep.warnings.push_back("dxgi_enumeration_failed");

    if (exitCode == 0 && !rep.failures.empty()) exitCode = 1;
    if (exitCode != 0 && rep.error.empty() && !rep.failures.empty()) rep.error = rep.failures.front();
    return write_outputs_and_report(exitCode, rep.error);
}
