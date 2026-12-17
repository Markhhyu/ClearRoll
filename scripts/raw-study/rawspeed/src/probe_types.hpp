#pragma once

#include "sha256.hpp"

#include <array>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

namespace rawprobe {

inline constexpr int kSchemaVersion = 1;

struct ArmTimings {
  double read_ms = 0.0;
  double scan_ms = 0.0;
  double table_ms = 0.0;
  double parse_ms = 0.0;
  double unpack_ms = 0.0;
  double adapt_ms = 0.0;
  double total_ms = 0.0;
};

// Everything the adapter needs to preserve for a conventional 2x2 Bayer DNG.
struct NormalizedRaw {
  bool ok = false;
  bool skipped = false;
  std::string error_code;
  ArmTimings timings;

  std::uint32_t raw_width = 0;
  std::uint32_t raw_height = 0;
  std::uint32_t crop_x = 0;
  std::uint32_t crop_y = 0;
  std::uint32_t width = 0;
  std::uint32_t height = 0;
  std::uint32_t oriented_width = 0;
  std::uint32_t oriented_height = 0;

  int orientation = 0;  // EXIF tag 274, 1..8; 0 = unknown
  int flip = -1;        // LibRaw/dcraw orientation code 0..7; -1 = unknown

  bool is_cfa = false;
  bool conventional_bayer = false;
  // Effective 2x2 CFA at the effective crop origin. 0=R, 1=G, 2=B, 255=other.
  std::array<std::uint8_t, 4> cfa{255, 255, 255, 255};
  // Effective 2x2 black levels at the effective crop origin.
  std::array<std::uint32_t, 4> black{};
  // Effective 2x2 white levels (0 means "use scalar white_level").
  std::array<std::uint32_t, 4> white{};
  std::uint32_t black_level = 0;
  std::uint32_t white_level = 0;
  bool has_pattern_black = false;
  std::uint32_t black_pattern_rows = 0;
  std::uint32_t black_pattern_cols = 0;

  bool has_wb = false;
  std::array<float, 4> wb{};
  bool has_color_matrix = false;
  std::array<float, 9> color_matrix{};

  std::vector<std::uint16_t> pixels;  // tight width * height, sensor order
  std::string pixel_sha256;
};

struct GuardInfo {
  std::string kind = "unknown";  // dng_bayer, tiff_bayer, arw6, not_raw, ...
  bool is_tiff = false;
  bool is_dng = false;
  bool arw6 = false;
  bool wrong_image = false;
  std::vector<std::string> codes;  // hard reject/fallback codes, no free text
};

struct CompareResult {
  bool performed = false;
  bool pixels_equal = false;
  std::uint64_t pixels_compared = 0;
  std::uint64_t pixel_mismatches = 0;
  std::uint64_t max_abs_diff = 0;
  std::string first_mismatch;
  std::string rawspeed_sha256;
  std::string libraw_sha256;
  bool metadata_match = false;
  std::vector<std::string> metadata_mismatches;
  std::vector<std::string> unconfirmed;
  std::vector<std::string> blockers;
};

struct ProbeResult {
  std::string arm;
  std::string status;    // ok, match, fallback, rejected, failed, self-test-pass
  std::string decision;  // adopt_rawspeed, fallback_libraw, reject, none
  std::string reason;
  bool fallback = false;
  bool adopt = false;
  std::uint32_t width = 0;
  std::uint32_t height = 0;
  std::uint64_t pixels = 0;
  int orientation = 0;
  int flip = -1;
  std::uint32_t oriented_width = 0;
  std::uint32_t oriented_height = 0;
  std::string metadata_summary;
  NormalizedRaw rawspeed;
  NormalizedRaw libraw;
  CompareResult compare;
  GuardInfo guard;
};

inline std::string json_escape(const std::string& in) {
  std::string out;
  out.reserve(in.size() + 8);
  for (const char ch : in) {
    const auto c = static_cast<unsigned char>(ch);
    switch (c) {
    case '"':
      out += "\\\"";
      break;
    case '\\':
      out += "\\\\";
      break;
    case '\n':
      out += "\\n";
      break;
    case '\r':
      out += "\\r";
      break;
    case '\t':
      out += "\\t";
      break;
    default:
      if (c < 0x20 || c >= 0x7f) {
        char buf[8];
        std::snprintf(buf, sizeof(buf), "\\u%04x", c);
        out += buf;
      } else {
        out.push_back(static_cast<char>(c));
      }
      break;
    }
  }
  return out;
}

inline std::string json_string(const std::string& in) {
  return "\"" + json_escape(in) + "\"";
}

inline std::string json_bool(bool value) { return value ? "true" : "false"; }

inline std::string json_fixed(double value, int digits = 3) {
  if (!(value == value) || value > 1e300 || value < -1e300) value = 0.0;
  char buf[64];
  std::snprintf(buf, sizeof(buf), "%.*f", digits, value);
  return buf;
}

inline std::string json_uint(std::uint64_t value) {
  return std::to_string(value);
}

inline std::string json_string_array(const std::vector<std::string>& items) {
  std::string out = "[";
  for (std::size_t i = 0; i < items.size(); ++i) {
    if (i) out += ",";
    out += json_string(items[i]);
  }
  out += "]";
  return out;
}

inline std::string cfa_to_string(const std::array<std::uint8_t, 4>& cfa) {
  std::string out;
  for (const auto c : cfa) {
    if (c == 0)
      out.push_back('R');
    else if (c == 1)
      out.push_back('G');
    else if (c == 2)
      out.push_back('B');
    else
      out.push_back('?');
  }
  return out;
}

inline bool conventional_bayer_cfa(const std::array<std::uint8_t, 4>& cfa) {
  int r = 0, g = 0, b = 0;
  for (const auto c : cfa) {
    if (c == 0)
      ++r;
    else if (c == 1)
      ++g;
    else if (c == 2)
      ++b;
    else
      return false;
  }
  return r == 1 && g == 2 && b == 1 &&
         ((cfa[0] == 1) == (cfa[3] == 1)) &&
         ((cfa[1] == 1) == (cfa[2] == 1));
}

inline int exif_orientation_to_flip(int orientation) {
  // LibRaw's mapping: tiff.cpp uses "50132467"[orientation & 7] - '0'.
  static constexpr int map[8] = {5, 0, 1, 3, 2, 4, 6, 7};
  if (orientation < 1 || orientation > 8) return -1;
  return map[orientation & 7];
}

inline void orient_dimensions(int flip_code, std::uint32_t width,
                              std::uint32_t height, std::uint32_t& out_w,
                              std::uint32_t& out_h) {
  if (flip_code >= 0 && (flip_code & 4)) {
    out_w = height;
    out_h = width;
  } else {
    out_w = width;
    out_h = height;
  }
}

inline std::string metadata_summary(const ProbeResult& r,
                                    const NormalizedRaw& raw) {
  const auto& n = raw;
  std::string s;
  s += "w=" + std::to_string(n.width) + " h=" + std::to_string(n.height);
  s += " raw=" + std::to_string(n.raw_width) + "x" +
       std::to_string(n.raw_height);
  s += " crop=" + std::to_string(n.crop_x) + "," + std::to_string(n.crop_y);
  s += " cfa=" + cfa_to_string(n.cfa);
  s += " black=" + std::to_string(n.black[0]) + "," +
       std::to_string(n.black[1]) + "," + std::to_string(n.black[2]) + "," +
       std::to_string(n.black[3]);
  s += " white=" + std::to_string(n.white_level);
  if (n.has_wb) {
    char buf[96];
    std::snprintf(buf, sizeof(buf), " wb=%.4f,%.4f,%.4f", n.wb[0], n.wb[1],
                  n.wb[2]);
    s += buf;
  } else {
    s += " wb=none";
  }
  s += " orient=" + std::to_string(n.orientation) +
       " flip=" + std::to_string(n.flip);
  s += " cal=" + std::string(n.has_color_matrix ? "cm_present" : "cm_absent");
  if (n.has_color_matrix) {
    char buf[48];
    s += " cm=";
    for (std::size_t i = 0; i < 9; ++i) {
      if (i != 0) s.push_back(',');
      std::snprintf(buf, sizeof(buf), "%.9g", n.color_matrix[i]);
      s += buf;
    }
    std::array<std::uint8_t, 9 * 4> bytes{};
    for (std::size_t i = 0; i < 9; ++i) {
      std::uint32_t bits = 0;
      std::memcpy(&bits, &n.color_matrix[i], sizeof(bits));
      bytes[i * 4 + 0] = static_cast<std::uint8_t>(bits & 0xff);
      bytes[i * 4 + 1] = static_cast<std::uint8_t>((bits >> 8) & 0xff);
      bytes[i * 4 + 2] = static_cast<std::uint8_t>((bits >> 16) & 0xff);
      bytes[i * 4 + 3] = static_cast<std::uint8_t>((bits >> 24) & 0xff);
    }
    s += " cm_sha256=" + sha256_hex(bytes.data(), bytes.size());
  }
  s += " bayer_sha256=" + (n.pixel_sha256.empty() ? std::string("none")
                                                   : n.pixel_sha256);
  (void)r;
  return s;
}

inline std::string emit_arm_json(const NormalizedRaw& arm) {
  std::string s = "{";
  s += "\"ok\":" + json_bool(arm.ok);
  s += ",\"skipped\":" + json_bool(arm.skipped);
  s += ",\"error\":" + json_string(arm.error_code);
  s += ",\"read_ms\":" + json_fixed(arm.timings.read_ms);
  s += ",\"scan_ms\":" + json_fixed(arm.timings.scan_ms);
  s += ",\"table_ms\":" + json_fixed(arm.timings.table_ms);
  s += ",\"parse_ms\":" + json_fixed(arm.timings.parse_ms);
  s += ",\"unpack_ms\":" + json_fixed(arm.timings.unpack_ms);
  s += ",\"adapt_ms\":" + json_fixed(arm.timings.adapt_ms);
  s += ",\"total_ms\":" + json_fixed(arm.timings.total_ms);
  s += "}";
  return s;
}

inline std::string emit_result_json(const ProbeResult& r,
                                    const std::string& rawspeed_version,
                                    const std::string& libraw_version) {
  std::string s = "{";
  s += "\"schema\":" + std::to_string(kSchemaVersion);
  s += ",\"arm\":" + json_string(r.arm);
  s += ",\"status\":" + json_string(r.status);
  s += ",\"decision\":" + json_string(r.decision);
  s += ",\"reason\":" + json_string(r.reason);
  s += ",\"fallback\":" + json_bool(r.fallback);
  s += ",\"adopt\":" + json_bool(r.adopt);
  s += ",\"width\":" + std::to_string(r.width);
  s += ",\"height\":" + std::to_string(r.height);
  s += ",\"pixels\":" + std::to_string(r.pixels);
  s += ",\"orientation\":" + std::to_string(r.orientation);
  s += ",\"flip\":" + std::to_string(r.flip);
  s += ",\"oriented_width\":" + std::to_string(r.oriented_width);
  s += ",\"oriented_height\":" + std::to_string(r.oriented_height);
  s += ",\"metadata\":" + json_string(r.metadata_summary);
  s += ",\"rawspeed_version\":" + json_string(rawspeed_version);
  s += ",\"libraw_version\":" + json_string(libraw_version);
  s += ",\"rawspeed\":" + emit_arm_json(r.rawspeed);
  s += ",\"libraw\":" + emit_arm_json(r.libraw);
  s += ",\"compare\":{";
  s += "\"performed\":" + json_bool(r.compare.performed);
  s += ",\"pixels_equal\":" + json_bool(r.compare.pixels_equal);
  s += ",\"pixels_compared\":" + json_uint(r.compare.pixels_compared);
  s += ",\"pixel_mismatches\":" + json_uint(r.compare.pixel_mismatches);
  s += ",\"max_abs_diff\":" + json_uint(r.compare.max_abs_diff);
  s += ",\"first_mismatch\":" + json_string(r.compare.first_mismatch);
  s += ",\"rawspeed_sha256\":" + json_string(r.compare.rawspeed_sha256);
  s += ",\"libraw_sha256\":" + json_string(r.compare.libraw_sha256);
  s += ",\"metadata_match\":" + json_bool(r.compare.metadata_match);
  s += ",\"metadata_mismatches\":" +
       json_string_array(r.compare.metadata_mismatches);
  s += ",\"unconfirmed\":" + json_string_array(r.compare.unconfirmed);
  s += ",\"blockers\":" + json_string_array(r.compare.blockers);
  s += "}";
  s += ",\"guard\":{";
  s += "\"kind\":" + json_string(r.guard.kind);
  s += ",\"is_tiff\":" + json_bool(r.guard.is_tiff);
  s += ",\"is_dng\":" + json_bool(r.guard.is_dng);
  s += ",\"arw6\":" + json_bool(r.guard.arw6);
  s += ",\"wrong_image\":" + json_bool(r.guard.wrong_image);
  s += ",\"codes\":" + json_string_array(r.guard.codes);
  s += "}}";
  return s;
}

}  // namespace rawprobe
