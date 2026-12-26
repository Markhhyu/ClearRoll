"""Disentangle the three K flags on complete, previously registered batches.

No images, coordinates or identifiers are exported. The caller is responsible
for pinning each capture and cross-checking the original position/channel masks.
"""
from itertools import permutations, product
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import raw02l_replay as r
from raw02h_replay import interpolate
from synthetic_grid import require


def log_response(a, constants):
    """Replay the original FP32 epilogue in the same shape and column order."""
    ep = constants["ep"]
    cols = []
    for i in range(3):
        x = np.maximum(a[:, i]*ep[i]+ep[i+3], np.float32(0))+np.float32(1e-10)
        cols.append(np.log(x)/np.log(np.float32(10)))
    return np.stack(cols, axis=1)


def axis_effect(cpu, gpu, volume):
    """Mean over the six orders of replacing q axes on a trilinear FP64 surface.

    Returns one signed change per axis and output channel. Endpoints can span
    cells. This is a finite displacement, not a fitted slope or a derivative.
    """
    cache = {bits: r._paper64(np.where(bits, cpu, gpu), volume)
             for bits in product((0, 1), repeat=3)}
    out = np.zeros((len(cpu), 3, 3))
    for order in permutations(range(3)):
        key = [0, 0, 0]
        for axis in order:
            before = cache[tuple(key)]
            key[axis] = 1
            out[:, axis] += (cache[tuple(key)]-before)/6
    net = cache[(1, 1, 1)]-cache[(0, 0, 0)]
    require(np.allclose(out.sum(axis=1), net, rtol=0, atol=1e-14), "axis closure")
    return out, net


def transition(old, new, base, selected):
    """Compare H/K from the same restart, also retaining fixed original H."""
    h, k = (abs(v) > r.STRICT for v in (old, new))
    orig_h = (abs(base) > r.STRICT).any(1)
    hf, kf = h.any(1), k.any(1)
    return dict(points=r._counts(r._pairs(hf, kf)), channels=r._counts(r._pairs(h, k)),
                new_vs_original_H=int((kf & ~orig_h).sum()),
                K_still_over_at_original_new=int((kf & selected).sum()),
                max_H=r._peak(old), max_K=r._peak(new))


def audit(x, observations, tables, constants):
    """Require the caller's complete decomposition; attribute all original new points."""
    added = x["strict"]["introduced"]
    ix = np.flatnonzero(added)
    h = observations["H"]
    points = [dict(same_cell=bool(x["same_cell"][i]),
                   same_cell_to_positive=bool(x["same_recovery_cell"][i]),
                   same_cell_positive_to_q=bool(x["same_positive_cell"][i]),
                   active={s: bool(v[i]) for s, v in x["active"].items()},
                   upstream_signed={s: v[i].tolist() for s, v in x["upstream"].items()},
                   q_difference_to_positive=x["recovery_q_error"][i].tolist(),
                   q_difference_positive_to_q=x["restart_q_error"][i].tolist()) for i in ix]
    restarts, steps = {}, {}
    summary = {}
    for t in "HK":
        obs = observations[t]
        require(r._same(obs["paper"], obs["trace_paper"]), "observer output")
        for name in ("negative", "a", "v", "positive", "q"):
            require(r._same(h[name], obs[name]), "paired stage "+name)
        volume = tables[t]
        cpu = r.replay(obs["negative"], constants, volume)
        require(r._same(log_response(cpu["a"], constants), cpu["v"]) and
                r._same(interpolate(cpu["v"], constants), cpu["positive"]), "upstream order")
        p = x[t]["paper"]
        require(r._same(p["total"], r._minus(cpu["paper"], obs["paper"])), "full chain")
        series = dict(N=p["total"])
        for key, v in (("A", log_response(obs["a"], constants)), ("V", obs["v"])):
            y = r.sample(interpolate(v, constants), constants, volume)
            series[key] = r._minus(y["paper"], obs["paper"])
        series.update(P=p["from_positive"], Q=p["from_q"], D=p["trace"])
        restarts[t] = series
        steps[t] = dict(integral=series["N"]-series["A"], log_response=series["A"]-series["V"],
                        curve=series["V"]-series["P"], coordinate=p["coordinate"],
                        sampler=p["sampler"], observer=p["trace"])
        require(np.array_equal(sum(steps[t].values()), p["total"]), "stage closure")
        axis, shift = axis_effect(cpu["q"][ix], obs["q"][ix], volume)
        host = r._minus(cpu["paper"][ix], r._paper64(cpu["q"][ix], volume))
        require(np.allclose(host+shift+p["fp64_minus_trace"][ix], p["total"][ix],
                            rtol=0, atol=1e-14), "exact-coordinate closure")
        summary[t] = dict(max_abs_steps={key: r._peak(v) for key, v in steps[t].items()},
                          over_hard={key: int((abs(v) > r.PAPER).any(1).sum())
                                     for key, v in {**steps[t], **series}.items()})
        for j, i in enumerate(ix):
            points[j][t] = dict(
                residual={key: v[i].tolist() for key, v in series.items()},
                stages={key: v[i].tolist() for key, v in steps[t].items()},
                cpu_fp32_minus_exact_at_cpu_q=host[j].tolist(),
                exact_shift_by_input_axis=axis[j].tolist(), exact_shift=shift[j].tolist(),
                exact_at_gpu_q_minus_device=p["fp64_minus_trace"][i].tolist(),
                xyz_minus_device=x[t]["xyz"]["total"][i].tolist())
    delta = restarts["K"]["N"]-restarts["H"]["N"]
    diff = sum(steps["K"][s]-steps["H"][s] for s in steps["H"])
    require(np.array_equal(delta, diff), "K minus H closure")
    summary["interventions"] = {key: transition(restarts["H"][key], restarts["K"][key],
                                                restarts["H"]["N"], added) for key in restarts["H"]}
    summary["introduced"] = points
    summary["max_pair_closure_error"] = r._peak(delta-diff)
    return summary
