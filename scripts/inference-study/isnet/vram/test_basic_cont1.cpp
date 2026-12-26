// Synthetic records and return codes. This test never queries a real list.
#include "basic_cont1.cpp"
#include <cwchar>
#include <cassert>

namespace {
using basic::Entry;
const wchar_t* fixture = L"normal.exe";
int scenario = 0;
int calls = 0;
int ticks = 0;
unsigned char* last = nullptr;

void fill(unsigned char* buf, ULONG next, DWORD pid, const wchar_t* label) {
    Entry e{};
    e.pid = reinterpret_cast<HANDLE>(static_cast<uintptr_t>(pid));
    e.next = next;
    if (label) {
        e.name = reinterpret_cast<wchar_t*>(buf + sizeof e);
        e.length = std::wcslen(label)*2;
        e.maximum = e.length+2;
        std::memcpy(buf + sizeof e, label, e.maximum);
    }
    std::memcpy(buf, &e, sizeof e);
}

LONG NTAPI fake(ULONG kind, void* buffer, ULONG limit, ULONG* length) {
    assert(kind == 252 && limit >= 304);
    ++calls;
    last = static_cast<unsigned char*>(buffer);
    *length = 176+sizeof(Entry)+2*(1+std::wcslen(fixture));
    fill(last, 48, 0, nullptr);
    fill(last+48, 128, GetCurrentProcessId(), L"control.exe");
    fill(last+176, 0, 77, fixture);
    Entry e{};
    std::memcpy(&e, last+176, sizeof e);
    switch (scenario) {
    case 1: return -1;
    case 18: e.pid = reinterpret_cast<HANDLE>(static_cast<uintptr_t>(GetCurrentProcessId())); break;
    case 19: *length = 304; break;
    case 2: *length = limit+1; break;
    case 3: *length = 0; break;
    case 4: e.next = 64; break;
    case 5: e.next = 112; break;
    case 6: e.next = 7; break;
    case 7: e.name = nullptr; break;
    case 8: e.length |= 1; break;
    case 9: e.maximum = 0; break;
    case 10: e.length = 0; break;
    case 11: e.maximum = 256; break;
    case 12: e.pid = nullptr; break;
    case 13: fill(last+48, 128, 55, L"other.exe"); break;
    case 14: fill(last, 48, 12, nullptr); break;
    case 15: last[176+sizeof e+2] = 0; break;
    }
    std::memcpy(last+176, &e, sizeof e);
    return 0;
}

BOOL WINAPI stamp(LARGE_INTEGER* q) {
    ++ticks;
    q->QuadPart = scenario == 17 && ticks%4 == 3 ? 0 : ticks;
    return scenario != 16;
}

int run(DWORD allowed=0, bool instrumented=false) {
    long long parts[3]{};
    const int before = calls;
    ticks = 0;
    int status = basic::fresh(fake, stamp, allowed, instrumented ? parts : nullptr);
    assert(calls == before + 1);
    for (int i=0; i<304; ++i) assert(!last[i]);
    if (!status && instrumented) assert(parts[0]==1 && parts[1]==1 && parts[2]==1);
    return status;
}
}

int main() {
    assert(basic::fresh(nullptr, stamp, 0, nullptr) < 0);
    for (bool clocked : {false,true}) {
        for (auto* n : {L"CLEARROLL-HOST.EXE",L"Probe.Exe",L"cc1plus.exe",L"spk_segment_bench.exe"}) {
            fixture = n;
            assert(run(0,clocked) == 1 && run(77,clocked) == 0 && run(78,clocked) == 1);
        }
        for (auto* n : {L"probe.exe.txt", L"aproBe.exe", L"other.exe"}) {
            fixture = n;
            assert(run(0,clocked) == 0);
        }
    }
    for (scenario=1; scenario<=15; ++scenario) assert(run() < 0);
    for (scenario=18; scenario<=19; ++scenario) assert(run() < 0);
    scenario = 16;
    long long parts[3]{};
    assert(basic::fresh(fake, stamp, 0, parts) < 0);
    scenario = 17;
    assert(run(0,true) < 0);
}
