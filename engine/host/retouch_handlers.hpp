#pragma once

#include <vector>

#include "retouch_pipeline.hpp"

namespace spkhost::app {

struct HostContext;
struct Session;

void sync_session_retouch_ops(HostContext& host, Session& session, const std::vector<RetouchOp>& ops);

} // namespace spkhost::app
