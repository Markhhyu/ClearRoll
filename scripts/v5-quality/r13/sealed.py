"""Decode the reviewer's original commitment. Do not use it for model selection."""
import hashlib
import json
from pathlib import Path

blob = Path(__file__).with_name("rv2.json").read_bytes()
if hashlib.sha256(blob).hexdigest() != "ecc0c61b51a44b1e14b5666ee2f2e2f09209233b5155d73660989ba6ee43193e":
    raise ValueError("holdout identity")
data = json.loads(blob)
HELD = [(i, data["pairs"][i][1:], {"true": "V", "shift": "C"}[k]) for i, k in data["order"]]
