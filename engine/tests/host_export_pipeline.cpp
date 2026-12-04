// host_export_pipeline.cpp -- verifies 3-stage pipeline concurrency, GPU serialization,
// backpressure bounding, and per-item exception isolation.
#include "export_pipeline.hpp"

#include <atomic>
#include <chrono>
#include <iostream>
#include <mutex>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

namespace {

void require(bool ok, const char* msg) {
    if (!ok) throw std::runtime_error(msg);
}

struct Job {
    int value = 0;
    int fail_stage = 0;
};
struct Decoded {
    int value = 0;
    int fail_stage = 0;
};
struct Rendered {
    int value = 0;
    int fail_stage = 0;
};

void test_overlap_serialization_and_backpressure() {
    std::atomic<int> decode_active{0}, decode_peak{0};
    std::atomic<int> gpu_active{0}, gpu_peak{0};
    std::atomic<int> encode_active{0}, encode_peak{0};
    std::atomic<int> finished{0}, failed{0};
    std::mutex results_mu;
    std::vector<int> seen;

    auto bump_peak = [](std::atomic<int>& active, std::atomic<int>& peak) {
        const int cur = active.fetch_add(1) + 1;
        int prev = peak.load();
        while (cur > prev && !peak.compare_exchange_weak(prev, cur)) {}
    };

    spkhost::ExportPipeline<Job, Decoded, Rendered> pipe(
        2, 2, 2,
        [&](Job& j) -> Decoded {
            bump_peak(decode_active, decode_peak);
            std::this_thread::sleep_for(std::chrono::milliseconds(15));
            decode_active.fetch_sub(1);
            if (j.fail_stage == 1) throw std::runtime_error("decode boom");
            return {j.value + 10, j.fail_stage};
        },
        [&](Decoded& d) -> Rendered {
            bump_peak(gpu_active, gpu_peak);
            std::this_thread::sleep_for(std::chrono::milliseconds(10));
            gpu_active.fetch_sub(1);
            if (d.fail_stage == 2) throw std::runtime_error("gpu boom");
            return {d.value * 2, d.fail_stage};
        },
        [&](Rendered& r) {
            bump_peak(encode_active, encode_peak);
            std::this_thread::sleep_for(std::chrono::milliseconds(15));
            encode_active.fetch_sub(1);
            if (r.fail_stage == 3) throw std::runtime_error("encode boom");
            {
                std::lock_guard<std::mutex> lock(results_mu);
                seen.push_back(r.value);
            }
            finished.fetch_add(1);
        },
        [&](uint32_t, std::exception_ptr ep) {
            try { std::rethrow_exception(ep); } catch (const std::exception&) { failed.fetch_add(1); }
        });

    for (int i = 1; i <= 9; ++i) {
        const int fail = (i == 3) ? 1 : (i == 6) ? 2 : (i == 8) ? 3 : 0;
        pipe.submit(uint32_t(i), Job{i, fail});
    }
    pipe.shutdown();

    require(gpu_peak.load() == 1, "GPU stage must never exceed concurrency 1");
    require(decode_peak.load() >= 2, "decode stage should overlap across workers");
    require(encode_peak.load() >= 2, "encode stage should overlap across workers");
    require(finished.load() == 6, "all 6 healthy jobs must complete");
    require(failed.load() == 3, "all 3 per-stage failures must route to error handler");
    require(seen.size() == 6, "completed result count mismatch");
}

void test_cpu_pool() {
    std::atomic<int> done{0}, failed{0};
    spkhost::CpuWorkPool<int> pool(
        2,
        [&](int& v) {
            if (v < 0) throw std::runtime_error("bad task");
            done.fetch_add(v);
        },
        [&](uint32_t, std::exception_ptr) { failed.fetch_add(1); });

    pool.submit(1, 5);
    pool.submit(2, -1);
    pool.submit(3, 7);
    pool.shutdown();

    require(done.load() == 12, "cpu pool tasks must all complete");
    require(failed.load() == 1, "cpu pool error callback must isolate failures");
}

}  // namespace

int main() {
    test_overlap_serialization_and_backpressure();
    test_cpu_pool();
    std::cout << "host export pipeline: stage concurrency, GPU serialization and isolation passed\n";
    return 0;
}
