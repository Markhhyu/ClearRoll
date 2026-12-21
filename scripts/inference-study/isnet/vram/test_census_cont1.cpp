#define main original_controls
#include "test_census08.cpp"
#undef main
namespace mock {
#define CONT1_MOCK
#include "census_cont1.cpp"
}
int main() {
    using namespace mock;
    if (original_controls()) return 10;
    long long result[96]{};
    if (!drain_cont1(result, 0) || !drain_cont1(result, 1)) return 11;
    for (auto f : {snapshot, first, next, closing, matching, backward, clock_error, good}) {
        name = f == good ? L"Probe.exe" : L"other.exe";
        fault = f;
        stamps = closed = 0;
        if (collect_cont1() >= 0 || closed != (f != snapshot)) return 12;
    }
    name = L"other.exe";
    for (int i = 0; i < 32; ++i)
        if (collect_cont1() != 30) return 13;
    if (collect_cont1() != -3 || !drain_cont1(nullptr, 32) ||
            !drain_cont1(result, 31) || drain_cont1(result, 32)) return 14;
    for (auto n : result) if (n != 10) return 15;
    if (!drain_cont1(result, 32)) return 16;
    return collect_cont1() != 30 || drain_cont1(result, 1);
}
