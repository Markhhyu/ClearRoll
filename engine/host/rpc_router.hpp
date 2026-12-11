#pragma once

#include <string_view>

#include "rpc_transport.hpp"

namespace spkhost::app {

struct HostContext;

enum class RpcLane {
    Interactive,
    Metadata,
    Probe,
    Thumbnail,
    ExportFrame,
    ExportCineon,
    Ping,
    Cancel,
    Prefetch,
    Shutdown,
};

struct RpcOutput {
    explicit RpcOutput(ShmWriter* shared_memory = nullptr) : prewritten(shared_memory) {}

    std::vector<uint8_t> payload;
    ShmSlotGuard prewritten;
};

struct RpcMethod {
    using Handler = spk::Json (*)(HostContext&, const Request&, RpcOutput&);
    Handler handler = nullptr;
    RpcLane lane = RpcLane::Interactive;

    spk::Json invoke(HostContext& host, const Request& request, RpcOutput& output) const;
};

const RpcMethod& find_rpc_method(std::string_view name);
RpcLane select_rpc_lane(const RpcMethod& method, const Request& request,
                        bool has_cpu_pool, bool has_export_pipeline);

} // namespace spkhost::app
