// Research-only x64 guard. No process list or identity leaves this module.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <cstdint>
#include <cstring>
#include <initializer_list>

namespace basic {
struct Entry {
    ULONG next;
    HANDLE pid, parent;
    ULONG64 sequence;
    USHORT length, maximum;
    const wchar_t* name;
};
static_assert(sizeof(Entry) == 48 && sizeof(wchar_t) == 2);
using Query = LONG (NTAPI*)(ULONG, void*, ULONG, ULONG*);
constexpr ULONG basic_info = 252;
constexpr ULONG limit = 1024 * 1024;

int inspect(const unsigned char* bytes, ULONG used, DWORD self, DWORD allowed) {
    if (used > limit || used < sizeof(Entry)) return -1;
    struct Seen {
        DWORD keys[32768]{};
        ~Seen() { SecureZeroMemory(keys, sizeof keys); }
        bool add(DWORD id) {
            unsigned index = (id * 2654435761U) >> 17;
            // At most limit/48 records can fit. The table cannot be full.
            while (keys[index]) {
                if (keys[index] == id) return false;
                index = (index + 1) % 32768;
            }
            keys[index] = id;
            return true;
        }
    } seen;
    bool idle = false, caller = false;
    for (ULONG offset = 0;;) {
        Entry entry{};
        std::memcpy(&entry, bytes + offset, sizeof entry);
        const auto remaining = used - offset;
        const auto stride = entry.next ? entry.next : remaining;
        if (stride < sizeof entry || stride > remaining ||
            (entry.next && (stride % 8 || remaining-stride < sizeof entry))) return -1;
        const auto pid = reinterpret_cast<uintptr_t>(entry.pid);
        if (pid > MAXDWORD || (pid && !seen.add(static_cast<DWORD>(pid)))) return -1;
        if (!pid) {
            if (idle || offset) return -1;
            idle = true;
        }
        if (pid == self) {
            if (caller) return -1;
            caller = true;
        }
        if (entry.length) {
            const auto ptr = reinterpret_cast<uintptr_t>(entry.name);
            const auto start = reinterpret_cast<uintptr_t>(bytes + offset);
            if (entry.length % 2 || entry.maximum % 2 || entry.maximum < entry.length ||
                ptr % 2 || ptr < start + sizeof entry || ptr > start + stride ||
                entry.maximum > start + stride - ptr) return -1;
            const int len = entry.length / 2;
            for (int i=0; i<len; ++i) {
                const auto c = entry.name[i];
                if (!c || c == L'\\' || c == L'/') return -1;
            }
            if (!allowed || pid != allowed) {
                for (const auto* name : {L"clearroll-host.exe", L"probe.exe", L"cc1plus.exe",
                                         L"spk_segment_bench.exe"}) {
                    const auto cmp = CompareStringOrdinal(entry.name, len, name, -1, TRUE);
                    if (!cmp) return -1;
                    if (cmp == CSTR_EQUAL) return 1;
                }
            }
        } else if (pid || entry.maximum || entry.name) return -1;
        if (!entry.next) {
            const auto end = reinterpret_cast<uintptr_t>(bytes) + used;
            const auto data_end = reinterpret_cast<uintptr_t>(entry.name) + entry.maximum;
            return idle && caller && end >= data_end && end-data_end < 8 ? 0 : -1;
        }
        offset += stride;
    }
}

using Stamp = BOOL (WINAPI*)(LARGE_INTEGER*);

int fresh(Query query, Stamp stamp, DWORD allowed, long long* parts) {
    if (!query || (parts && !stamp)) return -1;
    // Zero on every return, including errors. Never retain a prior response.
    alignas(8) static thread_local unsigned char storage[limit];
    LARGE_INTEGER q[4]{};
    if (parts && !stamp(q)) return -2;
    ULONG used = 0;
    auto status = query(basic_info, storage, limit, &used);
    bool valid = !parts || stamp(q+1);
    int result = status == 0 && valid ? inspect(storage, used, GetCurrentProcessId(), allowed) : -1;
    if (parts && !stamp(q+2)) valid = false;
    SecureZeroMemory(storage, limit);
    if (!parts) return result;
    if (!stamp(q+3) || !valid) return -2;
    if (result) return result;
    for (int i=0; i<3; ++i) {
        if (q[i].QuadPart < 0 || q[i+1].QuadPart < q[i].QuadPart) return -2;
        parts[i] = q[i+1].QuadPart - q[i].QuadPart;
    }
    return 0;
}
}

extern "C" __declspec(dllexport) int check_basic(DWORD allowed, long long* parts) {
    static const auto query = [] {
        auto lib = GetModuleHandleW(L"ntdll.dll");
        auto function = lib ? GetProcAddress(lib, "NtQuerySystemInformation") : nullptr;
        basic::Query api = nullptr;
        static_assert(sizeof api == sizeof function);
        std::memcpy(&api, &function, sizeof api);
        return api;
    }();
    return basic::fresh(query, QueryPerformanceCounter, allowed, parts);
}
