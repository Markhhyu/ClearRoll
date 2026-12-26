"""Differentiable double-precision surrogate. Final scoring uses the original FP32 code."""
from itertools import product

import numpy as np
from scipy import sparse as sp

from raw02k_table import chroma, dense_grid, require, scope
import raw02j_joint as joint

MU = 1.e6
COEFF = np.array([[0., 116., 0.], [500., -500., 0.], [0., 200., -200.]])
DEN = np.array([1., 15., 3.])
UV = np.array([[4., 0., 0.], [0., 9., 0.]])


def rowscale(matrix, factors):
    return matrix.multiply(np.asarray(factors)[:, None]).tocsr()


def project(w, derivative):
    """Column order: all cyan, then magenta, then yellow."""
    return sp.hstack([rowscale(w, x) for x in derivative.T], format="csr")


def dot(a, b):
    return np.einsum("ij,ij->i", a, b)


def norm(rows):
    return np.linalg.norm(rows, axis=1)


class Scanner:
    def __init__(self, e):
        k = e["constants"]
        self.d = k["scan_chd"].reshape(81, 3).astype(float)
        self.b = k["scan_base"].astype(float)
        self.i = k["scan_ixs"].reshape(81, 3).astype(float)
        self.deriv = (-np.log(10.) * self.i[:, :, None] * self.d[:, None, :]).reshape(81, 9)
        require(np.array_equal(k["scan_ep"], [1, 1, 1, 0, 0, 0]), "non-unit scan")

    def trans(self, density):
        return np.exp2(-np.log2(10.)*(density @ self.d.T + self.b))

    def xyz(self, density):
        return np.vstack([self.trans(batch) @ self.i for batch in
                          np.array_split(density, 1+len(density)//4096)]) + 1.e-10

    def differential(self, density):
        t = self.trans(density)
        xyz = t @ self.i + 1.e-10
        require(xyz.min() > 1.e-10, "active clamp")
        return xyz, (t @ self.deriv).reshape(-1, 3, 3)


def appearance(xyz, jac=None):
    ratio = xyz / chroma.WHITE
    f = np.where(ratio > chroma.DELTA**3, np.cbrt(ratio), ratio/(3*chroma.DELTA**2)+4/29)
    lab = f @ COEFF.T
    lab[:, 0] -= 16.
    den = xyz @ DEN
    uv = (xyz @ UV.T)/den[:, None]
    if jac is None:
        return lab, uv
    slope = 1/(3*np.maximum(chroma.DELTA, np.cbrt(ratio))**2*chroma.WHITE)
    dlab = (COEFF*slope[:, None, :]) @ jac
    duv = ((UV-uv[:, :, None]*DEN)/den[:, None, None]) @ jac
    return lab, uv, dlab, duv


class Stencil:
    """Exact trilinear weights for a fixed FP32 q. Keep *all* fixed contributions."""
    def __init__(self, q, old, pool):
        q = np.asarray(q, float).reshape(-1, 3)
        require(q.min() >= 0. and q.max() <= 64., "q")
        index = np.full(old.shape[:3], -1, np.int32)
        index[tuple(pool.T)] = np.arange(len(pool))
        cell = np.minimum(63, np.floor(q).astype(np.int32))
        frac = q-cell
        self.h = np.zeros_like(q)
        rows, cols, vals = [], [], []
        for bits in chroma.BITS:
            v = tuple((cell + bits).T)
            w = np.prod(np.where(bits, frac, 1.-frac), axis=1)
            self.h += w[:, None]*old[v]
            i = index[v]
            chosen = np.flatnonzero((i >= 0) & (w > 0))
            rows.append(chosen)
            cols.append(i[chosen])
            vals.append(w[chosen])
        self.w = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
                               shape=(len(q), len(pool)))

    def eval(self, x):
        return self.h + self.w @ x


def local_points(k):
    cells = np.array([c for c in product(range(13), repeat=3) if max(c)-min(c) <= 1], "f")
    frac = np.array(list(product([.25, .5, .75], repeat=3)), "f")
    q = (cells[:, None] + frac).reshape(-1, 3)
    p = q/(64*k["inv_span"]) + k["lo"]
    a, b = scope._grid(p, k), scope._grid(p + .005, k)
    require(len(a) == 2295 and np.array_equal(np.floor(a), np.floor(b)), "local")
    return a, b


def median_weights(y):
    order = np.argsort(y.reshape(15, 36), axis=1, kind="stable")[:, 17:19]
    cols = (order + np.arange(15)[:, None]*36).ravel()
    return sp.csr_matrix((np.full(30, .5), (np.repeat(np.arange(15), 2), cols)), shape=(15, 540))


class Observations:
    """Build one set of operators on both ends of every brightness constraint."""
    def __init__(self, e, pool):
        k = e["constants"]
        old = e["old"]
        curves, _, trajectory = joint.curve_specs(e)
        self.pool = pool
        self.density = old[tuple(pool.T)].astype(float)
        self.scanner = Scanner(e)
        groups = [(mode, g) for mode in "rkl" for g in range(-8, -3)]
        paired = [e["grids"][mode, f"gray_{g}"] for mode, g in groups]
        gray = np.vstack([trajectory[tag] for tag in groups])
        replay = scope.sample(np.vstack([a["trace_positive"] for a in paired]), k, old)["q"]
        trace = np.vstack([a["trace_q"] for a in paired])
        self.target = np.array([np.median(a["optical"][:, 1].astype(float)) for a in paired])*MU
        require(gray.shape == (540, 3), "patches")
        self.restart = []
        original = Stencil(gray, old, pool)
        for repeat in (replay, trace):
            second = Stencil(repeat, old, pool)
            self.restart.append(((original.h-second.h)*MU, (original.w-second.w)*MU))
        self.anchors = Stencil(np.vstack([np.zeros((1, 3)), gray, replay]), old, pool)
        self.old_y = self.gray(self.scanner.xyz(self.anchors.h)[:, 1]*MU)[0]
        self.local = Stencil(np.vstack(local_points(k)), old, pool)
        self.lines = Stencil(np.vstack([c["q"] for c in curves]), old, pool)
        self.spans = []
        offset = 0
        for c in curves:
            length = len(c["q"])
            self.spans.append((offset, offset+length, c["kind"]))
            offset += length
        require(offset == 2*449 + 2193 + 3*4097, "curve count")
        self.dense = Stencil(dense_grid(pool), old, pool)
        self.old_lab, self.old_uv = appearance(self.scanner.xyz(self.dense.h))
        self.old_c = norm(self.old_lab[:, 1:])
        require(self.old_c.max() < 3., "baseline high samples")
        self.orig_xyz = self.scanner.xyz(self.density)
        self.ab = appearance(self.orig_xyz)[0][:, 1:]

    @staticmethod
    def gray(y):
        return np.vstack([median_weights(z) @ z for z in (y[1:541], y[541:])])

    def y(self, stencil, x):
        xyz, deriv = self.scanner.differential(stencil.eval(x))
        return xyz[:, 1]*MU, project(stencil.w, deriv[:, 1]*MU)

    def anchor_rows(self, x):
        y, jac = self.y(self.anchors, x)
        for part in (slice(1, 541), slice(541, None)):
            w = median_weights(y[part])
            yield np.r_[y[0], w @ y[part]], sp.vstack([jac[:1], w @ jac[part]], format="csr")

    def chromaticity(self, x):
        lab, uv = appearance(self.scanner.xyz(self.dense.eval(x)))
        c = norm(lab[:, 1:])
        de = norm(lab-self.old_lab)
        duv = norm(uv-self.old_uv)
        # Use an overlap band to cover differences between double and FP32 binning.
        low = self.old_c < 1.501
        mid = self.old_c >= 1.499
        direction = self.old_lab[:, 1:] / np.maximum(self.old_c[:, None], 1.e-12)
        along = dot(lab[:, 1:], direction)
        across = dot(lab[:, 1:], direction[:, ::-1]*[-1., 1.])
        ratio = along[mid]/self.old_c[mid]
        hue = np.degrees(np.arctan2(abs(across[mid]), along[mid]))
        # Separate cuts for the worst points of each constraint. Selecting only
        # a global maximum can hide e.g. a small uv violation behind Lab errors.
        checks = [np.where(low, de-2.47, -1.), c-np.where(low, 2.17, 2.96),
                  duv-.0146, np.where(mid, .813*self.old_c-along, -1.),
                  np.where(mid, abs(across)-np.tan(np.deg2rad(24.))*along, -1.)]
        cuts = []
        for values in checks:
            ids = np.flatnonzero(values > 0.)
            cuts.extend(ids[np.argsort(-values[ids], kind="stable")[:48]].tolist())
        good = (de[low].max() <= 2.49 and c[low].max() <= 2.19 and duv.max() <= .0149 and
                ratio.min() >= .803 and hue.max() <= 24.8 and c.max() <= 2.99)
        return bool(good), cuts, dict(de=float(de[low].max()), c=float(c[low].max()),
                                     uv=float(duv.max()), projection=float(ratio.min()),
                                     hue=float(hue.max()), max_chroma=float(c.max()))
