// nodes.metal -- the pointwise and per-node kernels.
//
// Every body below is transferred verbatim from
// `src/spektrafilm/backends/metal/kernels.py`, where it was held to float32
// storage epsilon against the numba reference. The only change is the
// signature: `mx.fast.metal_kernel` wrapped each body in one at run time from
// `input_names` / `output_names`, and here it is written out so the kernels
// compile with the app instead (RFC-014 §2.3 -- a broken kernel becomes a
// build failure rather than a first-render failure).
//
// `thread_position_in_grid` is declared `uint3` on purpose: it is what the
// bodies say, and keeping the name and the type means the body is a copy
// rather than a transcription.
#include "spk_common.h"

// ``log10(fmax(x * c, 0) + 1e-10)`` -- the guard every log node uses;
// ``c`` may be per channel.
kernel void spk_log10_guarded(device const float* x [[buffer(0)]],
                              device const float* k [[buffer(1)]],
                              device const uint* n [[buffer(2)]],
                              device float* out [[buffer(3)]],
                              uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    if (i >= n[0]) return;
    float v = max(x[i] * k[i % 3u], 0.0f) + 1e-10f;
    out[i] = log10(v);
}

kernel void spk_exp10(device const float* x [[buffer(0)]],
                      device const uint* n [[buffer(1)]],
                      device float* out [[buffer(2)]],
                      uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    if (i >= n[0]) return;
    float v = clamp(x[i], -30.0f, 30.0f);
    out[i] = exp(v * 2.302585092994046f);
}

// ``boost_highlights`` with the image-global max reduced on device; the host
// solves for the four constants and passes them in.
kernel void spk_boost(device const float* x [[buffer(0)]],
                      device const float* p [[buffer(1)]],
                      device const uint* n [[buffer(2)]],
                      device float* out [[buffer(3)]],
                      uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    if (i >= n[0]) return;
    float xv = x[i];
    float raw_x0 = p[0], inv_max_raw = p[1], a = p[2], boost_scale = p[3];
    if (xv <= raw_x0) { out[i] = xv; return; }
    float dx = (xv - raw_x0) * inv_max_raw;
    out[i] = xv + boost_scale * (exp(a * dx) - a * dx - 1.0f);
}

kernel void spk_highlight_headroom(device const float* rgb [[buffer(0)]],
                                   device const uint* mask [[buffer(1)]],
                                   constant uint& count [[buffer(2)]],
                                   constant float& gain [[buffer(3)]],
                                   device float* out [[buffer(4)]],
                                   uint i [[thread_position_in_grid]]) {
    if (i >= count) return;
    float scale = (mask[i/32] & (1u << (i%32))) ? gain : 1.0f;
    for (uint c=0; c<3; ++c) out[3*i+c] = rgb[3*i+c]*scale;
}

// Per-channel 1-D linear LUT with ``fast_interp`` semantics.
kernel void spk_curves(device const float* x [[buffer(0)]],
                       device const float* xa [[buffer(1)]],
                       device const float* inv [[buffer(2)]],
                       device const float* y [[buffer(3)]],
                       device const uint* meta [[buffer(4)]],
                       device float* out [[buffer(5)]],
                       uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    uint K = meta[0], n = meta[1];
    if (i >= n) return;
    for (uint c = 0u; c < 3u; ++c) out[3u * i + c] = interp_channel(xa, inv, y, K, c, x[3u * i + c]);
}

// ``x @ M`` for an (H, W, 3) image and a 3x3 matrix, in one pass.
kernel void spk_matmul3(device const float* x [[buffer(0)]],
                        device const float* m [[buffer(1)]],
                        device const uint* n [[buffer(2)]],
                        device float* out [[buffer(3)]],
                        uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    if (i >= n[0]) return;
    float a = x[3u * i], b = x[3u * i + 1u], c = x[3u * i + 2u];
    // row-vector convention: out = x @ M
    out[3u * i]      = a * m[0] + b * m[3] + c * m[6];
    out[3u * i + 1u] = a * m[1] + b * m[4] + c * m[7];
    out[3u * i + 2u] = a * m[2] + b * m[5] + c * m[8];
}

// Hanatos 2025 spectral upsampling, front half: RGB -> (tc, b).
kernel void spk_tc_b(device const float* rgb [[buffer(0)]],
                     device const float* m [[buffer(1)]],
                     device const uint* n [[buffer(2)]],
                     device float* tc [[buffer(3)]],
                     device float* bout [[buffer(4)]],
                     uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    if (i >= n[0]) return;
    float r = rgb[3u * i], g = rgb[3u * i + 1u], bl = rgb[3u * i + 2u];
    float X = m[0] * r + m[1] * g + m[2] * bl;
    float Y = m[3] * r + m[4] * g + m[5] * bl;
    float Z = m[6] * r + m[7] * g + m[8] * bl;
    float b = X + Y + Z;
    float denom = b > 1e-10f ? b : 1e-10f;
    float x = X / denom, y = Y / denom;
    float omx = 1.0f - x;
    float ty = y / (omx > 1e-10f ? omx : 1e-10f);
    float tx = omx * omx;
    tc[2u * i] = clamp(tx, 0.0f, 1.0f);
    tc[2u * i + 1u] = clamp(ty, 0.0f, 1.0f);
    bout[i] = isnan(b) ? 0.0f : b;
}

// Back half: bicubic sample of the tc_lut, scaled back by b.
kernel void spk_lut2d_cubic(device const float* tc [[buffer(0)]],
                            device const float* b [[buffer(1)]],
                            device const float* lut [[buffer(2)]],
                            device const uint* meta [[buffer(3)]],
                            device float* out [[buffer(4)]],
                            uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    uint L = meta[0], n = meta[1];
    if (i >= n) return;
    float scale = (float)(L - 1u);
    float x = tc[2u * i] * scale, y = tc[2u * i + 1u] * scale;
    int xb, yb; float xf, yf;
    base_frac(x, (int)L, xb, xf);
    base_frac(y, (int)L, yb, yf);
    float wx[4] = { mitchell(xf + 1.0f), mitchell(xf), mitchell(xf - 1.0f), mitchell(xf - 2.0f) };
    float wy[4] = { mitchell(yf + 1.0f), mitchell(yf), mitchell(yf - 1.0f), mitchell(yf - 2.0f) };
    float3 acc = float3(0.0f); float wsum = 0.0f;
    for (int a = 0; a < 4; ++a) {
        int xi = safe_index(xb - 1 + a, (int)L);
        for (int bb = 0; bb < 4; ++bb) {
            int yj = safe_index(yb - 1 + bb, (int)L);
            float wgt = wx[a] * wy[bb];
            wsum += wgt;
            uint o = 3u * ((uint)xi * L + (uint)yj);
            acc += wgt * float3(lut[o], lut[o + 1u], lut[o + 2u]);
        }
    }
    if (wsum != 0.0f) acc /= wsum;
    float bv = b[i];
    out[3u * i] = acc.x * bv; out[3u * i + 1u] = acc.y * bv; out[3u * i + 2u] = acc.z * bv;
}

// The DIR-coupler correction field, before its spatial diffusion.
kernel void spk_couplers_correction(device const float* cmy [[buffer(0)]],
                                    device const float* m [[buffer(1)]],
                                    device const float* dmax [[buffer(2)]],
                                    device const uint* pos [[buffer(3)]],
                                    device const float* shift [[buffer(4)]],
                                    device const uint* n [[buffer(5)]],
                                    device float* out [[buffer(6)]],
                                    uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    if (i >= n[0]) return;
    float c0 = cmy[3u * i], c1 = cmy[3u * i + 1u], c2 = cmy[3u * i + 2u];
    if (pos[0] != 0u) { c0 = dmax[0] - c0; c1 = dmax[1] - c1; c2 = dmax[2] - c2; }
    float sh = shift[0];
    c0 += sh * c0 * c0; c1 += sh * c1 * c1; c2 += sh * c2 * c2;
    out[3u * i]      = c0 * m[0] + c1 * m[3] + c2 * m[6];
    out[3u * i + 1u] = c0 * m[1] + c1 * m[4] + c2 * m[7];
    out[3u * i + 2u] = c0 * m[2] + c1 * m[5] + c2 * m[8];
}

kernel void spk_couplers_langmuir(device const float* cmy [[buffer(0)]],
                                  device const float* m [[buffer(1)]],
                                  device const float* dmax [[buffer(2)]],
                                  device const uint* pos [[buffer(3)]],
                                  device const float* donor [[buffer(4)]],
                                  device const uint* n [[buffer(5)]],
                                  device float* out [[buffer(6)]],
                                  uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    if (i >= n[0]) return;
    float c[3] = {cmy[3u * i], cmy[3u * i + 1u], cmy[3u * i + 2u]};
    for (int ch = 0; ch < 3; ++ch) {
        if (pos[0] != 0u) c[ch] = dmax[ch] - c[ch];
        float k = donor[ch];
        if (k > 0.0f) c[ch] = c[ch] * (k + donor[3 + ch]) / max(k + c[ch], 1e-6f);
    }
    out[3u * i]      = c[0] * m[0] + c[1] * m[3] + c[2] * m[6];
    out[3u * i + 1u] = c[0] * m[1] + c[1] * m[4] + c[2] * m[7];
    out[3u * i + 2u] = c[0] * m[2] + c[1] * m[5] + c[2] * m[8];
}

kernel void spk_couplers_receiver_sub(device const float* raw [[buffer(0)]],
                                      device const float* corr [[buffer(1)]],
                                      device const float* rec [[buffer(2)]],
                                      device const uint* n [[buffer(3)]],
                                      device float* out [[buffer(4)]],
                                      uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    if (i >= n[0]) return;
    uint ch = i % 3u;
    float c = corr[i];
    float kr = rec[ch];
    if (kr > 0.0f) c = c * (kr + rec[3u + ch]) / max(kr + c, 1e-6f);
    out[i] = raw[i] - c;
}

// The fused spectral integral. 3-in / 3-out, so the wavelength axis never
// needs to exist in memory -- it lives in registers.
kernel void spk_spectral_epilogue(device const float* cmy [[buffer(0)]],
                                  device const float* chd [[buffer(1)]],
                                  device const float* base [[buffer(2)]],
                                  device const float* ixs [[buffer(3)]],
                                  device const float* ep [[buffer(4)]],
                                  device const uint* meta [[buffer(5)]],
                                  device float* out [[buffer(6)]],
                                  uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    uint n = meta[0], nl = meta[1], mode = meta[2];
    if (i >= n) return;
    float c0 = cmy[3u * i], c1 = cmy[3u * i + 1u], c2 = cmy[3u * i + 2u];
    float a0 = 0.0f, a1 = 0.0f, a2 = 0.0f;
    for (uint l = 0u; l < nl; ++l) {
        float d = c0 * chd[3u * l] + c1 * chd[3u * l + 1u] + c2 * chd[3u * l + 2u] + base[l];
        float t = exp2(-d * 3.321928094887362f);
        a0 += t * ixs[3u * l]; a1 += t * ixs[3u * l + 1u]; a2 += t * ixs[3u * l + 2u];
    }
    // epilogue: v = a * gain + offset; mode 0 -> log10(max(v,0)+1e-10); mode 1 -> max(v,0)+1e-10
    float v0 = max(a0 * ep[0] + ep[3], 0.0f) + 1e-10f;
    float v1 = max(a1 * ep[1] + ep[4], 0.0f) + 1e-10f;
    float v2 = max(a2 * ep[2] + ep[5], 0.0f) + 1e-10f;
    if (mode == 0u) { v0 = log10(v0); v1 = log10(v1); v2 = log10(v2); }
    out[3u * i] = v0; out[3u * i + 1u] = v1; out[3u * i + 2u] = v2;
}

kernel void spk_print_exposure(device const float* x [[buffer(0)]],
                               device const float* k [[buffer(1)]],
                               device const uint* n [[buffer(2)]],
                               device float* out [[buffer(3)]],
                               uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    if (i >= n[0]) return;
    float raw = exp2(x[i] * 3.321928094887362f) * k[i % 3u];
    out[i] = log10(max(raw, 0.0f) + 1e-10f);
}

// Signed power, `colour.algebra.spow`: |v|**p with v's sign kept, so a
// negative code value does not become NaN. The transfer functions below use it
// wherever the reference does and nowhere else -- ProPhoto's and Adobe's
// curves are bare `**` in colour, and matching that includes matching where
// they produce NaN.
inline float spow(float v, float p) {
    float s = v < 0.0f ? -1.0f : (v > 0.0f ? 1.0f : 0.0f);
    return s * pow(fabs(v), p);
}

// The transfer functions, as one kernel over a mode. Mode order matches
// `core/colour.cpp`'s `Cctf` enum: 0 sRGB (and Display P3), 1 ProPhoto RGB,
// 2 Adobe RGB (1998), 3 BT.709/BT.2020, 4 identity (the ACES spaces).
//
// The breakpoints are the reference's exact ones, not the spec's printed
// roundings: the sRGB decode turns at the *encoded* value of 0.0031308
// (0.040449936), and the BT inverse at the encoded value of beta rather than
// 4.5*beta. At exactly 0.04045 the two choices take different branches.
inline float cctf_decode_mode(float v, uint mode) {
    switch (mode) {
        case 0u: return (0.040449936f >= v) ? v / 12.92f : spow((v + 0.055f) / 1.055f, 2.4f);
        case 1u: return (v < 16.0f * (1.0f / 512.0f)) ? v / 16.0f : pow(v, 1.8f);
        case 2u: return pow(v, 563.0f / 256.0f);
        case 3u: {
            const float alpha = 1.099f, beta = 0.018f;
            const float bp = alpha * pow(beta, 0.45f) - (alpha - 1.0f);
            return (bp > v) ? v / 4.5f : spow((v + (alpha - 1.0f)) / alpha, 1.0f / 0.45f);
        }
        default: return v;
    }
}

inline float cctf_encode_mode(float v, uint mode) {
    switch (mode) {
        // Transferred verbatim from `spk_srgb_oetf` in
        // backends/metal/kernels.py -- the one expression on the hot path, so
        // it lives inside the switch rather than in a second kernel that could
        // drift from this one.
        case 0u: return (v <= 0.0031308f) ? 12.92f * v : 1.055f * spow(v, 1.0f / 2.4f) - 0.055f;
        case 1u: return (v < 1.0f / 512.0f) ? v * 16.0f : pow(v, 1.0f / 1.8f);
        case 2u: return pow(v, 256.0f / 563.0f);
        case 3u: {
            const float alpha = 1.099f, beta = 0.018f;
            return (beta > v) ? v * 4.5f : alpha * spow(v, 0.45f) - (alpha - 1.0f);
        }
        default: return v;
    }
}

// The input transfer function, applied once at the door (`decode_input`).
//
// It is at the door and not inside `upsample` for a measured reason: a linear
// auto-exposure gain multiplied into gamma-encoded data is not the same as
// gain-then-decode -- for ProPhoto's 1.8 the effective gain is g**1.8, which
// silently mis-exposed every encoded input.
kernel void spk_cctf_decode(device const float* x [[buffer(0)]],
                            device const uint* meta [[buffer(1)]],
                            device float* out [[buffer(2)]],
                            uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    if (i >= meta[0]) return;
    out[i] = cctf_decode_mode(x[i], meta[1]);
}

// The output transfer function. The matrix is `RGB_to_RGB(x, cs, cs)`'s
// near-identity, recovered on the identity at setup: it is *not* the identity,
// and replacing it with one changes output by 3.8e-4 (AGENTS.md trap 7).
kernel void spk_cctf_encode_matrix(device const float* x [[buffer(0)]],
                                   device const float* m [[buffer(1)]],
                                   device const uint* meta [[buffer(2)]],
                                   device float* out [[buffer(3)]],
                                   uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    if (i >= meta[0]) return;
    uint mode = meta[1];
    float a = x[3u * i], b = x[3u * i + 1u], c = x[3u * i + 2u];
    float v[3] = { a * m[0] + b * m[3] + c * m[6], a * m[1] + b * m[4] + c * m[7], a * m[2] + b * m[5] + c * m[8] };
    for (uint k = 0u; k < 3u; ++k) out[3u * i + k] = cctf_encode_mode(v[k], mode);
}

// preprocess.geometry -- a transliteration of utils/geometry.py, with the
// pixel coordinates carried as double-floats so an 8k frame's mapping is not
// off by half a pixel.
kernel void spk_geometry_resample_df(device const float* img [[buffer(0)]],
                                     device const float* g [[buffer(1)]],
                                     device const uint* meta [[buffer(2)]],
                                     device float* out [[buffer(3)]],
                                     uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    uint SH = meta[0], SW = meta[1], OH = meta[2], OW = meta[3], turns = meta[4], flips = meta[5];
    if (i >= OH * OW) return;
    uint oy = i / OW, ox = i % OW;
    // Output pixel -> the crop's unrotated frame, in *output pixels* (exact
    // integers plus 0.5) so the flips and quarter turns cost no rounding.
    float u = (float)ox + 0.5f, v = (float)oy + 0.5f;   // in [0, OW] x [0, OH]
    if (flips & 1u) u = (float)OW - u;
    if (flips & 2u) v = (float)OH - v;
    float t;
    // after a turn the crop's own frame is (CW, CH) = (OH, OW) for odd turns
    switch (turns) {
        case 1u: t = u; u = v; v = (float)OW - t; break;
        case 2u: u = (float)OW - u; v = (float)OH - v; break;
        case 3u: t = u; u = (float)OH - v; v = t; break;
        default: break;
    }
    // g (df pairs): 0 sx = crop_w*SW/CW, 1 sy = crop_h*SH/CH, 2 hx = crop_w*SW/2, 3 hy = crop_h*SH/2,
    //               4 cx*SW - 0.5, 5 cy*SH - 0.5, 6 cos, 7 sin
    df px = df_sub(df_mul_f(df{g[0], g[1]}, u), df{g[4], g[5]});
    df py = df_sub(df_mul_f(df{g[2], g[3]}, v), df{g[6], g[7]});
    df ca = df{g[12], g[13]}, sa = df{g[14], g[15]};
    df fx = df_add(df{g[8], g[9]},  df_sub(df_mul(px, ca), df_mul(py, sa)));
    df fy = df_add(df{g[10], g[11]}, df_add(df_mul(px, sa), df_mul(py, ca)));
    float w1 = (float)SW - 1.0f, h1 = (float)SH - 1.0f;
    // clamp to edge, then split into an integer base and an exact fraction
    float x0f, y0f, tx, ty;
    if (fx.hi <= 0.0f) { x0f = 0.0f; tx = 0.0f; }
    else if (fx.hi >= w1) { x0f = w1; tx = 0.0f; }
    else { x0f = floor(fx.hi); tx = (fx.hi - x0f) + fx.lo; if (tx < 0.0f) { tx = 0.0f; } if (tx > 1.0f) { tx = 1.0f; } }
    if (fy.hi <= 0.0f) { y0f = 0.0f; ty = 0.0f; }
    else if (fy.hi >= h1) { y0f = h1; ty = 0.0f; }
    else { y0f = floor(fy.hi); ty = (fy.hi - y0f) + fy.lo; if (ty < 0.0f) { ty = 0.0f; } if (ty > 1.0f) { ty = 1.0f; } }
    uint x0 = (uint)x0f, y0 = (uint)y0f;
    uint x1 = min(x0 + 1u, SW - 1u), y1 = min(y0 + 1u, SH - 1u);
    for (uint c = 0u; c < 3u; ++c) {
        float a = img[3u * (y0 * SW + x0) + c], b = img[3u * (y0 * SW + x1) + c];
        float d = img[3u * (y1 * SW + x0) + c], e = img[3u * (y1 * SW + x1) + c];
        float top = a * (1.0f - tx) + b * tx;
        float bot = d * (1.0f - tx) + e * tx;
        out[3u * i + c] = top * (1.0f - ty) + bot * ty;
    }
}

// `ColorReferenceService.black_white_xyz_correction`.
//
// A clipped linear stretch derived from the *Y* channel, applied to all three
// -- so it moves luminance and leaves chromaticity alone. `p` is (m, q) from
// the correction line the host solved from the medium's own black and white.
kernel void spk_bw_correct(device const float* xyz [[buffer(0)]],
                           device const float* p [[buffer(1)]],
                           device const uint* n [[buffer(2)]],
                           device float* out [[buffer(3)]],
                           uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    if (i >= n[0]) return;
    float y = xyz[3u * i + 1u];
    float corrected = clamp(p[0] * y + p[1], 0.0f, 1.0f);
    float scale = corrected / (y + 1e-10f);
    for (uint c = 0u; c < 3u; ++c) out[3u * i + c] = xyz[3u * i + c] * scale;
}

// Extended Dynamic Range master. `p` is the output-space luminance row,
// uniform log2-Y LUT domain, exact-identity toe/shoulder joins, and LUT count.
// The profile's LUT maps the normal print's linear Y to the calibrated EDR Y.
// RGB channels scale together, retaining chromaticity until the gamut stage.
kernel void spk_edr(device const float* rgb [[buffer(0)]],
                    device const float* p [[buffer(1)]],
                    device const float* lut [[buffer(2)]],
                    device const uint* n [[buffer(3)]],
                    device float* out [[buffer(4)]],
                    uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    if (i >= n[0]) return;
    float r = rgb[3u * i], g = rgb[3u * i + 1u], b = rgb[3u * i + 2u];
    float y = max(p[0] * r + p[1] * g + p[2] * b, 0.0f);
    float toe = p[5], shoulder = p[6];
    float mapped = y;
    if (y > 0.0f && (y < toe || y > shoulder)) {
        uint count = max(uint(p[7]), 2u);
        float u = clamp((log2(y) - p[3]) * p[4], 0.0f, 1.0f) * float(count - 1u);
        uint i0 = min(uint(floor(u)), count - 2u);
        float t = u - float(i0);
        mapped = exp2(mix(lut[i0], lut[i0 + 1u], t));
    }
    float scale = mapped / (y + 1e-10f);
    out[3u * i] = r * scale;
    out[3u * i + 1u] = g * scale;
    out[3u * i + 2u] = b * scale;
}

// RFC-028's Digital Intermediate, the last of its three passes. In: the
// positive as log10 per film channel. p: [0..8] film RGB -> working RGB (x @ M),
// [9..11] the live log10 offsets, [12..20] working RGB -> Oklab LMS and
// [21..29] back (M @ v), [30] compensation on, [31] hue rotation (deg),
// [32] chroma scale, [33..36] hue centre, half width, chroma lo/hi,
// [37..39] Cineon white, codes per decade, max code, [40] the positive of
// clear base (subtracted: the base is black), [41] Cineon's black offset.
kernel void spk_di_encode(device const float* y [[buffer(0)]],
                          device const float* p [[buffer(1)]],
                          device const uint* n [[buffer(2)]],
                          device float* out [[buffer(3)]],
                          uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    if (i >= n[0]) return;
    float3 pos = float3(pow(10.0f, y[3u * i] + p[9]),
                        pow(10.0f, y[3u * i + 1u] + p[10]),
                        pow(10.0f, y[3u * i + 2u] + p[11]));
    // The base is black: the same floor on every channel, scaled with the
    // live gain so brightness and the filters never lift it.
    pos -= float3(p[40]) * float3(pow(10.0f, p[9]), pow(10.0f, p[10]), pow(10.0f, p[11]));
    float3 lin = float3(pos.x * p[0] + pos.y * p[3] + pos.z * p[6],
                        pos.x * p[1] + pos.y * p[4] + pos.z * p[7],
                        pos.x * p[2] + pos.y * p[5] + pos.z * p[8]);
    if (p[30] != 0.0f) {
        // Oklab (Ottosson 2020); the window sits on the output hue and fades
        // out below a chroma floor, so greys and every other hue are exact.
        float3 lms = float3(p[12] * lin.x + p[13] * lin.y + p[14] * lin.z,
                            p[15] * lin.x + p[16] * lin.y + p[17] * lin.z,
                            p[18] * lin.x + p[19] * lin.y + p[20] * lin.z);
        lms = pow(max(lms, 0.0f), 1.0f / 3.0f);
        float L = 0.2104542553f * lms.x + 0.7936177850f * lms.y - 0.0040720468f * lms.z;
        float a = 1.9779984951f * lms.x - 2.4285922050f * lms.y + 0.4505937099f * lms.z;
        float b = 0.0259040371f * lms.x + 0.7827717662f * lms.y - 0.8086757660f * lms.z;
        float C = sqrt(a * a + b * b);
        float h = atan2(b, a) * 57.29577951308232f;
        float d = fmod(h - p[33] + 540.0f, 360.0f) - 180.0f;
        float w = abs(d) < p[34] ? 0.5f * (1.0f + cos(3.14159265358979f * d / p[34])) : 0.0f;
        float g = clamp((C - p[35]) / (p[36] - p[35]), 0.0f, 1.0f);
        w *= g * g * (3.0f - 2.0f * g);
        if (w > 0.0f) {
            float h2 = (h + w * p[31]) * 0.017453292519943295f;
            float C2 = C * (1.0f + w * (p[32] - 1.0f));
            a = C2 * cos(h2);
            b = C2 * sin(h2);
            float3 l_ = float3(L + 0.3963377774f * a + 0.2158037573f * b,
                               L - 0.1055613458f * a - 0.0638541728f * b,
                               L - 0.0894841775f * a - 1.2914855480f * b);
            lms = l_ * l_ * l_;
            lin = float3(p[21] * lms.x + p[22] * lms.y + p[23] * lms.z,
                         p[24] * lms.x + p[25] * lms.y + p[26] * lms.z,
                         p[27] * lms.x + p[28] * lms.y + p[29] * lms.z);
        }
    }
    // Kodak's Cineon encode with the black offset (`log_encoding_Cineon`).
    float3 code = (p[37] + p[38] * log10(max(lin, 0.0f) * (1.0f - p[41]) + p[41])) / p[39];
    code = clamp(code, 0.0f, 1.0f);
    out[3u * i] = code.x; out[3u * i + 1u] = code.y; out[3u * i + 2u] = code.z;
}

// Phase 2: Saunderson (1942) / Williams-Clapper (1953) paper surface optics
// in normalized Hunt-Pointer-Estevez cone space. p: [K1, K2, Wx, Wy, Wz].
kernel void spk_saunderson(device const float* xyz [[buffer(0)]],
                           device const float* p [[buffer(1)]],
                           device const uint* n [[buffer(2)]],
                           device float* out [[buffer(3)]],
                           uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    if (i >= n[0]) return;
    float k1 = p[0], k2 = p[1];
    float3 w_xyz = float3(p[2], p[3], p[4]);
    float3 v_xyz = float3(xyz[3u * i], xyz[3u * i + 1u], xyz[3u * i + 2u]);
    const float3x3 M_HPE(
        float3(0.38971f, -0.22981f, 0.0f),
        float3(0.68898f,  1.18340f, 0.0f),
        float3(-0.07868f, 0.04641f, 1.0f)
    );
    const float3x3 M_HPE_INV(
        float3(1.91019683f, 0.37095009f, 0.0f),
        float3(-1.11212389f, 0.62905426f, 0.0f),
        float3(0.20190796f, -0.00000806f, 1.0f)
    );
    float3 lms_w = max(M_HPE * w_xyz, float3(1e-6f));
    float3 norm = max((M_HPE * v_xyz) / lms_w, float3(0.0f));
    float3 r = min(norm, float3(1.0f));
    float3 excess = max(norm - float3(1.0f), float3(0.0f));
    float3 rm = k1 + ((1.0f - k1) * (1.0f - k2) * r) / max(float3(1.0f) - k2 * r, float3(1e-5f)) + excess;
    float3 ov = M_HPE_INV * (rm * lms_w);
    out[3u * i] = ov.x; out[3u * i + 1u] = ov.y; out[3u * i + 2u] = ov.z;
}

// Phase 2: per-pixel irradiance-dependent & per-channel reciprocity failure.
kernel void spk_reciprocity(device const float* e_in [[buffer(0)]],
                            device const float* lut [[buffer(1)]],
                            device const float* p [[buffer(2)]],
                            device const uint* meta [[buffer(3)]],
                            device float* out [[buffer(4)]],
                            uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    uint n = meta[0], lut_len = meta[1];
    if (i >= n) return;
    float time_s = p[0];
    if (!(time_s > 0.0f)) {
        out[3u * i] = e_in[3u * i]; out[3u * i + 1u] = e_in[3u * i + 1u]; out[3u * i + 2u] = e_in[3u * i + 2u];
        return;
    }
    auto sample_loss = [&](uint ch, float l2t) -> float {
        float u = clamp((l2t - p[5]) * p[6], 0.0f, float(lut_len - 1u));
        uint i0 = min(uint(floor(u)), lut_len - 2u);
        float f = u - float(i0);
        uint base = ch * lut_len;
        return mix(lut[base + i0], lut[base + i0 + 1u], f);
    };
    float log2_t = log2(time_s);
    if (p[4] > 0.5f) {
        float avg = max((e_in[3u * i] + e_in[3u * i + 1u] + e_in[3u * i + 2u]) * (1.0f / 3.0f), 0.0f);
        float rel = clamp(avg / max(p[2], 1e-6f), 1.0f / 64.0f, 64.0f);
        float scale = exp2(-sample_loss(0u, log2_t - log2(rel)));
        out[3u * i] = e_in[3u * i] * scale;
        out[3u * i + 1u] = e_in[3u * i + 1u] * scale;
        out[3u * i + 2u] = e_in[3u * i + 2u] * scale;
    } else {
        for (uint ch = 0u; ch < 3u; ++ch) {
            float ev = e_in[3u * i + ch];
            float rel = clamp(max(ev, 0.0f) / max(p[1u + ch], 1e-6f), 1.0f / 64.0f, 64.0f);
            out[3u * i + ch] = ev * exp2(-sample_loss(ch, log2_t - log2(rel)));
        }
    }
}

// Phase 1 Lab Scanner Backend (modeled Noritsu HS-1800 / Frontier SP-3000).
kernel void spk_scanner_backend(device const float* rgb_in [[buffer(0)]],
                                device const float* rgb_fine [[buffer(1)]],
                                device const float* rgb_wide [[buffer(2)]],
                                device const float* p [[buffer(3)]],
                                device const uint* meta [[buffer(4)]],
                                device float* rgb_out [[buffer(5)]],
                                uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    if (i >= meta[0]) return;
    auto mul3 = [&](int off, float3 v) -> float3 {
        return float3(
            p[off + 0] * v.x + p[off + 1] * v.y + p[off + 2] * v.z,
            p[off + 3] * v.x + p[off + 4] * v.y + p[off + 5] * v.z,
            p[off + 6] * v.x + p[off + 7] * v.y + p[off + 8] * v.z
        );
    };
    float3 in_v = float3(rgb_in[3u * i], rgb_in[3u * i + 1u], rgb_in[3u * i + 2u]);
    float3 fine_v = float3(rgb_fine[3u * i], rgb_fine[3u * i + 1u], rgb_fine[3u * i + 2u]);
    float3 wide_v = float3(rgb_wide[3u * i], rgb_wide[3u * i + 1u], rgb_wide[3u * i + 2u]);
    const float3 LUMA_W = float3(0.2126f, 0.7152f, 0.0722f);
    float3 c = mul3(0, in_v);
    float3 c_f = mul3(0, fine_v);
    float3 c_w = mul3(0, wide_v);
    float Y = max(dot(c, LUMA_W), 0.0f);
    if (Y <= 1e-7f) {
        rgb_out[3u * i] = in_v.x; rgb_out[3u * i + 1u] = in_v.y; rgb_out[3u * i + 2u] = in_v.z;
        return;
    }
    float Y_f = max(dot(c_f, LUMA_W), 0.0f);
    float Y_w = max(dot(c_w, LUMA_W), 0.0f);
    float tone_gamma = p[27], toe_lift = p[28], shoulder_start = p[29], hyper_tone = p[30];
    float sharp_gain = p[31], sharp_tau_lo = p[32], sharp_tau_hi = p[33];
    float3 shadow_tint = float3(p[34], p[35], p[36]);
    float3 mid_tint = float3(p[37], p[38], p[39]);
    if (hyper_tone > 0.0f) {
        float ht_raw = pow(clamp(0.184f / max(Y_w, 0.015f), 0.25f, 4.0f), hyper_tone);
        c *= mix(1.0f, ht_raw, smoothstep(0.0f, 0.006f, Y));
    }
    c = mul3(18, c);
    float Y1 = max(dot(c, LUMA_W), 0.0f);
    float Y1_clamp = clamp(Y1, 0.0f, 1.0f);
    c *= (float3(1.0f) + mid_tint * (4.0f * Y1_clamp * (1.0f - Y1_clamp)));
    c += shadow_tint * (exp(-Y1 / 0.045f) * smoothstep(0.0f, 0.004f, Y1));
    float Y_cur = max(dot(c, LUMA_W), 1e-6f);
    float Y_pow = 0.184f * pow(Y_cur / 0.184f, tone_gamma);
    float Y_toe = Y_pow + toe_lift * smoothstep(0.0f, 0.005f, Y_cur) * exp(-Y_cur / 0.08f);
    float Y_tone = Y_toe;
    if (Y_toe > shoulder_start) {
        float d = Y_toe - shoulder_start;
        float span = max(1.05f - shoulder_start, 0.05f);
        Y_tone = shoulder_start + (span * d) / (span + d);
    }
    c *= (Y_tone / Y_cur);
    float detail_rel = (Y - Y_f) / max(Y_f, 0.035f);
    float gate = smoothstep(sharp_tau_lo, sharp_tau_hi, abs(detail_rel));
    float hi_guard = 1.0f - smoothstep(0.82f, 0.98f, Y_tone);
    float sharp_factor = clamp(1.0f + sharp_gain * gate * hi_guard * clamp(detail_rel, -0.65f, 0.65f), 0.55f, 1.65f);
    c *= sharp_factor;
    float3 out_v = mix(in_v, mul3(9, c), clamp(p[40], 0.0f, 1.0f));
    rgb_out[3u * i] = out_v.x; rgb_out[3u * i + 1u] = out_v.y; rgb_out[3u * i + 2u] = out_v.z;
}
