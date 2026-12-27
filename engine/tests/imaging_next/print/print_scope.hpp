// Generated study host only. The cold command directory is exclusive per request.
#pragma once
#include <cstdio>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

namespace p1 {
inline void need(bool value) {
    if (!value) std::_Exit(86);
}

struct Job {
    std::FILE* sink = nullptr;
    char group = 0, role = 0, lane = 0;
    const void* session = nullptr;
    const void* request = nullptr;
    const void* engine = nullptr;
    const void* sent = nullptr;
    const void* attached = nullptr;
    bool printed = false;
    std::uint64_t content = 0;

    void record(const std::string& key, const void* data, std::size_t n) const {
        need(sink && data && n > 0 && n <= (1u << 20));
        need(std::fprintf(sink, "%s %zu\n", key.c_str(), n) > 0);
        need(std::fwrite(data, 1, n, sink) == n);
    }
    void text(const std::string& key, const std::string& data) const {
        record(key, data.data(), data.size());
    }
    bool mapped() const { return role == 'B' || role == 'C' || role == 'Q'; }
    const char* tier() const { return lane == 'v' ? "live" : "full"; }
    static void read(const char* name, void* dest, std::size_t n) {
        auto* f = std::fopen(name, "rb");
        need(f && std::fread(dest, 1, n, f) == n);
        need(std::fgetc(f) == EOF && !std::ferror(f) && std::fclose(f) == 0);
    }

    template<class Request>
    void begin(const void* s, const Request& r, bool preview, char group_id) {
        char cfg[35];
        read("../trace.cfg", cfg, sizeof cfg);
        need(!session && !sink && s && cfg[0] == group_id && cfg[1] != 0);
        group = cfg[0]; role = cfg[1]; lane = cfg[2];
        need((group == 'T' && std::strchr("ABCQSF", role)) ||
             (group == 'U' && std::strchr("BSF", role)));
        for (int i = 3; i < 35; ++i)
            need(cfg[i] != 0 && std::strchr("0123456789abcdef", cfg[i]));
        need(lane == (preview ? 'v' : r.proof_long_edge ? 'p' : 't'));
        need(r.tier == tier() && r.proof_long_edge == (lane == 'p' ? 192u : 0u));
        need(r.export_intent == !preview && (lane != 'p' || r.proof_display == "sRGB") && !r.look);
        need(r.rgba16 && !r.linear_output && !r.no_film && !r.cineon && !r.long_edge &&
             r.target_space == "sRGB" && r.process_version == decltype(r.process_version)::Linear);
        session = s; request = &r;
        sink = std::fopen("../trace.bin", "wbx");
        need(sink != nullptr);
        record("id", cfg, sizeof cfg);
        text("tier", tier());
    }
    void carrier(const void* s, const char* name, const float* ev, std::size_t n) {
        need(s == session && name && std::strcmp(name, tier()) == 0 && !sent && !engine &&
             mapped() && n == 320 * 240);
        std::vector<float> expected(n);
        read("../carrier.f32", expected.data(), n * sizeof(float));
        need(std::memcmp(expected.data(), ev, n * sizeof(float)) == 0);
        if (group == 'T') record("original_map", ev, n * sizeof(float));
    }
    template<class Report>
    void finish(const Report& r, bool hit) {
        need(sink && !hit && printed && engine && sent == attached && mapped() == bool(sent));
        need(r.active == mapped() && r.uploaded == mapped() &&
             r.width == (mapped() ? 320u : 0u) && r.height == (mapped() ? 240u : 0u) &&
             r.bytes == (mapped() ? 307200u : 0u));
        text("done", std::string(1, role));
        need(std::fflush(sink) == 0 && std::fclose(sink) == 0);
        sink = nullptr;
    }
};
extern thread_local Job current;
} // namespace p1
