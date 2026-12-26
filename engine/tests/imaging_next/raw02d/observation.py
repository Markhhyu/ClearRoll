"""Native Default observations. Does not register, correct or subtract images."""
import numpy as np

from diagnostics import luma
from compare import rgb


def distribution(image):
    """Code-space statistics only, including sources without a verified ICC."""
    rgb(image, np.uint16)
    y = luma(image)
    peak = image.max(axis=2)
    return dict(pixels=int(y.size), black=int(np.count_nonzero(peak == 0)),
                clipped=int(np.count_nonzero(peak == 65535)),
                white=int(np.count_nonzero(image.min(axis=2) == 65535)),
                quantiles=np.percentile(y, [1, 5, 25, 50, 75, 95, 99]).tolist(),
                levels=[int(np.count_nonzero(np.bincount(c.ravel())))
                        for c in image.transpose(2, 0, 1)])


def _corr(a, b):
    u, v = a - a.mean(), b - b.mean()
    denom = np.sqrt((u * u).sum() * (v * v).sum())
    return float((u * v).sum() / denom) if denom else 0.


def geometry(reference, image):
    """Sample native pixels around common centre. No resampling or alignment.

    Use broad luminance structure for upright support. Probe the 3x3 field
    separately with signed horizontal/vertical differences at two scales.
    These displacements are diagnostics only, even with high correlation.
    """
    for a in (reference, image):
        rgb(a, np.uint16)
    h, w = image.shape[:2]
    dh, dw = reference.shape[0] - h, reference.shape[1] - w
    if min(dh, dw) < 0 or min(h, w) < 384 or dh % 2 or dw % 2:
        raise ValueError("unsupported fields")
    cy, cx = dh // 2, dw // 2
    y, x = np.mgrid[0:h:max(1, h // 160), 0:w:max(1, w // 160)]
    target = luma(reference[y + cy, x + cx])
    aligned = _corr(target, luma(image[y, x]))
    reverse = max(_corr(target, luma(np.flip(image, axis)[y, x]))
                  for axis in (0, 1, (0, 1)))
    cells = []
    for i in range(3):
        for j in range(3):
            y, x = np.mgrid[h*i//3+44:h*(i+1)//3-44:max(1, h//96),
                            w*j//3+44:w*(j+1)//3-44:max(1, w//96)]

            def edge(a, dy, dx, radius):
                v, u = y + dy, x + dx
                # Signed green differences provide a geometry proxy only.
                samples = a[..., 1]
                return np.stack((samples[v + radius, u].astype(float) - samples[v - radius, u],
                                 samples[v, u + radius].astype(float) - samples[v, u - radius]))

            dy = dx = 0
            for radius, reach, step in ((6, 32, 4), (2, 4, 1)):
                a = edge(reference, cy, cx, radius)
                scores = [(_corr(a, edge(image, v, u, radius)), v, u)
                          for v in range(dy - reach, dy + reach + 1, step)
                          for u in range(dx - reach, dx + reach + 1, step)]
                score, dy, dx = max(scores)
            cells.append(dict(dx=dx, dy=dy, score=score,
                              supported=score >= .25 and max(abs(dx), abs(dy)) < 32))
    return dict(same_size=not (dh or dw), upright_support=aligned > max(.5, reverse + .05),
                correlation=aligned, reverse=reverse, cells=cells, pixel_comparison=False)
