"""Isolated B/E EXR sizes. The older two-tier contract stays unchanged."""
from math import prod
from unittest.mock import patch

from ladder import check


def exact(dims, count, maximum, outliers, *, finite, linear, uncached,
          sameRecipe, isolated, orientation, icc):
    check(dims in ((6400, 3072), (6563, 3072)), "tier")
    check(all(v is True for v in (finite, linear, uncached, sameRecipe, isolated,
                                  orientation, icc)), "prerequisites")
    check(type(count) is int and count == 3 * prod(dims), "word count")
    check(type(maximum) in (int, float) and maximum == 0 and
          type(outliers) is int and outliers == 0, "linear parity")
    return True


def compare(paths, dims, captures):
    import capture25
    with patch.object(capture25.exr09, "quality_fp32", exact):
        return capture25.identical(paths, dims, captures)
