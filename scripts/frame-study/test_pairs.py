"""Reject false comparisons before aggregating timing results."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

import pairs


class PairTests(unittest.TestCase):
    def test_controls(self):
        events = [["insert","1","34959360","true","true","3","2560"],["store","1","1","false","true"]]
        case = dict(device={"api":"vulkan"}, renderer="webgpu", shm="true", id="1", events=events,
                    frame=dict(tier="full", format="rgba16", width=2560, height=1707,
                               bytes=34959360, colorSpace="sRGB", reprinted=False),
                    digest="12"*32, retain="true", reads=[1,2], invalidations=5,
                    longEdge=2560, takeMs=1, request=10, schedule=2, client=9.6,
                    engine=8, present=3, total=15, storeMs=4)
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            files = [Path(d)/f"{name}.json" for name in ("A1","B1","B2","A2")]
            for file in files:
                file.write_text(json.dumps(dict(case, lease="true" if file.name[0]=="B" else "false")))
            pairs.summarize(files)
            with self.assertRaises(ValueError):
                pairs.summarize(files[::-1][1:3])
            for change in (dict(digest="11"*32), dict(lease="false"), dict(reads=[1]),
                           dict(takeMs=float("nan")), dict(total=16), dict(shm="false"), dict(engine=11),
                           dict(events=events[:1]),dict(events=events+[["fallback","100"]]),
                           dict(frame={**case["frame"], "format":"rgba8"}), dict(invalidations=0)):
                files[1].write_text(json.dumps({**case,"lease":"true",**change}))
                with self.assertRaises(ValueError):
                    pairs.summarize(files)

    def test_rank(self):
        self.assertEqual(pairs.stats(list(range(1,39)))[:2], [19.5,37])


if __name__ == "__main__":
    unittest.main()
