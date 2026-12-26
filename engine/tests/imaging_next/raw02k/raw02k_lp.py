"""RAW-02K. Linearize the coupled problem, not a collection of per-corner repairs."""
import numpy as np
from scipy import sparse as sp
from scipy.optimize import linprog

from raw02k_model import MU, appearance, dot, norm, project, rowscale

SPAN = np.array([[500., 1350., 50.], [1250., 2200., 100.], [250., 700., 30.]])
EXCEPTIONS = {5, 10, 11, 13}  # k/-8 and l/-8,-7,-5


class Program:
    """All hard model rows share one phase-I penalty to keep early steps defined.

    Unknowns are changes from x, one L-infinity epigraph per vertex, L1
    residuals for the original color and optical gray, then a common slack.
    Solver success and the slack are never used as a release criterion.
    """
    def __init__(self, obs, x):
        self.n = len(x)
        self.x = x
        self.hard = []
        self.soft = []
        self.weights = 1. + .2*(obs.pool.max(axis=1) >= 9)

    def ge(self, jac, value, unit=1.):
        # Require value + jac @ step >= 0. Units define phase-I scaling only.
        self.hard.append((jac.tocsr(), np.asarray(value).reshape(-1), unit))

    def match(self, jac, error, cost):
        self.soft.append((jac.tocsr(), np.asarray(error).reshape(-1), cost))

    def solve(self, radius, seconds, method):
        n = self.n
        x = self.x.T.ravel()
        eye = sp.eye(3*n, format="csr")
        groups = sp.vstack([sp.eye(n)]*3)
        h = sp.vstack([a for a, v, cost in self.hard], format="csr")
        b = np.concatenate([v for a, v, cost in self.hard])
        units = np.concatenate([np.full(v.shape, cost) for a, v, cost in self.hard])
        s = sp.vstack([a for a, v, cost in self.soft], format="csr")
        f = np.concatenate([v for a, v, cost in self.soft])
        weights = np.concatenate([np.full(v.shape, cost) for a, v, cost in self.soft])
        aux = sp.eye(len(f))
        mat = sp.bmat([[-h, None, None, sp.csr_matrix(-units[:, None])],
                       [eye, -groups, None, None], [-eye, -groups, None, None],
                       [s, None, -aux, None], [-s, None, -aux, None]], format="csr")
        rhs = np.r_[b, -x, x, -f, f]
        c = np.r_[np.zeros(3*n), self.weights, weights, 1.e4]
        bounds = np.zeros((len(c), 2))
        bounds[:, 1] = np.inf
        bounds[:3*n, 0] = np.maximum(-radius, -.44999-x)
        bounds[:3*n, 1] = np.minimum(radius, .44999-x)
        mat.eliminate_zeros()
        result = linprog(c, A_ub=mat, b_ub=rhs, bounds=bounds, method=method,
                         options={"time_limit": seconds, "maxiter": 50000,
                                  "primal_feasibility_tolerance": 1.e-8,
                                  "dual_feasibility_tolerance": 1.e-8})
        return result, mat.shape[0]


def difference(lp, y, jac, a, b, minimum):
    """Y_b >= Y_a + t, in log space to condition multi-stop adjustments."""
    first, last = y[a] + minimum, y[b]
    lp.ge(rowscale(jac[b], 5000/last) - rowscale(jac[a], 5000/first),
          5000*np.log(last/first))


def add_anchors(lp, obs, x):
    for arm, (y, jac) in enumerate(obs.anchor_rows(x)):
        limits = np.array([147., 396., 396., 396.])
        idx = np.array([0, 1, 6, 11])
        # Anchor 0 is the true LUT origin and has its own H reference.
        orig = np.r_[obs.orig_xyz[0, 1]*MU, obs.old_y[::5]]
        for sign in (1, -1):
            lp.ge(sign*jac[idx], limits + sign*(y[idx]-orig))
        starts = np.arange(1, 16, 5)
        for j in range(4):
            difference(lp, y, jac, starts+j, starts+j+1, 1.65)
        difference(lp, y, jac, starts, starts+4, SPAN[:, 0]+4.)
        difference(lp, y, jac, starts+4, starts, -SPAN[:, 1]+4.)
        difference(lp, y, jac, starts+1, starts+3, SPAN[:, 2]+3.)
        if arm == 0:
            lp.match(rowscale(jac[1:], 5000/y[1:]), 5000*np.log(y[1:]/obs.target), .018)
    # CMY error is linear in the optimized densities for fixed coordinates.
    limit = np.repeat([8.5 if i in EXCEPTIONS else 1.23 for i in range(15)], 36)
    for h, w in obs.restart:
        res = h + w @ x
        nonzero = np.flatnonzero(np.diff(w.indptr))
        jac = sp.block_diag([w[nonzero]]*3, format="csr")
        for sign in (1, -1):
            lp.ge(sign*jac, np.tile(limit[nonzero], 3) + sign*res[nonzero].T.ravel(), .10)


def search_lines(obs, y, active):
    """Accumulate violated prefix pairs, including troughs followed by recovery."""
    worst = {"step": 0., "prefix": 0.}
    for left, right, kind in obs.spans:
        vals = y[left:right]
        idx = np.arange(len(vals))
        peaks = np.maximum.accumulate(np.where(vals == np.maximum.accumulate(vals), idx, 0))
        offset = kind == "offset"
        target = 7.5 if offset else 1.1
        fall = vals[peaks]-vals
        # One maximum per interval avoids thousands of nearly identical cuts.
        for block in np.array_split(idx, 32):
            i = block[fall[block].argmax()]
            if fall[i] > target:
                active.add((left+int(peaks[i]), left+int(i), -target))
        dy = np.diff(vals)
        if kind == "trajectory":
            for i in np.flatnonzero(dy < -.65):
                active.add((left+int(i), left+int(i)+1, -.65))
        worst["step"] = max(worst["step"], float(-dy.min())/(5. if offset else 1.))
        worst["prefix"] = max(worst["prefix"], float(fall.max())/(10. if offset else 2.))
    return worst


def add_lines(lp, obs, x, active):
    y, jac = obs.y(obs.local, x)
    first = np.arange(2295)
    difference(lp, y, jac, first, first+2295, -4.3)
    y, jac = obs.y(obs.lines, x)
    for left, right, kind in obs.spans:
        step = 16 if kind == "trajectory" else 1
        low = -3.8 if kind == "offset" else -.55
        a = np.arange(left, right-step, step)
        difference(lp, y, jac, a, a+step, low)
    if active:
        a, b, low = map(np.asarray, zip(*sorted(active)))
        difference(lp, y, jac, a, b, low)


def add_color_objective(lp, obs, x):
    """Prefer nearly constant opponent chroma, with partial brightness tracking."""
    xyz, derivative = obs.scanner.differential(obs.density+x)
    lab, _, grad, _ = appearance(xyz, derivative)
    influence = sp.eye(len(x), format="csr")
    ratio = xyz[:, 1]/obs.orig_xyz[:, 1]
    for j in range(2):
        shift = .27*obs.ab[:, j]
        error = lab[:, j+1] - obs.ab[:, j] - shift*(ratio-1)
        dt = grad[:, j+1] - (shift/obs.orig_xyz[:, 1])[:, None]*derivative[:, 1]
        lp.match(project(influence, dt), error, .55)


def add_color_cuts(lp, obs, x, active):
    if not active:
        return
    idx = np.array(sorted(active))
    w = obs.dense.w[idx]
    xyz, jac = obs.scanner.differential(obs.dense.h[idx] + w @ x)
    lab, uv, dlab, duv = appearance(xyz, jac)
    low = obs.old_c[idx] < 1.501
    mid = obs.old_c[idx] >= 1.499

    def cap(value, d, bound, keep, unit=.015):
        mag = norm(value)
        use = keep & (mag > 1.e-8)
        if not use.any():
            return
        j = -np.einsum("ij,ijk->ik", value[use]/mag[use, None], d[use])
        lp.ge(project(w[use], j), np.broadcast_to(bound, mag.shape)[use] - mag[use], unit)

    full = np.ones(len(idx), bool)
    cap(lab-obs.old_lab[idx], dlab, 2.465, low)
    cap(uv-obs.old_uv[idx], duv, .0145, full, .0001)
    cap(lab[:, 1:], dlab[:, 1:], np.where(low, 2.16, 2.95), full)
    if mid.any():
        c = obs.old_c[idx[mid]]
        direction = obs.old_lab[idx[mid], 1:] / c[:, None]
        orthogonal = direction[:, ::-1]*[-1., 1.]
        for normal, rhs in ((direction, .815*c),
                            (np.tan(np.deg2rad(23.5))*direction+orthogonal, 0.),
                            (np.tan(np.deg2rad(23.5))*direction-orthogonal, 0.)):
            j = np.einsum("ij,ijk->ik", normal, dlab[mid, 1:])
            lp.ge(project(w[mid], j), dot(lab[mid, 1:], normal)-rhs, .015)


def linearize(obs, x, lines, color):
    lp = Program(obs, x)
    add_anchors(lp, obs, x)
    add_lines(lp, obs, x, lines)
    add_color_objective(lp, obs, x)
    add_color_cuts(lp, obs, x, color)
    return lp
