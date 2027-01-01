"""Pinned public inputs, held out from the 24-template fit. See R49-SPLIT.md for data terms."""
from io import StringIO
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "spectrum"))
from spectra import NM, camera, cie
from fixtures import FILM, digest, need, source

# SHA-256 of unmodified CSVs, DOI suffix and exact native grids. Both 99-column tables are one set.
TABLES = {
    "srf_cfi": ("eb1d04a0d489918970f32354c2261581e9f9ba59456e0feae7227c7b5413aa3b", "wi5idbqu", 380, 780, 5, 99),
    "srf_cfi_1nm": ("32327de84b4bb8715a2b2f1bce3f5d2eca6276a44bde19c93c6f0aad5742db63", "8svs5rqd", 380, 780, 1, 99),
    "std_illum_A_1nm": ("61ef23fe146b8b665c74706717ab28cec7db6c9022993490bdc71991f43cb59b", "8jsxjrsn", 300, 830, 1, 1),
    "illum_LEDs_1nm": ("2a065526e1502f138d5b96aa8c9b337320e08667aac028ab5ad428bf1179a4b7", "dhcw57sd", 380, 780, 1, 9),
}
ARMS = ("initial", "active", "restore")
LIGHTS = ("A", "B3")


def peak(x):
    return float(np.max(abs(x)))


def binary(x):
    return np.asarray(x, dtype="<f8").tobytes()


def read(root, name, *shape):
    path = root / (name+".f64")
    a = np.frombuffer(path.read_bytes(), dtype="<f8").reshape(shape)
    need(np.isfinite(a).all(), name)
    return a


def cie_table(folder, k):
    pin, doi, first, last, step, n = TABLES[k]
    file = "CIE_"+k+".csv"
    suffix = "_metadata.json" if k == "illum_LEDs_1nm" else "_metadata_v2.json"
    meta = json.loads((folder / (file+suffix)).read_bytes())
    headers = meta["datatableInfo"]["columnHeaders"]
    need(meta["rightsList"][0]["rightsIdentifier"] == "CC BY-SA 4.0" and
         meta["identifier"]["identifier"] == "10.25039/CIE.DS."+doi, "attribution")
    need(headers[0]["wavelength_step"] == step and len(headers) == n+1, "header")
    if n == 9:
        need(headers[3]["title"] == "LED-B3", "LED")
    buf = (folder / file).read_bytes()
    need(digest(buf) == pin, file)
    table = np.loadtxt(StringIO(buf.decode("utf-8-sig")), delimiter=",")
    need(np.array_equal(table[:, 0], np.arange(first, last+1, step)) and
         table.shape[1] == n+1 and np.isfinite(table).all() and (table >= 0).all(), "grid")
    return table[np.searchsorted(table[:, 0], NM), 1:].T


def distinct(x, y):
    for a, b in ((x, y), (x/x.max(axis=1, keepdims=True), y/y.max(axis=1, keepdims=True))):
        need(np.min(np.sqrt(np.mean((a[:, None, :]-b[None, :, :])**2, axis=2))) > 1e-8, "leak")


def sources(external, previous):
    rho, toolbox, light, leds = (cie_table(external, k) for k in TABLES)
    need(np.array_equal(rho, toolbox) and rho.max() <= 1 and
         len(np.unique(rho, axis=0)) == 99, "single CFI set")
    distinct(rho, cie(previous)[1])  # old reflectances only screen for overlap
    curves = {"rho": rho, "weta": camera(previous), "A": light[0], "B3": leds[2]}
    payload = {k+".f64": binary(v) for k, v in curves.items()}
    for k, v in source().items():
        if k.startswith("profiles/"):
            payload.update({arm+"/"+k: v for arm in ARMS})
        else:
            payload[k] = v
    return payload


def response(light, curves):
    weights = light[:, None]*curves
    return weights/weights.sum(axis=0)


def metamer(xyz, sensor, film):
    # Project the red target in low-frequency coefficient space. Exclude both observers.
    basis = np.cos(np.pi*np.outer(np.arange(81), np.arange(9))/80)
    constraints = np.column_stack((xyz, sensor)).T @ basis
    _, s, vh = np.linalg.svd(constraints, full_matrices=True)
    need(s[-1] > 1e-10, "rank")
    null = vh[6:].T
    d = basis @ (null @ (null.T @ (basis.T @ film[:, 0])))
    need(peak(d) > 1e-12, "no witness")
    pair = .5 + np.array([[-.2], [.2]])*d/peak(d)
    need(pair.min() >= 0 and pair.max() <= 1, "reflectance")
    return pair


def scene(root):
    cmf, wet = (read(root, key, 81, 3) for key in ("cmf", "weta"))
    rho, templates = read(root, "rho", 99, 81), read(root, "templates", 24, 81)
    distinct(rho, templates)
    d55 = read(root, "d55", 81)
    eye = ((templates*d55) @ cmf @ read(root, "train", 3, 3).T)/(d55 @ cmf[:, 1])
    cam = templates @ response(d55, wet)
    fit = np.linalg.lstsq(np.vstack((cam, .01*np.eye(3))),
                          np.vstack((eye, np.zeros((3, 3)))), rcond=None)[0].T
    fit /= fit.sum(axis=1, keepdims=True)
    m = read(root, "camera", 3, 3)
    need(peak(m-fit) < 1e-12 and peak(m.sum(axis=1)-1) < 1e-12, "training")
    spec = json.loads(source()[FILM])
    need(spec["data"]["wavelengths"] == NM.tolist() and
         spec["info"]["reference_illuminant"] == "D55", "film")
    layers = 10**np.array(spec["data"]["log_sensitivity"])
    samples = []
    targets = {}
    for name in LIGHTS:
        light = read(root, name, 81)
        xyz, sensor, film = (response(light, v) for v in (cmf, wet, layers))
        ideal = response(light, cmf @ read(root, name+"inv", 3, 3).T)
        r = np.vstack((rho, np.full(81, .18), np.ones(81)))
        if name == "A":
            pair = metamer(xyz, sensor, film)
            r = np.vstack((r, pair))
            pair_diff = (pair[0]-pair[1]) @ np.column_stack((xyz, sensor, film))
        rgb = r @ sensor
        samples.extend((r @ ideal, rgb @ m.T, rgb[:1, ::-1] @ m.T))
        targets[name] = (r @ film).tolist()
    work = np.vstack(samples)
    need(work.shape == (410, 3) and np.isfinite(work).all() and work.min() >= 0, "work range")
    return work, targets, pair, pair_diff
