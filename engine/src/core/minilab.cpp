#include "minilab.hpp"
#include "file_path.hpp"
#include <bit>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <sstream>

namespace spk {
namespace {
uint64_t hash(const void* data, size_t count) {
    const auto* bytes = static_cast<const unsigned char*>(data);
    uint64_t h = 14695981039346656037ULL;
    for (size_t i = 0; i < count; ++i) h = (h ^ bytes[i]) * 1099511628211ULL;
    return h;
}
std::string digest(const void* data, size_t count) {
    char result[17];
    std::snprintf(result, sizeof(result), "%016llx", static_cast<unsigned long long>(hash(data, count)));
    return result;
}
bool profile_digest_matches(const std::vector<char>& bytes, const std::string& pin) {
    if (digest(bytes.data(), bytes.size()) == pin) return true;

    // Git can stage the same JSON with CRLF on Windows and LF in a Linux
    // cross-build. Allow only that reversible, uniform byte conversion;
    // do not parse/re-serialize or change the strict binary LUT hash.
    size_t newlines = 0, windows_newlines = 0;
    for (size_t i = 0; i < bytes.size(); ++i) {
        if (bytes[i] != '\n') continue;
        ++newlines;
        if (i != 0 && bytes[i - 1] == '\r') ++windows_newlines;
    }
    if (!newlines || (windows_newlines != 0 && windows_newlines != newlines)) return false;

    std::string alternate;
    alternate.reserve(bytes.size() + (windows_newlines ? 0 : newlines));
    for (size_t i = 0; i < bytes.size(); ++i) {
        if (windows_newlines && bytes[i] == '\r' && i + 1 < bytes.size() && bytes[i + 1] == '\n') continue;
        if (!windows_newlines && bytes[i] == '\n') alternate.push_back('\r');
        alternate.push_back(bytes[i]);
    }
    return digest(alternate.data(), alternate.size()) == pin;
}
bool read_bytes(const std::string& path, std::vector<char>& bytes, size_t limit) {
    std::ifstream file(file_path(path), std::ios::binary | std::ios::ate);
    if (!file || file.tellg() < 0 || uint64_t(file.tellg()) > limit) return false;
    bytes.resize(size_t(file.tellg()));
    file.seekg(0);
    file.read(bytes.data(), bytes.size());
    return bool(file);
}
float half_to_float(uint16_t h) {
    const uint32_t sign = uint32_t(h & 0x8000u) << 16;
    const uint32_t exp = (h >> 10) & 0x1Fu;
    const uint32_t mant = h & 0x03FFu;
    uint32_t bits = 0;
    if (exp == 0u) {
        if (mant == 0u) {
            bits = sign;
        } else {
            uint32_t m = mant;
            int e = -14;
            while ((m & 0x0400u) == 0u) { m <<= 1; --e; }
            m &= 0x03FFu;
            bits = sign | (uint32_t(e + 127) << 23) | (m << 13);
        }
    } else if (exp == 0x1Fu) {
        bits = sign | 0x7F800000u | (mant ? (0x00400000u | (mant << 13)) : 0u);
    } else {
        bits = sign | ((exp + 112u) << 23) | (mant << 13);
    }
    return std::bit_cast<float>(bits);
}
}

bool MinilabCatalog::init(const std::string& dir, std::string& error) {
    resources_dir_ = dir;
    std::vector<char> bytes;
    if (!read_bytes(dir + "/minilab/index.json", bytes, 1 << 20) ||
        !Json::parse(std::string(bytes.begin(), bytes.end()), index_, error) ||
        index_.at("version").as_int() != 1 || !index_.at("pairs").is_object()) {
        error = "minilab/index.json: missing or invalid v2 print catalog";
        return false;
    }
    return true;
}

bool MinilabCatalog::load(const std::string& film, const std::string& paper, const std::string& space,
                         MinilabTable& table, std::string& error) const {
    table = {};
    const Json& pair = index_.at("pairs").at(film + "|" + paper);
    if (pair.is_null()) return true;
    // The calibration's result is paper CMY, independent of the scan's output
    // RGB space. Use the qualified ProPhoto calibration for other destinations;
    // keep the separately qualified sRGB calibration exact where available.
    const Json& entry = pair.at(space == "sRGB" ? "sRGB" : "ProPhoto RGB");
    const std::string name = entry.at("file").as_string();
    if (name.empty() || name.find('/') != std::string::npos || name.find('\\') != std::string::npos ||
        name.find("..") != std::string::npos || entry.at("side").as_int() != 65) {
        error = "minilab: invalid catalog entry for " + film + " / " + paper;
        return false;
    }
    // Pin the raw profile files as well as the payload. Runtime controls still
    // operate on the negative; a different material needs a different bake.
    //
    // An alias profile (`derived_from`) carries no measured data of its own: its
    // JSON is a name change and an anti-halation switch. Hashing it alone would
    // let the inherited material move underneath a qualified table, so a catalog
    // entry may also declare `<role>_base_hash`, which pins the file's own
    // `derived_from` base. Entries without it keep the older, narrower check; an
    // entry that declares one on a profile that is not an alias is an error, not
    // a silently ignored field.
    struct Pin {
        const std::string& stock;
        const char* hash_key;
        const char* base_key;
    };
    const Pin pins[2] = {{film, "film_hash", "film_base_hash"},
                         {paper, "paper_hash", "paper_base_hash"}};
    for (const Pin& pin : pins) {
        std::vector<char> bytes;
        if (!read_bytes(resources_dir_ + "/profiles/" + pin.stock + ".json", bytes, 4 << 20) ||
            !profile_digest_matches(bytes, entry.at(pin.hash_key).as_string())) {
            error = "minilab: profile identity changed for " + pin.stock;
            return false;
        }
        const Json& want_base = entry.at(pin.base_key);
        if (!want_base.is_string()) continue;
        Json profile;
        std::string parse_error;
        if (!Json::parse(std::string(bytes.begin(), bytes.end()), profile, parse_error)) {
            error = "minilab: cannot read the base of profile " + pin.stock + " (" + parse_error + ")";
            return false;
        }
        const std::string base = profile.at("derived_from").as_string();
        if (base.empty()) {
            error = "minilab: " + pin.stock + " declares a base hash but is not a derived profile";
            return false;
        }
        std::vector<char> base_bytes;
        if (!read_bytes(resources_dir_ + "/profiles/" + base + ".json", base_bytes, 4 << 20) ||
            !profile_digest_matches(base_bytes, want_base.as_string())) {
            error = "minilab: inherited profile identity changed for " + pin.stock + " (" + base + ")";
            return false;
        }
    }
    const std::string dtype = entry.has("dtype") ? entry.at("dtype").as_string() : "float32";
    if (dtype != "float32" && dtype != "float16") {
        error = "minilab: unsupported dtype '" + dtype + "' for " + name;
        return false;
    }
    std::vector<char> bytes;
    const size_t value_count = size_t(65) * 65 * 65 * 3;
    const size_t elem_bytes = (dtype == "float16") ? sizeof(uint16_t) : sizeof(float);
    const size_t expected = 28 + value_count * elem_bytes;
    if (!read_bytes(resources_dir_ + "/minilab/" + name, bytes, expected) || bytes.size() != expected ||
        digest(bytes.data(), bytes.size()) != entry.at("hash").as_string()) {
        error = "minilab: missing, changed or corrupt table " + name;
        return false;
    }
    float hi[3];
    std::memcpy(&table.side, bytes.data(), 4);
    std::memcpy(table.lo, bytes.data() + 4, 12);
    std::memcpy(hi, bytes.data() + 16, 12);
    if (table.side != 65) { error = "minilab: wrong table dimensions"; return false; }
    for (int c = 0; c < 3; ++c) {
        if (!std::isfinite(table.lo[c]) || !std::isfinite(hi[c]) || !(hi[c] > table.lo[c])) {
            error = "minilab: invalid log-positive domain"; return false;
        }
        table.inv_span[c] = 1.0f / (hi[c] - table.lo[c]);
    }
    table.values.resize(value_count);
    if (dtype == "float16") {
        const auto* raw16 = reinterpret_cast<const uint16_t*>(bytes.data() + 28);
        for (size_t i = 0; i < value_count; ++i) {
            uint16_t h = 0;
            std::memcpy(&h, bytes.data() + 28 + i * sizeof(uint16_t), sizeof(uint16_t));
            table.values[i] = half_to_float(h);
        }
        (void)raw16;
    } else {
        std::memcpy(table.values.data(), bytes.data() + 28, table.values.size() * sizeof(float));
    }
    for (float v : table.values) if (!std::isfinite(v)) { error = "minilab: nonfinite payload"; return false; }
    return true;
}
} // namespace spk
