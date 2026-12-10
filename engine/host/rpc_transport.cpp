#include "rpc_transport.hpp"

#include <utility>

namespace spkhost {
namespace {

constexpr uint32_t kMaxHeader = 64u << 20;
constexpr uint32_t kMaxPayload = 512u << 20;

bool read_exact(std::FILE* input, void* dst, size_t size) {
    auto* cursor = static_cast<uint8_t*>(dst);
    while (size) {
        const auto count = std::fread(cursor, 1, size, input);
        if (!count) return false;
        cursor += count;
        size -= count;
    }
    return true;
}

uint32_t read_u32(const uint8_t* data) {
    return uint32_t(data[0]) | (uint32_t(data[1]) << 8) |
           (uint32_t(data[2]) << 16) | (uint32_t(data[3]) << 24);
}

void write_u32(uint8_t* data, uint32_t length) {
    for (int i = 0; i < 4; ++i) data[i] = uint8_t(length >> (8 * i));
}

} // namespace

RequestStatus RpcTransport::read(Request& request, std::string& error) {
    uint8_t prefix[8];
    if (!read_exact(input_, prefix, sizeof prefix)) return RequestStatus::Eof;
    const auto header_len = read_u32(prefix);
    const auto payload_len = read_u32(prefix + 4);
    if (header_len > kMaxHeader) {
        error = "header length " + std::to_string(header_len) + " exceeds bound; exiting";
        return RequestStatus::Fatal;
    }
    if (payload_len > kMaxPayload) {
        error = "payload length " + std::to_string(payload_len) + " exceeds bound; exiting";
        return RequestStatus::Fatal;
    }
    std::string text(header_len, '\0');
    request.payload.resize(payload_len);
    if (!read_exact(input_, text.data(), header_len) ||
        !read_exact(input_, request.payload.data(), payload_len)) {
        error = "stdin closed inside a frame; exiting";
        return RequestStatus::Fatal;
    }
    spk::Json header;
    std::string parse_error;
    if (!spk::Json::parse(text, header, parse_error) || !header.is_object()) {
        error = "unparsable request header";
        if (!parse_error.empty()) error += ": " + parse_error;
        return RequestStatus::BadHeader;
    }
    request.id = uint32_t(header.at("id").as_double(0));
    request.method = header.at("method").as_string();
    if (header.at("params").is_object()) request.params = header.at("params");
    return RequestStatus::Ready;
}

void RpcTransport::write(spk::Json header, const void* payload, size_t payload_len,
                         ShmSlotGuard* prewritten) {
    std::lock_guard lock(output_mutex_);
    uint32_t slot = 0;
    const bool has_prewritten_slot = prewritten && prewritten->valid();
    bool use_shared_memory = false;
    if (has_prewritten_slot) {
        slot = prewritten->slot();
        payload_len = prewritten->payload_bytes();
        use_shared_memory = true;
    } else if (payload && payload_len >= ShmWriter::kMinPayloadBytes &&
               shared_memory_.try_write(payload, payload_len, slot)) {
        use_shared_memory = true;
    }
    if (use_shared_memory) {
        spk::Json shm = spk::Json::object();
        shm.set("slot", spk::Json(double(slot)));
        shm.set("len", spk::Json(double(payload_len)));
        header.set("_shm", std::move(shm));
        if (has_prewritten_slot) prewritten->publish();
        payload = nullptr;
        payload_len = 0;
    }
    const auto text = header.dump();
    uint8_t prefix[8];
    write_u32(prefix, uint32_t(text.size()));
    write_u32(prefix + 4, uint32_t(payload_len));
    std::fwrite(prefix, 1, sizeof prefix, output_);
    std::fwrite(text.data(), 1, text.size(), output_);
    if (payload_len) std::fwrite(payload, 1, payload_len, output_);
    std::fflush(output_);
}

} // namespace spkhost
