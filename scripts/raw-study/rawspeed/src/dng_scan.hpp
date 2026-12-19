#pragma once

#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace rawprobe {

// Minimal, bounds-checked TIFF/DNG tag scanner. It never reads outside the
// supplied buffer and never exposes Make/Model/UniqueCameraModel values in
// its output: only classification codes and numeric calibration fields.
struct DngInfo {
  enum class Kind {
    NotRaw,
    MalformedTiff,
    TiffNoRawIfd,
    TiffRawNonDng,
    Dng,
  };
  Kind kind = Kind::NotRaw;
  std::string guard_kind = "unknown";
  std::string reject_reason;  // empty unless a hard reject is proven
  bool is_tiff = false;
  bool is_dng = false;
  bool arw6 = false;
  bool wrong_image = false;

  // Raw IFD geometry and tags.
  std::uint32_t image_width = 0;
  std::uint32_t image_height = 0;
  std::uint32_t bits_per_sample = 0;
  std::uint32_t compression = 0;
  std::uint32_t photometric = 0;
  std::uint32_t samples_per_pixel = 1;
  std::uint32_t sample_format = 1;
  bool has_sample_format = false;

  bool has_orientation = false;
  std::uint32_t orientation = 1;
  int expected_flip = -1;

  bool has_active_area = false;
  std::uint32_t active_top = 0, active_left = 0, active_bottom = 0,
                active_right = 0;

  bool has_default_crop = false;
  std::uint32_t crop_origin_x = 0, crop_origin_y = 0;
  std::uint32_t crop_size_w = 0, crop_size_h = 0;
  bool crop_values_integral = true;

  std::uint32_t eff_crop_x = 0, eff_crop_y = 0;
  std::uint32_t eff_width = 0, eff_height = 0;

  bool has_cfa_pattern = false;
  std::uint32_t cfa_repeat_w = 2, cfa_repeat_h = 2;
  std::array<std::uint8_t, 4> cfa_pattern{0, 1, 1, 2};
  bool cfa_is_rgb_bayer = false;
  bool has_cfa_plane_color = false;
  std::vector<std::uint8_t> cfa_plane_color;
  bool has_cfa_layout = false;
  std::uint32_t cfa_layout = 1;

  bool has_black_level = false;
  std::uint32_t black_repeat_w = 1, black_repeat_h = 1;
  std::vector<double> black_values;
  bool black_values_integral = true;

  bool has_white_level = false;
  std::vector<std::uint32_t> white_values;

  bool has_color_matrix1 = false;
  bool has_color_matrix2 = false;
  std::array<float, 9> color_matrix1{};
  std::array<float, 9> color_matrix2{};
  bool has_illuminant1 = false;
  bool has_illuminant2 = false;
  std::uint32_t illuminant1 = 0;
  std::uint32_t illuminant2 = 0;

  bool has_forward_matrix1 = false;
  bool has_forward_matrix2 = false;
  bool has_camera_calibration1 = false;
  bool has_camera_calibration2 = false;
  bool has_reduction_matrix1 = false;
  bool has_reduction_matrix2 = false;
  bool has_analog_balance = false;
  std::array<float, 4> analog_balance{1.0f, 1.0f, 1.0f, 1.0f};
  bool analog_balance_identity = true;
  bool has_as_shot_neutral = false;
  std::array<float, 3> as_shot_neutral{};
  bool has_as_shot_white_xy = false;
  bool has_linearization = false;
  bool has_opcode1 = false, has_opcode2 = false, has_opcode3 = false;
  bool has_masked_areas = false;
  bool has_black_delta_h = false, has_black_delta_v = false;
  bool has_default_scale = false;
  bool default_scale_unit = true;

  bool dng_version_ok = false;
  std::uint32_t dng_major = 0, dng_minor = 0;

  // Codes that block adoption (keep LibRaw) or reject the input. Numeric
  // metadata is preserved by the adapter; do not put camera/EXIF text here.
  std::vector<std::string> codes;

  void add_code(const std::string& code) {
    for (const auto& existing : codes)
      if (existing == code) return;
    codes.push_back(code);
  }
};

struct FileBytes {
  std::vector<std::uint8_t> data;
  std::string read_error;
  bool ok() const { return read_error.empty(); }
};

FileBytes read_file_bytes(const char* path);
DngInfo scan_dng(const std::vector<std::uint8_t>& data);

// Effective CFA at a crop origin, derived from the raw CFAPattern tag and
// crop-relative offset (dx,dy from the ActiveArea origin).
std::array<std::uint8_t, 4> shifted_cfa(
    const std::array<std::uint8_t, 4>& pattern, std::uint32_t dx,
    std::uint32_t dy);

}  // namespace rawprobe
