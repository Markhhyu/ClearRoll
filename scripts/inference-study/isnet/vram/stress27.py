"""Reserve for an observed underprediction. Never relax a measurement bound."""
from math import prod
import paths27 as p
from ladder import check


def floor_for(next_estimate, previous, measured):
    p.vector(next_estimate["safety"])
    errors = p.misses(measured, previous["safety"])
    check(errors, "no shortfall")
    source, dest = prod(previous["dims"]), prod(next_estimate["dims"])
    check(source > 0 and dest > 0, "geometry")
    upper = max(max(measured[k], (measured[k] * dest + source - 1) // source,
                    next_estimate["safety"][k] + errors.get(k, 0)) for k in p.FIELDS)
    return max(4776, next_estimate["floor"], 1792 + (upper + p.M - 1) // p.M)
