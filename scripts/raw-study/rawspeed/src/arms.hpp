#pragma once

#include "dng_scan.hpp"
#include "probe_types.hpp"

#include <string>

namespace rawprobe {

// RawSpeed arm: read -> camera table -> parse/check -> unpack -> normalize.
NormalizedRaw run_rawspeed_arm(const char* path, const DngInfo& info,
                               const std::string& cameras_xml,
                               unsigned max_threads);

// LibRaw arm: read -> library init -> open -> unpack -> normalize.
NormalizedRaw run_libraw_arm(const char* path, const DngInfo& info);

std::string rawspeed_version();
std::string libraw_version_string();

}  // namespace rawprobe
