#pragma once

#include "dng_scan.hpp"
#include "probe_types.hpp"

#include <string>

namespace rawprobe {

// Both arms reuse the single immutable file buffer already read and scanned in
// main; shared_read_ms/scan_ms are attributed to each running arm's stages.
// RawSpeed arm: camera table -> parse/check -> unpack -> normalize.
NormalizedRaw run_rawspeed_arm(const FileBytes& input, const DngInfo& info,
                               const std::string& cameras_xml,
                               unsigned max_threads, double shared_read_ms,
                               double shared_scan_ms);

// LibRaw arm: library init -> open(const void*) -> unpack -> normalize.
// LibRaw's open_buffer only reads the caller-owned buffer; its lifetime spans
// the whole run_libraw_arm call.
NormalizedRaw run_libraw_arm(const FileBytes& input, const DngInfo& info,
                             double shared_read_ms, double shared_scan_ms);

std::string rawspeed_version();
std::string libraw_version_string();

}  // namespace rawprobe
