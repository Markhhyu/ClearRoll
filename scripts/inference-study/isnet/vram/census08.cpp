// Windows research DLL. Keep the native-07 loop, including its close/error path.
// Export elapsed QPC ticks only. Never persist a snapshot or process identity.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <tlhelp32.h>
#include <initializer_list>

namespace {
struct Clock {
    LARGE_INTEGER at[4]{};
    bool valid = true;
    void mark(unsigned index) {
        if (!QueryPerformanceCounter(&at[index])) valid = false;
    }
};
thread_local Clock timer;

HANDLE measured_open(DWORD flags, DWORD pid) {
    timer.mark(0);
    HANDLE snapshot = CreateToolhelp32Snapshot(flags, pid);
    timer.mark(1);
    return snapshot;
}

BOOL measured_close(HANDLE handle) {
    timer.mark(2);
    BOOL ok = CloseHandle(handle);
    timer.mark(3);
    return ok;
}
}

#define CreateToolhelp32Snapshot measured_open
#define CloseHandle measured_close
#define census measured_loop
#include "census07.cpp"
#undef census
#undef CloseHandle
#undef CreateToolhelp32Snapshot

extern "C" __declspec(dllexport) int split08(long long* ticks) {
    if (!ticks) return -1;
    timer = Clock{};
    const int status = measured_loop(nullptr, 0);
    if (status) return status;
    if (!timer.valid) return -2;
    for (unsigned i = 0; i < 3; ++i) {
        const auto a = timer.at[i].QuadPart, b = timer.at[i+1].QuadPart;
        if (a < 0 || b < a) return -2;
        ticks[i] = b - a;
    }
    return 0;
}
