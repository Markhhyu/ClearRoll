#pragma once

#include <stdexcept>
#include <string>
#include <utility>

#include "json.hpp"

namespace spkhost::app {

using spk::Json;

inline Json number(double v) { return Json(v); }
inline Json str(const std::string& s) { return Json(s); }

struct HostError : std::runtime_error {
    std::string code, message;
    HostError(std::string c, std::string m)
        : std::runtime_error(m), code(std::move(c)), message(std::move(m)) {}
};

inline const std::string& require_string(const Json& params, const char* key) {
    const Json& v = params.at(key);
    if (!v.is_string() || v.as_string().empty()) throw HostError{"bad_request", std::string("missing string '") + key + "'"};
    return v.as_string();
}

inline std::string optional_string(const Json& params, const char* key, const std::string& fallback = {}) {
    const Json& v = params.at(key);
    return v.is_string() ? v.as_string() : fallback;
}

} // namespace spkhost::app
