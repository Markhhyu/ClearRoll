#include "dng_scan.hpp"
#include "probe_types.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <fstream>
#include <set>
#include <utility>

namespace rawprobe {
namespace {

struct Entry {
  std::uint16_t tag = 0;
  std::uint16_t type = 0;
  std::uint32_t count = 0;
  std::uint64_t data_pos = 0;  // absolute position of payload in file
  std::uint32_t byte_size = 0;
};

struct Ifd {
  std::uint32_t offset = 0;
  std::vector<Entry> entries;

  const Entry* find(std::uint16_t tag) const {
    for (const auto& e : entries)
      if (e.tag == tag) return &e;
    return nullptr;
  }
};

struct TiffView {
  const std::vector<std::uint8_t>& data;
  bool little = true;

  bool has(std::uint64_t pos, std::uint64_t size) const {
    return pos <= data.size() && size <= data.size() - pos;
  }
  std::uint16_t u16(std::uint64_t pos) const {
    const auto a = data[static_cast<std::size_t>(pos)];
    const auto b = data[static_cast<std::size_t>(pos + 1)];
    return little ? std::uint16_t(a | (b << 8)) : std::uint16_t((a << 8) | b);
  }
  std::uint32_t u32(std::uint64_t pos) const {
    const auto a = data[static_cast<std::size_t>(pos)];
    const auto b = data[static_cast<std::size_t>(pos + 1)];
    const auto c = data[static_cast<std::size_t>(pos + 2)];
    const auto d = data[static_cast<std::size_t>(pos + 3)];
    if (little)
      return std::uint32_t(a) | (std::uint32_t(b) << 8) |
             (std::uint32_t(c) << 16) | (std::uint32_t(d) << 24);
    return (std::uint32_t(a) << 24) | (std::uint32_t(b) << 16) |
           (std::uint32_t(c) << 8) | std::uint32_t(d);
  }
  std::int32_t i32(std::uint64_t pos) const {
    return static_cast<std::int32_t>(u32(pos));
  }
};

std::uint32_t type_size(std::uint16_t type) {
  switch (type) {
  case 1:  // BYTE
  case 2:  // ASCII
  case 6:  // SBYTE
  case 7:  // UNDEFINED
    return 1;
  case 3:  // SHORT
  case 8:  // SSHORT
    return 2;
  case 4:  // LONG
  case 9:  // SLONG
  case 11: // FLOAT
  case 13: // IFD/OFFSET
    return 4;
  case 5:  // RATIONAL
  case 10: // SRATIONAL
  case 12: // DOUBLE
    return 8;
  default:
    return 0;
  }
}

bool is_int_type(std::uint16_t t) {
  return t == 1 || t == 3 || t == 4 || t == 7 || t == 13 || t == 6 || t == 8 ||
         t == 9;
}

bool read_uint(const TiffView& v, const Entry& e, std::uint32_t index,
               std::uint32_t& out) {
  if (index >= e.count) return false;
  const std::uint64_t pos = e.data_pos + std::uint64_t(index) * type_size(e.type);
  switch (e.type) {
  case 1:
  case 7:
    out = v.data[static_cast<std::size_t>(pos)];
    return true;
  case 3:
    out = v.u16(pos);
    return true;
  case 4:
  case 13:
    out = v.u32(pos);
    return true;
  case 6:
    out = static_cast<std::uint8_t>(v.data[static_cast<std::size_t>(pos)]);
    return true;
  case 8:
    out = static_cast<std::uint16_t>(v.u16(pos));
    return true;
  case 9:
    out = v.u32(pos);
    return true;
  default:
    return false;
  }
}

bool read_real(const TiffView& v, const Entry& e, std::uint32_t index,
               double& out) {
  if (index >= e.count) return false;
  const std::uint64_t pos = e.data_pos + std::uint64_t(index) * type_size(e.type);
  switch (e.type) {
  case 1:
  case 3:
  case 4:
  case 6:
  case 8:
  case 9:
  case 13: {
    std::uint32_t u = 0;
    if (!read_uint(v, e, index, u)) return false;
    if (e.type == 6 || e.type == 8 || e.type == 9)
      out = static_cast<double>(static_cast<std::int32_t>(u));
    else
      out = static_cast<double>(u);
    return true;
  }
  case 5: {
    const auto n = v.u32(pos);
    const auto d = v.u32(pos + 4);
    if (d == 0) return false;
    out = static_cast<double>(n) / static_cast<double>(d);
    return true;
  }
  case 10: {
    const auto n = v.i32(pos);
    const auto d = v.i32(pos + 4);
    if (d == 0) return false;
    out = static_cast<double>(n) / static_cast<double>(d);
    return true;
  }
  case 11: {
    const auto u = v.u32(pos);
    float f;
    std::memcpy(&f, &u, sizeof(f));
    out = f;
    return std::isfinite(out);
  }
  case 12: {
    const auto lo = v.u32(pos);
    const auto hi = v.u32(pos + 4);
    const std::uint64_t u = v.little
                                ? (std::uint64_t(lo) | (std::uint64_t(hi) << 32))
                                : ((std::uint64_t(lo) << 32) | hi);
    double d;
    std::memcpy(&d, &u, sizeof(d));
    if (!std::isfinite(d)) return false;
    out = d;
    return true;
  }
  default:
    return false;
  }
}

bool read_string_upper_prefix(const TiffView& v, const Entry& e,
                              const char* prefix) {
  if (e.type != 2 || e.count == 0) return false;
  const std::size_t n = std::min<std::size_t>(e.count, std::strlen(prefix));
  if (n < std::strlen(prefix)) return false;
  for (std::size_t i = 0; i < n; ++i) {
    char c = static_cast<char>(v.data[static_cast<std::size_t>(e.data_pos + i)]);
    if (c >= 'a' && c <= 'z') c = static_cast<char>(c - 'a' + 'A');
    if (c != prefix[i]) return false;
  }
  return true;
}

std::vector<Ifd> parse_ifds(const TiffView& v, bool& ok) {
  ok = false;
  std::vector<Ifd> ifds;
  if (!v.has(4, 4)) return ifds;
  std::vector<std::uint32_t> pending;
  const auto first = v.u32(4);
  if (first == 0) return ifds;
  pending.push_back(first);
  std::set<std::uint32_t> visited;
  while (!pending.empty()) {
    const auto offset = pending.back();
    pending.pop_back();
    if (offset == 0) continue;
    if (visited.count(offset)) continue;
    if (visited.size() > 64) return ifds;
    visited.insert(offset);
    if (offset > v.data.size() || !v.has(offset, 2)) return ifds;
    const auto count = v.u16(offset);
    if (count > 4096) return ifds;
    const std::uint64_t table = std::uint64_t(offset) + 2;
    if (!v.has(table, std::uint64_t(count) * 12 + 4)) return ifds;
    Ifd ifd;
    ifd.offset = offset;
    ifd.entries.reserve(count);
    for (std::uint32_t i = 0; i < count; ++i) {
      const std::uint64_t rec = table + std::uint64_t(i) * 12;
      Entry e;
      e.tag = v.u16(rec);
      e.type = v.u16(rec + 2);
      e.count = v.u32(rec + 4);
      const auto unit = type_size(e.type);
      if (unit == 0) return ifds;
      const std::uint64_t bytes = std::uint64_t(unit) * e.count;
      if (bytes > 1ull << 30) return ifds;
      e.byte_size = static_cast<std::uint32_t>(bytes);
      if (bytes <= 4) {
        e.data_pos = rec + 8;
      } else {
        const auto ptr = v.u32(rec + 8);
        if (!v.has(ptr, bytes)) return ifds;
        e.data_pos = ptr;
      }
      ifd.entries.push_back(e);
    }
    const auto next = v.u32(table + std::uint64_t(count) * 12);
    ifds.push_back(ifd);
    if (next != 0) pending.push_back(next);
    // SubIFDs and Exif IFD may hold the raw IFD or DNG metadata.
    for (const auto& e : ifds.back().entries) {
      if (e.tag == 330 || e.tag == 34665) {
        if (is_int_type(e.type) && e.count > 0 && e.count <= 16) {
          for (std::uint32_t i = 0; i < e.count; ++i) {
            std::uint32_t sub = 0;
            if (read_uint(v, e, i, sub) && sub != 0) pending.push_back(sub);
          }
        }
      }
    }
  }
  ok = true;
  return ifds;
}

const Entry* find_entry(const std::vector<Ifd>& ifds,
                        const Ifd* preferred, std::uint16_t tag,
                        const Ifd** owner = nullptr) {
  if (preferred) {
    if (const auto* e = preferred->find(tag)) {
      if (owner) *owner = preferred;
      return e;
    }
  }
  for (const auto& ifd : ifds) {
    if (const auto* e = ifd.find(tag)) {
      if (owner) *owner = &ifd;
      return e;
    }
  }
  return nullptr;
}

bool parse_matrix(const TiffView& v, const Entry& e,
                  std::array<float, 9>& out) {
  if (e.count < 9) return false;
  for (std::uint32_t i = 0; i < 9; ++i) {
    double val = 0;
    if (!read_real(v, e, i, val) || !std::isfinite(val)) return false;
    out[i] = static_cast<float>(val);
  }
  return true;
}

}  // namespace

FileBytes read_file_bytes(const char* path) {
  FileBytes out;
  std::ifstream in(path, std::ios::binary);
  if (!in) {
    out.read_error = "io_error";
    return out;
  }
  in.seekg(0, std::ios::end);
  const auto end = in.tellg();
  if (end < 0) {
    out.read_error = "io_error";
    return out;
  }
  if (end == 0) {
    out.read_error = "empty_file";
    return out;
  }
  if (static_cast<std::uint64_t>(end) > (512ull << 20)) {
    out.read_error = "file_too_large";
    return out;
  }
  in.seekg(0, std::ios::beg);
  out.data.resize(static_cast<std::size_t>(end));
  if (!in.read(reinterpret_cast<char*>(out.data.data()),
               static_cast<std::streamsize>(out.data.size()))) {
    out.data.clear();
    out.read_error = "io_error";
  }
  return out;
}

std::array<std::uint8_t, 4> shifted_cfa(
    const std::array<std::uint8_t, 4>& pattern, std::uint32_t dx,
    std::uint32_t dy) {
  std::array<std::uint8_t, 4> out{};
  for (std::uint32_t y = 0; y < 2; ++y)
    for (std::uint32_t x = 0; x < 2; ++x)
      out[y * 2 + x] = pattern[((y + dy) % 2) * 2 + ((x + dx) % 2)];
  return out;
}

DngInfo scan_dng(const std::vector<std::uint8_t>& data) {
  DngInfo info;
  // Reject obvious non-RAW image formats before TIFF parsing.
  static constexpr std::uint8_t png_sig[8] = {0x89, 'P', 'N', 'G', 0x0d, 0x0a,
                                              0x1a, 0x0a};
  if (data.size() >= 8 && std::memcmp(data.data(), png_sig, 8) == 0) {
    info.kind = DngInfo::Kind::NotRaw;
    info.guard_kind = "not_raw";
    info.reject_reason = "not_raw_image";
    info.wrong_image = true;
    return info;
  }
  if (data.size() >= 3 && data[0] == 0xff && data[1] == 0xd8 &&
      data[2] == 0xff) {
    info.kind = DngInfo::Kind::NotRaw;
    info.guard_kind = "not_raw";
    info.reject_reason = "not_raw_image";
    info.wrong_image = true;
    return info;
  }
  if (data.size() < 8 ||
      !((data[0] == 'I' && data[1] == 'I') ||
        (data[0] == 'M' && data[1] == 'M'))) {
    info.kind = data.empty() ? DngInfo::Kind::NotRaw
                             : DngInfo::Kind::NotRaw;
    info.guard_kind = "not_raw";
    info.reject_reason = "not_raw_image";
    info.wrong_image = true;
    return info;
  }
  TiffView v{data, data[0] == 'I'};
  const auto magic = v.u16(2);
  if (magic != 42) {
    info.kind = DngInfo::Kind::MalformedTiff;
    info.guard_kind = "malformed_tiff";
    info.reject_reason = "malformed_tiff";
    info.wrong_image = true;
    return info;
  }
  info.is_tiff = true;
  bool ok = false;
  auto ifds = parse_ifds(v, ok);
  if (!ok || ifds.empty()) {
    info.kind = DngInfo::Kind::MalformedTiff;
    info.guard_kind = "malformed_tiff";
    info.reject_reason = "malformed_tiff";
    info.wrong_image = true;
    return info;
  }

  // Locate DNGVersion anywhere.
  const Entry* dng_version = nullptr;
  for (const auto& ifd : ifds) {
    if (const auto* e = ifd.find(50706)) {
      dng_version = e;
      break;
    }
  }
  info.is_dng = dng_version != nullptr;

  // Find a raw CFA IFD. Prefer full-resolution CFA IFDs.
  const Ifd* raw_ifd = nullptr;
  const Ifd* fallback_raw_ifd = nullptr;
  for (const auto& ifd : ifds) {
    const auto* photometric = ifd.find(262);
    const auto* compression = ifd.find(259);
    const auto* width = ifd.find(256);
    const auto* height = ifd.find(257);
    if (!photometric || !compression || !width || !height) continue;
    std::uint32_t ph = 0;
    if (!read_uint(v, *photometric, 0, ph)) continue;
    if (ph != 32803) continue;
    const auto* subfile = ifd.find(254);
    std::uint32_t sub = 0;
    bool full = true;
    if (subfile && read_uint(v, *subfile, 0, sub))
      full = (sub & 1) == 0 && (sub & 4) == 0;
    if (full) {
      raw_ifd = &ifd;
      break;
    }
    if (!fallback_raw_ifd) fallback_raw_ifd = &ifd;
  }
  if (!raw_ifd) raw_ifd = fallback_raw_ifd;

  // Detect Sony ARW6 (non-DNG, compression 32766) before any library call.
  if (!info.is_dng) {
    bool make_sony = false;
    for (const auto& ifd : ifds) {
      if (const auto* make = ifd.find(271)) {
        if (read_string_upper_prefix(v, *make, "SONY")) {
          make_sony = true;
          break;
        }
      }
    }
    const Ifd* probe = raw_ifd;
    if (!probe) {
      for (const auto& ifd : ifds) {
        if (ifd.find(259) && ifd.find(262)) {
          probe = &ifd;
          break;
        }
      }
    }
    std::uint32_t comp = 0, ph = 0;
    if (probe) {
      if (const auto* e = probe->find(259)) read_uint(v, *e, 0, comp);
      if (const auto* e = probe->find(262)) read_uint(v, *e, 0, ph);
    }
    if (comp == 32766 && (make_sony || ph == 32803)) {
      info.kind = DngInfo::Kind::TiffRawNonDng;
      info.guard_kind = "arw6";
      info.arw6 = true;
      info.compression = comp;
      info.add_code("arw6_unsupported");
      info.reject_reason = "arw6_unsupported";
      return info;
    }
    if (!raw_ifd) {
      // Ordinary RGB TIFF (e.g. host_smoke.write_tiff16), not a RAW.
      info.kind = DngInfo::Kind::TiffNoRawIfd;
      info.guard_kind = "not_raw";
      info.reject_reason = "not_bayer_raw";
      info.wrong_image = true;
      return info;
    }
    info.kind = DngInfo::Kind::TiffRawNonDng;
    info.guard_kind = "tiff_bayer";
    info.add_code("non_dng_unconfirmed");
    return info;
  }

  info.kind = DngInfo::Kind::Dng;
  info.guard_kind = "dng_bayer";

  if (dng_version && dng_version->count >= 4) {
    std::uint32_t b0 = 0, b1 = 0;
    if (read_uint(v, *dng_version, 0, b0) &&
        read_uint(v, *dng_version, 1, b1)) {
      info.dng_major = b0;
      info.dng_minor = b1;
      info.dng_version_ok = (b0 == 1);
    }
  }
  if (!info.dng_version_ok) info.add_code("unsupported_dng_version");

  if (!raw_ifd) {
    info.add_code("unsupported_dng_layout");
    info.add_code("no_cfa_ifd");
    info.guard_kind = "dng_non_bayer";
    return info;
  }

  auto req_u32 = [&](const Ifd* preferred, std::uint16_t tag,
                     std::uint32_t& out) -> bool {
    const auto* e = find_entry(ifds, preferred, tag);
    if (!e || e->count == 0) return false;
    return read_uint(v, *e, 0, out);
  };

  req_u32(raw_ifd, 256, info.image_width);
  req_u32(raw_ifd, 257, info.image_height);
  req_u32(raw_ifd, 258, info.bits_per_sample);
  req_u32(raw_ifd, 259, info.compression);
  req_u32(raw_ifd, 262, info.photometric);
  req_u32(raw_ifd, 277, info.samples_per_pixel);
  if (const auto* e = find_entry(ifds, raw_ifd, 339)) {
    if (read_uint(v, *e, 0, info.sample_format))
      info.has_sample_format = true;
  }
  if (info.image_width == 0 || info.image_height == 0)
    info.add_code("unsupported_dng_layout");
  if (info.photometric != 32803) info.add_code("unsupported_dng_layout");
  if (info.samples_per_pixel != 1) info.add_code("unsupported_dng_samples");
  if (info.bits_per_sample < 1 || info.bits_per_sample > 16)
    info.add_code("unsupported_dng_bps");
  else if (info.bits_per_sample != 16)
    info.add_code("dng_bps_unconfirmed");
  if (info.has_sample_format && info.sample_format != 1)
    info.add_code("unsupported_dng_sample_format");
  if (info.compression != 1) {
    if (info.compression == 7 || info.compression == 0x884c)
      info.add_code("dng_lossy_jpeg_unsupported");
    else
      info.add_code("unsupported_dng_compression");
  }

  // Orientation (tag 274). LibRaw maps EXIF orientation through "50132467".
  if (const auto* e = find_entry(ifds, raw_ifd, 274)) {
    std::uint32_t o = 0;
    if (read_uint(v, *e, 0, o)) {
      info.has_orientation = true;
      info.orientation = o;
    }
  }
  if (info.orientation < 1 || info.orientation > 8) {
    info.add_code("orientation_unconfirmed");
    info.expected_flip = -1;
  } else {
    info.expected_flip =
        (info.orientation == 1) ? 0
        : (info.orientation == 2) ? 1
        : (info.orientation == 3) ? 3
        : (info.orientation == 4) ? 2
        : (info.orientation == 5) ? 4
        : (info.orientation == 6) ? 6
        : (info.orientation == 7) ? 7
                                  : 5;
  }

  // ActiveArea.
  if (const auto* e = find_entry(ifds, raw_ifd, 50829)) {
    std::uint32_t a[4] = {};
    bool good = e->count >= 4;
    for (int i = 0; i < 4 && good; ++i) good = read_uint(v, *e, i, a[i]);
    if (good && a[0] < a[2] && a[1] < a[3] && a[2] <= info.image_height &&
        a[3] <= info.image_width) {
      info.has_active_area = true;
      info.active_top = a[0];
      info.active_left = a[1];
      info.active_bottom = a[2];
      info.active_right = a[3];
    } else {
      info.add_code("active_area_invalid");
    }
  }

  // DefaultCropOrigin / DefaultCropSize. Values must be integral.
  bool crop_origin_present = false, crop_size_present = false;
  std::uint32_t cox = 0, coy = 0, csw = 0, csh = 0;
  if (const auto* e = find_entry(ifds, raw_ifd, 50719)) {
    double x = 0, y = 0;
    if (e->count >= 2 && read_real(v, *e, 0, x) &&
        read_real(v, *e, 1, y) && x >= 0 && y >= 0) {
      if (std::fabs(x - std::round(x)) < 1e-9 &&
          std::fabs(y - std::round(y)) < 1e-9) {
        cox = static_cast<std::uint32_t>(std::llround(x));
        coy = static_cast<std::uint32_t>(std::llround(y));
        crop_origin_present = true;
      } else {
        info.crop_values_integral = false;
      }
    } else {
      info.add_code("dng_crop_invalid");
    }
  }
  if (const auto* e = find_entry(ifds, raw_ifd, 50720)) {
    double w = 0, h = 0;
    if (e->count >= 2 && read_real(v, *e, 0, w) &&
        read_real(v, *e, 1, h) && w > 0 && h > 0) {
      if (std::fabs(w - std::round(w)) < 1e-9 &&
          std::fabs(h - std::round(h)) < 1e-9) {
        csw = static_cast<std::uint32_t>(std::llround(w));
        csh = static_cast<std::uint32_t>(std::llround(h));
        crop_size_present = true;
      } else {
        info.crop_values_integral = false;
      }
    } else {
      info.add_code("dng_crop_invalid");
    }
  }
  if (crop_origin_present != crop_size_present)
    info.add_code("dng_crop_unconfirmed");
  if (!info.crop_values_integral) info.add_code("dng_crop_fractional");
  if (crop_origin_present && crop_size_present) {
    info.has_default_crop = true;
    info.crop_origin_x = cox;
    info.crop_origin_y = coy;
    info.crop_size_w = csw;
    info.crop_size_h = csh;
  }

  // Compute effective crop exactly as RawSpeed's DngDecoder does.
  std::uint32_t ex = 0, ey = 0, ew = info.image_width, eh = info.image_height;
  if (info.has_active_area) {
    ex = info.active_left;
    ey = info.active_top;
    ew = info.active_right - info.active_left;
    eh = info.active_bottom - info.active_top;
  }
  if (info.has_default_crop && info.crop_values_integral) {
    const auto nx = ex + info.crop_origin_x;
    const auto ny = ey + info.crop_origin_y;
    if (info.crop_origin_x < ew && info.crop_origin_y < eh) {
      const auto nw = ew - info.crop_origin_x;
      const auto nh = eh - info.crop_origin_y;
      if (info.crop_size_w <= nw && info.crop_size_h <= nh) {
        ex = nx;
        ey = ny;
        ew = info.crop_size_w;
        eh = info.crop_size_h;
      } else {
        info.add_code("dng_crop_invalid");
      }
    } else {
      info.add_code("dng_crop_invalid");
    }
  }
  if (ew == 0 || eh == 0 || ex > info.image_width ||
      ey > info.image_height || ew > info.image_width - ex ||
      eh > info.image_height - ey) {
    info.add_code("dng_crop_invalid");
  } else {
    info.eff_crop_x = ex;
    info.eff_crop_y = ey;
    info.eff_width = ew;
    info.eff_height = eh;
  }

  // CFA pattern.
  if (const auto* dim = find_entry(ifds, raw_ifd, 33421)) {
    std::uint32_t rw = 0, rh = 0;
    if (dim->count >= 2 && read_uint(v, *dim, 0, rw) &&
        read_uint(v, *dim, 1, rh)) {
      info.cfa_repeat_w = rw;
      info.cfa_repeat_h = rh;
    } else {
      info.add_code("unsupported_cfa_pattern");
    }
  }
  if (const auto* pat = find_entry(ifds, raw_ifd, 33422)) {
    if (pat->count >= 4 && info.cfa_repeat_w == 2 && info.cfa_repeat_h == 2) {
      bool good = true;
      for (int i = 0; i < 4; ++i) {
        std::uint32_t c = 0;
        if (!read_uint(v, *pat, static_cast<std::uint32_t>(i), c) || c > 6) {
          good = false;
          break;
        }
        info.cfa_pattern[static_cast<std::size_t>(i)] =
            static_cast<std::uint8_t>(c);
      }
      info.has_cfa_pattern = good;
      if (good && conventional_bayer_cfa(info.cfa_pattern))
        info.cfa_is_rgb_bayer = true;
    } else {
      info.add_code("unsupported_cfa_pattern");
    }
  } else {
    info.add_code("unsupported_cfa_pattern");
  }
  if (info.has_cfa_pattern && !info.cfa_is_rgb_bayer)
    info.add_code("non_bayer_cfa");
  if (const auto* pc = find_entry(ifds, raw_ifd, 50710)) {
    info.has_cfa_plane_color = true;
    for (std::uint32_t i = 0; i < pc->count; ++i) {
      std::uint32_t c = 0;
      if (read_uint(v, *pc, i, c)) info.cfa_plane_color.push_back(
          static_cast<std::uint8_t>(c));
    }
    if (info.cfa_plane_color.size() != 3 ||
        info.cfa_plane_color[0] != 0 || info.cfa_plane_color[1] != 1 ||
        info.cfa_plane_color[2] != 2)
      info.add_code("non_bayer_cfa");
  }
  if (const auto* layout = find_entry(ifds, raw_ifd, 50711)) {
    std::uint32_t l = 0;
    if (read_uint(v, *layout, 0, l)) {
      info.has_cfa_layout = true;
      info.cfa_layout = l;
      if (l != 1) info.add_code("unsupported_cfa_layout");
    }
  }

  // BlackLevelRepeatDim / BlackLevel.
  if (const auto* dim = find_entry(ifds, raw_ifd, 50713)) {
    std::uint32_t rw = 0, rh = 0;
    if (dim->count >= 2 && read_uint(v, *dim, 0, rw) &&
        read_uint(v, *dim, 1, rh) && rw > 0 && rh > 0) {
      info.black_repeat_w = rw;
      info.black_repeat_h = rh;
    } else {
      info.add_code("dng_black_pattern_unconfirmed");
    }
  }
  if (const auto* bl = find_entry(ifds, raw_ifd, 50714)) {
    info.has_black_level = true;
    const auto values = std::min<std::uint32_t>(
        bl->count, info.black_repeat_w * info.black_repeat_h);
    for (std::uint32_t i = 0; i < values; ++i) {
      double x = 0;
      if (!read_real(v, *bl, i, x) || !std::isfinite(x) || x < 0) {
        info.add_code("dng_black_invalid");
        info.has_black_level = false;
        break;
      }
      if (std::fabs(x - std::round(x)) > 1e-9)
        info.black_values_integral = false;
      info.black_values.push_back(x);
    }
    if (bl->count < info.black_repeat_w * info.black_repeat_h)
      info.add_code("dng_black_pattern_unconfirmed");
    if (!info.black_values_integral)
      info.add_code("dng_black_fractional");
    if (!((info.black_repeat_w == 1 && info.black_repeat_h == 1 &&
           info.black_values.size() == 1) ||
          (info.black_repeat_w == 2 && info.black_repeat_h == 2 &&
           info.black_values.size() == 4))) {
      info.add_code("dng_black_pattern_unconfirmed");
    }
  }

  // WhiteLevel.
  if (const auto* wl = find_entry(ifds, raw_ifd, 50717)) {
    for (std::uint32_t i = 0; i < wl->count; ++i) {
      std::uint32_t w = 0;
      if (!read_uint(v, *wl, i, w) || w == 0) {
        info.add_code("dng_white_invalid");
        break;
      }
      info.white_values.push_back(w);
    }
    info.has_white_level = !info.white_values.empty();
    if (info.white_values.size() > 1)
      info.add_code("dng_white_per_channel_unconfirmed");
  }

  // White balance.
  if (const auto* asn = find_entry(ifds, raw_ifd, 50728)) {
    bool good = asn->count >= 3;
    for (int i = 0; i < 3 && good; ++i) {
      double x = 0;
      good = read_real(v, *asn, static_cast<std::uint32_t>(i), x) &&
             x > 0.0 && std::isfinite(x);
      if (good) info.as_shot_neutral[static_cast<std::size_t>(i)] =
          static_cast<float>(x);
    }
    info.has_as_shot_neutral = good;
    if (!good) info.add_code("dng_white_balance_unconfirmed");
  } else if (find_entry(ifds, raw_ifd, 50729)) {
    info.has_as_shot_white_xy = true;
    info.add_code("dng_white_balance_unconfirmed");
  } else {
    info.add_code("dng_white_balance_unconfirmed");
  }

  // Color calibration.
  if (const auto* cm1 = find_entry(ifds, raw_ifd, 50721)) {
    info.has_color_matrix1 = parse_matrix(v, *cm1, info.color_matrix1);
    if (!info.has_color_matrix1) info.add_code("dng_color_matrix_unconfirmed");
  }
  if (const auto* cm2 = find_entry(ifds, raw_ifd, 50722)) {
    info.has_color_matrix2 = parse_matrix(v, *cm2, info.color_matrix2);
    if (!info.has_color_matrix2) info.add_code("dng_color_matrix_unconfirmed");
  }
  if (const auto* il1 = find_entry(ifds, raw_ifd, 50778)) {
    std::uint32_t x = 0;
    if (read_uint(v, *il1, 0, x)) {
      info.has_illuminant1 = true;
      info.illuminant1 = x;
    }
  }
  if (const auto* il2 = find_entry(ifds, raw_ifd, 50779)) {
    std::uint32_t x = 0;
    if (read_uint(v, *il2, 0, x)) {
      info.has_illuminant2 = true;
      info.illuminant2 = x;
    }
  }
  if (info.has_color_matrix2 || info.has_illuminant2)
    info.add_code("dng_dual_illuminant_unconfirmed");
  if (!info.has_color_matrix1)
    info.add_code("dng_color_matrix_unconfirmed");
  else if (!info.has_illuminant1 || info.illuminant1 != 21)
    info.add_code("dng_color_matrix_unconfirmed");

  if (find_entry(ifds, raw_ifd, 50723)) {
    info.has_camera_calibration1 = true;
    info.add_code("dng_camera_calibration_unconfirmed");
  }
  if (find_entry(ifds, raw_ifd, 50724)) {
    info.has_camera_calibration2 = true;
    info.add_code("dng_camera_calibration_unconfirmed");
  }
  if (find_entry(ifds, raw_ifd, 50964)) {
    info.has_forward_matrix1 = true;
    info.add_code("dng_forward_matrix_unconfirmed");
  }
  if (find_entry(ifds, raw_ifd, 50965)) {
    info.has_forward_matrix2 = true;
    info.add_code("dng_forward_matrix_unconfirmed");
  }
  if (find_entry(ifds, raw_ifd, 50725)) {
    info.has_reduction_matrix1 = true;
    info.add_code("dng_reduction_matrix_unconfirmed");
  }
  if (find_entry(ifds, raw_ifd, 50726)) {
    info.has_reduction_matrix2 = true;
    info.add_code("dng_reduction_matrix_unconfirmed");
  }
  if (const auto* ab = find_entry(ifds, raw_ifd, 50727)) {
    info.has_analog_balance = true;
    for (int i = 0; i < 4; ++i) {
      double x = 1.0;
      if (i < static_cast<int>(ab->count))
        read_real(v, *ab, static_cast<std::uint32_t>(i), x);
      info.analog_balance[static_cast<std::size_t>(i)] =
          static_cast<float>(x);
      if (std::fabs(x - 1.0) > 1e-6) info.analog_balance_identity = false;
    }
    if (!info.analog_balance_identity)
      info.add_code("dng_analog_balance_unconfirmed");
  }
  if (const auto* lt = find_entry(ifds, raw_ifd, 50712)) {
    if (lt->count > 0) {
      info.has_linearization = true;
      info.add_code("dng_linearization_unconfirmed");
    }
  }
  if (const auto* op = find_entry(ifds, raw_ifd, 51008)) {
    if (op->count > 0) {
      info.has_opcode1 = true;
      info.add_code("dng_opcode_list_unconfirmed");
    }
  }
  if (const auto* op = find_entry(ifds, raw_ifd, 51009)) {
    if (op->count > 0) {
      info.has_opcode2 = true;
      info.add_code("dng_opcode_list_unconfirmed");
    }
  }
  if (const auto* op = find_entry(ifds, raw_ifd, 51022)) {
    if (op->count > 0) {
      info.has_opcode3 = true;
      info.add_code("dng_opcode_list_unconfirmed");
    }
  }
  if (const auto* ma = find_entry(ifds, raw_ifd, 50830)) {
    if (ma->count > 0) {
      info.has_masked_areas = true;
      info.add_code("dng_masked_areas_unconfirmed");
    }
  }
  if (find_entry(ifds, raw_ifd, 50715)) {
    info.has_black_delta_h = true;
    info.add_code("dng_black_delta_unconfirmed");
  }
  if (find_entry(ifds, raw_ifd, 50716)) {
    info.has_black_delta_v = true;
    info.add_code("dng_black_delta_unconfirmed");
  }
  if (const auto* ds = find_entry(ifds, raw_ifd, 50718)) {
    double a = 1, b = 1;
    if (ds->count >= 2 && read_real(v, *ds, 0, a) &&
        read_real(v, *ds, 1, b)) {
      info.has_default_scale = true;
      info.default_scale_unit =
          std::fabs(a - 1.0) < 1e-9 && std::fabs(b - 1.0) < 1e-9;
      if (!info.default_scale_unit)
        info.add_code("dng_pixel_aspect_unconfirmed");
    }
  }

  // Effective crop parity affects black pattern alignment in RawSpeed.
  if (info.has_black_level && info.black_repeat_w > 1 &&
      info.black_repeat_h > 1 &&
      ((info.eff_crop_x % 2) != 0 || (info.eff_crop_y % 2) != 0)) {
    info.add_code("rawspeed_black_pattern_unaligned");
  }

  if (info.eff_width == 0 || info.eff_height == 0)
    info.add_code("dng_crop_invalid");

  return info;
}

}  // namespace rawprobe
