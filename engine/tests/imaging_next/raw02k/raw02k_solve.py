"""Budgeted RAW-02K selection. No surface/RAW inputs and no support retries."""

import argparse
import json
import os
from pathlib import Path
import time

if __name__ == "__main__":
    for key in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[key] = "1"

import numpy as np
from raw02k_table import HERE, SOURCE, apply, certificate, digest, encode, evidence, incident, require, scope
from raw02k_model import MU, Observations, appearance, norm
from raw02k_lp import EXCEPTIONS, SPAN, linearize, search_lines

MAX_CALLS = 64
LIMIT = 1800.
FILES = ("raw02k_table.py", "raw02k_model.py", "raw02k_lp.py", "raw02k_solve.py")


def code_pins():
    return {name: digest((HERE/name).read_bytes().replace(b"\r\n", b"\n")) for name in FILES}


def inspect(obs, x, lines, colors):
    """Internal residuals only, in micro-Y and native Lab/uv units.

    Do not construct a LUT here. Keep numerical headroom for *later*
    FP32 rounding and independent scoring on the released bytes.
    """
    good_color, cuts, color = obs.chromaticity(x)
    colors.update(cuts)
    y = obs.scanner.xyz(obs.lines.eval(x))[:, 1]*MU
    path = search_lines(obs, y, lines)
    local = obs.scanner.xyz(obs.local.eval(x))[:, 1]*MU
    minimum = float((local[2295:]-local[:2295]).min())
    gray_xyz = obs.scanner.xyz(obs.anchors.eval(x))
    gray = obs.gray(gray_xyz[:, 1]*MU)
    vals = gray.reshape(2, 3, 5)
    rmse = np.sqrt(np.mean((gray-obs.target)**2, axis=1))
    limit = np.sqrt(np.mean((obs.old_y-obs.target)**2))+49.
    steps = np.diff(vals, axis=2)
    span = vals[:, :, 4]-vals[:, :, 0]
    middle = vals[:, :, 3]-vals[:, :, 1]
    toe = abs(vals[:, :, 0]-obs.old_y[::5])
    origin = abs(gray_xyz[0, 1]-obs.orig_xyz[0, 1])*MU
    ab = appearance(gray_xyz[1:])[0].reshape(30, 36, 3)
    h_ab = appearance(obs.scanner.xyz(obs.anchors.h[1:]))[0].reshape(30, 36, 3)
    med = np.median(ab, axis=1)
    gray_ok = bool(steps.min() >= 1.2 and (span >= SPAN[:, 0]+1.).all() and
                   (span <= SPAN[:, 1]-1.).all() and (middle >= SPAN[:, 2]+1.).all() and
                   rmse.max() <= limit and toe.max() <= 399 and origin <= 149 and
                   norm(med[:, 1:]).max() <= 2.19 and norm(med-np.median(h_ab, axis=1)).max() <= 2.49)
    strict = np.repeat([i not in EXCEPTIONS for i in range(15)], 36)
    residual = np.maximum.reduce([abs(h+w @ x) for h, w in obs.restart])
    precision = float(residual[strict].max())
    movers = int(np.sum(np.max(abs(x[incident(obs.pool)]), axis=1) > 1.e-6))
    report = dict(profile=path, local_min=minimum, gray_ok=gray_ok, min_step=float(steps.min()),
                  rmse=float(rmse.max()), restart=precision, corners=movers, color=color,
                  color_cuts=len(colors), peak_cuts=len(lines))
    converged = (good_color and max(path.values()) <= .92 and minimum >= -4.85 and
                 gray_ok and precision <= 1.43 and residual.max() <= 9. and movers >= 2)
    return bool(converged), report


def optimize(obs, started, log):
    x = np.zeros_like(obs.density)
    lines, colors = set(), set()
    _, info = inspect(obs, x, lines, colors)
    log({"event": "baseline", **info})
    method = "highs-ds"
    for it in range(1, MAX_CALLS+1):
        if time.monotonic()-started >= LIMIT:
            return None, "wall_clock", it-1
        # A deterministic trust box around the current state. There are no
        # random seeds, discarded branches or selection using the audit.
        radius = (.35, .18, .10, .06)[it-1] if it <= 4 else max(.00015, .035*2.**(-((it-5)//6)))
        lp = linearize(obs, x, lines, colors)
        remaining = LIMIT-(time.monotonic()-started)
        if remaining < 1.:
            return None, "wall_clock", it-1
        log(dict(event="call", call=it, radius=radius, method=method))
        result, rows = lp.solve(radius, min(90., remaining-.5), method)
        if not result.success:
            log(dict(event="lp_failure", call=it, rows=rows, status=int(result.status)))
            if method == "highs-ipm":
                return None, "numerical_stop", it
            method = "highs-ipm"
            continue
        step = result.x[:x.size].reshape(3, -1).T
        x += step
        ok, info = inspect(obs, x, lines, colors)
        log(dict(event="residuals", call=it, rows=rows, phase1=float(result.x[-1]),
                 maximum_step=float(np.max(abs(step))), **info))
        if time.monotonic()-started > LIMIT:
            return None, "wall_clock", it
        if ok:
            return x, "first_feasible_surrogate", it
    return None, "call_cap", MAX_CALLS


def execute(path):
    started = time.monotonic()
    path = path.resolve()
    require(not path.is_relative_to(HERE.parents[3]), "use a new directory outside the checkout")
    path.mkdir(exist_ok=False)
    with (path/"trace.jsonl").open("x", encoding="utf-8", newline="\n") as stream:
        def log(item):
            item["elapsed"] = time.monotonic()-started
            message = json.dumps(item, sort_keys=True, allow_nan=False)
            print(message, flush=True)
            stream.write(message+"\n")
            stream.flush()

        log(dict(event="start", pins=code_pins(), calls=MAX_CALLS, seconds=LIMIT))
        e, pool = evidence()
        bound = certificate(pool, e["old"], e["constants"])
        require(bound["excludes_high"], "coverage preflight")
        obs = Observations(e, pool)
        x, reason, calls = optimize(obs, started, log)
        elapsed = time.monotonic()-started
        report = dict(calls=calls, seconds=elapsed, reason=reason, max_calls=MAX_CALLS, limit=LIMIT,
                      pins=code_pins(), pool=digest(pool.astype("<i4").tobytes()), envelope=bound,
                      source=SOURCE, candidates=0)
        if x is not None:
            # The sole quantization/export. From here onward tables are replayed, never fitted.
            data = bytearray(e["source"])
            scope.d.volume(data)[tuple(pool.T)] = (obs.density+x).astype("<f4")
            payload = bytes(data)
            delta = encode(e["source"], payload, pool)
            sha = digest(payload)
            require(apply(e["source"], delta, sha, pool) == payload and
                    apply(payload, delta, sha, pool, reverse=True) == e["source"], "round trip")
            (path/"RAW02K-DELTA.csv").write_bytes(delta)
            (path/"single.lut3d").write_bytes(payload)
            report.update(candidates=1, sha256=sha, delta=digest(delta))
        log(dict(event="stop", **report))
    report["trace"] = digest((path/"trace.jsonl").read_bytes())
    (path/"receipt.json").write_text(json.dumps(report, indent=2, sort_keys=True, allow_nan=False)+"\n",
                                     encoding="utf-8", newline="\n")
    return 0 if report["candidates"] else 2


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    raise SystemExit(execute(parser.parse_args().output))
