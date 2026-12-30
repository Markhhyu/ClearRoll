// This translation unit uses the real private key function as well as the
// public cache. The selected setup_cache.cpp is staged by prepare.py.
#include "setup_cache.cpp"

#include <array>
#include <bit>
#include <charconv>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <limits>
#include <set>
#include <stdexcept>
#include <string_view>

namespace {
using namespace spk;
using Spec = GamutCompressSpec;
using Table = std::shared_ptr<const Vec>;
static_assert(sizeof(double) == 8 && std::numeric_limits<double>::is_iec559);

void require(bool ok, const char* why) {
    if (!ok) throw std::runtime_error(why);
}

Spec example(double last) {
    Spec c;
    c.knee[0] = 0.00012345678901234567;
    c.knee[1] = 0.98765432101234567;
    c.knee[2] = last;
    return c;
}

const Spec I = example(6.12345678901211);
const Spec J = example(6.12345678901219);

// Decode without using the producer's string construction or its estimate
// of the byte count. Both ends must match the uncompressed key.
void check_fields(std::string_view key, std::string_view disabled, const Spec& c) {
    const auto pos = disabled.find("|c0|");
    require(pos != disabled.npos && key.starts_with(disabled.substr(0, pos)), "prefix");
    const auto suffix = disabled.substr(pos + 3);
    require(key.ends_with(suffix) && key.size() >= pos + 3 + suffix.size(), "suffix");
    key = key.substr(pos, key.size() - pos - suffix.size());
    require(key.starts_with("|c:"), "tag");
    key.remove_prefix(3);
    size_t n = 0;
    const auto [p, ec] = std::from_chars(key.data(), key.data() + key.size(), n);
    require(ec == std::errc() && p < key.data() + key.size() && *p == ':', "length");
    key.remove_prefix(size_t(p - key.data()) + 1);
    require(n == c.algorithm.size() && key.size() == n + 24 &&
            key.substr(0, n) == c.algorithm, "algorithm");
    key.remove_prefix(n);
    for (const auto value : c.knee) {
        uint64_t bits;
        std::memcpy(&bits, key.data(), sizeof bits);
        require(bits == std::bit_cast<uint64_t>(value), "knee bits");
        key.remove_prefix(sizeof bits);
    }
}

struct Study {
    Blob blob;
    Colour colour;
    Profile film;
    SettingsParams settings;
    Vec sensitivity;
    bool precise;

    explicit Study(bool arm) : precise(arm) {
        std::string error;
        require(blob.open("spektrafilm_constants.bin", error) && colour.init(blob, error) &&
                film.load("profiles/kodak_vision3_50d.json", error), "resources");
        require(film.info.stock == "kodak_vision3_50d" && film.info.reference_illuminant == "D55" &&
                film.data.log_sensitivity.size() == 243 && I.active && I.algorithm == "xy" &&
                settings.apply_hanatos2025_adaptation_window &&
                !settings.apply_hanatos2025_adaptation_surface, "defaults");
        require(film_sensitivity(colour, blob, film, CameraParams{}, sensitivity, error) &&
                sensitivity.size() == 243, "sensitivity");
    }

    std::string key(const Spec& c) const {
        return tc_lut_key(film, settings, c, sensitivity, "auto");
    }

    void neighbors() const {
        std::set<std::string> seen;
        Spec off = I;
        off.active = false;
        const auto inactive = key(off);
        size_t count = 0;
        auto check = [&](Spec c) {
            const auto k = key(c);
            require(k == key(c) && k != inactive, "determinism or active bit");
            if (precise) check_fields(k, inactive, c);
            seen.insert(k);
            c.active = false;
            require(key(c) == inactive, "inactive split");
            ++count;
        };
        check(I);
        bool covered_j = false;
        for (int i = 0; i < 3; ++i) {
            for (double dir : {-1.0, 1.0}) {
                auto c = I;
                for (int j = 0; j < 256; ++j) {
                    c.knee[i] = std::nextafter(c.knee[i], std::copysign(INFINITY, dir));
                    if (i == 2 && c.knee[i] == J.knee[i]) covered_j = true;
                    check(c);
                }
                c = I;
                c.knee[i] = std::copysign(0.0, dir);
                check(c);
            }
        }
        const std::array<std::string, 10> names{
            "", "0", "0:|c:1:|f4:0", std::string("xy\0a", 4), std::string("xy\0b", 4),
            std::string(63, 'a'), std::string(64, 'a'), std::string(96, 'a'),
            std::string(96, 'a') + "1", std::string(96, 'a') + "2"};
        for (const auto& name : names) {
            auto c = I;
            c.algorithm = name;
            check(c);
        }
        auto named = [&](size_t i) {
            auto c = I;
            c.algorithm = names[i];
            return key(c);
        };
        require(count == 1553 && covered_j, "matrix");
        require((key(I) != key(J)) == precise && (named(3) != named(4)) == precise &&
                (named(8) != named(9)) == precise, "negative controls");
        require((seen.size() == count) == precise, "distinct keys");
        std::cout << "active unique=" << seen.size() << "/" << count << " inactive=1\n";
    }

    void round_trip(const char* label, const Spec& a, const Spec& b) const {
        SetupCache cache;
        std::weak_ptr<const Vec> first;
        size_t changed = 0, float_changes = 0;
        for (size_t i = 0; i < 3; ++i) {
            const auto& c = i == 1 ? b : a;
            std::string error;
            size_t side = 0, reference_side = 0;
            Table actual;
            Vec cold;
            require(cache.tc_lut(colour, blob, film, settings, c, sensitivity, actual, side, error,
                                 "auto") && error.empty(), "cache");
            require(build_tc_lut(colour, blob, film, settings, c, sensitivity, cold,
                                 reference_side, error, "auto") && error.empty(), "cold");
            require(side == 192 && reference_side == 192 && actual && actual.use_count() == 2 &&
                    cold.size() == 110592 && actual->size() == cold.size(), "shape");
            if (i == 0) first = actual;
            const bool old = !first.owner_before(actual) && !actual.owner_before(first);
            require(!first.expired() && old == !(precise && i == 1), "owner");
            const size_t slots = precise && i ? 2 : 1;
            const auto stats = cache.stats();
            require(stats.lut_entries == slots && stats.misses == slots &&
                    stats.hits == i + 1 - slots && stats.cam16_entries == 0, "LRU");
            size_t n = 0;
            for (size_t j = 0; j < cold.size(); ++j) {
                require(std::isfinite((*actual)[j]) && std::isfinite(cold[j]), "nonfinite");
                n += std::bit_cast<uint64_t>((*actual)[j]) != std::bit_cast<uint64_t>(cold[j]);
                // Diagnostic only. Other host consumers still use the double table.
                float_changes += std::bit_cast<uint32_t>(float((*actual)[j])) !=
                                 std::bit_cast<uint32_t>(float(cold[j]));
            }
            require((n > 0) == (!precise && i == 1), "unexpected table equality");
            changed += n;
        }
        std::cout << label << " different components=" << changed << " after float=" << float_changes
                  << " misses=" << cache.stats().misses
                  << " hits=" << cache.stats().hits << '\n';
    }
};
}  // namespace

int main(int argc, char** argv) try {
    require(argc == 2, "expected arm");
    const std::string_view arm = argv[1];
    require(arm == "fields" || arm == "precise", "unknown arm");
    Study study(arm == "precise");
    study.neighbors();
    study.round_trip("IJI", I, J);
    study.round_trip("JIJ", J, I);
    return 0;
} catch (const std::exception& e) {
    std::cerr << "precision check failed: " << e.what() << '\n';
    return 1;
}
