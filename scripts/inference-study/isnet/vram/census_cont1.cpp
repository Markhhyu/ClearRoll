// Include the exact measured Toolhelp loop. Only retrieval of the split is deferred.
#ifndef CONT1_MOCK
#include "census08.cpp"
#endif

namespace {
struct Samples {
    long long rows[32][3]{};
    unsigned size = 0;
};
thread_local Samples samples;
}

extern "C" __declspec(dllexport) long long collect_cont1() {
    if (samples.size >= 32) return -3;
    long long* ticks = samples.rows[samples.size];
    const int status = split08(ticks);
    if (status) return status == 1 ? -4 : status;
    ++samples.size;
    // Monotone nonnegative absolute QPC stamps bound the sum by INT64_MAX.
    return ticks[0] + ticks[1] + ticks[2];
}

extern "C" __declspec(dllexport) int drain_cont1(long long* dest, unsigned count) {
    if (!dest || count != samples.size || !count) return -1;
    for (unsigned i = 0; i < count; ++i)
        for (unsigned j = 0; j < 3; ++j) dest[3*i+j] = samples.rows[i][j];
    samples.size = 0;
    return 0;
}
