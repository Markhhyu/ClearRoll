// Stub only the operating system calls. No process enumeration in these tests.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <tlhelp32.h>
#include <initializer_list>
#include <cwchar>

namespace mock {
enum Fault { good, snapshot, first, next, closing, clock_error, backward, matching };
Fault fault;
int opened, closed, stamps;
const wchar_t* name;

HANDLE CreateToolhelp32Snapshot(DWORD flags, DWORD pid) {
    ++opened;
    if (flags != TH32CS_SNAPPROCESS || pid || fault == snapshot)
        return INVALID_HANDLE_VALUE;
    return reinterpret_cast<HANDLE>(1);
}
BOOL Process32FirstW(HANDLE, PROCESSENTRY32W* entry) {
    if (fault == first || entry->dwSize != sizeof(*entry)) return FALSE;
    entry->th32ProcessID = 77;
    std::wcscpy(entry->szExeFile, name);
    return TRUE;
}
BOOL Process32NextW(HANDLE, PROCESSENTRY32W*) {
    SetLastError(fault == next ? ERROR_ACCESS_DENIED : ERROR_NO_MORE_FILES);
    return FALSE;
}
int CompareStringOrdinal(LPCWCH a, int n, LPCWCH b, int m, BOOL ignore) {
    return fault == matching ? 0 : ::CompareStringOrdinal(a, n, b, m, ignore);
}
BOOL QueryPerformanceCounter(LARGE_INTEGER* value) {
    ++stamps;
    value->QuadPart = fault == backward && stamps == 3 ? 1 : stamps * 10;
    return fault != clock_error;
}
BOOL CloseHandle(HANDLE) {
    ++closed;
    return fault != closing;
}

// Disable argument-dependent lookup of the real functions on Windows structs.
#define QueryPerformanceCounter mock::QueryPerformanceCounter
#define Process32FirstW mock::Process32FirstW
#define Process32NextW mock::Process32NextW
#include "census08.cpp"
#undef Process32NextW
#undef Process32FirstW
#undef QueryPerformanceCounter

bool trial(Fault scenario, const wchar_t* exe, int expected) {
    fault = scenario;
    name = exe;
    opened = closed = stamps = 0;
    long long ticks[] = {-1, -1, -1};
    const int result = split08(ticks);
    if (result != expected || opened != 1 || closed != (scenario != snapshot)) return false;
    return result || (ticks[0] == 10 && ticks[1] == 10 && ticks[2] == 10);
}
}

int main() {
    using namespace mock;
    for (const auto* exe : {L"CLEARROLL-HOST.EXE", L"pRobe.exe", L"cc1plus.exe",
                            L"spk_segment_bench.exe"})
        if (!trial(good, exe, 1)) return 1;
    for (const auto* exe : {L"notprobe.exe", L"probe.exe.bak", L"other.exe"})
        if (!trial(good, exe, 0)) return 2;
    for (auto scenario : {snapshot, first, next, closing})
        if (!trial(scenario, L"other.exe", -1)) return 3;
    for (auto scenario : {clock_error, backward})
        if (!trial(scenario, L"other.exe", -2)) return 4;
    if (!trial(matching, L"other.exe", 1) || split08(nullptr) != -1) return 5;
    fault = good;
    name = L"probe.exe";
    const DWORD own = 77, other = 42;
    if (measured_loop(&own, 1) || measured_loop(&other, 1) != 1 ||
        measured_loop(&own, 2) != -1 || measured_loop(nullptr, 1) != -1) return 6;
    return 0;
}
