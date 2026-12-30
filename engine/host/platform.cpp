#include "platform.hpp"

#include <atomic>
#include <cerrno>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <thread>
#ifndef _WIN32
#include <sys/mman.h>
#endif

#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#include <process.h>
#include <share.h>
#include <sys/stat.h>
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#else
#include <fcntl.h>
#include <sys/stat.h>
#ifdef __linux__
#include <sys/syscall.h>
#endif
#include <unistd.h>
#endif

namespace spkhost {

namespace {
// 32-byte alignment: libjpeg-turbo's SIMD kernels fault on a 16-byte-aligned
// row (MOVAPS). malloc is only 16-byte aligned, so a fixed-size header in
// front of the block would hand back a 16-byte pointer. Over-allocate, then
// place the header so the user pointer is 32-byte aligned, and remember the
// real block for free.
struct alignas(32) HostAllocHdr {
    uint32_t magic;
    uint32_t huge;
    size_t payload;
    size_t map_bytes;
    void* block;
};
static_assert(sizeof(HostAllocHdr) == 32, "host image header must be 32 bytes");
constexpr uint32_t kHostAllocMagic = 0xA11CB10Cu;
constexpr size_t kHostAllocHuge = size_t(1) << 20;

HostAllocHdr* host_alloc_header(void* ptr) {
    if (!ptr) return nullptr;
    auto* header = reinterpret_cast<HostAllocHdr*>(ptr) - 1;
    return header->magic == kHostAllocMagic ? header : nullptr;
}

void* host_place(void* block, size_t payload, bool huge, size_t map_bytes) {
    const auto base = reinterpret_cast<uintptr_t>(block);
    const auto user = (base + sizeof(HostAllocHdr) + 31u) & ~uintptr_t(31);
    auto* header = reinterpret_cast<HostAllocHdr*>(user) - 1;
    header->magic = kHostAllocMagic;
    header->huge = huge ? 1u : 0u;
    header->payload = payload;
    header->map_bytes = map_bytes;
    header->block = block;
    return reinterpret_cast<void*>(user);
}
}

void* host_image_alloc(size_t bytes) {
    if (bytes == 0) bytes = 1;
    // 31 extra bytes so the user pointer can be rounded up to 32.
    const size_t total = bytes + sizeof(HostAllocHdr) + 31;
    if (bytes >= kHostAllocHuge) {
#ifdef _WIN32
        void* block = VirtualAlloc(nullptr, total, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
#else
        void* block = mmap(nullptr, total, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        if (block == MAP_FAILED) block = nullptr;
#endif
        if (!block) return nullptr;
        return host_place(block, bytes, true, total);
    }
    void* block = std::malloc(total);
    if (!block) return nullptr;
    return host_place(block, bytes, false, 0);
}

void host_image_free(void* ptr) {
    HostAllocHdr* header = host_alloc_header(ptr);
    if (!header) return;
    void* block = header->block;
    const bool huge = header->huge != 0;
    const size_t map_bytes = header->map_bytes;
    header->magic = 0;
    if (huge) {
#ifdef _WIN32
        VirtualFree(block, 0, MEM_RELEASE);
#else
        munmap(block, map_bytes);
#endif
    } else {
        std::free(block);
    }
}

void* host_image_realloc(void* ptr, size_t bytes) {
    if (!ptr) return host_image_alloc(bytes);
    HostAllocHdr* header = host_alloc_header(ptr);
    if (!header) return nullptr;
    if (bytes <= header->payload && !header->huge) {
        header->payload = bytes;
        return ptr;
    }
    void* next = host_image_alloc(bytes);
    if (!next) return nullptr;
    const size_t have = header->payload;
    std::memcpy(next, ptr, have < bytes ? have : bytes);
    host_image_free(ptr);
    return next;
}

std::filesystem::path utf8_path(const std::string& utf8) {
    std::u8string u(utf8.begin(), utf8.end());
    return std::filesystem::path(u);
}

std::string path_utf8(const std::filesystem::path& path) {
    const std::u8string u = path.u8string();
    return std::string(u.begin(), u.end());
}

void set_binary_stdio() {
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
#endif
}

std::FILE* open_file(const std::filesystem::path& path, const char* mode) {
#ifdef _WIN32
    std::wstring wmode(mode, mode + std::char_traits<char>::length(mode));
    return _wfopen(path.c_str(), wmode.c_str());
#else
    return std::fopen(path.c_str(), mode);
#endif
}

bool read_file(const std::filesystem::path& path, std::vector<uint8_t>& out, std::string& error) {
    std::FILE* f = open_file(path, "rb");
    if (!f) { error = "cannot open " + path_utf8(path); return false; }
    out.clear();
    uint8_t chunk[1 << 16];
    size_t n;
    while ((n = std::fread(chunk, 1, sizeof chunk, f)) > 0) out.insert(out.end(), chunk, chunk + n);
    const bool bad = std::ferror(f) != 0;
    std::fclose(f);
    if (bad) { error = "read failed: " + path_utf8(path); return false; }
    return true;
}

static int process_id() {
#ifdef _WIN32
    return _getpid();
#else
    return int(getpid());
#endif
}

// Keep the fields and serialization in sync with desktop/src-tauri/src/source_revision.rs.
std::string source_file_revision(const std::filesystem::path& path) {
#ifdef _WIN32
    const HANDLE file = CreateFileW(path.c_str(), FILE_READ_ATTRIBUTES,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr, OPEN_EXISTING, 0, nullptr);
    if (file == INVALID_HANDLE_VALUE) return {};
    FILE_BASIC_INFO times{};
    BY_HANDLE_FILE_INFORMATION info{};
    const bool ok = GetFileInformationByHandle(file, &info) &&
        GetFileInformationByHandleEx(file, FileBasicInfo, &times, sizeof(times));
    CloseHandle(file);
    if (!ok || (info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) ||
        (info.nFileIndexHigh == 0 && info.nFileIndexLow == 0) || times.ChangeTime.QuadPart == 0) return {};
    const uint64_t index = (uint64_t(info.nFileIndexHigh) << 32) | info.nFileIndexLow;
    const uint64_t size = (uint64_t(info.nFileSizeHigh) << 32) | info.nFileSizeLow;
    return std::to_string(info.dwVolumeSerialNumber) + ":" + std::to_string(index) + ":" +
        std::to_string(size) + ":" + std::to_string(times.CreationTime.QuadPart) + ":" +
        std::to_string(times.LastWriteTime.QuadPart) + ":" + std::to_string(times.ChangeTime.QuadPart);
#else
    struct stat info{};
    if (::stat(path.c_str(), &info) != 0 || !S_ISREG(info.st_mode) || !info.st_ino) return {};
    const auto& modified = info.st_mtim;
    const auto& changed = info.st_ctim;
    return std::to_string(info.st_dev) + ":" + std::to_string(info.st_ino) + ":" +
        std::to_string(info.st_size) + ":" + std::to_string(modified.tv_sec) + ":" +
        std::to_string(modified.tv_nsec) + ":" + std::to_string(changed.tv_sec) + ":" +
        std::to_string(changed.tv_nsec);
#endif
}

// The encoder can seek and read back its own file. Never follow a pre-existing
// partial name (including links), or reopen the destination for a receipt.
static std::FILE* create_partial(const std::filesystem::path& partial) {
#ifdef _WIN32
    // Some Windows runtimes do not implement fopen's exclusive 'x' flag.
    const int fd = _wsopen(partial.c_str(), _O_CREAT | _O_EXCL | _O_RDWR | _O_BINARY | _O_NOINHERIT,
                           _SH_DENYRW, _S_IREAD | _S_IWRITE);
    if (fd < 0) return nullptr;
    std::FILE* file = _fdopen(fd, "w+b");
    if (!file) {
        _close(fd);
        std::error_code ignored;
        std::filesystem::remove(partial, ignored);
    }
    return file;
#else
    return std::fopen(partial.c_str(), "w+bx");
#endif
}

bool write_file_atomic(const std::filesystem::path& path, const std::vector<uint8_t>& bytes,
                       bool overwrite, std::string& error, bool* destination_exists) {
    return write_file_atomic(path, [&](std::FILE* f, std::string&) {
        return bytes.empty() || std::fwrite(bytes.data(), 1, bytes.size(), f) == bytes.size();
    }, overwrite, error, destination_exists);
}

bool write_file_atomic(const std::filesystem::path& path,
                       const std::function<bool(std::FILE*, std::string&)>& writer,
                       bool overwrite, std::string& error, bool* destination_exists) {
    namespace fs = std::filesystem;
    static std::atomic<unsigned> counter{0};
    std::error_code ec;
    if (destination_exists) *destination_exists = false;
    auto collision = [&]() {
        if (destination_exists) *destination_exists = true;
        error = "destination exists: " + path_utf8(path);
        return false;
    };
    if (!overwrite && fs::exists(path, ec)) return collision();
    const fs::path dir = path.has_parent_path() ? path.parent_path() : fs::path(".");
    if (!fs::is_directory(dir, ec)) {
        error = "destination folder does not exist: " + path_utf8(dir);
        return false;
    }
    const std::string prefix = "." + path_utf8(path.filename()) + ".partial-" + std::to_string(process_id()) + "-";
    fs::path partial;
    std::FILE* f = nullptr;
    for (unsigned attempt = 0; attempt < 16; ++attempt) {
        partial = dir / utf8_path(prefix + std::to_string(counter++));
        f = create_partial(partial);
        if (f || errno != EEXIST) break; // A previous process may have used the same PID.
    }
    if (!f) { error = "cannot create " + path_utf8(partial); return false; }
    bool wrote = false;
    try { wrote = writer(f, error) && !std::ferror(f); }
    catch (...) { std::fclose(f); fs::remove(partial, ec); throw; }
    const bool closed = std::fclose(f) == 0;
    if (!wrote || !closed) {
        fs::remove(partial, ec);
        if (error.empty()) error = "write failed: " + path_utf8(partial);
        return false;
    }
#ifdef _WIN32
    const DWORD flags = MOVEFILE_WRITE_THROUGH | (overwrite ? MOVEFILE_REPLACE_EXISTING : 0);
    if (!MoveFileExW(partial.c_str(), path.c_str(), flags)) {
        const DWORD code = GetLastError();
        fs::remove(partial, ec);
        if (!overwrite && (code == ERROR_ALREADY_EXISTS || code == ERROR_FILE_EXISTS || fs::exists(path, ec)))
            return collision();
        error = "rename into place failed (" + std::to_string(code) + "): " + path_utf8(path);
        return false;
    }
#else
    if (!overwrite) {
        // Both operations refuse to replace a file created while encoding.
        // Linux can also use a no-replace rename on filesystems without links.
        if (::link(partial.c_str(), path.c_str()) != 0) {
            int code = errno;
#if defined(__linux__) && defined(SYS_renameat2)
            if (code != EEXIST) {
                constexpr unsigned no_replace = 1; // Linux RENAME_NOREPLACE
                if (::syscall(SYS_renameat2, AT_FDCWD, partial.c_str(), AT_FDCWD, path.c_str(), no_replace) == 0)
                    return true;
                code = errno;
            }
#endif
            fs::remove(partial, ec);
            if (code == EEXIST) return collision();
            error = "cannot commit without overwriting (" + std::to_string(code) + "): " + path_utf8(path);
            return false;
        }
        fs::remove(partial, ec);
    } else {
        fs::rename(partial, path, ec);
        if (ec) {
            fs::remove(partial, ec);
            error = "rename into place failed: " + path_utf8(path);
            return false;
        }
    }
#endif
    return true;
}

unsigned hardware_threads() {
    const unsigned n = std::thread::hardware_concurrency();
    return n ? n : 4;
}

std::vector<std::string> utf8_args(int argc, char** argv) {
    std::vector<std::string> out;
#ifdef _WIN32
    (void)argc; (void)argv;
    int n = 0;
    LPWSTR* wide = CommandLineToArgvW(GetCommandLineW(), &n);
    for (int i = 0; wide && i < n; ++i) {
        const int len = WideCharToMultiByte(CP_UTF8, 0, wide[i], -1, nullptr, 0, nullptr, nullptr);
        std::string s(len > 0 ? size_t(len - 1) : 0, '\0');
        if (len > 1) WideCharToMultiByte(CP_UTF8, 0, wide[i], -1, s.data(), len, nullptr, nullptr);
        out.push_back(std::move(s));
    }
    if (wide) LocalFree(wide);
#else
    for (int i = 0; i < argc; ++i) out.emplace_back(argv[i]);
#endif
    return out;
}

std::filesystem::path executable_dir(const char* argv0) {
#ifdef _WIN32
    (void)argv0;
    std::wstring buffer(32768, L'\0');
    const DWORD len = GetModuleFileNameW(nullptr, buffer.data(), DWORD(buffer.size()));
    buffer.resize(len);
    return std::filesystem::path(buffer).parent_path();
#else
    std::error_code ec;
    std::filesystem::path self = std::filesystem::read_symlink("/proc/self/exe", ec);
    if (ec) self = std::filesystem::canonical(argv0, ec);
    return self.parent_path();
#endif
}

void set_env(const char* name, const std::string& value) {
#ifdef _WIN32
    _putenv_s(name, value.c_str());
#else
    setenv(name, value.c_str(), 1);
#endif
}

}  // namespace spkhost
