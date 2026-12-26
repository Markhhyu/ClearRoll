"""Offline synthetic fixtures. No Git subprocess, product checkout or model needed."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import snapshot as s


A_FUNCTION = b"Json m_params_schema(const Request&) { g.need_engine(); return parse_json(spk_params_schema(g.engine)); }\r\n"
START = (b"Json m_params_schema(const Request&) {\n    g.need_engine();\n"
         b"    Json schema = parse_json(spk_params_schema(g.engine));\n")
END = b"    return schema;\n}\n"
ONE_LINE = b'    schema.set("subject_ai", subject_contract());\n'
NAVIGATION = b"""    // Transport options are never editable or persisted as film parameters.
    if (raw_navigation_enabled()) {
        Json options = Json::object();
        options.set("viewport_roi", str("render_view.full: {x,y,width,height} native display pixels"));
        options.set("progress_id", str("open, redecode, thumbnail, render_view: unique string"));
        schema.set("navigation_options", std::move(options));
    }
"""


def divergent(path):
    # Independently insert the M-only bytes into A and B, including the old CRLF body.
    ranges = s.RANGES[path]
    a = [b"old %d\r\n" % line for line in range(1, ranges[-1][0] + 16)]
    if path == "main.cpp":
        a[284] = A_FUNCTION
    b = a.copy()
    for i, n, _, k in reversed(ranges):
        if path == "main.cpp" and i == 282:
            b[284:285] = (START + ONE_LINE + END).splitlines(True)
        else:
            b[i-1:i-1+n] = [b"new %d %d\n" % (i, index) for index in range(k)]

    def mainline(data):
        if path == "main.cpp":
            data = data.replace(b"old 260\r\n", b"viewport\r\nprogress\r\nold 260\r\n")
            native = (START + NAVIGATION + END).replace(b"\n", b"\r\n")
            data = data.replace(A_FUNCTION, native)
            data = data.replace(START + ONE_LINE + END,
                                native.replace(b"    //", ONE_LINE + b"    //"))
        return data + b"must keep M\n"

    a, b = b"".join(a), b"".join(b)
    return mainline(a), a, b, mainline(b)


class ObjectFixture:
    def __init__(self):
        self.parents = f"{s.B} {s.A} {s.SECOND}\n".encode()
        self.roots = ("\n".join([*s.TREES.values(), s.TREES[s.A]]) + "\n").encode()
        old = {p: p.encode() for p in (s.CHANGED - s.ADDED) | s.UNTOUCHED}
        old.update({f"other{j}.hpp": b"ordinary" for j in range(95 - len(old))})
        m = old | {p: b"newer main" for p in s.UNTOUCHED}
        b = old | {p: b"delta " + p.encode() for p in s.CHANGED}
        self.expected = b | {p: m[p] for p in s.UNTOUCHED}
        for p in s.RANGES:
            m[p], old[p], b[p], self.expected[p] = divergent(p)
        self.objects = {s.blob(d): d for t in (m, old, b) for d in t.values()}
        self.trees = {key: {p: s.blob(d) for p, d in data.items()}
                      for key, data in zip(s.TREES.values(), (m, old, b), strict=True)}
        self.mode = "100644"

    def respond(self, cmd, *, input, env, timeout):
        assert cmd[0] == "git" and env["GIT_NO_LAZY_FETCH"] == "1" and not env["GIT_ALLOW_PROTOCOL"]
        if cmd[1] == "rev-list":
            return self.parents
        if cmd[1] == "rev-parse":
            return self.roots
        if cmd[1] == "ls-tree":
            return b"".join(f"{self.mode} blob {oid}\t{path}\0".encode()
                            for path, oid in self.trees[cmd[3]].items())
        assert cmd[1:] == ["cat-file", "--batch"]
        data = bytearray()
        for oid in input.decode().splitlines():
            raw = self.objects[oid]
            data += f"{oid} blob {len(raw)}\n".encode() + raw + b"\n"
        return bytes(data)


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.src = ObjectFixture()
        self.m, self.a, self.b = self.src.trees.values()
        self.enterContext(patch.object(s.subprocess, "check_output", side_effect=self.src.respond))

    def test_complete_overlay_and_manifest(self):
        with TemporaryDirectory() as temp:
            out = Path(temp) / "new"
            s.snapshot(out)
            report = json.loads((out / "snapshot.json").read_bytes())
            files = report["files"]
            self.assertEqual(len(files), 19)
            self.assertEqual(report["host_blobs"]["M"], {s.HOST + p: oid for p, oid in self.m.items()})
            self.assertEqual(report["host_blobs"]["R"],
                             {s.HOST + p: s.blob(data) for p, data in self.src.expected.items()})
            for path, row in files.items():
                name = path.removeprefix(s.HOST)
                self.assertEqual((out / "overlay" / path).read_bytes(), self.src.expected[name])
                self.assertEqual(row["R"], s.identity(self.src.expected[name]))
                for label, tree in zip("MAB", (self.m, self.a, self.b)):
                    self.assertEqual(row[label], s.identity(self.src.objects.get(tree.get(name))))
            hunks = [h for row in files.values() for h in row["hunks"]]
            self.assertEqual(len(hunks), 11)
            adapted = [h for h in hunks if h["schema_insert"]]
            self.assertEqual(adapted, [{"A": [282, 7], "B": [286, 12], "M": [284, 18],
                                        "R": [288, 19], "schema_insert": True}])
            self.assertEqual(sum(row["kind"] == "add" for row in files.values()), 2)
            self.assertRaises(ValueError, s.snapshot, out)
            item = out / "overlay" / s.HOST / "subject_rpc.hpp"
            item.write_bytes(b"corrupt")
            self.assertRaises(ValueError, s.verify, out / "overlay", report)
            item.unlink()
            self.assertRaises(ValueError, s.verify, out / "overlay", report)

    def test_parent_order_and_oracle(self):
        original = self.src.parents
        self.src.parents = f"{s.B} {s.SECOND} {s.A}\n".encode()
        self.assertRaises(ValueError, s.sources)
        self.src.parents = original
        self.src.roots = self.src.roots[:-41] + s.TREES[s.B].encode() + b"\n"
        self.assertRaises(ValueError, s.sources)

    def test_missing_extra_divergence_occupied_and_symlink(self):
        for tree, change in [(self.b, {"subject_rpc.hpp": None}),
                             (self.b, {"rogue.hpp": "a"*40}),
                             (self.b, {"subject_mask.cpp": self.a["subject_mask.cpp"]}),
                             (self.m, {"ai_handlers.cpp": "b"*40}),
                             (self.m, {"subject_rpc.hpp": "c"*40})]:
            with self.subTest(change=change), patch.dict(tree):
                for path, oid in change.items():
                    if oid is None:
                        del tree[path]
                    else:
                        tree[path] = oid
                self.assertRaises(ValueError, s.sources)
        self.src.mode = "120000"
        self.assertRaises(ValueError, s.sources)

    def test_changed_raw_blob_or_worktree_never_publishes(self):
        with TemporaryDirectory() as temp:
            out = Path(temp) / "new"
            (Path(temp) / ".git").mkdir()
            self.assertRaises(ValueError, s.snapshot, out)
            self.assertFalse(out.exists())
        self.src.objects[self.m["main.cpp"]] += b"\n"
        with TemporaryDirectory() as temp:
            out = Path(temp) / "new"
            self.assertRaises(ValueError, s.snapshot, out)
            self.assertFalse(out.exists())

    def test_one_line_only_and_unchanged_context(self):
        path = "main.cpp"
        m, a, b, r = divergent(path)
        self.assertEqual(s.transplant(path, m, a, b)[0], r)
        for token in (b"viewport_roi", b"navigation_options", b"progress_id", b"g.need_engine();"):
            with self.subTest(token=token):
                self.assertRaises(ValueError, s.transplant, path, m.replace(token, b"wrong"), a, b)
        self.assertRaises(ValueError, s.transplant, path, m, a, b.replace(b"subject_ai", b"wrong"))
        self.assertRaises(ValueError, s.transplant, path, m, a, b + b"unapproved\n")
        self.assertRaises(ValueError, s.transplant, path, m.replace(b"\r\n", b"\n"), a, b)

    def test_forward_reverse_uniqueness_and_order(self):
        self.assertEqual(s.reversible(b"a\nb\n", [(b"b\n", b"x\n")]), (b"a\nx\n", [2], [2]))
        for data, changes in [
            (b"a\n", [(b"z\n", b"x\n")]),                    # missing
            (b"za\n", [(b"a\n", b"x\n")]),                   # mid-line match
            (b"a\na\n", [(b"a\n", b"x\n")]),                 # duplicate
            (b"a\nx\n", [(b"a\n", b"x\n")]),                 # ambiguous reverse
            (b"a\nb\n", [(b"b\n", b"x\n"), (b"a\n", b"y\n")]),
            (b"a\nb\n", [(b"a\nb\n", b"x\n"), (b"b\n", b"y\n")]),
        ]:
            with self.subTest(data=data, changes=changes):
                self.assertRaises(ValueError, s.reversible, data, changes)


if __name__ == "__main__":
    unittest.main()
