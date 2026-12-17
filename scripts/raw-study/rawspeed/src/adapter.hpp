#pragma once

#include "dng_scan.hpp"
#include "probe_types.hpp"

#include <string>
#include <vector>

namespace rawprobe {

// Validate and compare a RawSpeed result against the LibRaw reference on the
// effective Bayer crop. Fills CompareResult including metadata mismatches and
// DNG features that the adapter cannot confirm (which force a LibRaw fallback).
CompareResult compare_arms(const DngInfo& info, const NormalizedRaw& rawspeed,
                           const NormalizedRaw& libraw);

// Apply the conservative adoption policy:
//   adopt_rawspeed only when pixels and all required metadata are confirmed
//   and no unconfirmed DNG feature is present; otherwise explicit LibRaw
//   fallback or rejection. Returns the process exit code (0/2).
int decide_result(ProbeResult& result, const DngInfo& info, bool compare_arm);

bool is_hard_unsupported_code(const std::string& code);

// Native self-test of the comparator, CFA/orientation helpers, and JSON
// redaction invariants. Returns true on success; failure names the check.
bool run_self_test(std::string& failure);

}  // namespace rawprobe
