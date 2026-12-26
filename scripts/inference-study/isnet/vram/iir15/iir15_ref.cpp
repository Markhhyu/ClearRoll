// DIR-15 fast deterministic input-wire generator and exact CPU full_hv
// reference for square 512/1024/2048 (and small qualification) IIR10IN1
// cases.  Compiled and run only by the coordinator under the experiment gate.
//
// The synthetic "mixed" pattern reproduces Python iir11._make_pattern
// (MT19937 seeding via CPython init_by_array, random(), uniform(-2.5, 2.5),
// specials/anchors) and the full_hv arithmetic reproduces Python
// iir11._run_full_component (double-float binary32 operations, fused
// two_prod for a*b-p, mix_accumulate weight*value rounding then add).
// Build with -O2 -ffp-contract=off -fno-fast-math (see build_commands).

#include <algorithm>
#include <bit>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

constexpr uint32_t kWireHeaderBytes = 136u;
constexpr uint32_t kWireMagicBytes = 8u;
constexpr uint32_t kWireVersion = 1u;
constexpr uint32_t kSeedDefault = 2026u;
constexpr uint32_t kMaxStripRows = 167u;
constexpr size_t kMaxWords = 3ULL * 4194304ULL;

static_assert(std::endian::native == std::endian::little,
              "iir15_ref expects a little-endian host");

uint32_t read_u32(const uint8_t* p) {
    uint32_t v = 0;
    std::memcpy(&v, p, sizeof(v));
    return v;
}

void write_u32(uint8_t* p, uint32_t v) {
    std::memcpy(p, &v, sizeof(v));
}

float read_f32(const uint8_t* p) {
    float v = 0.0f;
    std::memcpy(&v, p, sizeof(v));
    return v;
}

void write_f32(uint8_t* p, float v) {
    std::memcpy(p, &v, sizeof(v));
}

// ---------------------------------------------------------------------------
// Python random.Random(seed) compatibility (CPython MT19937 init_by_array).
// ---------------------------------------------------------------------------
class PyMT {
public:
    PyMT() { seed(0); }

    void seed(uint64_t seed_value) {
        uint32_t key[2] = {0u, 0u};
        size_t key_length = 1;
        if (seed_value != 0) {
            uint64_t v = seed_value;
            size_t bits = 0;
            while (v != 0) {
                ++bits;
                v >>= 1;
            }
            key_length = (bits + 31) / 32;
            if (key_length > 2) key_length = 2;
            for (size_t i = 0; i < key_length; ++i) {
                key[i] = static_cast<uint32_t>(seed_value & 0xffffffffULL);
                seed_value >>= 32;
            }
        }
        init_by_array(key, key_length);
    }

    double random_double() {
        uint32_t a = genrand_uint32() >> 5;
        uint32_t b = genrand_uint32() >> 6;
        return (static_cast<double>(a) * 67108864.0
                + static_cast<double>(b))
               * (1.0 / 9007199254740992.0);
    }

private:
    static constexpr size_t N = 624;
    static constexpr size_t M = 397;
    static constexpr uint32_t MATRIX_A = 0x9908b0dfu;
    static constexpr uint32_t UPPER_MASK = 0x80000000u;
    static constexpr uint32_t LOWER_MASK = 0x7fffffffu;

    uint32_t mt_[N]{};
    size_t mti_ = N;

    void init_genrand(uint32_t s) {
        mt_[0] = s;
        for (size_t i = 1; i < N; ++i) {
            mt_[i] = 1812433253u
                     * (mt_[i - 1] ^ (mt_[i - 1] >> 30))
                     + static_cast<uint32_t>(i);
        }
        mti_ = N;
    }

    void init_by_array(const uint32_t* key, size_t key_length) {
        init_genrand(19650218u);
        size_t i = 1;
        size_t j = 0;
        size_t k = (N > key_length ? N : key_length);
        for (; k; --k) {
            mt_[i] = (mt_[i] ^ ((mt_[i - 1] ^ (mt_[i - 1] >> 30))
                                * 1664525u))
                     + key[j] + static_cast<uint32_t>(j);
            ++i;
            ++j;
            if (i >= N) {
                mt_[0] = mt_[N - 1];
                i = 1;
            }
            if (j >= key_length) j = 0;
        }
        for (k = N - 1; k; --k) {
            mt_[i] = (mt_[i] ^ ((mt_[i - 1] ^ (mt_[i - 1] >> 30))
                                * 1566083941u))
                     - static_cast<uint32_t>(i);
            ++i;
            if (i >= N) {
                mt_[0] = mt_[N - 1];
                i = 1;
            }
        }
        mt_[0] = 0x80000000u;
        mti_ = N;
    }

    uint32_t genrand_uint32() {
        static const uint32_t mag01[2] = {0x0u, MATRIX_A};
        if (mti_ >= N) {
            size_t kk = 0;
            for (; kk < N - M; ++kk) {
                uint32_t y = (mt_[kk] & UPPER_MASK)
                             | (mt_[kk + 1] & LOWER_MASK);
                mt_[kk] = mt_[kk + M] ^ (y >> 1) ^ mag01[y & 1u];
            }
            for (; kk < N - 1; ++kk) {
                uint32_t y = (mt_[kk] & UPPER_MASK)
                             | (mt_[kk + 1] & LOWER_MASK);
                mt_[kk] = mt_[kk - (N - M)] ^ (y >> 1) ^ mag01[y & 1u];
            }
            uint32_t y = (mt_[N - 1] & UPPER_MASK)
                         | (mt_[0] & LOWER_MASK);
            mt_[N - 1] = mt_[M - 1] ^ (y >> 1) ^ mag01[y & 1u];
            mti_ = 0;
        }
        uint32_t y = mt_[mti_++];
        y ^= y >> 11;
        y ^= (y << 7) & 0x9d2c5680u;
        y ^= (y << 15) & 0xefc60000u;
        y ^= y >> 18;
        return y;
    }
};

std::vector<float> make_mixed(size_t n, uint32_t seed, uint32_t offset) {
    PyMT rng;
    rng.seed(static_cast<uint64_t>(seed) * 1009ULL + offset);
    std::vector<float> vals(n);
    for (size_t i = 0; i < n; ++i) {
        double r = rng.random_double();
        vals[i] = static_cast<float>(-2.5 + 5.0 * r);
    }
    const double specials[10] = {
        0.0, -0.0, 1.0, -1.0, 1e18, -1e18, 1e-18, -1e-18,
        std::ldexp(1.0, -140), -std::ldexp(1.0, -140)};
    const size_t anchors[4] = {
        0, std::min<size_t>(1, n - 1), n / 2, n - 1};
    if (n != 0) {
        for (size_t j = 0; j < 10; ++j) {
            size_t idx = (j * 7 + anchors[j % 4]) % n;
            vals[idx] = static_cast<float>(specials[j]);
        }
    }
    return vals;
}

// ---------------------------------------------------------------------------
// Exact iir11 full_hv arithmetic (binary32 double-float, fused two_prod).
// ---------------------------------------------------------------------------
struct DF {
    float hi;
    float lo;
};

static inline float fadd(float a, float b) { return a + b; }
static inline float fsub(float a, float b) { return a - b; }
static inline float fmul(float a, float b) { return a * b; }
static inline float f32(double v) { return static_cast<float>(v); }

static inline DF two_sum(float a, float b) {
    float s = fadd(a, b);
    float bb = fsub(s, a);
    float e = fadd(fsub(a, fsub(s, bb)), fsub(b, bb));
    return DF{s, e};
}

static inline DF quick_two_sum(float a, float b) {
    float s = fadd(a, b);
    float e = fsub(b, fsub(s, a));
    return DF{s, e};
}

static inline DF split_product(float a, float b) {
    float p = fmul(a, b);
    float ca = fmul(4097.0f, a);
    float ahi = fsub(ca, fsub(ca, a));
    float alo = fsub(a, ahi);
    float cb = fmul(4097.0f, b);
    float bhi = fsub(cb, fsub(cb, b));
    float blo = fsub(b, bhi);
    float e = fsub(fmul(ahi, bhi), p);
    e = fadd(e, fmul(ahi, blo));
    e = fadd(e, fmul(alo, bhi));
    e = fadd(e, fmul(alo, blo));
    return DF{p, e};
}

static inline DF two_prod(float a, float b, bool fused) {
    float p = fmul(a, b);
    if (fused) {
        double ab = static_cast<double>(a) * static_cast<double>(b);
        double diff = ab - static_cast<double>(p);
        return DF{p, f32(diff)};
    }
    return split_product(a, b);
}

static inline DF df_add(DF a, DF b) {
    DF s = two_sum(a.hi, b.hi);
    DF t = two_sum(a.lo, b.lo);
    float lo = fadd(s.lo, t.hi);
    s = quick_two_sum(s.hi, lo);
    float final_lo = fadd(s.lo, t.lo);
    return quick_two_sum(s.hi, final_lo);
}

static inline DF df_mul(DF a, DF b, bool fused) {
    DF p = two_prod(a.hi, b.hi, fused);
    float cross = fadd(fmul(a.hi, b.lo), fmul(a.lo, b.hi));
    float lo = fadd(p.lo, cross);
    return quick_two_sum(p.hi, lo);
}

static inline DF df_mul_f(DF a, float b, bool fused) {
    DF p = two_prod(a.hi, b, fused);
    float lo = fadd(p.lo, fmul(a.lo, b));
    return quick_two_sum(p.hi, lo);
}

static inline float mix_accumulate(float old_acc, float weight, float value) {
    float prod = fmul(weight, value);
    return fadd(old_acc, prod);
}

struct WireMeta {
    uint32_t width = 0;
    uint32_t height = 0;
    uint32_t strip_rows = 0;
    uint32_t flags = 0;
    float weights[3]{};
    DF coeffs[3][4]{};
};

WireMeta parse_wire_header(const uint8_t* h) {
    if (std::memcmp(h, "IIR10IN1", 8) != 0) {
        throw std::runtime_error("bad IIR10IN1 magic");
    }
    if (read_u32(h + 8) != kWireVersion) {
        throw std::runtime_error("bad IIR10IN1 version");
    }
    WireMeta m;
    m.width = read_u32(h + 12);
    m.height = read_u32(h + 16);
    m.strip_rows = read_u32(h + 20);
    m.flags = read_u32(h + 24);
    if ((m.flags & ~0x0Fu) != 0u) {
        throw std::runtime_error("unexpected wire flag bits");
    }
    for (int c = 0; c < 3; ++c) {
        m.weights[c] = read_f32(h + 28 + c * 4);
    }
    for (int c = 0; c < 3; ++c) {
        for (int k = 0; k < 4; ++k) {
            size_t off = 40 + static_cast<size_t>(c * 8 + k * 2) * 4;
            m.coeffs[c][k].hi = read_f32(h + off);
            m.coeffs[c][k].lo = read_f32(h + off + 4);
        }
    }
    return m;
}

void validate_dims(const WireMeta& m) {
    if (m.width == 0u || m.height == 0u) {
        throw std::runtime_error("zero image dimension");
    }
    uint64_t pixels = static_cast<uint64_t>(m.width) * m.height;
    if (pixels > kMaxWords / 3ULL) {
        throw std::runtime_error("image too large");
    }
    if (m.strip_rows == 0u || m.strip_rows > m.height) {
        throw std::runtime_error("strip_rows out of range");
    }
}

void horizontal_plane(const std::vector<float>& frame,
                      uint32_t width, uint32_t height,
                      const WireMeta& meta, bool fused,
                      std::vector<float>& out) {
    out.assign(frame.size(), 0.0f);
    const bool active[3] = {
        (meta.flags & (1u << 1)) != 0u,
        (meta.flags & (1u << 2)) != 0u,
        (meta.flags & (1u << 3)) != 0u};
    const uint64_t row_base_step = static_cast<uint64_t>(width) * 3ULL;
    for (uint32_t y = 0; y < height; ++y) {
        size_t row_base = static_cast<size_t>(y) * row_base_step;
        for (int c = 0; c < 3; ++c) {
            if (!active[c]) {
                for (uint32_t x = 0; x < width; ++x) {
                    size_t idx = row_base + static_cast<size_t>(x) * 3 + c;
                    out[idx] = frame[idx];
                }
                continue;
            }
            const DF B = meta.coeffs[c][0];
            const DF B1 = meta.coeffs[c][1];
            const DF B2 = meta.coeffs[c][2];
            const DF B3 = meta.coeffs[c][3];
            DF w1{frame[row_base + c], 0.0f};
            DF w2 = w1;
            DF w3 = w1;
            for (uint32_t x = 0; x < width; ++x) {
                size_t idx = row_base + static_cast<size_t>(x) * 3 + c;
                DF v = df_mul_f(B, frame[idx], fused);
                v = df_add(v, df_mul(B1, w1, fused));
                v = df_add(v, df_mul(B2, w2, fused));
                v = df_add(v, df_mul(B3, w3, fused));
                out[idx] = v.hi;
                w3 = w2;
                w2 = w1;
                w1 = v;
            }
            size_t last = row_base
                          + static_cast<size_t>(width - 1) * 3 + c;
            float xn = out[last];
            DF y1{xn, 0.0f};
            DF y2 = y1;
            DF y3 = y1;
            for (int64_t xi = static_cast<int64_t>(width) - 1;
                 xi >= 0; --xi) {
                size_t idx = row_base + static_cast<size_t>(xi) * 3 + c;
                DF v = df_mul_f(B, out[idx], fused);
                v = df_add(v, df_mul(B1, y1, fused));
                v = df_add(v, df_mul(B2, y2, fused));
                v = df_add(v, df_mul(B3, y3, fused));
                out[idx] = v.hi;
                y3 = y2;
                y2 = y1;
                y1 = v;
            }
        }
    }
}

void vertical_plane(const std::vector<float>& source,
                    const std::vector<float>& old_acc,
                    uint32_t width, uint32_t height,
                    const WireMeta& meta, bool fused,
                    std::vector<float>& out) {
    out.assign(source.size(), 0.0f);
    const bool active[3] = {
        (meta.flags & (1u << 1)) != 0u,
        (meta.flags & (1u << 2)) != 0u,
        (meta.flags & (1u << 3)) != 0u};
    const size_t stride = static_cast<size_t>(width) * 3;
    for (uint32_t x = 0; x < width; ++x) {
        size_t base = static_cast<size_t>(x) * 3;
        for (int c = 0; c < 3; ++c) {
            if (!active[c]) {
                size_t idx = base + c;
                for (uint32_t y = 0; y < height; ++y) {
                    float val = source[idx];
                    val = mix_accumulate(old_acc[idx], meta.weights[c], val);
                    out[idx] = val;
                    idx += stride;
                }
                continue;
            }
            const DF B = meta.coeffs[c][0];
            const DF B1 = meta.coeffs[c][1];
            const DF B2 = meta.coeffs[c][2];
            const DF B3 = meta.coeffs[c][3];
            size_t start = base + c;
            size_t idx = start;
            DF w1{source[start], 0.0f};
            DF w2 = w1;
            DF w3 = w1;
            for (uint32_t y = 0; y < height; ++y) {
                DF v = df_mul_f(B, source[idx], fused);
                v = df_add(v, df_mul(B1, w1, fused));
                v = df_add(v, df_mul(B2, w2, fused));
                v = df_add(v, df_mul(B3, w3, fused));
                out[idx] = v.hi;
                w3 = w2;
                w2 = w1;
                w1 = v;
                idx += stride;
            }
            size_t last = start
                          + static_cast<size_t>(height - 1) * stride;
            float xn = out[last];
            DF y1{xn, 0.0f};
            DF y2 = y1;
            DF y3 = y1;
            int64_t idx2 = static_cast<int64_t>(last);
            for (int64_t yi = static_cast<int64_t>(height) - 1;
                 yi >= 0; --yi) {
                size_t u = static_cast<size_t>(idx2);
                DF v = df_mul_f(B, out[u], fused);
                v = df_add(v, df_mul(B1, y1, fused));
                v = df_add(v, df_mul(B2, y2, fused));
                v = df_add(v, df_mul(B3, y3, fused));
                out[u] = mix_accumulate(old_acc[u], meta.weights[c], v.hi);
                y3 = y2;
                y2 = y1;
                y1 = v;
                idx2 -= static_cast<int64_t>(stride);
            }
        }
    }
}

void full_hv(const WireMeta& meta,
             const std::vector<float>& frame,
             const std::vector<float>& old_acc,
             std::vector<float>& out,
             double* elapsed_ms = nullptr) {
    auto t0 = std::chrono::steady_clock::now();
    bool fused = (meta.flags & 1u) != 0u;
    std::vector<float> horiz;
    horizontal_plane(frame, meta.width, meta.height, meta, fused, horiz);
    vertical_plane(horiz, old_acc, meta.width, meta.height, meta, fused, out);
    if (elapsed_ms) {
        auto t1 = std::chrono::steady_clock::now();
        *elapsed_ms = std::chrono::duration<double, std::milli>(
                          t1 - t0).count();
    }
}

std::vector<uint8_t> read_header_file(const std::string& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) throw std::runtime_error("cannot open wire header: " + path);
    std::vector<uint8_t> h(kWireHeaderBytes);
    in.read(reinterpret_cast<char*>(h.data()),
            static_cast<std::streamsize>(h.size()));
    if (static_cast<size_t>(in.gcount()) != h.size()) {
        throw std::runtime_error("wire header is not 136 bytes");
    }
    return h;
}

void write_wire_file(const std::string& path,
                     const uint8_t* header_template,
                     uint32_t width, uint32_t height, uint32_t strip_rows,
                     const std::vector<float>& frame,
                     const std::vector<float>& old_acc) {
    uint8_t h[kWireHeaderBytes];
    std::memcpy(h, header_template, kWireHeaderBytes);
    write_u32(h + 12, width);
    write_u32(h + 16, height);
    write_u32(h + 20, strip_rows);
    std::ofstream out(path, std::ios::binary);
    if (!out) throw std::runtime_error("cannot create wire file: " + path);
    out.write(reinterpret_cast<const char*>(h), kWireHeaderBytes);
    out.write(reinterpret_cast<const char*>(frame.data()),
              static_cast<std::streamsize>(frame.size() * sizeof(float)));
    out.write(reinterpret_cast<const char*>(old_acc.data()),
              static_cast<std::streamsize>(old_acc.size() * sizeof(float)));
    if (!out) throw std::runtime_error("failed writing wire file: " + path);
}

void write_raw_floats(const std::string& path,
                      const std::vector<float>& values) {
    std::ofstream out(path, std::ios::binary);
    if (!out) throw std::runtime_error("cannot create output: " + path);
    out.write(reinterpret_cast<const char*>(values.data()),
              static_cast<std::streamsize>(values.size() * sizeof(float)));
    if (!out) throw std::runtime_error("failed writing output: " + path);
}

void write_stats(const std::string& path, const std::string& mode,
                 uint32_t width, uint32_t height, uint32_t seed,
                 const std::vector<uint32_t>& strip_rows_list,
                 size_t words, double elapsed_ms) {
    if (path.empty()) return;
    std::ofstream out(path, std::ios::binary);
    if (!out) throw std::runtime_error("cannot create stats: " + path);
    uint64_t input_bytes = kWireHeaderBytes + 24ULL * width * height;
    uint64_t output_bytes = static_cast<uint64_t>(words) * 4ULL;
    uint64_t peak_bytes = static_cast<uint64_t>(words) * 4ULL * 4ULL;
    out << "{\n";
    out << "  \"result\": \"ok\",\n";
    out << "  \"tool\": \"iir15_ref\",\n";
    out << "  \"mode\": \"" << mode << "\",\n";
    out << "  \"pattern\": \"mixed\",\n";
    out << "  \"reference\": \"full_hv_iir11_exact\",\n";
    out << "  \"width\": " << width << ",\n";
    out << "  \"height\": " << height << ",\n";
    out << "  \"seed\": " << seed << ",\n";
    out << "  \"strip_rows_list\": [";
    for (size_t i = 0; i < strip_rows_list.size(); ++i) {
        if (i) out << ", ";
        out << strip_rows_list[i];
    }
    out << "],\n";
    out << "  \"words\": " << words << ",\n";
    out << "  \"input_bytes\": " << input_bytes << ",\n";
    out << "  \"output_bytes\": " << output_bytes << ",\n";
    out << "  \"peak_working_bytes_estimate\": " << peak_bytes << ",\n";
    out << "  \"elapsed_ms\": " << elapsed_ms << "\n";
    out << "}\n";
    if (!out) throw std::runtime_error("failed writing stats: " + path);
}

std::vector<uint32_t> parse_strip_list(const std::string& text) {
    std::vector<uint32_t> out;
    size_t pos = 0;
    while (pos <= text.size()) {
        size_t comma = text.find(',', pos);
        std::string part = text.substr(
            pos, comma == std::string::npos ? std::string::npos
                                            : comma - pos);
        if (part.empty()) throw std::runtime_error("empty strip height");
        size_t used = 0;
        unsigned long value = std::stoul(part, &used, 10);
        if (used != part.size() || value == 0UL
                || value > kMaxStripRows) {
            throw std::runtime_error("invalid strip height: " + part);
        }
        uint32_t v = static_cast<uint32_t>(value);
        if (std::find(out.begin(), out.end(), v) != out.end()) {
            throw std::runtime_error("duplicate strip height");
        }
        out.push_back(v);
        if (comma == std::string::npos) break;
        pos = comma + 1;
    }
    if (out.empty()) throw std::runtime_error("empty strip list");
    return out;
}

int cmd_gen(int argc, char** argv) {
    uint32_t width = 0, height = 0, seed = kSeedDefault;
    std::string out_dir, header_path, strip_text, stats_path;
    for (int i = 2; i < argc; ++i) {
        std::string flag = argv[i];
        auto need = [&](const char* name) -> std::string {
            if (i + 1 >= argc) {
                throw std::runtime_error(std::string("missing ") + name);
            }
            return argv[++i];
        };
        if (flag == "--width") width = static_cast<uint32_t>(
            std::stoul(need("--width")));
        else if (flag == "--height") height = static_cast<uint32_t>(
            std::stoul(need("--height")));
        else if (flag == "--out-dir") out_dir = need("--out-dir");
        else if (flag == "--wire-header") header_path = need("--wire-header");
        else if (flag == "--strip-rows-list") strip_text = need("--strip-rows-list");
        else if (flag == "--seed") seed = static_cast<uint32_t>(
            std::stoul(need("--seed")));
        else if (flag == "--stats") stats_path = need("--stats");
        else throw std::runtime_error("unknown gen flag: " + flag);
    }
    if (width == 0u || height == 0u || out_dir.empty()
            || header_path.empty() || strip_text.empty()) {
        throw std::runtime_error(
            "gen requires --width --height --out-dir --wire-header "
            "--strip-rows-list");
    }
    std::vector<uint32_t> strip_list = parse_strip_list(strip_text);
    for (uint32_t b : strip_list) {
        if (b > height) throw std::runtime_error("strip height > image");
    }
    auto t0 = std::chrono::steady_clock::now();
    std::vector<uint8_t> header = read_header_file(header_path);
    WireMeta template_meta = parse_wire_header(header.data());
    (void)template_meta;
    WireMeta meta = parse_wire_header(header.data());
    meta.width = width;
    meta.height = height;
    meta.strip_rows = strip_list[0];
    validate_dims(meta);
    uint64_t pixels = static_cast<uint64_t>(width) * height;
    if (pixels > kMaxWords / 3ULL) {
        throw std::runtime_error("image exceeds word limit");
    }
    size_t words = static_cast<size_t>(pixels) * 3ULL;
    std::filesystem::create_directories(out_dir);
    std::vector<float> frame = make_mixed(words, seed, 0u);
    std::vector<float> old_acc = make_mixed(words, seed, 1u);
    for (uint32_t b : strip_list) {
        std::string name = "input_b" + std::to_string(b) + ".bin";
        write_wire_file((std::filesystem::path(out_dir) / name).string(),
                        header.data(), width, height, b, frame, old_acc);
    }
    std::vector<float> expected;
    double ref_ms = 0.0;
    full_hv(meta, frame, old_acc, expected, &ref_ms);
    write_raw_floats((std::filesystem::path(out_dir) / "expected.bin")
                         .string(), expected);
    auto t1 = std::chrono::steady_clock::now();
    double total_ms = std::chrono::duration<double, std::milli>(
                          t1 - t0).count();
    write_stats(stats_path, "gen", width, height, seed, strip_list,
                words, total_ms);
    std::cout << "{\"result\": \"ok\", \"mode\": \"gen\", \"width\": "
              << width << ", \"height\": " << height
              << ", \"words\": " << words
              << ", \"reference_ms\": " << ref_ms
              << ", \"total_ms\": " << total_ms << "}\n";
    return 0;
}

int cmd_ref(int argc, char** argv) {
    std::string input_path, output_path, stats_path;
    for (int i = 2; i < argc; ++i) {
        std::string flag = argv[i];
        auto need = [&](const char* name) -> std::string {
            if (i + 1 >= argc) {
                throw std::runtime_error(std::string("missing ") + name);
            }
            return argv[++i];
        };
        if (flag == "--input") input_path = need("--input");
        else if (flag == "--output") output_path = need("--output");
        else if (flag == "--stats") stats_path = need("--stats");
        else throw std::runtime_error("unknown ref flag: " + flag);
    }
    if (input_path.empty() || output_path.empty()) {
        throw std::runtime_error("ref requires --input --output");
    }
    auto t0 = std::chrono::steady_clock::now();
    std::ifstream in(input_path, std::ios::binary);
    if (!in) throw std::runtime_error("cannot open input: " + input_path);
    uint8_t header[kWireHeaderBytes];
    in.read(reinterpret_cast<char*>(header), kWireHeaderBytes);
    if (static_cast<size_t>(in.gcount()) != kWireHeaderBytes) {
        throw std::runtime_error("input shorter than wire header");
    }
    WireMeta meta = parse_wire_header(header);
    validate_dims(meta);
    uint64_t pixels = static_cast<uint64_t>(meta.width) * meta.height;
    size_t words = static_cast<size_t>(pixels) * 3ULL;
    uint64_t expected_size = kWireHeaderBytes + 2ULL * words * 4ULL;
    uint64_t actual_size = std::filesystem::file_size(input_path);
    if (actual_size != expected_size) {
        throw std::runtime_error("input file size mismatch");
    }
    std::vector<float> frame(words);
    std::vector<float> old_acc(words);
    in.read(reinterpret_cast<char*>(frame.data()),
            static_cast<std::streamsize>(words * sizeof(float)));
    if (static_cast<size_t>(in.gcount()) != words * sizeof(float)) {
        throw std::runtime_error("short input frame");
    }
    in.read(reinterpret_cast<char*>(old_acc.data()),
            static_cast<std::streamsize>(words * sizeof(float)));
    if (static_cast<size_t>(in.gcount()) != words * sizeof(float)) {
        throw std::runtime_error("short input old_acc");
    }
    std::vector<float> out;
    double ref_ms = 0.0;
    full_hv(meta, frame, old_acc, out, &ref_ms);
    write_raw_floats(output_path, out);
    auto t1 = std::chrono::steady_clock::now();
    double total_ms = std::chrono::duration<double, std::milli>(
                          t1 - t0).count();
    write_stats(stats_path, "ref", meta.width, meta.height, kSeedDefault,
                {meta.strip_rows}, words, total_ms);
    std::cout << "{\"result\": \"ok\", \"mode\": \"ref\", \"width\": "
              << meta.width << ", \"height\": " << meta.height
              << ", \"strip_rows\": " << meta.strip_rows
              << ", \"words\": " << words
              << ", \"reference_ms\": " << ref_ms
              << ", \"total_ms\": " << total_ms << "}\n";
    return 0;
}

void usage() {
    std::cerr
        << "usage:\n"
        << "  iir15_ref gen --width W --height H --out-dir DIR "
           "--wire-header HEADER.bin --strip-rows-list 96,128,167 "
           "[--seed 2026] [--stats stats.json]\n"
        << "  iir15_ref ref --input IN.bin --output OUT.bin "
           "[--stats stats.json]\n";
}

}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc < 2) {
            usage();
            return 2;
        }
        std::string cmd = argv[1];
        if (cmd == "-h" || cmd == "--help") {
            usage();
            return 0;
        }
        if (cmd == "gen") return cmd_gen(argc, argv);
        if (cmd == "ref") return cmd_ref(argc, argv);
        usage();
        return 2;
    } catch (const std::exception& exc) {
        std::cerr << "iir15_ref: error: " << exc.what() << "\n";
        return 1;
    }
}
