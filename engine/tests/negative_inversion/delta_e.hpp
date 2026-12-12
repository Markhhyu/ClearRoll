// Scalar counterpart of srgb_u16_to_lab and ciede2000 in
// ../parity_metal_vulkan.py. Keep the probe's fractional sRGB values.
#pragma once
#include <cmath>
#include <numbers>

#include "print.hpp"

namespace negative {
namespace perceptual {
inline Triple lab_d65(Triple rgb) {
    for (double& v : rgb)
        v = v <= .04045 ? v / 12.92 : std::pow((v + .055) / 1.055, 2.4);
    const auto [r, g, b] = rgb;
    auto f = [](double v) {
        constexpr double d = 6. / 29;
        return v > d*d*d ? std::cbrt(v) : v / (3*d*d) + 4. / 29;
    };
    const double x = f((.4124564*r + .3575761*g + .1804375*b) / .95047);
    const double y = f(.2126729*r + .7151522*g + .0721750*b);
    const double z = f((.0193339*r + .1191920*g + .9503041*b) / 1.08883);
    return {116*y - 16, 500*(x-y), 200*(y-z)};
}

inline double chroma_ratio(double c) {
    const double power = std::pow(c / 25., 7);
    return std::sqrt(power / (power + 1));
}

constexpr double rad = std::numbers::pi / 180;
inline double hue(double b, double a) {
    const double angle = std::atan2(b, a) / rad;
    return angle < 0 ? angle + 360 : angle;
}
} // namespace perceptual

inline double delta_e00(const Triple& first, const Triple& second) {
    using namespace perceptual;
    const auto [l1, a1, b1] = lab_d65(first);
    const auto [l2, a2, b2] = lab_d65(second);
    const double c = (std::hypot(a1, b1) + std::hypot(a2, b2)) / 2;
    const double scale = 1 + .5 * (1 - chroma_ratio(c));
    const double c1 = std::hypot(a1 * scale, b1), c2 = std::hypot(a2 * scale, b2);
    const double h1 = hue(b1, a1 * scale), h2 = hue(b2, a2 * scale);

    // Hue is undefined at zero chroma. Otherwise follow the shorter arc.
    double dh = h2 - h1, h = (h1 + h2) / 2;
    if (c1 * c2 == 0) {
        dh = 0;
        h = h1 + h2;
    } else if (std::abs(dh) > 180) {
        dh += dh > 0 ? -360 : 360;
        h += h < 180 ? 180 : -180;
    }

    const double t = 1 - .17*std::cos((h-30)*rad) + .24*std::cos(2*h*rad)
                       + .32*std::cos((3*h+6)*rad) - .20*std::cos((4*h-63)*rad);
    const double cm = (c1 + c2) / 2;
    const double light = (l1 + l2) / 2 - 50;
    const double dl = (l2-l1) / (1 + .015*light*light / std::sqrt(20 + light*light));
    const double dc = (c2-c1) / (1 + .045*cm);
    const double dHue = 2*std::sqrt(c1*c2)*std::sin(dh*rad/2) / (1 + .015*cm*t);
    const double blue = (h - 275) / 25;
    const double rotation = -2 * chroma_ratio(cm) * std::sin(60*rad*std::exp(-blue*blue));
    return std::sqrt(dl*dl + dc*dc + dHue*dHue + rotation*dc*dHue);
}

struct DeltaEGroup {
    size_t count = 0, worst = 0;
    double sum = 0, peak = 0;

    void add(double value, size_t patch) {
        require(std::isfinite(value), "non-finite CIEDE2000 difference");
        if (count == 0 || value > peak) {
            peak = value;
            worst = patch;
        }
        ++count;
        sum += value;
    }

    Json report() const {
        require(count > 0, "empty CIEDE2000 group");
        Json result = Json::object();
        result.set("count", Json(double(count)));
        result.set("mean", Json(sum / double(count)));
        result.set("max", Json(peak));
        result.set("worst_patch", Json(double(worst)));
        return result;
    }
};
} // namespace negative
