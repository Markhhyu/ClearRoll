// CR396-STAGE2 #404 WHITE-CACHE reachability: load a profile through the fixed
// mainline engine loader (profile.cpp) with an explicit extra-root list.
// CPU only.  It never builds a table, renders pixels or opens a device.
#include "profile.hpp"

#include <cstdint>
#include <cstdio>
#include <string>
#include <vector>

using namespace spk;

static std::string esc(const std::string& value) {
    std::string out;
    for (char c : value) {
        if (c == '"' || c == '\\') out += '\\';
        if (static_cast<unsigned char>(c) < 0x20) {
            char buf[8];
            std::snprintf(buf, sizeof buf, "\\u%04x", static_cast<unsigned char>(c));
            out += buf;
        } else {
            out += c;
        }
    }
    return out;
}

static uint64_t fnv_bytes(uint64_t h, const void* data, size_t bytes) {
    const auto* p = static_cast<const unsigned char*>(data);
    for (size_t i = 0; i < bytes; ++i) {
        h ^= p[i];
        h *= 0x100000001b3ull;
    }
    return h;
}

static uint64_t digest(const Vec& v, uint64_t h = 0xcbf29ce484222325ull) {
    return fnv_bytes(h, v.data(), v.size() * sizeof(double));
}

int main(int argc, char** argv) {
    if (argc < 3) {
        std::printf("{\"ok\":false,\"error\":\"usage: resources_dir stock [root...]\"}\n");
        return 2;
    }
    const std::string resources = argv[1];
    const std::string stock = argv[2];
    std::vector<std::string> roots;
    for (int i = 3; i < argc; ++i) roots.emplace_back(argv[i]);
    Profile profile;
    std::string error;
    const bool ok = load_profile(resources, stock, profile, error,
                                 roots.empty() ? nullptr : &roots);
    if (!ok) {
        std::printf("{\"ok\":false,\"error\":\"%s\"}\n", esc(error).c_str());
        return 0;
    }
    uint64_t data = 0xcbf29ce484222325ull;
    data = digest(profile.data.wavelengths, data);
    data = digest(profile.data.log_sensitivity, data);
    data = digest(profile.data.channel_density, data);
    data = digest(profile.data.base_density, data);
    data = digest(profile.data.midscale_neutral_density, data);
    data = digest(profile.data.log_exposure, data);
    data = digest(profile.data.density_curves, data);
    data = digest(profile.data.density_curves_layers, data);
    const uint64_t window = digest(profile.data.adaptation_window_params);
    const uint64_t surface = digest(profile.data.adaptation_surface_params);
    std::printf(
        "{\"ok\":true,\"stock\":\"%s\",\"reference_illuminant\":\"%s\","
        "\"viewing_illuminant\":\"%s\",\"type\":\"%s\",\"base_stock\":\"%s\","
        "\"n_wavelengths\":%zu,\"n_exposure\":%zu,"
        "\"window_param_count\":%zu,\"surface_param_count\":%zu,"
        "\"data_digest\":\"%016llx\",\"window_digest\":\"%016llx\","
        "\"surface_digest\":\"%016llx\"}\n",
        esc(profile.info.stock).c_str(),
        esc(profile.info.reference_illuminant).c_str(),
        esc(profile.info.viewing_illuminant).c_str(),
        esc(profile.info.type).c_str(),
        esc(profile.info.base_stock).c_str(),
        profile.data.wavelengths.size(),
        profile.data.n_exposure,
        profile.data.adaptation_window_params.size(),
        profile.data.adaptation_surface_params.size(),
        static_cast<unsigned long long>(data),
        static_cast<unsigned long long>(window),
        static_cast<unsigned long long>(surface));
    return 0;
}
