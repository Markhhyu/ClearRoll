#pragma once

#include "json.hpp"
#include "pipeline/view.hpp"

namespace spkhost::app {

spk::view::Request view_request(const spk::Json& params, bool exporting,
                               spk::view::ProcessVersion fallback = spk::view::ProcessVersion::Encoded);

} // namespace spkhost::app
