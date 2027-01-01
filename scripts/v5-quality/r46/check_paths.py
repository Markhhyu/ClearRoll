"""No GPU. Deliberately corrupt bindings, geometry, identities and comparisons."""
import copy
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest

import paths as p
import study as s
from switches import generate


def synthetic():
    pins = json.loads((s.HERE/"capture.json").read_bytes())
    refs = {k: pins["refs"][k] for k in "FE"}
    frames = []
    for i, arm in enumerate(p.BATCH):
        ref = refs[p.BASE[arm]]
        observed = i < len(p.WATCH)
        r = dict(paper=ref["paper"], cc=ref["cc"][:], gpu="offline", api="test",
                 binary="route" if observed or arm in "FE" else "r46", nodes=[])
        if r["binary"] == "route":
            r["ready"] = "table" if arm in "AF" else "hue"
        if observed:
            r["nodes"] = p.nodes(arm)
            r["view"] = dict.fromkeys(p.VIEW, "output")
            r["bind"] = {k: ref["bind"][k] for k in (s.BIND[-4:] if arm == "A" else s.BIND)}
            if arm in "AF":
                r.update(copy.deepcopy(p.table()) if arm == "A" else {"table": p.table()["table"]})
            else:
                r["hue"] = dict.fromkeys(p.HUE, "registered")
                if arm == "H":
                    r["hue"]["hue_params"] = "parameters"
        for key in p.PLANES if observed else p.OUTPUT:
            order = p.ARMS.index(arm)+1
            if key == "negative":
                order = 0
            elif arm == "H" and key in ("cmy", "xyz"):
                order = 3
            r[key] = [[order*1000+j]*3 for j in range(10)]
        frames.append(r)
    return dict(refs=refs, build=dict(scene=s.digest(s.SCENE)), frames=frames)


class Admission(unittest.TestCase):
    def setUp(self):
        self.data = synthetic()

    def reject(self, i, key, value):
        altered = copy.deepcopy(self.data)
        altered["frames"][i][key] = value
        with self.assertRaises(ValueError, msg=key):
            p.verify(altered)

    def test_known_sample(self):
        rows = list(p.report(self.data))
        self.assertEqual(len(rows), 10)
        self.assertEqual(rows[0]["table_first"], "cmy")
        self.assertEqual(rows[1]["hue_first"], "view_input")

    def test_wrong_initialization_or_node(self):
        self.reject(1, "ready", None)
        self.reject(2, "ready", None)
        self.reject(0, "nodes", p.nodes("F"))
        self.reject(3, "nodes", p.nodes("E"))
        self.reject(2, "nodes", p.nodes("H"))
        self.reject(-1, "binary", "route")
        self.reject(-2, "nodes", p.nodes("E"))

    def test_bindings(self):
        self.reject(0, "table", "other")
        self.reject(1, "table", "other")
        self.reject(0, "inv_span", [1, 1, 1])
        self.reject(0, "rest", [1, 1, 1, 0, 0, .01])
        self.reject(2, "bind", self.data["refs"]["F"]["bind"])
        self.reject(2, "paper", p.LEFT)
        self.reject(3, "cc", self.data["refs"]["F"]["cc"])
        self.reject(3, "hue", dict(self.data["frames"][3]["hue"], map="other"))
        self.reject(3, "view", dict(self.data["frames"][3]["view"], m2r="other"))

    def test_stage_drift(self):
        for arm, key in ((1, "negative"), (3, "xyz"), (3, "cmy"), (2, "view_input"),
                         (6, "linear"), (-1, "rgba"), (-4, "encoded")):
            different = copy.deepcopy(self.data["frames"][arm][key])
            different[3][1] += 1
            self.reject(arm, key, different)
        self.reject(0, "linear", [[float("nan")]*3]*10)
        self.reject(0, "rgba", [[65536]*3]*10)

    def test_missing_or_relabelled(self):
        rows = self.data["frames"]
        rows[0], rows[1] = rows[1], rows[0]
        with self.assertRaises(ValueError):
            p.verify(self.data)
        rows[0], rows[1] = rows[1], rows[0]
        rows.pop()
        with self.assertRaises(ValueError):
            p.verify(self.data)

    def test_signed_boundary_and_clipping(self):
        self.assertFalse(p.contrast(1257, 1000, 1000, 1000)["reject"])
        self.assertTrue(p.contrast(1258, 1000, 1000, 1000)["reject"])
        self.assertTrue(p.contrast(742, 1000, 1000, 1000)["reject"])
        self.assertFalse(p.contrast(65535, 1000, 1000, 1000)["reject"])
        self.assertEqual(p.contrast(50000, 1, 50000, 1)["P"], -99998)

    def test_same_channel_only(self):
        self.assertTrue(p.contrast(1500, 1000, 1000, 1757)["masked"])
        self.assertFalse(p.contrast(1500, 1000, 1000, 1758)["masked"])
        self.assertFalse(p.contrast(1257, 1000, 1000, 1257)["masked"])
        self.assertEqual(p.contrast(1400, 1000, 1000, 600)["cancel"], 0)
        # Disjoint red and blue effects have identical norms but no cancellation.
        for arm, v in zip(p.ARMS, ([1400,1000,1000], [1000]*3, [1000]*3, [1000,1000,1400])):
            for i, c in enumerate(p.BATCH):
                if arm == c:
                    self.data["frames"][i]["rgba"][0] = v
        result = next(p.report(self.data))["rgb"]
        self.assertEqual([r["P"] for r in result], [-400, 0, 400])
        self.assertFalse(any(r["masked"] for r in result))

    def test_whole_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"rgba"
            pixel = struct.pack("<4H", 0, 0, 0, 65535)
            path.write_bytes(pixel*639 + struct.pack("<4H", 0, 1, 0, 65535))
            with self.assertRaises(ValueError):
                s.plane(path, "H", 4)

    def test_two_late_controls_only(self):
        data = (s.ROOT/"engine/src/pipeline/pipeline.cpp").read_bytes()
        altered = generate(data).splitlines()
        changes = [(a, b) for a,b in zip(data.decode().splitlines(), altered[2:], strict=True) if a != b]
        self.assertEqual(len(changes), 2)
        self.assertIn("&& r46_table(", changes[0][1])
        self.assertIn("&& r46_hue(", changes[1][1])
        with self.assertRaises(ValueError):
            generate(data+b" ")

    def test_no_global_reference_switch(self):
        with tempfile.TemporaryDirectory() as tmp:
            for i, arm in enumerate(p.BATCH):
                cmd = p.prepare(Path(tmp), Path(tmp)/str(i), arm, i < len(p.WATCH))
                self.assertFalse(any(k.startswith("SPK_") for k in cmd["env"]))
                native = i >= len(p.WATCH) and arm in "AH"
                self.assertEqual(cmd["args"][0].stem, "r46" if native else "route")
                self.assertEqual(cmd["env"].get("R46_ARM"), None if native else arm)


if __name__ == "__main__":
    unittest.main()
