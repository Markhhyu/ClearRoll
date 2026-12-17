#pragma once

#include "json.hpp"
#include "pipeline/view.hpp"
#include "spektrafilm/spk_engine.h"

namespace spkhost::app {

struct HostContext;

struct EngineRenderResult {
    spk_result r{};
    ~EngineRenderResult() { if (r.texture) spk_result_free(&r); }
};

spk::view::Request view_request(const HostContext& host, const spk::Json& params, bool exporting,
                               spk::view::ProcessVersion fallback = spk::view::ProcessVersion::Encoded);

void bind_viewport(spk::view::Request& view, const spk::Json& params, bool pair);
void bind_look_lut(spk::view::Request& view, const spk::Json& params,
                   const std::vector<uint8_t>& payload);
spk::Json view_timings(const spk::view::Result& view, double total);
void log_node_timings(spk_session* session);

} // namespace spkhost::app
