"""Separate RV3 replication, committed verbatim after deciding the one fixed weight."""
import hashlib
import json
from pathlib import Path

blob = Path(__file__).with_name("rv3.json").read_bytes()
if hashlib.sha256(blob).hexdigest() != "34d687556e4d6ec8c4836b1a741e8e9fc21038ee2e9b828f2204079e6329cfc7":
    raise ValueError("replication identity")
CONFIGS = [(("x", "y", "diag+", "diag-").index(row[0]), row[1:7], *row[7:])
           for row in json.loads(blob)["groups"]]
