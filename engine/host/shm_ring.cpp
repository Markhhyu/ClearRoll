#include "shm_ring.hpp"

#include <atomic>
#include <cstdlib>
#include <cstring>
#include <vector>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#else
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#endif

namespace spkhost {
namespace {

constexpr size_t kHeaderBytes = 64;
constexpr uint32_t kMagic = 0x53504B53u;
constexpr uint32_t kVersion = 1u;
constexpr uint32_t kStateFree = 0u;
constexpr uint32_t kStateReady = 1u;
constexpr uint32_t kStateWriting = 2u;

uint32_t read_u32(const uint8_t* p) {
    uint32_t v = 0;
    std::memcpy(&v, p, sizeof(v));
    return v;
}

}  // namespace

namespace {
const char* env_first(const char* primary, const char* legacy) {
    if (const char* v = std::getenv(primary); v && *v) return v;
    if (const char* v = std::getenv(legacy); v && *v) return v;
    return nullptr;
}
}  // namespace

ShmWriter::~ShmWriter() { close(); }

bool ShmWriter::open_from_env() {
    close();
    std::lock_guard<std::mutex> lock(mutex_);

#ifdef _WIN32
    const char* name = env_first("CLEARROLL_SHM_NAME", "SPEKTRALAB_SHM_NAME");
    if (!name || !*name) return false;
    const int needed = MultiByteToWideChar(CP_UTF8, 0, name, -1, nullptr, 0);
    if (needed <= 0) return false;
    std::vector<wchar_t> wname(static_cast<size_t>(needed));
    if (MultiByteToWideChar(CP_UTF8, 0, name, -1, wname.data(), needed) <= 0) return false;

    HANDLE handle = OpenFileMappingW(FILE_MAP_ALL_ACCESS, FALSE, wname.data());
    if (!handle) return false;
    void* view = MapViewOfFile(handle, FILE_MAP_ALL_ACCESS, 0, 0, 0);
    if (!view) {
        CloseHandle(handle);
        return false;
    }
    MEMORY_BASIC_INFORMATION mbi{};
    if (VirtualQuery(view, &mbi, sizeof(mbi)) == 0 || mbi.RegionSize < kHeaderBytes) {
        UnmapViewOfFile(view);
        CloseHandle(handle);
        return false;
    }
    handle_ = handle;
    mapped_ = static_cast<uint8_t*>(view);
    mapped_bytes_ = mbi.RegionSize;
#else
    const char* path = env_first("CLEARROLL_SHM_PATH", "SPEKTRALAB_SHM_PATH");
    if (!path || !*path) return false;
    const int fd = ::open(path, O_RDWR);
    if (fd < 0) return false;
    struct stat st {};
    if (::fstat(fd, &st) != 0 || st.st_size < static_cast<off_t>(kHeaderBytes)) {
        ::close(fd);
        return false;
    }
    const size_t bytes = static_cast<size_t>(st.st_size);
    void* view = ::mmap(nullptr, bytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    ::close(fd);
    if (view == MAP_FAILED || !view) return false;
    mapped_ = static_cast<uint8_t*>(view);
    mapped_bytes_ = bytes;
#endif

    const uint32_t magic = read_u32(mapped_ + 0);
    const uint32_t version = read_u32(mapped_ + 4);
    const uint32_t slot_count = read_u32(mapped_ + 8);
    const uint32_t slot_bytes = read_u32(mapped_ + 12);
    if (magic != kMagic || version != kVersion || slot_count < 1 || slot_count > 8 ||
        slot_bytes < kMinPayloadBytes ||
        mapped_bytes_ < kHeaderBytes + static_cast<size_t>(slot_count) * slot_bytes) {
#ifdef _WIN32
        if (mapped_) {
            UnmapViewOfFile(mapped_);
            mapped_ = nullptr;
        }
        if (handle_) {
            CloseHandle(static_cast<HANDLE>(handle_));
            handle_ = nullptr;
        }
#else
        if (mapped_ && mapped_bytes_ > 0) {
            ::munmap(mapped_, mapped_bytes_);
            mapped_ = nullptr;
        }
#endif
        mapped_bytes_ = 0;
        slot_count_ = 0;
        slot_bytes_ = 0;
        next_slot_ = 0;
        return false;
    }
    slot_count_ = slot_count;
    slot_bytes_ = slot_bytes;
    next_slot_ = 0;
    return true;
}

void ShmWriter::close() {
    std::lock_guard<std::mutex> lock(mutex_);
#ifdef _WIN32
    if (mapped_) {
        UnmapViewOfFile(mapped_);
        mapped_ = nullptr;
    }
    if (handle_) {
        CloseHandle(static_cast<HANDLE>(handle_));
        handle_ = nullptr;
    }
#else
    if (mapped_ && mapped_bytes_ > 0) {
        ::munmap(mapped_, mapped_bytes_);
        mapped_ = nullptr;
    }
#endif
    mapped_bytes_ = 0;
    slot_count_ = 0;
    slot_bytes_ = 0;
    next_slot_ = 0;
}

bool ShmWriter::try_acquire(size_t required_bytes, ReservedSlot& out) {
    out = ReservedSlot{};
    if (required_bytes < kMinPayloadBytes) return false;
    std::lock_guard<std::mutex> lock(mutex_);
    if (!mapped_ || required_bytes > slot_bytes_ || slot_count_ == 0) {
        return false;
    }
    for (uint32_t i = 0; i < slot_count_; ++i) {
        const uint32_t idx = (next_slot_ + i) % slot_count_;
        auto* state_ptr = reinterpret_cast<uint32_t*>(mapped_ + 16 + static_cast<size_t>(idx) * 4);
        std::atomic_ref<uint32_t> state(*state_ptr);
        uint32_t expected = kStateFree;
        if (state.compare_exchange_strong(expected, kStateWriting,
                                          std::memory_order_acq_rel,
                                          std::memory_order_acquire)) {
            out.slot = idx;
            out.ptr = mapped_ + kHeaderBytes + static_cast<size_t>(idx) * slot_bytes_;
            out.capacity = slot_bytes_;
            return true;
        }
    }
    return false;
}

void ShmWriter::publish(uint32_t slot) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (!mapped_ || slot >= slot_count_) return;
    auto* state_ptr = reinterpret_cast<uint32_t*>(mapped_ + 16 + static_cast<size_t>(slot) * 4);
    std::atomic_ref<uint32_t> state(*state_ptr);
    state.store(kStateReady, std::memory_order_release);
    next_slot_ = (slot + 1) % slot_count_;
}

void ShmWriter::abort(uint32_t slot) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (!mapped_ || slot >= slot_count_) return;
    auto* state_ptr = reinterpret_cast<uint32_t*>(mapped_ + 16 + static_cast<size_t>(slot) * 4);
    std::atomic_ref<uint32_t> state(*state_ptr);
    state.store(kStateFree, std::memory_order_release);
}

bool ShmWriter::try_write(const void* data, size_t len, uint32_t& out_slot) {
    if (!data || len < kMinPayloadBytes) return false;
    ReservedSlot reserved;
    if (!try_acquire(len, reserved)) return false;
    std::memcpy(reserved.ptr, data, len);
    publish(reserved.slot);
    out_slot = reserved.slot;
    return true;
}

}  // namespace spkhost
