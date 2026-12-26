// Research-only implementation of the existing Toolhelp census.
// One bounded list of allowed PIDs in. No names, handles or IDs out.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <tlhelp32.h>
#include <initializer_list>

namespace {
bool blocked(const wchar_t* name) {
    for (const auto* target : {L"clearroll-host.exe", L"probe.exe", L"cc1plus.exe",
                               L"spk_segment_bench.exe"}) {
        const int result = CompareStringOrdinal(name, -1, target, -1, TRUE);
        if (!result || result == CSTR_EQUAL) return true;
    }
    return false;
}
}

extern "C" __declspec(dllexport) int census(const DWORD* allowed, DWORD count) {
    if (count > 1 || (count && !allowed)) return -1;
    HANDLE h = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (h == INVALID_HANDLE_VALUE) return -1;
    PROCESSENTRY32W entry{};
    entry.dwSize = sizeof(entry);
    int result = -1;
    if (Process32FirstW(h, &entry)) {
        for (;;) {
            if ((!count || entry.th32ProcessID != allowed[0]) && blocked(entry.szExeFile)) {
                result = 1;
                break;
            }
            if (!Process32NextW(h, &entry)) {
                if (GetLastError() == ERROR_NO_MORE_FILES) result = 0;
                break;
            }
        }
    }
    return CloseHandle(h) ? result : -1;
}
