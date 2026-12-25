"""RAW-03A CPU stage models for synthetic arrays and probe readback.

Everything here is synthetic-only arithmetic: the shader formulas that decide
where a value is clamped or quantised, an orientation mapping, and a Malvar
oracle for small CPU fixtures. No file outside the caller's private stage
directory is read.
"""

from __future__ import annotations

import numpy as np

MAX16 = 65535


def cctf_encode(values, mode: int):
    """Mirror spk_view_pack.comp encode(); returns float32."""
    x = np.asarray(values, dtype=np.float32)
    mode = int(mode)
    if mode == 0:
        return np.where(x <= np.float32(0.0031308), np.float32(12.92) * x,
                        np.float32(1.055) * np.power(np.maximum(x, np.float32(0.0)),
                                                      np.float32(1.0 / 2.4)) - np.float32(0.055))
    if mode == 1:
        return np.where(x < np.float32(1.0 / 512.0), np.float32(16.0) * x,
                        np.power(np.maximum(x, np.float32(0.0)), np.float32(1.0 / 1.8)))
    if mode == 2:
        return np.where(x < 0, np.float32(np.nan),
                        np.power(np.maximum(x, np.float32(0.0)), np.float32(256.0 / 563.0)))
    if mode == 3:
        return np.where(x < np.float32(0.018), np.float32(4.5) * x,
                        np.float32(1.099) * np.power(np.maximum(x, np.float32(0.0)),
                                                     np.float32(0.45)) - np.float32(0.099))
    return x


def pack_codes(float_rgb, mode: int, bits: int = 16):
    """Mirror spk_view_pack.comp encoded16()/to8()/12-bit branch."""
    encoded = cctf_encode(float_rgb, mode)
    value = np.floor(np.clip(encoded, np.float32(0.0), np.float32(1.0))
                     * np.float32(65535.0) + np.float32(0.5))
    value = np.where(np.isnan(encoded), 0.0, value).astype(np.int64)
    if bits == 16:
        return value.astype(np.uint16)
    if bits == 8:
        return ((value * 255 + 32767) // 65535).astype(np.uint8)
    if bits == 12:
        return ((value * 4095 + 32767) // 65535).astype(np.uint16)
    raise ValueError("unsupported output bit depth")


def prophoto_oetf(values):
    x = np.asarray(values, dtype=np.float32)
    return np.where(x < np.float32(1.0 / 512.0), np.float32(16.0) * x,
                    np.power(np.maximum(x, np.float32(0.0)), np.float32(1.0 / 1.8)))


def orient(array, flip: int):
    """Apply LibRaw flip bits exactly as the Bayer shaders map sensor->output."""
    out = np.asarray(array)
    flip = int(flip)
    if flip & 2:
        out = out[::-1, ...]
    if flip & 1:
        out = out[:, ::-1, ...]
    if flip & 4:
        out = np.swapaxes(out, 0, 1)
    return out


def orient_cfa_map(meta):
    """Per-output-pixel CFA channel (0=R,1=G,2=B) in output orientation."""
    h, w = int(meta["h"]), int(meta["w"])
    cfa = [int(v) for v in meta["cfa"]]
    yy, xx = np.mgrid[0:h, 0:w]
    slot = ((yy & 1) << 1) | (xx & 1)
    channels = np.asarray(cfa, dtype=np.uint8)[slot]
    return orient(channels, int(meta["flip"]))


def sample_bayer(raw, meta, headroom, sy, sx):
    """Mirror the demosaic shaders' sample_bayer() with edge clamping."""
    h, w = raw.shape
    cfa = [int(v) for v in meta["cfa"]]
    black = [np.float32(v) for v in meta["black"]]
    scale = [np.float32(v) for v in meta["scale"]]
    yy = np.clip(sy, 0, h - 1).astype(np.int64)
    xx = np.clip(sx, 0, w - 1).astype(np.int64)
    slot = ((yy & 1) << 1) | (xx & 1)
    raw_val = raw[yy, xx].astype(np.float32)
    black_arr = np.asarray(black, dtype=np.float32)[slot]
    scale_arr = np.asarray(scale, dtype=np.float32)[slot]
    value = np.maximum(raw_val - black_arr, np.float32(0.0)) * scale_arr
    if not headroom:
        value = np.minimum(value, np.float32(1.0))
    return value, np.asarray(cfa, dtype=np.uint8)[slot]


def malvar_oracle(raw, meta, headroom: bool, half_size: bool = False):
    """Independent float32 Malvar-He-Cutler / 2x2 oracle for small fixtures."""
    raw = np.asarray(raw)
    h, w = raw.shape
    out_w, out_h = int(meta["out_w"]), int(meta["out_h"])
    flip = int(meta["flip"])
    cfa = [int(v) for v in meta["cfa"]]
    black = [np.float32(v) for v in meta["black"]]
    scale = [np.float32(v) for v in meta["scale"]]
    matrix = np.asarray(meta["camera_to_output"], dtype=np.float32).reshape(3, 3)
    restore = np.float32(meta["exposure_restore"])

    oy, ox = np.mgrid[0:out_h, 0:out_w].astype(np.int64)
    base_w = (w + 1) // 2 if half_size else w
    base_h = (h + 1) // 2 if half_size else h
    sy = ox if (flip & 4) else oy
    sx = oy if (flip & 4) else ox
    if flip & 2:
        sy = base_h - 1 - sy
    if flip & 1:
        sx = base_w - 1 - sx

    if half_size:
        R = np.zeros((out_h, out_w), dtype=np.float32)
        G = np.zeros((out_h, out_w), dtype=np.float32)
        B = np.zeros((out_h, out_w), dtype=np.float32)
        acc = np.zeros((out_h, out_w, 3), dtype=np.float32)
        cnt = np.zeros((out_h, out_w, 3), dtype=np.float32)
        for dy in range(2):
            for dx in range(2):
                yy = 2 * sy + dy
                xx = 2 * sx + dx
                ry = np.clip(yy, 0, h - 1)
                rx = np.clip(xx, 0, w - 1)
                slot = ((ry & 1) << 1) | (rx & 1)
                ch = np.asarray(cfa, dtype=np.int64)[slot]
                val = np.maximum(raw[ry, rx].astype(np.float32)
                                 - np.asarray(black, dtype=np.float32)[slot],
                                 np.float32(0.0)) * np.asarray(scale, dtype=np.float32)[slot]
                if not headroom:
                    val = np.minimum(val, np.float32(1.0))
                for c in range(3):
                    m = ch == c
                    acc[..., c] += np.where(m, val, np.float32(0.0))
                    cnt[..., c] += m.astype(np.float32)
        R = np.where(cnt[..., 0] > 0, acc[..., 0] / np.maximum(cnt[..., 0], 1), 0.0)
        G = np.where(cnt[..., 1] > 0, acc[..., 1] / np.maximum(cnt[..., 1], 1), 0.0)
        B = np.where(cnt[..., 2] > 0, acc[..., 2] / np.maximum(cnt[..., 2], 1), 0.0)
    else:
        def at(dy, dx):
            return sample_bayer(raw, meta, headroom, sy + dy, sx + dx)
        c0, ch = at(0, 0)
        N, _ = at(-1, 0)
        S, _ = at(1, 0)
        W, _ = at(0, -1)
        E, _ = at(0, 1)
        NN, _ = at(-2, 0)
        SS, _ = at(2, 0)
        WW, _ = at(0, -2)
        EE, _ = at(0, 2)
        NW, _ = at(-1, -1)
        NE, _ = at(-1, 1)
        SW, _ = at(1, -1)
        SE, _ = at(1, 1)
        cross4 = NN + SS + WW + EE
        diag4 = NW + NE + SW + SE
        g_at_rb = (np.float32(4.0) * c0 + np.float32(2.0) * (N + S + W + E) - cross4) * np.float32(0.125)
        opp_at_rb = (np.float32(6.0) * c0 + np.float32(2.0) * diag4
                     - np.float32(1.5) * cross4) * np.float32(0.125)
        r_row_parity = 0 if (cfa[0] == 0 or cfa[1] == 0) else 1
        in_r_row = (sy & 1) == r_row_parity
        horiz = (np.float32(5.0) * c0 + np.float32(4.0) * (W + E)
                 - (diag4 + WW + EE) + np.float32(0.5) * (NN + SS)) * np.float32(0.125)
        vert = (np.float32(5.0) * c0 + np.float32(4.0) * (N + S)
                - (diag4 + NN + SS) + np.float32(0.5) * (WW + EE)) * np.float32(0.125)
        R = np.where(ch == 0, c0, np.where(ch == 2, opp_at_rb, np.where(in_r_row, horiz, vert)))
        G = np.where((ch == 0) | (ch == 2), g_at_rb, c0)
        B = np.where(ch == 2, c0, np.where(ch == 0, opp_at_rb, np.where(in_r_row, vert, horiz)))

    if headroom:
        R = np.maximum(R, np.float32(0.0))
        G = np.maximum(G, np.float32(0.0))
        B = np.maximum(B, np.float32(0.0))
    else:
        R = np.clip(R, np.float32(0.0), np.float32(1.0))
        G = np.clip(G, np.float32(0.0), np.float32(1.0))
        B = np.clip(B, np.float32(0.0), np.float32(1.0))
    rgb = np.stack([R, G, B], axis=-1)
    out = (rgb @ matrix.T) * restore
    if not headroom:
        out = np.clip(out, np.float32(0.0), np.float32(1.0))
    return out.astype(np.float32)


def channel_counts(array, *, threshold_max: float = 1.0, eps: float = 0.0):
    """Per-channel and pixel-level negative / above-one / boundary counts."""
    a = np.asarray(array)
    if a.ndim == 2:
        a = a[..., None]
    a = a.astype(np.float64, copy=False)
    finite = np.isfinite(a)
    neg = finite & (a < -eps)
    gt = finite & (a > threshold_max + eps)
    zeros = finite & (a == 0.0)
    ones = finite & (a == 1.0)
    total = a.shape[0] * a.shape[1]
    return {
        "pixels": int(total),
        "channels": int(a.shape[0] * a.shape[1] * a.shape[2]),
        "channels_per_pixel": int(a.shape[2]),
        "nonfinite": int((~finite).sum()),
        "negative_channels": [int(v) for v in neg.sum(axis=(0, 1))],
        "negative_pixels": int(neg.any(axis=2).sum()),
        "above_one_channels": [int(v) for v in gt.sum(axis=(0, 1))],
        "above_one_pixels": int(gt.any(axis=2).sum()),
        "zero_channels": [int(v) for v in zeros.sum(axis=(0, 1))],
        "zero_pixels": int(zeros.any(axis=2).sum()),
        "all_zero_pixels": int(zeros.all(axis=2).sum()),
        "one_channels": [int(v) for v in ones.sum(axis=(0, 1))],
        "one_pixels": int(ones.any(axis=2).sum()),
        "min": [float(v) if np.isfinite(v) else None for v in a.min(axis=(0, 1))],
        "max": [float(v) if np.isfinite(v) else None for v in a.max(axis=(0, 1))],
    }
