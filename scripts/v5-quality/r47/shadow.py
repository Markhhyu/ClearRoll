"""Two whole-frame shadow candidates and their rejection rules. No engine edits."""
import numpy as np

from shadow_chart import DARK, TEXTURE, NOISE, PADS, phase, region

Y = np.array([.2126, .7152, .0722])
LIMIT = 257
CAP = 32.
WHITE = .90
KNEE = .30


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def encode(x):
    return np.where(x <= .0031308, 12.92*x, 1.055*x**(1/2.4) - .055)


def codes(linear):
    require(np.isfinite(linear).all(), "nonfinite")
    return np.rint(65535 * encode(np.clip(linear, 0, 1)))


def domain(src):
    y = src @ Y
    peak = src.max(axis=-1)
    mask = (src.min(axis=-1) >= 0) & (peak < WHITE) & (y > 0) & (y < KNEE)
    return y, peak, mask


def apply(src, kind, amount):
    """Linear sRGB, float64. One scalar for the entire frame, independent of ROIs."""
    require(kind in ("A", "B", "bound") and np.isfinite(src).all(), "algorithm/input")
    require(0 <= amount <= (31 if kind == "A" else .30), "outside search")
    out = src.copy()
    if amount == 0:
        return out
    luma, peak, mask = domain(src)
    y = luma[mask]
    gain = np.minimum(CAP, WHITE/peak[mask])
    if kind == "A":
        gain = np.minimum(gain, (1+amount)/(1+amount*y/KNEE))
    elif kind == "B":
        z = encode(y)
        lifted = z + np.minimum(amount, .5*(encode(KNEE)-z))
        target = np.where(lifted <= .04045, lifted/12.92, ((lifted+.055)/1.055)**2.4)
        gain = np.minimum(gain, target/y)
    out[mask] *= gain[:, None]
    return out


def fit(anchor, target, kind):
    require(kind in ("A", "B"), "candidate")
    lo, hi = 0., 31. if kind == "A" else .30

    def mean(k):
        return float((codes(apply(anchor, kind, k)) @ Y).mean())

    for _ in range(40):
        mid = (lo+hi)/2
        if mean(mid) < target:
            lo = mid
        else:
            hi = mid
    return min((lo, hi), key=lambda k: abs(mean(k)-target))


def channels(rgb):
    return np.concatenate([rgb, (rgb @ Y)[..., None]], axis=-1)


def endpoints(zero, q):
    return [int(np.count_nonzero((q == v) & (zero != v))) for v in (0, 65535)]


def volume(linear, q, zero, *, region=region, phase=phase):
    """Keep direction and sign, including individual RGB and orthogonal controls."""
    require(q.shape == linear.shape == zero.shape == (240, 400, 3), "shape")
    require(np.isfinite(linear).all() and np.isfinite(q).all() and
            0 <= q.min() <= q.max() <= 65535, "range")
    rgb = [q[region(i)] for i in range(len(PADS))]
    avg = np.array([v.mean(axis=(0, 1)) for v in rgb])
    ratios = []
    for i in DARK:
        m = linear[region(i)].mean(axis=(0, 1))
        require(m[1] > 0, "green denominator")
        ratios.append((m[[0, 2]]/m[1]).tolist())

    def signed(i, cross):
        p = phase(i, cross)[16:64, 16:64]
        delta = rgb[i][p > 0].mean(axis=0) - rgb[i][p < 0].mean(axis=0)
        return channels(delta).tolist()

    noise = [np.sqrt((channels(rgb[a]-rgb[b])**2).mean(axis=(0, 1))).tolist()
             for a, b in NOISE]
    return dict(mean=(avg @ Y).tolist(), rgb=avg.tolist(), ratios=ratios,
                phase={str(i): signed(i, False) for i in TEXTURE},
                cross={str(i): signed(i, True) for i in TEXTURE},
                noise=noise, slope=np.diff((rgb[14] @ Y).mean(axis=0)).tolist(),
                flat=[bool((rgb[i] == rgb[i][0, 0]).all()) for i in (0, 12, 13)],
                endpoints=endpoints(zero, q))


def judge(base, old, trial):
    """One failure is sufficient; no averaging across pads, axes, or light paths."""
    reasons, wins, qualified = [], [], []
    gap = np.array(trial["mean"]) - old["mean"]
    if abs(gap[0]) > 1:
        reasons.append("anchor")
    for i in TEXTURE:
        k = str(i)
        ref = np.array(base["phase"][k])
        current = np.array(trial["phase"][k])
        c = current[3]
        if i in DARK:
            if abs(gap[i]) > LIMIT:
                reasons.append(f"brightness:{i}")
            else:
                qualified.append(i)
                if c > LIMIT and c - old["phase"][k][3] > LIMIT:
                    wins.append(i)
        if c - ref[3] < -LIMIT or (i in DARK and c - old["phase"][k][3] < -LIMIT):
            reasons.append(f"loss:{i}")
        if np.any(ref*current < 0):
            reasons.append(f"phase:{i}")
        rgb0, rgb1 = (np.asarray(r["rgb"][i]) for r in (base, trial))
        if np.any(np.subtract.outer(rgb0, rgb0)*np.subtract.outer(rgb1, rgb1) < 0):
            reasons.append(f"order:{i}")
        cross = np.abs(trial["cross"][k])
        if np.any((cross > LIMIT) & ((np.abs(base["cross"][k]) <= LIMIT) |
                                    (cross > np.abs(current)))):
            reasons.append(f"cross:{i}")
        if i in (10, 11) and np.max(abs(rgb1-rgb0)) > LIMIT:
            reasons.append(f"highlight:{i}")
    if not wins:
        reasons.append("no-win")
    ratio = np.array(base["ratios"])
    require((ratio > 0).all(), "color denominator")
    ratio_delta = np.abs(np.array(trial["ratios"])/ratio - 1)
    if ratio_delta.max() > .05:
        reasons.append("ratios")
    noise_delta = np.array(trial["noise"]) - old["noise"]
    if noise_delta.max() > LIMIT:
        reasons.append("noise")
    s0, s1 = np.array(base["slope"]), np.array(trial["slope"])
    if np.any((s0 > 0) & (s1 < 0)) or abs(s0-s1).max() > LIMIT:
        reasons.append("ramp")
    if not all(trial["flat"]):
        reasons.append("flat")
    if any(trial["endpoints"]):
        reasons.append("endpoints")
    return dict(reasons=reasons, qualified=qualified, wins=wins,
                worst_ratio=float(ratio_delta.max()), worst_noise=float(noise_delta.max()),
                worst_step=float(abs(s0-s1).max()))
