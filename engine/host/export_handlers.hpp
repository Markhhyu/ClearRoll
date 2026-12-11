#pragma once

#include <exception>

#include "rpc_transport.hpp"

namespace spkhost::app {

struct HostContext;
using ExportReply = void (*)(uint32_t, spk::Json);
using ExportError = void (*)(uint32_t, std::exception_ptr);

void start_batch_export(HostContext& host, ExportReply reply, ExportError report_error);
bool batch_export_available();
void submit_batch_export(Request request);

} // namespace spkhost::app
