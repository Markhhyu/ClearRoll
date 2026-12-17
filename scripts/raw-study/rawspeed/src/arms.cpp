#include "arms.hpp"

#include "sha256.hpp"

#include "RawSpeed-API.h"

#include <libraw/libraw.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <cstdio>
#include <memory>
#include <string>
#include <thread>
#include <vector>

#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#else
#include <fcntl.h>
#include <unistd.h>
#endif

namespace rawprobe {
namespace {

using Clock = std::chrono::steady_clock;

double elapsed_ms(Clock::time_point start) {
  return std::chrono::duration<double, std::milli>(Clock::now() - start)
      .count();
}

std::string canonical_digest(const std::vector<std::uint16_t>& pixels) {
  std::vector<std::uint8_t> bytes;
  bytes.resize(pixels.size() * 2);
  for (std::size_t i = 0; i < pixels.size(); ++i) {
    bytes[i * 2] = static_cast<std::uint8_t>(pixels[i] & 0xff);
    bytes[i * 2 + 1] = static_cast<std::uint8_t>((pixels[i] >> 8) & 0xff);
  }
  return sha256_hex(bytes.data(), bytes.size());
}

std::string classify_rawspeed_error(const char* message) {
  const std::string msg = message ? message : "";
  if (msg.find("No decoder found") != std::string::npos ||
      msg.find("File too small") != std::string::npos)
    return "rawspeed_no_decoder";
  if (msg.find("Unsupported compression") != std::string::npos)
    return "rawspeed_unsupported_compression";
  if (msg.find("Camera not supported") != std::string::npos ||
      msg.find("not allowed to guess") != std::string::npos)
    return "rawspeed_camera_unsupported";
  if (msg.find("Unsupported") != std::string::npos)
    return "rawspeed_unsupported";
  if (msg.find("corrupt") != std::string::npos ||
      msg.find("Corrupt") != std::string::npos ||
      msg.find("truncated") != std::string::npos ||
      msg.find("EOF") != std::string::npos ||
      msg.find("Invalid") != std::string::npos ||
      msg.find("Unable to") != std::string::npos)
    return "rawspeed_decode_failed";
  return "rawspeed_error";
}

std::string classify_libraw_status(int status, const char* stage) {
  if (status == LIBRAW_SUCCESS) return "";
  const std::string prefix = stage ? std::string(stage) + "_" : std::string();
  switch (status) {
  case LIBRAW_FILE_UNSUPPORTED:
    return prefix + "unsupported";
  case LIBRAW_UNSUFFICIENT_MEMORY:
  case LIBRAW_TOO_BIG:
    return prefix + "no_memory";
  case LIBRAW_DATA_ERROR:
    return prefix + "corrupt";
  case LIBRAW_IO_ERROR:
    return prefix + "io_error";
  default:
    return prefix + "failed";
  }
}

std::uint32_t saturating_black(int value) {
  return value < 0 ? 0u : static_cast<std::uint32_t>(value);
}

void silent_data_error(void*, const char*, const INT64) {}

// RawSpeed's writeLog() prints warnings/errors to stdout, and other library
// diagnostics may print to stderr. Silence both file descriptors while an arm
// runs so stray messages (which can name a camera or path) never corrupt the
// single-line JSON contract or leak input identity.
class StdioSilencer final {
public:
  StdioSilencer() {
    std::fflush(stdout);
    std::fflush(stderr);
#ifdef _WIN32
    null_fd_ = _open("NUL", _O_WRONLY);
    if (null_fd_ >= 0) {
      saved_out_ = _dup(_fileno(stdout));
      saved_err_ = _dup(_fileno(stderr));
      if (saved_out_ >= 0) _dup2(null_fd_, _fileno(stdout));
      if (saved_err_ >= 0) _dup2(null_fd_, _fileno(stderr));
    }
#else
    null_fd_ = open("/dev/null", O_WRONLY);
    if (null_fd_ >= 0) {
      saved_out_ = dup(fileno(stdout));
      saved_err_ = dup(fileno(stderr));
      if (saved_out_ >= 0) dup2(null_fd_, fileno(stdout));
      if (saved_err_ >= 0) dup2(null_fd_, fileno(stderr));
    }
#endif
  }
  StdioSilencer(const StdioSilencer&) = delete;
  StdioSilencer& operator=(const StdioSilencer&) = delete;
  ~StdioSilencer() {
    std::fflush(stdout);
    std::fflush(stderr);
#ifdef _WIN32
    if (saved_out_ >= 0) _dup2(saved_out_, _fileno(stdout));
    if (saved_err_ >= 0) _dup2(saved_err_, _fileno(stderr));
    if (saved_out_ >= 0) _close(saved_out_);
    if (saved_err_ >= 0) _close(saved_err_);
    if (null_fd_ >= 0) _close(null_fd_);
#else
    if (saved_out_ >= 0) dup2(saved_out_, fileno(stdout));
    if (saved_err_ >= 0) dup2(saved_err_, fileno(stderr));
    if (saved_out_ >= 0) close(saved_out_);
    if (saved_err_ >= 0) close(saved_err_);
    if (null_fd_ >= 0) close(null_fd_);
#endif
  }

private:
  int saved_out_ = -1;
  int saved_err_ = -1;
  int null_fd_ = -1;
};

}  // namespace

}  // namespace rawprobe

// RawSpeed requires this symbol; cap the process at the task concurrency
// limit (4) and honour an explicit override when it is valid.
extern "C" int rawspeed_get_number_of_processor_cores() {
  static int cached = [] {
    const auto parse = [](const char* name, int max_value) -> int {
      const char* v = std::getenv(name);
      if (!v || !*v) return 0;
      char* end = nullptr;
      const long n = std::strtol(v, &end, 10);
      if (!end || *end != '\0' || n <= 0) return 0;
      return static_cast<int>(std::min<long>(n, max_value));
    };
    int n = parse("RAWPROBE_THREADS", 4);
    if (n == 0) n = parse("OMP_NUM_THREADS", 4);
    if (n == 0)
      n = std::min(4u, std::max(1u, std::thread::hardware_concurrency()));
    return std::max(1, std::min(n, 4));
  }();
  return cached;
}

namespace rawprobe {

std::string rawspeed_version() { return "fbddb2f4ffdcd55096a70040924372dd3d0483a0"; }

std::string libraw_version_string() { return LibRaw::version(); }

NormalizedRaw run_rawspeed_arm(const FileBytes& input, const DngInfo& info,
                               const std::string& cameras_xml,
                               unsigned max_threads, double shared_read_ms,
                               double shared_scan_ms) {
  NormalizedRaw out;
  const auto total_start = Clock::now();
  (void)max_threads;
  const StdioSilencer silence;
  out.timings.read_ms = shared_read_ms;
  out.timings.scan_ms = shared_scan_ms;

  // The immutable file buffer was read and guard-scanned once by main; this
  // arm only borrows it (lifetime covers parser/decoder).
  if (!input.ok()) {
    out.error_code = input.read_error;
    out.timings.total_ms = shared_read_ms + shared_scan_ms +
                           elapsed_ms(total_start);
    return out;
  }
  auto t = Clock::now();
  // 1. Load the RawSpeed camera table (cameras.xml via pugixml).
  std::unique_ptr<rawspeed::CameraMetaData> meta;
  try {
    if (cameras_xml.empty()) {
      out.error_code = "camera_table_unavailable";
      out.timings.table_ms = elapsed_ms(t);
      out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
      return out;
    }
    meta = std::make_unique<rawspeed::CameraMetaData>(cameras_xml.c_str());
  } catch (...) {
    out.error_code = "camera_table_unavailable";
    out.timings.table_ms = elapsed_ms(t);
    out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
    return out;
  }
  out.timings.table_ms = elapsed_ms(t);

  t = Clock::now();
  // 2. Parse the container and check camera support.
  std::unique_ptr<rawspeed::RawDecoder> decoder;
  try {
    rawspeed::Buffer buffer(input.data.data(), input.data.size());
    rawspeed::RawParser parser(buffer);
    decoder = parser.getDecoder(meta.get());
    if (!decoder) {
      out.error_code = "rawspeed_no_decoder";
      out.timings.parse_ms = elapsed_ms(t);
      out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
      return out;
    }
    decoder->failOnUnknown = false;
    decoder->applyCrop = true;
    decoder->applyStage1DngOpcodes = true;
    decoder->uncorrectedRawValues = false;
    decoder->checkSupport(meta.get());
  } catch (const rawspeed::RawspeedException& e) {
    out.error_code = classify_rawspeed_error(e.what());
    out.timings.parse_ms = elapsed_ms(t);
    out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
    return out;
  } catch (...) {
    out.error_code = "rawspeed_error";
    out.timings.parse_ms = elapsed_ms(t);
    out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
    return out;
  }
  out.timings.parse_ms = elapsed_ms(t);

  t = Clock::now();
  // 3. Unpack / decode the raw sensor plane.
  rawspeed::RawImage image = rawspeed::RawImage::create();
  try {
    image = decoder->decodeRaw();
  } catch (const rawspeed::RawspeedException& e) {
    out.error_code = classify_rawspeed_error(e.what());
    out.timings.unpack_ms = elapsed_ms(t);
    out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
    return out;
  } catch (...) {
    out.error_code = "rawspeed_error";
    out.timings.unpack_ms = elapsed_ms(t);
    out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
    return out;
  }
  out.timings.unpack_ms = elapsed_ms(t);

  t = Clock::now();
  // 4. Adapter stage: metadata lookup, crop/CFA/black/white/WB capture and
  //    pixel copy + digest.
  try {
    decoder->decodeMetaData(meta.get());
    const auto& raw = image;
    if (raw->getDataType() != rawspeed::RawImageType::UINT16 ||
        raw->getCpp() != 1 || !raw->isCFA) {
      out.error_code = "rawspeed_unsupported_layout";
      out.timings.adapt_ms = elapsed_ms(t);
      out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
      return out;
    }
    const auto dim = raw->dim;
    const auto uncropped = raw->getUncroppedDim();
    const auto offset = raw->getCropOffset();
    const auto cfa_size = raw->cfa.getSize();
    if (dim.x <= 0 || dim.y <= 0 || uncropped.x <= 0 || uncropped.y <= 0 ||
        offset.x < 0 || offset.y < 0 || cfa_size.x != 2 || cfa_size.y != 2) {
      out.error_code = "rawspeed_unsupported_layout";
      out.timings.adapt_ms = elapsed_ms(t);
      out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
      return out;
    }
    out.raw_width = static_cast<std::uint32_t>(uncropped.x);
    out.raw_height = static_cast<std::uint32_t>(uncropped.y);
    out.crop_x = static_cast<std::uint32_t>(offset.x);
    out.crop_y = static_cast<std::uint32_t>(offset.y);
    out.width = static_cast<std::uint32_t>(dim.x);
    out.height = static_cast<std::uint32_t>(dim.y);
    out.is_cfa = true;

    using CFAColor = rawspeed::CFAColor;
    for (int y = 0; y < 2; ++y) {
      for (int x = 0; x < 2; ++x) {
        const auto c = raw->cfa.getColorAt(x, y);
        std::uint8_t v = 255;
        if (c == CFAColor::RED)
          v = 0;
        else if (c == CFAColor::GREEN)
          v = 1;
        else if (c == CFAColor::BLUE)
          v = 2;
        out.cfa[static_cast<std::size_t>(y * 2 + x)] = v;
      }
    }
    out.conventional_bayer = conventional_bayer_cfa(out.cfa);

    if (raw->blackLevelSeparate) {
      const auto sep = *raw->blackLevelSeparate;
      if (sep.width() >= 2 && sep.height() >= 2) {
        for (int y = 0; y < 2; ++y)
          for (int x = 0; x < 2; ++x)
            out.black[static_cast<std::size_t>(y * 2 + x)] =
                saturating_black(sep(y, x));
        out.has_pattern_black = true;
      }
    } else if (raw->blackLevel >= 0) {
      out.black.fill(static_cast<std::uint32_t>(raw->blackLevel));
    }
    out.black_level = out.black[0];
    out.black_pattern_rows = 2;
    out.black_pattern_cols = 2;

    if (raw->whitePoint && *raw->whitePoint > 0) {
      out.white_level = static_cast<std::uint32_t>(*raw->whitePoint);
      out.white.fill(out.white_level);
    }

    if (raw->metadata.wbCoeffs) {
      const auto& wb = *raw->metadata.wbCoeffs;
      bool valid = true;
      for (int c = 0; c < 3; ++c)
        valid = valid && std::isfinite(wb[c]) && wb[c] > 0.0f;
      if (valid) {
        for (int c = 0; c < 3; ++c) out.wb[c] = wb[c];
        out.wb[3] = out.wb[1];
        out.has_wb = true;
      }
    }

    if (raw->metadata.colorMatrix.size() == 9) {
      bool valid = true;
      std::array<float, 9> cm{};
      for (std::size_t i = 0; i < 9; ++i) {
        const auto& r = raw->metadata.colorMatrix[i];
        if (r.den == 0) {
          valid = false;
          break;
        }
        const float v = static_cast<float>(r.num) / static_cast<float>(r.den);
        if (!std::isfinite(v)) {
          valid = false;
          break;
        }
        cm[i] = v;
      }
      if (valid) {
        out.color_matrix = cm;
        out.has_color_matrix = true;
      }
    }

    const auto cropped = raw->getU16DataAsCroppedArray2DRef();
    if (cropped.croppedWidth != dim.x || cropped.croppedHeight != dim.y) {
      out.error_code = "rawspeed_unsupported_layout";
      out.timings.adapt_ms = elapsed_ms(t);
      out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
      return out;
    }
    const auto pixel_count =
        static_cast<std::uint64_t>(dim.x) * static_cast<std::uint64_t>(dim.y);
    if (pixel_count > (256ull << 20)) {
      out.error_code = "rawspeed_image_too_large";
      out.timings.adapt_ms = elapsed_ms(t);
      out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
      return out;
    }
    out.pixels.resize(static_cast<std::size_t>(pixel_count));
    for (int y = 0; y < dim.y; ++y)
      for (int x = 0; x < dim.x; ++x)
        out.pixels[static_cast<std::size_t>(y) * dim.x + x] = cropped(y, x);
    out.pixel_sha256 = canonical_digest(out.pixels);
    (void)info;
    out.ok = true;
  } catch (const rawspeed::RawspeedException& e) {
    out.ok = false;
    out.pixels.clear();
    out.error_code = classify_rawspeed_error(e.what());
  } catch (...) {
    out.ok = false;
    out.pixels.clear();
    out.error_code = "rawspeed_error";
  }
  out.timings.adapt_ms = elapsed_ms(t);
  out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
  return out;
}

NormalizedRaw run_libraw_arm(const FileBytes& input, const DngInfo& info,
                             double shared_read_ms, double shared_scan_ms) {
  NormalizedRaw out;
  const auto total_start = Clock::now();
  const StdioSilencer silence;
  out.timings.read_ms = shared_read_ms;
  out.timings.scan_ms = shared_scan_ms;

  // LibRaw's open_buffer takes const void* and only reads the caller-owned
  // immutable buffer; the buffer outlives the LibRaw instance below.
  if (!input.ok()) {
    out.error_code = input.read_error;
    out.timings.total_ms = shared_read_ms + shared_scan_ms +
                           elapsed_ms(total_start);
    return out;
  }

  auto t = Clock::now();
  std::unique_ptr<LibRaw> raw;
  try {
    raw = std::make_unique<LibRaw>();
    // Fixed compatible policy; only open/unpack are used here.
    raw->imgdata.params.use_camera_wb = 1;
    raw->imgdata.params.no_auto_bright = 1;
    raw->imgdata.params.output_bps = 16;
    // Never let LibRaw print raw input names/messages to stderr.
    raw->set_dataerror_handler(silent_data_error, nullptr);
  } catch (...) {
    out.error_code = "libraw_init_failed";
    out.timings.table_ms = elapsed_ms(t);
    out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
    return out;
  }
  out.timings.table_ms = elapsed_ms(t);

  t = Clock::now();
  int status = LIBRAW_SUCCESS;
  try {
    status = raw->open_buffer(input.data.data(), input.data.size());
  } catch (...) {
    status = LIBRAW_DATA_ERROR;
  }
  if (status != LIBRAW_SUCCESS) {
    out.error_code = classify_libraw_status(status, "libraw_open");
    out.timings.parse_ms = elapsed_ms(t);
    out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
    return out;
  }
  out.timings.parse_ms = elapsed_ms(t);

  t = Clock::now();
  try {
    status = raw->unpack();
  } catch (...) {
    status = LIBRAW_DATA_ERROR;
  }
  if (status != LIBRAW_SUCCESS) {
    out.error_code = classify_libraw_status(status, "libraw_unpack");
    out.timings.unpack_ms = elapsed_ms(t);
    out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
    return out;
  }
  if (raw->error_count() != 0) {
    out.error_code = "libraw_unpack_data_error";
    out.timings.unpack_ms = elapsed_ms(t);
    out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
    return out;
  }
  out.timings.unpack_ms = elapsed_ms(t);

  t = Clock::now();
  try {
    const auto& sizes = raw->imgdata.sizes;
    const auto& idata = raw->imgdata.idata;
    const auto& color = raw->imgdata.rawdata.color;
    const auto* raw_image = raw->imgdata.rawdata.raw_image;
    if (!raw_image || idata.colors != 3 || idata.filters == 0 ||
        idata.filters == 9 || idata.is_foveon || raw->is_floating_point() ||
        raw->is_fuji_rotated() || sizes.pixel_aspect != 1.0 ||
        sizes.raw_pitch % sizeof(std::uint16_t) != 0) {
      out.error_code = "libraw_unsupported_layout";
      out.timings.adapt_ms = elapsed_ms(t);
      out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
      return out;
    }
    out.raw_width = sizes.raw_width;
    out.raw_height = sizes.raw_height;
    out.is_cfa = true;

    // Confirm LibRaw's ActiveArea matches the scanner's ActiveArea / full
    // image. DefaultCrop is applied on top below using the DNG tags.
    const std::uint32_t exp_active_left =
        info.has_active_area ? info.active_left : 0u;
    const std::uint32_t exp_active_top =
        info.has_active_area ? info.active_top : 0u;
    const std::uint32_t exp_active_w =
        info.has_active_area ? info.active_right - info.active_left
                             : info.image_width;
    const std::uint32_t exp_active_h =
        info.has_active_area ? info.active_bottom - info.active_top
                             : info.image_height;
    if (info.is_dng &&
        (sizes.left_margin != exp_active_left ||
         sizes.top_margin != exp_active_top || sizes.width != exp_active_w ||
         sizes.height != exp_active_h)) {
      out.error_code = "libraw_active_mismatch";
      out.timings.adapt_ms = elapsed_ms(t);
      out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
      return out;
    }
    const std::uint32_t crop_x =
        info.is_dng && info.eff_width > 0 ? info.eff_crop_x : sizes.left_margin;
    const std::uint32_t crop_y =
        info.is_dng && info.eff_height > 0 ? info.eff_crop_y : sizes.top_margin;
    const std::uint32_t width =
        info.is_dng && info.eff_width > 0 ? info.eff_width : sizes.width;
    const std::uint32_t height =
        info.is_dng && info.eff_height > 0 ? info.eff_height : sizes.height;
    if (width == 0 || height == 0 || crop_x + width > sizes.raw_width ||
        crop_y + height > sizes.raw_height) {
      out.error_code = "libraw_crop_out_of_range";
      out.timings.adapt_ms = elapsed_ms(t);
      out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
      return out;
    }
    out.crop_x = crop_x;
    out.crop_y = crop_y;
    out.width = width;
    out.height = height;
    out.flip = sizes.flip;
    if (sizes.flip >= 0 && sizes.flip <= 7) {
      static constexpr int orientation_from_flip[8] = {1, 2, 4, 3, 5, 8, 6, 7};
      out.orientation = orientation_from_flip[sizes.flip];
    }

    // Effective CFA relative to the ActiveArea origin (LibRaw's filters
    // pattern is anchored at the ActiveArea origin).
    const int rel_x0 = static_cast<int>(crop_x) - sizes.left_margin;
    const int rel_y0 = static_cast<int>(crop_y) - sizes.top_margin;
    for (int dy = 0; dy < 2; ++dy) {
      for (int dx = 0; dx < 2; ++dx) {
        const int c =
            raw->COLOR(rel_y0 + dy, rel_x0 + dx);
        std::uint8_t v = 255;
        if (c == 0)
          v = 0;
        else if (c == 1 || c == 3)
          v = 1;
        else if (c == 2)
          v = 2;
        out.cfa[static_cast<std::size_t>(dy * 2 + dx)] = v;
      }
    }
    out.conventional_bayer = conventional_bayer_cfa(out.cfa);
    if (!out.conventional_bayer) {
      out.error_code = "libraw_non_bayer_cfa";
      out.timings.adapt_ms = elapsed_ms(t);
      out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
      return out;
    }

    // Effective per-pixel black levels at the effective crop origin.
    const std::uint32_t pat_rows = color.cblack[4];
    const std::uint32_t pat_cols = color.cblack[5];
    out.has_pattern_black =
        pat_rows > 0 && pat_cols > 0 &&
        (color.cblack[0] || color.cblack[1] || color.cblack[2] ||
         color.cblack[3] || pat_rows > 1 || pat_cols > 1);
    out.black_pattern_rows = pat_rows;
    out.black_pattern_cols = pat_cols;
    out.black_level = color.black;
    out.white_level = color.maximum;
    for (int dy = 0; dy < 2; ++dy) {
      for (int dx = 0; dx < 2; ++dx) {
        const int ry = rel_y0 + dy;
        const int rx = rel_x0 + dx;
        int ch = raw->COLOR(ry, rx);
        if (ch < 0 || ch > 3) ch = 1;
        const std::uint64_t base =
            std::uint64_t(color.black) + color.cblack[ch];
        std::uint64_t pat = 0;
        if (pat_rows > 0 && pat_cols > 0) {
          const auto py =
              static_cast<std::uint32_t>((ry % 2 + 2) % 2) % pat_rows;
          const auto px =
              static_cast<std::uint32_t>((rx % 2 + 2) % 2) % pat_cols;
          pat = color.cblack[6 + py * pat_cols + px];
        }
        out.black[static_cast<std::size_t>(dy * 2 + dx)] =
            static_cast<std::uint32_t>(base + pat);
      }
    }
    out.white.fill(out.white_level);

    {
      bool valid = true;
      bool present = false;
      std::array<float, 9> cm{};
      for (int r = 0; r < 3; ++r) {
        for (int c = 0; c < 3; ++c) {
          const float v = color.dng_color[0].colormatrix[r][c];
          if (!std::isfinite(v)) valid = false;
          if (v != 0.0f) present = true;
          cm[static_cast<std::size_t>(r * 3 + c)] = v;
        }
      }
      if (valid && present) {
        out.color_matrix = cm;
        out.has_color_matrix = true;
      }
    }

    if (color.dng_levels.asshotneutral[0] > 0.0f &&
        color.dng_levels.asshotneutral[1] > 0.0f &&
        color.dng_levels.asshotneutral[2] > 0.0f) {
      bool valid = true;
      for (int c = 0; c < 3; ++c) {
        const float v = 1.0f / color.dng_levels.asshotneutral[c];
        if (!std::isfinite(v) || v <= 0.0f) valid = false;
        out.wb[c] = v;
      }
      if (valid) {
        out.wb[3] = out.wb[1];
        out.has_wb = true;
      }
    }

    const auto stride = sizes.raw_pitch / sizeof(std::uint16_t);
    if (stride < sizes.raw_width) {
      out.error_code = "libraw_unsupported_layout";
      out.timings.adapt_ms = elapsed_ms(t);
      out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
      return out;
    }
    const auto pixel_count =
        static_cast<std::uint64_t>(width) * static_cast<std::uint64_t>(height);
    if (pixel_count > (256ull << 20)) {
      out.error_code = "libraw_image_too_large";
      out.timings.adapt_ms = elapsed_ms(t);
      out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
      return out;
    }
    out.pixels.resize(static_cast<std::size_t>(pixel_count));
    for (std::uint32_t y = 0; y < height; ++y) {
      const auto* row =
          raw_image + static_cast<std::size_t>(crop_y + y) * stride + crop_x;
      std::memcpy(out.pixels.data() + static_cast<std::size_t>(y) * width, row,
                  static_cast<std::size_t>(width) * sizeof(std::uint16_t));
    }
    out.pixel_sha256 = canonical_digest(out.pixels);
    out.ok = true;
  } catch (...) {
    out.ok = false;
    out.pixels.clear();
    out.error_code = "libraw_error";
  }
  out.timings.adapt_ms = elapsed_ms(t);
  out.timings.total_ms = shared_read_ms + shared_scan_ms + elapsed_ms(total_start);
  return out;
}

}  // namespace rawprobe
