// clearroll-inpaint-worker -- isolated subprocess for Phase 2 Smart Object Removal.
//
// Communicates with clearroll-host over framed binary stdin/stdout:
//   [uint32 LE hlen][uint32 LE plen][UTF-8 JSON header][optional payload]
// Supports:
//   - hello       -> protocol capabilities
//   - inpaint_roi -> Vulkan in-memory, legacy sd-cli, or the test driver
//   - cancel / shutdown
#include "ai/sd_inpaint.hpp"
#include "json.hpp"
#include "platform.hpp"
#include "stb_image.h"
#include "stb_image_write.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cctype>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <mutex>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <cerrno>
#include <csignal>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>
#endif

namespace fs = std::filesystem;

namespace {

constexpr uint32_t kMaxHeaderBytes = 1024u * 1024u;
constexpr uint32_t kMaxPayloadBytes = 256u * 1024u * 1024u;

std::mutex g_out_mutex;

bool read_exact(void* dst, size_t n) {
    auto* p = static_cast<uint8_t*>(dst);
    while (n > 0) {
        const size_t got = std::fread(p, 1, n, stdin);
        if (got == 0) return false;
        p += got;
        n -= got;
    }
    return true;
}

void write_frame(const spk::Json& header, const void* payload = nullptr, size_t payload_len = 0) {
    std::lock_guard<std::mutex> lock(g_out_mutex);
    const std::string text = header.dump();
    const uint32_t h = uint32_t(text.size());
    const uint32_t p = uint32_t(payload_len);
    uint8_t prefix[8];
    for (int i = 0; i < 4; ++i) {
        prefix[i] = uint8_t(h >> (8 * i));
        prefix[4 + i] = uint8_t(p >> (8 * i));
    }
    std::fwrite(prefix, 1, sizeof(prefix), stdout);
    std::fwrite(text.data(), 1, h, stdout);
    if (p) std::fwrite(payload, 1, p, stdout);
    std::fflush(stdout);
}

void emit_progress(float fraction, const std::string& stage) {
    spk::Json ev = spk::Json::object();
    ev.set("event", spk::Json(std::string("progress")));
    ev.set("fraction", spk::Json(double(std::clamp(fraction, 0.0f, 1.0f))));
    ev.set("stage", spk::Json(stage));
    write_frame(ev);
}

void respond_ok(uint32_t id, spk::Json result, const void* payload = nullptr, size_t payload_len = 0) {
    spk::Json h = spk::Json::object();
    h.set("id", spk::Json(double(id)));
    h.set("ok", spk::Json(true));
    h.set("result", std::move(result));
    write_frame(h, payload, payload_len);
}

void respond_error(uint32_t id, const std::string& code, const std::string& message) {
    spk::Json err = spk::Json::object();
    err.set("code", spk::Json(code));
    err.set("message", spk::Json(message));
    spk::Json h = spk::Json::object();
    h.set("id", spk::Json(double(id)));
    h.set("ok", spk::Json(false));
    h.set("error", std::move(err));
    write_frame(h);
}

uint32_t align64(uint32_t v) {
    v = std::clamp<uint32_t>(v, 512u, 1024u);
    return ((v + 31u) / 64u) * 64u;
}

std::string lower_str(std::string s) {
    for (char& c : s) c = char(std::tolower(static_cast<unsigned char>(c)));
    return s;
}

fs::path find_sd_cli(const std::string& explicit_cli, const fs::path& worker_dir, const fs::path& model_path) {
    std::error_code ec;
    if (!explicit_cli.empty()) {
        fs::path p = spkhost::utf8_path(explicit_cli);
        if (fs::is_regular_file(p, ec)) return p;
    }
    if (const char* env = std::getenv("CLEARROLL_SD_CLI"); env && *env) {
        fs::path p = spkhost::utf8_path(env);
        if (fs::is_regular_file(p, ec)) return p;
    }
#ifdef _WIN32
    constexpr const char* kCandidates[] = {"sd-cli.exe", "sd.exe"};
#else
    constexpr const char* kCandidates[] = {"sd-cli", "sd"};
#endif
    const fs::path dirs[] = {model_path.parent_path(), worker_dir};
    for (const auto& dir : dirs) {
        if (dir.empty()) continue;
        for (const char* name : kCandidates) {
            fs::path p = dir / name;
            if (fs::is_regular_file(p, ec)) return p;
        }
    }
    return {};
}

// Bilinear resize HWC float [sw x sh x 3] -> uint8 [dw x dh x 3].
std::vector<uint8_t> resize_rgb_to_u8(const float* src, uint32_t sw, uint32_t sh, uint32_t dw, uint32_t dh) {
    std::vector<uint8_t> out(size_t(dw) * size_t(dh) * 3u);
    const double sx = double(sw) / double(dw);
    const double sy = double(sh) / double(dh);
    for (uint32_t y = 0; y < dh; ++y) {
        const double fy = (double(y) + 0.5) * sy - 0.5;
        int y0 = std::max<int>(0, int(std::floor(fy)));
        const int y1 = std::min<int>(int(sh) - 1, y0 + 1);
        const double wy = std::clamp(fy - double(y0), 0.0, 1.0);
        for (uint32_t x = 0; x < dw; ++x) {
            const double fx = (double(x) + 0.5) * sx - 0.5;
            int x0 = std::max<int>(0, int(std::floor(fx)));
            const int x1 = std::min<int>(int(sw) - 1, x0 + 1);
            const double wx = std::clamp(fx - double(x0), 0.0, 1.0);
            const float* p00 = src + (size_t(y0) * sw + x0) * 3u;
            const float* p10 = src + (size_t(y0) * sw + x1) * 3u;
            const float* p01 = src + (size_t(y1) * sw + x0) * 3u;
            const float* p11 = src + (size_t(y1) * sw + x1) * 3u;
            for (int c = 0; c < 3; ++c) {
                const double top = double(p00[c]) * (1.0 - wx) + double(p10[c]) * wx;
                const double bot = double(p01[c]) * (1.0 - wx) + double(p11[c]) * wx;
                const float v = std::clamp(float(top * (1.0 - wy) + bot * wy), 0.0f, 1.0f);
                out[(size_t(y) * dw + x) * 3u + c] = uint8_t(std::lround(v * 255.0f));
            }
        }
    }
    return out;
}

// Conservative max-coverage resize for binary mask -> uint8 [dw x dh].
std::vector<uint8_t> resize_mask_to_u8(const uint8_t* src, uint32_t sw, uint32_t sh, uint32_t dw, uint32_t dh) {
    std::vector<uint8_t> out(size_t(dw) * size_t(dh), 0);
    const double sx = double(sw) / double(dw);
    const double sy = double(sh) / double(dh);
    for (uint32_t y = 0; y < dh; ++y) {
        const uint32_t y0 = uint32_t(std::max<int>(0, int(std::floor(double(y) * sy))));
        const uint32_t y1 = uint32_t(std::min<int>(int(sh), std::max<int>(int(y0) + 1, int(std::ceil(double(y + 1) * sy)))));
        for (uint32_t x = 0; x < dw; ++x) {
            const uint32_t x0 = uint32_t(std::max<int>(0, int(std::floor(double(x) * sx))));
            const uint32_t x1 = uint32_t(std::min<int>(int(sw), std::max<int>(int(x0) + 1, int(std::ceil(double(x + 1) * sx)))));
            uint8_t hit = 0;
            for (uint32_t yy = y0; yy < y1 && !hit; ++yy) {
                for (uint32_t xx = x0; xx < x1; ++xx) {
                    if (src[size_t(yy) * sw + xx] > 0) { hit = 255; break; }
                }
            }
            out[size_t(y) * dw + x] = hit;
        }
    }
    return out;
}

std::vector<float> resize_u8_to_float(const uint8_t* src, uint32_t sw, uint32_t sh, uint32_t dw, uint32_t dh) {
    std::vector<float> out(size_t(dw) * size_t(dh) * 3u);
    const double sx = double(sw) / double(dw);
    const double sy = double(sh) / double(dh);
    for (uint32_t y = 0; y < dh; ++y) {
        const double fy = (double(y) + 0.5) * sy - 0.5;
        int y0 = std::max<int>(0, int(std::floor(fy)));
        const int y1 = std::min<int>(int(sh) - 1, y0 + 1);
        const double wy = std::clamp(fy - double(y0), 0.0, 1.0);
        for (uint32_t x = 0; x < dw; ++x) {
            const double fx = (double(x) + 0.5) * sx - 0.5;
            int x0 = std::max<int>(0, int(std::floor(fx)));
            const int x1 = std::min<int>(int(sw) - 1, x0 + 1);
            const double wx = std::clamp(fx - double(x0), 0.0, 1.0);
            const uint8_t* p00 = src + (size_t(y0) * sw + x0) * 3u;
            const uint8_t* p10 = src + (size_t(y0) * sw + x1) * 3u;
            const uint8_t* p01 = src + (size_t(y1) * sw + x0) * 3u;
            const uint8_t* p11 = src + (size_t(y1) * sw + x1) * 3u;
            for (int c = 0; c < 3; ++c) {
                const double top = (double(p00[c]) * (1.0 - wx) + double(p10[c]) * wx) / 255.0;
                const double bot = (double(p01[c]) * (1.0 - wx) + double(p11[c]) * wx) / 255.0;
                out[(size_t(y) * dw + x) * 3u + c] = std::clamp(float(top * (1.0 - wy) + bot * wy), 0.0f, 1.0f);
            }
        }
    }
    return out;
}

bool run_test_driver(uint32_t w,
                     uint32_t h,
                     uint32_t seed,
                     const float* rgb_in,
                     const uint8_t* mask,
                     std::vector<float>& out) {
    emit_progress(0.2f, "smart_worker: preparing test synthesis");
    const size_t pixels = size_t(w) * size_t(h);
    out.assign(rgb_in, rgb_in + pixels * 3u);

    // Seed unmasked mean color, then run deterministic Jacobi diffusion inside mask
    // with a subtle seed-dependent micro-texture so changing seeds alters the synthesis cleanly.
    double avg[3] = {0.5, 0.5, 0.5};
    double sum[3] = {0.0, 0.0, 0.0};
    size_t unmasked = 0;
    for (size_t i = 0; i < pixels; ++i) {
        if (mask[i] == 0) {
            for (int c = 0; c < 3; ++c) sum[c] += double(rgb_in[i * 3u + c]);
            ++unmasked;
        }
    }
    if (unmasked > 0) {
        for (int c = 0; c < 3; ++c) avg[c] = sum[c] / double(unmasked);
    }
    for (size_t i = 0; i < pixels; ++i) {
        if (mask[i] > 0) {
            for (int c = 0; c < 3; ++c) out[i * 3u + c] = float(avg[c]);
        }
    }

    emit_progress(0.55f, "smart_worker: synthesizing region");
    std::vector<float> next = out;
    const int iters = 24;
    for (int it = 0; it < iters; ++it) {
        for (uint32_t y = 1; y + 1 < h; ++y) {
            for (uint32_t x = 1; x + 1 < w; ++x) {
                const size_t idx = size_t(y) * w + x;
                if (mask[idx] == 0) continue;
                const size_t n0 = size_t(y - 1) * w + x;
                const size_t n1 = size_t(y + 1) * w + x;
                const size_t n2 = size_t(y) * w + (x - 1);
                const size_t n3 = size_t(y) * w + (x + 1);
                for (int c = 0; c < 3; ++c) {
                    next[idx * 3u + c] = 0.25f * (
                        out[n0 * 3u + c] + out[n1 * 3u + c] + out[n2 * 3u + c] + out[n3 * 3u + c]);
                }
            }
        }
        out.swap(next);
    }

    // Apply bounded deterministic grain keyed by `seed` inside the masked region only.
    const float phase = float((seed % 997u) + 1u) * 0.00012f;
    for (size_t i = 0; i < pixels; ++i) {
        if (mask[i] == 0) continue;
        const uint32_t hsh = uint32_t(i) * 747796405u + seed * 2891336453u;
        const float jitter = (float(hsh & 0xFFu) / 255.0f - 0.5f) * 0.04f + phase;
        for (int c = 0; c < 3; ++c) {
            out[i * 3u + c] = std::clamp(out[i * 3u + c] + jitter, 0.0f, 1.0f);
        }
    }
    emit_progress(0.95f, "smart_worker: finalizing patch");
    return true;
}

bool run_sd_cli_subprocess(const fs::path& cli_path,
                           const std::vector<std::string>& args,
                           int total_steps,
                           std::string& error) {
    emit_progress(0.15f, "smart_worker: launching sd-cli");
#ifdef _WIN32
    auto to_wide = [](const std::string& utf8) -> std::wstring {
        if (utf8.empty()) return {};
        const int n = MultiByteToWideChar(CP_UTF8, 0, utf8.data(), int(utf8.size()), nullptr, 0);
        if (n <= 0) return {};
        std::wstring out(size_t(n), L'\0');
        MultiByteToWideChar(CP_UTF8, 0, utf8.data(), int(utf8.size()), out.data(), n);
        return out;
    };
    auto quote_w = [](const std::wstring& s) -> std::wstring {
        std::wstring q = L"\"";
        for (wchar_t c : s) {
            if (c == L'"') q.push_back(L'\\');
            q.push_back(c);
        }
        q.push_back(L'"');
        return q;
    };

    SECURITY_ATTRIBUTES sa{};
    sa.nLength = sizeof(sa);
    sa.bInheritHandle = TRUE;
    HANDLE rd = nullptr, wr = nullptr;
    if (!CreatePipe(&rd, &wr, &sa, 0)) {
        error = "failed creating sd-cli output pipe";
        return false;
    }
    SetHandleInformation(rd, HANDLE_FLAG_INHERIT, 0);

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdOutput = wr;
    si.hStdError = wr;

    std::wstring cmd = quote_w(cli_path.wstring());
    for (const auto& a : args) {
        cmd += L" ";
        cmd += quote_w(to_wide(a));
    }

    PROCESS_INFORMATION pi{};
    const BOOL ok = CreateProcessW(
        cli_path.c_str(), cmd.data(), nullptr, nullptr, TRUE, CREATE_NO_WINDOW, nullptr,
        cli_path.parent_path().empty() ? nullptr : cli_path.parent_path().c_str(), &si, &pi);
    CloseHandle(wr);
    if (!ok) {
        CloseHandle(rd);
        error = "failed to execute sd-cli at " + spkhost::path_utf8(cli_path);
        return false;
    }
    CloseHandle(pi.hThread);

    std::string tail;
    std::string line;
    char buf[512];
    DWORD got = 0;
    while (ReadFile(rd, buf, sizeof(buf), &got, nullptr) && got > 0) {
        for (DWORD i = 0; i < got; ++i) {
            const char ch = buf[i];
            if (ch == '\r' || ch == '\n') {
                if (!line.empty()) {
                    // Parse diffusion progress hints like "step 5/20" or "5/20".
                    const size_t slash = line.find('/');
                    if (slash != std::string::npos && slash > 0 && slash + 1 < line.size()) {
                        size_t s0 = slash;
                        while (s0 > 0 && std::isdigit(static_cast<unsigned char>(line[s0 - 1]))) --s0;
                        size_t s1 = slash + 1;
                        while (s1 < line.size() && std::isdigit(static_cast<unsigned char>(line[s1]))) ++s1;
                        if (s0 < slash && s1 > slash + 1) {
                            const int cur = std::atoi(line.substr(s0, slash - s0).c_str());
                            const int tot = std::max(1, std::atoi(line.substr(slash + 1, s1 - slash - 1).c_str()));
                            if (cur >= 1 && cur <= tot && tot >= std::min(total_steps, 4)) {
                                emit_progress(0.2f + 0.7f * (float(cur) / float(tot)), "smart_worker: sampling");
                            }
                        }
                    }
                    tail = line;
                    line.clear();
                }
            } else {
                line.push_back(ch);
            }
        }
    }
    CloseHandle(rd);
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD exit_code = 1;
    GetExitCodeProcess(pi.hProcess, &exit_code);
    CloseHandle(pi.hProcess);
    if (exit_code != 0) {
        error = "sd-cli exited with code " + std::to_string(exit_code) + (tail.empty() ? "" : ": " + tail);
        return false;
    }
    return true;
#else
    int pipefd[2] = {-1, -1};
    if (::pipe(pipefd) != 0) {
        error = "failed creating sd-cli output pipe";
        return false;
    }
    const pid_t child = ::fork();
    if (child < 0) {
        ::close(pipefd[0]); ::close(pipefd[1]);
        error = "failed to fork sd-cli";
        return false;
    }
    if (child == 0) {
        ::dup2(pipefd[1], STDOUT_FILENO);
        ::dup2(pipefd[1], STDERR_FILENO);
        ::close(pipefd[0]); ::close(pipefd[1]);
        std::vector<char*> argv;
        std::string prog = spkhost::path_utf8(cli_path);
        argv.push_back(prog.data());
        std::vector<std::string> owned = args;
        for (auto& a : owned) argv.push_back(a.data());
        argv.push_back(nullptr);
        ::execv(prog.c_str(), argv.data());
        ::_exit(127);
    }
    ::close(pipefd[1]);
    std::string tail;
    std::string line;
    char buf[512];
    ssize_t got = 0;
    while ((got = ::read(pipefd[0], buf, sizeof(buf))) > 0) {
        for (ssize_t i = 0; i < got; ++i) {
            const char ch = buf[i];
            if (ch == '\r' || ch == '\n') {
                if (!line.empty()) {
                    const size_t slash = line.find('/');
                    if (slash != std::string::npos && slash > 0 && slash + 1 < line.size()) {
                        size_t s0 = slash;
                        while (s0 > 0 && std::isdigit(static_cast<unsigned char>(line[s0 - 1]))) --s0;
                        size_t s1 = slash + 1;
                        while (s1 < line.size() && std::isdigit(static_cast<unsigned char>(line[s1]))) ++s1;
                        if (s0 < slash && s1 > slash + 1) {
                            const int cur = std::atoi(line.substr(s0, slash - s0).c_str());
                            const int tot = std::max(1, std::atoi(line.substr(slash + 1, s1 - slash - 1).c_str()));
                            if (cur >= 1 && cur <= tot && tot >= std::min(total_steps, 4)) {
                                emit_progress(0.2f + 0.7f * (float(cur) / float(tot)), "smart_worker: sampling");
                            }
                        }
                    }
                    tail = line;
                    line.clear();
                }
            } else {
                line.push_back(ch);
            }
        }
    }
    ::close(pipefd[0]);
    int status = 0;
    while (::waitpid(child, &status, 0) < 0 && errno == EINTR) {}
    if (!WIFEXITED(status) || WEXITSTATUS(status) != 0) {
        error = "sd-cli failed" + (tail.empty() ? "" : ": " + tail);
        return false;
    }
    return true;
#endif
}

bool run_sd_cli_driver(const fs::path& worker_dir,
                       const std::string& cli_utf8,
                       const spkhost::SdInpaintRequest& request,
                       uint32_t w,
                       uint32_t h,
                       std::vector<float>& out,
                       std::string& error) {
    const fs::path cli_path = find_sd_cli(cli_utf8, worker_dir, request.model);
    if (cli_path.empty()) {
        error = "The smart removal pack needs a compatible Vulkan library or sd-cli executable";
        return false;
    }

    std::error_code ec;
    const auto stamp = std::chrono::steady_clock::now().time_since_epoch().count();
    const fs::path temp_root = fs::temp_directory_path(ec);
    if (ec) {
        error = "cannot locate a temporary directory for the legacy smart removal executable";
        return false;
    }
    const fs::path tmp_dir = temp_root / ("clearroll-sd-" + std::to_string(stamp));
    if (!fs::create_directory(tmp_dir, ec)) {
        error = "cannot create a temporary directory for the legacy smart removal executable";
        return false;
    }
    struct Cleanup {
        fs::path dir;
        ~Cleanup() { std::error_code e; fs::remove_all(dir, e); }
    } cleanup{tmp_dir};

    const fs::path in_png = tmp_dir / "init.png";
    const fs::path msk_png = tmp_dir / "mask.png";
    const fs::path out_png = tmp_dir / "out.png";
    const auto dw = request.width;
    const auto dh = request.height;
    if (!stbi_write_png(spkhost::path_utf8(in_png).c_str(), int(dw), int(dh), 3, request.rgb.data(), int(dw * 3u)) ||
        !stbi_write_png(spkhost::path_utf8(msk_png).c_str(), int(dw), int(dh), 1, request.mask.data(), int(dw))) {
        error = "failed writing temporary ROI PNGs for sd-cli";
        return false;
    }

    std::vector<std::string> args;
    if (request.vae.empty()) {
        args = {"-m", spkhost::path_utf8(request.model)};
    } else {
        args = {"--diffusion-model", spkhost::path_utf8(request.model), "--vae", spkhost::path_utf8(request.vae)};
        if (!request.clip.empty()) {
            args.push_back("--clip_l");
            args.push_back(spkhost::path_utf8(request.clip));
        }
        if (!request.t5.empty()) {
            args.push_back("--t5xxl");
            args.push_back(spkhost::path_utf8(request.t5));
        }
    }
    if (!request.lora.empty()) {
        args.push_back("--lora-model-dir");
        args.push_back(spkhost::path_utf8(request.lora.parent_path()));
    }

    args.insert(args.end(), {
        "--init-img", spkhost::path_utf8(in_png),
        "--mask", spkhost::path_utf8(msk_png),
        "-o", spkhost::path_utf8(out_png),
        "-p", request.prompt,
        "-n", request.negative_prompt,
        "--seed", std::to_string(request.seed),
        "--steps", std::to_string(request.steps),
        "--cfg-scale", std::to_string(request.cfg),
        "--strength", "1.0",
        "-W", std::to_string(dw),
        "-H", std::to_string(dh),
    });
    if (!run_sd_cli_subprocess(cli_path, args, request.steps, error)) return false;

    int ow = 0, oh = 0, oc = 0;
    uint8_t* loaded = stbi_load(spkhost::path_utf8(out_png).c_str(), &ow, &oh, &oc, 3);
    if (!loaded || ow <= 0 || oh <= 0) {
        if (loaded) stbi_image_free(loaded);
        error = "sd-cli completed without producing output image";
        return false;
    }
    out = resize_u8_to_float(loaded, uint32_t(ow), uint32_t(oh), w, h);
    stbi_image_free(loaded);
    return true;
}

bool run_smart_inpaint(const fs::path& worker_dir,
                       const spk::Json& params,
                       uint32_t w,
                       uint32_t h,
                       const float* rgb_in,
                       const uint8_t* mask,
                       std::vector<float>& out,
                       spk::Json& reply,
                       std::string& error) {
    spkhost::SdInpaintRequest request{};
    const std::string model_utf8 = params.at("model_path").as_string();
    request.model = spkhost::utf8_path(model_utf8);
    std::error_code ec;
    if (model_utf8.empty() || !fs::is_regular_file(request.model, ec)) {
        error = "smart inpaint model not found: " + model_utf8;
        return false;
    }
    const fs::path model_dir = request.model.parent_path();
    for (const char* name : {"ae.safetensors", "vae.safetensors", "sdxl_vae.safetensors"}) {
        if (fs::is_regular_file(model_dir / name, ec)) {
            request.vae = model_dir / name;
            break;
        }
    }
    if (!request.vae.empty()) {
        if (fs::is_regular_file(model_dir / "clip_l.safetensors", ec))
            request.clip = model_dir / "clip_l.safetensors";
        for (const auto& entry : fs::directory_iterator(model_dir, ec)) {
            const std::string name = lower_str(spkhost::path_utf8(entry.path().filename()));
            if (name.starts_with("t5xxl") && (name.ends_with(".gguf") || name.ends_with(".safetensors"))) {
                request.t5 = entry.path();
                break;
            }
        }
    }
    request.lora = spkhost::utf8_path(params.at("lora_path").as_string());
    request.seed = uint32_t(std::max(0.0, params.at("seed").as_double(1)));
    request.steps = std::clamp(params.at("steps").as_int(20), 4, 80);
    request.cfg = std::clamp(float(params.at("cfg_scale").as_double(6.5)), 1.0f, 20.0f);
    request.prompt = params.at("prompt").as_string();
    if (request.prompt.empty())
        request.prompt = "clean natural seamless background continuation matching surrounding lighting and texture";
    request.negative_prompt = params.at("negative_prompt").as_string();
    if (request.negative_prompt.empty())
        request.negative_prompt = "extra objects, people, trash, text, watermark, artifacts, seam, blurry, distorted";
    request.width = (w >= h) ? align64(std::max<uint32_t>(512u, w)) : align64(uint32_t(double(w) / h * 512.0));
    request.height = (h >= w) ? align64(std::max<uint32_t>(512u, h)) : align64(uint32_t(double(h) / w * 512.0));
    const auto input = resize_rgb_to_u8(rgb_in, w, h, request.width, request.height);
    const auto selection = resize_mask_to_u8(mask, w, h, request.width, request.height);
    request.rgb = input;
    request.mask = selection;

    std::vector<uint8_t> generated;
    const char* explicit_cli = std::getenv("CLEARROLL_SD_CLI");
    const auto result = explicit_cli && *explicit_cli ? spkhost::SdInpaintResult::unavailable
        : spkhost::sd_inpaint_vulkan(request, emit_progress, generated, error);
    switch (result) {
        case spkhost::SdInpaintResult::failed:
            return false;
        case spkhost::SdInpaintResult::complete_release_worker:
            reply.set("release_worker", spk::Json(true));
            [[fallthrough]];
        case spkhost::SdInpaintResult::complete:
            out = resize_u8_to_float(generated.data(), request.width, request.height, w, h);
            reply.set("backend_used", spk::Json(std::string("sd-worker:ggml-vulkan")));
            break;
        case spkhost::SdInpaintResult::unavailable:
            if (!run_sd_cli_driver(worker_dir, params.at("cli_path").as_string(), request, w, h, out, error))
                return false;
            reply.set("backend_used", spk::Json(std::string("sd-worker:sd-cli")));
            break;
    }

    // Preserve the original float samples wherever the mask is zero.
    const size_t pixels = size_t(w) * size_t(h);
    for (size_t i = 0; i < pixels; ++i) {
        if (mask[i] == 0) {
            out[i * 3u + 0] = rgb_in[i * 3u + 0];
            out[i * 3u + 1] = rgb_in[i * 3u + 1];
            out[i * 3u + 2] = rgb_in[i * 3u + 2];
        }
    }
    emit_progress(0.95f, "smart_worker: finalizing patch");
    return true;
}

}  // namespace

int main(int argc, char** argv) {
#ifndef _WIN32
    std::signal(SIGPIPE, SIG_IGN);
#endif
    spkhost::set_binary_stdio();
    const auto args = spkhost::utf8_args(argc, argv);
    bool test_driver = false;
    if (const char* env = std::getenv("CLEARROLL_WORKER_TEST_DRIVER"); env && std::strcmp(env, "1") == 0) {
        test_driver = true;
    }
    for (const auto& a : args) {
        if (a == "--test-driver") test_driver = true;
    }
    const fs::path worker_dir = spkhost::executable_dir(argc > 0 ? argv[0] : nullptr);

    while (true) {
        uint8_t prefix[8]{};
        if (!read_exact(prefix, sizeof(prefix))) break;
        uint32_t hlen = 0, plen = 0;
        for (int i = 0; i < 4; ++i) {
            hlen |= uint32_t(prefix[i]) << (8 * i);
            plen |= uint32_t(prefix[4 + i]) << (8 * i);
        }
        if (hlen == 0 || hlen > kMaxHeaderBytes || plen > kMaxPayloadBytes) break;

        std::string htext(hlen, '\0');
        if (!read_exact(htext.data(), hlen)) break;
        std::vector<uint8_t> payload(plen);
        if (plen && !read_exact(payload.data(), plen)) break;

        spk::Json req;
        std::string parse_error;
        if (!spk::Json::parse(htext, req, parse_error) || !req.is_object()) {
            respond_error(0, "bad_request", parse_error.empty() ? "malformed JSON request" : parse_error);
            continue;
        }
        const uint32_t id = uint32_t(req.at("id").as_int(0));
        const std::string method = req.at("method").as_string();
        const spk::Json& params = req.at("params");

        if (method == "hello") {
            spk::Json res = spk::Json::object();
            res.set("protocol", spk::Json(1.0));
            res.set("worker", spk::Json(std::string("clearroll-inpaint-worker")));
            res.set("test_driver", spk::Json(test_driver));
            spk::Json drivers = spk::Json::array();
            drivers.push(spk::Json(std::string("ggml-vulkan")));
            drivers.push(spk::Json(std::string("sd-cli")));
            drivers.push(spk::Json(std::string("test")));
            res.set("drivers", std::move(drivers));
            respond_ok(id, std::move(res));
        } else if (method == "cancel") {
            spk::Json res = spk::Json::object();
            res.set("cancelled", spk::Json(true));
            respond_ok(id, std::move(res));
        } else if (method == "shutdown") {
            spk::Json res = spk::Json::object();
            res.set("bye", spk::Json(true));
            respond_ok(id, std::move(res));
            break;
        } else if (method == "inpaint_roi") {
            const uint32_t w = uint32_t(std::max(0, params.at("width").as_int(0)));
            const uint32_t h = uint32_t(std::max(0, params.at("height").as_int(0)));
            const size_t pixels = size_t(w) * size_t(h);
            const size_t rgb_bytes = pixels * 3u * sizeof(float);
            if (w == 0 || h == 0 || payload.size() != rgb_bytes + pixels) {
                respond_error(id, "bad_request", "invalid inpaint_roi dimensions or payload");
                continue;
            }
            std::vector<float> rgb_in(pixels * 3u);
            std::memcpy(rgb_in.data(), payload.data(), rgb_bytes);
            const uint8_t* mask = payload.data() + rgb_bytes;

            std::vector<float> out_rgb;
            std::string error;
            spk::Json res = spk::Json::object();
            bool ok = false;
            if (test_driver) {
                const std::string prompt = params.at("prompt").as_string();
                constexpr const char* kSleepPrefix = "__test_sleep_ms:";
                if (prompt.rfind(kSleepPrefix, 0) == 0) {
                    const long ms = std::clamp(std::strtol(prompt.c_str() + std::strlen(kSleepPrefix), nullptr, 10), 0L, 10000L);
                    if (ms > 0) std::this_thread::sleep_for(std::chrono::milliseconds(ms));
                }
                const uint32_t seed = uint32_t(std::max(0.0, params.at("seed").as_double(1)));
                ok = run_test_driver(w, h, seed, rgb_in.data(), mask, out_rgb);
                res.set("backend_used", spk::Json(std::string("sd-worker:test")));
                if (prompt == "__test_release_worker") res.set("release_worker", spk::Json(true));
            } else {
                ok = run_smart_inpaint(worker_dir, params, w, h, rgb_in.data(), mask, out_rgb, res, error);
            }
            if (!ok) {
                respond_error(id, "worker_error", error.empty() ? "smart inpaint failed" : error);
                continue;
            }
            respond_ok(id, std::move(res), out_rgb.data(), rgb_bytes);
        } else {
            respond_error(id, "unsupported", "unknown worker method: " + method);
        }
    }
    return 0;
}
