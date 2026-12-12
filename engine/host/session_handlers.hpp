#pragma once

#include "host_context.hpp"
#include "lens_correction.hpp"
#include "rpc_transport.hpp"

namespace spkhost::app {

struct Decoded {
    FloatImage frame;
    Probe probe;
    double decode_ms = 0;
};

struct StagedDecode {
    Decoded decoded;
    std::optional<spk::io::UnpackedBayerRaw> bayer;
    std::optional<spkhost::GpuLensPlan> gpu_lens;
    std::string file_revision;
};

DecodeOptions decode_options(const Json& decode);
Json decode_options_wire(const DecodeOptions& options);
StagedDecode decode_frame_staged(const fs::path& path, const DecodeOptions& options, spk_engine* trim_engine = nullptr);
spk_session* engine_open_staged(HostContext& host, StagedDecode& staged, const std::string& delta,
                                Json& opened, double& open_ms, ProcessVersion process_version);
void ensure_bayer_process_version(HostContext& host, const std::shared_ptr<Session>& session,
                                  ProcessVersion process_version);
Json open_reply(const Session& session, const Decoded& decoded, const Json& opened, double open_ms,
                bool prefetch_hit = false, bool full_resolution = true);
Json pair_view_recipe(const Session& session, const Json* snapshot = nullptr);
void apply_snapshot(HostContext& host, const std::shared_ptr<Session>& session, const Json& params,
                    bool ignore_source_geometry = false);
void start_session_prefetch();
void trim_session_prefetch();
Json request_session_prefetch(const Request& q);

} // namespace spkhost::app
