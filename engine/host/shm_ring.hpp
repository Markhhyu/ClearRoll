// shm_ring.hpp -- double/multi-buffered shared memory pixel transport to the Tauri host.
#pragma once

#include <cstddef>
#include <cstdint>
#include <mutex>

namespace spkhost {

class ShmWriter {
public:
    static constexpr size_t kMinPayloadBytes = 64 * 1024;

    struct ReservedSlot {
        uint32_t slot = 0;
        uint8_t* ptr = nullptr;
        size_t capacity = 0;

        bool valid() const { return ptr != nullptr; }
    };

    ShmWriter() = default;
    ~ShmWriter();

    ShmWriter(const ShmWriter&) = delete;
    ShmWriter& operator=(const ShmWriter&) = delete;

    // Opens the shared memory region advertised via SPEKTRALAB_SHM_NAME (Windows)
    // or SPEKTRALAB_SHM_PATH (POSIX). Returns false when unavailable; callers fall
    // back to inline stdout frames.
    bool open_from_env();
    void close();

    // Acquires a free ring slot large enough for `required_bytes` (>= kMinPayloadBytes)
    // and marks it WRITING so callers can write directly into shared memory before
    // calling `publish(slot)` or `abort(slot)`.
    bool try_acquire(size_t required_bytes, ReservedSlot& out);
    void publish(uint32_t slot);
    void abort(uint32_t slot);

    // Copies `len` bytes into a free ring slot and marks it READY. Returns false
    // when unavailable, below kMinPayloadBytes, larger than slot capacity, or
    // when all slots are currently busy.
    bool try_write(const void* data, size_t len, uint32_t& out_slot);

private:
    std::mutex mutex_;
    uint8_t* mapped_ = nullptr;
    size_t mapped_bytes_ = 0;
    uint32_t slot_count_ = 0;
    uint32_t slot_bytes_ = 0;
    uint32_t next_slot_ = 0;
#ifdef _WIN32
    void* handle_ = nullptr;
#endif
};

// RAII guard for a reserved SHM slot so errors or cancellations release the
// slot back to FREE automatically unless `publish()` succeeds.
class ShmSlotGuard {
public:
    explicit ShmSlotGuard(ShmWriter* writer = nullptr) : writer_(writer) {}
    ~ShmSlotGuard() { abort(); }

    ShmSlotGuard(const ShmSlotGuard&) = delete;
    ShmSlotGuard& operator=(const ShmSlotGuard&) = delete;

    uint8_t* reserve(size_t payload_bytes, size_t required_bytes) {
        if (!writer_ || payload_bytes < ShmWriter::kMinPayloadBytes) return nullptr;
        abort();
        ShmWriter::ReservedSlot reserved;
        if (!writer_->try_acquire(required_bytes, reserved)) return nullptr;
        slot_ = reserved;
        payload_bytes_ = payload_bytes;
        published_ = false;
        return slot_.ptr;
    }

    bool valid() const { return slot_.valid() && !published_; }
    uint32_t slot() const { return slot_.slot; }
    size_t payload_bytes() const { return payload_bytes_; }

    void publish() {
        if (writer_ && slot_.valid() && !published_) {
            writer_->publish(slot_.slot);
            published_ = true;
            slot_ = {};
        }
    }

    void abort() {
        if (writer_ && slot_.valid() && !published_) {
            writer_->abort(slot_.slot);
        }
        slot_ = {};
        payload_bytes_ = 0;
        published_ = false;
    }

private:
    ShmWriter* writer_ = nullptr;
    ShmWriter::ReservedSlot slot_;
    size_t payload_bytes_ = 0;
    bool published_ = false;
};

}  // namespace spkhost
