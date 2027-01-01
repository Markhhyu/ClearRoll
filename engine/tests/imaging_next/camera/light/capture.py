"""One isolated CPU capture. Only 5 selected USGS text files are required from splib07a."""
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "split"))
from inputs import binary, cie_table, distinct, peak, read
from spectra import cie
from fixtures import FILM, canon, digest, need, put, source

ARMS = ("initial", "bare", "restore")
FILES = {
    "Wavelengths_ASD_0.35-2.5_microns_2151_ch": (23, "a1069d2e9278924bd4ba90fa85ced99a10640a31d8de5ba95216c632021b323a"),
    "Bandpass_(FWHM)_ASDFR_StandardResolution": (29, "b4681c5bbbf7b0235cf6b3aab5333f5992590f47b856cef0af38c44186d6df81"),
    "Cardboard_GDS371_Brn_Corgted_ASDFRa_AREF": (18449, "28ec1ee6973f4c3459203e68046eb1082b16b30ef2f22e386b1a2e25d32a2278"),
    "Asphalt_GDS376_Blck_Road_old_ASDFRa_AREF": (18269, "1904253c15e0d5ea76964a9a0ea25ec05d4c44bb89e0ca2088ce1318c38741da"),
    "Portlandite_GDS525_Ca(OH)2_ASDFRa_AREF": (8793, "c0f40702714bd9918f0c36cc7533a81cc553186789beb188c44011ce747d7d2e"),
}


def selected(folder, files=FILES):
    for name, (record, pin) in files.items():
        buf = (folder / ("splib07a_"+name+".txt")).read_bytes()
        need(digest(buf) == pin and buf.lstrip().startswith(f"splib07a Record={record}:".encode()), name)
        data = np.loadtxt(BytesIO(buf), skiprows=1)
        need(data.shape == (2151,) and np.isfinite(data[30:431]).all(), "visible")
        if record == 23:
            need(peak(data*1000-np.arange(350, 2501)) < .001, "wavelength")
        elif record == 29:
            need(np.min(data[30:431]) > 0, "bandwidth")
        else:
            # Includes all 401 visible channels, before decimation. Reject SPECPR deleted bands.
            need(np.min(data[30:431]) >= 0 and np.max(data[30:431]) <= 1, "missing or out of range")
        yield data[30:431:5]


def sources(usgs, eighth, ninth, *, files=FILES):
    axis, fwhm, *samples = selected(usgs, files)
    rho = np.vstack(samples)
    distinct(rho, cie(eighth)[1])
    distinct(rho, cie_table(ninth, "srf_cfi"))
    templates = read(ninth / "run", "templates", 24, 81)
    pair = read(ninth / "run", "pair", 2, 81)
    need(digest(binary(templates)) == "4eae93a39ab2367b0ab3e3598322483c0b21c989a337e58cc425e6269bc463f4" and
         digest(binary(pair)) == "3cf8f3ef8aebbfee2789576c75263cec5a9b81582e7ccd79df4a0679078080c0", "#606")
    distinct(rho, templates)
    for i in (1, 2):
        distinct(rho[:i], rho[i:i+1])
    inputs = np.vstack((rho, np.full(81, .18), np.ones(81), pair))
    payload = {"rho.f64": binary(inputs), "A.f64": binary(cie_table(ninth, "std_illum_A_1nm")[0]),
               "axis.f64": binary(axis), "band.f64": binary(fwhm)}
    for k, v in source().items():
        if k.startswith("profiles/"):
            payload.update({arm+"/"+k: v for arm in ARMS})
        else:
            payload[k] = v
    return payload


def capture(build, root, *external, prepare=sources):
    exe = build / ("r49x.exe" if os.name == "nt" else "r49x")
    key = digest(exe.read_bytes())
    payload = prepare(*external)
    root.mkdir()
    for rel, data in payload.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        put(path, data)
    put(root / "pins.json", canon({"exe": key, "input": {k: digest(v) for k, v in payload.items()}}))
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("SPK_")}
    with (root / "trace.ndjson").open("xb") as out, (root / "trace.err").open("xb") as err:
        subprocess.run([exe], cwd=root, stdout=out, stderr=err, env=env, timeout=45, check=True)
    need(key == digest(exe.read_bytes()) and payload == prepare(*external), "source drift")
    need(not (root / "trace.err").read_bytes(), "diagnostics")
    for k, v in payload.items():
        need((root / k).read_bytes() == v, k)
    print(len((root / "trace.ndjson").read_bytes().splitlines()), "rows")


if __name__ == "__main__":
    if len(sys.argv) != 6:
        raise SystemExit("capture.py BUILD UNUSED_OUTPUT SELECTED EIGHTH NINTH")
    capture(*(Path(x).resolve() for x in sys.argv[1:]))
