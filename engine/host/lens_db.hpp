#pragma once
// Native C++20 lens calibration database parser, matcher, and geometric/vignetting
// modifier, eliminating external static Lensfun / GLib / PCRE2 / libffi / intl
// dependencies.
//
// Matching, spline/IDW interpolation, coordinate normalization, distortion
// (poly3, poly5, ptlens, acm), TCA (linear, poly3, acm), and PA vignetting
// algorithms and XML database schema handling are ported from Lensfun
// (LGPL-3.0-or-later, Copyright (C) 2007 Andrew Zabolotny and contributors,
// pinned revision 43f9e001ab66c4fcdd4f400463f13b72f94b2288) into this
// GPL-3.0-or-later project. Calibration data remains CC BY-SA 3.0.

#include <array>
#include <filesystem>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace spkhost::lensdb {

struct MlString {
    std::string def;
    std::vector<std::pair<std::string, std::string>> langs;

    void set(std::string_view val, std::string_view lang = {});
    const std::string& get() const;
    const std::string& primary() const;
    bool empty() const { return def.empty() && langs.empty(); }
};

enum class LensType {
    Unknown = 0,
    Rectilinear,
    Fisheye,
    Panoramic,
    Equirectangular,
    FisheyeOrthographic,
    FisheyeStereographic,
    FisheyeEquisolid,
    FisheyeThoby,
};

enum class DistortionModel {
    None = 0,
    Poly3,
    Poly5,
    PtLens,
    Acm,
};

enum class TcaModel {
    None = 0,
    Linear,
    Poly3,
    Acm,
};

enum class VignettingModel {
    None = 0,
    Pa,
    Acm,
};

struct CalibAttributes {
    float crop_factor = 1.0f;
    float aspect_ratio = 1.5f;
};

struct CalibDistortion {
    DistortionModel model = DistortionModel::None;
    float focal = 0.0f;
    float real_focal = 0.0f;
    bool real_focal_measured = false;
    std::array<float, 5> terms{};
    CalibAttributes attr{};
};

struct CalibTca {
    TcaModel model = TcaModel::None;
    float focal = 0.0f;
    std::array<float, 12> terms{1.0f, 1.0f};
    CalibAttributes attr{};
};

struct CalibVignetting {
    VignettingModel model = VignettingModel::None;
    float focal = 0.0f;
    float aperture = 0.0f;
    float distance = 0.0f;
    std::array<float, 3> terms{};
    CalibAttributes attr{};
};

struct Mount {
    MlString name;
    std::vector<std::string> compats;
};

struct Camera {
    MlString maker;
    MlString model;
    MlString variant;
    std::string mount;
    float crop_factor = 0.0f;
};

struct Lens {
    MlString maker;
    MlString model;
    std::vector<std::string> mounts;
    float min_focal = 0.0f;
    float max_focal = 0.0f;
    float min_aperture = 0.0f;
    float max_aperture = 0.0f;
    float center_x = 0.0f;
    float center_y = 0.0f;
    float crop_factor = 1.0f;
    float aspect_ratio = 1.5f;
    LensType type = LensType::Rectilinear;
    bool has_calibrations = false;
    std::vector<CalibDistortion> calib_distortion;
    std::vector<CalibTca> calib_tca;
    std::vector<CalibVignetting> calib_vignetting;
    std::vector<float> extra_calib_focals; // from <crop> / <field_of_view> for GuessParameters

    bool interpolate_distortion(float crop, float focal, CalibDistortion& out) const;
    bool interpolate_tca(float crop, float focal, CalibTca& out) const;
    bool interpolate_vignetting(float crop, float focal, float aperture, float distance,
                                CalibVignetting& out) const;
    void guess_parameters();
};

struct LensMatch {
    const Lens* lens = nullptr;
    int score = 0;
};

class Database {
public:
    bool load_directory(const std::filesystem::path& dir, std::string* error = nullptr);
    bool load_xml(std::string_view xml, std::string* error = nullptr);

    std::vector<const Camera*> find_cameras(const char* maker, const char* model) const;
    std::vector<LensMatch> find_lenses(const Camera* camera, const char* maker, const char* model) const;
    const Mount* find_mount(std::string_view name) const;

    const std::vector<Mount>& mounts() const { return mounts_; }
    const std::vector<Camera>& cameras() const { return cameras_; }
    const std::vector<Lens>& lenses() const { return lenses_; }

private:
    std::vector<Mount> mounts_;
    std::vector<Camera> cameras_;
    std::vector<Lens> lenses_;
};

class Modifier {
public:
    Modifier(const Lens& lens, float focal, float crop, int width, int height);

    bool enable_distortion();
    bool enable_tca();
    bool enable_vignetting(float aperture, float distance);

    bool has_distortion() const { return has_distortion_; }
    bool has_tca() const { return has_tca_; }
    bool has_vignetting() const { return has_vignetting_; }

    float auto_scale() const;
    void enable_scaling(float scale);

    // Compute per-pixel RGB gain multipliers across row `y` at x = 0..width-1.
    // `gains_rgb` must have size `width * 3`.
    bool apply_vignetting_row(float y, int width, float* gains_rgb) const;

    // Compute distorted sensor coordinates (R.x, R.y, G.x, G.y, B.x, B.y) across row `y`
    // at x = 0..width-1. `coords6` must have size `width * 6`.
    bool apply_subpixel_geometry_row(float y, int width, float* coords6) const;

    // Expose internals cleanly for direct analytical verification and GPU upload.
    double norm_scale() const { return norm_scale_; }
    double real_focal() const { return real_focal_; }
    double center_x() const { return center_x_; }
    double center_y() const { return center_y_; }
    uint32_t distortion_model() const { return has_distortion_ ? static_cast<uint32_t>(dist_.model) : 0u; }
    const std::array<float, 5>& distortion_terms() const { return dist_.terms; }
    uint32_t tca_model() const { return has_tca_ ? static_cast<uint32_t>(tca_.model) : 0u; }
    const std::array<float, 12>& tca_terms() const { return tca_.terms; }
    uint32_t vignetting_model() const { return has_vignetting_ ? 1u : 0u; }
    const std::array<float, 3>& vignetting_terms() const { return vig_.terms; }
    float scale_factor() const { return has_scale_ ? scale_factor_ : 1.0f; }

private:
    double width_ = 1.0;
    double height_ = 1.0;
    float crop_ = 1.0f;
    float focal_ = 0.0f;
    double real_focal_ = 0.0;
    double norm_scale_ = 1.0;
    double norm_unscale_ = 1.0;
    double center_x_ = 0.0;
    double center_y_ = 0.0;
    const Lens* lens_ = nullptr;

    bool has_distortion_ = false;
    CalibDistortion dist_{};

    bool has_tca_ = false;
    CalibTca tca_{};

    bool has_vignetting_ = false;
    CalibVignetting vig_{};

    bool has_scale_ = false;
    float scale_factor_ = 1.0f;

    void apply_distortion_only(float* xy) const;
};

int lf_strcmp(std::string_view s1, std::string_view s2);

} // namespace spkhost::lensdb
