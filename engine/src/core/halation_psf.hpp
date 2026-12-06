// halation_psf.hpp -- the back-reflection halo of a film with no anti-halation
// layer, as a fixed Gaussian mixture per sensitive layer, in units of the
// base thickness.
//
// **The physics** (`engine/tests/halation_psf_fit.py` integrates it and fits
// these numbers; rerun it rather than editing them by hand):
//
//   * light the emulsion scatters into the base leaves it Lambertian, and
//     reaches the base's rear face at polar angle theta;
//   * the face reflects Fresnel from n = 1.48 (cellulose triacetate) into air
//     -- 4 % at normal incidence, rising to **1 past the critical angle**
//     theta_c = asin(1/n) = 42.5 deg, total internal reflection;
//   * inside theta_c most of the light leaves the base, and the camera's
//     **pressure plate** sends 10 % of it back (CineStill's own account of its
//     halation names base and plate): that fills the gap inside the ring, so a
//     point light shows a disc with a brighter rim rather than a donut;
//   * the light re-enters the emulsion at r = 2 d tan(theta): one bounce
//     exposes R(theta) cos^4(theta) / (4 pi d^2), a jump at
//     r_c = 2 d tan(theta_c) = 1.83 d and a cos^4 tail;
//   * **per layer, the slant path back** (after GPT Astra's study of the
//     sample scans, 2026-10-23): green returns through the red layer and its
//     coloured masking coupler, blue through red, green and the yellow filter,
//     each at theta, so they lose exp(-tau (1/cos theta - 1)) against normal
//     incidence -- tau 0 / 1.2 / 3.0. The far, oblique part of the halo is
//     red's alone, which is why every CineStill scan's red reaches 1.5-2.7x
//     as far as its green, at any brightness;
//   * plus the unscattered 15 % (the lens's cone at f/2.8, refracted);
//   * the emulsion it returns to re-scatters 35 % back down, Lambertian again,
//     so the halo is the Neumann series h + rho h*h + ... (an FFT);
//   * softened by the emulsion's own thickness (sigma 0.08 d), unit mass.
//
// Red: half the halo's energy within 3.1 d and 90 % within 8.2 d -- about a
// millimetre on a 120 um base, which is why a Gaussian with a 50 um sigma never
// looked like CineStill. Green's 90 % is within 3.8 d, blue's 2.7 d. An edge
// shows a flat band out to r_c that the film's shoulder turns into the orange
// stripe beside a tube light.
//
// **The fit** is four Gaussians per layer with signed weights, constrained to
// stay non-negative everywhere, to sum to 1, and to sum(|w|) <= 2 with sigmas at
// least 1.35x apart -- because the GPU blur's IIR branch is an approximation,
// and a mixture that cancels large weights (an unconstrained fit wanted
// +56/-113/+58) would amplify its error a hundredfold. Each layer's edge
// response is within 0.0051 of its integral's out to 4 d.
#pragma once

namespace spk {

constexpr int kBackReflectionComponents = 4;
// [component][red, green, blue]
constexpr double kBackReflectionSigmaOverBase[kBackReflectionComponents][3] = {
    {0.184586, 0.178469, 0.170237},
    {1.121207, 1.000078, 0.546805},
    {1.651048, 1.581389, 0.808738},
    {4.677567, 9.448921, 1.340598},
};
constexpr double kBackReflectionWeight[kBackReflectionComponents][3] = {
    {+0.041510, +0.106789, +0.202791},
    {-0.500000, -0.500000, +0.156578},
    {+1.034500, +1.384389, -0.500000},
    {+0.423990, +0.008822, +1.140631},
};

// The halo's total, per layer, as a fraction of the layer's own exposure.
// Red is bottom-most and takes the returning light first; green and blue keep
// what their slant path leaves (the kernels above are unit mass, so this is
// where that loss lives). Matched to the scans' red/green reach and the halo's
// red-orange.
constexpr double kBackReflectionStrength[3] = {0.30, 0.03, 0.003};

// Phase 2: full-stock physical back-reflection PSF tables fitted by
// `engine/tests/halation_psf_fit.py` across base material and anti-halation layer:
//   base_idx: 0 = CTA (cellulose triacetate, n = 1.48, theta_c = 42.5 deg)
//             1 = PET (Estar polyester,      n = 1.65, theta_c = 37.3 deg)
//   ah_idx:   0 = no (tau_ah = 0.0, rho = 0.35; [0][0] keeps exact 800T table)
//             1 = weak (tau_ah = 1.6, rho = 0.08)
//             2 = strong (tau_ah = 4.0, rho = 0.01)
constexpr double kHalationPsfSigma[2][3][kBackReflectionComponents][3] = {
    { // CTA (n = 1.48)
        { // no (exact historical CTA no-layer fit)
            {0.184586, 0.178469, 0.170237},
            {1.121207, 1.000078, 0.546805},
            {1.651048, 1.581389, 0.808738},
            {4.677567, 9.448921, 1.340598},
        },
        { // weak (tau_ah = 1.6, rho = 0.08)
            {0.177513, 0.175013, 0.183540},
            {0.971089, 0.970926, 0.247779},
            {1.499207, 1.336654, 1.254592},
            {10.251381, 12.000000, 5.599411},
        },
        { // strong (tau_ah = 4.0, rho = 0.01)
            {0.183797, 0.172248, 0.190158},
            {0.248127, 0.592641, 0.266726},
            {1.355825, 1.252374, 0.464770},
            {3.176156, 3.078245, 1.209944},
        },
    },
    { // PET (Estar, n = 1.65)
        { // no (tau_ah = 0.0, rho = 0.35)
            {0.165076, 0.160787, 0.156970},
            {0.966483, 0.848052, 0.791783},
            {1.391559, 1.387611, 1.202477},
            {4.009801, 4.025856, 2.647548},
        },
        { // weak (tau_ah = 1.6, rho = 0.08)
            {0.159460, 0.157086, 0.155014},
            {0.817781, 0.787341, 0.787070},
            {1.347565, 1.213579, 1.074171},
            {9.737994, 10.731485, 10.233203},
        },
        { // strong (tau_ah = 4.0, rho = 0.01)
            {0.155511, 0.154676, 0.163331},
            {0.782447, 0.772740, 0.220497},
            {1.113843, 1.043198, 1.020474},
            {9.743168, 12.000000, 5.158725},
        },
    },
};

constexpr double kHalationPsfWeight[2][3][kBackReflectionComponents][3] = {
    { // CTA (n = 1.48)
        { // no (exact historical CTA no-layer fit)
            {+0.041510, +0.106789, +0.202791},
            {-0.500000, -0.500000, +0.156578},
            {+1.034500, +1.384389, -0.500000},
            {+0.423990, +0.008822, +1.140631},
        },
        { // weak (tau_ah = 1.6, rho = 0.08)
            {+0.135988, +0.209693, +0.431849},
            {-0.499901, -0.499885, -0.127960},
            {+1.364012, +1.290307, +0.696159},
            {-0.000098, -0.000115, -0.000047},
        },
        { // strong (tau_ah = 4.0, rho = 0.01)
            {+0.384072, +0.360421, +0.766950},
            {-0.118280, +0.036356, -0.500000},
            {+0.734325, +0.603308, +0.356838},
            {-0.000116, -0.000085, +0.376212},
        },
    },
    { // PET (Estar, n = 1.65)
        { // no (tau_ah = 0.0, rho = 0.35)
            {+0.038354, +0.093016, +0.179239},
            {-0.500000, -0.500000, -0.499863},
            {+0.954542, +1.342221, +1.320761},
            {+0.507104, +0.064763, -0.000137},
        },
        { // weak (tau_ah = 1.6, rho = 0.08)
            {+0.117892, +0.175242, +0.267561},
            {-0.499999, -0.499907, -0.499918},
            {+1.382084, +1.324758, +1.232439},
            {+0.000022, -0.000093, -0.000082},
        },
        { // strong (tau_ah = 4.0, rho = 0.01)
            {+0.237764, +0.300737, +0.525066},
            {-0.499923, -0.438887, -0.165348},
            {+1.262236, +1.138256, +0.640316},
            {-0.000077, -0.000105, -0.000034},
        },
    },
};

}  // namespace spk
