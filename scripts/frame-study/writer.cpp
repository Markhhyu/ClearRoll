// Synthetic pixels through the actual host transport, no renderer.
#include "rpc_transport.hpp"
#include <chrono>
#include <cstring>
#include <utility>
#include <algorithm>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

static void fill(unsigned char* dst, size_t n) {
    // Distinct rows and channels catch offsets that a constant fill hides.
    for (size_t i = 0; i < n; ++i)
        dst[i] = static_cast<unsigned char>((i * 37) ^ (i >> 8));
}

int main(int argc, char** argv) {
    if (argc != 2) return 2;
#ifdef _WIN32
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    spkhost::RpcTransport rpc(stdin, stdout);
    if (!rpc.shared_memory().open_from_env()) return 3;
    const auto n = std::stoul(argv[1]);
    if (n == 0 || n > 145u << 20) return 4;
    const auto started = std::chrono::steady_clock::now();
    spkhost::ShmSlotGuard sink(&rpc.shared_memory());
    auto* dst = sink.reserve(n, n);
    auto h = spk::Json::object();
    h.set("direct", spk::Json(dst != nullptr));
    if (dst) {
        fill(dst, n);
        rpc.write(std::move(h), nullptr, 0, &sink);
    } else {
        std::vector<unsigned char> pixels(n);
        fill(pixels.data(), n);
        rpc.write(std::move(h), pixels.data(), n);
    }
    const auto elapsed = std::chrono::steady_clock::now() - started;
    std::fprintf(stderr, "%lld\n", static_cast<long long>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(elapsed).count()));
    return std::ferror(stdout) ? 5 : 0;
}
