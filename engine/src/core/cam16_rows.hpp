#pragma once

#include "cam16.hpp"

#include <algorithm>
#include <array>
#include <thread>

namespace spk::detail {

// Cold setup only. Each task owns whole lightness rows. The caller computes
// the last range and any ranges we couldn't assign to a background thread.
template<class Row, class Launch>
void fill_cmax_rows(unsigned available, Row row, Launch launch) {
    constexpr unsigned limit = 4;
    const unsigned count = std::clamp(available, 1u, limit);
    std::array<std::thread, limit - 1> workers;
    auto fill = [&](size_t first, size_t end) noexcept {
        for (size_t li = first; li < end; ++li) row(li);
    };
    unsigned started = 0;
    for (; started + 1 < count; ++started) {
        const size_t first = kCmaxNL * started / count;
        const size_t end = kCmaxNL * (started + 1) / count;
        try {
            workers[started] = launch([&, first, end] { fill(first, end); });
        } catch (...) {
            // Thread allocation may fail even with spare logical CPUs.
            break;
        }
    }
    fill(kCmaxNL * started / count, kCmaxNL);
    for (unsigned i = 0; i < started; ++i) workers[i].join();
}

}  // namespace spk::detail
