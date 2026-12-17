// Synthetic pixels through the actual host transport, no renderer.
#include "rpc_transport.hpp"
#include <cstring>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

int main(int argc, char** argv) {
    if (argc != 2) return 2;
#ifdef _WIN32
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    spkhost::RpcTransport rpc(stdin, stdout);
    if (!rpc.shared_memory().open_from_env()) return 3;
    const auto n = std::stoul(argv[1]);
    if (n == 0 || n > 145u << 20) return 4;
    spkhost::ShmSlotGuard sink(&rpc.shared_memory());
    auto* dst = sink.reserve(n, n);
    auto h = spk::Json::object();
    h.set("direct", spk::Json(dst != nullptr));
    if (dst) {
        std::memset(dst, 0xa5, n);
        rpc.write(std::move(h), nullptr, 0, &sink);
    } else {
        std::vector<unsigned char> pixels(n, 0xa5);
        rpc.write(std::move(h), pixels.data(), n);
    }
    return std::ferror(stdout) ? 5 : 0;
}
