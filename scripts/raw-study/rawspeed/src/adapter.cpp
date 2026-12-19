#include "adapter.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <sstream>
#include <string>
#include <vector>

namespace rawprobe {
namespace {

constexpr double kFloatTol = 1e-4;

bool close_enough(float a, float b, double tol = kFloatTol) {
  if (!std::isfinite(a) || !std::isfinite(b)) return false;
  const double scale = std::max({1.0, std::fabs(double(a)), std::fabs(double(b))});
  return std::fabs(double(a) - double(b)) <= tol * scale;
}

void add_unique(std::vector<std::string>& v, const std::string& s) {
  if (std::find(v.begin(), v.end(), s) == v.end()) v.push_back(s);
}

bool matrices_close(const std::array<float, 9>& a,
                    const std::array<float, 9>& b) {
  for (std::size_t i = 0; i < 9; ++i)
    if (!close_enough(a[i], b[i])) return false;
  return true;
}

std::array<std::uint32_t, 4> expected_black(const DngInfo& info) {
  std::array<std::uint32_t, 4> out{0, 0, 0, 0};
  if (!info.has_black_level) return out;
  const std::uint32_t active_left =
      info.has_active_area ? info.active_left : 0u;
  const std::uint32_t active_top = info.has_active_area ? info.active_top : 0u;
  const std::uint32_t rel_x = info.eff_crop_x >= active_left
                                  ? info.eff_crop_x - active_left
                                  : info.eff_crop_x;
  const std::uint32_t rel_y = info.eff_crop_y >= active_top
                                  ? info.eff_crop_y - active_top
                                  : info.eff_crop_y;
  for (std::uint32_t dy = 0; dy < 2; ++dy) {
    for (std::uint32_t dx = 0; dx < 2; ++dx) {
      const std::size_t slot = dy * 2 + dx;
      if (info.black_repeat_w == 1 && info.black_repeat_h == 1 &&
          !info.black_values.empty()) {
        out[slot] = static_cast<std::uint32_t>(
            std::llround(info.black_values[0]));
      } else if (info.black_repeat_w == 2 && info.black_repeat_h == 2 &&
                 info.black_values.size() == 4) {
        const std::size_t py = (dy + rel_y) % 2;
        const std::size_t px = (dx + rel_x) % 2;
        out[slot] = static_cast<std::uint32_t>(
            std::llround(info.black_values[py * 2 + px]));
      }
    }
  }
  return out;
}

std::array<std::uint32_t, 4> expected_black_scanner(const DngInfo& info) {
  return expected_black(info);
}

std::array<std::uint8_t, 4> expected_cfa(const DngInfo& info) {
  if (!info.has_cfa_pattern) return {255, 255, 255, 255};
  const std::uint32_t active_left =
      info.has_active_area ? info.active_left : 0u;
  const std::uint32_t active_top = info.has_active_area ? info.active_top : 0u;
  const std::uint32_t rel_x = info.eff_crop_x >= active_left
                                  ? info.eff_crop_x - active_left
                                  : info.eff_crop_x;
  const std::uint32_t rel_y = info.eff_crop_y >= active_top
                                  ? info.eff_crop_y - active_top
                                  : info.eff_crop_y;
  return shifted_cfa(info.cfa_pattern, rel_x, rel_y);
}

void check_metadata(const DngInfo& info, const NormalizedRaw& rs,
                    const NormalizedRaw& lr, CompareResult& c) {
  auto mismatch = [&](const std::string& name) {
    add_unique(c.metadata_mismatches, name);
  };

  if (rs.raw_width != lr.raw_width || rs.raw_height != lr.raw_height)
    mismatch("raw_dimensions");
  if (rs.crop_x != lr.crop_x || rs.crop_y != lr.crop_y ||
      rs.width != lr.width || rs.height != lr.height)
    mismatch("crop");
  if (info.is_dng && info.eff_width > 0 &&
      (rs.crop_x != info.eff_crop_x || rs.crop_y != info.eff_crop_y ||
       rs.width != info.eff_width || rs.height != info.eff_height))
    mismatch("crop_scanner");
  if (!rs.is_cfa || !lr.is_cfa || !rs.conventional_bayer ||
      !lr.conventional_bayer)
    mismatch("cfa_layout");
  if (rs.cfa != lr.cfa) mismatch("cfa");
  if (info.is_dng && info.has_cfa_pattern) {
    const auto exp = expected_cfa(info);
    if (exp != rs.cfa || exp != lr.cfa) mismatch("cfa_scanner");
  }
  if (info.is_dng) {
    if (info.expected_flip < 0 || lr.flip != info.expected_flip)
      mismatch("orientation");
  }
  if (rs.black != lr.black) mismatch("black_levels");
  if (info.is_dng) {
    const auto exp = expected_black_scanner(info);
    if (exp != rs.black || exp != lr.black) mismatch("black_scanner");
  }
  if (rs.white_level != lr.white_level) mismatch("white_level");
  if (info.is_dng) {
    std::uint32_t exp_white = 0;
    if (info.has_white_level && !info.white_values.empty()) {
      exp_white = info.white_values[0];
    } else if (info.bits_per_sample > 0 && info.bits_per_sample < 31) {
      exp_white = (1u << info.bits_per_sample) - 1u;
    }
    if (exp_white != 0 && (rs.white_level != exp_white ||
                           lr.white_level != exp_white))
      mismatch("white_scanner");
  }
  if (!rs.has_wb || !lr.has_wb) {
    mismatch("wb");
  } else {
    for (int ch = 0; ch < 3; ++ch)
      if (!close_enough(rs.wb[ch], lr.wb[ch])) mismatch("wb");
    if (info.is_dng && info.has_as_shot_neutral) {
      const std::array<float, 3> expected = {
          1.0f / info.as_shot_neutral[0], 1.0f / info.as_shot_neutral[1],
          1.0f / info.as_shot_neutral[2]};
      for (int ch = 0; ch < 3; ++ch)
        if (!close_enough(rs.wb[ch], expected[static_cast<std::size_t>(ch)]) ||
            !close_enough(lr.wb[ch], expected[static_cast<std::size_t>(ch)]))
          mismatch("wb_scanner");
    }
  }
  if (!rs.has_color_matrix || !lr.has_color_matrix) {
    mismatch("dng_color_matrix");
  } else if (!matrices_close(rs.color_matrix, lr.color_matrix)) {
    mismatch("dng_color_matrix");
  } else if (info.is_dng && info.has_color_matrix1 &&
             !matrices_close(rs.color_matrix, info.color_matrix1)) {
    mismatch("dng_color_matrix_scanner");
  }
  if (info.is_dng && info.has_color_matrix1 && info.has_illuminant1 &&
      info.illuminant1 != 21)
    mismatch("dng_color_matrix_illuminant");
}

}  // namespace

bool is_hard_unsupported_code(const std::string& code) {
  static const char* const hard[] = {
      "unsupported_dng_version", "unsupported_dng_layout",
      "unsupported_dng_samples", "unsupported_dng_bps",
      "unsupported_dng_sample_format", "unsupported_dng_compression",
      "dng_lossy_jpeg_unsupported", "unsupported_cfa_pattern",
      "unsupported_cfa_layout", "non_bayer_cfa", "active_area_invalid",
      "dng_crop_invalid", "dng_black_invalid", "dng_white_invalid"};
  for (const auto* h : hard)
    if (code == h) return true;
  return false;
}

CompareResult compare_arms(const DngInfo& info, const NormalizedRaw& rawspeed,
                           const NormalizedRaw& libraw) {
  CompareResult c;
  c.rawspeed_sha256 = rawspeed.pixel_sha256;
  c.libraw_sha256 = libraw.pixel_sha256;
  if (!rawspeed.ok || !libraw.ok) return c;
  c.performed = true;

  const bool same_dims = rawspeed.width == libraw.width &&
                         rawspeed.height == libraw.height &&
                         rawspeed.width > 0 && rawspeed.height > 0;
  if (same_dims) {
    const auto count = static_cast<std::uint64_t>(rawspeed.width) *
                       static_cast<std::uint64_t>(rawspeed.height);
    if (rawspeed.pixels.size() != count || libraw.pixels.size() != count) {
      c.metadata_mismatches.push_back("pixel_buffer_size");
    } else {
      c.pixels_compared = count;
      for (std::uint32_t y = 0; y < rawspeed.height; ++y) {
        for (std::uint32_t x = 0; x < rawspeed.width; ++x) {
          const std::size_t i = static_cast<std::size_t>(y) * rawspeed.width + x;
          const auto a = rawspeed.pixels[i];
          const auto b = libraw.pixels[i];
          if (a != b) {
            ++c.pixel_mismatches;
            const std::uint64_t diff =
                a > b ? std::uint64_t(a - b) : std::uint64_t(b - a);
            if (diff > c.max_abs_diff) c.max_abs_diff = diff;
            if (c.first_mismatch.empty())
              c.first_mismatch = std::to_string(x) + "," + std::to_string(y);
          }
        }
      }
      c.pixels_equal = c.pixel_mismatches == 0;
    }
  }

  check_metadata(info, rawspeed, libraw, c);
  c.metadata_match = c.metadata_mismatches.empty();

  if (!same_dims) {
    add_unique(c.metadata_mismatches, "dimensions");
    c.metadata_match = false;
  }
  if (!c.pixels_equal) add_unique(c.blockers, "pixel_mismatch");
  for (const auto& m : c.metadata_mismatches) add_unique(c.blockers, m);
  for (const auto& code : info.codes) {
    if (!is_hard_unsupported_code(code)) add_unique(c.unconfirmed, code);
  }
  for (const auto& u : c.unconfirmed) add_unique(c.blockers, u);
  return c;
}

int decide_result(ProbeResult& result, const DngInfo& info, bool compare_arm) {
  result.guard.kind = info.guard_kind;
  result.guard.is_tiff = info.is_tiff;
  result.guard.is_dng = info.is_dng;
  result.guard.arw6 = info.arw6;
  result.guard.wrong_image = info.wrong_image;
  result.guard.codes = info.codes;

  const NormalizedRaw& rs = result.rawspeed;
  const NormalizedRaw& lr = result.libraw;

  auto fill_common = [&](const NormalizedRaw& src) {
    result.width = src.width;
    result.height = src.height;
    result.pixels = std::uint64_t(src.width) * src.height;
    result.orientation = src.orientation;
    result.flip = src.flip;
    orient_dimensions(src.flip, src.width, src.height, result.oriented_width,
                      result.oriented_height);
    result.metadata_summary = metadata_summary(result, src);
  };

  // 1. Hard wrong-image / malformed input.
  if (info.kind == DngInfo::Kind::NotRaw ||
      info.kind == DngInfo::Kind::MalformedTiff ||
      info.kind == DngInfo::Kind::TiffNoRawIfd) {
    result.status = "rejected";
    result.decision = "reject";
    result.reason =
        info.reject_reason.empty() ? "not_raw_image" : info.reject_reason;
    result.fallback = false;
    result.adopt = false;
    return 2;
  }

  // 2. Sony ARW6 protection: never hand ARW6 to RawSpeed, keep LibRaw as
  //    owner; report an explicit rejection of the RawSpeed path.
  if (info.arw6) {
    result.status = "rejected";
    result.decision = "fallback_libraw";
    result.reason = "arw6_unsupported";
    result.fallback = true;
    result.adopt = false;
    if (lr.ok)
      fill_common(lr);
    else if (rs.ok)
      fill_common(rs);
    return 2;
  }

  // 3. Non-DNG RAW TIFF: adapter cannot confirm DNG calibration/crop/orient,
  //    so keep LibRaw explicitly.
  if (!info.is_dng) {
    result.reason = "non_dng_unconfirmed";
    if (lr.ok) {
      result.status = "fallback";
      result.decision = "fallback_libraw";
      result.fallback = true;
      result.adopt = false;
      fill_common(lr);
      return 0;
    }
    if (compare_arm && rs.ok) {
      result.status = "rejected";
      result.decision = "fallback_libraw";
      result.fallback = true;
      result.adopt = false;
      result.reason = "libraw_reference_failed";
      fill_common(rs);
      return 2;
    }
    result.status = "rejected";
    result.decision = "reject";
    result.fallback = false;
    result.adopt = false;
    if (rs.ok) fill_common(rs);
    return 2;
  }

  // 4. DNG with a hard unsupported feature code.
  std::string hard_code;
  for (const auto& code : info.codes)
    if (is_hard_unsupported_code(code)) {
      hard_code = code;
      break;
    }
  if (!hard_code.empty()) {
    result.reason = hard_code;
    if (lr.ok) {
      result.status = "fallback";
      result.decision = "fallback_libraw";
      result.fallback = true;
      result.adopt = false;
      fill_common(lr);
      return 0;
    }
    result.status = "rejected";
    result.decision = "reject";
    result.fallback = false;
    result.adopt = false;
    return 2;
  }

  // 5. Single-arm measurement modes.
  if (!compare_arm) {
    const NormalizedRaw& arm = result.arm == "rawspeed" ? rs : lr;
    if (!arm.ok) {
      result.status = "failed";
      result.decision = "reject";
      result.reason =
          arm.error_code.empty() ? "decode_failed" : arm.error_code;
      result.fallback = false;
      result.adopt = false;
      return 2;
    }
    if (result.arm == "rawspeed") {
      // RawSpeed does not parse Orientation; the adapter preserves it from
      // the verified DNG tag scan.
      NormalizedRaw adapted = arm;
      adapted.orientation = info.orientation;
      adapted.flip = info.expected_flip;
      fill_common(adapted);
    } else {
      fill_common(arm);
    }
    result.status = "ok";
    result.decision = "none";
    result.fallback = false;
    result.adopt = false;
    return 0;
  }

  // 6. Compare mode.
  result.compare = compare_arms(info, rs, lr);
  if (!rs.ok && !lr.ok) {
    result.status = "failed";
    result.decision = "reject";
    result.reason = "decode_failed";
    result.fallback = false;
    result.adopt = false;
    return 2;
  }
  if (!rs.ok) {
    result.status = "fallback";
    result.decision = "fallback_libraw";
    result.fallback = true;
    result.adopt = false;
    result.reason =
        rs.error_code.empty() ? "rawspeed_failed" : rs.error_code;
    fill_common(lr);
    return 0;
  }
  if (!lr.ok) {
    result.status = "rejected";
    result.decision = "fallback_libraw";
    result.fallback = true;
    result.adopt = false;
    result.reason = "libraw_reference_failed";
    NormalizedRaw adapted = rs;
    adapted.orientation = info.orientation;
    adapted.flip = info.expected_flip;
    fill_common(adapted);
    return 2;
  }
  if (!result.compare.blockers.empty()) {
    result.status = "fallback";
    result.decision = "fallback_libraw";
    result.fallback = true;
    result.adopt = false;
    result.reason = result.compare.blockers.front();
    fill_common(lr);
    return 0;
  }
  result.status = "match";
  result.decision = "adopt_rawspeed";
  result.fallback = false;
  result.adopt = true;
  result.reason = "";
  NormalizedRaw adapted = rs;
  adapted.orientation = info.orientation;
  adapted.flip = info.expected_flip;
  fill_common(adapted);
  return 0;
}

namespace {

NormalizedRaw make_test_raw() {
  NormalizedRaw r;
  r.ok = true;
  r.raw_width = 8;
  r.raw_height = 6;
  r.crop_x = 0;
  r.crop_y = 0;
  r.width = 8;
  r.height = 6;
  r.orientation = 1;
  r.flip = 0;
  r.is_cfa = true;
  r.conventional_bayer = true;
  r.cfa = {0, 1, 1, 2};
  r.black = {10, 10, 10, 10};
  r.white = {1000, 1000, 1000, 1000};
  r.black_level = 10;
  r.white_level = 1000;
  r.has_wb = true;
  r.wb = {2.0f, 1.0f, 1.5f, 1.0f};
  r.has_color_matrix = true;
  r.color_matrix = {1, 0, 0, 0, 1, 0, 0, 0, 1};
  r.pixels.resize(48);
  for (std::size_t i = 0; i < r.pixels.size(); ++i)
    r.pixels[i] = static_cast<std::uint16_t>(100 + i * 7);
  r.pixel_sha256 = "rawspeed-digest";
  return r;
}

DngInfo make_test_info() {
  DngInfo info;
  info.kind = DngInfo::Kind::Dng;
  info.guard_kind = "dng_bayer";
  info.is_tiff = true;
  info.is_dng = true;
  info.image_width = 8;
  info.image_height = 6;
  info.bits_per_sample = 16;
  info.compression = 1;
  info.photometric = 32803;
  info.samples_per_pixel = 1;
  info.orientation = 1;
  info.expected_flip = 0;
  info.has_cfa_pattern = true;
  info.cfa_is_rgb_bayer = true;
  info.cfa_pattern = {0, 1, 1, 2};
  info.has_black_level = true;
  info.black_repeat_w = 1;
  info.black_repeat_h = 1;
  info.black_values = {10.0};
  info.has_white_level = true;
  info.white_values = {1000};
  info.has_as_shot_neutral = true;
  info.as_shot_neutral = {0.5f, 1.0f, 2.0f / 3.0f};
  info.has_color_matrix1 = true;
  info.color_matrix1 = {1, 0, 0, 0, 1, 0, 0, 0, 1};
  info.has_illuminant1 = true;
  info.illuminant1 = 21;
  info.dng_version_ok = true;
  info.eff_crop_x = 0;
  info.eff_crop_y = 0;
  info.eff_width = 8;
  info.eff_height = 6;
  return info;
}

}  // namespace

bool run_self_test(std::string& failure) {
  auto fail = [&](const std::string& name) {
    failure = name;
    return false;
  };
  if (exif_orientation_to_flip(1) != 0 || exif_orientation_to_flip(6) != 6 ||
      exif_orientation_to_flip(8) != 5 || exif_orientation_to_flip(0) != -1)
    return fail("orientation_map");
  if (!conventional_bayer_cfa({0, 1, 1, 2}) ||
      !conventional_bayer_cfa({2, 1, 1, 0}) ||
      !conventional_bayer_cfa({1, 0, 2, 1}) ||
      !conventional_bayer_cfa({1, 2, 0, 1}))
    return fail("valid_bayer_cfa");
  if (conventional_bayer_cfa({0, 1, 1, 3}) ||
      conventional_bayer_cfa({0, 1, 1, 0}) ||
      conventional_bayer_cfa({1, 1, 1, 1}))
    return fail("invalid_bayer_cfa");
  if (shifted_cfa({0, 1, 1, 2}, 1, 0) !=
          std::array<std::uint8_t, 4>{1, 0, 2, 1} ||
      shifted_cfa({0, 1, 1, 2}, 0, 1) !=
          std::array<std::uint8_t, 4>{1, 2, 0, 1})
    return fail("cfa_shift");

  const auto info = make_test_info();
  auto rs = make_test_raw();
  auto lr = make_test_raw();
  lr.pixel_sha256 = "libraw-digest";

  auto c = compare_arms(info, rs, lr);
  if (!c.performed || !c.pixels_equal || c.pixel_mismatches != 0 ||
      !c.metadata_match || !c.blockers.empty() || !c.unconfirmed.empty())
    return fail("baseline_match");

  auto rs_bad = rs;
  rs_bad.pixels[17] += 3;
  c = compare_arms(info, rs_bad, lr);
  if (c.pixels_equal || c.pixel_mismatches != 1 || c.max_abs_diff != 3 ||
      c.first_mismatch != "1,2" ||
      std::find(c.blockers.begin(), c.blockers.end(), "pixel_mismatch") ==
          c.blockers.end())
    return fail("pixel_mismatch_detected");

  auto lr_bad = lr;
  lr_bad.width = 6;
  lr_bad.pixels.resize(36);
  c = compare_arms(info, rs, lr_bad);
  if (c.pixels_equal || c.metadata_match ||
      std::find(c.metadata_mismatches.begin(), c.metadata_mismatches.end(),
                "crop") == c.metadata_mismatches.end())
    return fail("dimension_mismatch_detected");

  lr_bad = lr;
  lr_bad.cfa = {2, 1, 1, 0};
  c = compare_arms(info, rs, lr_bad);
  if (std::find(c.metadata_mismatches.begin(), c.metadata_mismatches.end(),
                "cfa") == c.metadata_mismatches.end())
    return fail("cfa_mismatch_detected");

  lr_bad = lr;
  lr_bad.black = {11, 10, 10, 10};
  c = compare_arms(info, rs, lr_bad);
  if (std::find(c.metadata_mismatches.begin(), c.metadata_mismatches.end(),
                "black_levels") == c.metadata_mismatches.end())
    return fail("black_mismatch_detected");

  lr_bad = lr;
  lr_bad.white_level = 999;
  lr_bad.white.fill(999);
  c = compare_arms(info, rs, lr_bad);
  if (std::find(c.metadata_mismatches.begin(), c.metadata_mismatches.end(),
                "white_level") == c.metadata_mismatches.end())
    return fail("white_mismatch_detected");

  lr_bad = lr;
  lr_bad.wb[0] = 2.5f;
  c = compare_arms(info, rs, lr_bad);
  if (std::find(c.metadata_mismatches.begin(), c.metadata_mismatches.end(),
                "wb") == c.metadata_mismatches.end())
    return fail("wb_mismatch_detected");

  lr_bad = lr;
  lr_bad.color_matrix[4] = 0.9f;
  c = compare_arms(info, rs, lr_bad);
  if (std::find(c.metadata_mismatches.begin(), c.metadata_mismatches.end(),
                "dng_color_matrix") == c.metadata_mismatches.end())
    return fail("matrix_mismatch_detected");

  lr_bad = lr;
  lr_bad.flip = 6;
  c = compare_arms(info, rs, lr_bad);
  if (std::find(c.metadata_mismatches.begin(), c.metadata_mismatches.end(),
                "orientation") == c.metadata_mismatches.end())
    return fail("orientation_mismatch_detected");

  DngInfo dual = info;
  dual.add_code("dng_dual_illuminant_unconfirmed");
  c = compare_arms(dual, rs, lr);
  if (!c.metadata_match || !c.pixels_equal ||
      std::find(c.unconfirmed.begin(), c.unconfirmed.end(),
                "dng_dual_illuminant_unconfirmed") == c.unconfirmed.end() ||
      std::find(c.blockers.begin(), c.blockers.end(),
                "dng_dual_illuminant_unconfirmed") == c.blockers.end())
    return fail("dual_illuminant_fallback_detected");

  ProbeResult pr;
  pr.arm = "compare";
  pr.rawspeed = rs;
  pr.rawspeed.ok = false;
  pr.rawspeed.error_code = "rawspeed_error";
  pr.libraw = lr;
  pr.libraw.ok = true;
  DngInfo reject = info;
  reject.kind = DngInfo::Kind::NotRaw;
  reject.wrong_image = true;
  reject.reject_reason = "not_raw_image";
  const int code = decide_result(pr, reject, true);
  if (code != 2 || pr.status != "rejected" || pr.decision != "reject")
    return fail("wrong_image_reject");

  ProbeResult arw;
  arw.arm = "compare";
  DngInfo arw_info = info;
  arw_info.is_dng = false;
  arw_info.arw6 = true;
  arw_info.kind = DngInfo::Kind::TiffRawNonDng;
  arw_info.guard_kind = "arw6";
  arw_info.add_code("arw6_unsupported");
  const int arw_code = decide_result(arw, arw_info, true);
  if (arw_code != 2 || arw.status != "rejected" ||
      arw.decision != "fallback_libraw" || !arw.fallback ||
      arw.adopt || arw.reason != "arw6_unsupported")
    return fail("arw6_protection");

  const std::string json = emit_result_json(pr, "rs-sha", "0.22.3");
  if (json.find("\"schema\":1") == std::string::npos ||
      json.find("\"decision\":\"reject\"") == std::string::npos ||
      json.find("\\n") != std::string::npos)
    return fail("json_contract");
  return true;
}

}  // namespace rawprobe
