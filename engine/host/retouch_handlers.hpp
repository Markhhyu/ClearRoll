#pragma once

#include <string>
#include <vector>

#include "retouch_pipeline.hpp"

namespace spkhost::app {

struct HostContext;
struct Session;

void sync_session_retouch_ops(HostContext& host, Session& session, const std::vector<RetouchOp>& ops,
                              const std::string& export_progress_id = {});

} // namespace spkhost::app
