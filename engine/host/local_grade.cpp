#include "local_grade.hpp"

#include <algorithm>
#include <thread>

#include "host_context.hpp"
#include "rpc_common.hpp"

namespace spkhost::app {

template <typename Fn>
void parallel_span(size_t n, Fn&& fn) {
    const unsigned workers = n == 0 ? 1u
        : spkhost::local_worker_count(uint32_t(std::min<size_t>(n, 0xffffffffu)), 1);
    if (workers <= 1) {
        fn(size_t(0), n);
        return;
    }
    std::vector<std::thread> pool;
    pool.reserve(workers);
    for (unsigned t = 0; t < workers; ++t) {
        const size_t a = n * t / workers;
        const size_t b = n * (t + 1) / workers;
        if (a >= b) continue;
        pool.emplace_back([&fn, a, b] { fn(a, b); });
    }
    for (std::thread& th : pool) th.join();
}

void note_local_timings(Json& timings, const LocalPassTiming& p) {
    const double local = p.unpack_ms + p.linear_ms + p.mask_ms + p.grade_ms + p.encode_ms + p.pack_ms;
    if (!(local > 0.0)) return;
    timings.set("local_unpack", number(p.unpack_ms));
    timings.set("local_linear", number(p.linear_ms));
    timings.set("local_mask", number(p.mask_ms));
    timings.set("local_grade", number(p.grade_ms));
    timings.set("local_encode", number(p.encode_ms));
    timings.set("local_pack", number(p.pack_ms));
    timings.set("local", number(local));
}

void grade_rgba_pixels(const OutputTransform& t, const std::vector<spkhost::LocalLayer>& layers,
                       uint32_t w, uint32_t h, bool rgba16, std::vector<uint8_t>& payload,
                       const std::string& mask_key, const spkhost::SubjectSource* source,
                       LocalPassTiming* timing) {
    const size_t count = size_t(w) * h;
    if (layers.empty()) return;
    auto stamp = Clock::now();
    std::vector<uint16_t> rgba(count * 4);
    if (rgba16) {
        if (payload.size() != count * 8) throw HostError{"internal", "invalid rgba16 frame buffer"};
        parallel_span(count, [&](size_t a, size_t b) {
            for (size_t p = a; p < b; ++p)
                for (int c = 0; c < 4; ++c)
                    rgba[p * 4 + c] = uint16_t(payload[p * 8 + 2 * c] | (payload[p * 8 + 2 * c + 1] << 8));
        });
    } else {
        if (payload.size() != count * 4) throw HostError{"internal", "invalid rgba8 frame buffer"};
        parallel_span(count, [&](size_t a, size_t b) {
            for (size_t i = a * 4; i < b * 4; ++i) rgba[i] = uint16_t(uint16_t(payload[i]) * 257);
        });
    }
    if (timing) timing->unpack_ms = ms_since(stamp);
    stamp = Clock::now();
    std::vector<float> lin;
    t.to_linear(rgba.data(), w, h, w, lin);
    if (timing) timing->linear_ms = ms_since(stamp);
    spkhost::LocalGradeTiming grade;
    spkhost::apply_local_layers(lin.data(), w, h, layers, mask_key, source, &grade);
    if (timing) { timing->mask_ms = grade.mask_ms; timing->grade_ms = grade.grade_ms; }
    stamp = Clock::now();
    if (rgba16) {
        std::vector<uint16_t> out;
        t.encode_rgba16(lin, out);
        if (timing) timing->encode_ms = ms_since(stamp);
        stamp = Clock::now();
        payload.resize(out.size() * 2);
        parallel_span(out.size(), [&](size_t a, size_t b) {
            for (size_t i = a; i < b; ++i) {
                payload[2 * i] = uint8_t(out[i]);
                payload[2 * i + 1] = uint8_t(out[i] >> 8);
            }
        });
        if (timing) timing->pack_ms = ms_since(stamp);
    } else {
        std::vector<uint8_t> out;
        t.encode_rgba8(lin, out);
        if (timing) timing->encode_ms = ms_since(stamp);
        payload = std::move(out);
    }
}

// Export frames are RGB (3 or 6 bytes per pixel) in the target space.
void grade_rgb_pixels(const OutputTransform& t, const std::vector<spkhost::LocalLayer>& layers,
                      uint32_t w, uint32_t h, bool rgba16, std::vector<uint8_t>& pixels,
                      const std::string& mask_key, const spkhost::SubjectSource* source,
                      LocalPassTiming* timing) {
    if (layers.empty()) return;
    auto stamp = Clock::now();
    const size_t count = size_t(w) * h;
    std::vector<uint16_t> rgba(count * 4);
    if (rgba16) {
        if (pixels.size() != count * 6) throw HostError{"internal", "invalid rgba16 export buffer"};
        parallel_span(count, [&](size_t a, size_t b) {
            for (size_t p = a; p < b; ++p)
                for (int c = 0; c < 3; ++c)
                    rgba[p * 4 + c] = uint16_t(pixels[p * 6 + 2 * c] | (pixels[p * 6 + 2 * c + 1] << 8));
        });
    } else {
        if (pixels.size() != count * 3) throw HostError{"internal", "invalid rgba8 export buffer"};
        parallel_span(count, [&](size_t a, size_t b) {
            for (size_t p = a; p < b; ++p)
                for (int c = 0; c < 3; ++c) rgba[p * 4 + c] = uint16_t(uint16_t(pixels[p * 3 + c]) * 257);
        });
    }
    parallel_span(count, [&](size_t a, size_t b) {
        for (size_t p = a; p < b; ++p) rgba[p * 4 + 3] = 65535;
    });
    if (timing) timing->unpack_ms = ms_since(stamp);
    stamp = Clock::now();
    std::vector<float> lin;
    t.to_linear(rgba.data(), w, h, w, lin);
    if (timing) timing->linear_ms = ms_since(stamp);
    spkhost::LocalGradeTiming grade;
    spkhost::apply_local_layers(lin.data(), w, h, layers, mask_key, source, &grade);
    if (timing) { timing->mask_ms = grade.mask_ms; timing->grade_ms = grade.grade_ms; }
    stamp = Clock::now();
    if (rgba16) {
        std::vector<uint16_t> out;
        t.encode_rgba16(lin, out);
        if (timing) timing->encode_ms = ms_since(stamp);
        stamp = Clock::now();
        pixels.resize(count * 6);
        parallel_span(count, [&](size_t a, size_t b) {
            for (size_t p = a; p < b; ++p)
                for (int c = 0; c < 3; ++c) {
                    pixels[p * 6 + 2 * c] = uint8_t(out[p * 4 + c]);
                    pixels[p * 6 + 2 * c + 1] = uint8_t(out[p * 4 + c] >> 8);
                }
        });
        if (timing) timing->pack_ms = ms_since(stamp);
    } else {
        std::vector<uint8_t> out;
        t.encode_rgba8(lin, out);
        if (timing) timing->encode_ms = ms_since(stamp);
        stamp = Clock::now();
        pixels.resize(count * 3);
        parallel_span(count, [&](size_t a, size_t b) {
            for (size_t p = a; p < b; ++p)
                for (int c = 0; c < 3; ++c) pixels[p * 3 + c] = out[p * 4 + c];
        });
        if (timing) timing->pack_ms = ms_since(stamp);
    }
}

} // namespace spkhost::app
