"""Attribution checks with fixed identities and FP32 inputs, no extra host runs."""
import numpy as np

from raw02h_evidence import scan
import raw02h_replay as replay


def deviations(gpu, cpu, constants, lut, selection):
    """Hold upstream stages fixed to localize coordinate disagreement."""
    g = {key: val[selection] for key, val in gpu.items()}
    c = {key: val[selection] for key, val in cpu.items()}
    ep = constants["ep"]
    v = (np.log(np.maximum(g["a"] * ep[:3] + ep[3:], 0) + np.float32(1e-10))
         / np.log(np.float32(10)))
    p_from_v = replay.interpolate(g["v"], constants)
    p_from_a = replay.interpolate(v, constants)
    q_from_v = replay.sample(p_from_v, constants, lut)["q"]
    q_from_a = replay.sample(p_from_a, constants, lut)["q"]
    q_from_p = replay.sample(g["positive"], constants, lut)["q"]
    diff = np.abs(c["q"].astype(float) - g["q"].astype(float))
    changed = diff > 1e-5
    i, ch = map(int, np.unravel_index(diff.argmax(), diff.shape))
    pos = int(np.flatnonzero(selection)[i])
    digests = replay.stage_residuals(c, g, ["a", "v", "positive", "raw", "q", "paper", "xyz"])
    return dict(q_status="FAIL" if changed.any() else "PASS",
                q_failed_channels=int(changed.sum()), q_failed_points=int(changed.any(axis=1).sum()),
                q_max_x=8+16*(pos % 48), q_max_y=8+16*(pos // 48), q_max_channel=ch,
                **{"worst_cpu_" + key: c[key][i, ch].item() for key in ("a", "v", "positive", "q")},
                **{"worst_trace_" + key: g[key][i, ch].item() for key in ("a", "v", "positive", "q")},
                **{"worst_from_" + key: val[i, ch].item()
                   for key, val in (("a", q_from_a), ("v", q_from_v), ("positive", q_from_p))},
                **{"q_max_from_" + key: float(np.max(abs(val-g["q"])))
                   for key, val in (("a", q_from_a), ("v", q_from_v), ("positive", q_from_p))},
                **{"avg_" + key: rec["mean_abs"] for key, rec in digests.items()})


def section(constants, lut):
    """Separate lattice samples from the two continuous diagonals near black.

    Walk the first four cells at 1/16 of a first-axis step. For equal positive
    the other two coordinates advance per their own domain, not in lockstep.
    """
    step = np.arange(65, dtype=np.float32) / 16
    lo, inv = constants["lo"], constants["inv_span"]
    positive = lo[0] + step / (64 * inv[0])
    eq = replay.sample(np.repeat(positive[:, None], 3, axis=1), constants, lut)
    # Identity-domain diagnostic uses exact grid units, avoiding a lossy
    # round-trip back through three different log-positive domains.
    grid = replay.sample(np.repeat(step[:, None], 3, axis=1),
                         {"lo": np.zeros(3, "f"), "inv_span": np.full(3, 1/64, "f")}, lut)
    y_eq = scan(eq["paper"], constants)[:, 1]
    y_grid = scan(grid["paper"], constants)[:, 1]
    for i, q in enumerate(step):
        yield dict(index=float(q), index_y=float(y_grid[i]), equal_positive=float(positive[i]),
                   equal_q0=float(eq["q"][i, 0]), equal_q1=float(eq["q"][i, 1]),
                   equal_q2=float(eq["q"][i, 2]), equal_y=float(y_eq[i]))
