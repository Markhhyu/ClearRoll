// One immutable input, one unpack, no host, no persistent state across requests.
#include "raw_camera.hpp"
#include "raw_decoder.hpp"
#include <chrono>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <memory>
#include <sstream>
#include <stdexcept>
#include <tuple>
#include <type_traits>
#ifdef _WIN32
#include <windows.h>
#include <bcrypt.h>
#else
#include <openssl/sha.h>
#endif

namespace study {
using Raw = spk::io::detail::CameraLibRaw;
namespace fs = std::filesystem;
using Clock = std::chrono::steady_clock;

double ms(Clock::time_point t) {
    return std::chrono::duration<double, std::milli>(Clock::now() - t).count();
}

char arm;
int opens = 0;
double read_ms = 0, probe_ms = 0, open_ms = 0;
std::vector<unsigned char> buffer;

auto identity(Raw& raw) {
    const auto& s = raw.imgdata.sizes;
    const auto& i = raw.imgdata.idata;
    return std::make_tuple(s.raw_width, s.raw_height, s.width, s.height, s.left_margin,
                           s.top_margin, s.flip, i.filters, i.colors, i.dng_version,
                           std::string(i.make), std::string(i.model));
}
decltype(identity(std::declval<Raw&>())) first;

int parse(Raw& raw, const fs::path& path, bool memory) {
    ++opens;
    return memory ? raw.open_buffer(buffer.data(), buffer.size()) : raw.open_file(path.c_str());
}

void probe(const fs::path& path, bool external) {
    const auto start = Clock::now();
    {
        auto raw = std::make_unique<Raw>();
        if (parse(*raw, path, false)) throw std::runtime_error("probe");
        if (external) first = identity(*raw);
        else if (first != identity(*raw)) throw std::runtime_error("identity");
    }
    probe_ms += ms(start);
}

// B/C use this very instance for both the inner probe and unpack.
// No instance is reused after an unpack or after returning to the caller.
int prepare(Raw& raw, const fs::path& path) {
    if (arm == 'C') {
        const auto start = Clock::now();
        const auto size = fs::file_size(path);
        if (!size || size > 512u * 1024 * 1024) throw std::runtime_error("size");
        buffer.resize(size);
        std::ifstream in(path, std::ios::binary);
        if (!in.read(reinterpret_cast<char*>(buffer.data()), size) || in.peek() != EOF)
            throw std::runtime_error("read");
        in.close();
        read_ms = ms(start);
    }
    const auto start = Clock::now();
    const int status = parse(raw, path, arm == 'C');
    if (!status && first != identity(raw)) throw std::runtime_error("identity");
    open_ms = ms(start);
    return status;
}
} // namespace study

#include "decoder.inc"

namespace study {
std::string digest(const void* data, std::size_t size) {
    unsigned char bytes[32];
#ifdef _WIN32
    BCRYPT_ALG_HANDLE alg{};
    if (size > ULONG_MAX ||
        BCryptOpenAlgorithmProvider(&alg, BCRYPT_SHA256_ALGORITHM, nullptr, 0))
        throw std::runtime_error("provider");
    BCRYPT_HASH_HANDLE hash{};
    auto status = BCryptCreateHash(alg, &hash, nullptr, 0, nullptr, 0, 0);
    if (!status) status = BCryptHashData(hash, (PUCHAR)data, ULONG(size), 0);
    if (!status) status = BCryptFinishHash(hash, bytes, sizeof(bytes), 0);
    if (hash) BCryptDestroyHash(hash);
    BCryptCloseAlgorithmProvider(alg, 0);
    if (status) throw std::runtime_error("hash");
#else
    if (!SHA256(static_cast<const unsigned char*>(data), size, bytes))
        throw std::runtime_error("hash");
#endif
    std::ostringstream os;
    for (auto b : bytes) os << std::hex << std::setw(2) << std::setfill('0') << unsigned(b);
    return os.str();
}

// Same-build comparison. No pointers, object padding, file paths or timings.
struct Fields {
    std::string data;
    template<class T> void add(const T& value) {
        if constexpr (std::is_arithmetic_v<T>)
            data.append(reinterpret_cast<const char*>(&value), sizeof(value));
        else {
            add(value.size());
            if (!value.empty())
                data.append(reinterpret_cast<const char*>(value.data()),
                            value.size() * sizeof(*value.data()));
        }
    }
    template<class... T> void operator()(const T&... v) { (add(v), ...); }
};

std::string metadata(const spk::io::UnpackedBayerRaw& b) {
    Fields f;
    f(b.width, b.height, b.output_width, b.output_height, b.flip, b.cfa, b.black,
      b.white, b.inv_span, b.scale, b.wb_norm, b.as_shot_wb, b.camera_to_output,
      b.exposure_restore, b.headroom, b.half_size, b.clipped_pixels);
    const auto& m = b.metadata;
    const auto& s = m.sizes_before_postprocess;
    f(s.raw_width, s.raw_height, s.width, s.height, s.iwidth, s.iheight,
      s.top_margin, s.left_margin, s.pixel_aspect);
    f(m.libraw_version, m.libraw_capabilities, m.make, m.model, m.decoder_name,
      m.raw_flip, m.camera_whitebalance, m.post_scale_pre_mul, m.as_shot_wb_applied,
      m.black, m.black_level_per_channel, m.black_pattern_rows, m.black_pattern_cols,
      m.black_pattern, m.white_level, m.camera_white_level_per_channel,
      m.postprocess_black, m.postprocess_maximum, m.process_warnings, m.rgb_cam,
      m.colour_channels, m.camera_from_xyz, m.dng_has_dual_calibration,
      m.dng_analog_balance, m.headroom_enabled, m.white_balance_exposure_restore,
      m.camera_to_output);
    for (const auto& c : m.dng_calibration)
        f(c.has_color_matrix, c.has_forward_matrix, c.has_camera_calibration,
          c.illuminant, c.camera_from_xyz, c.xyz_from_camera, c.camera_calibration);
    for (const auto& list : m.dng_opcode_lists) f(list);
    return digest(f.data.data(), f.data.size());
}

int run(const fs::path& path) {
    spk::io::UnpackedBayerRaw b;
    bool supported = false;
    std::string error;
    const auto start = Clock::now();
    probe(path, true);
    if (arm == 'A') probe(path, false);
    if (!spk::io::unpack_bayer_raw(path, nullptr, false, false, supported, b, error)
        || !supported || b.bayer.empty() || b.bayer.size() != std::size_t(b.width) * b.height)
        return 3;
    std::vector<unsigned char>().swap(buffer);
    const auto total = ms(start);
    const auto pixels = digest(b.bayer.data(), b.bayer.size() * sizeof(b.bayer.front()));
    const auto meta = metadata(b);
    std::cout << std::setprecision(15) << "{\"arm\":\"" << arm << "\",\"opens\":" << opens
              << ",\"read_ms\":" << read_ms << ",\"probe_ms\":" << probe_ms
              << ",\"open_ms\":" << open_ms << ",\"unpack_ms\":" << b.timings.unpack_ms
              << ",\"convert_ms\":" << b.timings.convert_ms << ",\"total_ms\":" << total
              << ",\"width\":" << b.width << ",\"height\":" << b.height
              << ",\"pixels\":\"" << pixels << "\",\"metadata\":\"" << meta << "\"}\n";
    return 0;
}
} // namespace study

int main(int argc, char** argv) try {
    if (argc != 3 || std::string(argv[1]).size() != 1 ||
        std::string("ABC").find(argv[1][0]) == std::string::npos) return 2;
    study::arm = argv[1][0];
    return study::run(std::filesystem::path(argv[2]));
} catch (...) {
    return 4; // Never echo decoder diagnostics or input identifiers.
}
