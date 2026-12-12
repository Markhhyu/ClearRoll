// Generated from schema/params.schema.json by scripts/gen-schema.mjs.
#pragma once

#include <array>
#include <string_view>

namespace spk::param_schema {

inline constexpr auto filmStockDefault = "kodak_portra_400";
inline constexpr auto filmStockLayer = "shoot";
inline constexpr auto filmStockWire = "film_stock";
inline constexpr auto filmStockPath = "film.info.stock";
inline constexpr auto printStockDefault = "kodak_portra_endura";
inline constexpr auto printStockLayer = "print";
inline constexpr auto printStockWire = "print_stock";
inline constexpr auto printStockPath = "print.info.stock";
inline constexpr auto lensBlurUmDefault = double{0};
inline constexpr auto lensBlurUmLayer = "shoot";
inline constexpr auto lensBlurUmWire = "lens_blur_um";
inline constexpr auto lensBlurUmPath = "camera.lens_blur_um";
inline constexpr std::array<double, 2> lensBlurUmRange{0, 200};
inline constexpr auto densityCurveGammaDefault = double{1};
inline constexpr auto densityCurveGammaLayer = "shoot";
inline constexpr auto densityCurveGammaWire = "density_curve_gamma";
inline constexpr auto densityCurveGammaPath = "film_render.density_curve_gamma";
inline constexpr std::array<double, 2> densityCurveGammaRange{0.2, 4};
inline constexpr auto scannerLensBlurDefault = double{0};
inline constexpr auto scannerLensBlurLayer = "print";
inline constexpr auto scannerLensBlurWire = "scanner_lens_blur";
inline constexpr auto scannerLensBlurPath = "scanner.lens_blur";
inline constexpr std::array<double, 2> scannerLensBlurRange{0, 20};
inline constexpr auto cameraSsfProfileDefault = "off";
inline constexpr auto cameraSsfProfileLayer = "shoot";
inline constexpr auto cameraSsfProfileWire = "camera_ssf_profile";
inline constexpr auto cameraSsfProfilePath = "camera.ssf_profile";
inline constexpr auto scannerModelDefault = "off";
inline constexpr auto scannerModelLayer = "print";
inline constexpr auto scannerModelWire = "scanner_model";
inline constexpr auto scannerModelPath = "scanner.model";
inline constexpr auto scannerAmountDefault = double{1};
inline constexpr auto scannerAmountLayer = "print";
inline constexpr auto scannerAmountWire = "scanner_amount";
inline constexpr auto scannerAmountPath = "scanner.amount";
inline constexpr std::array<double, 2> scannerAmountRange{0, 1};

inline constexpr std::array<std::string_view, 12> cameraSsf{"off", "auto", "sony_a7m4", "sony_a7r2", "canon_5d_mk2", "canon_r5", "nikon_d810", "nikon_z7", "fujifilm_xt4", "leica_m11", "panasonic_s1h", "arri_alexa"};
inline constexpr std::array<std::string_view, 3> scannerModel{"off", "noritsu_hs1800", "frontier_sp3000"};
inline constexpr std::array<std::string_view, 9> outputFormat{"jpeg", "png", "png16", "tiff8", "tiff16", "webp", "avif", "jxl", "exr"};
struct MaskKind { std::string_view name; int code; };
inline constexpr std::array localMaskKind{MaskKind{"linear", 0}, MaskKind{"radial", 1}, MaskKind{"subject", 2}, MaskKind{"brush", 3}};
struct TargetSpace { std::string_view wire, engine; };
inline constexpr std::array targetColorSpace{TargetSpace{"sRGB", "sRGB"}, TargetSpace{"display-p3", "Display P3"}, TargetSpace{"prophoto", "ProPhoto RGB"}, TargetSpace{"adobe-rgb", "Adobe RGB (1998)"}, TargetSpace{"rec2020", "ITU-R BT.2020"}};
inline constexpr std::array targetColorAliases{
    TargetSpace{"srgb", "sRGB"},
    TargetSpace{"display-p3", "Display P3"},
    TargetSpace{"display p3", "Display P3"},
    TargetSpace{"p3", "Display P3"},
    TargetSpace{"prophoto", "ProPhoto RGB"},
    TargetSpace{"prophoto rgb", "ProPhoto RGB"},
    TargetSpace{"romm", "ProPhoto RGB"},
    TargetSpace{"adobe-rgb", "Adobe RGB (1998)"},
    TargetSpace{"adobe rgb (1998)", "Adobe RGB (1998)"},
    TargetSpace{"rec2020", "ITU-R BT.2020"},
    TargetSpace{"bt2020", "ITU-R BT.2020"},
    TargetSpace{"itu-r bt.2020", "ITU-R BT.2020"},
};

namespace layer2 {
struct Scalar { const char* key; double fallback, minimum, maximum; };
inline constexpr bool enabled = true;
inline constexpr Scalar temperature{"temperature", 0, -100, 100};
inline constexpr Scalar tint{"tint", 0, -100, 100};
inline constexpr Scalar exposure{"exposure", 0, -20, 20};
inline constexpr Scalar contrast{"contrast", 0, -100, 100};
inline constexpr Scalar brightness{"brightness", 0, -100, 100};
inline constexpr Scalar saturation{"saturation", 0, -100, 100};
inline constexpr Scalar highlights{"highlights", 0, -100, 100};
inline constexpr Scalar shadows{"shadows", 0, -100, 100};
inline constexpr Scalar blackPoint{"blackPoint", 0, -100, 100};
inline constexpr Scalar whitePoint{"whitePoint", 0, -100, 100};
}  // namespace layer2

}  // namespace spk::param_schema
