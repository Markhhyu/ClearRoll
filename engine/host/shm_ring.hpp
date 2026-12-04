// shm_ring.hpp -- double-buffered shared memory pixel transport to the Tauri host.
#pragma once

#include <cstddef>
#include <cstdint>

namespace spkhost {

class ShmWriter {
public:
    static constexpr size_t kMinPayloadBytes = 64 * 1024;

    ShmWriter() = default;
    ~ShmWriter();

    ShmWriter(const ShmWriter&) = delete;
    ShmWriter& operator=(const ShmWriter&) = delete;

    // Opens the shared memory region advertised via SPEKTRALAB_SHM_NAME (Windows)
    // or SPEKTRALAB_SHM_PATH (POSIX). Returns false when unavailable; callers fall
    // back to inline stdout frames.
    bool open_from_env();
    void close();

    // Copies `len` bytes into a free ring slot and marks it READY. Returns false
    // when unavailable, below kMinPayloadBytes, larger than slot capacity, or
    // when all slots are currently busy.
    bool try_write(const void* data, size_t len, uint32_t& out_slot);

private:
    uint8_t* mapped_ = nullptr;
    size_t mapped_bytes_ = 0;
    uint32_t slot_count_ = 0;
    uint32_t slot_bytes_ = 0;
    uint32_t next_slot_ = 0;
#ifdef _WIN32
    void* handle_ = nullptr;
#endif
};

}  // namespace spkhost
