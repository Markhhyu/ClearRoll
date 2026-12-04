// segment_bench.cpp — compare ISNet on the CPU and DirectML providers.
//
// 在 Windows 上对同一张图分别用 CPU 和 DirectML 跑主体分割，打印首次耗时、
// 热身耗时，以及两张蒙版的最大绝对差和二值化 IoU。需要 DirectML 版的
// onnxruntime.dll 和旁边的 DirectML.dll（engine/setup-onnxruntime.ps1）。
//
//   pwsh -File engine/setup-onnxruntime.ps1 -DependencyDirectory D:\deps
//   pwsh -File engine/build-windows.ps1 -HostBuild
//   build\windows\engine\host\spk_segment_bench.exe ^
//       --image D:\photos\portrait.jpg ^
//       --resources engine\resources_product ^
//       --runtime D:\deps\onnxruntime\win-x64 ^
//       --warm 5
//
// --resources 是含有 segmentation\isnet-general-use.onnx 的目录。模型若仍是
// Git LFS 指针，先在仓库里执行 git lfs pull。--runtime 是同时放着
// onnxruntime.dll 和 DirectML.dll 的目录。时间只计算 ONNX Runtime 的 Run，
// 不含把图片缩放到 1024 的那一步。
//
// Exit 0 when both providers returned a mask and DirectML stayed on DirectML.
// Exit 1 when a provider could not run. The numbers are still printed.

#include "segmentation_model.hpp"

#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>

#ifdef _WIN32
#include <windows.h>
#endif

#define STB_IMAGE_IMPLEMENTATION
#define STBI_NO_PSD
#define STBI_NO_GIF
#define STBI_NO_HDR
#define STBI_NO_PIC
#define STBI_NO_PNM
#include "stb_image.h"

namespace {

constexpr int kEdge = 1024;

void usage() {
    std::fprintf(stderr,
        "spk_segment_bench — ISNet on CPU and DirectML\n"
        "\n"
        "  spk_segment_bench --image photo.jpg --resources <dir> --runtime <dir> [--warm 5]\n"
        "  spk_segment_bench --synthetic --resources <dir> --runtime <dir>\n"
        "\n"
        "  --image       JPEG, PNG or BMP, read as sRGB\n"
        "  --synthetic   a generated 640x480 picture, instead of --image\n"
        "  --resources   directory containing segmentation/isnet-general-use.onnx\n"
        "  --runtime     directory containing onnxruntime.dll and DirectML.dll\n"
        "  --warm N      timed runs after the first (default 5, max 30)\n"
        "  --threshold   binarize the probability mask above this for IoU (default 0.5)\n"
        "\n"
        "Prints session-open time, the first ORT Run, and the warm runs.\n"
        "Then max absolute difference of the probability masks and IoU of the\n"
        "masks binarized at the threshold. The resample to 1024 is not timed.\n");
}

#ifdef _WIN32
std::string narrow(const std::wstring& text) {
    if (text.empty()) return {};
    const int size = WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, nullptr, 0, nullptr, nullptr);
    if (size <= 0) return {};
    std::string out(size_t(size - 1), '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, out.data(), size, nullptr, nullptr);
    return out;
}
#endif

std::filesystem::path utf8_path(const std::string& text) {
    return std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(text.data()), text.size()));
}

bool is_lfs_pointer(const std::filesystem::path& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) return false;
    char buf[96]{};
    in.read(buf, sizeof(buf) - 1);
    const std::string head(buf, static_cast<size_t>(in.gcount()));
    return head.find("git-lfs.github.com") != std::string::npos;
}

std::filesystem::path model_path(const std::string& resources) {
    namespace fs = std::filesystem;
    const fs::path root = utf8_path(resources);
    const fs::path candidates[] = {
        root / "segmentation" / "isnet-general-use.onnx",
        root.parent_path() / "segmentation" / "isnet-general-use.onnx",
        root.parent_path().parent_path() / "segmentation" / "isnet-general-use.onnx",
    };
    for (const auto& candidate : candidates)
        if (fs::is_regular_file(candidate)) return candidate;
    return {};
}

struct Pixels {
    int width = 0;
    int height = 0;
    std::vector<float> rgb;
};

bool load_image(const std::string& path, Pixels& out, std::string& error) {
    const std::filesystem::path file = utf8_path(path);
#ifdef _WIN32
    FILE* handle = _wfopen(file.c_str(), L"rb");
#else
    FILE* handle = std::fopen(file.c_str(), "rb");
#endif
    if (!handle) {
        error = "could not open " + path;
        return false;
    }
    int width = 0, height = 0, channels = 0;
    unsigned char* decoded = stbi_load_from_file(handle, &width, &height, &channels, 3);
    std::fclose(handle);
    if (!decoded || width <= 0 || height <= 0) {
        if (decoded) stbi_image_free(decoded);
        error = "could not decode " + path + (stbi_failure_reason() ? std::string(" (") + stbi_failure_reason() + ")" : "");
        return false;
    }
    out.width = width;
    out.height = height;
    out.rgb.resize(size_t(width) * size_t(height) * 3);
    for (size_t i = 0; i < out.rgb.size(); ++i) out.rgb[i] = float(decoded[i]) / 255.0f;
    stbi_image_free(decoded);
    return true;
}

Pixels synthetic_image() {
    constexpr int width = 640, height = 480;
    Pixels out;
    out.width = width;
    out.height = height;
    out.rgb.resize(size_t(width) * height * 3);
    for (int y = 0; y < height; ++y) {
        for (int x = 0; x < width; ++x) {
            const float dx = (float(x) - 320.0f) / 150.0f;
            const float dy = (float(y) - 230.0f) / 210.0f;
            const bool person = dx * dx + dy * dy < 1.0f;
            float* p = out.rgb.data() + (size_t(y) * width + x) * 3;
            if (person) { p[0] = 0.72f; p[1] = 0.54f; p[2] = 0.46f; }
            else { p[0] = 0.18f; p[1] = 0.28f; p[2] = 0.42f; }
        }
    }
    return out;
}

double elapsed_ms(std::chrono::steady_clock::time_point start) {
    return std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
}

struct EpResult {
    bool ok = false;
    std::string provider;
    std::string status;
    std::string runtime;
    std::string error;
    double open_ms = 0;
    double first_ms = 0;
    std::vector<double> warm_ms;
    std::vector<float> mask;
};

EpResult run_ep(const char* ep, const std::string& resources, const std::string& runtime,
                const std::vector<float>& prepared, int warm) {
    EpResult result;
    const auto opened = std::chrono::steady_clock::now();
    spkhost::SubjectEpSession* session = nullptr;
    std::string error;
    // fallback is false: a DirectML failure must not be reported as a CPU time.
    if (!spkhost::subject_ep_open(&session, resources, runtime, ep, false, error)) {
        result.error = error;
        result.open_ms = elapsed_ms(opened);
        return result;
    }
    result.open_ms = elapsed_ms(opened);
    result.provider = spkhost::subject_ep_provider(session);
    result.status = spkhost::subject_ep_status(session);
    result.runtime = spkhost::subject_ep_runtime(session);
    std::vector<float> scratch = prepared;
    const auto first = std::chrono::steady_clock::now();
    if (!spkhost::subject_ep_execute(session, scratch, result.mask, error)) {
        result.error = error;
        result.first_ms = elapsed_ms(first);
        result.provider = spkhost::subject_ep_provider(session);
        result.status = spkhost::subject_ep_status(session);
        spkhost::subject_ep_close(session);
        return result;
    }
    result.first_ms = elapsed_ms(first);
    result.warm_ms.reserve(size_t(warm));
    for (int i = 0; i < warm; ++i) {
        scratch = prepared;
        std::vector<float> mask;
        const auto tick = std::chrono::steady_clock::now();
        if (!spkhost::subject_ep_execute(session, scratch, mask, error)) {
            result.error = error;
            result.warm_ms.push_back(elapsed_ms(tick));
            spkhost::subject_ep_close(session);
            return result;
        }
        result.warm_ms.push_back(elapsed_ms(tick));
        result.mask.swap(mask);
    }
    result.provider = spkhost::subject_ep_provider(session);
    result.status = spkhost::subject_ep_status(session);
    spkhost::subject_ep_close(session);
    result.ok = true;
    return result;
}

void print_ep(const char* name, const EpResult& result) {
    double mean = 0, low = 0;
    if (!result.warm_ms.empty()) {
        low = result.warm_ms[0];
        for (double sample : result.warm_ms) {
            mean += sample;
            if (sample < low) low = sample;
        }
        mean /= double(result.warm_ms.size());
    }
    std::printf("%s provider=%s open_ms=%.1f first_ms=%.1f warm_n=%zu warm_mean_ms=%.1f warm_min_ms=%.1f\n",
                name, result.provider.empty() ? "-" : result.provider.c_str(),
                result.open_ms, result.first_ms, result.warm_ms.size(), mean, low);
    if (!result.status.empty()) std::printf("%s status=%s\n", name, result.status.c_str());
    if (!result.runtime.empty()) std::printf("%s runtime=%s\n", name, result.runtime.c_str());
    if (!result.ok) std::printf("%s error=%s\n", name, result.error.c_str());
}

struct MaskDiff {
    double max_abs = 0;
    double iou = 0;
    size_t pixels = 0;
};

MaskDiff compare_masks(const std::vector<float>& cpu, const std::vector<float>& dml, float threshold) {
    MaskDiff diff;
    diff.pixels = std::min(cpu.size(), dml.size());
    size_t intersection = 0, uni = 0;
    for (size_t i = 0; i < diff.pixels; ++i) {
        const double delta = std::fabs(double(cpu[i]) - double(dml[i]));
        if (delta > diff.max_abs) diff.max_abs = delta;
        const bool a = cpu[i] >= threshold;
        const bool b = dml[i] >= threshold;
        if (a || b) ++uni;
        if (a && b) ++intersection;
    }
    diff.iou = uni == 0 ? 1.0 : double(intersection) / double(uni);
    return diff;
}

int bench_main(const std::vector<std::string>& args) {
    std::string image, resources, runtime;
    bool synthetic = false;
    int warm = 5;
    float threshold = 0.5f;
    for (size_t i = 1; i < args.size(); ++i) {
        const std::string& arg = args[i];
        auto need = [&](const char* flag) -> const std::string* {
            if (i + 1 >= args.size()) {
                std::fprintf(stderr, "missing value for %s\n", flag);
                return nullptr;
            }
            return &args[++i];
        };
        if (arg == "--help" || arg == "-h") { usage(); return 0; }
        if (arg == "--synthetic") { synthetic = true; continue; }
        if (arg == "--image") {
            const std::string* value = need("--image");
            if (!value) return 1;
            image = *value;
            continue;
        }
        if (arg == "--resources") {
            const std::string* value = need("--resources");
            if (!value) return 1;
            resources = *value;
            continue;
        }
        if (arg == "--runtime") {
            const std::string* value = need("--runtime");
            if (!value) return 1;
            runtime = *value;
            continue;
        }
        if (arg == "--warm") {
            const std::string* value = need("--warm");
            if (!value) return 1;
            char* end = nullptr;
            const long parsed = std::strtol(value->c_str(), &end, 10);
            if (end == value->c_str() || *end != '\0' || parsed < 0 || parsed > 30) {
                std::fprintf(stderr, "--warm must be an integer from 0 to 30\n");
                return 1;
            }
            warm = int(parsed);
            continue;
        }
        if (arg == "--threshold") {
            const std::string* value = need("--threshold");
            if (!value) return 1;
            char* end = nullptr;
            threshold = std::strtof(value->c_str(), &end);
            if (end == value->c_str() || *end != '\0' || !(threshold > 0.0f && threshold < 1.0f)) {
                std::fprintf(stderr, "--threshold must be between 0 and 1\n");
                return 1;
            }
            continue;
        }
        std::fprintf(stderr, "unknown argument %s\n", arg.c_str());
        usage();
        return 1;
    }
    if (resources.empty() || (image.empty() && !synthetic) || (!image.empty() && synthetic)) {
        usage();
        return 1;
    }
    const std::filesystem::path model = model_path(resources);
    if (model.empty()) {
        std::fprintf(stderr, "no segmentation/isnet-general-use.onnx under %s\n", resources.c_str());
        return 1;
    }
    if (is_lfs_pointer(model)) {
        std::fprintf(stderr, "%s is a Git LFS pointer, not the model. Run: git lfs pull\n",
                     model.string().c_str());
        return 1;
    }
    Pixels pixels = synthetic ? synthetic_image() : Pixels{};
    if (!synthetic) {
        std::string error;
        if (!load_image(image, pixels, error)) {
            std::fprintf(stderr, "%s\n", error.c_str());
            return 1;
        }
    }
    std::vector<float> prepared;
    std::string error;
    if (!spkhost::subject_ep_prepare(pixels.rgb.data(), uint32_t(pixels.width), uint32_t(pixels.height),
                                     true, prepared, error)) {
        std::fprintf(stderr, "%s\n", error.c_str());
        return 1;
    }
    if (prepared.size() != size_t(kEdge) * kEdge * 3) {
        std::fprintf(stderr, "prepared tensor has %zu floats, expected %d\n",
                     prepared.size(), kEdge * kEdge * 3);
        return 1;
    }
    std::printf("segment-bench image=%s %dx%d\n",
                synthetic ? "synthetic" : image.c_str(), pixels.width, pixels.height);
    std::printf("segment-bench model=%s\n", model.string().c_str());
    // CPU first, then DirectML. Session creation (open_ms) includes reading the
    // model; the first Run is where DirectML compiles its shaders.
    const EpResult cpu = run_ep("cpu", resources, runtime, prepared, warm);
    print_ep("cpu", cpu);
    const EpResult dml = run_ep("dml", resources, runtime, prepared, warm);
    print_ep("dml", dml);
    if (!cpu.ok || !dml.ok) return 1;
    if (cpu.provider != "CPU") {
        std::fprintf(stderr, "cpu provider was %s, expected CPU\n", cpu.provider.c_str());
        return 1;
    }
    if (dml.provider != "DirectML") {
        std::printf("dml_fallback=1\n");
        std::fprintf(stderr, "DirectML did not stay selected (provider=%s)\n", dml.provider.c_str());
        return 2;
    }
    if (cpu.mask.size() != dml.mask.size()) {
        std::fprintf(stderr, "mask sizes differ: cpu %zu, dml %zu\n", cpu.mask.size(), dml.mask.size());
        return 1;
    }
    const MaskDiff diff = compare_masks(cpu.mask, dml.mask, threshold);
    std::printf("mask pixels=%zu threshold=%.3f max_abs_diff=%.6f iou=%.6f source=last_run\n",
                diff.pixels, threshold, diff.max_abs, diff.iou);
    std::fflush(stdout);
    return 0;
}

}  // namespace

#ifdef _WIN32
int main() {
    int argc = 0;
    wchar_t** wargv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!wargv) {
        std::fprintf(stderr, "CommandLineToArgvW failed\n");
        return 1;
    }
    std::vector<std::string> args;
    args.reserve(size_t(argc));
    for (int i = 0; i < argc; ++i) args.push_back(narrow(wargv[i] ? wargv[i] : L""));
    LocalFree(wargv);
    return bench_main(args);
}
#else
int main(int argc, char** argv) {
    return bench_main(std::vector<std::string>(argv, argv + argc));
}
#endif
