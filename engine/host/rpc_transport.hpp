#pragma once

#include "json.hpp"
#include "shm_ring.hpp"

#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <mutex>
#include <string>
#include <vector>

namespace spkhost {

struct Request {
    uint32_t id = 0;
    std::string method;
    spk::Json params = spk::Json::object();
    std::vector<uint8_t> payload;
};

enum class RequestStatus {
    Ready,
    Eof,
    BadHeader,
    Fatal,
};

// The stdin reader owns parsing. The writer serializes responses and
// notification frames from both the reader and the render worker.
class RpcTransport {
public:
    RpcTransport(std::FILE* input, std::FILE* output) : input_(input), output_(output) {}
    RequestStatus read(Request& request, std::string& error);

    void write(spk::Json header, const void* payload = nullptr, size_t payload_len = 0,
               ShmSlotGuard* prewritten = nullptr);
    ShmWriter& shared_memory() { return shared_memory_; }

private:
    std::FILE* input_;
    std::FILE* output_;
    std::mutex output_mutex_;
    ShmWriter shared_memory_;
};

} // namespace spkhost
