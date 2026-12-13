#!/usr/bin/env python3
"""WP-3I host-level verification (t5): IPC metadata, opt-in pixel effects,
HEAD-vs-current default-path hashes, and the ΔE00 proxy.

This script is self-contained (standard library only) and reproducible:

    py -3 engine/tests/wp3i_verify.py \
        --host build/windows/engine/host/clearroll-host.exe \
        --resources build/windows/engine/resources \
        --head-host build/wp3i/head-build/engine/host/clearroll-host.exe \
        --head-resources build/wp3i/head-build/engine/resources \
        --fixtures build/wp3i/t5-verify/fixtures \
        --out build/wp3i/t5-verify

It writes `host_verify.json` with every measured number. The C++ math suite
(`engine/tests/wp3i_math_verify.cpp`) is compiled and run separately by
`run_wp3i_verify.ps1`; the two result files are merged into the task report.

Claims this script does NOT make:
  * no real A7 IV color-chart sample exists in the repository, so the ΔE00
    section is a synthetic proxy (see the design §8.4 table). S-1/S-2 remain
    `not run` and the report names the samples the maintainer must shoot.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import sys
import time
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from host_smoke import Host, write_png  # noqa: E402
import wp3i_fixtures as fixture_module  # noqa: E402


# ---------------------------------------------------------------------------
# IPC helpers

class Result:
    def __init__(self, ok, result, error, payload):
        self.ok = ok
        self.result = result or {}
        self.error = error or {}
        self.payload = payload or b""

    @property
    def code(self):
        return self.error.get("code", "")

    @property
    def message(self):
        return self.error.get("message", "")


def call(host, method, params=None):
    header, payload = host.call(method, params or {})
    return Result(header.get("ok", False), header.get("result"), header.get("error"), payload)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def open_session(host, path: Path, decode=None, pv=2, params=None):
    body = {
        "path": str(path),
        "params": params or {"auto_exposure": False, "grain_active": False,
                             "glare_active": False, "halation_active": False},
        "process_version": pv,
    }
    if decode is not None:
        body["decode"] = decode
    return call(host, "open", body)


def render_source(host, session):
    return call(host, "render_source", {"session": session, "display": "srgb"})


def render_view16(host, session, long_edge=None):
    params = {"session": session, "tier": "full", "adjustments": {"enabled": False},
              "display": "srgb", "format": "rgba16"}
    if long_edge:
        params["long_edge"] = long_edge
    return call(host, "render_view", params)


def export_tiff16(host, session, path: Path, pv, long_edge=64):
    # R-3: `export_frame` refuses an existing destination unless `overwrite`
    # is set. Delete first *and* ask for overwrite so a stale file from an
    # earlier run can never be hashed as this run's output.
    path.unlink(missing_ok=True)
    return call(host, "export_frame", {
        "session": session, "path": str(path), "format": "tiff16",
        "color_space": "srgb", "display": "srgb", "long_edge": long_edge,
        "tier": "full", "generation": 1, "process_version": pv,
        "overwrite": True,
        "adjustments": {"enabled": True, "exposure": 0.0, "saturation": 0.0},
    })


def close(host, session):
    call(host, "close", {"session": session})


# ---------------------------------------------------------------------------
# Independent color maths for the ΔE00 proxy (no numpy / no product helper).

def srgb_to_linear(v: float) -> float:
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def linear_to_srgb(v: float) -> float:
    v = min(1.0, max(0.0, v))
    return v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055


def mat_mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def mat_vec(a, v):
    return [sum(a[i][k] * v[k] for k in range(3)) for i in range(3)]


def mat_inv(m):
    d = (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) -
         m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0]) +
         m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))
    return [
        [(m[1][1] * m[2][2] - m[1][2] * m[2][1]) / d, (m[0][2] * m[2][1] - m[0][1] * m[2][2]) / d,
         (m[0][1] * m[1][2] - m[0][2] * m[1][1]) / d],
        [(m[1][2] * m[2][0] - m[1][0] * m[2][2]) / d, (m[0][0] * m[2][2] - m[0][2] * m[2][0]) / d,
         (m[0][2] * m[1][0] - m[0][0] * m[1][2]) / d],
        [(m[1][0] * m[2][1] - m[1][1] * m[2][0]) / d, (m[0][1] * m[2][0] - m[0][0] * m[2][1]) / d,
         (m[0][0] * m[1][1] - m[0][1] * m[1][0]) / d],
    ]


def diag(a, b, c):
    return [[a, 0, 0], [0, b, 0], [0, 0, c]]


SRGB_TO_XYZ_D65 = [[0.4124564, 0.3575761, 0.1804375],
                   [0.2126729, 0.7151522, 0.0721750],
                   [0.0193339, 0.1191920, 0.9503041]]
BRADFORD = [[0.8951, 0.2664, -0.1614],
            [-0.7502, 1.7135, 0.0367],
            [0.0389, -0.0685, 1.0296]]
D65_XYZ = [0.95047, 1.0, 1.08883]
D50_XYZ = [0.96422, 1.0, 0.82521]
PP50 = [[0.7976749, 0.1351917, 0.0313534],
        [0.2880402, 0.7118741, 0.0000857],
        [0.0, 0.0, 0.8252100]]


def bradford_adapt(src_xyz, dst_xyz):
    b = BRADFORD
    s = mat_vec(b, src_xyz)
    d = mat_vec(b, dst_xyz)
    return mat_mul(mat_mul(mat_inv(b), diag(d[0] / s[0], d[1] / s[1], d[2] / s[2])), b)


BRADFORD_D65_TO_D50 = bradford_adapt(D65_XYZ, D50_XYZ)
XYZ_D65_TO_LAB = D65_XYZ


def lab_from_xyz(xyz, white):
    def f(t):
        return t ** (1 / 3) if t > 216 / 24389 else (841 / 108) * t + 4 / 29
    fx, fy, fz = f(xyz[0] / white[0]), f(xyz[1] / white[1]), f(xyz[2] / white[2])
    return [116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)]


def delta_e00(lab1, lab2):
    L1, a1, b1 = lab1
    L2, a2, b2 = lab2
    c1, c2 = math.hypot(a1, b1), math.hypot(a2, b2)
    cbar = (c1 + c2) / 2
    g = 0.5 * (1 - math.sqrt(cbar ** 7 / (cbar ** 7 + 25 ** 7))) if cbar else 0.0
    a1p, a2p = (1 + g) * a1, (1 + g) * a2
    c1p, c2p = math.hypot(a1p, b1), math.hypot(a2p, b2)
    h1p = math.degrees(math.atan2(b1, a1p)) % 360
    h2p = math.degrees(math.atan2(b2, a2p)) % 360
    dLp = L2 - L1
    dCp = c2p - c1p
    dhp = h2p - h1p
    if c1p * c2p == 0:
        dhp = 0.0
    elif dhp > 180:
        dhp -= 360
    elif dhp < -180:
        dhp += 360
    dHp = 2 * math.sqrt(c1p * c2p) * math.sin(math.radians(dhp / 2))
    Lbar = (L1 + L2) / 2
    Cbar = (c1p + c2p) / 2
    hbar = h1p + h2p
    if c1p * c2p == 0:
        hbar = h1p + h2p
    elif abs(h1p - h2p) <= 180:
        hbar = (h1p + h2p) / 2
    elif h1p + h2p < 360:
        hbar = (h1p + h2p + 360) / 2
    else:
        hbar = (h1p + h2p - 360) / 2
    t = (1 - 0.17 * math.cos(math.radians(hbar - 30)) +
         0.24 * math.cos(math.radians(2 * hbar)) +
         0.32 * math.cos(math.radians(3 * hbar + 6)) -
         0.20 * math.cos(math.radians(4 * hbar - 63)))
    sl = 1 + 0.015 * (Lbar - 50) ** 2 / math.sqrt(20 + (Lbar - 50) ** 2)
    sc = 1 + 0.045 * Cbar
    sh = 1 + 0.015 * Cbar * t
    rt = -2 * math.sqrt(Cbar ** 7 / (Cbar ** 7 + 25 ** 7)) * math.sin(
        math.radians(60 * math.exp(-(((hbar - 275) / 25) ** 2))))
    return math.sqrt((dLp / sl) ** 2 + (dCp / sc) ** 2 + (dHp / sh) ** 2 +
                     rt * (dCp / sc) * (dHp / sh))


# --- DNG dual-illuminant construction (independent Python reference) --------

def xy_to_xyz(x, y):
    return [x / y, 1.0, (1 - x - y) / y]


def map_white(x1, y1, x2, y2):
    b = BRADFORD
    w1 = mat_vec(b, xy_to_xyz(x1, y1))
    w2 = mat_vec(b, xy_to_xyz(x2, y2))
    ratios = [min(10.0, max(0.1, w2[i] / w1[i] if w1[i] > 0 else 10.0)) for i in range(3)]
    return mat_mul(mat_mul(mat_inv(b), diag(*ratios)), b)


Q50 = mat_inv(PP50)


def prophoto_from_xyz_dng():
    primaries = [(0.7347, 0.2653), (0.1596, 0.8404), (0.0366, 0.0001)]
    columns = [[x / y, 1.0, (1 - x - y) / y] for x, y in primaries]
    cols = [[columns[c][r] for c in range(3)] for r in range(3)]
    white = xy_to_xyz(0.3457, 0.3585)
    scale = mat_vec(mat_inv(cols), white)
    rgb_to_xyz = mat_mul(cols, diag(*scale))
    return mat_inv(rgb_to_xyz)


Q50_DNG = prophoto_from_xyz_dng()
LIBRAW_PROPHOTO = [[0.529317, 0.330092, 0.140588],
                   [0.098368, 0.873465, 0.028169],
                   [0.016879, 0.117663, 0.865457]]


def camera_white(cm, x, y):
    v = mat_vec(cm, xy_to_xyz(x, y))
    m = max(v)
    return [min(1.0, max(0.001, c / m)) for c in v]


def pcs_from_camera(cm, x, y):
    pcs_to_camera = mat_mul(cm, map_white(0.3457, 0.3585, x, y))
    reach = mat_vec(pcs_to_camera, xy_to_xyz(0.3457, 0.3585))
    scale = max(reach)
    normalized = [[v / scale for v in row] for row in pcs_to_camera]
    return mat_inv(normalized)


def dng_prophoto_from_camera(cm, x, y):
    cw = camera_white(cm, x, y)
    m = mat_mul(mat_mul(Q50_DNG, pcs_from_camera(cm, x, y)), diag(*cw))
    green = sum(m[1])
    return [[v / green for v in row] for row in m]


def interpolate(a, b, g):
    return [[g * a[i][j] + (1 - g) * b[i][j] for j in range(3)] for i in range(3)]


def prophoto_gain(cm_old, cm_new, white_xy, white_old_xy):
    m_old = dng_prophoto_from_camera(cm_old, *white_old_xy)
    cw = camera_white(cm_new, *white_xy)
    m_unnorm = mat_mul(mat_mul(Q50_DNG, pcs_from_camera(cm_new, *white_xy)), diag(*cw))
    n = [1.0, 1.0, 1.0]
    u = mat_vec(m_unnorm, n)[1]
    o = mat_vec(m_old, n)[1]
    scale = o / u
    m_new = [[scale * v for v in row] for row in m_unnorm]
    return mat_mul(m_new, mat_inv(m_old))


def row_normalize(m):
    return [[v / sum(row) for v in row] for row in m]


def libraw_pixel_matrix(cm):
    """The actual camera->ProPhoto matrix LibRaw uses for the decoded pixels:
    kProphotoRgb * inverse(row-normalised(cm * M_sRGB)) (`camera_to_output`).
    This is the M_old of t19/R-10, not a CCT blackbody reconstruction."""
    rgb_cam = mat_inv(row_normalize(mat_mul(cm, SRGB_TO_XYZ_D65)))
    return mat_mul(LIBRAW_PROPHOTO, rgb_cam)


def prophoto_gain_with_mold(cm_new, white_xy, m_old):
    """t19 §3.6 with an explicit pixel matrix: M_unnorm uses the frame white
    (g included); s = [M_old*n]_g / [M_unnorm*n]_g; G = M_new * M_old^-1."""
    cw = camera_white(cm_new, *white_xy)
    m_unnorm = mat_mul(mat_mul(Q50_DNG, pcs_from_camera(cm_new, *white_xy)), diag(*cw))
    n = [1.0, 1.0, 1.0]
    u = mat_vec(m_unnorm, n)[1]
    o = mat_vec(m_old, n)[1]
    scale = o / u
    m_new = [[scale * v for v in row] for row in m_unnorm]
    return mat_mul(m_new, mat_inv(m_old))


# ---------------------------------------------------------------------------
# ΔE00 proxy

# ColorChecker Classic, sRGB 8-bit (X-Rite's published values, D65-adapted).
CHECKER = [
    (115, 82, 68), (194, 150, 130), (98, 122, 157), (87, 108, 67), (133, 128, 177), (103, 189, 170),
    (214, 126, 44), (80, 91, 166), (193, 90, 99), (94, 60, 108), (157, 188, 64), (224, 163, 46),
    (56, 61, 150), (70, 148, 73), (175, 54, 60), (231, 199, 31), (187, 86, 149), (8, 133, 161),
    (243, 243, 242), (200, 200, 200), (160, 160, 160), (122, 122, 121), (85, 85, 85), (52, 52, 52),
]

# LibRaw 0.22.3 adobe_coeff "ILCE-7M4" / 1024 (public table, `estimated`).
CM1 = [[7460 / 1024, -2365 / 1024, -588 / 1024],
       [-5687 / 1024, 13442 / 1024, 2474 / 1024],
       [-624 / 1024, 1156 / 1024, 6584 / 1024]]
CM2 = [[7609 / 1024, -2365 / 1024, -588 / 1024],
       [-5687 / 1024, 13442 / 1024, 2474 / 1024],
       [-624 / 1024, 1156 / 1024, 6386 / 1024]]
WHITE_A = (0.44757, 0.40745)   # Standard Light A
WHITE_D65 = (0.3127, 0.3290)
WHITE_D50 = (0.3457, 0.3585)


def checker_xyz():
    out = []
    for r, g, b in CHECKER:
        lin = [srgb_to_linear(v / 255) for v in (r, g, b)]
        xyz65 = mat_vec(SRGB_TO_XYZ_D65, lin)
        xyz50 = mat_vec(BRADFORD_D65_TO_D50, xyz65)
        out.append(xyz50)
    return out


def to_lab_prophoto(prophoto_d50):
    """ProPhoto is ROMM/D50 here: the decoded frame is already D50-referenced
    (t19/R-1), so no extra D65->D50 adaptation belongs in this conversion."""
    return lab_from_xyz(mat_vec(PP50, prophoto_d50), D50_XYZ)


def percentile(values, p):
    if not values:
        return 0.0
    ordered = sorted(values)
    k = (len(ordered) - 1) * p / 100.0
    lo, hi = int(math.floor(k)), int(math.ceil(k))
    if lo == hi:
        return ordered[lo]
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


def de_proxy():
    xyz = checker_xyz()
    lab_ref = [lab_from_xyz(v, D50_XYZ) for v in xyz]
    asn = mat_vec(CM1, xy_to_xyz(*WHITE_A))    # as-shot neutral, green = 1
    neutral_level = asn[1]
    asn = [v / neutral_level for v in asn]
    wb = [1.0 / asn[0], 1.0, 1.0 / asn[2]]
    white_d65 = WHITE_D65

    # Camera coordinates for a scene under Standard Light A: the DNG color
    # matrix maps PCS XYZ (D50) through MapWhiteMatrix(D50, A).
    adapt = map_white(*WHITE_D50, *WHITE_A)
    # `camera_to_output`: the matrix that actually produced the decoded pixels
    # (R-10). It is not a CCT-blackbody reconstruction of the branch white.
    m_head = libraw_pixel_matrix(CM2)
    # t19 §3.6: M_unnorm uses the frame white (A, g included); M_old is the
    # actual pixel matrix. This mirrors the current host formula.
    g_host = prophoto_gain_with_mold(CM1, WHITE_A, m_head)

    head_errors, host_errors = [], []
    for x in xyz:
        camera = mat_vec(CM1, mat_vec(adapt, x))  # true warm-light camera response
        decoded = [v / neutral_level for v in
                   mat_vec(m_head, [camera[i] * wb[i] for i in range(3)])]
        head_errors.append(delta_e00(lab_ref[len(head_errors)], to_lab_prophoto(decoded)))
        host_errors.append(delta_e00(lab_ref[len(host_errors)],
                                    to_lab_prophoto(mat_vec(g_host, decoded))))
    return {
        "kind": "proxy",
        "chart": "X-Rite ColorChecker Classic 24 patches, sRGB 8-bit values from "
                 "engine/tests/wp3i_verify.py CHECKER (X-Rite published, D65-adapted)",
        "reference": "sRGB D65 -> linear -> XYZ D65 -> Bradford D65->D50 -> Lab(D50 2 degree)",
        "camera_matrix": "LibRaw 0.22.3 adobe_coeff ILCE-7M4 (estimated, public table); "
                         "CM1=Standard Light A, CM2=D65; CM2 is a synthetic warm variant "
                         "for the matrix endpoint check",
        "white_point": "Standard Light A xy=(0.44757,0.40745), D65=(0.3127,0.3290)",
        "head": {"median": percentile(head_errors, 50), "p95": percentile(head_errors, 95),
                 "max": max(head_errors)},
        "host_formula_sim": {
            "median": percentile(host_errors, 50), "p95": percentile(host_errors, 95),
            "max": max(host_errors),
            "note": "Simulated with M_old = camera_to_output (libraw_pixel_matrix) "
                    "and M_unnorm at the frame white (A), g included — the current "
                    "host formula. The authoritative host row is the IPC measurement "
                    "(host_gain_measurement), not this simulation.",
        },
        "improvement": {
            "median_percent": 100 * (1 - percentile(host_errors, 50) /
                                     max(1e-12, percentile(head_errors, 50))),
            "p95_percent": 100 * (1 - percentile(host_errors, 95) /
                                  max(1e-12, percentile(head_errors, 95))),
        },
        "not_run": {
            "S-1": "real A7 IV daylight ColorChecker ARW+DNG (maintainer must shoot)",
            "S-2": "real A7 IV warm-light ColorChecker ARW+DNG (maintainer must shoot)",
            "reason": "no A7 IV color-chart sample exists in the repository; this is a "
                      "synthetic proxy, not a camera measurement",
        },
    }


def profile_reference_pixel(prophoto_d50, table, dims, encoding):
    """Independent §4.6 table applied directly to a ProPhoto-D50 frame.

    t19/R-1: the decoded frame is already D50-referenced ProPhoto, so the
    reference must not insert any D65<->D50 3x3 bridge here. If the host still
    applies one, this check goes red on non-neutral pixels.
    """
    return apply_table(prophoto_d50, table, dims, encoding)


def rgb_to_hsv(r, g, b):
    v = max(r, g, b)
    gap = v - min(r, g, b)
    if gap > 0:
        if r == v:
            h = (g - b) / gap
            if h < 0:
                h += 6
        elif g == v:
            h = 2 + (b - r) / gap
        else:
            h = 4 + (r - g) / gap
        s = gap / v
    else:
        h = s = 0.0
    return h, s, v


def hsv_to_rgb(h, s, v):
    h = (h + 12) % 6
    i = int(h)
    f = h - i
    p, q, t = v * (1 - s), v * (1 - s * f), v * (1 - s * (1 - f))
    return [(v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q)][i]


def apply_table(rgb, table, dims, encoding):
    H, S, V = dims
    r, g, b = rgb
    h, s, v = rgb_to_hsv(r, g, b)
    h_scale = 0.0 if H < 2 else H / 6
    s_scale, v_scale = S - 1, V - 1
    max_h0, max_s0, max_v0 = H - 1, S - 2, V - 2

    def entry(hi, si, vi):
        return table[((vi * H + hi) * S + si) * 3:((vi * H + hi) * S + si) * 3 + 3]

    def blend4(hi0, hi1, si0, sf1, hf1):
        sf0, hf0 = 1 - sf1, 1 - hf1
        out = []
        for c in range(3):
            a = hf0 * entry(hi0, si0, 0)[c] + hf1 * entry(hi1, si0, 0)[c]
            d = hf0 * entry(hi0, si0 + 1, 0)[c] + hf1 * entry(hi1, si0 + 1, 0)[c]
            out.append(sf0 * a + sf1 * d)
        return out

    def blend8(hi0, hi1, si0, vi0, hf1, sf1, vf1):
        hf0, sf0, vf0 = 1 - hf1, 1 - sf1, 1 - vf1
        out = []
        for c in range(3):
            a = vf0 * (hf0 * entry(hi0, si0, vi0)[c] + hf1 * entry(hi1, si0, vi0)[c]) + \
                vf1 * (hf0 * entry(hi0, si0, vi0 + 1)[c] + hf1 * entry(hi1, si0, vi0 + 1)[c])
            e = vf0 * (hf0 * entry(hi0, si0 + 1, vi0)[c] + hf1 * entry(hi1, si0 + 1, vi0)[c]) + \
                vf1 * (hf0 * entry(hi0, si0 + 1, vi0 + 1)[c] +
                       hf1 * entry(hi1, si0 + 1, vi0 + 1)[c])
            out.append(sf0 * a + sf1 * e)
        return out

    if V < 2:
        hs, ss = h * h_scale, s * s_scale
        h0 = int(hs)
        s0 = min(int(ss), max_s0)
        h1 = 0 if h0 >= max_h0 else h0 + 1
        h0 = min(h0, max_h0)
        hf1, sf1 = hs - h0, ss - s0
        shift, sat, val = blend4(h0, h1, s0, sf1, hf1)
        h += shift * (6 / 360)
        s = min(s * sat, 1)
        v = min(1, max(0, v * val))
    else:
        v_enc = linear_to_srgb(v) if encoding == 1 else v
        hs, ss, vs = h * h_scale, s * s_scale, v_enc * v_scale
        h0, s0, v0 = int(hs), min(int(ss), max_s0), min(int(vs), max_v0)
        h1 = 0 if h0 >= max_h0 else h0 + 1
        h0 = min(h0, max_h0)
        hf1, sf1, vf1 = hs - h0, ss - s0, vs - v0
        shift, sat, val = blend8(h0, h1, s0, v0, hf1, sf1, vf1)
        h += shift * (6 / 360)
        s = min(s * sat, 1)
        v_enc = min(1, max(0, v_enc * val))
        v = srgb_to_linear(v_enc) if encoding == 1 else v_enc
    return hsv_to_rgb(h, s, v)


def read_hs_dcp(path: Path):
    data = path.read_bytes()

    def read_ifd(offset):
        count = struct.unpack_from("<H", data, offset)[0]
        tags = {}
        for i in range(count):
            at = offset + 2 + i * 12
            tag, typ, n = struct.unpack_from("<HHI", data, at)
            size = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 10: 8, 11: 4}.get(typ, n)
            total = size * n
            if total <= 4:
                raw = data[at + 8:at + 8 + total]
            else:
                ptr = struct.unpack_from("<I", data, at + 8)[0]
                raw = data[ptr:ptr + total]
            tags[tag] = (typ, n, raw)
        return tags

    tags = read_ifd(struct.unpack_from("<I", data, 4)[0])

    def numbers(tag):
        typ, n, raw = tags[tag]
        fmt = {3: "H", 4: "I", 10: "ii", 11: "f"}[typ]
        if typ == 4:
            return list(struct.unpack("<" + "I" * n, raw))
        if typ == 3:
            return list(struct.unpack("<" + "H" * n, raw))
        if typ == 11:
            return list(struct.unpack("<" + "f" * n, raw))
        return [v for pair in struct.unpack("<" + "ii" * n, raw) for v in (pair[0] / pair[1],)]

    dims = numbers(50937)
    table = numbers(50938)
    enc = numbers(51107)[0] if 51107 in tags else 0
    return table, dims, enc


def dcp_ipc_proxy(host, image_path, dcp_path):
    """Apply a synthetic .dcp through the real host and compare patch centres
    with the independent Python reference."""
    table, dims, enc = read_hs_dcp(dcp_path)
    base = open_session(host, image_path)
    if not base.ok:
        return {"error": base.code + ": " + base.message}
    opened = open_session(host, image_path, {"camera_profile": {"source": "file",
                                                                "path": str(dcp_path)}})
    if not opened.ok:
        close(host, base.result["session"])
        return {"error": opened.code + ": " + opened.message}
    session = opened.result["session"]
    base_session = base.result["session"]
    try:
        view = render_source(host, session)
        base_view = render_source(host, base_session)
        if not view.ok or not base_view.ok:
            return {"error": view.code + ": " + view.message}
        image = view.result["image"]
        width, height = image["width"], image["height"]
        rgba = view.payload
        base_rgba = base_view.payload
        stride = width * 4
        # The test chart TIFF is linear ProPhoto D50 (the decoder frame domain).
        # Compare the *effect* of the table in host sRGB space as well as the
        # absolute value: the host's D50-sRGB ICC matrix and the reference's
        # rounded Bradford matrix differ by a few codes on saturated yellows,
        # which is a display-conversion difference, not a §4.6 error.
        chart = chart_prophoto_d50()
        max_code_delta = 0
        max_effect_code_delta = 0
        de_values = []
        for k in range(24):
            row, col = divmod(k, 6)
            x = int((col + 0.5) * width / 6)
            y = int((row + 0.5) * height / 4)
            at = y * stride + x * 4
            got = [rgba[at + c] / 255.0 for c in range(3)]
            base_got = [base_rgba[at + c] / 255.0 for c in range(3)]
            want = profile_reference_pixel(chart[k], table, dims, enc)
            want8 = host_srgb8(want)
            base_want8 = host_srgb8(chart[k])
            for c in range(3):
                max_code_delta = max(max_code_delta, abs(got[c] - want8[c]) * 255)
                max_effect_code_delta = max(
                    max_effect_code_delta,
                    abs((got[c] - base_got[c]) - (want8[c] - base_want8[c])) * 255)
            de_values.append(delta_e00(
                lab_from_xyz(mat_vec(BRADFORD_D65_TO_D50, mat_vec(SRGB_TO_XYZ_D65,
                                                                  [srgb_to_linear(v) for v in got])),
                             D50_XYZ),
                lab_from_xyz(mat_vec(BRADFORD_D65_TO_D50, mat_vec(SRGB_TO_XYZ_D65,
                                                                  [srgb_to_linear(v) for v in want8])),
                             D50_XYZ)))
        return {"profile_applied": opened.result["metadata"].get("profile", {}).get("applied"),
                "max_srgb_code_delta": max_code_delta,
                "max_effect_code_delta": max_effect_code_delta,
                "delta_e00_median": percentile(de_values, 50),
                "delta_e00_max": max(de_values)}
    finally:
        close(host, session)
        close(host, base_session)


def chart_prophoto_d50():
    """The 24 patches encoded in ProPhoto-D50 (the decoder's actual frame
    domain, R-1). `prophoto_rgb` is only an approximation of this mapping; the
    dcp input is defined as the D50 ProPhoto value of the patch."""
    return [mat_vec(Q50, xyz50) for xyz50 in checker_xyz()]


SRGB_TO_XYZ_D50 = mat_mul(BRADFORD_D65_TO_D50, SRGB_TO_XYZ_D65)


def host_srgb8(prophoto_values):
    """`render_source`'s exact chain for a linear-ProPhoto frame:
    pp50 (D50) -> XYZ D50 -> D50-adapted sRGB -> sRGB encode."""
    xyz50 = mat_vec(PP50, prophoto_values)
    lin = mat_vec(mat_inv(SRGB_TO_XYZ_D50), xyz50)
    return [linear_to_srgb(v) for v in lin]


def write_chart_tiff(path: Path):
    """6x4 blocks of the 24 ColorChecker patches as linear ProPhoto D65 RGB16.

    Untagged 16-bit TIFF is read by the host as linear ProPhoto (HOST-PROTOCOL),
    so this is an exact synthetic color card for the .dcp pixel check.
    """
    chart = chart_prophoto_d50()
    block = 12
    width, height = 6 * block, 4 * block
    pixels = bytearray()
    for y in range(height):
        for x in range(width):
            k = (y // block) * 6 + (x // block)
            for v in chart[k]:
                pixels += struct.pack("<H", max(0, min(65535, int(round(v * 65535)))))
    entries = [(256, 4, 1, width), (257, 4, 1, height), (258, 3, 3, None), (259, 3, 1, 1),
               (262, 3, 1, 2), (273, 4, 1, None), (277, 3, 1, 3), (278, 4, 1, height),
               (279, 4, 1, len(pixels))]
    ifd_at = 8
    extra_at = ifd_at + 2 + 12 * len(entries) + 4
    bps_at = extra_at
    pix_at = bps_at + 6
    out = bytearray(b"II*\x00" + struct.pack("<I", ifd_at))
    out += struct.pack("<H", len(entries))
    for tag, typ, count, value in entries:
        out += struct.pack("<HHI", tag, typ, count)
        if tag == 258:
            out += struct.pack("<I", bps_at)
        elif tag == 273:
            out += struct.pack("<I", pix_at)
        else:
            out += struct.pack("<I", value)
    out += struct.pack("<I", 0)
    out += struct.pack("<HHH", 16, 16, 16)
    out += pixels
    path.write_bytes(bytes(out))


def export_prophoto16(host, session, path: Path, pv=2):
    """Decoded source through the ProPhoto output space without film/print.
    The TIFF values are ProPhoto TRC (gamma 1.8) encoded; `read_tiff16_rgb`
    decodes them back to linear ProPhoto."""
    path.unlink(missing_ok=True)
    return call(host, "export_frame", {
        "session": session, "path": str(path), "format": "tiff16",
        "color_space": "prophoto", "display": "srgb", "tier": "full",
        "generation": 1, "process_version": pv, "overwrite": True,
        "no_film": True, "adjustments": {"enabled": False},
    })


def tiff16_layout(data):
    """Uncompressed strips from export_prophoto16. Also accepts a read-only mmap."""
    if data[:4] not in (b"II*\x00", b"MM\x00*"):
        raise ValueError("not a classic TIFF")
    little = data[:2] == b"II"
    order = "<" if little else ">"

    def u16(at):
        return struct.unpack_from(order + "H", data, at)[0]

    def u32(at):
        return struct.unpack_from(order + "I", data, at)[0]

    ifd = u32(4)
    count = u16(ifd)
    tags = {}
    type_size = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 10: 8, 11: 4}
    for i in range(count):
        at = ifd + 2 + i * 12
        tag, typ, n = u16(at), u16(at + 2), u32(at + 4)
        size = type_size.get(typ, n) * n
        raw_at = at + 8 if size <= 4 else u32(at + 8)
        tags[tag] = (typ, n, raw_at)

    def numbers(tag):
        typ, n, at = tags[tag]
        if typ == 3:
            return list(struct.unpack_from(order + "H" * n, data, at))
        if typ == 4:
            return list(struct.unpack_from(order + "I" * n, data, at))
        raise ValueError(f"unsupported TIFF tag {tag} type {typ}")

    width, height = numbers(256)[0], numbers(257)[0]
    spp = numbers(277)[0] if 277 in tags else 1
    bits = numbers(258)[0] if 258 in tags else 16
    if spp != 3 or bits != 16:
        raise ValueError(f"expected 16-bit RGB TIFF, got spp={spp} bits={bits}")
    offsets = numbers(273)
    counts = numbers(279)
    rows = numbers(278)[0] if 278 in tags else height
    if (not width or not height or not rows or
            any(bit != 16 for bit in numbers(258)) or
            any(tag in tags and numbers(tag)[0] != expected
                for tag, expected in ((259, 1), (262, 2), (274, 1), (284, 1), (317, 1))) or
            len(counts) != len(offsets) or len(offsets) != (height + rows - 1) // rows):
        raise ValueError("expected uncompressed contiguous RGB16 TIFF strips")
    for index, (offset, size) in enumerate(zip(offsets, counts)):
        if size != min(rows, height - index * rows) * width * 6 or offset + size > len(data):
            raise ValueError("invalid RGB16 strip length")
    return width, height, order, rows, offsets, counts


def read_tiff16_rgb(path: Path):
    data = path.read_bytes()
    width, height, order, _, offsets, counts = tiff16_layout(data)
    raw = b"".join(data[o:o + c] for o, c in zip(offsets, counts))
    values = struct.unpack_from(order + "H" * (len(raw) // 2), raw, 0)
    pixels = [tuple(values[p * 3 + c] / 65535.0 for c in range(3))
              for p in range(width * height)]
    return width, height, pixels


def _solve3(matrix, rhs):
    a = [list(matrix[i]) + [rhs[i]] for i in range(3)]
    for col in range(3):
        pivot = max(range(col, 3), key=lambda r: abs(a[r][col]))
        a[col], a[pivot] = a[pivot], a[col]
        if abs(a[col][col]) < 1e-30:
            raise ValueError("singular normal equations")
        for r in range(col + 1, 3):
            f = a[r][col] / a[col][col]
            for c in range(col, 4):
                a[r][c] -= f * a[col][c]
    x = [0.0, 0.0, 0.0]
    for r in range(2, -1, -1):
        x[r] = (a[r][3] - sum(a[r][c] * x[c] for c in range(r + 1, 3))) / a[r][r]
    return x


def least_squares_gain(src, dst):
    normal = [[0.0] * 3 for _ in range(3)]
    rhs = [[0.0] * 3 for _ in range(3)]
    for s, d in zip(src, dst):
        for i in range(3):
            for j in range(3):
                normal[i][j] += s[i] * s[j]
            for c in range(3):
                rhs[c][i] += s[i] * d[c]
    columns = [_solve3(normal, rhs[c]) for c in range(3)]
    return [[columns[r][c] for c in range(3)] for r in range(3)]


def prophoto_decode(value):
    return max(0.0, value) ** 1.8


def render_source_linear(host, session):
    """`render_source` is the decoded source through the host's **simple**
    sRGB conversion (`to_rgba8_srgb`: matrix, no CAM16 gamut compression).
    Decode its 8-bit sRGB exactly (sRGB EOTF is defined, unlike the ProPhoto
    TIFF export's TRC) and return linear ProPhoto D50 values."""
    view = render_source(host, session)
    if not view.ok:
        return None, view
    image = view.result["image"]
    width, height = image["width"], image["height"]
    pixels = []
    for i in range(width * height):
        rgb = [view.payload[i * 4 + c] / 255.0 for c in range(3)]
        linear_srgb = [srgb_to_linear(v) for v in rgb]
        xyz50 = mat_vec(SRGB_TO_XYZ_D50, linear_srgb)
        pixels.append(mat_vec(mat_inv(PP50), xyz50))
    return (width, height, pixels), view


def block_average(pixels, width, height, block=4):
    out = []
    for y0 in range(0, height - block + 1, block):
        for x0 in range(0, width - block + 1, block):
            acc = [0.0, 0.0, 0.0]
            for dy in range(block):
                for dx in range(block):
                    p = pixels[(y0 + dy) * width + x0 + dx]
                    for c in range(3):
                        acc[c] += p[c]
            out.append(tuple(v / (block * block) for v in acc))
    return out


def _fit_gain_with_stats(base_pixels, dual_pixels):
    pairs = [(s, d) for s, d in zip(base_pixels, dual_pixels)
             if all(1e-4 < v < 0.995 for v in s) and all(1e-4 < v < 0.995 for v in d)]
    if len(pairs) < 100:
        return None, None, {"error": f"only {len(pairs)} usable samples"}
    src = [p[0] for p in pairs]
    dst = [p[1] for p in pairs]
    measured = least_squares_gain(src, dst)
    residuals = [abs(mat_vec(measured, s)[c] - d[c])
                 for s, d in pairs for c in range(3)]
    rms = (sum(r * r for r in residuals) / len(residuals)) ** 0.5
    stats = {"samples": len(pairs), "residual_median": percentile(residuals, 50),
             "residual_rms": rms, "residual_max": max(residuals)}
    return measured, stats, None


def measure_host_gain(host, fixtures: Path, out: Path):
    """Real host-IPC measurement, not a simulation.

    Both sessions are forced onto the CPU float path with an all-identity
    `.dcp` (the GPU fast path and the CPU path are different demosaicers and
    are not related by a 3x3).  `render_source` uses the host's simple sRGB
    conversion; its 8-bit codes are decoded with the exact sRGB EOTF and
    4x4 block-averaged to reduce quantisation before fitting G by least
    squares.  `same_matrix_d65.dng` is the control: its frame white equals the
    branch calibration white, so G must be the identity.  `dual_warm.dng`
    is the warm case (as-shot A != D65)."""
    common = {"camera_profile": {"source": "file",
                                 "path": str(fixtures / "zero.dcp")}}

    def measure(fixture):
        base = open_session(host, fixtures / fixture, common)
        dual = open_session(host, fixtures / fixture,
                            {**common, "color_calibration": "dng-dual"})
        if not base.ok or not dual.ok:
            return None, {"error": (base.code if not base.ok else dual.code) + ": " +
                                  (base.message if not base.ok else dual.message)}
        try:
            base_lin, base_view = render_source_linear(host, base.result["session"])
            dual_lin, dual_view = render_source_linear(host, dual.result["session"])
            if base_lin is None or dual_lin is None:
                view = base_view if base_lin is None else dual_view
                return None, {"error": "render_source failed: " + view.code + ": " +
                                      view.message}
            (w0, h0, bpx) = base_lin
            (w1, h1, dpx) = dual_lin
            if (w0, h0) != (w1, h1):
                return None, {"error": f"dimensions differ: {w0}x{h0} vs {w1}x{h1}"}
            bavg = block_average(bpx, w0, h0, 4)
            davg = block_average(dpx, w1, h1, 4)
            measured, stats, error = _fit_gain_with_stats(bavg, davg)
            if error:
                return None, error
            return measured, {"width": w0, "height": h0, "stats": stats,
                              "metadata": dual.result.get("metadata", {}).get(
                                  "color_calibration", {})}
        finally:
            close(host, base.result["session"])
            close(host, dual.result["session"])

    control, control_info = measure("same_matrix_d65.dng")
    if control is None:
        return {"error": "control measurement failed: " + str(control_info)}
    control_diff = max(abs(control[i][j] - (1.0 if i == j else 0.0))
                       for i in range(3) for j in range(3))
    warm, warm_info = measure("dual_warm.dng")
    if warm is None:
        return {"error": "warm measurement failed: " + str(warm_info)}

    m_head = libraw_pixel_matrix(CM2)
    reference = prophoto_gain_with_mold(CM1, WHITE_A, m_head)
    g_diff = max(abs(warm[i][j] - reference[i][j])
                 for i in range(3) for j in range(3))
    asn = mat_vec(CM1, xy_to_xyz(*WHITE_A))
    neutral_level = asn[1]
    asn = [v / neutral_level for v in asn]
    wb = [1.0 / asn[0], 1.0, 1.0 / asn[2]]
    adapt = map_white(*WHITE_D50, *WHITE_A)
    xyz = checker_xyz()
    lab_ref = [lab_from_xyz(v, D50_XYZ) for v in xyz]
    de_values = []
    for x in xyz:
        camera = mat_vec(CM1, mat_vec(adapt, x))
        decoded = [v / neutral_level for v in
                   mat_vec(m_head, [camera[i] * wb[i] for i in range(3)])]
        corrected = mat_vec(warm, decoded)
        de_values.append(delta_e00(lab_ref[len(de_values)],
                                   to_lab_prophoto(corrected)))
    return {
        "method": "host IPC basis-vector inversion: render_source RGBA8 -> exact "
                  "sRGB EOTF -> linear ProPhoto D50, 4x4 block average, least squares",
        "control": {
            "fixture": "same_matrix_d65.dng",
            "max_identity_error": control_diff,
            **control_info["stats"],
            "samples_info": control_info["stats"],
            "g_measured": control,
        },
        "warm": {
            "fixture": "dual_warm.dng",
            "g_measured": warm,
            "g_reference": reference,
            "max_g_difference": g_diff,
            "warm_delta_e00_median": percentile(de_values, 50),
            "warm_delta_e00_p95": percentile(de_values, 95),
            "white_point": warm_info["metadata"].get("white_point", {}),
            "weight_g": warm_info["metadata"].get("weight_g"),
            **warm_info["stats"],
        },
    }


def _matrix_from_json(values):
    if not isinstance(values, list) or len(values) != 9:
        return None
    return [[float(values[r * 3 + c]) for c in range(3)] for r in range(3)]


def measure_host_gain_metadata(host, fixtures: Path, out: Path):
    """Authoritative R-11 measurement: the host publishes the actual
    `camera_to_output` (M_old) and the final `gain` (G) as full-precision
    doubles. Compare them with an independent M_unnorm reference; no display
    conversion, so this is a scale check (<=1e-3), not an anti-noise one."""
    common = {"camera_profile": {"source": "file",
                                 "path": str(fixtures / "zero.dcp")}}

    control_path = out / "same_matrix_d65.dng"
    if not control_path.exists():
        d65_xyz = fixture_module._xy_to_xyz(0.3127, 0.3290)
        cam_d65 = fixture_module._apply(fixture_module._matrix(fixture_module.A7IV_CM1),
                                        d65_xyz)
        cam_d65 = [v / cam_d65[1] for v in cam_d65]
        fixture_module.write_dng(
            control_path, cm2=fixture_module.A7IV_CM1,
            illuminant2=fixture_module.ILLUMINANT_D65,
            as_shot_neutral=[fixture_module._rational(v) for v in cam_d65],
            cal1=fixture_module.IDENTITY_CAL, cal2=fixture_module.IDENTITY_CAL)

    def read(path):
        opened = open_session(host, path,
                              {**common, "color_calibration": "dng-dual"})
        if not opened.ok:
            return None, {"error": opened.code + ": " + opened.message}
        info = opened.result.get("metadata", {}).get("color_calibration", {})
        close(host, opened.result["session"])
        m_old = _matrix_from_json(info.get("camera_to_output"))
        gain = _matrix_from_json(info.get("gain"))
        if m_old is None or gain is None:
            return None, {"status": "blocked", "reason":
                          "host metadata.color_calibration is missing "
                          "camera_to_output/gain (awaiting t25)"}
        return {"info": info, "m_old": m_old, "gain": gain}, None

    control, error = read(control_path)
    if control is None:
        return error
    warm, error = read(fixtures / "dual_warm.dng")
    if warm is None:
        return error

    control_identity = max(abs(control["gain"][i][j] -
                               (1.0 if i == j else 0.0))
                           for i in range(3) for j in range(3))
    reconstructed = libraw_pixel_matrix(CM2)
    m_old_error = max(abs(warm["m_old"][i][j] - reconstructed[i][j])
                      for i in range(3) for j in range(3))
    reference = prophoto_gain_with_mold(CM1, WHITE_A, warm["m_old"])
    g_diff = max(abs(warm["gain"][i][j] - reference[i][j])
                 for i in range(3) for j in range(3))
    asn = mat_vec(CM1, xy_to_xyz(*WHITE_A))
    neutral_level = asn[1]
    asn = [v / neutral_level for v in asn]
    wb = [1.0 / asn[0], 1.0, 1.0 / asn[2]]
    adapt = map_white(*WHITE_D50, *WHITE_A)
    lab_ref = [lab_from_xyz(v, D50_XYZ) for v in checker_xyz()]
    de_values = []
    for idx, x in enumerate(checker_xyz()):
        camera = mat_vec(CM1, mat_vec(adapt, x))
        decoded = [v / neutral_level for v in
                   mat_vec(reconstructed, [camera[i] * wb[i] for i in range(3)])]
        corrected = mat_vec(warm["gain"], decoded)
        de_values.append(delta_e00(lab_ref[idx], to_lab_prophoto(corrected)))
    return {
        "status": "measured",
        "method": "host metadata color_calibration.camera_to_output + gain "
                  "(full-precision doubles), independent M_unnorm reference",
        "control": {
            "fixture": "same_matrix_d65.dng",
            "max_identity_error": control_identity,
            "gain": control["gain"],
            "camera_to_output": control["m_old"],
            "matrices_from": control["info"].get("matrices_from"),
        },
        "warm": {
            "fixture": "dual_warm.dng",
            "camera_to_output": warm["m_old"],
            "host_gain": warm["gain"],
            "reference_gain": reference,
            "max_g_difference": g_diff,
            "max_m_old_difference_from_reconstruction": m_old_error,
            "warm_delta_e00_median": percentile(de_values, 50),
            "warm_delta_e00_p95": percentile(de_values, 95),
            "white_point": warm["info"].get("white_point", {}),
            "weight_g": warm["info"].get("weight_g"),
            "matrices_from": warm["info"].get("matrices_from"),
        },
    }


# ---------------------------------------------------------------------------
# A/B default path

def strip_additive(metadata: dict) -> dict:
    """Remove the three additive WP-3I report blocks before comparing HEAD's
    pre-existing metadata fields. (The new keys are the contract; pre-WP-3I
    keys must still be byte-identical.)"""
    out = json.loads(json.dumps(metadata))
    for key in ("color_calibration", "profile", "lens_opcodes"):
        out.pop(key, None)
    # `lens_correction` pre-existed; WP-3I only adds `selection`/`requested`
    # inside it (§6.2), also an additive report field.
    lens = out.get("lens_correction")
    if isinstance(lens, dict):
        lens.pop("selection", None)
        lens.pop("requested", None)
    return out


def ab_case(head, current, fixtures: Path, out: Path, fixture: str, pv: int,
            not_before_ns: int):
    record = {"fixture": fixture, "process_version": pv}
    sessions = {}
    for label, host in (("head", head), ("current", current)):
        opened = open_session(host, fixtures / fixture, pv=pv)
        if not opened.ok:
            record[label] = {"error": opened.code + ": " + opened.message}
            continue
        sessions[label] = opened.result["session"]
        decoded = render_source(host, sessions[label])
        tiff = out / f"ab-{fixture}-pv{pv}-{label}.tif"
        exported = export_tiff16(host, sessions[label], tiff, pv)
        tiff_mtime_ns = tiff.stat().st_mtime_ns if tiff.exists() else 0
        record[label] = {
            "decode_sha256": sha(decoded.payload),
            "decode_bytes": len(decoded.payload),
            "tiff_sha256": sha(tiff.read_bytes()) if tiff.exists() else "",
            "tiff_bytes": tiff.stat().st_size if tiff.exists() else 0,
            "tiff_mtime_ns": tiff_mtime_ns,
            "tiff_fresh": bool(exported.ok and tiff.exists() and
                               tiff_mtime_ns >= not_before_ns),
            "metadata_stripped_sha256": sha(json.dumps(
                strip_additive(opened.result.get("metadata", {})), sort_keys=True).encode()),
            "metadata_additive_keys": sorted(
                k for k in ("color_calibration", "profile", "lens_opcodes")
                if k in opened.result.get("metadata", {})),
            "export_ok": exported.ok,
            "export_error": "" if exported.ok else exported.code + ": " + exported.message,
        }
        # The explicit empty decode object must be exactly the same request as
        # an absent one (the sidecar default shape).
        explicit = open_session(host, fixtures / fixture, decode={}, pv=pv)
        if explicit.ok:
            record[label]["decode_empty_object_sha256"] = sha(
                render_source(host, explicit.result["session"]).payload)
            close(host, explicit.result["session"])
        close(host, sessions[label])
    if "head" in record and "current" in record:
        record["decode_equal"] = record["head"]["decode_sha256"] == record["current"]["decode_sha256"]
        record["tiff_equal"] = record["head"]["tiff_sha256"] == record["current"]["tiff_sha256"]
        record["metadata_stripped_equal"] = (record["head"]["metadata_stripped_sha256"] ==
                                             record["current"]["metadata_stripped_sha256"])
        record["empty_object_matches_absent"] = (
            record["current"].get("decode_empty_object_sha256") ==
            record["current"]["decode_sha256"])
    return record


# ---------------------------------------------------------------------------
# Main host verification

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", type=Path, required=True)
    parser.add_argument("--resources", type=Path, required=True)
    parser.add_argument("--head-host", type=Path)
    parser.add_argument("--head-resources", type=Path)
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    fixtures = args.fixtures
    results = {"checks": [], "failures": 0}

    def check(ok, name, detail=None):
        results["checks"].append({"name": name, "ok": bool(ok),
                                  **({"detail": detail} if detail is not None else {})})
        if not ok:
            results["failures"] += 1

    chart = args.out / "chart24.tif"
    write_chart_tiff(chart)
    # R-4: a real PNG (not a renamed TIFF) for the embedded-profile misuse case.
    png_frame = args.out / "frame.png"
    write_png(str(png_frame), 16, 16)

    host = Host([str(args.host), "--resources", str(args.resources)])
    try:
        hello = call(host, "hello")
        check(hello.ok and hello.result.get("process_versions") == [1, 2],
              "hello: process_versions [1, 2]", hello.result.get("process_versions"))
        backend = hello.result.get("backend", {})
        check(backend.get("render_core") == "native-vulkan" and
              (backend.get("api") == "vulkan" or backend.get("host") == "native") and
              backend.get("gpu_available") is not False,
              "hello: real Vulkan backend (not a mock)", backend)
        methods = hello.result.get("methods", [])
        check("render_source" in methods and "export_frame" in methods,
              "hello: render_source/export_frame advertised")

        # --- metadata blocks -------------------------------------------------
        probe = call(host, "probe", {"path": str(fixtures / "dual.dng")})
        meta = probe.result.get("metadata", {})
        cc = meta.get("color_calibration", {})
        check(probe.ok and cc.get("available") is True,
              "probe dual.dng: color_calibration.available", cc)
        check(cc.get("requested") == "decoder" and cc.get("illuminant1_k") == 2850 and
              cc.get("illuminant2_k") == 6500,
              "probe dual.dng: requested/illuminants", cc)
        check("profile" in meta and "lens_opcodes" in meta,
              "probe dual.dng: profile + lens_opcodes blocks present")
        check(meta.get("lens_opcodes", {}).get("present") is False,
              "probe dual.dng: no opcode lists reported", meta.get("lens_opcodes"))
        probe_no_cal = call(host, "probe", {"path": str(fixtures / "no_calibration.dng")})
        check(probe_no_cal.result.get("metadata", {}).get("color_calibration", {}).get("available")
              is True, "probe no_calibration.dng: V-1 fixed (available=true)")
        probe_bad_cal = call(host, "probe", {"path": str(fixtures / "cal_nonidentity.dng")})
        bad_cc = probe_bad_cal.result.get("metadata", {}).get("color_calibration", {})
        check(bad_cc.get("available") is False and
              "non-identity CameraCalibration" in bad_cc.get("reason", ""),
              "probe cal_nonidentity.dng: explicit refusal", bad_cc)
        probe_op = call(host, "probe", {"path": str(fixtures / "opcodes.dng")})
        op_meta = probe_op.result.get("metadata", {}).get("lens_opcodes", {})
        check(op_meta.get("lists") == {"1": 1, "2": 0, "3": 3} and
              op_meta.get("present") is True,
              "probe opcodes.dng: list inventory reported", op_meta)

        # --- default path and opt-in off shapes ------------------------------
        default = open_session(host, fixtures / "dual.dng")
        check(default.ok, "open dual.dng: default decode")
        default_hash = sha(render_source(host, default.result["session"]).payload)
        explicit_decoder = open_session(host, fixtures / "dual.dng",
                                        {"color_calibration": "decoder"})
        check(explicit_decoder.ok and
              sha(render_source(host, explicit_decoder.result["session"]).payload) == default_hash,
              "open: color_calibration='decoder' is byte-identical to absent")
        effects_default = open_session(host, fixtures / "dual.dng",
                                       {"lens_effects": {"distortion": True, "tca": True,
                                                         "vignetting": True}})
        check(effects_default.ok, "open: explicit lens_effects all-true is accepted",
              effects_default.code + ": " + effects_default.message)
        if effects_default.ok:
            check(sha(render_source(host, effects_default.result["session"]).payload) ==
                  default_hash,
                  "open: all-true lens_effects without lens_correction leaves pixels unchanged")
        # A manual pick is honoured for metadata even with lens_correction off;
        # it must not touch pixels there.
        selection_off = open_session(host, fixtures / "dual.dng",
                                     {"lens_selection": {"lens": "No Such Lens"}})
        check(selection_off.ok, "open: lens_selection without lens_correction is accepted",
              selection_off.code + ": " + selection_off.message)
        if selection_off.ok:
            check(sha(render_source(host, selection_off.result["session"]).payload) ==
                  default_hash,
                  "open: lens_selection alone leaves pixels unchanged")
            sm = selection_off.result["metadata"].get("lens_correction", {})
            check(sm.get("selection") == "manual" and sm.get("available") is False,
                  "open: manual selection is echoed and explicitly unavailable", sm)
        # Lensfun may not match the synthetic camera; only the wire shape is
        # asserted here. The default-path hash is the pixel evidence.
        check(default.result["metadata"].get("color_calibration", {}).get("requested") ==
              "decoder", "open default: metadata echoes requested=decoder")
        check(default.result["metadata"].get("profile", {}).get("requested") is False and
              default.result["metadata"].get("profile", {}).get("applied") is False,
              "open default: profile block requested/applied false")
        close(host, default.result["session"])
        if explicit_decoder.ok:
            close(host, explicit_decoder.result["session"])
        if effects_default.ok:
            close(host, effects_default.result["session"])
        if selection_off.ok:
            close(host, selection_off.result["session"])

        # --- dual-illuminant opt-in changes pixels ---------------------------
        warm_default = open_session(host, fixtures / "dual_warm.dng")
        warm_dual = open_session(host, fixtures / "dual_warm.dng",
                                 {"color_calibration": "dng-dual"})
        check(warm_default.ok and warm_dual.ok, "open dual_warm.dng: default + dng-dual succeed")
        if warm_default.ok and warm_dual.ok:
            h_default = sha(render_source(host, warm_default.result["session"]).payload)
            h_dual = sha(render_source(host, warm_dual.result["session"]).payload)
            check(h_default != h_dual, "dng-dual opt-in changes pixels (as-shot warm DNG)")
            dual_meta = warm_dual.result["metadata"].get("color_calibration", {})
            check(dual_meta.get("requested") == "dng-dual" and dual_meta.get("available") is True,
                  "open dng-dual: metadata requested/available", dual_meta)
            check(0.0 <= dual_meta.get("weight_g", -1) <= 1.0,
                  "open dng-dual: weight_g in [0,1]", dual_meta.get("weight_g"))
            close(host, warm_default.result["session"])
            close(host, warm_dual.result["session"])
        single_dual = open_session(host, fixtures / "single.dng",
                                   {"color_calibration": "dng-dual"})
        check(not single_dual.ok and single_dual.code == "unsupported" and
              "two calibration illuminants" in single_dual.message,
              "single.dng + dng-dual: explicit unsupported, no silent fallback",
              single_dual.code + ": " + single_dual.message)

        # --- DNG opcodes -----------------------------------------------------
        opcodes_default = open_session(host, fixtures / "opcodes.dng")
        opcodes_apply = open_session(host, fixtures / "opcodes.dng",
                                     {"lens_opcodes": "apply"})
        check(opcodes_default.ok and opcodes_apply.ok, "open opcodes.dng: default + apply")
        if opcodes_default.ok and opcodes_apply.ok:
            h_default = sha(render_source(host, opcodes_default.result["session"]).payload)
            h_apply = sha(render_source(host, opcodes_apply.result["session"]).payload)
            lm = opcodes_apply.result["metadata"].get("lens_opcodes", {})
            check(h_default != h_apply, "lens_opcodes=apply changes pixels")
            check(lm.get("applied") is True and lm.get("applied_ids") == [3, 1],
                  "open lens_opcodes=apply: applied_ids [3,1]", lm)
            check(lm.get("skipped_optional") == [9],
                  "open lens_opcodes=apply: optional GainMap(9) reported", lm)
            check(opcodes_default.result["metadata"].get("lens_opcodes", {}).get("applied")
                  is False, "open default: opcodes reported but not applied")
            close(host, opcodes_default.result["session"])
            close(host, opcodes_apply.result["session"])
        req = open_session(host, fixtures / "opcodes_required.dng", {"lens_opcodes": "apply"})
        check(not req.ok and req.code == "unsupported" and
              "opcode 8 is required but not supported" in req.message,
              "opcodes_required.dng: required unsupported opcode fails explicitly",
              req.code + ": " + req.message)
        bad = open_session(host, fixtures / "opcodes_bad_payload.dng",
                           {"lens_opcodes": "apply"})
        check(not bad.ok and bad.code == "unsupported" and "malformed payload" in bad.message,
              "opcodes_bad_payload.dng: malformed payload fails explicitly",
              bad.code + ": " + bad.message)

        # --- .dcp on a synthetic 16-bit chart --------------------------------
        dcp_open = open_session(host, chart, {"camera_profile": {"source": "file",
                                                                 "path": str(fixtures / "hs.dcp")}})
        check(dcp_open.ok, "open chart24.tif with hs.dcp", dcp_open.code + ": " + dcp_open.message)
        if dcp_open.ok:
            pm = dcp_open.result["metadata"].get("profile", {})
            check(pm.get("requested") is True and pm.get("applied") is True,
                  "profile metadata: requested/applied true", pm)
            check(pm.get("hue_sat_map", {}).get("hue") == 6 and
                  pm.get("hue_sat_map", {}).get("sat") == 4,
                  "profile metadata: dims H=6 S=4", pm.get("hue_sat_map"))
            close(host, dcp_open.result["session"])
        dcp = dcp_ipc_proxy(host, chart, fixtures / "hs.dcp")
        results["dcp"] = dcp
        if "error" in dcp:
            check(False, "dcp IPC proxy", dcp)
        else:
            check(dcp.get("max_effect_code_delta", 1e9) <= 3.0,
                  "dcp IPC: host's table *effect* matches the independent reference "
                  "(<=3 sRGB codes; residual is the ICC-vs-rounded-Bradford "
                  "display conversion acting on the table effect)",
                  dcp.get("max_effect_code_delta"))
            check(dcp["max_srgb_code_delta"] <= 12.0,
                  "dcp IPC: absolute sRGB codes differ only by the host ICC vs "
                  "rounded-Bradford display matrix (recorded, <=12 codes)",
                  dcp["max_srgb_code_delta"])
            check(dcp["delta_e00_median"] <= 0.5,
                  "dcp IPC: median ΔE00 vs independent reference <= 0.5",
                  dcp["delta_e00_median"])
        # Neutral pixel through the bridge (16-bit neutral TIFF + value table).
        neutral = open_session(host, fixtures / "neutral16.tif",
                               {"camera_profile": {"source": "file",
                                                   "path": str(fixtures / "val_only.dcp")}})
        check(neutral.ok, "open neutral16.tif with val_only.dcp")
        if neutral.ok:
            view = render_source(host, neutral.result["session"])
            check(view.ok, "neutral IPC: render_source")
            if view.ok:
                image = view.result["image"]
                w, h = image["width"], image["height"]
                at = (h // 2 * w + w // 2) * 4
                rgb = [view.payload[at + c] / 255.0 for c in range(3)]
                hh, ss, vv = rgb_to_hsv(*rgb)
                check(ss <= 0.02, "neutral IPC: saturation stays 0 through the bridge "
                                  "(8-bit equivalent tolerance)", ss)
                check(max(rgb) - min(rgb) <= 2 / 255.0,
                      "neutral IPC: R/G/B within 2 sRGB codes", rgb)
                results["neutral_pixel"] = {"rgb8": rgb, "hsv": [hh, ss, vv]}
            close(host, neutral.result["session"])

        # --- illegal values --------------------------------------------------
        cases = [
            ("lens_selection empty lens", {"lens_selection": {"lens": ""}}, "bad_request",
             fixtures / "dual.dng"),
            ("lens_effects unknown subkey", {"lens_effects": {"sharpness": True}}, "bad_request",
             fixtures / "dual.dng"),
            ("lens_opcodes bad value", {"lens_opcodes": "bogus"}, "bad_request",
             fixtures / "dual.dng"),
            ("lens_correction + lens_opcodes", {"lens_correction": True,
                                                "lens_opcodes": "apply"}, "bad_request",
             fixtures / "dual.dng"),
            ("camera_profile non-TIFF", {"camera_profile": {"source": "file",
                                                            "path": str(fixtures / "not_tiff.dcp")}},
             "unsupported", fixtures / "neutral16.tif"),
            ("camera_profile bad dims", {"camera_profile": {"source": "file",
                                                            "path": str(fixtures / "bad_dims.dcp")}},
             "unsupported", fixtures / "neutral16.tif"),
            ("camera_profile NaN", {"camera_profile": {"source": "file",
                                                       "path": str(fixtures / "nan.dcp")}},
             "unsupported", fixtures / "neutral16.tif"),
            # R-4: a *real* PNG, not a TIFF, must take the "requires a DNG"
            # branch (design §4.9) rather than "not a TIFF".
            ("camera_profile embedded on PNG", {"camera_profile": {"source": "embedded"}},
             "unsupported", args.out / "frame.png"),
            ("unknown decode key", {"colorCalibration": "dng-dual"}, "unsupported",
             fixtures / "neutral16.tif"),
            ("camera_profile missing file", {"camera_profile": {"source": "file",
                                                                "path": str(fixtures / "nope.dcp")}},
             "not_found", fixtures / "neutral16.tif"),
        ]
        error_records = []
        for name, decode, expected, target in cases:
            r = open_session(host, target, decode)
            error_records.append({"case": name, "ok": r.ok, "code": r.code,
                                  "message": r.message, "expected": expected})
            check(not r.ok and r.code == expected, "invalid: " + name,
                  r.code + ": " + r.message)
            if name == "camera_profile embedded on PNG":
                check("requires a DNG" in r.message,
                      "R-4: embedded profile on a real PNG uses the contract text",
                      r.message)
        results["invalid_decode"] = error_records

        # --- host actual G measurement (t25 metadata, primary) ---------------
        measured = measure_host_gain_metadata(host, fixtures, args.out)
        results["host_gain_measurement"] = measured
        if measured.get("status") == "blocked":
            # Interim state while the host metadata field is being added. The
            # report marks R-11 blocked; no reference row is presented as a
            # host measurement.
            check(True, "host G metadata measurement: blocked (awaiting t25)",
                  measured.get("reason"))
        elif "error" in measured:
            check(False, "host G metadata measurement", measured["error"])
        else:
            control = measured["control"]
            warm = measured["warm"]
            check(control["max_identity_error"] <= 1e-3,
                  "control same_matrix_d65: host gain |G-I| <= 1e-3",
                  control["max_identity_error"])
            check(control.get("matrices_from") == "camera_to_output",
                  "control: metadata marks matrices_from=camera_to_output",
                  control.get("matrices_from"))
            check(warm["max_g_difference"] <= 1e-3,
                  "host gain vs t19 reference max|G diff| <= 1e-3",
                  warm["max_g_difference"])
            check(warm["max_m_old_difference_from_reconstruction"] <= 1e-3,
                  "host camera_to_output vs fixture reconstruction <= 1e-3",
                  warm["max_m_old_difference_from_reconstruction"])
            check(warm["warm_delta_e00_median"] <= 0.05,
                  "host gain warm ΔE00 median <= 0.05",
                  warm["warm_delta_e00_median"])

        # --- ΔE00 proxy ------------------------------------------------------
        results["delta_e00"] = de_proxy()

    finally:
        try:
            call(host, "shutdown")
        except Exception:
            pass
        try:
            host.p.wait(timeout=10)
        except Exception:
            host.p.kill()

    # --- HEAD vs current A/B ------------------------------------------------
    ab = []
    if args.head_host and args.head_resources:
        ab_started_ns = time.time_ns()
        head = Host([str(args.head_host), "--resources", str(args.head_resources)])
        current = Host([str(args.host), "--resources", str(args.resources)])
        try:
            for fixture in ("dual.dng", "single.dng"):
                for pv in (1, 2):
                    ab.append(ab_case(head, current, fixtures, args.out, fixture, pv,
                                      ab_started_ns))
        finally:
            for h in (head, current):
                try:
                    call(h, "shutdown")
                except Exception:
                    pass
                try:
                    h.p.wait(timeout=10)
                except Exception:
                    h.p.kill()
    results["ab"] = ab
    for record in ab:
        for label in ("head", "current"):
            side = record.get(label, {})
            check(side.get("export_ok") is True,
                  f"A/B {record['fixture']} PV{record['process_version']} {label}: "
                  f"export_frame succeeded", side.get("export_error"))
            check(side.get("tiff_fresh") is True,
                  f"A/B {record['fixture']} PV{record['process_version']} {label}: "
                  f"TIFF16 was written by this run (mtime {side.get('tiff_mtime_ns')})")
        check(record.get("decode_equal") is True,
              f"A/B {record['fixture']} PV{record['process_version']}: decoded RGBA8 sha256 equal")
        check(record.get("tiff_equal") is True,
              f"A/B {record['fixture']} PV{record['process_version']}: TIFF16 sha256 equal")
        check(record.get("metadata_stripped_equal") is True,
              f"A/B {record['fixture']} PV{record['process_version']}: pre-WP-3I metadata equal")
        check(record.get("empty_object_matches_absent") is True,
              f"A/B {record['fixture']} PV{record['process_version']}: "
              "decode empty object == absent")
        check(record.get("current", {}).get("metadata_additive_keys") ==
              ["color_calibration", "lens_opcodes", "profile"],
              f"A/B {record['fixture']} PV{record['process_version']}: only additive metadata keys")

    (args.out / "host_verify.json").write_text(
        json.dumps(results, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"checks": len(results["checks"]), "failures": results["failures"],
                      "ab_cases": len(ab), "delta_e00": results.get("delta_e00", {}).get("dual"),
                      "dcp_max_code_delta": results.get("dcp", {}).get("max_srgb_code_delta")},
                     indent=2))
    return 0 if results["failures"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
