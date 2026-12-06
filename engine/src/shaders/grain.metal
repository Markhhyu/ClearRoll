// grain.metal -- film grain and print glare, verbatim from
// `src/spektrafilm/backends/metal/grain.py`.
//
// Grain is the RFC-002 model unchanged: Poisson-thinned particle counts per
// sub-layer, `X ~ Poisson(n / sat * p)`, drawn by an *exact* sampler. Its
// randomness is Philox keyed on (pixel, stream, seed), which is tile-invariant
// -- so a chunked render has no seam in the draws themselves. The *blurs* do
// seam, which is why nothing here tiles (AGENTS.md traps 1 and 9).
#include "spk_common.h"

// Fused sub-layer grain: per pixel, 3 channels x 3 sub-layers. ``xa`` is the
// (K, 3) per-channel density axis (negated for positive film, as the
// reference negates both axis and query), ``ylay`` is (K, 9) = [ch*3 + sl].
kernel void spk_grain_layers(device const float* cmy [[buffer(0)]],
                             device const float* xa [[buffer(1)]],
                             device const float* inv [[buffer(2)]],
                             device const float* ylay [[buffer(3)]],
                             device const float* lp [[buffer(4)]],
                             device const uint* streams [[buffer(5)]],
                             device const uint* meta [[buffer(6)]],
                             device float* out [[buffer(7)]],
                             uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    uint K = meta[0], n = meta[1], positive = meta[2], seed = meta[3];
    if (i >= n) return;
    for (uint ch = 0u; ch < 3u; ++ch) {
        float v = cmy[3u * i + ch];
        if (positive != 0u) v = -v;
        // shared search for the three sub-layer columns (fast_interp on a common axis)
        float x0 = xa[ch], xN = xa[(K - 1u) * 3u + ch];
        uint low = 0u; float t = 0.0f; int mode;
        if (v <= x0) mode = 0; else if (v >= xN) mode = 1; else {
            uint idx = search_right(xa, 3u, ch, K, v);
            low = idx - 1u; t = (v - xa[low * 3u + ch]) * inv[low * 3u + ch]; mode = 2;
        }
        float acc = 0.0f;
        for (uint sl = 0u; sl < 3u; ++sl) {
            uint col = ch * 3u + sl;
            float d;
            if (mode == 0) d = ylay[col];
            else if (mode == 1) d = ylay[(K - 1u) * 9u + col];
            else { float y0 = ylay[low * 9u + col], y1 = ylay[(low + 1u) * 9u + col]; d = y0 + t * (y1 - y0); }
            d += lp[4u * col];                       // density_min_layers[sl, ch]
            Rng rng(i, streams[col], seed);
            acc += layer_draw(rng, d, lp[4u * col + 1u], lp[4u * col + 2u], lp[4u * col + 3u], lp[36u]);
        }
        out[3u * i + ch] = acc;
    }
}

// Simple (non-sub-layer) grain: n_sub draws per channel on the density itself.
kernel void spk_grain_simple(device const float* cmy [[buffer(0)]],
                             device const float* lp [[buffer(1)]],
                             device const uint* streams [[buffer(2)]],
                             device const uint* meta [[buffer(3)]],
                             device float* out [[buffer(4)]],
                             uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    uint n = meta[0], nsub = meta[1], seed = meta[2];
    if (i >= n) return;
    for (uint ch = 0u; ch < 3u; ++ch) {
        float d = cmy[3u * i + ch] + lp[4u * ch];     // += density_min
        float acc = 0.0f;
        for (uint sl = 0u; sl < nsub; ++sl) {
            Rng rng(i, streams[ch] + sl * 10u, seed);
            acc += layer_draw(rng, d, lp[4u * ch + 1u], lp[4u * ch + 2u], lp[4u * ch + 3u], lp[12u]);
        }
        out[3u * i + ch] = acc;
    }
}

// Lognormal field with linear-space mean m and std s
// (fast_lognormal_from_mean_std). Carries grain's micro-structure clumping and
// the print's veiling glare.
kernel void spk_lognormal_field(device const float* p [[buffer(0)]],
                                device const uint* meta [[buffer(1)]],
                                device float* out [[buffer(2)]],
                                uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    uint n = meta[0], seed = meta[1], stream0 = meta[2], per_channel = meta[3];
    if (i >= n) return;
    float m = p[0], s = p[1];
    float sig = sqrt(log(1.0f + (s * s) / (m * m)));
    float mu = log(m) - 0.5f * sig * sig;
    if (per_channel != 0u) {
        for (uint ch = 0u; ch < 3u; ++ch) { Rng rng(i, stream0 + ch, seed); out[3u * i + ch] = exp(mu + sig * rng.normal()); }
    } else {
        Rng rng(i, stream0, seed);
        float v = exp(mu + sig * rng.normal());
        out[3u * i] = v; out[3u * i + 1u] = v; out[3u * i + 2u] = v;
    }
}

// One sub-layer's contribution, for all three channels.
//
// The fused `spk_grain_layers` above accumulates the three sub-layers inside
// the kernel, which is what makes grain one dispatch at the shipped defaults.
// It cannot do that when the *dye-cloud* blur is active, because the reference
// blurs each sub-layer's draw before accumulating it
// (`grain.layer_particle_model`, `blur_particle` branch) -- so this emits one
// sub-layer, the host blurs it with that sub-layer's per-channel sigma, and
// the host accumulates.
//
// When it fires: `sigma_particle = blur_dye_clouds_um * sqrt(dmax / n)` above
// 0.4 px. At 35 mm and 45 MP it is 0.29 px and this never runs -- but
// `camera.film_format_mm` goes down to 4 mm on the wire, and at 4 mm it is
// 0.51 px. Which is exactly why the branch is here rather than an error: an
// unreachable-looking path that the wire can in fact reach.
kernel void spk_grain_layer_one(device const float* cmy [[buffer(0)]],
                                device const float* xa [[buffer(1)]],
                                device const float* inv [[buffer(2)]],
                                device const float* ylay [[buffer(3)]],
                                device const float* lp [[buffer(4)]],
                                device const uint* streams [[buffer(5)]],
                                device const uint* meta [[buffer(6)]],
                                device float* out [[buffer(7)]],
                                uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    uint K = meta[0], n = meta[1], positive = meta[2], seed = meta[3], sl = meta[4];
    if (i >= n) return;
    for (uint ch = 0u; ch < 3u; ++ch) {
        float v = cmy[3u * i + ch];
        if (positive != 0u) v = -v;
        float x0 = xa[ch], xN = xa[(K - 1u) * 3u + ch];
        uint low = 0u; float t = 0.0f; int mode;
        if (v <= x0) mode = 0; else if (v >= xN) mode = 1; else {
            uint idx = search_right(xa, 3u, ch, K, v);
            low = idx - 1u; t = (v - xa[low * 3u + ch]) * inv[low * 3u + ch]; mode = 2;
        }
        uint col = ch * 3u + sl;
        float d;
        if (mode == 0) d = ylay[col];
        else if (mode == 1) d = ylay[(K - 1u) * 9u + col];
        else { float y0 = ylay[low * 9u + col], y1 = ylay[(low + 1u) * 9u + col]; d = y0 + t * (y1 - y0); }
        d += lp[4u * col];
        Rng rng(i, streams[col], seed);
        out[3u * i + ch] = layer_draw(rng, d, lp[4u * col + 1u], lp[4u * col + 2u], lp[4u * col + 3u], lp[36u]);
    }
}

kernel void spk_grain_layer_delta(device const float* cmy [[buffer(0)]],
                                  device const float* xa [[buffer(1)]],
                                  device const float* inv [[buffer(2)]],
                                  device const float* ylay [[buffer(3)]],
                                  device const float* lp [[buffer(4)]],
                                  device const uint* streams [[buffer(5)]],
                                  device const uint* meta [[buffer(6)]],
                                  device float* out [[buffer(7)]],
                                  device const float* micro [[buffer(8)]],
                                  uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    uint K = meta[0], n = meta[1], positive = meta[2], seed = meta[3], sl = meta[4], use_micro = meta[5];
    if (i >= n) return;
    for (uint ch = 0u; ch < 3u; ++ch) {
        float v = cmy[3u * i + ch];
        if (positive != 0u) v = -v;
        float x0 = xa[ch], xN = xa[(K - 1u) * 3u + ch];
        uint low = 0u; float t = 0.0f; int mode;
        if (v <= x0) mode = 0; else if (v >= xN) mode = 1; else {
            uint idx = search_right(xa, 3u, ch, K, v);
            low = idx - 1u; t = (v - xa[low * 3u + ch]) * inv[low * 3u + ch]; mode = 2;
        }
        uint col = ch * 3u + sl;
        float d;
        if (mode == 0) d = ylay[col];
        else if (mode == 1) d = ylay[(K - 1u) * 9u + col];
        else { float y0 = ylay[low * 9u + col], y1 = ylay[(low + 1u) * 9u + col]; d = y0 + t * (y1 - y0); }
        d += lp[4u * col];
        Rng rng(i, streams[col], seed);
        float drawn = layer_draw(rng, d, lp[4u * col + 1u], lp[4u * col + 2u], lp[4u * col + 3u], lp[36u]);
        float mf = (use_micro != 0u) ? micro[3u * i + ch] : 1.0f;
        out[3u * i + ch] = drawn * mf - d;
    }
}

kernel void spk_print_grain(device const float* dens [[buffer(0)]],
                            device const float* p [[buffer(1)]],
                            device const uint* meta [[buffer(2)]],
                            device float* delta [[buffer(3)]],
                            uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    uint w = meta[0], h = meta[1], row0 = meta[2], seed = meta[3];
    uint n = w * h;
    if (i >= n) return;
    uint y = i / w + row0;
    uint x = i % w;
    uint coord_id = y * w + x;
    float amount = p[6];
    bool monochrome = p[7] > 0.5f;
    for (uint ch = 0u; ch < 3u; ++ch) {
        float d = max(dens[3u * i + ch], 0.0f);
        float dmax = max(p[3u + ch], 0.5f);
        float u = clamp(d / dmax, 0.0f, 1.2f);
        float env = sqrt(max(0.04f + 1.35f * u * (1.0f - 0.35f * min(u, 1.0f)), 0.04f));
        Rng rng(coord_id, monochrome ? 500u : (500u + ch), seed);
        delta[3u * i + ch] = amount * p[ch] * env * rng_normal(rng);
    }
}

// Phase 3: Newson-Delon-Galerne (2017) Boolean Random-Disc grain mirror for Metal builds.
inline float bd_hash01(thread uint& state) {
    state = state * 747796405u + 2891336453u;
    uint word = ((state >> ((state >> 28u) + 4u)) ^ state) * 277803737u;
    word = (word >> 22u) ^ word;
    return float(word) * (1.0f / 4294967296.0f);
}

inline uint bd_cell_seed(int cx, int cy, uint stream, uint seed) {
    uint h = uint(cx) * 374761393u + uint(cy) * 668265263u + stream * 2147483647u + seed * 1597334677u;
    h ^= h >> 13u;
    h *= 1274126177u;
    return h ^ (h >> 16u);
}

inline uint bd_sample_poisson(float lam, thread uint& st) {
    float L = exp(-clamp(lam, 0.0f, 16.0f));
    float p = 1.0f;
    uint k = 0u;
    do {
        k += 1u;
        p *= max(bd_hash01(st), 1e-7f);
    } while (p > L && k < 32u);
    return k - 1u;
}

inline bool bd_cell_hits_point(int cx, int cy, float px_x, float px_y, uint stream, uint seed,
                               float cell_size, float lam, float mu_r, float sig_r, float r_scale) {
    uint st = bd_cell_seed(cx, cy, stream, seed);
    uint n = bd_sample_poisson(lam, st);
    float bx = float(cx) * cell_size;
    float by = float(cy) * cell_size;
    for (uint d = 0u; d < n; ++d) {
        float dx_pos = bx + bd_hash01(st) * cell_size;
        float dy_pos = by + bd_hash01(st) * cell_size;
        float u_sum = bd_hash01(st) + bd_hash01(st) + bd_hash01(st) - 1.5f;
        float r = max((mu_r + sig_r * u_sum) * r_scale, 0.05f);
        float vx = px_x - dx_pos;
        float vy = px_y - dy_pos;
        if (vx * vx + vy * vy <= r * r) return true;
    }
    return false;
}

kernel void spk_grain_boolean_disc(device const float* src [[buffer(0)]],
                                   device const float* p [[buffer(1)]],
                                   device const uint* meta [[buffer(2)]],
                                   device float* dst [[buffer(3)]],
                                   uint3 thread_position_in_grid [[thread_position_in_grid]]) {
    uint i = thread_position_in_grid.x;
    uint w = meta[0], h = meta[1], row0 = meta[2], seed = meta[3], mc_samples = meta[4];
    if (i >= w * h) return;

    uint x = i % w;
    uint gy = (i / w) + row0;
    float px_um = max(p[12], 0.05f);
    float strength = p[13];
    bool is_pos = p[14] > 0.5f;
    bool is_bw = p[15] > 0.5f;
    uint n_mc = clamp(mc_samples, 4u, 32u);
    uint grid_cols = 4u;
    uint grid_rows = max(n_mc / grid_cols, 1u);

    for (uint ch = 0u; ch < 3u; ++ch) {
        uint stream_ch = is_bw ? 0u : ch;
        float mu_r = max(p[ch], 0.25f);
        float sig_r = max(p[3u + ch], 0.0f);
        float dmax = max(p[6u + ch], 0.25f);
        float rms_scale = p[9u + ch];

        float d = src[3u * i + ch];
        float u = clamp(is_pos ? (dmax - d) / dmax : d / dmax, 0.002f, 0.992f);

        float r_max = mu_r + 2.5f * sig_r;
        float area_mean = 3.14159265359f * (mu_r * mu_r + sig_r * sig_r);
        float cell_size = max(2.2f * r_max, 0.25f);
        float lam = (-log(1.0f - u) / area_mean) * (cell_size * cell_size);
        float lam_eff = min(lam, 14.0f);
        float r_scale = (lam > 14.0f) ? sqrt(lam / 14.0f) : 1.0f;

        uint hit_mask = 0u;
        if (px_um <= cell_size * 1.25f) {
            float px_cx = (float(x) + 0.5f) * px_um;
            float px_cy = (float(gy) + 0.5f) * px_um;
            int c0x = int(floor(px_cx / cell_size));
            int c0y = int(floor(px_cy / cell_size));
            uint all_mask = (n_mc >= 32u) ? 0xFFFFFFFFu : ((1u << n_mc) - 1u);
            for (int oy = -1; oy <= 1; ++oy) {
                for (int ox = -1; ox <= 1; ++ox) {
                    if (hit_mask == all_mask) break;
                    int cx = c0x + ox, cy = c0y + oy;
                    uint st = bd_cell_seed(cx, cy, stream_ch, seed);
                    uint n = bd_sample_poisson(lam_eff, st);
                    float bx = float(cx) * cell_size, by = float(cy) * cell_size;
                    for (uint disc = 0u; disc < n; ++disc) {
                        float dx_pos = bx + bd_hash01(st) * cell_size;
                        float dy_pos = by + bd_hash01(st) * cell_size;
                        float u_sum = bd_hash01(st) + bd_hash01(st) + bd_hash01(st) - 1.5f;
                        float r = max((mu_r + sig_r * u_sum) * r_scale, 0.05f);
                        float r2 = r * r;
                        for (uint m = 0u; m < n_mc; ++m) {
                            uint bit = 1u << m;
                            if ((hit_mask & bit) != 0u) continue;
                            uint gx_m = m % grid_cols, gy_m = m / grid_cols;
                            float rx = (float(x) + (float(gx_m) + 0.5f) / float(grid_cols)) * px_um;
                            float ry = (float(gy) + (float(gy_m) + 0.5f) / float(grid_rows)) * px_um;
                            float vx = rx - dx_pos, vy = ry - dy_pos;
                            if (vx * vx + vy * vy <= r2) hit_mask |= bit;
                        }
                    }
                }
            }
            uint hits = popcount(hit_mask);
            float cov = float(hits) / float(n_mc);
            dst[3u * i + ch] = (is_pos ? -1.0f : 1.0f) * (cov - u) * dmax * rms_scale * strength;
        } else {
            uint hits = 0u;
            for (uint m = 0u; m < n_mc; ++m) {
                uint gx_m = m % grid_cols, gy_m = m / grid_cols;
                uint jst = bd_cell_seed(int(x * grid_cols + gx_m), int(gy * grid_rows + gy_m), stream_ch + 13u, seed);
                float jx = (float(gx_m) + 0.2f + 0.6f * bd_hash01(jst)) / float(grid_cols);
                float jy = (float(gy_m) + 0.2f + 0.6f * bd_hash01(jst)) / float(grid_rows);
                float rx = (float(x) + jx) * px_um, ry = (float(gy) + jy) * px_um;
                int c0x = int(floor(rx / cell_size)), c0y = int(floor(ry / cell_size));
                bool hit = false;
                for (int oy = -1; oy <= 1 && !hit; ++oy)
                    for (int ox = -1; ox <= 1 && !hit; ++ox)
                        if (bd_cell_hits_point(c0x + ox, c0y + oy, rx, ry, stream_ch, seed,
                                               cell_size, lam_eff, mu_r, sig_r, r_scale)) hit = true;
                if (hit) hits += 1u;
            }
            float cov = float(hits) / float(n_mc);
            dst[3u * i + ch] = (is_pos ? -1.0f : 1.0f) * (cov - u) * dmax * rms_scale * strength;
        }
    }
}
