// Solve for the developed film's CMY coefficients. Keep the base inside
// both integrals: a per-channel division cannot remove it wavelength by wavelength.
#pragma once
#include <algorithm>
#include "print.hpp"

namespace negative {
struct Reading {
    Triple value{};
    Mat3 jacobian = Mat3::diag(0, 0, 0);
};

inline Reading measure(const SpectralConstants& sensor, const Triple& dye) {
    Reading out;
    for (size_t w = 0; w < kNumWavelengths; ++w) {
        const auto* d = &sensor.channel_density[3*w];
        double density = sensor.base_density[w];
        for (int j = 0; j < 3; ++j) density += dye[j] * d[j];
        const double transmission = std::pow(10., -density);
        for (int c = 0; c < 3; ++c) {
            const double v = transmission * sensor.illum_x_sens[3*w + c];
            out.value[c] += v;
            for (int j = 0; j < 3; ++j) out.jacobian.m[c][j] += v * d[j];
        }
    }
    // Derivative of -log10(reading) is a transmission-weighted mean.
    for (int c = 0; c < 3; ++c) {
        require(out.value[c] > 0 && std::isfinite(out.value[c]), "empty sensor response");
        for (double& x : out.jacobian.m[c]) x /= out.value[c];
    }
    return out;
}

inline Triple invert(const SpectralConstants& sensor, const Profile& film,
                     const Triple& raw, const Triple& base) {
    const auto clear = measure(sensor, {}).value;
    Triple target{}, dye{};
    for (int c = 0; c < 3; ++c) {
        require(raw[c] > 0 && base[c] > 0 && std::isfinite(raw[c]) && std::isfinite(base[c]),
                "invalid capture or base");
        target[c] = clear[c] * (raw[c] / base[c]);
    }
    // Bounded Newton iteration in log space. A small excursion beyond a dye
    // endpoint is possible with quantised readings. Reject a poor fit.
    for (int iter = 0; iter < 24; ++iter) {
        const auto prediction = measure(sensor, dye);
        Triple residual{}, step{};
        double error = 0;
        for (int c = 0; c < 3; ++c) {
            residual[c] = std::log10(prediction.value[c] / target[c]);
            require(std::isfinite(residual[c]), "invalid response ratio");
            error = std::max(error, std::abs(residual[c]));
        }
        // Mat3::inverse assumes non-singular input. Sensor tables are external.
        const auto& m = prediction.jacobian.m;
        const double det = m[0][0] * (m[1][1]*m[2][2] - m[1][2]*m[2][1])
                         - m[0][1] * (m[1][0]*m[2][2] - m[1][2]*m[2][0])
                         + m[0][2] * (m[1][0]*m[2][1] - m[1][1]*m[2][0]);
        require(std::abs(det) > 1e-12, "degenerate sensor response");
        const auto inverse = prediction.jacobian.inverse();
        for (const auto& row : inverse.m)
            for (double v : row)
                require(std::isfinite(v) && std::abs(v) < 1e5, "degenerate sensor response");
        if (error < 1e-10 || (iter == 23 && error < 1e-6)) return dye;
        inverse.apply(residual.data(), step.data());
        for (int j = 0; j < 3; ++j)
            dye[j] = std::clamp(dye[j] + step[j], 0., film.density_max[j]);
    }
    throw std::runtime_error("capture outside fitted dye range or no convergence");
}
} // namespace negative
