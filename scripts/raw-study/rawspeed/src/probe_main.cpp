#include "adapter.hpp"
#include "arms.hpp"
#include "dng_scan.hpp"
#include "probe_types.hpp"

#include <cstdlib>
#include <cstring>
#include <iostream>
#include <string>

#ifndef RAWPROBE_DEFAULT_CAMERAS_XML
#define RAWPROBE_DEFAULT_CAMERAS_XML ""
#endif

namespace rawprobe {
namespace {

void emit(const ProbeResult& r) {
  std::cout << emit_result_json(r, rawspeed_version(), libraw_version_string())
            << "\n";
  std::cout.flush();
}

int usage(const std::string& arm) {
  ProbeResult r;
  r.arm = arm.empty() ? "unknown" : arm;
  r.status = "error";
  r.decision = "none";
  r.reason = "usage";
  r.rawspeed.skipped = true;
  r.libraw.skipped = true;
  emit(r);
  return 1;
}

std::string env_or_empty(const char* name) {
  const char* v = std::getenv(name);
  return v && *v ? std::string(v) : std::string();
}

}  // namespace
}  // namespace rawprobe

int main(int argc, char** argv) {
  using namespace rawprobe;

  if (argc < 2) return usage("");
  const std::string arm = argv[1];
  if (arm == "selftest") {
    if (argc != 2) return usage(arm);
    ProbeResult r;
    r.arm = "selftest";
    r.rawspeed.skipped = true;
    r.libraw.skipped = true;
    std::string failure;
    if (run_self_test(failure)) {
      r.status = "self-test-pass";
      r.decision = "none";
      r.reason = "";
      emit(r);
      return 0;
    }
    r.status = "failed";
    r.decision = "none";
    r.reason = "self_test:" + failure;
    emit(r);
    return 2;
  }
  if (arm != "rawspeed" && arm != "libraw" && arm != "compare")
    return usage(arm);

  std::string file;
  std::string cameras = env_or_empty("RAWPROBE_CAMERAS_XML");
  if (cameras.empty()) cameras = RAWPROBE_DEFAULT_CAMERAS_XML;
  for (int i = 2; i < argc; ++i) {
    const std::string arg = argv[i];
    if (arg == "--cameras") {
      if (i + 1 >= argc) return usage(arm);
      cameras = argv[++i];
    } else if (arg == "--threads") {
      if (i + 1 >= argc) return usage(arm);
      // The RawSpeed core hook reads RAWPROBE_THREADS / OMP_NUM_THREADS and
      // caps to 4; keep the option accepted for CLI symmetry but validate it.
      char* end = nullptr;
      const long n = std::strtol(argv[++i], &end, 10);
      if (!end || *end != '\0' || n < 1 || n > 4) return usage(arm);
#if defined(_WIN32)
      _putenv_s("RAWPROBE_THREADS", std::to_string(n).c_str());
#else
      setenv("RAWPROBE_THREADS", std::to_string(n).c_str(), 1);
#endif
    } else if (!file.empty()) {
      return usage(arm);
    } else {
      file = arg;
    }
  }
  if (file.empty()) return usage(arm);

  ProbeResult result;
  result.arm = arm;
  result.rawspeed.skipped = true;
  result.libraw.skipped = true;

  // Guard/classification scan (never exposes path, camera name or EXIF).
  FileBytes guard_bytes = read_file_bytes(file.c_str());
  if (!guard_bytes.ok()) {
    result.status = (guard_bytes.read_error == "empty_file") ? "rejected"
                                                             : "error";
    result.decision = "reject";
    result.reason = guard_bytes.read_error;
    result.guard.kind =
        (guard_bytes.read_error == "empty_file") ? "empty_file" : "not_raw";
    result.guard.wrong_image = guard_bytes.read_error == "empty_file";
    emit(result);
    return (guard_bytes.read_error == "empty_file") ? 2 : 1;
  }
  const DngInfo info = scan_dng(guard_bytes.data);

  const bool wrong_input =
      info.kind == DngInfo::Kind::NotRaw ||
      info.kind == DngInfo::Kind::MalformedTiff ||
      info.kind == DngInfo::Kind::TiffNoRawIfd;
  bool hard_unsupported = false;
  for (const auto& code : info.codes) {
    if (is_hard_unsupported_code(code)) {
      hard_unsupported = true;
      break;
    }
  }

  // Hard unsupported layouts/compression are rejected before invoking either
  // library: this avoids ill-defined decoder behaviour on malformed DNGs and
  // makes rejection deterministic.
  if (!wrong_input && !hard_unsupported) {
    if (info.arw6) {
      // ARW6 protection: never run RawSpeed on ARW6. The reference arm may
      // still run in libraw/compare modes, but the decision remains an
      // explicit RawSpeed rejection with LibRaw retained.
      result.rawspeed.skipped = true;
      result.rawspeed.ok = false;
      result.rawspeed.error_code = "arw6_unsupported";
      if (arm != "rawspeed") {
        result.libraw = run_libraw_arm(file.c_str(), info);
        result.libraw.skipped = false;
      }
    } else {
      if (arm == "rawspeed" || arm == "compare") {
        result.rawspeed = run_rawspeed_arm(file.c_str(), info, cameras, 4);
        result.rawspeed.skipped = false;
      }
      if (arm == "libraw" || arm == "compare") {
        result.libraw = run_libraw_arm(file.c_str(), info);
        result.libraw.skipped = false;
      }
    }
  }

  const int exit_code = decide_result(result, info, arm == "compare");
  emit(result);
  return exit_code;
}
