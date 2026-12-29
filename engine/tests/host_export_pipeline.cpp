// host_export_pipeline.cpp -- verifies 3-stage pipeline concurrency, GPU serialization,
// backpressure bounding, and per-item exception isolation.
#include "export_digest.hpp"
#include "export_pipeline.hpp"
#include "platform.hpp"

#include <atomic>
#include <chrono>
#include <fstream>
#include <iostream>
#include <mutex>
#include <semaphore>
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
    std::atomic<int> encode_started{0};
    std::binary_semaphore second_encode{0};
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
            // A slow GPU stage can space jobs farther apart than a fixed sleep.
            // Hold the first encoder until a second worker is active. On a
            // serial regression, time out and let the peak assertion report it.
            const int order = encode_started.fetch_add(1);
            if (order == 0) second_encode.try_acquire_for(std::chrono::seconds(2));
            if (order == 1) second_encode.release();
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

void test_output_collision(const std::filesystem::path& directory) {
    std::filesystem::create_directories(directory);
    const auto path = directory / "destination.tif";
    std::filesystem::remove(path);
    std::string error;
    bool collision = false;
    const bool written = spkhost::write_file_atomic(path, [&](std::FILE* file, std::string&) {
        std::ofstream outside(path, std::ios::binary);
        outside.put('a');
        outside.close();
        require(bool(outside), "fixture failed to create the competing file");
        return std::fputc('b', file) != EOF;
    }, false, error, &collision);
    require(!written && collision, "late destination collision must be reported as such");
    require(std::ifstream(path, std::ios::binary).get() == 'a', "late collision must preserve the competing file");
    require(spkhost::write_file_atomic(path, std::vector<uint8_t>{'b'}, true, error, &collision), "explicit overwrite must succeed");
    require(!collision && std::ifstream(path, std::ios::binary).get() == 'b', "overwrite must commit the expected bytes");
    std::filesystem::remove(path);
    require(std::filesystem::is_empty(directory), "temporary output must be cleaned up after a collision");
}

void test_encoded_identity(const std::filesystem::path& directory) {
    const auto path = directory / "encoded.bin";
    std::string error;
    spkhost::ExportDigest digest;
    const bool saved = spkhost::write_file_atomic(path, [&](std::FILE* file, std::string& why) {
        // Simulate a codec backpatching a header. The final offset is 1,
        // but the complete bytes are "abc", not "xbc" or "xbca".
        require(std::fwrite("xbc", 1, 3, file) == 3 && !std::fseek(file, 0, SEEK_SET) &&
                std::fputc('a', file) != EOF, "backpatch fixture failed");
        return spkhost::digest_export(file, digest, why);
    }, false, error);
    require(saved, "encoding or commit failed");
    require(digest.bytes == 3 &&
            digest.sha256 == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            "receipt must describe the entire backpatched file");
    std::string content;
    std::ifstream(path, std::ios::binary) >> content;
    require(content == "abc", "digest changed output");
    const bool empty = spkhost::write_file_atomic(path, [&](std::FILE* file, std::string& why) {
        return spkhost::digest_export(file, digest, why);
    }, true, error);
    require(!empty && !digest.bytes && digest.sha256.empty(), "failed verification retained a stale receipt");
    require(std::filesystem::file_size(path) == 3, "failed verification must preserve the original");
    std::filesystem::remove(path);
    require(std::filesystem::is_empty(directory), "failed verification leaked a partial");
}

}  // namespace

int main(int argc, char** argv) {
    const auto args = spkhost::utf8_args(argc, argv);
    require(args.size() == 2, "expected the test output directory");
    test_overlap_serialization_and_backpressure();
    test_cpu_pool();
    test_output_collision(spkhost::utf8_path(args[1]));
    test_encoded_identity(spkhost::utf8_path(args[1]));
    std::cout << "host export pipeline: stage concurrency, GPU serialization, isolation and output collision passed\n";
    return 0;
}
