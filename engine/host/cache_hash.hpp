#pragma once

#include <cstdint>
#include <cstdio>
#include <string>

namespace spkhost::cache_hash {

inline void fnv1a_update(uint64_t& h, const void* data, size_t n) {
    const auto* bytes = static_cast<const uint8_t*>(data);
    for (size_t i = 0; i < n; ++i) {
        h ^= bytes[i];
        h *= 1099511628211ull;
    }
}

inline void fnv1a_str(uint64_t& h, const std::string& s) {
    const uint32_t len = uint32_t(s.size());
    fnv1a_update(h, &len, sizeof(len));
    if (len) fnv1a_update(h, s.data(), len);
}

inline std::string hex_u64(uint64_t v) {
    char buf[17]{};
    std::snprintf(buf, sizeof(buf), "%016llx", static_cast<unsigned long long>(v));
    return std::string(buf);
}

}  // namespace spkhost::cache_hash
