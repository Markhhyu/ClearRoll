"""Counterexamples on copies of the synthetic receipts. Never invoke a host."""
import json
from pathlib import Path
from shutil import copytree
import sys
from tempfile import TemporaryDirectory

from replay import replay, require


def edit_json(path, change):
    payload = json.loads(path.read_text())
    change(payload)
    path.write_text(json.dumps(payload))


def replace_line(path, old, new):
    data = path.read_text()
    require(data.count(old) == 1, "ambiguous injection")
    path.write_text(data.replace(old, new))


def flip(path, offset):
    data = bytearray(path.read_bytes())
    data[offset] ^= 1
    path.write_bytes(data)


def falsify(original):
    # Keep the originals immutable even when an expected rejection fails.
    cases = {
        "different input": ("F01.dng", lambda p: flip(p, -2)),
        "unpaired pixel": ("M-A1-auto/render.bin", lambda p: flip(p, 17)),
        "changed source": ("T-A0-off/render_source.bin", lambda p: flip(p, 18)),
        "changed linear plane": ("T-A0-auto/tap.bin", lambda p: flip(p, 256)),
        "same session, wrong engine generation": ("T-A2-auto/route.txt",
            lambda p: replace_line(p, "open|2|", "open|1|")),
        "different operation": ("T-A1-auto/route.txt",
            lambda p: replace_line(p, "promote|", "rebalance|")),
        "duplicate id": ("M-A2-auto/rpc.json",
            lambda p: edit_json(p, lambda rows: rows[3]["reply"].update(id=3))),
        "foreign session": ("T-A2-auto/rpc.json",
            lambda p: edit_json(p, lambda rows: rows[5]["params"].update(session="other"))),
        "manual hint": ("T-A0-auto/rpc.json",
            lambda p: edit_json(p, lambda rows: rows[1]["params"]["params"].update(camera_model_hint="Sony"))),
        "missing rebalance": ("M-A2-auto/rpc.json",
            lambda p: edit_json(p, lambda rows: rows.pop(3))),
        "stale revision": ("T-A2-auto/rpc.json",
            lambda p: edit_json(p, lambda rows: rows[4]["reply"]["result"]["b1"].update(revision=0))),
        "pressure": ("M-A1-off/completion.json",
            lambda p: edit_json(p, lambda q: q["samples"][0].__setitem__(0, 0))),
        "pending output": ("T-repeat-auto/completion.json",
            lambda p: edit_json(p, lambda q: q["streams"]["stdout"].update(tail_bytes=1))),
    }
    rejected = []
    with TemporaryDirectory() as tmp:
        copy = copytree(original, Path(tmp) / "receipts")
        reference = replay(copy)
        for name, (rel, mutate) in cases.items():
            path = copy / rel
            before = path.read_bytes()
            mutate(path)
            require(path.read_bytes() != before, name)
            try:
                replay(copy)
            except ValueError:
                rejected.append(name)
            else:
                raise ValueError("accepted invalid evidence: " + name)
            path.write_bytes(before)
        require(replay(copy) == reference, "changed after restoring controls")
    print("Rejected", len(rejected), json.dumps(rejected))


if __name__ == "__main__":
    falsify(Path(sys.argv[1]))
