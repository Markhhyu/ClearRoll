// export_pipeline.hpp -- bounded 3-stage producer-consumer pipeline for
// single-host batch exports (parallel CPU decode -> serialized GPU render ->
// parallel CPU encode/write), plus a small CPU worker pool for stateless
// probe/thumbnail calls.
#pragma once

#include <algorithm>
#include <atomic>
#include <condition_variable>
#include <cstddef>
#include <deque>
#include <exception>
#include <functional>
#include <mutex>
#include <thread>
#include <utility>
#include <vector>

namespace spkhost {

template <typename Job, typename DecodedItem, typename RenderedItem>
class ExportPipeline {
public:
    using DecodeFn = std::function<DecodedItem(Job&)>;
    using GpuFn = std::function<RenderedItem(DecodedItem&)>;
    using EncodeFn = std::function<void(RenderedItem&)>;
    using ErrorFn = std::function<void(uint32_t, std::exception_ptr)>;

    ExportPipeline(size_t decode_workers, size_t encode_workers, size_t queue_bound,
                   DecodeFn decode_fn, GpuFn gpu_fn, EncodeFn encode_fn, ErrorFn error_fn)
        : decode_fn_(std::move(decode_fn)),
          gpu_fn_(std::move(gpu_fn)),
          encode_fn_(std::move(encode_fn)),
          error_fn_(std::move(error_fn)),
          queue_bound_(std::max<size_t>(1, queue_bound)) {
        const size_t n_decode = std::max<size_t>(1, decode_workers);
        const size_t n_encode = std::max<size_t>(1, encode_workers);
        decoders_.reserve(n_decode);
        for (size_t i = 0; i < n_decode; ++i) decoders_.emplace_back([this] { decode_loop(); });
        gpu_thread_ = std::thread([this] { gpu_loop(); });
        encoders_.reserve(n_encode);
        for (size_t i = 0; i < n_encode; ++i) encoders_.emplace_back([this] { encode_loop(); });
    }

    ~ExportPipeline() { shutdown(); }

    ExportPipeline(const ExportPipeline&) = delete;
    ExportPipeline& operator=(const ExportPipeline&) = delete;

    void submit(uint32_t job_id, Job job) {
        {
            std::lock_guard<std::mutex> lock(mu1_);
            if (stop_stage1_) return;
            q1_.push_back(Envelope<Job>{job_id, std::move(job)});
        }
        cv1_not_empty_.notify_one();
    }

    void shutdown() {
        bool expected = false;
        if (!shutdown_started_.compare_exchange_strong(expected, true)) return;

        {
            std::lock_guard<std::mutex> lock(mu1_);
            stop_stage1_ = true;
        }
        cv1_not_empty_.notify_all();
        for (auto& t : decoders_) if (t.joinable()) t.join();

        {
            std::lock_guard<std::mutex> lock(mu2_);
            stop_stage2_ = true;
        }
        cv2_not_empty_.notify_all();
        cv2_not_full_.notify_all();
        if (gpu_thread_.joinable()) gpu_thread_.join();

        {
            std::lock_guard<std::mutex> lock(mu3_);
            stop_stage3_ = true;
        }
        cv3_not_empty_.notify_all();
        cv3_not_full_.notify_all();
        for (auto& t : encoders_) if (t.joinable()) t.join();
    }

private:
    template <typename T>
    struct Envelope {
        uint32_t id = 0;
        T value;
    };

    void decode_loop() {
        for (;;) {
            Envelope<Job> item;
            {
                std::unique_lock<std::mutex> lock(mu1_);
                cv1_not_empty_.wait(lock, [this] { return stop_stage1_ || !q1_.empty(); });
                if (q1_.empty()) return;
                item = std::move(q1_.front());
                q1_.pop_front();
            }
            try {
                DecodedItem decoded = decode_fn_(item.value);
                std::unique_lock<std::mutex> lock(mu2_);
                cv2_not_full_.wait(lock, [this] { return stop_stage2_ || q2_.size() < queue_bound_; });
                if (stop_stage2_) continue;
                q2_.push_back(Envelope<DecodedItem>{item.id, std::move(decoded)});
                lock.unlock();
                cv2_not_empty_.notify_one();
            } catch (...) {
                error_fn_(item.id, std::current_exception());
            }
        }
    }

    void gpu_loop() {
        for (;;) {
            Envelope<DecodedItem> item;
            {
                std::unique_lock<std::mutex> lock(mu2_);
                cv2_not_empty_.wait(lock, [this] { return stop_stage2_ || !q2_.empty(); });
                if (q2_.empty()) return;
                item = std::move(q2_.front());
                q2_.pop_front();
                lock.unlock();
                cv2_not_full_.notify_one();
            }
            try {
                RenderedItem rendered = gpu_fn_(item.value);
                std::unique_lock<std::mutex> lock(mu3_);
                cv3_not_full_.wait(lock, [this] { return stop_stage3_ || q3_.size() < queue_bound_; });
                if (stop_stage3_) continue;
                q3_.push_back(Envelope<RenderedItem>{item.id, std::move(rendered)});
                lock.unlock();
                cv3_not_empty_.notify_one();
            } catch (...) {
                error_fn_(item.id, std::current_exception());
            }
        }
    }

    void encode_loop() {
        for (;;) {
            Envelope<RenderedItem> item;
            {
                std::unique_lock<std::mutex> lock(mu3_);
                cv3_not_empty_.wait(lock, [this] { return stop_stage3_ || !q3_.empty(); });
                if (q3_.empty()) return;
                item = std::move(q3_.front());
                q3_.pop_front();
                lock.unlock();
                cv3_not_full_.notify_one();
            }
            try {
                encode_fn_(item.value);
            } catch (...) {
                error_fn_(item.id, std::current_exception());
            }
        }
    }

    DecodeFn decode_fn_;
    GpuFn gpu_fn_;
    EncodeFn encode_fn_;
    ErrorFn error_fn_;
    size_t queue_bound_;

    std::mutex mu1_;
    std::condition_variable cv1_not_empty_;
    std::deque<Envelope<Job>> q1_;
    bool stop_stage1_ = false;

    std::mutex mu2_;
    std::condition_variable cv2_not_empty_;
    std::condition_variable cv2_not_full_;
    std::deque<Envelope<DecodedItem>> q2_;
    bool stop_stage2_ = false;

    std::mutex mu3_;
    std::condition_variable cv3_not_empty_;
    std::condition_variable cv3_not_full_;
    std::deque<Envelope<RenderedItem>> q3_;
    bool stop_stage3_ = false;

    std::vector<std::thread> decoders_;
    std::thread gpu_thread_;
    std::vector<std::thread> encoders_;
    std::atomic<bool> shutdown_started_{false};
};

template <typename Task>
class CpuWorkPool {
public:
    using RunFn = std::function<void(Task&)>;
    using ErrorFn = std::function<void(uint32_t, std::exception_ptr)>;

    CpuWorkPool(size_t workers, RunFn run_fn, ErrorFn error_fn)
        : run_fn_(std::move(run_fn)), error_fn_(std::move(error_fn)) {
        const size_t n = std::max<size_t>(1, workers);
        threads_.reserve(n);
        for (size_t i = 0; i < n; ++i) threads_.emplace_back([this] { loop(); });
    }

    ~CpuWorkPool() { shutdown(); }

    CpuWorkPool(const CpuWorkPool&) = delete;
    CpuWorkPool& operator=(const CpuWorkPool&) = delete;

    void submit(uint32_t id, Task task, bool foreground = false) {
        {
            std::lock_guard<std::mutex> lock(mu_);
            if (stop_) return;
            if (foreground) queue_.push_front(Item{id, std::move(task)});
            else queue_.push_back(Item{id, std::move(task)});
        }
        cv_.notify_one();
    }

    void shutdown() {
        bool expected = false;
        if (!shutdown_started_.compare_exchange_strong(expected, true)) return;
        {
            std::lock_guard<std::mutex> lock(mu_);
            stop_ = true;
        }
        cv_.notify_all();
        for (auto& t : threads_) if (t.joinable()) t.join();
    }

private:
    struct Item {
        uint32_t id = 0;
        Task task;
    };

    void loop() {
        for (;;) {
            Item item;
            {
                std::unique_lock<std::mutex> lock(mu_);
                cv_.wait(lock, [this] { return stop_ || !queue_.empty(); });
                if (queue_.empty()) return;
                item = std::move(queue_.front());
                queue_.pop_front();
            }
            try {
                run_fn_(item.task);
            } catch (...) {
                error_fn_(item.id, std::current_exception());
            }
        }
    }

    RunFn run_fn_;
    ErrorFn error_fn_;
    std::mutex mu_;
    std::condition_variable cv_;
    std::deque<Item> queue_;
    bool stop_ = false;
    std::vector<std::thread> threads_;
    std::atomic<bool> shutdown_started_{false};
};

}  // namespace spkhost
