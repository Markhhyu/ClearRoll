// Only injected into the offline Linux export, never a product header.
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <unistd.h>
#include <string>
#include <mutex>
#include <sstream>
namespace r3trace {
inline std::mutex mutex;
template <class... Args> void note(const char* tag, Args const&... fields) {
    const char* base = std::getenv("R3_EVIDENCE");
    if (!base) return;
    std::ostringstream stream;
    stream << tag;
    ((stream << '\t' << fields), ...);
    stream << '\n';
    std::lock_guard<std::mutex> lock(mutex);
    auto file = std::string(base) + "/" + std::to_string(getpid()) + ".trace";
    auto handle = std::fopen(file.c_str(), "ab");
    if (!handle) std::abort();
    auto text = stream.str();
    if (std::fwrite(text.data(), 1, text.size(), handle) != text.size()) std::abort();
    if (std::fclose(handle)) std::abort();
}
inline std::string key_id(const std::string& input) {
    std::ostringstream s;
    uint64_t h = 0xcbf29ce484222325ull;
    for (unsigned char c : input) h = (h ^ c) * 0x100000001b3ull;
    s << std::hex << h;
    return s.str();
}
}
