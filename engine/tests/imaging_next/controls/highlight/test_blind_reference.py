"""Replay the now-public former blind set. A rerun is a regression, never a new group."""

import io
import runpy
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import blind_reference as challenge

SOURCE = "65ca6eb13ef62d6e00e66375c1493df2e78f4afd81f9ef3f3c81f76c6cfa4e9a"
PREDICTION = "e5218a2eb3b2eef610cf6d888b2588eeb2a9ec932cefa58fb23b8e2a62e2ada0"


class Archive(unittest.TestCase):
    def test_public_replay(self):
        # Copy the frozen generator only. All generation happens in a new empty directory.
        src = BASE / "questions" / "generate.py"
        code = challenge._read(src, challenge.LOCKS["generate.py"])
        self.assertEqual(challenge._digest(challenge.canonical(challenge.sources())), SOURCE)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture = root / "generate.py"
            fixture.write_bytes(code)
            with redirect_stdout(io.StringIO()):
                runpy.run_path(str(fixture), run_name="__main__")
            with self.assertRaises(FileExistsError):
                runpy.run_path(str(fixture), run_name="__main__")
            out = root / "prediction.json"
            with self.assertRaises(ValueError):
                challenge.predict(root, "a" * 64, out)
            self.assertFalse(out.exists())
            signature = challenge.predict(root, SOURCE, out)
            self.assertEqual(signature, PREDICTION)
            answer = challenge.reveal(root, out, signature)
            self.assertEqual(
                answer,
                {
                    "total": 24,
                    "correct": 24,
                    "errors": [],
                    "first": None,
                    "accepted": 12,
                    "expected_accept": 12,
                },
            )
            items = challenge.json.loads(out.read_bytes())["items"]
            totals = [sum(r[c] for r in items if r is not None) for c in range(3)]
            self.assertEqual(totals, [1716, 8, 4])
            for p in (out, root / "questions.npz", root / "answers.json", root / "reasons.json", fixture):
                old = p.read_bytes()
                p.write_bytes(old[:-1])
                with self.subTest(name=p.name), self.assertRaises(ValueError):
                    challenge.reveal(root, out, signature)
                p.write_bytes(old)

    def test_unselected_coordinate(self):
        # The long grid is fixed. At dx=+2, x=25 short is outside the gray
        # stencil at long x=24..26. The full-frame seal still changes.
        from test_highlight_gate import output, render

        gate = challenge.gate
        s, t, d = render(8, 0)
        a = gate.receive(s, t, d)
        s.pixels[24, 25, 0] = 191
        b = gate.receive(s, t, d)
        self.assertEqual(a.ref, b.ref)
        self.assertNotEqual(a.lock, b.lock)
        with self.assertRaises(gate.Rejected):
            gate.score(s, t, d, a.lock, output(), output(True))
        s.pixels[24, 23, 0] = 191
        with self.assertRaises(gate.Rejected):
            gate.receive(s, t, d)


if __name__ == "__main__":
    unittest.main()
