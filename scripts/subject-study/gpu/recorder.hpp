// Test-only observer. The caller has already dispatched, read and checked this image.
#pragma once

#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace {
void observe(unsigned w, unsigned h, std::string_view name,
             const std::vector<float>& a, const std::vector<float>& b) {
    static_assert(sizeof(float) == 4);
    if (!((w == 1080 && h == 720) || (w == 1536 && h == 1024))) return;

    auto frame = [&](const char* key, const std::vector<float>& values, bool first) {
        const auto file = std::to_string(w) + "x" + std::to_string(h) + "-" + key + ".f32";
        const auto count = static_cast<std::streamsize>(values.size() * sizeof(float));
        if (values.size() != size_t(w) * h * 3) throw std::runtime_error("wrong readback size");
        if (first) {
            if (std::filesystem::exists(file)) throw std::runtime_error("unexpected existing frame");
            std::ofstream out;
            out.exceptions(std::ios::failbit | std::ios::badbit);
            out.open(file, std::ios::binary);
            out.write(reinterpret_cast<const char*>(values.data()), count);
            out.close();
        } else {
            std::ifstream in;
            in.exceptions(std::ios::failbit | std::ios::badbit);
            in.open(file, std::ios::binary);
            std::vector<float> prior(values.size());
            in.read(reinterpret_cast<char*>(prior.data()), count);
            if (std::filesystem::file_size(file) != static_cast<std::uintmax_t>(count) ||
                std::memcmp(prior.data(), values.data(), static_cast<size_t>(count)) != 0) {
                throw std::runtime_error("repeated operand mismatch");
            }
        }
    };
    if (name == "paired") {
        frame("paired", a, true);
        frame("base", b, true);
    } else if (name == "refined") {
        frame("painted", a, true);
        frame("base", b, false);
    } else if (name == "empty record") {
        frame("empty", a, true);
        frame("base", b, false);
    } else if (name == "refined vs empty record") {
        frame("painted", a, false);
        frame("empty", b, false);
    } else if (name == "inverse erase") {
        frame("erased", a, true);
        frame("inverse", b, true);
    }
}
} // namespace
