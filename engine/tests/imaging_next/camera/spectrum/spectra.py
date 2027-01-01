"""Exact, offline external inputs. See R49-SPECTRUM.md for provenance and licence."""
from copy import deepcopy
from hashlib import sha1
from io import StringIO
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "resource"))
from fixtures import digest, inputs, need, source

ARMS = ("original", "witness", "measured", "peak", "swapped", "restore")
NM = np.arange(380, 781, 5)
CAMERA = {
    "Sony_ILCE-7M4_380_780_5.json": "a7c4debcfae2b78fc45e832fcea6607574e235f7",
    "Sony_ILCE-7RM2_380_780_5.json": "d3c337ace1a9f3493f8185f13c048253031d0dcf",
    "Weta-original.json": "7073d99490ecf585f461aacbe0c26b153df6ed5c",
    "LICENSE-Apache-2.0.txt": "261eeb9e9f8b2b4b0d119366dda99c6fd7d35c64",
}
CIE = {
    "CIE_std_illum_D65.csv": "e76f210bffff3d552ef7113025da5f325d5dfec200dd4b878b1a2f3a507032cb",
    "CIE_srf_cri.csv": "f461decedb5c18800c61a6923240c71f6cf91fd23ac94865133cbfdb7e05c0ad",
    "CIE_srf_PS_5nm.csv": "1630cd6a7396ec23e5cf29bc72a6c63cddf1c7934764d143f11c292d7c52715f",
}


def unique(pairs):
    need(len(dict(pairs)) == len(pairs), "duplicate")
    return dict(pairs)


def decode(obj):
    h, s = obj["header"], obj["spectral_data"]
    need((h["manufacturer"], h["model"]) == ("Sony", "ILCE-7M4"), "body")
    need(h["schema_version"] == "0.1.0" and h["document_creator"] == "wetadigital"
         and h["measurement_equipment"] == "lightsaber" and h["license"] == "Apache-2.0"
         and h["document_creation_date"].replace(" ", "T") == "2025-11-09T21:34:37Z", "source")
    need(s["units"] == "relative" and s["index"]["main"] == ["R", "G", "B"], "index")
    bands = s["data"]["main"]
    need(list(bands) == list(map(str, NM)), "axis")
    v = np.array(list(bands.values()))
    need(v.shape == (81, 3) and v.dtype.kind == "f" and np.isfinite(v).all()
         and (v >= 0).all() and (v.max(axis=0) > 0).all(), "samples")
    return v


def camera(root):
    docs = []
    for filename, blob in CAMERA.items():
        buf = (root / filename).read_bytes()
        key = sha1(b"blob %d\0" % len(buf) + buf, usedforsecurity=False).hexdigest()
        need(key == blob, filename)
        if filename.endswith(".json"):
            docs.append(json.loads(buf, object_pairs_hook=unique))
    sony, wrong, weta = docs
    v = decode(sony)
    need(np.array_equal(v, decode(weta)), "upstream")
    short, shifted, bgr, invalid = (deepcopy(sony) for _ in range(4))
    short["spectral_data"]["data"]["main"].pop("780")
    bands = shifted["spectral_data"]["data"]["main"]
    bands["785"] = bands.pop("780")
    bgr["spectral_data"]["index"]["main"].reverse()
    invalid["spectral_data"]["data"]["main"]["450"][1] = float("nan")
    for obj, reason in ((wrong, "body"), (short, "axis"), (shifted, "axis"),
                        (bgr, "index"), (invalid, "samples")):
        try:
            decode(obj)
        except ValueError as e:
            need(str(e) == reason, "wrong rejection")
        else:
            raise ValueError("missed " + reason)
    return v


def cie(root):
    columns = []
    for (name, pin), width in zip(CIE.items(), (1, 14, 1), strict=True):
        buf = (root / name).read_bytes()
        meta = json.loads((root / (name+"_metadata_v2.json")).read_bytes())
        need(digest(buf) == pin and meta["rightsList"][0]["rightsIdentifier"] == "CC BY-SA 4.0", name)
        x = np.loadtxt(StringIO(buf.decode("utf-8-sig")), delimiter=",")
        need((np.diff(x[:, 0]) > 0).all() and x.shape[1] == width+1, name)
        subset = x[np.searchsorted(x[:, 0], NM)]
        need(np.array_equal(subset[:, 0], NM) and np.isfinite(subset).all()
             and (subset >= 0).all(), name)
        columns.append(subset[:, 1:])
    return columns[0].ravel(), np.hstack(columns[1:]).T


def files(root):
    v = camera(root)
    light, rho = cie(root)
    values = {"d65": light, "rho": rho, "measured/curve": v,
              "peak/curve": v/v.max(axis=0), "swapped/curve": v[:, ::-1]}
    out = {k+".f64": a.astype("<f8").tobytes() for k, a in values.items()}
    out["linear.f32"] = inputs().tobytes()
    for key, buf in source().items():
        if key.startswith("profiles/"):
            out.update({arm+"/"+key: buf for arm in ARMS})
        else:
            out[key] = buf
    return out
