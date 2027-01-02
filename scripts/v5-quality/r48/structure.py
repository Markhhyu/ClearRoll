"""R-48S. Spatial third moment and cross-stage nonlinear prediction, offline only."""
from dataclasses import dataclass

import numpy as np

from analysis import Y, spatial
from capture import require


def check(v):
    require(v.ndim == 3 and v.shape[-1] == 6 and np.isfinite(v).all(), "paired planes")


def rms(v):
    return float(np.sqrt(np.mean(np.square(v))))


def signature(rgb):
    """One-point skew and a signed third-order interaction with four neighbours."""
    scale = rgb.std(axis=(0, 1))
    require((scale > 0).all(), "constant channel")
    z = (rgb-rgb.mean(axis=(0, 1)))/scale
    neighbours = sum(np.roll(z, step, axis) for axis in (0, 1) for step in (-1, 1))/4
    return rms(((z*z-1)*neighbours).mean((0, 1))), rms((z**3).mean((0, 1)))


def design(x):
    return np.column_stack([np.ones(len(x)), x] +
                           [x[:, i]*x[:, j] for i in range(3) for j in range(i, 3)])


@dataclass(frozen=True)
class Model:
    center: np.ndarray
    scale: np.ndarray
    affine: np.ndarray
    quadratic: np.ndarray

    @classmethod
    def train(cls, v):
        check(v)
        a = v.reshape(-1, 6)
        mu, scale = a.mean(0), a.std(0)
        require((scale > 0).all(), "constant training signal")
        z = (a-mu)/scale
        d = design(z[:, :3])

        def fit(x):
            coeff, _, rank, singular = np.linalg.lstsq(x, z[:, 3:], rcond=None)
            require(rank == x.shape[1] and singular[0] < 1e4*singular[-1], "ill-conditioned")
            return coeff
        return cls(mu, scale, fit(d[:, :4]), fit(d))

    def score(self, v):
        check(v)
        z = (v.reshape(-1, 6)-self.center)/self.scale
        d, target = design(z[:, :3]), z[:, 3:]
        total = np.square(target-target.mean(0)).sum()
        lin = np.square(target-d[:, :4] @ self.affine).sum()
        quad = np.square(target-d @ self.quadratic).sum()
        require(total > 0 and lin > 1e-6*total and np.isfinite([total, lin, quad]).all(),
                "uninformative affine residual")
        s, skew = signature(v[..., 3:])
        return dict(s=s, skew=skew, q=float(1-quad/lin),
                    affine_ratio=float(lin/total), quadratic_ratio=float(quad/total))


def spectrum_diagnostics(original, candidate):
    """Check the full complex Gram matrix at EVERY frequency, not a radial average."""
    check(original)
    check(candidate)
    require(original.shape == candidate.shape and
            np.max(abs(original.mean((0, 1))-candidate.mean((0, 1)))) <= 1e-10, "shape/DC")
    a, b = (np.fft.fft2(v, axes=(0, 1)) for v in (original, candidate))
    # The lower triangle is the conjugate of the upper triangle.
    worst = 0.
    for i in range(6):
        for j in range(i, 6):
            ref, alt = a[..., i]*a[..., j].conj(), b[..., i]*b[..., j].conj()
            worst = max(worst, float(np.max(abs(alt-ref)/(1e-10 + 1e-10*abs(ref)))))
    require(worst <= 1, "joint power or cross spectrum")
    x, y = (v[..., 3:] @ Y for v in (original, candidate))
    rho = float(np.corrcoef(x.ravel(), y.ravel())[0, 1])
    require(np.isfinite(rho), "invalid correlation")
    return dict(spectral_error_fraction=worst, correlation=rho)


def spectrum_pair(original, candidate):
    info = spectrum_diagnostics(original, candidate)
    require(abs(info["correlation"]) < .1, "trivial rotation")
    return info


def legacy(v):
    rgb = v[..., 3:]
    return spatial(np.dstack((rgb, rgb @ Y)))


def shuffle(v, j):
    order = np.random.default_rng(480900+j).permutation(v.shape[0]*v.shape[1])
    return v.reshape(-1, 6)[order].reshape(v.shape)


def offset(v):
    result = v.copy()
    result[..., 3:] = np.roll(v[..., 3:], 47, axis=1)
    return result
